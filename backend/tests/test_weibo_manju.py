from datetime import datetime, timedelta, timezone

from sqlalchemy import select

from app.models import User
from app.services.weibo_manju import DEFAULT_WEIBO_MANJU_PROMPT

NOW = datetime(2026, 11, 26, 4, 0, tzinfo=timezone.utc)


def register(client, email="manju@example.com", plan="paid"):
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


def test_manju_prompt_roundtrip(client):
    register(client, email="manju-prompt@example.com")
    first = client.get("/api/settings/weibo-manju-prompt")
    assert first.status_code == 200
    assert first.json()["prompt"] == DEFAULT_WEIBO_MANJU_PROMPT
    assert first.json()["prompt"].strip()

    custom = "自定义漫剧提示词，产出 N 条微博。"
    saved = client.put(
        "/api/settings/weibo-manju-prompt", json={"prompt": custom}
    )
    assert saved.status_code == 200
    assert saved.json()["prompt"] == custom

    again = client.get("/api/settings/weibo-manju-prompt")
    assert again.status_code == 200
    assert again.json()["prompt"] == custom


def test_manju_prompt_requires_paid(client):
    register(client, email="manju-free@example.com", plan="free")
    assert client.get("/api/settings/weibo-manju-prompt").status_code == 403
