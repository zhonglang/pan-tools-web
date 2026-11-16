from pathlib import Path

from app.adapters.tieba import (
    PANEL_URL,
    USER_JSON_URL,
    parse_author_payload,
    parse_panel_payload,
    parse_posts_payload,
    parse_userpost_payload,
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
    messy = (
        "https://tieba.baidu.com/home/main?id=tb.1.1a5ca68e.Px20ZahCAM5KrNABgbzDVw"
        "?t=1790259081&fr=pb"
    )
    parsed = resolve_author_query(messy)
    assert parsed["kind"] == "id"
    assert parsed["value"] == "tb.1.1a5ca68e.Px20ZahCAM5KrNABgbzDVw"


def test_parse_panel_prefers_show_nickname_over_generic():
    raw = """
    {"no":0,"error":"成功","data":{
      "name":"",
      "name_show":"贴吧用户_QUJZ9U5",
      "show_nickname":"小月月爱看漫剧",
      "portrait":"tb.1.1a5ca68e.Px20ZahCAM5KrNABgbzDVw?t=1790259081"
    }}
    """
    info = parse_panel_payload(raw, tieba_uid="1483192707")
    assert info.name == "小月月爱看漫剧"
    assert info.portrait == "tb.1.1a5ca68e.Px20ZahCAM5KrNABgbzDVw"
    assert info.tieba_uid == "1483192707"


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


def test_resolve_author_numeric_uid_uses_user_json_uid_not_panel_digits():
    user_json = (FIXTURES / "author_user_json_by_uid.json").read_bytes()
    # Wrong user payload — must never be used for bare numeric panel id=
    wrong_panel = (FIXTURES / "author_panel_by_uid.json").read_bytes()
    client = FakeClient(
        {
            (USER_JSON_URL, (("uid", "3170524775"),)): user_json,
            (PANEL_URL, (("id", "3170524775"),)): wrong_panel,
            (
                PANEL_URL,
                (("id", "tb.1.acbe5fe8.e_osuCIJTX4MR5RrG_fmmA"),),
            ): b'{"no":1130025,"error":"fail","data":[]}',
        }
    )
    info = resolve_author(client, "3170524775")
    assert info.tieba_uid == "3170524775"
    assert info.portrait == "tb.1.acbe5fe8.e_osuCIJTX4MR5RrG_fmmA"
    assert info.name != "胶西镇湱小姐"
    assert any(call[0] == USER_JSON_URL and call[1].get("uid") == "3170524775" for call in client.calls)
    assert not any(
        call[0] == PANEL_URL and call[1].get("id") == "3170524775" for call in client.calls
    )


def test_parse_posts_payload_fixture():
    raw = (FIXTURES / "posts_page1.json").read_text(encoding="utf-8")
    posts = parse_posts_payload(raw)
    assert len(posts) == 2
    assert posts[0].tid == "111222333"
    assert posts[0].title == "示例作品一"
    assert posts[0].view_count == 1520
    assert posts[0].url == "https://tieba.baidu.com/p/111222333"
    assert posts[0].forum_name == "电影"
    assert posts[0].published_at is not None
    assert posts[1].view_count == 88


def test_parse_userpost_payload_uses_freq_num_as_views():
    raw = (FIXTURES / "userpost_page1.json").read_text(encoding="utf-8")
    posts = parse_userpost_payload(raw)
    assert len(posts) == 2
    assert posts[0].tid == "11199862788"
    assert posts[0].view_count == 62
    assert posts[0].reply_count == 1
    assert posts[1].tid == "11199618950"
    assert posts[1].view_count == 1187
    assert posts[1].title == "《回乡》"


def test_parse_posts_skips_title_less_numeric_rows():
    raw = """
    {"no":0,"data":{"thread_list":[
      {"thread_id":"11121396308","title":"","create_time":1,"forum_name":"x"},
      {"thread_id":"11121396309","title":"11121396309","create_time":1,"forum_name":"x"},
      {"thread_id":"111","title":"正常标题","create_time":1,"forum_name":"ai漫剧","view_num":9}
    ],"has_more":0}}
    """
    posts = parse_posts_payload(raw)
    assert [post.tid for post in posts] == ["111"]
    assert posts[0].forum_name == "ai漫剧"
