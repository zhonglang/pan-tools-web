# 漫剧微博文案生成与发博设计

日期：2026-11-26  
状态：待审

## 背景

运营主要发 AI 漫剧更新资源。现有微博能力是手写文案 + 手动选图。需要：根据「更新标题」调豆包生成多条差异化微博文案，按编号从本地图库为每个账号随机抽图，并顺带生成贴吧文案供后续使用。

## 目标

- 输入标题（如 `朝朝入梦更新至90集`）+ 可选资源编号 + 勾选微博账号
- 调用豆包，按账号数 N 生成 N 条微博文案 + 1 组贴吧（标题 + 正文）
- 有编号：每个账号各自从系统配置的配图网盘目录 `{根目录}/{编号}` 随机抽最多 3 张图并下载（不足则全用；0 张当无图）；无编号：纯文字
- 默认「生成并发送」；支持「仅生成预览」后改文案再发
- 提示词在「系统配置」全局可编辑
- 贴吧结果入库保存；可选自动发贴吧见 `2026-11-30-weibo-manju-auto-tieba-design.md`

## 非目标

- （已实现）自动发贴吧 — 见独立规格
- 管理后台配置豆包 Key / 图片根路径（仅 `.env`）
- 编号自动补零；目录名必须与输入编号完全一致
- 替换或删除现有手写发博能力

## 配置

### 环境变量

| 变量 | 说明 |
|------|------|
| `DOUBAO_API_KEY` | 火山方舟 API Key |
| `DOUBAO_BASE_URL` | 默认 `https://ark.cn-beijing.volces.com/api/v3` |
| `DOUBAO_MODEL` | 模型 / 推理接入点 ID |
| （已废弃）`WEIBO_MANJU_IMAGE_ROOT` | 改为用户级配图网盘目录配置 |

### 全局提示词

- 存库（系统级单行配置，如 `app_settings` 或专用表一列）
- 默认文案为运营提供的规则，并明确：**微博条数 = 本次勾选账号数 N**（不再写死 2 条）
- `GET/PUT /api/settings/weibo-manju-prompt`；前端「系统配置」页编辑保存
- 仅付费用户可读写（与微博能力一致）

## 主流程

```
微博页「漫剧发博」
  ├─ 仅生成预览 → POST /api/weibo/manju/generate
  │                 → 展示 N 条可编辑微博 + 贴吧只读
  └─ 生成并发送 / 按预览发送 → POST /api/weibo/manju/posts
                                → 豆包（若未带 texts）
                                → 每账号抽图 → Job(weibo_post) + JobItems
                                → 写入 weibo_manju_runs（含贴吧）
                                → worker 按账号文案与子目录图片发博
```

文案与账号：按勾选顺序 1 对 1。  
图片：每账号独立随机抽样（不共享同一抽签结果）。

## 数据模型

### 提示词配置

最小实现：表 `app_settings(key primary, value text)`，键 `weibo_manju_prompt`；或单表 `weibo_manju_settings` 仅一行。实现时选与项目习惯最接近的一种。

### `weibo_manju_runs`

| 字段 | 说明 |
|------|------|
| id | 主键 |
| user_id | 用户 |
| job_id | 关联发博 Job（预览未发送可为 null） |
| title | 用户输入标题 |
| code | 编号，可空 |
| tieba_title / tieba_body | 贴吧产出 |
| weibo_texts_json | 生成的微博文案列表（快照） |
| created_at | |

### 发博 Job

- `Job.type = weibo_post`（沿用）
- 媒体根：`data/weibo_uploads/<job_key>/`
- 每账号图片：`<job_key>/<account_id>/` 下文件
- `JobItem.input_text`：`{"weibo_account_id", "text"}`（每条文案不同）
- Worker：按 item 的 account_id 读对应子目录图片；无文件则纯文字。兼容旧任务：若无子目录则回退读 `<job_key>/` 根下文件（旧手写发博）

## 接口

| 方法 | 路径 | 说明 |
|------|------|------|
| GET | `/api/settings/weibo-manju-prompt` | `{ prompt }` |
| PUT | `/api/settings/weibo-manju-prompt` | `{ prompt }` |
| POST | `/api/weibo/manju/generate` | `{ title, account_count }` → `{ weibo_texts, tieba: { title, body } }` |
| POST | `/api/weibo/manju/posts` | `{ title, code?, account_ids, weibo_texts? }` → `JobOut`；缺 texts 则先生成 |

均需付费。未配置豆包或（有编号时）未配置图片根路径 → 422 明确文案。

## 豆包调用

- `POST {DOUBAO_BASE_URL}/chat/completions`
- Header：`Authorization: Bearer {DOUBAO_API_KEY}`
- Body：`model`、`messages`：system=全局提示词；user=标题 + 要求产出 N 条微博与 1 组贴吧，并 **严格输出 JSON**：

```json
{
  "weibo": ["文案1", "文案2"],
  "tieba": { "title": "...", "body": "..." }
}
```

- `weibo.length < N` → 422；`> N` → 只取前 N 条
- 解析失败（非 JSON / 缺字段）→ 422「文案生成失败，请重试」
- 可用 `extra_body.thinking.type=disabled`（若模型支持）降低延迟；实现时按所选模型兼容

## 图片抽样

- 路径：`Path(WEIBO_MANJU_IMAGE_ROOT) / code`（`code` 原样，不做补零）
- 目录不存在 → 422「找不到编号对应的图片目录」
- 收录扩展名：jpg/jpeg/png/gif（大小写不敏感）
- `random.sample` 最多 3 张；不足则全部；0 张当该账号无图发送
- 复制到任务上传目录后再发，不直接改动资源库文件

## 前端

### 系统配置

- 「漫剧文案提示词」textarea + 保存

### 微博页

- 区块「漫剧发博」：标题、编号、账号多选
- 「生成并发送」「仅生成预览」
- 预览：N 条微博可编辑；贴吧只读 + 说明本期不发送
- 预览后「按当前文案发送」
- 保留现有手写发博与扫码绑定

## 错误与边界

- 未选账号 / 空标题：422
- 豆包超时或 HTTP 错误：502/422 可读信息
- 连续相同正文被微博拒绝：沿用现有 item 失败，不拖死其他账号
- 预览生成的贴吧：若不发送也可选写入 `weibo_manju_runs(job_id=null)`，或仅在真正发博时写入；**实现选定：仅在创建发博 Job 时写入 run**；纯预览不落库（避免垃圾数据）

## 测试要点

- 提示词读写
- generate：mock 豆包返回 N 条与贴吧；N 不足报错
- posts：无编号不建图片子目录；有编号 mock 目录抽图且每账号文件不同（seed 可测）
- worker：子目录图片按账号加载；旧 job 根目录回退仍可用
- 非付费 403；缺 Key 422

## 后续（不在本期）

- 自动发贴吧
- 编号补零、图库管理 UI
- 提示词按用户隔离
