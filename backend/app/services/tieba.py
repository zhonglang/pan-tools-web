from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
from typing import Any, Callable

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.adapters.tieba import (
    POST_SOFT_LIMIT,
    TiebaAuthorInfo,
    TiebaError,
    TiebaPostInfo,
    iter_posts,
    resolve_author,
)
from app.models import Job, TiebaAuthor, TiebaPost, TiebaPostViewDay
from app.services.stats import SHANGHAI, in_previous_day_window

TIEBA_AUTHOR_DIR_PREFIX = "tieba-author:"


class TiebaServiceError(Exception):
    pass


def author_directory(author_id: int) -> str:
    return f"{TIEBA_AUTHOR_DIR_PREFIX}{author_id}"


def parse_author_id_from_directory(directory: str) -> int | None:
    if not directory.startswith(TIEBA_AUTHOR_DIR_PREFIX):
        return None
    try:
        return int(directory.removeprefix(TIEBA_AUTHOR_DIR_PREFIX))
    except ValueError:
        return None


def _aware(now: datetime) -> datetime:
    return now if now.tzinfo is not None else now.replace(tzinfo=timezone.utc)


def list_authors(session: Session, user_id: int) -> list[TiebaAuthor]:
    return list(
        session.scalars(
            select(TiebaAuthor)
            .where(TiebaAuthor.user_id == user_id)
            .order_by(TiebaAuthor.id.desc())
        ).all()
    )


def get_author(session: Session, user_id: int, author_id: int) -> TiebaAuthor | None:
    author = session.get(TiebaAuthor, author_id)
    if author is None or author.user_id != user_id:
        return None
    return author


def add_author(session: Session, user_id: int, query: str, client) -> TiebaAuthor:
    try:
        info = resolve_author(client, query)
    except TiebaError as error:
        raise TiebaServiceError(str(error)) from error
    existing = session.scalar(
        select(TiebaAuthor).where(
            TiebaAuthor.user_id == user_id,
            TiebaAuthor.tieba_uid == info.tieba_uid,
        )
    )
    if existing is not None:
        raise TiebaServiceError("该作者已在监控列表中")
    now = datetime.now(timezone.utc)
    author = TiebaAuthor(
        user_id=user_id,
        tieba_uid=info.tieba_uid,
        name=info.name,
        home_url=info.home_url,
        avatar_url=info.avatar_url,
        created_at=now,
        updated_at=now,
    )
    # stash portrait in home_url already; keep avatar
    session.add(author)
    session.flush()
    # persist portrait for later fetch via home_url id= param — also store on row via home_url
    if info.portrait and "id=" not in author.home_url:
        author.home_url = f"https://tieba.baidu.com/home/main?id={info.portrait}"
    session.flush()
    return author


def delete_author(session: Session, user_id: int, author_id: int) -> None:
    author = get_author(session, user_id, author_id)
    if author is None:
        raise TiebaServiceError("作者不存在")
    posts = list(
        session.scalars(select(TiebaPost).where(TiebaPost.author_id == author.id)).all()
    )
    post_ids = [post.id for post in posts]
    if post_ids:
        days = session.scalars(
            select(TiebaPostViewDay).where(TiebaPostViewDay.post_id.in_(post_ids))
        ).all()
        for day in days:
            session.delete(day)
        for post in posts:
            session.delete(post)
    session.delete(author)
    session.flush()


def _author_info_from_row(author: TiebaAuthor) -> TiebaAuthorInfo:
    portrait = None
    if "id=" in (author.home_url or ""):
        from urllib.parse import parse_qs, urlparse

        params = parse_qs(urlparse(author.home_url).query)
        if params.get("id"):
            portrait = params["id"][0]
    return TiebaAuthorInfo(
        tieba_uid=author.tieba_uid,
        name=author.name,
        home_url=author.home_url,
        avatar_url=author.avatar_url,
        portrait=portrait,
    )


def upsert_posts_from_fetch(
    session: Session,
    author: TiebaAuthor,
    posts: list[TiebaPostInfo],
    *,
    now: datetime,
) -> None:
    moment = _aware(now)
    existing = {
        post.tid: post
        for post in session.scalars(
            select(TiebaPost).where(TiebaPost.author_id == author.id)
        ).all()
    }
    seen_tids: set[str] = set()
    for info in posts:
        seen_tids.add(info.tid)
        row = existing.get(info.tid)
        if row is None:
            row = TiebaPost(
                author_id=author.id,
                tid=info.tid,
                title=info.title,
                url=info.url,
                forum_name=info.forum_name or "",
                reply_count=info.reply_count,
                view_count=info.view_count,
                published_at=info.published_at,
                last_seen_at=moment,
                created_at=moment,
                updated_at=moment,
            )
            session.add(row)
            existing[info.tid] = row
        else:
            row.title = info.title or row.title
            row.url = info.url or row.url
            if info.forum_name:
                row.forum_name = info.forum_name
            row.reply_count = info.reply_count
            row.view_count = info.view_count
            if info.published_at is not None:
                row.published_at = info.published_at
            row.last_seen_at = moment
            row.updated_at = moment
    # Drop posts no longer returned for this author (e.g. wrongly imported replies).
    stale = [row for tid, row in existing.items() if tid not in seen_tids]
    if stale:
        stale_ids = [row.id for row in stale]
        days = session.scalars(
            select(TiebaPostViewDay).where(TiebaPostViewDay.post_id.in_(stale_ids))
        ).all()
        for day in days:
            session.delete(day)
        for row in stale:
            session.delete(row)
    author.last_synced_at = moment
    author.updated_at = moment
    session.flush()


def refresh_author_posts(
    session: Session,
    user_id: int,
    author_id: int,
    client,
    *,
    now: datetime,
    sleeper: Callable[[float], None] | None = None,
) -> TiebaAuthor:
    author = get_author(session, user_id, author_id)
    if author is None:
        raise TiebaServiceError("作者不存在")
    info = _author_info_from_row(author)
    try:
        posts = iter_posts(
            client, info, limit=POST_SOFT_LIMIT, sleeper=sleeper or (lambda _: None)
        )
    except TiebaError as error:
        raise TiebaServiceError(str(error)) from error
    if info.portrait and info.home_url:
        author.home_url = info.home_url
        author.avatar_url = info.avatar_url or author.avatar_url
        if info.name:
            author.name = info.name
    upsert_posts_from_fetch(session, author, posts, now=now)
    return author


def list_posts_with_delta(
    session: Session,
    user_id: int,
    author_id: int,
    *,
    today: date | None = None,
) -> list[dict[str, Any]]:
    author = get_author(session, user_id, author_id)
    if author is None:
        raise TiebaServiceError("作者不存在")
    local_today = today or datetime.now(timezone.utc).astimezone(SHANGHAI).date()
    yesterday = local_today - timedelta(days=1)
    posts = list(
        session.scalars(
            select(TiebaPost)
            .where(TiebaPost.author_id == author.id)
            .order_by(TiebaPost.view_count.desc(), TiebaPost.id.desc())
        ).all()
    )
    day_rows = {
        row.post_id: row
        for row in session.scalars(
            select(TiebaPostViewDay).where(
                TiebaPostViewDay.post_id.in_([post.id for post in posts] or [-1]),
                TiebaPostViewDay.stat_date == yesterday,
            )
        ).all()
    }
    result: list[dict[str, Any]] = []
    for post in posts:
        yesterday_row = day_rows.get(post.id)
        yesterday_view = yesterday_row.view_count if yesterday_row else None
        delta = None if yesterday_view is None else post.view_count - yesterday_view
        result.append(
            {
                "id": post.id,
                "tid": post.tid,
                "title": post.title,
                "url": post.url,
                "forum_name": post.forum_name or "",
                "reply_count": post.reply_count or 0,
                "published_at": (
                    post.published_at.isoformat() if post.published_at else None
                ),
                "view_count": post.view_count,
                "yesterday_view_count": yesterday_view,
                "delta": delta,
            }
        )
    return result


def enqueue_tieba_daily(session: Session, now: datetime) -> None:
    current = _aware(now)
    if not in_previous_day_window(current):
        return
    local = current.astimezone(SHANGHAI)
    day_start = local.replace(hour=0, minute=0, second=0, microsecond=0).astimezone(
        timezone.utc
    )
    authors = session.scalars(select(TiebaAuthor)).all()
    for author in authors:
        directory = author_directory(author.id)
        existing = session.scalar(
            select(Job).where(
                Job.type == "tieba_sync",
                Job.directory == directory,
                Job.created_at >= day_start,
            )
        )
        if existing is not None:
            continue
        session.add(
            Job(
                user_id=author.user_id,
                account_id=None,
                type="tieba_sync",
                status="pending",
                directory=directory,
                directory_label=author.name or directory,
                created_at=current,
                updated_at=current,
            )
        )


def execute_tieba_sync(
    session: Session, client, job: Job, sleeper, now: datetime
) -> None:
    moment = _aware(now)
    job.status = "running"
    job.updated_at = moment
    author_id = parse_author_id_from_directory(job.directory or "")
    author = session.get(TiebaAuthor, author_id) if author_id else None
    if author is None:
        job.status = "failed"
        job.error = "作者不存在"
        job.updated_at = moment
        return
    info = _author_info_from_row(author)
    try:
        posts = iter_posts(client, info, limit=POST_SOFT_LIMIT, sleeper=sleeper)
        upsert_posts_from_fetch(session, author, posts, now=moment)
        if info.portrait and info.home_url:
            author.home_url = info.home_url
            author.avatar_url = info.avatar_url or author.avatar_url
        local = moment.astimezone(SHANGHAI)
        stat_date = local.date() - timedelta(days=1)
        author_posts = list(
            session.scalars(
                select(TiebaPost).where(TiebaPost.author_id == author.id)
            ).all()
        )
        existing_days = {
            row.post_id: row
            for row in session.scalars(
                select(TiebaPostViewDay).where(
                    TiebaPostViewDay.post_id.in_(
                        [post.id for post in author_posts] or [-1]
                    ),
                    TiebaPostViewDay.stat_date == stat_date,
                )
            ).all()
        }
        for post in author_posts:
            row = existing_days.get(post.id)
            if row is None:
                session.add(
                    TiebaPostViewDay(
                        post_id=post.id,
                        stat_date=stat_date,
                        view_count=post.view_count,
                    )
                )
            else:
                row.view_count = post.view_count
        session.flush()
        job.status = "succeeded"
        job.error = None
    except Exception as error:
        job.status = "failed"
        message = str(error).strip() or "贴吧同步失败"
        job.error = message[:500]
    job.updated_at = moment
