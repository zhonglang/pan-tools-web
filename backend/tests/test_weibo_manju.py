import json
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


def test_parse_llm_json_strips_fence():
    from app.adapters.doubao import parse_manju_payload

    raw = '```json\n{"weibo":["a","b"],"tieba":{"title":"t","body":"x"}}\n```'
    out = parse_manju_payload(raw, expect_n=2)
    assert out["weibo"] == ["a", "b"]
    assert out["tieba"] == {"title": "t", "body": "x"}


def test_generate_requires_n_texts(client, monkeypatch):
    register(client, email="manju-gen@example.com")
    monkeypatch.setenv("DOUBAO_API_KEY", "test-key")
    monkeypatch.setenv("DOUBAO_MODEL", "test-model")
    from app.core.config import get_settings

    get_settings.cache_clear()

    def fake_chat(*args, **kwargs):
        return json.dumps(
            {"weibo": ["only-one"], "tieba": {"title": "t", "body": "b"}},
            ensure_ascii=False,
        )

    monkeypatch.setattr("app.adapters.doubao.chat", fake_chat)
    response = client.post(
        "/api/weibo/manju/generate",
        json={"title": "《测试剧》更新至第3集", "account_count": 2},
    )
    assert response.status_code == 422
    get_settings.cache_clear()


def test_generate_returns_texts(client, monkeypatch):
    register(client, email="manju-gen-ok@example.com")
    monkeypatch.setenv("DOUBAO_API_KEY", "test-key")
    monkeypatch.setenv("DOUBAO_MODEL", "test-model")
    from app.core.config import get_settings

    get_settings.cache_clear()

    def fake_chat(*args, **kwargs):
        return json.dumps(
            {
                "weibo": ["文案一", "文案二"],
                "tieba": {"title": "贴吧标题", "body": "贴吧正文"},
            },
            ensure_ascii=False,
        )

    monkeypatch.setattr("app.adapters.doubao.chat", fake_chat)
    response = client.post(
        "/api/weibo/manju/generate",
        json={"title": "《测试剧》更新至第3集", "account_count": 2},
    )
    assert response.status_code == 200
    body = response.json()
    assert body["weibo_texts"] == ["文案一", "文案二"]
    assert body["tieba"]["title"] == "贴吧标题"
    get_settings.cache_clear()
