# 网盘账号解绑设计

日期：2026-11-19

## 背景

网盘账号页支持绑定与重新登录，但不支持解绑。用户无法移除不再使用的账号，也无法释放绑定名额。

## 目标

- 用户可在账号页解绑自己的某个网盘账号
- 解绑为硬删除：账号及其本站关联历史一并清除
- 不触碰网盘云端文件

## 非目标

- 软删除 / 归档账号
- 仅清空 cookie 而保留账号行
- 批量解绑
- 修改数据库外键为 `ON DELETE CASCADE`

## 方案

采用应用层显式级联删除：`DELETE /api/accounts/{account_id}`。

### 接口

- 方法/路径：`DELETE /api/accounts/{account_id}`
- 鉴权：当前登录用户；仅可删 `user_id` 匹配的账号
- 不存在或不属于当前用户：`404`，文案「账号不存在」
- 成功：`{ "ok": true }`，绑定名额立即释放（`count_valid` 不再计入）

### 删除顺序

按外键依赖从子到父删除该 `account_id` 相关行，最后删除 `pan_accounts`：

1. `share_stat_snapshots`
2. `share_links`
3. `account_stat_days`
4. `job_items`（属于该账号下的 `jobs`）
5. `jobs`
6. `download_tasks`
7. `upload_tasks`
8. `linked_rename_members`
9. `library_sync_sources`
10. `pan_accounts`

进行中的任务一并删除，不因 `running` 拒绝解绑。

实现放在 `crud/accounts` 或小型 service 函数中，路由层只做归属校验与调用，避免在路由里堆删除逻辑。

### 前端

- `AccountsPage` 每个账号卡片增加「解绑」按钮（次要样式，与「重新登录」并列）
- 点击后 `window.confirm`（或同等确认）：说明将删除相关任务与统计且不可恢复
- 确认后调用 `api.unbindAccount(id)`（或同名方法），成功刷新列表，失败展示错误

### 测试

- 解绑本人账号成功，列表不再包含该账号
- 账号下存在 job / share 等关联数据时，解绑后关联行清空且无 FK 错误
- 解绑不存在或非本人账号返回 404

## 风险

- Worker 正在执行该账号任务时，删账号后后续步骤可能失败；可接受，任务行已删除，不会长期占队列
- 确认文案需明确「不可恢复」，避免误触
