# 网盘账号解绑 Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 用户可在网盘账号页硬删除自己的某个账号，并级联清除本站关联历史。

**Architecture:** 在 `crud/accounts.py` 增加 `delete_for_user`，按外键依赖顺序删除关联表后删除 `pan_accounts`。路由增加 `DELETE /api/accounts/{account_id}`。前端账号卡片增加「解绑」与确认。

**Tech Stack:** FastAPI、SQLAlchemy、pytest、React + TypeScript

**规格：** `docs/superpowers/specs/2026-11-19-account-unbind-design.md`

---

## 文件结构

| 文件 | 职责 |
|------|------|
| `backend/app/crud/accounts.py` | `delete_for_user` 级联硬删 |
| `backend/app/api/routes/accounts.py` | `DELETE /api/accounts/{account_id}` |
| `backend/tests/test_accounts.py` | 解绑成功 / 级联 / 404 |
| `frontend/src/api.ts` | `unbindAccount` |
| `frontend/src/pages/AccountsPage.tsx` | 「解绑」按钮与确认 |

---

### Task 1: 后端解绑 API + 测试

**Files:**
- Modify: `backend/app/crud/accounts.py`
- Modify: `backend/app/api/routes/accounts.py`
- Modify: `backend/tests/test_accounts.py`

- [ ] **Step 1: 写失败测试**

在 `backend/tests/test_accounts.py` 末尾追加：

```python
from sqlalchemy import select, func

from app.models import Job, JobItem, ShareLink, ShareStatSnapshot, AccountStatDay


def test_unbind_account_removes_row(client):
    user = register(client, email="unbind@example.com")
    account_id = save_account(client, user["id"], "baidu", "要解绑")
    assert client.delete(f"/api/accounts/{account_id}").status_code == 200
    assert client.delete(f"/api/accounts/{account_id}").json() == {"detail": "账号不存在"}
    assert client.get("/api/accounts").json() == []


def test_unbind_cascades_related_rows(client):
    user = register(client, email="unbind-cascade@example.com")
    account_id = save_account(client, user["id"], "baidu", "有历史")
    now = datetime.now(timezone.utc)
    with client.app.state.session_factory() as session:
        job = Job(
            user_id=user["id"],
            account_id=account_id,
            type="transfer",
            status="pending",
            directory="/",
            created_at=now,
            updated_at=now,
        )
        session.add(job)
        session.flush()
        session.add(
            JobItem(
                job_id=job.id,
                status="pending",
                input_text="https://example.com",
                created_at=now,
                updated_at=now,
            )
        )
        share = ShareLink(
            user_id=user["id"],
            account_id=account_id,
            name="分享",
            path="/a",
            url="https://pan.baidu.com/s/1",
            created_at=now,
        )
        session.add(share)
        session.flush()
        session.add(
            ShareStatSnapshot(
                share_link_id=share.id,
                account_id=account_id,
                view_count=1,
                transfer_count=0,
                download_count=0,
                taken_at=now,
            )
        )
        session.add(
            AccountStatDay(
                account_id=account_id,
                stat_date=now.date(),
                transfer_total=0,
                view_total=1,
                download_total=0,
                link_total=1,
                updated_at=now,
            )
        )
        session.commit()
    assert client.delete(f"/api/accounts/{account_id}").json() == {"ok": True}
    with client.app.state.session_factory() as session:
        assert session.get(PanAccount, account_id) is None
        assert session.scalar(select(func.count()).select_from(Job).where(Job.account_id == account_id)) == 0
        assert session.scalar(select(func.count()).select_from(ShareLink).where(ShareLink.account_id == account_id)) == 0


def test_unbind_other_users_account_is_404(client):
    owner = register(client, email="owner@example.com")
    account_id = save_account(client, owner["id"], "quark", "别人的")
    client.post("/api/auth/logout")
    register(client, email="intruder@example.com")
    response = client.delete(f"/api/accounts/{account_id}")
    assert response.status_code == 404
    assert response.json()["detail"] == "账号不存在"
```

- [ ] **Step 2: 跑测试确认失败**

Run: `cd backend && .venv/bin/python -m pytest tests/test_accounts.py::test_unbind_account_removes_row tests/test_accounts.py::test_unbind_cascades_related_rows tests/test_accounts.py::test_unbind_other_users_account_is_404 -q`
Expected: FAIL（404 或路由不存在）

- [ ] **Step 3: 实现 `delete_for_user`**

在 `backend/app/crud/accounts.py` 增加：

```python
from sqlalchemy import delete

from app.models import (
    AccountStatDay,
    DownloadTask,
    Job,
    JobItem,
    LibrarySyncSource,
    LinkedRenameMember,
    ShareLink,
    ShareStatSnapshot,
    UploadTask,
)


def delete_for_user(session: Session, user_id: int, account_id: int) -> bool:
    account = get_for_user(session, user_id, account_id)
    if account is None:
        return False
    job_ids = list(
        session.scalars(select(Job.id).where(Job.account_id == account_id)).all()
    )
    if job_ids:
        session.execute(delete(JobItem).where(JobItem.job_id.in_(job_ids)))
    session.execute(
        delete(ShareStatSnapshot).where(ShareStatSnapshot.account_id == account_id)
    )
    session.execute(delete(ShareLink).where(ShareLink.account_id == account_id))
    session.execute(delete(AccountStatDay).where(AccountStatDay.account_id == account_id))
    session.execute(delete(Job).where(Job.account_id == account_id))
    session.execute(delete(DownloadTask).where(DownloadTask.account_id == account_id))
    session.execute(delete(UploadTask).where(UploadTask.account_id == account_id))
    session.execute(
        delete(LinkedRenameMember).where(LinkedRenameMember.account_id == account_id)
    )
    session.execute(
        delete(LibrarySyncSource).where(LibrarySyncSource.account_id == account_id)
    )
    session.delete(account)
    session.commit()
    return True
```

- [ ] **Step 4: 增加路由**

在 `backend/app/api/routes/accounts.py` 的 list 路由附近增加：

```python
from app.crud.accounts import delete_for_user

@router.delete("/{account_id}")
def unbind_account(
    account_id: int,
    session: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> dict[str, bool]:
    if not delete_for_user(session, user.id, account_id):
        raise HTTPException(status_code=404, detail="账号不存在")
    return {"ok": True}
```

注意：该路由必须注册在 `/{provider}/login/...` 等更具体路径之后，或确保 `account_id` 为 int 不会吞掉 `baidu` 等字面量（FastAPI 对 int 路径参数会拒绝非数字，故 `/baidu/login` 仍安全）。放在文件靠前 list 之后即可。

- [ ] **Step 5: 跑测试确认通过**

Run: `cd backend && .venv/bin/python -m pytest tests/test_accounts.py -q`
Expected: PASS

- [ ] **Step 6: Commit**

```bash
git add backend/app/crud/accounts.py backend/app/api/routes/accounts.py backend/tests/test_accounts.py
git commit -m "feat: allow hard-unbind of pan accounts"
```

---

### Task 2: 前端解绑按钮

**Files:**
- Modify: `frontend/src/api.ts`
- Modify: `frontend/src/pages/AccountsPage.tsx`

- [ ] **Step 1: API 方法**

在 `frontend/src/api.ts` 的 `accounts: () => ...` 旁增加：

```typescript
unbindAccount: (accountId: number) =>
  request<{ ok: boolean }>(`/api/accounts/${accountId}`, { method: "DELETE" }),
```

- [ ] **Step 2: 页面按钮**

在 `AccountsPage` 账号卡片操作区，「重新登录」旁增加解绑：

```tsx
async function unbind(account: PanAccount) {
  const ok = window.confirm(
    `确定解绑「${account.nickname}」？相关任务与统计将一并删除，且不可恢复。`,
  );
  if (!ok) return;
  setError("");
  try {
    await api.unbindAccount(account.id);
    await load();
  } catch (caught) {
    setError(caught instanceof Error ? caught.message : "解绑失败");
  }
}
```

按钮：

```tsx
<button type="button" onClick={() => void unbind(account)} className="btn btn-secondary mt-4">
  解绑
</button>
```

与「重新登录」用 `flex gap-2` 包在一起。

- [ ] **Step 3: Commit**

```bash
git add frontend/src/api.ts frontend/src/pages/AccountsPage.tsx
git commit -m "feat: add unbind control on accounts page"
```

---

## 自检

- Spec 覆盖：DELETE 接口、硬删级联、前端确认、测试 — 均有对应 task
- 无 TBD / 占位
- `delete_for_user` / `unbindAccount` 命名前后一致
