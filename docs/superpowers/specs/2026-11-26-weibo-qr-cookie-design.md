# 微博扫码绑定与 Cookie 发博设计

日期：2026-11-26  
状态：待审  
取代：`2026-11-26-weibo-multi-post-design.md` 中的 OAuth2 绑定方案；发博能力目标不变。

## 背景

开放平台个人创应用 / 拿 App Key 门槛升高，现有 OAuth2 路径难以落地。改为非官方扫码登录，用 Cookie 绑定多账号并批量发博。阅读量监控仍为后续独立子项目。

## 目标

- 扫码绑定多个微博账号（对齐网盘账号扫码交互）
- 文字 + 图片（最多 9 张）发博
- 一次勾选多账号，同一内容各发一条
- 走现有 `jobs` / `job_items` + `app.worker`
- 登录失效：发博失败标过期 + 列表「检测状态」
- 彻底移除开放平台 OAuth（配置、回调、相关文案）

## 非目标

- 粘贴 Cookie 绑定
- 保留 OAuth 作为备用入口
- 微博文章阅读量监控
- 定时发送、评论、转发、超话、视频微博
- 无头浏览器（Playwright）扫码

## 约束

- 扫码与发博均依赖非官方网页/移动端接口，改版需跟修；实现时锁定一套端点并在测试中 mock
- Cookie 无固定过期时间；以探测接口与发博结果判定 `valid` / `expired`
- 连续两条相同正文可能被拒（沿用既有业务提示）
- 仅付费用户可用

## 架构

```
前端「微博」页
  ├─ 扫码绑定 → POST /api/weibo/login → 二维码 → 轮询 → upsert weibo_accounts
  ├─ 检测状态 → POST /api/weibo/accounts/{id}/check
  └─ 发博表单 → POST /api/weibo/posts → Job(weibo_post) + JobItems
                                              ↓
                                         app.worker
                                              ↓
                                    Cookie + 非官方发博接口
```

内存登录会话（对齐 `baidu_login_sessions`），不落临时表。

## 数据模型

### `weibo_accounts`

| 字段 | 说明 |
|------|------|
| id | 主键 |
| user_id | pan-tools 用户 |
| weibo_uid | 微博 UID，用户内唯一 |
| screen_name | 昵称 |
| avatar_url | 头像 |
| cookie_ciphertext | Fernet 加密 Cookie（由 `access_token_ciphertext` 迁移改名） |
| status | `valid` / `expired` |
| created_at / updated_at | |

删除字段：`expires_at`（Cookie 无可靠固定过期点）。

同一 `user_id + weibo_uid` 再次扫码则 upsert Cookie / 昵称 / 头像，并置 `valid`。

迁移：新 alembic 改列并去掉 `expires_at`；既有 OAuth token 行无法转换为 Cookie，**迁移时清空 `weibo_accounts` 或整表数据作废**，用户重新扫码。

### 任务

- `Job.type = weibo_post` 不变
- 一次提交一个 Job；每个目标微博账号一条 `JobItem`
- 文案与图片任务级共享；图片存现有临时/上传目录
- `JobItem.result`：成功时存微博 id / 链接等 JSON；`error`：失败原因

解绑：删除 `weibo_accounts` 行；历史 Job/Item 保留。

## 扫码绑定

对齐网盘：

| 方法 | 路径 | 说明 |
|------|------|------|
| POST | `/api/weibo/login` | 创建扫码会话；可选 `account_id` 用于过期账号重绑 |
| GET | `/api/weibo/login/{session_id}/qrcode` | 二维码图片 |
| GET | `/api/weibo/login/{session_id}` | 轮询：`pending` / `ready` / `expired`；`ready` 时已 upsert 账号 |

实现要点：

- `weibo_login.start_qr` / `poll_qr`（通行证或移动端扫码，实现期锁定）
- `ready` 时用 Cookie 拉取 UID / 昵称 / 头像再写库
- 会话超时 → `expired`，前端提示重新发起
- 仅付费；未付费 403

删除：

- `GET /api/weibo/oauth/start`、`GET /api/weibo/oauth/callback`
- `weibo_oauth`、adapter 内授权 URL / 换 token
- 环境变量 `WEIBO_APP_KEY`、`WEIBO_APP_SECRET`、`WEIBO_REDIRECT_URI`、`WEIBO_RIP`

## 发博与状态检测

| 方法 | 路径 | 说明 |
|------|------|------|
| GET | `/api/weibo/accounts` | 账号列表 |
| POST | `/api/weibo/accounts/{id}/check` | 用 Cookie 拉当前用户；成功 → `valid`，失败 → `expired` |
| DELETE | `/api/weibo/accounts/{id}` | 解绑 |
| POST | `/api/weibo/posts` | multipart：`account_ids`、`text`、`images[]` → 创建 job |

Worker：

- 解密 Cookie，调用非官方发博（纯文字 / 单图 / 多图≤9：先传图拿 `pic_id` 再发文，或等价组合接口）
- 登录失效 → `WeiboApiError(expired=True)` → 该 item 失败、账号标 `expired`；同批其他账号继续
- 入队或执行时已 `expired` 的账号：item 失败，文案「请重新扫码」
- 不再使用 `access_token` / `rip`

## 前端

- 绑定：扫码弹层（二维码 + 轮询），过期账号「重新扫码」
- 列表：昵称、状态、检测状态、解绑
- 发博区：多选有效账号、文案、图片预览（≤9）、发送 → 执行记录
- 去掉 OAuth 跳转与 `?bound=` / 开放平台提示；过期文案统一为「请重新扫码」
- 非付费：升级提示

## 错误与边界

- 扫码服务不可用：502，提示稍后重试
- Cookie 失效：账号 `expired`，引导重新扫码
- 图片格式限 jpg/png/gif；单张大小按所选发博接口限制校验
- 空账号列表，或空文案且无图：422
- 非官方接口变更：集中在 adapter / `weibo_login`，测试用 mock 隔离

## 测试要点

- 扫码 poll mock → `ready` 后账号入库（含 upsert）
- `check`：有效保持/恢复 `valid`，无效标 `expired`
- 创建 `weibo_post` 时 item 数 = 账号数
- worker：纯文字 / 单图 / 多图路径 HTTP mock 成功与失败
- 过期 Cookie 发博失败且不拖死整批
- 非付费 403
- OAuth 路由与 `WEIBO_*` 配置不再存在

## 后续（不在本规格）

- 阅读量监控
- 定时发送
- 粘贴 Cookie 兜底
- 视频微博 / 超话
