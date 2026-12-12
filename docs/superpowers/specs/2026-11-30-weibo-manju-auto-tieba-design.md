# 漫剧自动发贴吧

日期：2026-11-30  
状态：已定稿（吧名改为账号关注列表）

## 背景

漫剧自动发博可可选地同步发贴吧（含配图与网盘评论）。目标吧不能用手填/系统默认吧名，必须来自**当前贴吧发帖账号已关注的吧**。

## 已确认决策

1. 单独贴吧发帖账号绑定（百度通行证扫码）
2. **目标吧 = 该账号关注列表；默认第一项；用户可下拉改选**（去掉系统默认吧名）
3. 「同时发贴吧」开关默认关闭
4. 配图复用第一个微博账号已抽到的图
5. 评论与微博一致：渡/跨/汛（有编号才期望评论）

## 行为

| 条件 | 行为 |
|------|------|
| 开关关 | 不创建贴吧 JobItem |
| 开关开且无有效贴吧账号 | 创建任务时报错 |
| 开关开且关注列表为空 | 创建任务时报错 |
| 传了 `tieba_forum` 但不在关注列表 | 创建任务时报错 |
| 未传 `tieba_forum` | 服务端取关注列表第一项 |
| 有编号且微博首账号有图 | 贴吧用同一批图 |
| 评论失败 | 帖子仍成功；`comment_error` |

## 接口

- `GET /api/tieba/accounts/{id}/forums` → `{ forums: [{ name, fid }] }`
  - 优先 `mo/q/newmoindex` 的 `like_forum`，失败再走客户端 `c/f/forum/like`
- 漫剧创建：`auto_tieba`、`tieba_account_id`、`tieba_forum`（可选，须属于关注列表）
- **已移除** `GET/PUT /api/settings/weibo-manju-tieba-forum`

## 前端

- 勾选「同时发贴吧」后：选账号 → 拉取关注吧下拉 → 默认第一项
- 设置页不再出现「默认贴吧名」

## 任务 payload

```json
{
  "channel": "tieba",
  "tieba_account_id": 1,
  "forum": "ai漫剧",
  "title": "...",
  "text": "...",
  "image_account_id": 123,
  "comment": "...",
  "comment_expected": true
}
```
