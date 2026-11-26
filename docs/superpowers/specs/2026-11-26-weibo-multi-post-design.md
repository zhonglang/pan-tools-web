# 微博多账号发博设计

日期：2026-11-26  
状态：已取代（见 `2026-11-26-weibo-qr-cookie-design.md`）

## 背景

需要在 pan-tools 中支持绑定多个微博账号，并用同一套文案/图片向勾选账号批量发博。阅读量监控为后续独立子项目，本规格不包含。

## 目标

- 系统级微博开放平台应用（OAuth2）绑定多个微博账号
- 文字 + 图片（最多 9 张）发博
- 一次勾选多账号，同一内容各发一条
- 走现有 `jobs` / `job_items` + `app.worker`，结果可在执行记录查看

## 非目标

- 微博文章阅读量监控
- 定时发送、评论、转发、超话、视频微博
- 用户自备 App Key/Secret
- Cookie / 扫码登录（本阶段仅 OAuth2）

## 约束（微博 API）

- 授权：`oauth2/authorize` → `oauth2/access_token`；回调 `redirect_uri` 须与开放平台配置一致
- 发文字：`POST statuses/update.json`（可 `is_longtext=1`）；必填 `access_token`、`status`、`rip`
- 单图：`POST statuses/upload.json`（multipart `pic`）
- 多图：先上传拿 `pic_id`，再 `statuses/upload_url_text`（`pic_id` 逗号分隔，最多 9）
- 未审核应用：仅创建者 + 最多 15 个测试账号可授权；token 有效期约 24 小时
- 已审核网页应用：token 有效期通常 ≥ 30 天；过期需重新授权
- 连续两条相同正文会被拒（40025）

## 架构

```
前端「微博」页
  ├─ 授权绑定 → /api/weibo/oauth/start → 微博授权页 → /api/weibo/oauth/callback
  └─ 发博表单 → POST /api/weibo/posts → Job(weibo_post) + JobItems
                                              ↓
                                         app.worker
                                              ↓
                                    微博 statuses/* API
```

系统配置（环境变量）：`WEIBO_APP_KEY`、`WEIBO_APP_SECRET`、`WEIBO_REDIRECT_URI`；可选 `WEIBO_RIP`（上报 IP，缺省取本机出口或请求方 IP 策略需在实现时固定一种）。

付费：仅付费用户可用（与数据概览一致）。

## 数据模型

### `weibo_accounts`

| 字段 | 说明 |
|------|------|
| id | 主键 |
| user_id | pan-tools 用户 |
| weibo_uid | 微博 UID，用户内唯一 |
| screen_name | 昵称 |
| avatar_url | 头像 |
| access_token | Fernet 加密存储 |
| expires_at | token 过期时间 |
| status | `valid` / `expired` |
| created_at / updated_at | |

同一 `user_id + weibo_uid` 再次授权则更新 token，不新建行。

### 任务

- `Job.type = weibo_post`
- 一次提交一个 Job；每个目标微博账号一条 `JobItem`
- 文案与图片为任务级共享；图片存本地临时目录或现有上传目录，路径记在 Job（如 `directory` / 扩展字段 / 关联表，实现时选最小改动方案）
- `JobItem.result`：成功时存微博 id / 链接 JSON；`error`：失败原因

解绑账号：删除 `weibo_accounts` 行；历史 Job/Item 保留（可快照昵称到 item 或 job 标签）。

## 接口

| 方法 | 路径 | 说明 |
|------|------|------|
| GET | `/api/weibo/accounts` | 当前用户微博账号列表 |
| GET | `/api/weibo/oauth/start` | 返回 `{ authorize_url }`，`state` 绑定用户会话 |
| GET | `/api/weibo/oauth/callback` | 换 token、写库，重定向前端账号页 |
| DELETE | `/api/weibo/accounts/{id}` | 解绑 |
| POST | `/api/weibo/posts` | multipart：`account_ids`、`text`、`images[]` → 创建 job |

Worker：在 `JOB_TYPES` 增加 `weibo_post`；执行时跳过/失败已过期账号并提示重新授权。

## 前端

- 侧栏新增「微博」
- 上：账号列表（授权 / 重新授权 / 解绑）
- 下：多选账号、文案、图片预览（≤9）、发送 → 跳转执行记录详情
- 执行记录增加类型「发微博」
- 非付费：升级提示

## 错误与边界

- 未配置 App Key：绑定接口返回明确错误
- `redirect_uri_mismatch`：配置文档说明
- token 过期：账号标 `expired`，发博 item 失败文案引导重新授权
- 图片格式限 jpg/png/gif；单张大小按微博限制（实现时校验）
- 空账号列表或空文案且无图：422

## 测试要点

- OAuth callback 用 mock 换 token 后写入账号
- 创建 weibo_post job 时 item 数 = 账号数
- worker 对纯文字 / 单图路径的 HTTP mock 成功与失败
- 过期 token 发博失败且不拖死整批（其他账号可继续）
- 非付费 403

## 后续（不在本规格）

- 阅读量监控（商业 API 或页面抓取）
- 定时发送、多图上传接口权限细调、refresh_token（若开放）
