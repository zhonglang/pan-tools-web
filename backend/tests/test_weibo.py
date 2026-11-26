import json
from datetime import datetime, timedelta, timezone
from io import BytesIO

import httpx

from app.adapters import weibo as weibo_adapter
from app.core.crypto import encrypt_cookie
from app.models import Job, JobItem, WeiboAccount, User
from app.services.weibo import execute_weibo_post
from sqlalchemy import select
from tests.test_transfers import KEY

NOW = datetime(2026, 11, 26, 4, 0, tzinfo=timezone.utc)


def register(client, email="weibo@example.com", plan="paid"):
    response = client.post(
        "/api/auth/register", json={"email": email, "password": "password-123"}
    )
    assert response.status_code == 201
    with client.app.state.session_factory() as session:
        user = session.scalars(select(User).where(User.email == email)).one()
        if plan == "paid":
            user.plan = "paid"
            user.plan_expires_at = NOW + timedelta(days=3650)
            session.commit()
        return user.id


def add_weibo_account(session, user_id: int, uid: str, name: str) -> int:
    account = WeiboAccount(
        user_id=user_id,
        weibo_uid=uid,
        screen_name=name,
        avatar_url=None,
        access_token_ciphertext=encrypt_cookie("token-" + uid, KEY),
        expires_at=NOW + timedelta(days=30),
        status="valid",
        created_at=NOW,
        updated_at=NOW,
    )
    session.add(account)
    session.commit()
    session.refresh(account)
    return account.id


def test_build_authorize_url():
    url = weibo_adapter.build_authorize_url("key", "https://example.com/cb", "st")
    assert "client_id=key" in url
    assert "state=st" in url


def test_free_user_cannot_list_weibo_accounts(client):
    register(client, plan="free")
    response = client.get("/api/weibo/accounts")
    assert response.status_code == 403


def test_oauth_callback_upserts_account(client, monkeypatch):
    user_id = register(client, email="bind@example.com")
    monkeypatch.setenv("WEIBO_APP_KEY", "key")
    monkeypatch.setenv("WEIBO_APP_SECRET", "secret")
    monkeypatch.setenv("WEIBO_REDIRECT_URI", "https://example.com/api/weibo/oauth/callback")
    from app.core.config import get_settings

    get_settings.cache_clear()
    monkeypatch.setattr(
        "app.api.routes.weibo.require_weibo_config",
        lambda: ("key", "secret", "https://example.com/api/weibo/oauth/callback", "1.1.1.1"),
    )
    monkeypatch.setattr(
        "app.api.routes.weibo.exchange_code",
        lambda *args, **kwargs: {
            "access_token": "tok",
            "uid": "1001",
            "expires_in": 3600,
        },
    )
    monkeypatch.setattr(
        "app.api.routes.weibo.fetch_user",
        lambda *args, **kwargs: {
            "screen_name": "测试号",
            "avatar_large": "https://example.com/a.jpg",
        },
    )
    from app.services.weibo_oauth import issue_state

    state = issue_state(user_id)
    response = client.get(
        "/api/weibo/oauth/callback",
        params={"code": "abc", "state": state},
        follow_redirects=False,
    )
    assert response.status_code in (302, 307)
    with client.app.state.session_factory() as session:
        row = session.scalars(select(WeiboAccount).where(WeiboAccount.user_id == user_id)).one()
        assert row.weibo_uid == "1001"
        assert row.screen_name == "测试号"
        assert row.status == "valid"


def test_create_post_job_and_execute(client, monkeypatch):
    user_id = register(client, email="post@example.com")
    monkeypatch.setattr(
        "app.services.weibo.require_weibo_config",
        lambda: ("key", "secret", "https://example.com/cb", "1.1.1.1"),
    )
    monkeypatch.setattr(
        "app.services.weibo.publish_status",
        lambda client_obj, token, text, rip, images: {
            "idstr": "999",
            "id": 999,
            "text": text,
        },
    )
    with client.app.state.session_factory() as session:
        account_id = add_weibo_account(session, user_id, "2002", "发博号")

    response = client.post(
        "/api/weibo/posts",
        data={"text": "你好微博", "account_ids": str(account_id)},
    )
    # FastAPI form list: send repeated fields
    if response.status_code == 422:
        response = client.post(
            "/api/weibo/posts",
            data=[("text", "你好微博"), ("account_ids", str(account_id))],
        )
    assert response.status_code == 201, response.text
    job_id = response.json()["id"]
    with client.app.state.session_factory() as session:
        job = session.get(Job, job_id)
        items = session.scalars(select(JobItem).where(JobItem.job_id == job_id)).all()
        assert len(items) == 1
        execute_weibo_post(session, client=None, job=job, now=NOW)
        session.commit()
        item = session.scalars(select(JobItem).where(JobItem.job_id == job_id)).one()
        assert item.status == "succeeded"
        assert json.loads(item.result)["id"] == "999"
        assert session.get(Job, job_id).status == "succeeded"


def test_unbind_weibo_account(client):
    user_id = register(client, email="unbind-weibo@example.com")
    with client.app.state.session_factory() as session:
        account_id = add_weibo_account(session, user_id, "3003", "解绑号")
    assert client.delete(f"/api/weibo/accounts/{account_id}").status_code == 200
    assert client.get("/api/weibo/accounts").json() == []
