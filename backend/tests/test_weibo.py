import json
from datetime import datetime, timedelta, timezone

import httpx

from app.adapters import weibo as weibo_adapter
from app.adapters.weibo import WeiboApiError
from app.core.crypto import encrypt_cookie
from app.models import Job, JobItem, WeiboAccount, User
from app.pans import weibo_login
from app.services.weibo import execute_weibo_post
from sqlalchemy import select
from tests.test_transfers import KEY

NOW = datetime(2026, 11, 26, 4, 0, tzinfo=timezone.utc)


def test_parse_jsonp():
    raw = 'STK_1({"retcode":20000000,"data":{"qrid":"abc"}});'
    payload = weibo_login.parse_jsonp(raw)
    assert payload["data"]["qrid"] == "abc"


def test_publish_status_text_only(monkeypatch):
    calls = []

    class FakeClient:
        def get(self, url, **kwargs):
            calls.append(("get", url))
            return httpx.Response(
                200, json={"ok": 1, "data": {"login": True, "st": "tok", "uid": "1"}}
            )

        def post(self, url, **kwargs):
            calls.append(("post", url, kwargs.get("data")))
            return httpx.Response(
                200, json={"ok": 1, "data": {"id": "99", "idstr": "99", "text": "hi"}}
            )

    result = weibo_adapter.publish_status(FakeClient(), "SUB=x", "你好", [])
    assert result["idstr"] == "99"
    assert any(c[0] == "post" and "statuses/update" in c[1] for c in calls)
