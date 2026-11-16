from pathlib import Path

from app.adapters.tieba import (
    parse_author_payload,
    parse_posts_payload,
    resolve_author_query,
)

FIXTURES = Path(__file__).parent / "fixtures" / "tieba"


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


def test_parse_posts_payload_fixture():
    raw = (FIXTURES / "posts_page1.json").read_text(encoding="utf-8")
    posts = parse_posts_payload(raw)
    assert len(posts) == 2
    assert posts[0].tid == "111222333"
    assert posts[0].title == "示例作品一"
    assert posts[0].view_count == 1520
    assert posts[0].url == "https://tieba.baidu.com/p/111222333"
    assert posts[1].view_count == 88
