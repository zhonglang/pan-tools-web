from datetime import date

from sqlalchemy import select

from app.models import TiebaAuthor, TiebaPost, TiebaPostViewDay, User


def register(client, email="tieba@example.com"):
    response = client.post(
        "/api/auth/register", json={"email": email, "password": "password-123"}
    )
    assert response.status_code == 201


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
