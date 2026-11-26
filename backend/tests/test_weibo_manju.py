import json
from datetime import datetime, timedelta, timezone
from sqlalchemy import select

from app.core.crypto import encrypt_cookie
from app.models import Job, JobItem, User, WeiboAccount, WeiboManjuRun
from app.services.weibo import MEDIA_ROOT, execute_weibo_post
from app.services.weibo_manju import DEFAULT_WEIBO_MANJU_PROMPT
from tests.test_transfers import KEY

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


def add_weibo_account(session, user_id: int, uid: str, name: str) -> int:
    account = WeiboAccount(
        user_id=user_id,
        weibo_uid=uid,
        screen_name=name,
        avatar_url=None,
        cookie_ciphertext=encrypt_cookie("SUB=x; SUBP=y", KEY),
        status="valid",
        created_at=NOW,
        updated_at=NOW,
    )
    session.add(account)
    session.commit()
    session.refresh(account)
    return account.id


def _enable_doubao(monkeypatch):
    monkeypatch.setenv("DOUBAO_API_KEY", "test-key")
    monkeypatch.setenv("DOUBAO_MODEL", "test-model")
    from app.core.config import get_settings

    get_settings.cache_clear()
    return get_settings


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
    get_settings = _enable_doubao(monkeypatch)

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
    get_settings = _enable_doubao(monkeypatch)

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


def test_manju_post_with_code_picks_images(client, monkeypatch, tmp_path):
    user_id = register(client, email="manju-post-code@example.com")
    get_settings = _enable_doubao(monkeypatch)
    image_root = tmp_path / "pics"
    folder = image_root / "001"
    folder.mkdir(parents=True)
    (folder / "a.jpg").write_bytes(b"img-a")
    (folder / "b.png").write_bytes(b"img-b")
    monkeypatch.setenv("WEIBO_MANJU_IMAGE_ROOT", str(image_root))
    get_settings.cache_clear()

    def fake_chat(*args, **kwargs):
        return json.dumps(
            {
                "weibo": ["文案A", "文案B"],
                "tieba": {"title": "贴吧T", "body": "贴吧B"},
            },
            ensure_ascii=False,
        )

    monkeypatch.setattr("app.adapters.doubao.chat", fake_chat)
    monkeypatch.setattr("app.services.weibo_manju.random.sample", lambda seq, k: list(seq)[:k])

    with client.app.state.session_factory() as session:
        a1 = add_weibo_account(session, user_id, "5001", "号1")
        a2 = add_weibo_account(session, user_id, "5002", "号2")

    response = client.post(
        "/api/weibo/manju/posts",
        json={
            "title": "朝朝入梦更新至90集",
            "code": "001",
            "account_ids": [a1, a2],
        },
    )
    assert response.status_code == 201, response.text
    job_id = response.json()["id"]
    with client.app.state.session_factory() as session:
        job = session.get(Job, job_id)
        assert job.directory
        items = list(
            session.scalars(
                select(JobItem).where(JobItem.job_id == job_id).order_by(JobItem.id)
            )
        )
        texts = [json.loads(item.input_text)["text"] for item in items]
        assert texts == ["文案A", "文案B"]
        for account_id in (a1, a2):
            sub = MEDIA_ROOT / job.directory / str(account_id)
            assert sub.is_dir()
            assert list(sub.iterdir())
        run = session.scalars(
            select(WeiboManjuRun).where(WeiboManjuRun.job_id == job_id)
        ).one()
        assert run.tieba_title == "贴吧T"
        assert run.code == "001"
    get_settings.cache_clear()


def test_manju_post_without_code_no_image_subdir(client, monkeypatch):
    user_id = register(client, email="manju-post-plain@example.com")
    get_settings = _enable_doubao(monkeypatch)

    def fake_chat(*args, **kwargs):
        return json.dumps(
            {
                "weibo": ["纯文字"],
                "tieba": {"title": "t", "body": "b"},
            },
            ensure_ascii=False,
        )

    monkeypatch.setattr("app.adapters.doubao.chat", fake_chat)
    with client.app.state.session_factory() as session:
        account_id = add_weibo_account(session, user_id, "5003", "纯文号")

    response = client.post(
        "/api/weibo/manju/posts",
        json={"title": "无图更新", "account_ids": [account_id]},
    )
    assert response.status_code == 201, response.text
    job_id = response.json()["id"]
    with client.app.state.session_factory() as session:
        job = session.get(Job, job_id)
        assert job.directory == ""
        item = session.scalars(select(JobItem).where(JobItem.job_id == job_id)).one()
        assert json.loads(item.input_text)["text"] == "纯文字"
    get_settings.cache_clear()


def test_execute_loads_per_account_images(client, monkeypatch, tmp_path):
    user_id = register(client, email="manju-exec@example.com")
    get_settings = _enable_doubao(monkeypatch)
    image_root = tmp_path / "pics"
    folder = image_root / "002"
    folder.mkdir(parents=True)
    (folder / "only.jpg").write_bytes(b"solo")
    monkeypatch.setenv("WEIBO_MANJU_IMAGE_ROOT", str(image_root))
    get_settings.cache_clear()

    def fake_chat(*args, **kwargs):
        return json.dumps(
            {
                "weibo": ["账号一文案", "账号二文案"],
                "tieba": {"title": "t", "body": "b"},
            },
            ensure_ascii=False,
        )

    monkeypatch.setattr("app.adapters.doubao.chat", fake_chat)
    seen: list[tuple[str, int]] = []

    def fake_publish(client_obj, cookie, text, images):
        seen.append((text, len(images)))
        return {"idstr": "1", "id": 1, "text": text}

    monkeypatch.setattr("app.services.weibo.publish_status", fake_publish)
    with client.app.state.session_factory() as session:
        a1 = add_weibo_account(session, user_id, "6001", "执行1")
        a2 = add_weibo_account(session, user_id, "6002", "执行2")

    created = client.post(
        "/api/weibo/manju/posts",
        json={
            "title": "执行测试",
            "code": "002",
            "account_ids": [a1, a2],
        },
    )
    assert created.status_code == 201, created.text
    job_id = created.json()["id"]
    with client.app.state.session_factory() as session:
        job = session.get(Job, job_id)
        execute_weibo_post(session, client=None, job=job, now=NOW)
        session.commit()
        assert session.get(Job, job_id).status == "succeeded"
    assert seen == [("账号一文案", 1), ("账号二文案", 1)]
    get_settings.cache_clear()
