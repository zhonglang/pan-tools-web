# 漫剧微博文案生成与发博 Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 用户输入漫剧更新标题与可选编号，用豆包按账号数生成差异化微博文案（及贴吧快照），按编号为每账号随机抽图并入队发博。

**Architecture:** 火山方舟 OpenAI 兼容 Chat Completions；全局提示词存 `app_settings`；图片根路径与豆包凭证在 `.env`；`POST /api/weibo/manju/generate|posts`；发博仍 `weibo_post`，每账号独立文案与 `uploads/<job>/<account_id>/` 图片；`weibo_manju_runs` 存贴吧快照。

**Tech Stack:** FastAPI、SQLAlchemy、Alembic、httpx、React；豆包 `ark.cn-beijing.volces.com/api/v3`。

**规格：** `docs/superpowers/specs/2026-11-26-weibo-manju-copy-design.md`

---

## 文件结构

| 文件 | 职责 |
|------|------|
| `backend/app/core/config.py` / `.env.example` | `DOUBAO_*`、`WEIBO_MANJU_IMAGE_ROOT` |
| `backend/alembic/versions/025_weibo_manju.py` | `app_settings` + `weibo_manju_runs` |
| `backend/app/models/app_setting.py` | key/value |
| `backend/app/models/weibo_manju.py` | runs |
| `backend/app/adapters/doubao.py` | chat completions + JSON 解析 |
| `backend/app/services/weibo_manju.py` | 提示词、生成、抽图、建 job |
| `backend/app/services/weibo.py` | `execute` 按账号子目录读图；`create_post_job` 可接收每账号文案 |
| `backend/app/api/routes/settings.py` | prompt GET/PUT |
| `backend/app/api/routes/weibo.py` | manju generate/posts |
| `backend/tests/test_weibo_manju.py` | 测试 |
| `frontend/src/pages/SettingsPage.tsx` | 提示词编辑 |
| `frontend/src/pages/WeiboPage.tsx` | 漫剧发博 UI |
| `frontend/src/api.ts` | API |

默认提示词常量：`DEFAULT_WEIBO_MANJU_PROMPT`（把「产出 2 条」改为「产出 N 条，N 由用户消息给出」）。

---

### Task 1: 配置、迁移、提示词读写

**Files:**
- Modify: `backend/app/core/config.py`
- Modify: `backend/.env.example`
- Create: `backend/app/models/app_setting.py`
- Create: `backend/app/models/weibo_manju.py`
- Modify: `backend/app/models/__init__.py`
- Create: `backend/alembic/versions/025_weibo_manju.py`
- Modify: `backend/app/api/routes/settings.py`
- Create: `backend/app/schemas/weibo_manju.py`（prompt 相关先放这里）

- [ ] **Step 1: Settings 增加字段**

```python
doubao_api_key: str = ""
doubao_base_url: str = "https://ark.cn-beijing.volces.com/api/v3"
doubao_model: str = ""
weibo_manju_image_root: str = ""
```

`.env.example` 增加对应空行注释。

- [ ] **Step 2: 模型与迁移 025**

`AppSetting`：`key` PK String(64)，`value` Text。  
`WeiboManjuRun`：id, user_id, job_id nullable, title, code nullable, tieba_title, tieba_body, weibo_texts_json Text, created_at。

```python
revision = "025_weibo_manju"
down_revision = "024_weibo_cookie"
```

- [ ] **Step 3: 默认提示词 + get/set**

在 `backend/app/services/weibo_manju.py`：

```python
PROMPT_KEY = "weibo_manju_prompt"
DEFAULT_WEIBO_MANJU_PROMPT = """你是 AI 漫剧文案写手，严格遵守下面全部规则：

1. 用户会给出漫剧更新标题，以及需要的微博条数 N；产出：N 条独立微博文案 + 1 组贴吧（标题 + 正文）
2. 微博文案要求
- 每条单独可复制，内容贴合漫剧真实人设、剧情，不要凭空瞎编设定；各条风格错开，不要高度雷同
- 标签固定规范：首标签 #ai漫剧#，第二个标签直接写剧名（不加「漫剧」二字），后面按需挑选题材标签：#双男主漫剧# #漫剧更新# #漫剧安利# #古风漫剧# #豪门虐恋# #替身虐恋# #年代种田# 等，不自创冷门标签
- 集数后面带上🔥，语言口语化、接地气，拒绝生硬 AI 模板感，突出拉扯、氛围感、人设看点
3. 贴吧文案要求
- 标题简洁抓重点，带上剧名 + 集数 + 核心看点
- 正文：开头带上更新信息，写清楚人设、故事主线、题材风格；末尾放一行关键词，方便检索
4. 额外补充规则
- 禁止编造漫剧剧情、人设，不清楚的设定不要自己脑补乱写
5. 输出格式（必须严格遵守）
只输出一个 JSON 对象，不要 Markdown 代码围栏，结构为：
{"weibo":["文案1","文案2"],"tieba":{"title":"...","body":"..."}}
其中 weibo 数组长度必须等于用户指定的 N。
"""

def get_prompt(session) -> str: ...
def set_prompt(session, prompt: str) -> str: ...
```

空库时 `get_prompt` 返回默认值（可不写库）；`set_prompt` upsert。

- [ ] **Step 4: 路由**

`GET/PUT /api/settings/weibo-manju-prompt`，付费校验（复用 weibo 的 paid 或 membership）。Body：`{ "prompt": "..." }`。

- [ ] **Step 5: 测试**

```python
def test_manju_prompt_roundtrip(client):
    # register paid, get default non-empty, put custom, get back
```

- [ ] **Step 6: Commit**

```bash
git add backend/app/core/config.py backend/.env.example backend/app/models \
  backend/alembic/versions/025_weibo_manju.py backend/app/services/weibo_manju.py \
  backend/app/api/routes/settings.py backend/app/schemas/weibo_manju.py \
  backend/tests/test_weibo_manju.py
git commit -m "feat: add weibo manju prompt settings and env config"
```

---

### Task 2: 豆包 adapter + generate

**Files:**
- Create: `backend/app/adapters/doubao.py`
- Modify: `backend/app/services/weibo_manju.py`
- Test: `backend/tests/test_weibo_manju.py`

- [ ] **Step 1: 失败测试 parse + generate mock**

```python
def test_parse_llm_json_strips_fence():
    from app.adapters.doubao import parse_manju_payload
    raw = '```json\n{"weibo":["a","b"],"tieba":{"title":"t","body":"x"}}\n```'
    out = parse_manju_payload(raw, expect_n=2)
    assert out["weibo"] == ["a", "b"]

def test_generate_requires_n_texts(client, monkeypatch):
    # paid user; monkeypatch doubao.chat to return 1 text when n=2 → 422
```

- [ ] **Step 2: 实现 doubao adapter**

```python
def chat(client, *, api_key, base_url, model, system, user) -> str:
    url = base_url.rstrip("/") + "/chat/completions"
    r = client.post(url, headers={"Authorization": f"Bearer {api_key}"}, json={
        "model": model,
        "messages": [
            {"role": "system", "content": system},
            {"role": "user", "content": user},
        ],
        "thinking": {"type": "disabled"},
    }, timeout=120)
    ...
    return content_string

def parse_manju_payload(text: str, expect_n: int) -> dict:
    # strip ``` fences; json.loads; validate weibo list len >= expect_n; trim to n
```

- [ ] **Step 3: `generate_copy(session, client, title, account_count)`**

校验 title、count≥1；读 settings 中的 key/model；调 chat；返回 `{weibo_texts, tieba}`。

- [ ] **Step 4: 路由 `POST /api/weibo/manju/generate`**

- [ ] **Step 5: 测试通过后 Commit**

```bash
git commit -m "feat: generate manju weibo copy via Doubao"
```

---

### Task 3: 抽图 + 建 job + execute 按账号读图

**Files:**
- Modify: `backend/app/services/weibo_manju.py`
- Modify: `backend/app/services/weibo.py`（`create_post_job` 支持 `texts: list[str]` 与每账号图片；`execute` 读子目录）
- Modify: `backend/app/api/routes/weibo.py`

- [ ] **Step 1: 抽图函数**

```python
IMAGE_EXTS = {".jpg", ".jpeg", ".png", ".gif"}

def pick_images(root: str, code: str, k: int = 3) -> list[Path]:
    folder = Path(root) / code
    if not folder.is_dir():
        raise WeiboServiceError("找不到编号对应的图片目录")
    files = [p for p in folder.iterdir() if p.is_file() and p.suffix.lower() in IMAGE_EXTS]
    if not files:
        return []
    return random.sample(files, k=min(k, len(files)))
```

- [ ] **Step 2: `create_manju_post_job(...)`**

1. 若未传 `weibo_texts` 则 `generate_copy`
2. 校验 len(texts)==len(account_ids)
3. `job_key = uuid`；对每个账号：`pick_images`（无 code 则跳过）→ 复制到 `MEDIA_ROOT/job_key/{account_id}/`
4. 写 Job + JobItems（每条自己的 text）
5. 写 `WeiboManjuRun`

同时扩展或新增 `create_post_job`：当 `per_account_images: dict[int, list[tuple[str,bytes]]]` 存在时写子目录；`texts` 与 accounts zip。

- [ ] **Step 3: 改 `execute_weibo_post`**

```python
def _load_images_for_account(media_key: str, account_id: int) -> list[tuple[str, bytes]]:
    folder = MEDIA_ROOT / media_key / str(account_id)
    if folder.is_dir():
        return _load_images_from_dir(folder)
    # 旧任务回退
    return _load_images(media_key)
```

每个 item 使用 `_load_images_for_account`。

- [ ] **Step 4: 路由 `POST /api/weibo/manju/posts`**

JSON body（非 multipart）：标题、code、account_ids、可选 weibo_texts。

- [ ] **Step 5: 测试**

- 有编号：tmp_path 建 `001/a.jpg`，mock generate，assert 子目录有文件且 job items 文案不同  
- 无编号：无子目录  
- execute mock publish 收到对应 images  

- [ ] **Step 6: Commit**

```bash
git commit -m "feat: manju post job with per-account images"
```

---

### Task 4: 前端设置 + 微博漫剧发博

**Files:**
- Modify: `frontend/src/api.ts`
- Modify: `frontend/src/pages/SettingsPage.tsx`
- Modify: `frontend/src/pages/WeiboPage.tsx`

- [ ] **Step 1: API**

```typescript
weiboManjuPrompt: () => request<{ prompt: string }>("/api/settings/weibo-manju-prompt"),
saveWeiboManjuPrompt: (prompt: string) => request<{ prompt: string }>("/api/settings/weibo-manju-prompt", { method: "PUT", body: JSON.stringify({ prompt }) }),
generateWeiboManju: (title: string, accountCount: number) =>
  request<{ weibo_texts: string[]; tieba: { title: string; body: string } }>("/api/weibo/manju/generate", { method: "POST", body: JSON.stringify({ title, account_count: accountCount }) }),
createWeiboManjuPost: (payload: { title: string; code?: string; account_ids: number[]; weibo_texts?: string[] }) =>
  request<Job>("/api/weibo/manju/posts", { method: "POST", body: JSON.stringify(payload) }),
```

- [ ] **Step 2: SettingsPage**

增加「漫剧文案提示词」区块：加载、编辑、保存。

- [ ] **Step 3: WeiboPage 漫剧区块**

- 标题、编号、账号多选（可与手写区共用 selected，或独立 `manjuSelected`——**用独立 state**，避免和手写区打架）
- 「仅生成预览」「生成并发送」
- 预览：texts 可编辑；贴吧只读
- 「按当前文案发送」→ `createWeiboManjuPost` 带 `weibo_texts`
- 成功跳转 `/jobs/{id}`

- [ ] **Step 4: `npm run build` 通过后 Commit**

```bash
git commit -m "feat: weibo manju UI and prompt settings"
```

---

### Task 5: 收尾

- [ ] **Step 1:** `rg "manju|DOUBAO|weibo_manju" backend frontend` 确认接线完整  
- [ ] **Step 2:** `pytest tests/test_weibo_manju.py tests/test_weibo.py -q`  
- [ ] **Step 3:** 如有残留清理则 commit  

---

## Spec 覆盖

| 规格项 | 任务 |
|--------|------|
| 豆包 + env | T1/T2 |
| 全局提示词 | T1/T4 |
| generate / posts | T2/T3 |
| 编号原样目录、每账号抽图 | T3 |
| 贴吧只存 run | T3 |
| 预览可选 + 一键发送 | T4 |
| execute 子目录 + 旧任务回退 | T3 |
| 付费 | 各路由 |
