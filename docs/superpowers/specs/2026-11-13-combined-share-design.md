# 合并分享设计

日期：2026-11-13

在转存分享页的「分享已选」中新增一种分享方式：多个已选项合并为 **一条** 分享链接。保留现有「每个选项一条链接」的行为。

## 1. 交互

点「分享已选」仍打开现有分享弹窗，并增加「分享方式」：

| 选项 | 含义 | 默认 |
|------|------|------|
| 逐个分享 | 每个已选项各自一条链接（现状） | 是 |
| 合并成一个链接 | 全部已选项合为一条链接 | 否 |

其余设置不变：公开/私密、有效期、提取码（百度/夸克/迅雷现有规则照旧）。

### 合并标题

- 多项：`{第一个已选项名称}等{N}个文件`，例如 `013 沉溺游戏等3个文件`
- 「第一个」按当前勾选列表顺序（与提交 `targets` 顺序一致）
- 仅 1 项：用该项原名，不加「等 1 个文件」

### 结果

成功后仍跳转任务详情页。

- 逐个：任务内 N 条 `JobItem`，N 条 `ShareLink`（与现在相同）
- 合并：任务内 **1** 条 `JobItem`，成功后 **1** 条 `ShareLink`；导出表格也只有一行

## 2. API

扩展 `POST /api/shares` 的 `ShareBatchIn`：

```text
mode: "separate" | "combined"   # 默认 "separate"，旧客户端不传则行为不变
```

- `targets`：仍为当前目录下已选文件/文件夹列表，校验规则不变
- `mode=separate`：`reserve_shares(..., len(targets))`，每项一个 JobItem（现状）
- `mode=combined`：
  - 至少 1 个 target
  - `reserve_shares(..., 1)`
  - 只创建 **一个** JobItem；`input_text` 携带全部 targets 与统一的 password/period，以及合并后的 `name`（标题）

## 3. Worker / 适配器

### JobItem 载荷（combined）

```json
{
  "mode": "combined",
  "name": "013 沉溺游戏等3个文件",
  "password": "ab12",
  "period": "0",
  "targets": [
    {"fs_id": 1, "path": "/...", "name": "013 沉溺游戏"},
    {"fs_id": 2, "path": "/...", "name": "014 触不可及"}
  ]
}
```

`separate` 项保持现有单对象结构（无 `mode` 或等价于单文件），worker 按是否含多 target / `mode` 分支。

### 适配器

三个网盘的分享接口本就接收 id 数组，扩展为支持多个 id 一次分享：

| 网盘 | 字段 | 说明 |
|------|------|------|
| 百度 | `fid_list` | 传入全部 `fs_id`；缺 fs_id 的项失败（与现单条一致） |
| 夸克 | `fid_list` | 由 path 解析 fid，`title` 用合并标题 |
| 迅雷 | `file_ids` | 由 path 解析 fid，`title` 用合并标题 |

单条 `create_share` 可改为内部调用「多 id」实现（长度为 1），避免两套逻辑。

写入 `ShareLink` 时：

- `name` = 合并标题
- `path` = 第一个 target 的 path（便于溯源；不做多 path 拼接）
- `url` / `password` = 网盘返回值

## 4. 前端

- `api.createShare` 增加 `mode` 参数
- 分享弹窗增加「分享方式」单选，默认「逐个分享」
- 提交时带上 `mode`；合并时仍传完整 `targets`，标题由后端生成（前端可不传 title，避免两端规则漂移）

## 5. 非目标

- 不新增顶部独立按钮
- 不记住上次分享方式
- 不改单文件行内「分享」
- 不改变提取码/有效期/公开私密的网盘差异

## 6. 测试要点

- `mode` 缺省或 `separate`：行为与现网一致（N 项配额、N 条结果）
- `combined`：配额 1；百度/夸克/迅雷 mock 一次请求含多个 id；ShareLink 标题符合命名规则
- 仅 1 项 + combined：标题为原名
- 不能分享非当前目录项、根目录等现有校验仍生效
