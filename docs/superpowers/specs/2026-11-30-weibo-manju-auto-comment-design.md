# 自动发博后评论网盘链接

日期：2026-11-30  
状态：已定稿

## 背景

自动发博（漫剧）已支持按资源编号配图。运营需要在发博成功后，用同一账号自动评论网盘链接，方便读者取资源。

## 目标

- 仅「自动发博」路径；填写资源编号后，发博成功即自动评论
- 未填编号：不评论
- 评论文案来自本用户资源库该编号的网盘链接，格式固定为：

```text
渡：{baidu_url}
跨：{quark_url}
汛：{xunlei_url}
```

- 有链接才输出对应行；三行皆空或找不到编号：跳过评论，结果记警告
- 每个账号评论自己刚发出的微博
- 评论失败不推翻已成功发博（`result.comment_error`）

## 非目标

- 跨账号互评、定时评论、手动发博自动评论
- 豆包生成评论
- 修改 library-portal 复制文案逻辑

## 行为

| 条件 | 行为 |
|------|------|
| 无资源编号 | 不评论 |
| 有编号且至少一条链接 | 发博成功后评论拼好的文案 |
| 有编号但无条目/无链接 | 不评论；`result.comment_skipped` 警告 |
| 评论接口失败 | 条目仍 `succeeded`；`result.comment_error` |

## 实现

1. 创建 manju 任务时按 `prefix`（含数字等价）查 `library_items`，拼 `comment`；写入 `JobItem.input_text`（含 `comment` / `comment_expected`）
2. `weibo` adapter 增加 Cookie 评论（优先 `weibo.com` Ajax，失败可回退 `m.weibo.cn`）
3. `execute_weibo_post` 在 `publish_status` 成功后按需 `create_comment`，结果写入 `comment_id` / `comment_error` / `comment_skipped`
4. 前端资源编号旁提示：填写后自动评论渡/跨/汛

## 测试

- 拼文案：全有 / 缺盘 / 全空 / 编号不存在
- 执行：发博后调用评论；评论失败仍成功且带 `comment_error`
