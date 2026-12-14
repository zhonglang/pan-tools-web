import json
from datetime import datetime, timedelta, timezone

from sqlalchemy import select

from app.core.crypto import encrypt_cookie
from app.models import (
    Job,
    JobItem,
    LibraryItem,
    PanAccount,
    TiebaAccount,
    User,
    WeiboAccount,
    WeiboManjuRun,
)
from app.pans.baidu import DirEntry
from app.services.weibo import MEDIA_ROOT, execute_weibo_post
from app.services.weibo_manju import (
    DEFAULT_WEIBO_MANJU_PROMPT,
    compose_pan_comment,
    find_library_item_by_code,
    set_image_source,
)
from tests.test_transfers import KEY

NOW = datetime(2026, 11, 26, 4, 0, tzinfo=timezone.utc)
PAN_COOKIE = "BDUSS=manju-image"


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


def add_pan_account(session, user_id: int, provider: str = "baidu") -> int:
    account = PanAccount(
        user_id=user_id,
        provider=provider,
        nickname=f"{provider}-配图",
        cookie_ciphertext=encrypt_cookie(PAN_COOKIE, KEY),
        status="valid",
    )
    session.add(account)
    session.commit()
    session.refresh(account)
    return account.id


def seed_image_source(session, user_id: int, account_id: int, directory: str = "/漫剧图") -> None:
    set_image_source(
        session,
        user_id,
        account_id=account_id,
        directory=directory,
        label="漫剧图",
    )
    session.commit()


def add_tieba_account(session, user_id: int, uid: str = "tb1", name: str = "贴吧号") -> int:
    account = TiebaAccount(
        user_id=user_id,
        tieba_uid=uid,
        screen_name=name,
        avatar_url=None,
        cookie_ciphertext=encrypt_cookie("BDUSS=tieba; STOKEN=st", KEY),
        status="valid",
        created_at=NOW,
        updated_at=NOW,
    )
    session.add(account)
    session.commit()
    session.refresh(account)
    return account.id


class FakePanAdapter:
    def __init__(self, tree: dict[str, list[DirEntry]], files: dict[str, bytes]):
        self.tree = tree
        self.files = files
        self.warmed = PAN_COOKIE

    def prepare(self, cookie: str) -> str:
        return cookie

    def list_dir(self, cookie: str, directory: str) -> list[DirEntry]:
        return list(self.tree.get(directory, []))

    def open_download(self, cookie: str, path: str):
        data = self.files[path]
        return iter([data])


def install_fake_pan(monkeypatch, tree: dict[str, list[DirEntry]], files: dict[str, bytes]):
    adapter = FakePanAdapter(tree, files)
    monkeypatch.setattr(
        "app.services.weibo_manju.adapter_for", lambda provider, client: adapter
    )
    return adapter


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


def test_compose_pan_comment_variants():
    full = LibraryItem(
        user_id=1,
        prefix="310",
        name="可乐",
        baidu_url="https://pan.baidu.com/s/bd",
        quark_url="https://pan.quark.cn/s/qk",
        xunlei_url="https://pan.xunlei.com/s/xl#",
    )
    assert compose_pan_comment(full) == (
        "渡：https://pan.baidu.com/s/bd\n"
        "跨：https://pan.quark.cn/s/qk\n"
        "汛：https://pan.xunlei.com/s/xl"
    )
    partial = LibraryItem(
        user_id=1,
        prefix="310",
        name="可乐",
        baidu_url="https://pan.baidu.com/s/bd",
        quark_url="",
        xunlei_url="https://pan.xunlei.com/s/xl",
    )
    assert compose_pan_comment(partial) == (
        "渡：https://pan.baidu.com/s/bd\n"
        "汛：https://pan.xunlei.com/s/xl"
    )
    empty = LibraryItem(
        user_id=1, prefix="310", name="空", baidu_url="", quark_url="", xunlei_url=""
    )
    assert compose_pan_comment(empty) == ""
    assert compose_pan_comment(None) == ""
    assert compose_pan_comment(full, for_tieba=True) == (
        "渡：[url]https://pan.baidu.com/s/bd[/url]\n"
        "--------\n"
        "跨：[url]https://pan.quark.cn/s/qk[/url]\n"
        "--------\n"
        "汛：[url]https://pan.xunlei.com/s/xl[/url]"
    )


def test_parse_llm_json_strips_fence():
    from app.adapters.doubao import parse_manju_payload

    raw = '```json\n{"weibo":["a","b"],"tieba":{"title":"t","body":"x"}}\n```'
    out = parse_manju_payload(raw, expect_n=2)
    assert out["weibo"] == ["a", "b"]
    assert out["tieba"] == {"title": "t", "body": "x"}


def test_parse_llm_json_extracts_embedded_object():
    from app.adapters.doubao import parse_manju_payload

    raw = '说明如下：\n{"weibo":["a","b"],"tieba":{"title":"t","body":"x"}}\n完'
    out = parse_manju_payload(raw, expect_n=2)
    assert out["weibo"] == ["a", "b"]


def test_doubao_responses_uses_web_search_tool():
    from app.adapters.doubao import chat

    captured: dict = {}

    class FakeResponse:
        status_code = 200
        text = ""

        def json(self):
            return {
                "status": "completed",
                "output": [
                    {
                        "type": "message",
                        "role": "assistant",
                        "content": [
                            {"type": "output_text", "text": '{"ok":true}'}
                        ],
                    }
                ],
            }

    class FakeClient:
        def post(self, url, headers=None, json=None, timeout=None):
            captured["url"] = url
            captured["json"] = json
            return FakeResponse()

    out = chat(
        FakeClient(),
        api_key="k",
        base_url="https://ark.example/api/v3",
        model="m",
        system="s",
        user="u",
        web_search=True,
    )
    assert out == '{"ok":true}'
    assert captured["url"].endswith("/responses")
    assert captured["json"]["stream"] is False
    assert captured["json"]["instructions"] == "s"
    assert captured["json"]["tools"] == [{"type": "web_search"}]
    assert captured["json"]["input"][0]["content"][0]["type"] == "input_text"

    chat(
        FakeClient(),
        api_key="k",
        base_url="https://ark.example/api/v3",
        model="m",
        system="s",
        user="u",
        web_search=False,
    )
    assert "tools" not in captured["json"]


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
    seen: dict = {}

    def fake_chat(*args, **kwargs):
        seen.update(kwargs)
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
    assert seen.get("web_search") is True
    assert "不要介绍某一集" in seen.get("user", "")
    get_settings.cache_clear()


def test_manju_image_source_roundtrip_defaults_baidu(client):
    user_id = register(client, email="manju-image-cfg@example.com")
    with client.app.state.session_factory() as session:
        pan_id = add_pan_account(session, user_id, "baidu")
    empty = client.get("/api/settings/weibo-manju-image-source")
    assert empty.status_code == 200
    assert empty.json() is None
    saved = client.put(
        "/api/settings/weibo-manju-image-source",
        json={"account_id": pan_id, "directory": "/漫剧图", "label": "漫剧图"},
    )
    assert saved.status_code == 200, saved.text
    body = saved.json()
    assert body["account_id"] == pan_id
    assert body["directory"] == "/漫剧图"
    assert body["provider"] == "baidu"
    again = client.get("/api/settings/weibo-manju-image-source")
    assert again.status_code == 200
    assert again.json()["directory"] == "/漫剧图"


def test_manju_post_with_code_picks_images(client, monkeypatch):
    user_id = register(client, email="manju-post-code@example.com")
    get_settings = _enable_doubao(monkeypatch)

    def fake_chat(*args, **kwargs):
        return json.dumps(
            {
                "weibo": ["文案A", "文案B"],
                "tieba": {"title": "贴吧T", "body": "贴吧B"},
            },
            ensure_ascii=False,
        )

    monkeypatch.setattr("app.adapters.doubao.chat", fake_chat)
    monkeypatch.setattr(
        "app.services.weibo_manju.random.sample", lambda seq, k: list(seq)[:k]
    )
    install_fake_pan(
        monkeypatch,
        {
            "/漫剧图": [DirEntry(name="001", path="/漫剧图/001", is_dir=True)],
            "/漫剧图/001": [
                DirEntry(name="a.jpg", path="/漫剧图/001/a.jpg", is_dir=False),
                DirEntry(name="b.png", path="/漫剧图/001/b.png", is_dir=False),
            ],
        },
        {"/漫剧图/001/a.jpg": b"img-a", "/漫剧图/001/b.png": b"img-b"},
    )

    with client.app.state.session_factory() as session:
        a1 = add_weibo_account(session, user_id, "5001", "号1")
        a2 = add_weibo_account(session, user_id, "5002", "号2")
        pan_id = add_pan_account(session, user_id, "baidu")
        seed_image_source(session, user_id, pan_id)
        session.add(
            LibraryItem(
                user_id=user_id,
                prefix="001",
                name="朝朝入梦",
                baidu_url="https://pan.baidu.com/s/a",
                quark_url="https://pan.quark.cn/s/b",
                xunlei_url="",
                created_at=NOW,
                updated_at=NOW,
            )
        )
        session.commit()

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
        for item in items:
            payload = json.loads(item.input_text)
            assert payload["comment_expected"] is True
            assert payload["comment"] == (
                "渡：https://pan.baidu.com/s/a\n跨：https://pan.quark.cn/s/b"
            )
        for account_id in (a1, a2):
            sub = MEDIA_ROOT / job.directory / str(account_id)
            assert sub.is_dir()
            assert list(sub.iterdir())
        run = session.scalars(
            select(WeiboManjuRun).where(WeiboManjuRun.job_id == job_id)
        ).one()
        assert run.tieba_title == "贴吧T"
        assert run.code == "001"
        assert find_library_item_by_code(session, user_id, "1").prefix == "001"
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
        payload = json.loads(item.input_text)
        assert payload["text"] == "纯文字"
        assert "comment_expected" not in payload
        assert "comment" not in payload
    get_settings.cache_clear()


def test_manju_post_auto_comment_off_skips_comment_fields(client, monkeypatch):
    user_id = register(client, email="manju-no-comment@example.com")
    get_settings = _enable_doubao(monkeypatch)
    install_fake_pan(
        monkeypatch,
        {
            "/漫剧图": [DirEntry(name="001", path="/漫剧图/001", is_dir=True)],
            "/漫剧图/001": [
                DirEntry(name="a.jpg", path="/漫剧图/001/a.jpg", is_dir=False),
            ],
        },
        {"/漫剧图/001/a.jpg": b"img"},
    )

    monkeypatch.setattr(
        "app.adapters.doubao.chat",
        lambda *args, **kwargs: json.dumps(
            {"weibo": ["不评论"], "tieba": {"title": "t", "body": "b"}},
            ensure_ascii=False,
        ),
    )
    with client.app.state.session_factory() as session:
        account_id = add_weibo_account(session, user_id, "5004", "关评论号")
        pan_id = add_pan_account(session, user_id, "baidu")
        seed_image_source(session, user_id, pan_id)
        session.add(
            LibraryItem(
                user_id=user_id,
                prefix="001",
                name="有链接",
                baidu_url="https://pan.baidu.com/s/a",
                quark_url="",
                xunlei_url="https://pan.xunlei.com/s/xl#",
                created_at=NOW,
                updated_at=NOW,
            )
        )
        session.commit()

    response = client.post(
        "/api/weibo/manju/posts",
        json={
            "title": "关闭评论",
            "code": "001",
            "account_ids": [account_id],
            "auto_comment": False,
        },
    )
    assert response.status_code == 201, response.text
    job_id = response.json()["id"]
    with client.app.state.session_factory() as session:
        item = session.scalars(select(JobItem).where(JobItem.job_id == job_id)).one()
        payload = json.loads(item.input_text)
        assert "comment_expected" not in payload
        assert "comment" not in payload
    get_settings.cache_clear()


def test_execute_auto_comment_success_and_failure(client, monkeypatch):
    user_id = register(client, email="manju-comment@example.com")
    get_settings = _enable_doubao(monkeypatch)
    install_fake_pan(
        monkeypatch,
        {
            "/漫剧图": [DirEntry(name="310", path="/漫剧图/310", is_dir=True)],
            "/漫剧图/310": [
                DirEntry(name="a.jpg", path="/漫剧图/310/a.jpg", is_dir=False),
            ],
        },
        {"/漫剧图/310/a.jpg": b"img"},
    )

    def fake_chat(*args, **kwargs):
        return json.dumps(
            {
                "weibo": ["文案一", "文案二"],
                "tieba": {"title": "t", "body": "b"},
            },
            ensure_ascii=False,
        )

    monkeypatch.setattr("app.adapters.doubao.chat", fake_chat)
    monkeypatch.setattr(
        "app.services.weibo.publish_status",
        lambda client_obj, cookie, text, images: {
            "idstr": "888",
            "id": 888,
            "text": text,
        },
    )
    comment_calls: list[tuple[str, str]] = []

    def fake_comment(client_obj, cookie, mid, content):
        from app.adapters.weibo import WeiboApiError

        comment_calls.append((mid, content))
        if len(comment_calls) == 2:
            raise WeiboApiError("评论太频繁")
        return {"idstr": "c1", "id": "c1"}

    monkeypatch.setattr("app.services.weibo.create_comment", fake_comment)

    with client.app.state.session_factory() as session:
        a1 = add_weibo_account(session, user_id, "7001", "评1")
        a2 = add_weibo_account(session, user_id, "7002", "评2")
        pan_id = add_pan_account(session, user_id, "baidu")
        seed_image_source(session, user_id, pan_id)
        session.add(
            LibraryItem(
                user_id=user_id,
                prefix="310",
                name="可乐",
                baidu_url="https://pan.baidu.com/s/bd",
                quark_url="",
                xunlei_url="https://pan.xunlei.com/s/xl",
                created_at=NOW,
                updated_at=NOW,
            )
        )
        session.commit()

    created = client.post(
        "/api/weibo/manju/posts",
        json={
            "title": "ai漫剧《可乐》更新至24",
            "code": "310",
            "account_ids": [a1, a2],
        },
    )
    assert created.status_code == 201, created.text
    job_id = created.json()["id"]
    with client.app.state.session_factory() as session:
        job = session.get(Job, job_id)
        execute_weibo_post(session, client=None, job=job, now=NOW)
        session.commit()
        items = list(
            session.scalars(
                select(JobItem).where(JobItem.job_id == job_id).order_by(JobItem.id)
            )
        )
        assert session.get(Job, job_id).status == "succeeded"
        assert all(item.status == "succeeded" for item in items)
        first = json.loads(items[0].result)
        second = json.loads(items[1].result)
        assert first["comment_id"] == "c1"
        assert second["comment_error"] == "评论太频繁"
    assert len(comment_calls) == 2
    assert comment_calls[0][0] == "888"
    assert "渡：https://pan.baidu.com/s/bd" in comment_calls[0][1]
    assert "汛：https://pan.xunlei.com/s/xl" in comment_calls[0][1]
    get_settings.cache_clear()


def test_execute_comment_skipped_when_no_links(client, monkeypatch):
    user_id = register(client, email="manju-comment-skip@example.com")
    get_settings = _enable_doubao(monkeypatch)
    install_fake_pan(
        monkeypatch,
        {
            "/漫剧图": [DirEntry(name="999", path="/漫剧图/999", is_dir=True)],
            "/漫剧图/999": [
                DirEntry(name="a.jpg", path="/漫剧图/999/a.jpg", is_dir=False),
            ],
        },
        {"/漫剧图/999/a.jpg": b"img"},
    )

    monkeypatch.setattr(
        "app.adapters.doubao.chat",
        lambda *args, **kwargs: json.dumps(
            {"weibo": ["只有图"], "tieba": {"title": "t", "body": "b"}},
            ensure_ascii=False,
        ),
    )
    monkeypatch.setattr(
        "app.services.weibo.publish_status",
        lambda client_obj, cookie, text, images: {
            "idstr": "777",
            "id": 777,
            "text": text,
        },
    )
    called = {"n": 0}

    def fake_comment(*args, **kwargs):
        called["n"] += 1
        return {"idstr": "x"}

    monkeypatch.setattr("app.services.weibo.create_comment", fake_comment)

    with client.app.state.session_factory() as session:
        account_id = add_weibo_account(session, user_id, "8001", "跳过号")
        pan_id = add_pan_account(session, user_id, "baidu")
        seed_image_source(session, user_id, pan_id)

    created = client.post(
        "/api/weibo/manju/posts",
        json={
            "title": "无库条目",
            "code": "999",
            "account_ids": [account_id],
        },
    )
    assert created.status_code == 201, created.text
    job_id = created.json()["id"]
    with client.app.state.session_factory() as session:
        job = session.get(Job, job_id)
        execute_weibo_post(session, client=None, job=job, now=NOW)
        session.commit()
        item = session.scalars(select(JobItem).where(JobItem.job_id == job_id)).one()
        result = json.loads(item.result)
        assert item.status == "succeeded"
        assert "comment_skipped" in result
        assert "comment_id" not in result
    assert called["n"] == 0
    get_settings.cache_clear()


def test_execute_loads_per_account_images(client, monkeypatch):
    user_id = register(client, email="manju-exec@example.com")
    get_settings = _enable_doubao(monkeypatch)
    install_fake_pan(
        monkeypatch,
        {
            "/漫剧图": [DirEntry(name="002", path="/漫剧图/002", is_dir=True)],
            "/漫剧图/002": [
                DirEntry(name="only.jpg", path="/漫剧图/002/only.jpg", is_dir=False),
            ],
        },
        {"/漫剧图/002/only.jpg": b"solo"},
    )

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
        pan_id = add_pan_account(session, user_id, "baidu")
        seed_image_source(session, user_id, pan_id)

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


def test_manju_post_code_without_image_source_fails(client, monkeypatch):
    user_id = register(client, email="manju-no-source@example.com")
    get_settings = _enable_doubao(monkeypatch)
    monkeypatch.setattr(
        "app.adapters.doubao.chat",
        lambda *args, **kwargs: json.dumps(
            {"weibo": ["无源"], "tieba": {"title": "t", "body": "b"}},
            ensure_ascii=False,
        ),
    )
    with client.app.state.session_factory() as session:
        account_id = add_weibo_account(session, user_id, "9001", "无源号")
    response = client.post(
        "/api/weibo/manju/posts",
        json={"title": "缺配置", "code": "001", "account_ids": [account_id]},
    )
    assert response.status_code == 422
    assert "配图网盘目录" in response.json()["detail"]
    get_settings.cache_clear()


def test_manju_auto_tieba_requires_account_and_forum(client, monkeypatch):
    user_id = register(client, email="manju-tieba-req@example.com")
    get_settings = _enable_doubao(monkeypatch)
    monkeypatch.setattr(
        "app.adapters.doubao.chat",
        lambda *args, **kwargs: json.dumps(
            {"weibo": ["文"], "tieba": {"title": "吧标题", "body": "吧正文"}},
            ensure_ascii=False,
        ),
    )
    with client.app.state.session_factory() as session:
        account_id = add_weibo_account(session, user_id, "9101", "微")
    missing_account = client.post(
        "/api/weibo/manju/posts",
        json={
            "title": "发贴吧",
            "account_ids": [account_id],
            "auto_tieba": True,
        },
    )
    assert missing_account.status_code == 422
    assert "贴吧发帖账号" in missing_account.json()["detail"]
    get_settings.cache_clear()


def test_manju_auto_tieba_appends_item_and_executes(client, monkeypatch):
    user_id = register(client, email="manju-tieba-run@example.com")
    get_settings = _enable_doubao(monkeypatch)
    monkeypatch.setattr(
        "app.adapters.doubao.chat",
        lambda *args, **kwargs: json.dumps(
            {
                "weibo": ["微博文"],
                "tieba": {"title": "贴吧标题", "body": "贴吧正文"},
            },
            ensure_ascii=False,
        ),
    )
    monkeypatch.setattr(
        "app.services.weibo.publish_status",
        lambda client_obj, cookie, text, images: {
            "idstr": "wb1",
            "id": 1,
            "text": text,
        },
    )
    thread_calls: list[dict] = []
    reply_calls: list[dict] = []

    def fake_thread(client_obj, cookie, *, forum, title, content, images=None):
        thread_calls.append(
            {
                "forum": forum,
                "title": title,
                "content": content,
                "images": len(images or []),
            }
        )
        return {
            "tid": "555",
            "fid": "66",
            "forum": forum,
            "url": "https://tieba.baidu.com/p/555",
        }

    def fake_reply(client_obj, cookie, *, forum, fid, tid, content):
        reply_calls.append({"tid": tid, "content": content, "fid": fid})
        return {"pid": "p1", "tid": tid}

    monkeypatch.setattr("app.services.weibo.tieba_create_thread", fake_thread)
    monkeypatch.setattr("app.services.weibo.tieba_create_reply", fake_reply)
    monkeypatch.setattr(
        "app.services.weibo_manju.resolve_post_forum",
        lambda session, client_obj, user_id, account, preferred=None: (
            (preferred or "").strip() or "默认吧"
        ),
    )
    install_fake_pan(
        monkeypatch,
        {
            "/漫剧图": [DirEntry(name="120", path="/漫剧图/120", is_dir=True)],
            "/漫剧图/120": [
                DirEntry(name="a.jpg", path="/漫剧图/120/a.jpg", is_dir=False),
            ],
        },
        {"/漫剧图/120/a.jpg": b"pic"},
    )

    with client.app.state.session_factory() as session:
        weibo_id = add_weibo_account(session, user_id, "9201", "微1")
        first_tieba = add_tieba_account(session, user_id, "tb-a", "贴吧甲")
        second_tieba = add_tieba_account(session, user_id, "tb-b", "贴吧乙")
        pan_id = add_pan_account(session, user_id)
        seed_image_source(session, user_id, pan_id)
        session.add(
            LibraryItem(
                user_id=user_id,
                prefix="120",
                name="测",
                baidu_url="https://pan.baidu.com/s/x",
                quark_url="",
                xunlei_url="",
                created_at=NOW,
                updated_at=NOW,
            )
        )
        session.commit()

    created = client.post(
        "/api/weibo/manju/posts",
        json={
            "title": "更新",
            "code": "120",
            "account_ids": [weibo_id],
            "auto_comment": True,
            "auto_tieba": True,
            "tieba_forum": "覆盖吧",
            "tieba_account_id": second_tieba,
        },
    )
    assert created.status_code == 201, created.text
    job_id = created.json()["id"]
    with client.app.state.session_factory() as session:
        items = list(
            session.scalars(
                select(JobItem).where(JobItem.job_id == job_id).order_by(JobItem.id)
            )
        )
        assert len(items) == 2
        tieba_payload = json.loads(items[1].input_text)
        assert tieba_payload["channel"] == "tieba"
        assert tieba_payload["forum"] == "覆盖吧"
        assert tieba_payload["tieba_account_id"] == second_tieba
        assert tieba_payload["tieba_account_id"] != first_tieba
        assert tieba_payload["image_account_id"] == weibo_id
        assert "渡：https://pan.baidu.com/s/x" in tieba_payload["comment"]
        job = session.get(Job, job_id)
        execute_weibo_post(session, client=None, job=job, now=NOW)
        session.commit()
        items = list(
            session.scalars(
                select(JobItem).where(JobItem.job_id == job_id).order_by(JobItem.id)
            )
        )
        assert all(item.status == "succeeded" for item in items)
        result = json.loads(items[1].result)
        assert result["tid"] == "555"
        assert result["comment_id"] == "p1"
    assert thread_calls[0]["forum"] == "覆盖吧"
    assert thread_calls[0]["images"] == 1
    assert reply_calls[0]["tid"] == "555"
    get_settings.cache_clear()


def test_manju_auto_tieba_defaults_to_first_liked_forum(client, monkeypatch):
    user_id = register(client, email="manju-tieba-first@example.com")
    get_settings = _enable_doubao(monkeypatch)
    monkeypatch.setattr(
        "app.adapters.doubao.chat",
        lambda *args, **kwargs: json.dumps(
            {"weibo": ["文"], "tieba": {"title": "t", "body": "b"}},
            ensure_ascii=False,
        ),
    )
    monkeypatch.setattr(
        "app.services.weibo_manju.resolve_post_forum",
        lambda session, client_obj, user_id, account, preferred=None: (
            (preferred or "").strip() or "ai漫剧"
        ),
    )
    with client.app.state.session_factory() as session:
        weibo_id = add_weibo_account(session, user_id, "9401", "微")
        add_tieba_account(session, user_id, "tb-first", "贴吧甲")
        pan_id = add_pan_account(session, user_id)
        seed_image_source(session, user_id, pan_id)
        session.commit()
    created = client.post(
        "/api/weibo/manju/posts",
        json={
            "title": "默认第一吧",
            "account_ids": [weibo_id],
            "auto_tieba": True,
        },
    )
    assert created.status_code == 201, created.text
    job_id = created.json()["id"]
    with client.app.state.session_factory() as session:
        items = list(
            session.scalars(
                select(JobItem).where(JobItem.job_id == job_id).order_by(JobItem.id)
            )
        )
        assert len(items) == 2
        assert json.loads(items[1].input_text)["forum"] == "ai漫剧"
    get_settings.cache_clear()


def test_manju_auto_tieba_off_has_no_tieba_item(client, monkeypatch):
    user_id = register(client, email="manju-tieba-off@example.com")
    get_settings = _enable_doubao(monkeypatch)
    monkeypatch.setattr(
        "app.adapters.doubao.chat",
        lambda *args, **kwargs: json.dumps(
            {"weibo": ["文"], "tieba": {"title": "t", "body": "b"}},
            ensure_ascii=False,
        ),
    )
    with client.app.state.session_factory() as session:
        account_id = add_weibo_account(session, user_id, "9301", "微")
        add_tieba_account(session, user_id)
        session.commit()
    created = client.post(
        "/api/weibo/manju/posts",
        json={"title": "不发贴吧", "account_ids": [account_id], "auto_tieba": False},
    )
    assert created.status_code == 201, created.text
    job_id = created.json()["id"]
    with client.app.state.session_factory() as session:
        items = list(
            session.scalars(select(JobItem).where(JobItem.job_id == job_id))
        )
        assert len(items) == 1
        assert "channel" not in json.loads(items[0].input_text)
    get_settings.cache_clear()


def test_manju_auto_tieba_only_generates_picks_images_and_executes(client, monkeypatch):
    user_id = register(client, email="manju-tieba-only@example.com")
    get_settings = _enable_doubao(monkeypatch)
    monkeypatch.setattr(
        "app.adapters.doubao.chat",
        lambda *args, **kwargs: json.dumps(
            {
                "weibo": ["占位微博文"],
                "tieba": {"title": "仅贴吧标题", "body": "仅贴吧正文"},
            },
            ensure_ascii=False,
        ),
    )
    thread_calls: list[dict] = []
    reply_calls: list[dict] = []

    def fake_thread(client_obj, cookie, *, forum, title, content, images=None):
        thread_calls.append(
            {
                "forum": forum,
                "title": title,
                "content": content,
                "images": len(images or []),
            }
        )
        return {
            "tid": "666",
            "fid": "77",
            "forum": forum,
            "url": "https://tieba.baidu.com/p/666",
        }

    def fake_reply(client_obj, cookie, *, forum, fid, tid, content):
        reply_calls.append({"tid": tid, "content": content, "fid": fid})
        return {"pid": "p2", "tid": tid}

    monkeypatch.setattr("app.services.weibo.tieba_create_thread", fake_thread)
    monkeypatch.setattr("app.services.weibo.tieba_create_reply", fake_reply)
    monkeypatch.setattr(
        "app.services.weibo_manju.resolve_post_forum",
        lambda session, client_obj, user_id, account, preferred=None: (
            (preferred or "").strip() or "默认吧"
        ),
    )
    install_fake_pan(
        monkeypatch,
        {
            "/漫剧图": [DirEntry(name="130", path="/漫剧图/130", is_dir=True)],
            "/漫剧图/130": [
                DirEntry(name="cover.jpg", path="/漫剧图/130/cover.jpg", is_dir=False),
            ],
        },
        {"/漫剧图/130/cover.jpg": b"tieba-only-pic"},
    )

    with client.app.state.session_factory() as session:
        tieba_id = add_tieba_account(session, user_id, "tb-only", "仅贴吧号")
        pan_id = add_pan_account(session, user_id)
        seed_image_source(session, user_id, pan_id)
        session.add(
            LibraryItem(
                user_id=user_id,
                prefix="130",
                name="仅贴吧剧",
                baidu_url="https://pan.baidu.com/s/only",
                quark_url="",
                xunlei_url="",
                created_at=NOW,
                updated_at=NOW,
            )
        )
        session.commit()

    created = client.post(
        "/api/weibo/manju/posts",
        json={
            "title": "仅贴吧更新",
            "code": "130",
            "account_ids": [],
            "auto_comment": True,
            "auto_tieba": True,
            "tieba_forum": "漫剧专吧",
            "tieba_account_id": tieba_id,
        },
    )
    assert created.status_code == 201, created.text
    job_id = created.json()["id"]
    with client.app.state.session_factory() as session:
        items = list(
            session.scalars(
                select(JobItem).where(JobItem.job_id == job_id).order_by(JobItem.id)
            )
        )
        assert len(items) == 1
        tieba_payload = json.loads(items[0].input_text)
        assert tieba_payload["channel"] == "tieba"
        assert tieba_payload["forum"] == "漫剧专吧"
        assert tieba_payload["tieba_account_id"] == tieba_id
        assert tieba_payload["image_account_id"] == 0
        assert "https://pan.baidu.com/s/only" in tieba_payload["comment"]
        job = session.get(Job, job_id)
        execute_weibo_post(session, client=None, job=job, now=NOW)
        session.commit()
        assert session.get(JobItem, items[0].id).status == "succeeded"
        assert session.get(Job, job_id).status == "succeeded"
    assert thread_calls == [
        {"forum": "漫剧专吧", "title": "仅贴吧标题", "content": "仅贴吧正文", "images": 1}
    ]
    assert len(reply_calls) == 1
    assert reply_calls[0]["tid"] == "666"
    get_settings.cache_clear()


def test_manju_codes_lists_only_existing_dirs_with_library_names(
    client, monkeypatch
):
    user_id = register(client, email="manju-codes@example.com")

    unconfigured = client.get("/api/weibo/manju/codes")
    assert unconfigured.status_code == 200, unconfigured.text
    assert unconfigured.json() == {"configured": False, "codes": []}

    install_fake_pan(
        monkeypatch,
        {
            "/漫剧图": [
                DirEntry(name="010", path="/漫剧图/010", is_dir=True),
                DirEntry(name="001", path="/漫剧图/001", is_dir=True),
                DirEntry(name="099", path="/漫剧图/099", is_dir=True),
                DirEntry(name="readme.txt", path="/漫剧图/readme.txt", is_dir=False),
            ]
        },
        {},
    )

    with client.app.state.session_factory() as session:
        pan_id = add_pan_account(session, user_id, "baidu")
        seed_image_source(session, user_id, pan_id, "/漫剧图")
        session.add_all(
            [
                LibraryItem(
                    user_id=user_id,
                    prefix="001",
                    name="朝朝入梦",
                    baidu_url="",
                    quark_url="",
                    xunlei_url="",
                    created_at=NOW,
                    updated_at=NOW,
                ),
                LibraryItem(
                    user_id=user_id,
                    prefix="003",
                    name="不在配图目录的剧",
                    baidu_url="",
                    quark_url="",
                    xunlei_url="",
                    created_at=NOW,
                    updated_at=NOW,
                ),
                LibraryItem(
                    user_id=user_id,
                    prefix="10",
                    name="第十部剧",
                    baidu_url="",
                    quark_url="",
                    xunlei_url="",
                    created_at=NOW,
                    updated_at=NOW,
                ),
            ]
        )
        session.commit()

    resp = client.get("/api/weibo/manju/codes")
    assert resp.status_code == 200, resp.text
    assert resp.json() == {
        "configured": True,
        "codes": [
            {"code": "001", "name": "朝朝入梦"},
            {"code": "010", "name": "第十部剧"},
            {"code": "099", "name": ""},
        ],
    }
