# 漫剧自动定时发现与错峰发布设计

日期：2026-12-30  
状态：待评审

## 背景与目标

当前发布页（`WeiboPage`）的「AI 自动发布」已支持根据漫剧更新标题与资源编号自动生成文案、从配图网盘抽图、发布多微博账号与可选贴吧、并在评论区补充资源库网盘链接。

本设计在此基础上新增**后台周期自动发布**能力：
1. 后台 `worker` 每小时自动检查一次资源库中「今日更新」的资源。
2. 对可发送资源，按用户配置自动创建与发布页一致的「AI 自动发布」任务（支持配置全部或指定微博账号、自动评论网盘链接、可选同步发贴吧）。
3. 单次扫描发现多个可发送资源时，首个立即发送，后续资源之间固定间隔 **10 分钟**依次发送，不阻塞 `worker` 其他任务。
4. 已进入队列或已派发过的同日同更新状态资源，在后续每小时检查中不重复发送。

## 已确认决策

1. **可配置化**：在「内容发布」页提供自动发布配置（总开关、微博账号范围、自动评论、是否同步发贴吧及目标贴吧）。
2. **去重粒度**：按「资源 + 上海时区当天日期 + 最新集数 + 是否完结」去重。同一天内同一部剧若再次更新到新集数（如 90→91 集），仍会自动补发；同一更新状态不重复发。
3. **配图缺失处理**：若配图网盘中暂无该编号对应目录（或目录内无有效图片），**跳过本次且不写入已发送记录**，待配图补齐后在下一小时检查时自动发送。
4. **标题规则统一**：今日新增的漫剧与集数更新的漫剧同样带集数，按统一规则拼装更新标题。
5. **调度实现方式**：不引入 Celery/Redis，沿用现有 `worker.py` + PostgreSQL 数据表实现非阻塞时间戳队列调度。

## 数据模型

### 1. `weibo_auto_publish_configs`（每用户一条配置）

| 字段 | 类型 | 说明 |
|------|------|------|
| `id` | Integer PK | 主键 |
| `user_id` | Integer FK(`users.id`) UNIQUE | 所属用户 |
| `enabled` | Boolean default `False` | 自动发布总开关 |
| `account_mode` | String(16) default `"all"` | `"all"`（全部有效微博账号）或 `"selected"`（指定微博账号） |
| `weibo_account_ids_json` | Text default `"[]"` | `account_mode == "selected"` 时选中的微博账号 ID 列表 |
| `auto_comment` | Boolean default `True` | 发博/发贴后是否自动评论网盘链接 |
| `auto_tieba` | Boolean default `False` | 是否同步发贴吧 |
| `tieba_account_id` | Integer nullable | 同步发贴吧使用的贴吧账号 ID |
| `tieba_forum` | String(256) default `""` | 目标贴吧名称 |
| `scan_interval_minutes` | Integer default `60` | 扫描周期（分钟），默认 60 |
| `post_interval_minutes` | Integer default `10` | 多资源间隔（分钟），默认 10 |
| `last_scanned_at` | DateTime(tz) nullable | 上次扫描时间 |
| `created_at` | DateTime(tz) | 创建时间 |
| `updated_at` | DateTime(tz) | 更新时间 |

### 2. `weibo_auto_publish_dispatches`（调度队列与去重记录）

| 字段 | 类型 | 说明 |
|------|------|------|
| `id` | Integer PK | 主键 |
| `user_id` | Integer FK(`users.id`) index | 所属用户 |
| `library_item_id` | Integer FK(`library_items.id`, `ondelete="SET NULL"`) nullable | 关联资源库记录 ID |
| `prefix` | String(16) | 资源编号快照 |
| `publish_date` | String(10) index | 上海时区日期 `YYYY-MM-DD` |
| `dedup_key` | String(64) | 去重键：`"{publish_date}:{episode_or_none}:{1_or_0}"` |
| `title_snapshot` | String(512) | 拼装后的更新标题快照 |
| `status` | String(16) index | `pending` / `running` / `sent` / `failed` / `cancelled` |
| `scheduled_at` | DateTime(tz) index | 计划派发时间 |
| `job_id` | Integer FK(`jobs.id`, `ondelete="SET NULL"`) nullable | 实际生成的 `weibo_post` `Job` ID |
| `error` | Text nullable | 失败或取消原因 |
| `created_at` | DateTime(tz) | 创建时间 |
| `updated_at` | DateTime(tz) | 更新时间 |

索引与去重规则：
- 按 `(user_id, status, scheduled_at)` 建联合索引支撑 `worker` 到点出队查询。
- 判重条件：对同一 `user_id` 与同一 `library_item_id`（以及 `prefix`），若已存在 `dedup_key` 相同且 `status in ("pending", "running", "sent")` 的记录，则不再入队。
- 若用户删除资源库条目，`library_item_id` 置空（`SET NULL`），不影响历史调度展示与 `Job` 关联。

## 业务规则

### 1. 「今日更新」判定（与资源库页一致）

统一以上海时区（`Asia/Shanghai`）当天 `today_key = YYYY-MM-DD` 为准，满足以下任一条件即视为今日更新：
1. `created_at` 转上海时间后的日期等于 `today_key`；
2. `previous_episode is not None` 且 `latest_episode is not None` 且 `previous_episode != latest_episode`，且 `updated_at` 转上海时间后的日期等于 `today_key`。

候选资源按资源编号升序排列（纯数字编号按数值升序，其余按字符串升序），保证与资源库「今日更新」展示顺序一致。

### 2. 更新标题拼装规则

先用 `clean_title_markers(item.name)` 清理 `#集数`/`#完结` 等后缀得到纯剧名 `title`（为空时跳过该条目）：
- `latest_episode is not None` 且 `not finished`：`f"{title}更新至{latest_episode}集"`
- `latest_episode is not None` 且 `finished`：`f"{title}更新至{latest_episode}集（已完结）"`
- `latest_episode is None` 且 `finished`：`f"{title}已完结全集"`
- `latest_episode is None` 且 `not finished`：`title`

### 3. 每小时扫描与配图预检

`worker.py` 每次主循环调用 `enqueue_auto_publish_scans(session, client, now)`：
1. 筛选满足 `enabled == True` 且用户仍具备有效付费权限（`can_use_paid_features(user, now)`）的配置。
2. 若 `last_scanned_at is None` 或 `now - last_scanned_at >= timedelta(minutes=scan_interval_minutes)`，开始本次扫描；无论是否扫出新资源，扫描结束时更新 `last_scanned_at = now`。
3. 检查前置条件（不满足时记录告警日志并跳过本次扫描，不阻塞其他用户）：
   - 至少存在可用微博账号（或已配置有效贴吧账号且开启 `auto_tieba`）；
   - 已配置配图网盘来源（`WeiboManjuImageSource`）且网盘账号有效。
4. 先读取一次配图根目录子文件夹列表（一次 `list_dir`），避免逐条重复列根目录。对于每条今日更新资源：
   - 构造 `dedup_key = f"{today_key}:{item.latest_episode if item.latest_episode is not None else 'none'}:{1 if item.finished else 0}"`；
   - 若已存在 `pending` / `running` / `sent` 的同 `(user_id, library_item_id, dedup_key)` 记录 → 跳过；
   - 检查配图根目录下是否存在 `prefix` 文件夹且其中至少有 1 张有效图片（`.jpg`/`.jpeg`/`.png`/`.gif`）；若无目录或无图片 → 跳过，不写入调度表，等待下小时再次检查。
5. 对通过检查的新增可发送资源列表计算 `scheduled_at`：
   - 查询该用户当前状态为 `pending` 的最晚一条 `scheduled_at`（记为 `tail_at`）；
   - 第 0 条：`slot = now`（若 `tail_at` 存在，则 `max(now, tail_at + timedelta(minutes=post_interval_minutes))`）；
   - 第 `i` 条（`i >= 1`）：`slot + timedelta(minutes=post_interval_minutes * i)`。
   - 这样既保证首批第 1 个立即发、后续严格间隔 10 分钟，又保证上小时尚未发完的队列与本小时新增资源顺延衔接、绝不重叠。

### 4. 到点出队与 `Job` 派发

`worker.py` 在扫描之后、常规 `Job` 执行之前调用 `dispatch_due_auto_publish(session, client, now)`：
1. 每次最多取 1 条 `status == "pending"` 且 `scheduled_at <= now` 的记录（按 `scheduled_at, id` 升序）。
2. 先将其置为 `running` 并 `commit()`，避免长耗时 AI/网盘请求期间被重复拾取。
3. 派发前实时检查最新状态：
   - 若配置不存在、`enabled == False` 或用户失去付费权限 → 置为 `cancelled`，`error = "自动发布已关闭"`。
   - 解析当前有效微博账号：
     - `account_mode == "all"`：取该用户所有 `status == "valid"` 的微博账号（按 `id` 排序）；
     - `account_mode == "selected"`：取 `weibo_account_ids_json` 中存在且 `status == "valid"` 的微博账号。
   - 若有效微博账号为空且 `not auto_tieba` → 置为 `failed`，`error = "无有效微博账号"`。
4. 调用现有 `create_manju_post_job(...)`：
   - `title = dispatch.title_snapshot`
   - `code = dispatch.prefix`
   - `account_ids = valid_weibo_ids`
   - `weibo_texts = None`（触发与发布页一致的豆包 AI 文案生成）
   - `auto_comment = config.auto_comment`
   - `auto_tieba = config.auto_tieba`
   - `tieba_account_id = config.tieba_account_id`
   - `tieba_forum = config.tieba_forum or None`
5. 成功创建后：`dispatch.job_id = job.id`，`dispatch.status = "sent"`，`dispatch.error = None`，提交事务；紧接着 `worker.py` 的常规消费逻辑会立刻运行这个 `weibo_post` `Job`。
6. 若调用 `create_manju_post_job` 抛出 `WeiboServiceError` 或其他异常：回滚未完成写入，将 `dispatch.status = "failed"`、`dispatch.error = str(error)[:500]`，提交后直接返回，**不影响 10 分钟后下一条资源的继续发送**。
7. 异常恢复：`reclaim_stale` 增加对超过阈值（例如 15 分钟）仍处于 `running` 状态的 dispatch 的回收，标记为 `failed`（`error = "worker 异常中断"`）。

### 5. 开关关闭与配置保存语义

- 用户通过接口保存配置将 `enabled` 从 `True` 改为 `False` 时，自动将该用户当前所有 `status == "pending"` 的调度条目置为 `cancelled`（`error = "用户关闭自动发布"`）。
- 用户重新开启 `enabled = True` 时，将 `last_scanned_at` 置为 `None`（或保持由后台下一轮循环立即触发一次检查），从而无需等待 1 小时即可开始检测今日尚未发送的资源。

## API 接口设计

在 `backend/app/api/routes/weibo.py`（或拆分为子路由并挂载于 `/api/weibo/manju/auto-publish`）提供以下接口，均需登录与 `_paid(user)` 校验：

1. `GET /api/weibo/manju/auto-publish`
   - 返回当前配置 `config`（`enabled`, `account_mode`, `weibo_account_ids`, `auto_comment`, `auto_tieba`, `tieba_account_id`, `tieba_forum`, `scan_interval_minutes`, `post_interval_minutes`, `last_scanned_at`）以及近期调度记录 `dispatches`（默认返回最近 50 条，按 `scheduled_at desc, id desc` 排序）。
2. `PUT /api/weibo/manju/auto-publish`
   - 校验：若开启 `enabled` 且无有效微博账号（当 `account_mode == "selected"` 时至少需选 1 个有效微博账号；或同时开启了 `auto_tieba` 并选定了有效贴吧账号与贴吧）；开启 `auto_tieba` 时校验贴吧账号有效性。
   - 保存配置并按规则处理开关关闭时的待发取消。
3. `POST /api/weibo/manju/auto-publish/scan`
   - 立即对当前用户执行一次扫描入队（沿用同一套扫描、配图预检、去重和 10 分钟排期逻辑），返回本次新增入队数量与跳过原因统计，以及最新调度列表。
4. `POST /api/weibo/manju/auto-publish/dispatches/{dispatch_id}/cancel`
   - 仅允许取消本人处于 `pending` 状态的调度记录。

## 前端界面设计

在 [WeiboPage.tsx](file:///Users/amumu/study/pan-tools/frontend/src/pages/WeiboPage.tsx) 的发布工作台顶部模式切换处新增第 3 个模式 Tab：**「定时自动发布」**（与「AI 自动发布」「手动发布」并列）：

1. **自动发布配置区**
   - 顶部总开关（开启 / 关闭）与规则说明条（每小时自动检测资源库今日更新；有多个资源时首个立即发、其余间隔 10 分钟发送；已发同集数不重复发；无对应编号配图目录自动跳过）。
   - **微博发布范围**：单选「全部有效微博账号」或「指定微博账号」（勾选具体账号）。
   - **发布选项**：复用现有开关样式提供「自动在评论区补充资源库网盘链接」和「同时发布到贴吧（贴吧账号 + 关注贴吧下拉）」。
   - 操作按钮：「保存配置」与「立即扫描一次」。
2. **调度队列与发送记录区**
   - 展示今日与近期自动调度列表：编号、更新标题、状态徽标（待发送 / 创建中 / 已派发 / 失败 / 已取消）、计划发送时间（`scheduled_at`）、失败或跳过说明。
   - 操作列：`pending` 条目提供「取消」按钮；已关联 `job_id` 的条目提供「查看任务详情」跳转至 `/jobs/{job_id}`。

## 测试规划

1. **单元测试（`backend/tests/test_weibo_auto_publish.py`）**：
   - 今日更新判定（今日新增带集数、今日集数变更、非今日更新过滤、纯编号排序）；
   - 标题拼装（更新未完结、更新已完结、新增带集数）；
   - 周期扫描频率控制（未满 60 分钟不重复扫描、满 60 分钟触发）；
   - 配图前置预检（无编号目录或目录无图时跳过且不落去重记录，补齐后下一小时可正常入队）；
   - 10 分钟排期与跨小时队尾顺延（10 个资源分别排在 +0/+10/…/+90 分钟；下小时新增 2 个资源接在队尾 +10/+20 分钟）；
   - 去重规则（同日同集数不重复发；同日集数再次递增如 90→91 可重新入队）；
   - 到点出队与异常隔离（创建 `weibo_post` `Job`、`account_mode == "all"` 与 `"selected"`、单个失败不影响后续队列、关闭开关取消 `pending` 条目、超时 `running` 回收）。
2. **API 集成测试**：
   - `GET/PUT /api/weibo/manju/auto-publish` 权限与参数校验；
   - `POST /scan` 与 `POST /dispatches/{id}/cancel` 状态流转验证。
3. **前端构建与类型检查**：
   - `frontend` 执行 `npm run build`（含 TypeScript 编译校验）确保无类型或打包错误。
