import json

import httpx

from app.adapters.tieba_post import fetch_profile, fetch_profile_best_effort
from app.pans import baidu_login
from app.pans.tieba_login import enrich_tieba_cookie, poll_qr, start_qr


class FakeTransport(httpx.BaseTransport):
    def __init__(self, handlers):
        self.handlers = handlers

    def handle_request(self, request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        for prefix, responder in self.handlers:
            if prefix in url:
                return responder(request)
        return httpx.Response(404, text="missing")


def test_start_and_poll_reuses_baidu_qr(monkeypatch):
    started = baidu_login.StartedQr(
        sign="s1", gid="g1", image=b"png", content_type="image/png"
    )
    monkeypatch.setattr(
        "app.pans.tieba_login.baidu_login.start_qr", lambda client: started
    )
    monkeypatch.setattr(
        "app.pans.tieba_login.baidu_login.poll_qr",
        lambda client, sign, gid: baidu_login.PolledQr(
            "ready", "BDUSS=real-bduss; PTOKEN=pt; STOKEN=pp"
        ),
    )
    monkeypatch.setattr(
        "app.pans.tieba_login.fetch_profile_best_effort",
        lambda client, cookie: {
            "uid": "99",
            "screen_name": "昵称",
            "avatar_url": "",
        },
    )

    def tieba_home(_request):
        return httpx.Response(
            200,
            text="<html></html>",
            headers=[
                ("set-cookie", "STOKEN=tb-stoken; Domain=.tieba.baidu.com; Path=/"),
            ],
        )

    client = httpx.Client(
        transport=FakeTransport([("tieba.baidu.com", tieba_home)])
    )
    out = start_qr(client)
    assert out.sign == "s1"
    polled = poll_qr(client, "s1", "g1")
    assert polled.state == "ready"
    assert polled.cookie is not None
    assert "BDUSS=real-bduss" in polled.cookie
    assert "STOKEN=tb-stoken" in polled.cookie
    assert polled.profile["uid"] == "99"


def test_enrich_tieba_cookie_merges_stoken():
    def tieba_home(_request):
        return httpx.Response(
            200,
            text="ok",
            headers=[
                ("set-cookie", "STOKEN=from-tieba; Domain=.tieba.baidu.com; Path=/"),
            ],
        )

    client = httpx.Client(
        transport=FakeTransport([("tieba.baidu.com", tieba_home)])
    )
    merged = enrich_tieba_cookie(client, "BDUSS=abc; PTOKEN=pt")
    assert "BDUSS=abc" in merged
    assert "STOKEN=from-tieba" in merged


def test_fetch_profile_via_bdusstoken_login():
    def tbs(_request):
        return httpx.Response(200, json={"is_login": 1, "tbs": "tbs1"})

    def client_login(request: httpx.Request):
        body = request.content.decode("utf-8")
        assert "bdusstoken=" in body
        return httpx.Response(
            200,
            json={
                "error_code": "0",
                "user": {"id": "88", "name": "客户端昵称", "portrait": "abc"},
            },
        )

    client = httpx.Client(
        transport=FakeTransport(
            [
                ("dc/common/tbs", tbs),
                ("c/s/login", client_login),
            ]
        )
    )
    profile = fetch_profile(client, "BDUSS=demo")
    assert profile["uid"] == "88"
    assert profile["screen_name"] == "客户端昵称"


def test_fetch_profile_from_page_data():
    def tbs(_request):
        return httpx.Response(200, json={"is_login": 1, "tbs": "t"})

    def login_fail(_request):
        return httpx.Response(200, json={"error_code": "1"})

    def home(_request):
        html = (
            '<script>PageData.user = { user_id: 556677, name_show: "页面昵称", '
            'portrait: "tb.1.xxx" };</script>'
        )
        return httpx.Response(200, text=html)

    client = httpx.Client(
        transport=FakeTransport(
            [
                ("dc/common/tbs", tbs),
                ("c/s/login", login_fail),
                ("json_userinfo", lambda _r: httpx.Response(200, text="null")),
                ("tieba.baidu.com/", home),
            ]
        )
    )
    profile = fetch_profile_best_effort(client, "BDUSS=demo")
    assert profile is not None
    assert profile["uid"] == "556677"
    assert profile["screen_name"] == "页面昵称"
