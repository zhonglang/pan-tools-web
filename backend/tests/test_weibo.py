import json
from datetime import datetime, timedelta, timezone

import httpx

from app.adapters import weibo as weibo_adapter
from app.adapters.weibo import WeiboApiError
from app.core.crypto import encrypt_cookie
from app.models import Job, JobItem, TiebaAccount, WeiboAccount, User
from app.pans import weibo_login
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


def add_weibo_account(session, user_id: int, uid: str, name: str, status="valid") -> int:
    account = WeiboAccount(
        user_id=user_id,
        weibo_uid=uid,
        screen_name=name,
        avatar_url=None,
        cookie_ciphertext=encrypt_cookie("SUB=x; SUBP=y", KEY),
        status=status,
        created_at=NOW,
        updated_at=NOW,
    )
    session.add(account)
    session.commit()
    session.refresh(account)
    return account.id


def test_parse_jsonp():
    raw = 'window.STK_1 && STK_1({"retcode":20000000,"data":{"qrid":"abc"}});'
    payload = weibo_login.parse_jsonp(raw)
    assert payload["data"]["qrid"] == "abc"


def test_parse_wbsso_user_extracts_uid():
    text = (
        'STK_1({"result":true,"userinfo":{"uniqueid":"8241650293",'
        '"displayname":"木木爱看漫"}});'
    )
    assert weibo_login._parse_wbsso_user(text) == ("8241650293", "木木爱看漫")
    assert weibo_login._parse_wbsso_user('STK_1({"result":false});') is None


def test_warm_does_not_call_removed_getuserinfo():
    calls: list[str] = []

    class FakeResponse:
        status_code = 200
        cookies = type("C", (), {"jar": [type("K", (), {"name": "XSRF-TOKEN", "value": "t"})()]})()

    class FakeClient:
        def get(self, url, **kwargs):
            calls.append(str(url))
            return FakeResponse()

    warmed, xsrf = weibo_adapter._warm(FakeClient(), "SUB=1")
    assert xsrf == "t"
    assert all("getuserinfo" not in url for url in calls)
    assert any("weibo.com" in url for url in calls)


def test_httpx_params_replace_existing_query():
    """回归：httpx params= 会丢掉 URL 里已有的 ticket。"""
    import httpx

    url = "https://passport.weibo.com/wbsso/login?ticket=ST-keep-me&ssosavestate=1"
    with httpx.Client() as client:
        req = client.build_request(
            "GET", url, params={"action": "login", "callback": "STK_1"}
        )
    assert "ticket=" not in str(req.url)

    fixed = weibo_login._append_query(url, action="login", callback="STK_1")
    assert "ticket=ST-keep-me" in fixed
    assert "action=login" in fixed
    assert "callback=STK_1" in fixed


def test_plan_cross_domain_hops_shapes():
    weibo_bot = weibo_login._plan_cross_domain_hops(
        [
            "https://passport.example/a",
            "https://passport.example/b?x=1",
            "https://passport.weibo.com/wbsso/login?ticket=ST-abc&ssosavestate=1",
        ]
    )
    assert "action=login" in weibo_bot[0]
    assert weibo_bot[1] == "https://passport.example/b?x=1"
    assert "ticket=ST-abc" in weibo_bot[2]
    assert "action=login" in weibo_bot[2]
    assert "callback=" in weibo_bot[2]

    csdn = weibo_login._plan_cross_domain_hops(
        [
            "https://passport.97973.com/sso/crossdomain?x=1",
            "https://passport.weibo.cn/sso/crossdomain?y=1",
            "https://passport.weibo.com/wbsso/login?ticket=ST-t&ssosavestate=2",
        ]
    )
    assert csdn[0].endswith("crossdomain?x=1")
    assert "action=login" in csdn[1]
    assert "ticket=ST-t" in csdn[2]
    assert "action=login" in csdn[2]


def test_poll_qr_maps_retcodes(monkeypatch):
    class FakeResponse:
        def __init__(self, text):
            self.status_code = 200
            self.text = text
            self.cookies = type("C", (), {"jar": []})()

    class FakeClient:
        def __init__(self, text):
            self.text = text

        def get(self, *args, **kwargs):
            return FakeResponse(self.text)

    waiting = weibo_login.poll_qr(
        FakeClient(
            'window.STK_1 && STK_1({"retcode":50114001,"msg":"未使用","data":null});'
        ),
        "q",
    )
    assert waiting.status == "waiting"

    scanned = weibo_login.poll_qr(
        FakeClient(
            'window.STK_1 && STK_1({"retcode":50114002,"msg":"已扫","data":null});'
        ),
        "q",
    )
    assert scanned.status == "scanned"

    expired = weibo_login.poll_qr(
        FakeClient(
            'window.STK_1 && STK_1({"retcode":50114003,"msg":"超时","data":null});'
        ),
        "q",
    )
    assert expired.status == "expired"

    calls = {"n": 0}

    def fake_exchange(client, alt):
        calls["n"] += 1
        assert alt == "ALT-x"
        return "SUB=1; SUBP=2; XSRF-TOKEN=tok"

    monkeypatch.setattr(weibo_login, "_exchange_alt", fake_exchange)
    ready = weibo_login.poll_qr(
        FakeClient(
            'window.STK_1 && STK_1({"retcode":20000000,"msg":"succ","data":{"alt":"ALT-x"}});'
        ),
        "q",
    )
    assert ready.status == "ready"
    assert ready.cookie == "SUB=1; SUBP=2; XSRF-TOKEN=tok"
    assert calls["n"] == 1


def test_start_qr_fetches_image_url():
    calls: list[tuple[str, dict]] = []

    class FakeResponse:
        def __init__(self, status_code, text="", content=b"", content_type="image/png"):
            self.status_code = status_code
            self.text = text
            self.content = content
            self.headers = {"content-type": content_type}

    class FakeClient:
        def get(self, url, **kwargs):
            calls.append((str(url), kwargs))
            if "qrcode/image" in str(url):
                body = (
                    'window.STK_1 && STK_1({"retcode":20000000,"data":{'
                    '"qrid":"qr-1","image":"//v2.qr.weibo.cn/inf/gen?x=1"}});'
                )
                return FakeResponse(200, text=body)
            return FakeResponse(200, content=b"\x89PNG" + b"0" * 80)

    started = weibo_login.start_qr(FakeClient())
    assert started.qrid == "qr-1"
    assert started.image.startswith(b"\x89PNG")
    assert any("v2.qr.weibo.cn" in url for url, _ in calls)
    assert any(
        kwargs.get("headers", {}).get("User-Agent")
        == weibo_login.BROWSER_HEADERS["User-Agent"]
        for _, kwargs in calls
    )


def test_publish_status_text_only(monkeypatch):
    calls = []

    class FakeResponse:
        def __init__(self, status_code=200, text="", json_data=None, cookies=None):
            self.status_code = status_code
            self.text = text
            self._json = json_data
            self.cookies = type("C", (), {"jar": cookies or []})()

        def json(self):
            if self._json is None:
                raise ValueError("no json")
            return self._json

    class FakeClient:
        def get(self, url, **kwargs):
            calls.append(("get", str(url)))
            html = '"uid":"1001","screen_name":"测号","profile_image_url":"https://x/a.jpg"'
            return FakeResponse(
                text=html,
                cookies=[type("K", (), {"name": "XSRF-TOKEN", "value": "tok"})()],
            )

        def post(self, url, **kwargs):
            calls.append(("post", str(url), kwargs.get("data")))
            return FakeResponse(
                text='{"ok":1,"data":{"id":"99","idstr":"99","text":"hi"}}',
                json_data={"ok": 1, "data": {"id": "99", "idstr": "99", "text": "hi"}},
            )

    result = weibo_adapter.publish_status(FakeClient(), "SUB=x", "你好", [])
    assert result["idstr"] == "99"
    assert any(c[0] == "post" and "statuses/update" in c[1] for c in calls)


def test_create_comment_desktop_ok():
    calls = []

    class FakeResponse:
        def __init__(self, status_code=200, text="", json_data=None, cookies=None):
            self.status_code = status_code
            self.text = text
            self._json = json_data
            self.cookies = type("C", (), {"jar": cookies or []})()

        def json(self):
            if self._json is None:
                raise ValueError("no json")
            return self._json

    class FakeClient:
        def get(self, url, **kwargs):
            calls.append(("get", str(url)))
            return FakeResponse(
                text="ok",
                cookies=[type("K", (), {"name": "XSRF-TOKEN", "value": "tok"})()],
            )

        def post(self, url, **kwargs):
            calls.append(("post", str(url), kwargs.get("data")))
            return FakeResponse(
                json_data={"ok": 1, "data": {"id": "55", "idstr": "55"}},
            )

    result = weibo_adapter.create_comment(
        FakeClient(), "SUB=x", "888", "渡：https://pan.baidu.com/s/1"
    )
    assert result["idstr"] == "55"
    assert any(c[0] == "post" and "comments/create" in c[1] for c in calls)


def test_create_comment_falls_back_to_mobile():
    calls = []

    class FakeResponse:
        def __init__(self, status_code=200, text="", json_data=None, cookies=None):
            self.status_code = status_code
            self.text = text
            self._json = json_data
            self.cookies = type("C", (), {"jar": cookies or []})()
            self.url = "https://m.weibo.cn/detail/888"

        def json(self):
            if self._json is None:
                raise ValueError("no json")
            return self._json

    class FakeClient:
        def get(self, url, **kwargs):
            calls.append(("get", str(url)))
            return FakeResponse(
                cookies=[type("K", (), {"name": "XSRF-TOKEN", "value": "tok"})()],
            )

        def post(self, url, **kwargs):
            calls.append(("post", str(url), kwargs.get("data")))
            if "weibo.com/ajax/comments/create" in str(url):
                return FakeResponse(json_data={"ok": 0, "msg": "接口错误"})
            return FakeResponse(json_data={"ok": 1, "data": {"id": "66"}})

    result = weibo_adapter.create_comment(FakeClient(), "SUB=x", "888", "跨：link")
    assert result["idstr"] == "66"
    assert any("m.weibo.cn/api/comments/create" in c[1] for c in calls if c[0] == "post")


def test_upload_pic_uses_base64():
    class FakeResponse:
        def __init__(self, text):
            self.status_code = 200
            self.text = text
            self.cookies = type("C", (), {"jar": []})()

    class FakeClient:
        def post(self, url, **kwargs):
            assert "data=base64" in str(url)
            assert "b64_data" in (kwargs.get("data") or {})
            body = {
                "code": "A00006",
                "data": {
                    "pics": {
                        "pic_1": {"ret": 1, "pid": "pid-abc", "name": "pic_1"},
                    }
                },
            }
            return FakeResponse(json.dumps(body))

    pid = weibo_adapter.upload_pic(FakeClient(), "SUB=x", "tok", b"\x89PNG", "a.png")
    assert pid == "pid-abc"


def test_free_user_cannot_list_weibo_accounts(client):
    register(client, plan="free")
    assert client.get("/api/weibo/accounts").status_code == 403


def test_login_ready_upserts_account(client, monkeypatch):
    user_id = register(client, email="bind@example.com")

    class Started:
        qrid = "qr1"
        image = b"png"
        content_type = "image/png"

    monkeypatch.setattr("app.api.routes.weibo.start_qr", lambda client_obj: Started())
    monkeypatch.setattr(
        "app.api.routes.weibo.poll_qr",
        lambda client_obj, qrid: type("P", (), {"status": "ready", "cookie": "SUB=1"})(),
    )
    monkeypatch.setattr(
        "app.api.routes.weibo.fetch_profile",
        lambda client_obj, cookie: {
            "uid": "1001",
            "screen_name": "测试号",
            "avatar_url": "https://example.com/a.jpg",
        },
    )
    started = client.post("/api/weibo/login", json={})
    assert started.status_code == 201, started.text
    sid = started.json()["id"]
    polled = client.get(f"/api/weibo/login/{sid}")
    assert polled.status_code == 200
    assert polled.json()["status"] == "ready"
    with client.app.state.session_factory() as session:
        row = session.scalars(
            select(WeiboAccount).where(WeiboAccount.user_id == user_id)
        ).one()
        assert row.weibo_uid == "1001"
        assert row.screen_name == "测试号"
        assert row.status == "valid"


def test_check_marks_expired(client, monkeypatch):
    user_id = register(client, email="check@example.com")
    with client.app.state.session_factory() as session:
        account_id = add_weibo_account(session, user_id, "9", "号")

    def boom(client_obj, cookie):
        raise WeiboApiError("未登录", expired=True)

    monkeypatch.setattr("app.services.weibo.fetch_profile", boom)
    response = client.post(f"/api/weibo/accounts/{account_id}/check")
    assert response.status_code == 422
    with client.app.state.session_factory() as session:
        assert session.get(WeiboAccount, account_id).status == "expired"


def test_create_post_job_and_execute(client, monkeypatch):
    user_id = register(client, email="post@example.com")
    monkeypatch.setattr(
        "app.services.weibo.publish_status",
        lambda client_obj, cookie, text, images: {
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
    if response.status_code == 422:
        response = client.post(
            "/api/weibo/posts",
            data=[("text", "你好微博"), ("account_ids", str(account_id))],
        )
    assert response.status_code == 201, response.text
    job_id = response.json()["id"]
    with client.app.state.session_factory() as session:
        job = session.get(Job, job_id)
        execute_weibo_post(session, client=None, job=job, now=NOW)
        session.commit()
        item = session.scalars(select(JobItem).where(JobItem.job_id == job_id)).one()
        assert item.status == "succeeded"
        assert session.get(Job, job_id).status == "succeeded"


def test_retry_failed_weibo_post(client, monkeypatch):
    user_id = register(client, email="retry-weibo@example.com")
    monkeypatch.setattr(
        "app.services.weibo.publish_status",
        lambda client_obj, cookie, text, images: (_ for _ in ()).throw(
            WeiboApiError("登录已失效，请重新扫码", expired=True)
        ),
    )
    with client.app.state.session_factory() as session:
        account_id = add_weibo_account(session, user_id, "4004", "重发号")
    created = client.post(
        "/api/weibo/posts",
        data={"text": "重发测试", "account_ids": str(account_id)},
    )
    assert created.status_code == 201, created.text
    job_id = created.json()["id"]
    with client.app.state.session_factory() as session:
        job = session.get(Job, job_id)
        execute_weibo_post(session, client=None, job=job, now=NOW)
        session.commit()
        assert session.get(Job, job_id).status == "failed"
        # 发博失败会把账号标过期；重发前恢复有效
        account = session.get(WeiboAccount, account_id)
        account.status = "valid"
        session.commit()

    monkeypatch.setattr(
        "app.services.weibo.publish_status",
        lambda client_obj, cookie, text, images: {
            "idstr": "1001",
            "id": 1001,
            "text": text,
        },
    )
    retried = client.post(f"/api/weibo/posts/{job_id}/retry")
    assert retried.status_code == 200, retried.text
    assert retried.json()["status"] == "pending"
    with client.app.state.session_factory() as session:
        item = session.scalars(select(JobItem).where(JobItem.job_id == job_id)).one()
        assert item.status == "pending"
        assert item.attempts == 1
        job = session.get(Job, job_id)
        execute_weibo_post(session, client=None, job=job, now=NOW)
        session.commit()
        assert session.get(JobItem, item.id).status == "succeeded"
        assert session.get(Job, job_id).status == "succeeded"


def test_oauth_routes_gone(client):
    register(client)
    assert client.get("/api/weibo/oauth/start").status_code == 404


def test_unbind_weibo_account(client):
    user_id = register(client, email="unbind-weibo@example.com")
    with client.app.state.session_factory() as session:
        account_id = add_weibo_account(session, user_id, "3003", "解绑号")
    assert client.delete(f"/api/weibo/accounts/{account_id}").status_code == 200
    assert client.get("/api/weibo/accounts").json() == []


def add_tieba_account(session, user_id: int, uid: str = "tb-manual", name: str = "贴吧号") -> int:
    account = TiebaAccount(
        user_id=user_id,
        tieba_uid=uid,
        screen_name=name,
        avatar_url=None,
        cookie_ciphertext=encrypt_cookie("BDUSS=tb; STOKEN=st", KEY),
        status="valid",
        created_at=NOW,
        updated_at=NOW,
    )
    session.add(account)
    session.commit()
    session.refresh(account)
    return account.id


def test_manual_tieba_only_post_with_images_and_execute(client, monkeypatch):
    user_id = register(client, email="manual-tieba-only@example.com")
    thread_calls: list[dict] = []

    def fake_thread(client_obj, cookie, *, forum, title, content, images=None):
        thread_calls.append(
            {
                "forum": forum,
                "title": title,
                "content": content,
                "images": list(images or []),
            }
        )
        return {
            "tid": "777",
            "fid": "88",
            "forum": forum,
            "url": "https://tieba.baidu.com/p/777",
        }

    monkeypatch.setattr("app.services.weibo.tieba_create_thread", fake_thread)
    monkeypatch.setattr(
        "app.api.routes.weibo.resolve_post_forum",
        lambda session, client_obj, user_id, account, preferred=None: (
            (preferred or "").strip() or "默认吧"
        ),
    )

    with client.app.state.session_factory() as session:
        tieba_id = add_tieba_account(session, user_id, "tb-1", "贴吧甲")

    response = client.post(
        "/api/weibo/posts",
        data={
            "publish_tieba": "true",
            "tieba_account_id": str(tieba_id),
            "tieba_forum": "漫剧吧",
            "tieba_title": "手动贴吧标题",
            "tieba_body": "手动贴吧正文",
        },
        files=[("images", ("cover.png", b"\x89PNG-cover", "image/png"))],
    )
    assert response.status_code == 201, response.text
    job_id = response.json()["id"]
    with client.app.state.session_factory() as session:
        job = session.get(Job, job_id)
        items = list(session.scalars(select(JobItem).where(JobItem.job_id == job_id)))
        assert len(items) == 1
        payload = json.loads(items[0].input_text)
        assert payload["channel"] == "tieba"
        assert payload["image_account_id"] == 0
        assert payload["forum"] == "漫剧吧"
        execute_weibo_post(session, client=None, job=job, now=NOW)
        session.commit()
        assert session.get(JobItem, items[0].id).status == "succeeded"
        assert session.get(Job, job_id).status == "succeeded"
    assert len(thread_calls) == 1
    assert thread_calls[0]["title"] == "手动贴吧标题"
    assert thread_calls[0]["content"] == "手动贴吧正文"
    assert len(thread_calls[0]["images"]) == 1
    assert thread_calls[0]["images"][0] == ("00_cover.png", b"\x89PNG-cover")


def test_manual_dual_platform_post_creates_weibo_and_tieba_items(client, monkeypatch):
    user_id = register(client, email="manual-dual@example.com")
    weibo_calls: list[dict] = []
    thread_calls: list[dict] = []

    def fake_weibo(client_obj, cookie, text, images):
        weibo_calls.append({"text": text, "images": len(images)})
        return {"idstr": "wb-99", "id": 99, "text": text}

    def fake_thread(client_obj, cookie, *, forum, title, content, images=None):
        thread_calls.append(
            {"forum": forum, "title": title, "content": content, "images": len(images or [])}
        )
        return {
            "tid": "888",
            "fid": "99",
            "forum": forum,
            "url": "https://tieba.baidu.com/p/888",
        }

    monkeypatch.setattr("app.services.weibo.publish_status", fake_weibo)
    monkeypatch.setattr("app.services.weibo.tieba_create_thread", fake_thread)
    monkeypatch.setattr(
        "app.api.routes.weibo.resolve_post_forum",
        lambda session, client_obj, user_id, account, preferred=None: (
            (preferred or "").strip() or "默认吧"
        ),
    )

    with client.app.state.session_factory() as session:
        weibo_id = add_weibo_account(session, user_id, "6001", "微双发")
        tieba_id = add_tieba_account(session, user_id, "tb-2", "贴吧双发")

    response = client.post(
        "/api/weibo/posts",
        data={
            "account_ids": str(weibo_id),
            "text": "同步微博正文",
            "publish_tieba": "true",
            "tieba_account_id": str(tieba_id),
            "tieba_forum": "双发吧",
            "tieba_title": "同步贴吧标题",
            "tieba_body": "同步贴吧正文",
        },
        files=[("images", ("pic.jpg", b"jpg-bytes", "image/jpeg"))],
    )
    assert response.status_code == 201, response.text
    job_id = response.json()["id"]
    with client.app.state.session_factory() as session:
        job = session.get(Job, job_id)
        items = list(
            session.scalars(
                select(JobItem).where(JobItem.job_id == job_id).order_by(JobItem.id)
            )
        )
        assert len(items) == 2
        execute_weibo_post(session, client=None, job=job, now=NOW)
        session.commit()
        items = list(
            session.scalars(
                select(JobItem).where(JobItem.job_id == job_id).order_by(JobItem.id)
            )
        )
        assert all(item.status == "succeeded" for item in items)
        assert session.get(Job, job_id).status == "succeeded"
    assert weibo_calls == [{"text": "同步微博正文", "images": 1}]
    assert thread_calls == [
        {"forum": "双发吧", "title": "同步贴吧标题", "content": "同步贴吧正文", "images": 1}
    ]
