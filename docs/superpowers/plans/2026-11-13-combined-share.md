# Combined Share Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Let「分享已选」choose between per-item links and one combined link for all selected items.

**Architecture:** Extend `POST /api/shares` with `mode: separate|combined`. Combined creates one `JobItem` whose payload lists all targets; worker calls adapter `create_share` once with multiple file ids. Baidu/Quark/Xunlei already accept id arrays.

**Tech Stack:** FastAPI, SQLAlchemy, existing share Job/JobItem worker, React TransferPage dialog.

**Spec:** `docs/superpowers/specs/2026-11-13-combined-share-design.md`

---

## File map

| File | Role |
|------|------|
| `backend/app/schemas/share.py` | Add `mode` on `ShareBatchIn` |
| `backend/app/services/shares.py` | Combined title helper; execute combined JobItem |
| `backend/app/api/routes/shares.py` | Build 1 JobItem + reserve 1 when combined |
| `backend/app/pans/baidu.py` | `create_share` accepts multiple `fs_id`s |
| `backend/app/pans/quark.py` | `create_share` accepts multiple fids / paths |
| `backend/app/pans/xunlei.py` | `create_share` accepts multiple file_ids |
| `backend/tests/test_shares.py` | API + worker combined cases |
| `backend/tests/test_baidu_transfer.py` / `test_quark.py` / `test_xunlei.py` | Multi-id share adapter tests |
| `frontend/src/api.ts` | Pass `mode` |
| `frontend/src/pages/TransferPage.tsx` | Dialog radio + submit |

---

### Task 1: Combined title helper + schema `mode`

**Files:**
- Modify: `backend/app/schemas/share.py`
- Modify: `backend/app/services/shares.py`
- Test: `backend/tests/test_shares.py`

- [ ] **Step 1: Write failing tests for title helper**

Add to `backend/tests/test_shares.py`:

```python
from app.services.shares import combined_share_title


def test_combined_share_title_uses_first_name_and_count():
    assert combined_share_title([{"name": "013 沉溺游戏"}, {"name": "014"}, {"name": "015"}]) == "013 沉溺游戏等3个文件"


def test_combined_share_title_single_item_keeps_name():
    assert combined_share_title([{"name": "单独一项"}]) == "单独一项"
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `cd backend && .venv/bin/python -m pytest tests/test_shares.py::test_combined_share_title_uses_first_name_and_count tests/test_shares.py::test_combined_share_title_single_item_keeps_name -q`

Expected: FAIL (`combined_share_title` not defined)

- [ ] **Step 3: Implement helper + schema field**

In `backend/app/services/shares.py`:

```python
def combined_share_title(targets: list[dict]) -> str:
    if not targets:
        return "分享"
    first = str(targets[0].get("name") or "分享").strip() or "分享"
    if len(targets) == 1:
        return first
    return f"{first}等{len(targets)}个文件"
```

In `backend/app/schemas/share.py`, extend `ShareBatchIn`:

```python
mode: Literal["separate", "combined"] = "separate"
```

(`Literal` already imported in this file.)

- [ ] **Step 4: Run title tests**

Run: `cd backend && .venv/bin/python -m pytest tests/test_shares.py::test_combined_share_title_uses_first_name_and_count tests/test_shares.py::test_combined_share_title_single_item_keeps_name -q`

Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add backend/app/schemas/share.py backend/app/services/shares.py backend/tests/test_shares.py
git commit -m "$(cat <<'EOF'
feat: add combined share title helper and mode field

EOF
)"
```

---

### Task 2: Adapters accept multiple file ids

**Files:**
- Modify: `backend/app/pans/baidu.py` (`create_share`)
- Modify: `backend/app/pans/quark.py` (`create_share`)
- Modify: `backend/app/pans/xunlei.py` (`create_share`)
- Test: `backend/tests/test_baidu_transfer.py`, `backend/tests/test_quark.py`, `backend/tests/test_xunlei.py`

- [ ] **Step 1: Write failing adapter tests**

Baidu — add to `test_baidu_transfer.py`:

```python
def test_baidu_create_share_accepts_multiple_fs_ids():
    from urllib.parse import parse_qs

    seen = {}

    def handler(request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        if "gettemplatevariable" in url:
            return httpx.Response(200, json={"errno": 0, "result": {"bdstoken": "bd-token"}})
        if "share/set" in url:
            form = parse_qs(request.content.decode())
            seen["fid_list"] = json.loads(form["fid_list"][0])
            return httpx.Response(200, json={"errno": 0, "link": "https://pan.baidu.com/s/1multi"})
        raise AssertionError(url)

    adapter = BaiduAdapter(httpx.Client(transport=httpx.MockTransport(handler)))
    link = adapter.create_share(COOKIE, 11, "ab12", file_ids=[11, 12, 13])
    assert link.startswith("https://pan.baidu.com/s/1multi")
    assert seen["fid_list"] == [11, 12, 13]
```

Quark — add to `test_quark.py`:

```python
def test_quark_create_share_accepts_multiple_fids():
    seen = {}

    def handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path.endswith("/share") and request.method == "POST":
            body = json.loads(request.content.decode())
            if "task_id" not in (body if False else {}):
                seen["body"] = body
                return httpx.Response(200, json={"status": 200, "data": {"task_id": "t1"}})
        if path.endswith("/task"):
            return httpx.Response(200, json={"status": 200, "data": {"status": 2, "share_id": "sid"}})
        if path.endswith("/share/password"):
            return httpx.Response(200, json={"status": 200, "data": {"share_url": "https://pan.quark.cn/s/x", "passcode": "ab12"}})
        # task poll variants used by _wait_task — mirror existing share test paths
        raise AssertionError(path)

    # Prefer copying the exact task-wait response pattern from test_quark_create_share_returns_url_and_password
```

Use the same mock structure as `test_quark_create_share_returns_url_and_password`, only assert `fid_list == ["a","b"]` when calling:

```python
adapter_for("quark", client_for(handler)).create_share(
    COOKIE, None, "ab12", path="/a", name="标题", file_ids=["a", "b"]
)
```

Xunlei — add asserting `file_ids == ["fid-a","fid-b"]` when `file_ids=` is passed (mirror `test_xunlei` create_share mocks).

- [ ] **Step 2: Run adapter tests — expect fail**

Run: `cd backend && .venv/bin/python -m pytest tests/test_baidu_transfer.py::test_baidu_create_share_accepts_multiple_fs_ids -q`

Expected: FAIL (`file_ids` unexpected kwarg)

- [ ] **Step 3: Implement `file_ids` on all three adapters**

Baidu `create_share` — add `file_ids: list[int] | None = None`; build list:

```python
ids = list(file_ids) if file_ids is not None else [fs_id]
if not ids or any(item is None for item in ids):
    raise TransferFailed()
# fid_list: json.dumps(ids, ...)
```

Keep `fs_id: int` for existing callers, or widen to `int | None` if needed when only `file_ids` is passed.

Quark — add `file_ids: list[str] | None = None`:

```python
ids = list(file_ids) if file_ids is not None else [_fid(path or "")]
if not ids or any(not item or item == "0" for item in ids):
    raise TransferFailed()
body = {"fid_list": ids, "title": name or "分享", ...}
```

Xunlei — add `file_ids: list[str] | None = None`:

```python
ids = list(file_ids) if file_ids is not None else [_fid(path or "")]
if not ids or any(not item for item in ids):
    raise TransferFailed()
body = {"file_ids": ids, "title": name or "分享", ...}
```

- [ ] **Step 4: Run adapter + existing share tests**

Run:

```bash
cd backend && .venv/bin/python -m pytest \
  tests/test_baidu_transfer.py::test_baidu_create_share_accepts_multiple_fs_ids \
  tests/test_baidu_transfer.py::test_rename_delete_and_share_use_file_manager \
  tests/test_quark.py::test_quark_create_share_accepts_multiple_fids \
  tests/test_quark.py::test_quark_create_share_returns_url_and_password \
  tests/test_xunlei.py -k create_share -q
```

Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add backend/app/pans/baidu.py backend/app/pans/quark.py backend/app/pans/xunlei.py \
  backend/tests/test_baidu_transfer.py backend/tests/test_quark.py backend/tests/test_xunlei.py
git commit -m "$(cat <<'EOF'
feat: allow multi-id create_share on baidu quark xunlei

EOF
)"
```

---

### Task 3: API creates one JobItem for combined mode

**Files:**
- Modify: `backend/app/api/routes/shares.py`
- Test: `backend/tests/test_shares.py`

- [ ] **Step 1: Write failing API test**

```python
def test_combined_share_job_reserves_one_and_stores_all_targets(client):
    account_id = bind_and_pay(client, email="combined-api@example.com")
    created = client.post("/api/shares", json={
        "account_id": account_id,
        "directory": "/",
        "period": 7,
        "password": "ab12",
        "mode": "combined",
        "targets": TARGETS,
    })
    assert created.status_code == 201
    body = created.json()
    assert body["total"] == 1
    with client.app.state.session_factory() as session:
        job = session.get(Job, body["id"])
        from app.models import JobItem
        items = session.scalars(select(JobItem).where(JobItem.job_id == job.id)).all()
        assert len(items) == 1
        payload = json.loads(items[0].input_text)
        assert payload["mode"] == "combined"
        assert payload["name"] == "说明.txt等2个文件"
        assert len(payload["targets"]) == 2
        usage = session.scalars(select(DailyUsage)).one()
        assert usage.share_count == 1
```

- [ ] **Step 2: Run test — expect fail**

Run: `cd backend && .venv/bin/python -m pytest tests/test_shares.py::test_combined_share_job_reserves_one_and_stores_all_targets -q`

Expected: FAIL (still N items / N quota) or ignore unknown field then wrong counts

- [ ] **Step 3: Update `create_share_job`**

Import `combined_share_title` from `app.services.shares`.

After validating targets:

```python
combined = body.mode == "combined"
reserve_shares(session, user, moment, 1 if combined else len(body.targets))
# ... create job ...
if combined:
    item = JobItem(
        job_id=job.id,
        input_text=json.dumps(
            {
                "mode": "combined",
                "name": combined_share_title(
                    [{"name": t.name} for t in body.targets]
                ),
                "password": item_password,
                "period": str(body.period),
                "targets": [
                    {"fs_id": t.fs_id, "path": t.path, "name": t.name}
                    for t in body.targets
                ],
            },
            ensure_ascii=False,
            separators=(",", ":"),
        ),
        status="pending",
        attempts=0,
        created_at=moment,
        updated_at=moment,
    )
    add_item(session, item)
    items = [item]
else:
    # existing per-target loop unchanged
```

- [ ] **Step 4: Run API tests**

Run: `cd backend && .venv/bin/python -m pytest tests/test_shares.py -q`

Expected: PASS (including existing separate-mode tests with default mode)

- [ ] **Step 5: Commit**

```bash
git add backend/app/api/routes/shares.py backend/tests/test_shares.py
git commit -m "$(cat <<'EOF'
feat: create single share job item for combined mode

EOF
)"
```

---

### Task 4: Worker executes combined share

**Files:**
- Modify: `backend/app/services/shares.py` (`_run_share` / helpers)
- Test: `backend/tests/test_shares.py`

- [ ] **Step 1: Write failing execute test**

```python
def test_execute_combined_share_calls_baidu_once_with_all_fs_ids(client):
    account_id = bind_and_pay(client, email="combined-run@example.com")
    seen = {}

    def handler(request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        if "gettemplatevariable" in url:
            return httpx.Response(200, json={"errno": 0, "result": {"bdstoken": "bd-token"}})
        if "share/set" in url:
            form = parse_qs(request.content.decode())
            seen["fid_list"] = json.loads(form["fid_list"][0])
            return httpx.Response(200, json={"errno": 0, "link": "https://pan.baidu.com/s/1combo"})
        raise AssertionError(url)

    install(client, handler)
    created = client.post("/api/shares", json={
        "account_id": account_id,
        "directory": "/",
        "period": 0,
        "password": "zz99",
        "mode": "combined",
        "targets": TARGETS,
    })
    job_id = created.json()["id"]
    with client.app.state.session_factory() as session:
        job = session.get(Job, job_id)
        execute_share(session, client.app.state.pan_http_client, job, sleeper=lambda _s: None, now=NOW)
        session.commit()
        links = session.scalars(select(ShareLink).where(ShareLink.job_id == job_id)).all()
        assert len(links) == 1
        assert links[0].name == "说明.txt等2个文件"
        assert links[0].path == "/说明.txt"
        assert "1combo" in links[0].url
    assert seen["fid_list"] == [11, 12]
```

- [ ] **Step 2: Run test — expect fail**

Run: `cd backend && .venv/bin/python -m pytest tests/test_shares.py::test_execute_combined_share_calls_baidu_once_with_all_fs_ids -q`

Expected: FAIL (worker treats payload as single target / invalid)

- [ ] **Step 3: Update `_run_share`**

After `load_target` / parsing `input_text`:

```python
data = json.loads(item.input_text)  # keep robust error handling
if data.get("mode") == "combined":
    targets = data["targets"]
    password = data["password"]
    period = data["period"]
    title = data["name"]
    first = targets[0]
    file_ids = []
    for row in targets:
        # baidu: require int fs_id; quark/xunlei adapters derive from path when file_ids not int
        ...
    created = adapter.create_share(
        cookie,
        first.get("fs_id"),
        password,
        period,
        path=first["path"],
        name=title,
        file_ids=resolved_ids,
    )
    # write ShareLink with name=title, path=first["path"]
```

Resolve ids by provider:

- If `account.provider == "baidu"`: `file_ids = [t["fs_id"] for t in targets]` (all must be int)
- Else: `file_ids = [path-derived]` — pass list of path strings into adapter via `file_ids=[_fid logic]` or pass paths and let adapter accept `file_ids` already resolved in worker using the same `_fid` helpers **or** pass `file_ids` as list of paths only for quark/xunlei by resolving inside adapter when given `paths=` 

Simplest worker approach:

```python
if account.provider == "baidu":
    ids = [t["fs_id"] for t in targets]
    if any(not isinstance(i, int) for i in ids):
        raise / fail item
    created = adapter.create_share(cookie, ids[0], password, period, path=first["path"], name=title, file_ids=ids)
else:
    # quark / xunlei: file_ids from paths (strip leading slash via adapter _fid)
    from app.pans.quark import ...  # avoid — pass paths as file_ids strings after normalizing
    ids = [t["path"].rstrip("/").rsplit("/", 1)[-1] if False else t["path"] for t in targets]
```

Prefer: for non-baidu, call adapter with `file_ids` built like each adapter's `_fid(path)` — duplicate thin wrapping in worker is OK:

```python
# In worker, for quark/xunlei pass file_ids as path strings and teach adapters:
# if file_ids looks like paths (start with /), map through _fid
```

Cleaner: adapters already take `file_ids` as provider ids. Worker:

```python
if account.provider == "baidu":
    ids = [t["fs_id"] for t in targets]
else:
    ids = []
    for t in targets:
        # reuse adapter.delete_many style: path is "/fid" form for quark/xunlei
        p = t["path"]
        ids.append(p[1:] if p.startswith("/") else p)
```

(Quark/Xunlei paths in this app are `/{fid}`.)

Keep separate-mode branch exactly as today for payloads without `mode=combined`.

- [ ] **Step 4: Run share tests**

Run: `cd backend && .venv/bin/python -m pytest tests/test_shares.py -q`

Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add backend/app/services/shares.py backend/tests/test_shares.py
git commit -m "$(cat <<'EOF'
feat: execute combined share as one multi-id create_share

EOF
)"
```

---

### Task 5: Frontend mode selector

**Files:**
- Modify: `frontend/src/api.ts`
- Modify: `frontend/src/pages/TransferPage.tsx`

- [ ] **Step 1: Extend `api.createShare`**

```typescript
createShare: (
  accountId: number,
  directory: string,
  targets: { fs_id: number | null; path: string; name: string }[],
  period: number,
  visibility: "public" | "private",
  password: string | null,
  directoryLabel?: string | null,
  mode: "separate" | "combined" = "separate",
) =>
  request<Job>("/api/shares", {
    method: "POST",
    body: JSON.stringify({
      account_id: accountId,
      directory,
      directory_label: directoryLabel || null,
      targets,
      period,
      visibility,
      password,
      mode,
    }),
  }),
```

- [ ] **Step 2: Add dialog state and UI**

In `TransferPage.tsx`:

```typescript
const [shareMode, setShareMode] = useState<"separate" | "combined">("separate");
```

In `openBatchShare`, reset: `setShareMode("separate")`.

In the share dialog, **above** 公开/加密 radios, add:

```tsx
<div className="mt-4 space-y-2 text-sm">
  <p className="font-medium text-ink">分享范围</p>
  <label className="flex items-center gap-2">
    <input
      type="radio"
      name="share-combine-mode"
      checked={shareMode === "separate"}
      onChange={() => setShareMode("separate")}
    />
    逐个分享（每个选项一条链接）
  </label>
  <label className="flex items-center gap-2">
    <input
      type="radio"
      name="share-combine-mode"
      checked={shareMode === "combined"}
      onChange={() => setShareMode("combined")}
    />
    合并成一个链接
  </label>
</div>
```

Note: dialog `h2` already says「选择分享方式」for visibility — leave it, or rename h2 to「分享设置」and keep both sections labeled. Prefer renaming h2 to **分享设置** so「分享范围」与「公开/加密」不混淆.

- [ ] **Step 3: Pass mode in `submitBatchShare`**

```typescript
const job = await api.createShare(
  accountId,
  directory,
  targets,
  period,
  xunleiQuick ? "public" : visibility,
  xunleiQuick || visibility !== "private" ? null : trimmed,
  label,
  shareMode,
);
```

- [ ] **Step 4: Manual check**

Start frontend + API, select 2+ folders, open 分享已选, choose 合并成一个链接, submit; confirm job has 1 item and one link titled `{first}等N个文件`.

- [ ] **Step 5: Commit**

```bash
git add frontend/src/api.ts frontend/src/pages/TransferPage.tsx
git commit -m "$(cat <<'EOF'
feat: add combined share mode to transfer share dialog

EOF
)"
```

---

## Spec coverage check

| Spec item | Task |
|-----------|------|
| Dialog separate/combined, default separate | Task 5 |
| Title `{first}等N个文件` / single keeps name | Task 1, 3 |
| Quota 1 for combined | Task 3 |
| One JobItem + one ShareLink | Task 3, 4 |
| Multi-id baidu/quark/xunlei | Task 2, 4 |
| separate unchanged | Task 3 default + existing tests |
| No new top button / no remember mode | Task 5 |

## Placeholder scan

No TBD/TODO left; adapter quark mock in Task 2 must reuse the existing share test’s `_wait_task` HTTP paths exactly (copy from `test_quark_create_share_returns_url_and_password` rather than inventing).
