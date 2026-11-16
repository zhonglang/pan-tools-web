# 贴吧浏览量监控设计

日期：2026-11-16

为登录用户提供「百度贴吧」作者作品浏览量监控：维护作者列表、展示帖子当前浏览量与相对昨日日增，并在每天凌晨将「前一天最终浏览量」落库。本期不做采集、不做导入资源库。

## 1. 目标与非目标

### 目标

- 登录用户各自维护监控作者（互不可见）
- 支持用贴吧主页 / 个人中心 URL、用户名、UID 添加作者
- 作品列表展示：标题、帖子链接、当前浏览量、相对昨日日增（有昨日快照时）
- 每天上海时区凌晨窗口自动抓取，写入 **统计日 = 昨天** 的每帖一行浏览量
- 页面可手动「刷新作品」更新当前浏览量与作品元数据
- 侧栏新增「贴吧监控」，页面布局对齐既有截图中的作品区（去掉采集相关）

### 非目标

- 帖子采集、网盘链接提取、写入资源库
- 贴吧账号登录 / Cookie
- 浏览量趋势图 / 多日图表（表结构按日存，UI 本期只展示当前与日增）
- 非百度贴吧的其它站点
- 向任意历史日期补写接口（仅凌晨日结任务写昨日行）

## 2. 架构

复用现有 Job + worker 队列（与 transfer / share / sync 并列）。

| 层 | 职责 |
|----|------|
| `adapters/tieba.py` | 无登录 HTTP 抓取与解析：解析作者、分页拉帖、读浏览量 |
| `services/tieba.py` | 作者 CRUD、帖子列表查询、日快照 upsert、enqueue / execute |
| `Job.type = "tieba_sync"` | 凌晨日结任务；`account_id` 为空；`directory` 标识作者 |
| 前端 `/tieba` | 作者切换 + 作品表 + 刷新 |

```text
用户添加作者 → TiebaAuthor
手动刷新 / 凌晨 tieba_sync → adapter 抓取
                → 更新 TiebaPost（当前值）
凌晨任务另 → upsert TiebaPostViewDay(stat_date=昨天)
列表 API → 当前浏览量 + 昨日行 → 日增
```

## 3. 数据模型

均按 `user_id`（作者表）隔离；删作者级联删帖子与日表。

### TiebaAuthor

| 字段 | 说明 |
|------|------|
| `user_id` | 所属登录用户 |
| `tieba_uid` | 贴吧用户数字 ID（规范化后唯一键，与 `user_id` 组合唯一） |
| `name` | 展示名 |
| `home_url` | 规范化主页 URL |
| `avatar_url` | 可选 |
| `last_synced_at` | 最近一次成功抓取时间 |

### TiebaPost

| 字段 | 说明 |
|------|------|
| `author_id` | FK → TiebaAuthor |
| `tid` | 帖子 ID（与 `author_id` 组合唯一） |
| `title` | 标题 |
| `url` | 帖子 URL |
| `view_count` | **当前**浏览量（手动刷新与日结都会更新） |
| `last_seen_at` | 最近一次在抓取结果中出现的时间 |

### TiebaPostViewDay

| 字段 | 说明 |
|------|------|
| `post_id` | FK → TiebaPost |
| `stat_date` | 统计日（date，上海日历日） |
| `view_count` | 该日最终浏览量 |
| 唯一约束 | `(post_id, stat_date)` |

日增（列表计算，不落库）：`current_view_count - yesterday.view_count`；无昨日行则为 `null`。

### Job 适配

现有 `Job.account_id` 非空且指向网盘账号。本期：

- `account_id` 改为 **可空**
- `tieba_sync`：`account_id = NULL`，`directory = "tieba-author:{id}"`，`directory_label` = 作者名（便于执行记录展示）
- `type` 长度足够容纳 `tieba_sync`（现有 `String(16)`）

网盘类 Job 行为不变，仍必须带 `account_id`。

## 4. 抓取与调度

### 解析作者

输入 `query`（URL | 用户名 | UID）→ 得到 `tieba_uid`、`name`、`home_url`。失败返回明确中文错误（无效输入 / 用户不存在 / 页面结构变化）。

### 抓取作品

- 拉作者公开帖列表，分页直到没有更多
- 软上限：单作者最多保留 / 同步 **500** 帖（超出按列表默认排序截断，防止失控）；「加载全部」与刷新共用该上限
- 每帖：`tid`、标题、URL、浏览量
- 无登录；合理请求间隔与 UA；有限次重试；整作者失败则 Job 记 `error`，不写部分日表（允许已更新的 `TiebaPost` 当前值保留——以「日表事务按作者一次提交」为准：日表要么该作者本次全部 upsert 成功，要么回滚日表写入；帖子当前值可在成功分页后增量更新）

**日表一致性约定：** 单个 `tieba_sync` Job 对一个作者：抓取全部成功后，再批量 upsert 该作者所有帖的昨日 `TiebaPostViewDay`；中途失败不写/回滚本次日表变更，Job 标记失败便于次日或窗口内重试（同窗口去重见下）。

### 凌晨日结

- 复用 `in_previous_day_window`（上海时区 0 点窗口，与网盘 `enqueue_daily_syncs` 一致）
- `enqueue_tieba_daily`：遍历所有有 `TiebaAuthor` 的用户；每位作者在「当日 0 点起」最多 1 条 `tieba_sync`（用 `directory` + `created_at >= day_start` 去重）
- 执行时：`stat_date = 上海昨天`；抓取后更新 `TiebaPost`，再 upsert `TiebaPostViewDay`
- 新帖：先建 `TiebaPost`；若无更早昨日行，日增为 `null` 属正常
- 权限：所有登录用户可用（含日结入队）。不套用网盘 `can_use_paid_features` 门闸；无作者则无需入队

### 手动刷新

- `POST .../refresh`：抓取并更新 `TiebaPost` 当前值与元数据，**不写** `TiebaPostViewDay`
- 优先同步执行以便 UI 立刻有数；若实现上易超时，可改为入队非日结刷新任务并返回 `job_id`（目录可用 `tieba-refresh:{id}`，且仍不写日表）。首版以同步为主，超时策略在实现计划中定。

## 5. API

前缀建议 `/api/tieba`，均需登录；只读写当前用户数据。

| 方法 | 路径 | 说明 |
|------|------|------|
| GET | `/authors` | 当前用户作者列表 |
| POST | `/authors` | body: `{ "query": "..." }` 添加 |
| DELETE | `/authors/{id}` | 删除（级联） |
| GET | `/authors/{id}/posts` | 作品列表；含 `view_count`、`yesterday_view_count`、`delta`、`url`；默认按 `view_count` 降序 |
| POST | `/authors/{id}/refresh` | 手动刷新（不写日表） |

日结仅 worker 内部：`enqueue_tieba_daily` + `execute_tieba_sync`。

## 6. UI

- 路由 `/tieba`；`AppShell` 菜单项「贴吧监控」
- 左栏：作者列表、添加入口、切换作者
- 右栏：作品表（标题链到贴吧、浏览量、日增）；「刷新作品」；「加载全部」= 按软上限拉全并展示已入库帖
- 不出现「采集」按钮或采集相关文案
- 执行记录页可看到 `tieba_sync` 任务（无网盘账号列或显示为 —）

## 7. 错误处理

- 添加解析失败、抓取失败、限流、页面结构变化：API / Job 返回可读中文
- 刷新失败不删除已有 `TiebaPost` / 日表
- 删除作者不可恢复（前端需确认）

## 8. 测试

- 作者 `query` 解析（URL / 用户名 / UID）fixture
- `TiebaPostViewDay` upsert 唯一键；`stat_date` 为昨天
- enqueue：窗口内每作者一天一单；窗外不入队；重复调用不重复入队
- 手动 refresh 不写日表
- API 用户隔离
- adapter 使用 HTML/JSON fixture，默认不打真网

## 9. 实现顺序（供计划拆分）

1. 模型 + `Job.account_id` 可空迁移
2. tieba adapter（fixture 测试）
3. service：CRUD、refresh、日结 enqueue/execute
4. worker 接入 `tieba_sync`
5. API 路由
6. 前端页面与导航
7. 端到端：添加作者 → 刷新 →（模拟窗口）日结 → 列表日增
