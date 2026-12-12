from datetime import date, datetime, timedelta, timezone
from zoneinfo import ZoneInfo

from sqlalchemy import select

from app.adapters.tieba import TiebaAuthorInfo, TiebaPostInfo
from app.models import Job, TiebaAuthor, TiebaPost, TiebaPostViewDay, User
from app.services.tieba import (
    add_author,
    author_directory,
    enqueue_tieba_daily,
    execute_tieba_sync,
    list_authors,
    list_posts_with_delta,
    refresh_author_posts,
)

SHANGHAI = ZoneInfo("Asia/Shanghai")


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


def test_refresh_upserts_today_view_day(client, monkeypatch):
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
    views = {"value": 42}
    monkeypatch.setattr(
        "app.services.tieba.iter_posts",
        lambda client_obj, author, limit=500, sleeper=None: [
            TiebaPostInfo(
                tid="88",
                title="作品",
                url="https://tieba.baidu.com/p/88",
                view_count=views["value"],
            )
        ],
    )
    # 08:00 UTC = 16:00 上海，stat_date 取当天 2026-11-16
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
        day = session.scalars(select(TiebaPostViewDay)).one()
        assert day.post_id == posts[0].id
        assert day.stat_date == date(2026, 11, 16)
        assert day.view_count == 42

        views["value"] = 55
        later = datetime(2026, 11, 16, 12, 0, tzinfo=timezone.utc)
        refresh_author_posts(session, user_id, author_id, client=None, now=later)
        session.commit()
        days = session.scalars(select(TiebaPostViewDay)).all()
        assert len(days) == 1
        assert days[0].stat_date == date(2026, 11, 16)
        assert days[0].view_count == 55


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


def test_enqueue_tieba_daily_only_in_window(client):
    register(client, "enqueue@example.com")
    with client.app.state.session_factory() as session:
        user_id = _user_id(session, "enqueue@example.com")
        session.add(
            TiebaAuthor(
                user_id=user_id,
                tieba_uid="4004",
                name="入队作者",
                home_url="https://tieba.baidu.com/home/main?id=p4004",
            )
        )
        session.commit()
        outside = datetime(2026, 11, 16, 1, 0, tzinfo=SHANGHAI).astimezone(timezone.utc)
        enqueue_tieba_daily(session, outside)
        session.commit()
        assert session.scalars(select(Job).where(Job.type == "tieba_sync")).all() == []

        inside = datetime(2026, 11, 16, 0, 1, tzinfo=SHANGHAI).astimezone(timezone.utc)
        enqueue_tieba_daily(session, inside)
        enqueue_tieba_daily(session, inside)
        session.commit()
        jobs = session.scalars(select(Job).where(Job.type == "tieba_sync")).all()
        assert len(jobs) == 1
        assert jobs[0].account_id is None
        assert jobs[0].directory.startswith("tieba-author:")


def test_tieba_api_isolation_and_refresh(client, monkeypatch):
    monkeypatch.setattr(
        "app.services.tieba.resolve_author",
        lambda client_obj, query: TiebaAuthorInfo(
            tieba_uid="6006",
            name="接口作者",
            home_url="https://tieba.baidu.com/home/main?id=p6006",
            portrait="p6006",
        ),
    )
    monkeypatch.setattr(
        "app.services.tieba.iter_posts",
        lambda client_obj, author, limit=500, sleeper=None: [
            TiebaPostInfo(
                tid="66",
                title="接口帖",
                url="https://tieba.baidu.com/p/66",
                view_count=9,
            )
        ],
    )
    register(client, "u1@example.com")
    added = client.post("/api/tieba/authors", json={"query": "6006"})
    assert added.status_code == 201
    author_id = added.json()["id"]
    assert added.json()["pinned"] is False
    assert added.json()["post_count"] == 0
    refreshed = client.post(f"/api/tieba/authors/{author_id}/refresh")
    assert refreshed.status_code == 200
    assert refreshed.json()["post_count"] == 1
    posts = client.get(f"/api/tieba/authors/{author_id}/posts")
    assert posts.status_code == 200
    body = posts.json()
    assert len(body) == 1
    assert body[0]["view_count"] == 9
    assert body[0]["delta"] is None
    pinned = client.patch(f"/api/tieba/authors/{author_id}/pin", json={"pinned": True})
    assert pinned.status_code == 200
    assert pinned.json()["pinned"] is True
    authors = client.get("/api/tieba/authors").json()
    assert authors[0]["id"] == author_id
    assert authors[0]["post_count"] == 1
    client.post("/api/auth/logout")
    register(client, "u2@example.com")
    assert client.get("/api/tieba/authors").json() == []
    assert client.get(f"/api/tieba/authors/{author_id}/posts").status_code == 404


def test_tieba_flow_refresh_then_daily_delta(client, monkeypatch):
    views = {"value": 100}

    monkeypatch.setattr(
        "app.services.tieba.resolve_author",
        lambda client_obj, query: TiebaAuthorInfo(
            tieba_uid="7007",
            name="流程作者",
            home_url="https://tieba.baidu.com/home/main?id=p7007",
            portrait="p7007",
        ),
    )

    def fake_posts(client_obj, author, limit=500, sleeper=None):
        return [
            TiebaPostInfo(
                tid="70",
                title="流程帖",
                url="https://tieba.baidu.com/p/70",
                view_count=views["value"],
            )
        ]

    monkeypatch.setattr("app.services.tieba.iter_posts", fake_posts)
    register(client, "flow@example.com")
    day = date(2026, 11, 16)
    dawn = datetime(2026, 11, 16, 0, 1, tzinfo=SHANGHAI).astimezone(timezone.utc)
    afternoon = datetime(2026, 11, 16, 15, 0, tzinfo=SHANGHAI).astimezone(timezone.utc)
    with client.app.state.session_factory() as session:
        user_id = _user_id(session, "flow@example.com")
        author = add_author(session, user_id, "7007", client=None)
        session.commit()
        author_id = author.id
        # 凌晨日结写入「昨天」基线
        job = Job(
            user_id=user_id,
            account_id=None,
            type="tieba_sync",
            status="pending",
            directory=author_directory(author_id),
            directory_label="流程作者",
            created_at=dawn,
            updated_at=dawn,
        )
        session.add(job)
        session.commit()
        execute_tieba_sync(session, client=None, job=job, sleeper=lambda _: None, now=dawn)
        session.commit()
        assert job.status == "succeeded"
        rows = list_posts_with_delta(session, user_id, author_id, today=day)
        assert rows[0]["view_count"] == 100
        assert rows[0]["yesterday_view_count"] == 100
        assert rows[0]["delta"] == 0

        views["value"] = 130
        refresh_author_posts(session, user_id, author_id, client=None, now=afternoon)
        session.commit()
        rows = list_posts_with_delta(session, user_id, author_id, today=day)
        assert rows[0]["view_count"] == 130
        assert rows[0]["yesterday_view_count"] == 100
        assert rows[0]["delta"] == 30
        # 当日刷新写入/更新「今天」快照，供次日日增使用
        today_day = session.scalars(
            select(TiebaPostViewDay).where(TiebaPostViewDay.stat_date == day)
        ).one()
        assert today_day.view_count == 130


def test_execute_tieba_sync_writes_yesterday_view_day(client, monkeypatch):
    register(client, "daily@example.com")
    monkeypatch.setattr(
        "app.services.tieba.iter_posts",
        lambda client_obj, author, limit=500, sleeper=None: [
            TiebaPostInfo(
                tid="55",
                title="日结帖",
                url="https://tieba.baidu.com/p/55",
                view_count=100,
            )
        ],
    )
    now = datetime(2026, 11, 16, 0, 1, tzinfo=SHANGHAI).astimezone(timezone.utc)
    with client.app.state.session_factory() as session:
        user_id = _user_id(session, "daily@example.com")
        author = TiebaAuthor(
            user_id=user_id,
            tieba_uid="5005",
            name="日结作者",
            home_url="https://tieba.baidu.com/home/main?id=p5005",
        )
        session.add(author)
        session.flush()
        job = Job(
            user_id=user_id,
            account_id=None,
            type="tieba_sync",
            status="pending",
            directory=author_directory(author.id),
            directory_label=author.name,
            created_at=now,
            updated_at=now,
        )
        session.add(job)
        session.commit()
        execute_tieba_sync(session, client=None, job=job, sleeper=lambda _: None, now=now)
        session.commit()
        assert job.status == "succeeded"
        post = session.scalars(select(TiebaPost)).one()
        assert post.view_count == 100
        day = session.scalars(select(TiebaPostViewDay)).one()
        assert day.stat_date == date(2026, 11, 15)
        assert day.view_count == 100
