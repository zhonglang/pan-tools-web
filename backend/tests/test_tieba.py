from datetime import date, datetime, timedelta, timezone

from sqlalchemy import select

from app.adapters.tieba import TiebaAuthorInfo, TiebaPostInfo
from app.models import TiebaAuthor, TiebaPost, TiebaPostViewDay, User
from app.services.tieba import (
    add_author,
    list_authors,
    list_posts_with_delta,
    refresh_author_posts,
)


def register(client, email="tieba@example.com"):
    response = client.post(
        "/api/auth/register", json={"email": email, "password": "password-123"}
    )
    assert response.status_code == 201


def _user_id(session, email: str) -> int:
    user = session.scalar(select(User).where(User.email == email))
    assert user is not None
    return user.id


def test_tieba_models_create_and_unique_day(client):
    register(client)
    with client.app.state.session_factory() as session:
        user = session.scalar(select(User).where(User.email == "tieba@example.com"))
        assert user is not None
        author = TiebaAuthor(
            user_id=user.id,
            tieba_uid="12345",
            name="测试作者",
            home_url="https://tieba.baidu.com/home/main?id=abc",
        )
        session.add(author)
        session.flush()
        post = TiebaPost(
            author_id=author.id,
            tid="999",
            title="帖子A",
            url="https://tieba.baidu.com/p/999",
            view_count=10,
        )
        session.add(post)
        session.flush()
        session.add(
            TiebaPostViewDay(post_id=post.id, stat_date=date(2026, 11, 15), view_count=8)
        )
        session.commit()
        rows = session.scalars(select(TiebaPostViewDay)).all()
        assert len(rows) == 1


def test_add_and_list_authors_isolated(client, monkeypatch):
    register(client, "a@example.com")

    def fake_resolve(client_obj, query: str):
        return TiebaAuthorInfo(
            tieba_uid="1001",
            name="作者甲",
            home_url="https://tieba.baidu.com/home/main?id=p1001",
            portrait="p1001",
        )

    monkeypatch.setattr("app.services.tieba.resolve_author", fake_resolve)
    with client.app.state.session_factory() as session:
        user_id = _user_id(session, "a@example.com")
        author = add_author(session, user_id, "1001", client=None)
        session.commit()
        assert author.tieba_uid == "1001"
        assert [row.tieba_uid for row in list_authors(session, user_id)] == ["1001"]

    register(client, "b@example.com")
    with client.app.state.session_factory() as session:
        other_id = _user_id(session, "b@example.com")
        assert list_authors(session, other_id) == []


def test_refresh_updates_posts_but_not_view_days(client, monkeypatch):
    register(client, "refresh@example.com")
    monkeypatch.setattr(
        "app.services.tieba.resolve_author",
        lambda client_obj, query: TiebaAuthorInfo(
            tieba_uid="2002",
            name="刷新作者",
            home_url="https://tieba.baidu.com/home/main?id=p2002",
            portrait="p2002",
        ),
    )
    monkeypatch.setattr(
        "app.services.tieba.iter_posts",
        lambda client_obj, author, limit=500, sleeper=None: [
            TiebaPostInfo(
                tid="88",
                title="作品",
                url="https://tieba.baidu.com/p/88",
                view_count=42,
            )
        ],
    )
    now = datetime(2026, 11, 16, 8, 0, tzinfo=timezone.utc)
    with client.app.state.session_factory() as session:
        user_id = _user_id(session, "refresh@example.com")
        author = add_author(session, user_id, "2002", client=None)
        session.commit()
        author_id = author.id
        refresh_author_posts(session, user_id, author_id, client=None, now=now)
        session.commit()
        posts = session.scalars(select(TiebaPost).where(TiebaPost.author_id == author_id)).all()
        assert len(posts) == 1
        assert posts[0].view_count == 42
        assert session.scalars(select(TiebaPostViewDay)).all() == []


def test_list_posts_delta_uses_yesterday_row(client):
    register(client, "delta@example.com")
    today = date(2026, 11, 16)
    yesterday = today - timedelta(days=1)
    with client.app.state.session_factory() as session:
        user_id = _user_id(session, "delta@example.com")
        author = TiebaAuthor(
            user_id=user_id,
            tieba_uid="3003",
            name="日增作者",
            home_url="https://tieba.baidu.com/home/main?id=p3003",
        )
        session.add(author)
        session.flush()
        post = TiebaPost(
            author_id=author.id,
            tid="77",
            title="热帖",
            url="https://tieba.baidu.com/p/77",
            view_count=20,
        )
        session.add(post)
        session.flush()
        session.add(
            TiebaPostViewDay(post_id=post.id, stat_date=yesterday, view_count=15)
        )
        session.commit()
        rows = list_posts_with_delta(session, user_id, author.id, today=today)
        assert len(rows) == 1
        assert rows[0]["view_count"] == 20
        assert rows[0]["yesterday_view_count"] == 15
        assert rows[0]["delta"] == 5
