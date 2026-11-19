from datetime import datetime, timedelta, timezone

import httpx
from sqlalchemy import func, select

from app.core.crypto import encrypt_cookie
from app.models import (
    AccountStatDay,
    Job,
    JobItem,
    PanAccount,
    ShareLink,
    ShareStatSnapshot,
)

KEY = "MDEyMzQ1Njc4OWFiY2RlZjAxMjM0NTY3ODlhYmNkZWY="
SECRET = "BDUSS=super-secret-cookie-value"


def register(client, email="user@example.com"):
    response = client.post("/api/auth/register", json={"email": email, "password": "password-123"})
    assert response.status_code == 201
    return response.json()


def grant_paid(client, user_id: int):
    client.post("/api/auth/logout")
    client.post("/api/auth/login", json={"email": "admin@example.com", "password": "admin-pass-123"})
    future = (datetime.now(timezone.utc) + timedelta(days=30)).isoformat()
    updated = client.patch(
        f"/api/admin/users/{user_id}",
        json={"plan": "paid", "plan_expires_at": future},
    )
    assert updated.status_code == 200
    client.post("/api/auth/logout")
    client.post("/api/auth/login", json={"email": "user@example.com", "password": "password-123"})


def save_account(client, user_id: int, provider: str, nickname: str, status: str = "valid") -> int:
    with client.app.state.session_factory() as session:
        account = PanAccount(
            user_id=user_id,
            provider=provider,
            nickname=nickname,
            cookie_ciphertext=encrypt_cookie(SECRET, KEY),
            status=status,
            created_at=datetime.now(timezone.utc),
            updated_at=datetime.now(timezone.utc),
        )
        session.add(account)
        session.commit()
        session.refresh(account)
        return account.id


def test_paste_cookie_is_rejected(client):
    register(client)
    created = client.post("/api/accounts", json={"provider": "baidu", "cookie": SECRET})
    assert created.status_code == 422
    assert created.json()["detail"] == "请使用扫码登录"
    updated = client.patch("/api/accounts/1", json={"cookie": SECRET})
    assert updated.status_code == 422
    assert updated.json()["detail"] == "请使用扫码登录"
    assert client.get("/api/accounts").json() == []


def test_guest_cannot_list_accounts(client):
    response = client.get("/api/accounts")
    assert response.status_code == 401
    assert response.json()["detail"] == "未登录"


def test_free_user_can_keep_one_of_each_drive(client):
    user = register(client)
    save_account(client, user["id"], "baidu", "百度账号")
    save_account(client, user["id"], "quark", "夸克账号")
    save_account(client, user["id"], "xunlei", "迅雷账号")
    denied = client.post("/api/accounts/xunlei/login", json={})
    assert denied.status_code == 422
    assert denied.json()["detail"] == "免费用户只能绑定 1 个迅雷账号"
    providers = [row["provider"] for row in client.get("/api/accounts").json()]
    assert providers == ["baidu", "quark", "xunlei"]


def test_free_user_cannot_bind_a_second_valid_account(client):
    user = register(client)
    save_account(client, user["id"], "baidu", "第一个")
    again = client.post("/api/accounts/baidu/login", json={})
    assert again.status_code == 422
    assert again.json()["detail"] == "免费用户只能绑定 1 个百度账号"
    assert len(client.get("/api/accounts").json()) == 1


def test_expired_account_does_not_use_a_slot(client):
    user = register(client)
    save_account(client, user["id"], "baidu", "旧账号", status="expired")

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/getqrcode"):
            return httpx.Response(200, text='{"errno":0,"sign":"sign-1","imgurl":"https://passport.baidu.com/img.png"}')
        if request.url.path.endswith("/img.png"):
            return httpx.Response(200, content=b"png", headers={"content-type": "image/png"})
        raise AssertionError(str(request.url))

    client.app.state.pan_http_client = httpx.Client(transport=httpx.MockTransport(handler))
    again = client.post("/api/accounts/baidu/login", json={})
    assert again.status_code == 201


def test_paid_user_stops_at_five_accounts(client):
    user = register(client)
    grant_paid(client, user["id"])
    for index in range(5):
        save_account(client, user["id"], "baidu", f"账号{index}")
    denied = client.post("/api/accounts/baidu/login", json={})
    assert denied.status_code == 422
    assert denied.json()["detail"] == "最多绑定 5 个百度账号"


def test_unbind_account_removes_row(client):
    user = register(client, email="unbind@example.com")
    account_id = save_account(client, user["id"], "baidu", "要解绑")
    removed = client.delete(f"/api/accounts/{account_id}")
    assert removed.status_code == 200
    assert removed.json() == {"ok": True}
    missing = client.delete(f"/api/accounts/{account_id}")
    assert missing.status_code == 404
    assert missing.json()["detail"] == "账号不存在"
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
        assert (
            session.scalar(
                select(func.count()).select_from(Job).where(Job.account_id == account_id)
            )
            == 0
        )
        assert (
            session.scalar(
                select(func.count())
                .select_from(ShareLink)
                .where(ShareLink.account_id == account_id)
            )
            == 0
        )


def test_unbind_other_users_account_is_404(client):
    owner = register(client, email="owner@example.com")
    account_id = save_account(client, owner["id"], "quark", "别人的")
    client.post("/api/auth/logout")
    register(client, email="intruder@example.com")
    response = client.delete(f"/api/accounts/{account_id}")
    assert response.status_code == 404
    assert response.json()["detail"] == "账号不存在"
