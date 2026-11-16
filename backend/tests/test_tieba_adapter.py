from pathlib import Path

from app.adapters.tieba import (
    PANEL_URL,
    USER_JSON_URL,
    parse_author_payload,
    parse_panel_payload,
    parse_posts_payload,
    resolve_author,
    resolve_author_query,
)

FIXTURES = Path(__file__).parent / "fixtures" / "tieba"


class FakeResponse:
    def __init__(self, content: bytes, status_code: int = 200):
        self.content = content
        self.status_code = status_code
        self.text = content.decode("utf-8", errors="replace")


class FakeClient:
    def __init__(self, routes: dict[tuple[str, tuple[tuple[str, str], ...]], bytes]):
        self.routes = routes
        self.calls: list[tuple[str, dict]] = []

    def get(self, url: str, params=None, headers=None):
        params = dict(params or {})
        self.calls.append((url, params))
        key = (url, tuple(sorted((str(k), str(v)) for k, v in params.items() if k != "ie")))
        if key not in self.routes:
            # allow ie in panel
            key2 = (url, tuple(sorted((str(k), str(v)) for k, v in params.items())))
            if key2 in self.routes:
                return FakeResponse(self.routes[key2])
            return FakeResponse(b"", status_code=200)
        return FakeResponse(self.routes[key])


def test_resolve_author_query_uid_and_url():
    assert resolve_author_query("12345")["kind"] == "uid"
    assert resolve_author_query("https://tieba.baidu.com/home/main?un=foo")["kind"] == "un"
    assert (
        resolve_author_query("https://tieba.baidu.com/home/main?id=portrait")["kind"]
        == "id"
    )


def test_parse_author_payload_fixture():
    raw = (FIXTURES / "author_panel.json").read_text(encoding="utf-8")
    info = parse_author_payload(raw)
    assert info.tieba_uid == "12345678"
    assert info.name == "测试作者"
    assert info.home_url.startswith("https://tieba.baidu.com/")
    assert info.portrait == "tb.1.examplePortraitToken"


def test_parse_panel_payload_by_uid_fixture():
    raw = (FIXTURES / "author_panel_by_uid.json").read_text(encoding="utf-8")
    info = parse_panel_payload(raw, tieba_uid="3170524775")
    assert info.tieba_uid == "3170524775"
    assert info.name == "胶西镇湱小姐"
    assert info.portrait == "tb.1.abf2dd85.7FCCY2d4FqzqswEsGroDYA"


def test_resolve_author_numeric_uid_uses_panel_or_uid_param():
    panel = (FIXTURES / "author_panel_by_uid.json").read_bytes()
    client = FakeClient(
        {
            (PANEL_URL, (("id", "3170524775"),)): panel,
        }
    )
    info = resolve_author(client, "3170524775")
    assert info.tieba_uid == "3170524775"
    assert info.name == "胶西镇湱小姐"
    assert any(call[0] == PANEL_URL and call[1].get("id") == "3170524775" for call in client.calls)
    assert not any(call[0] == USER_JSON_URL and call[1].get("id") == "3170524775" for call in client.calls)


def test_resolve_author_numeric_uid_falls_back_to_user_json_uid():
    user_json = (FIXTURES / "author_user_json_by_uid.json").read_bytes()
    client = FakeClient(
        {
            (PANEL_URL, (("id", "3170524775"),)): b'{"no":1130025,"error":"fail","data":[]}',
            (USER_JSON_URL, (("uid", "3170524775"),)): user_json,
        }
    )
    info = resolve_author(client, "3170524775")
    assert info.tieba_uid == "3170524775"
    assert info.portrait
    assert any(call[0] == USER_JSON_URL and call[1].get("uid") == "3170524775" for call in client.calls)


def test_parse_posts_payload_fixture():
    raw = (FIXTURES / "posts_page1.json").read_text(encoding="utf-8")
    posts = parse_posts_payload(raw)
    assert len(posts) == 2
    assert posts[0].tid == "111222333"
    assert posts[0].title == "示例作品一"
    assert posts[0].view_count == 1520
    assert posts[0].url == "https://tieba.baidu.com/p/111222333"
    assert posts[1].view_count == 88
