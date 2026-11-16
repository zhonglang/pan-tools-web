from datetime import datetime, timezone

import httpx
from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy.orm import Session

from app.core.deps import get_current_user, get_db
from app.models import TiebaAuthor, User
from app.schemas import OkOut
from app.schemas.tieba import TiebaAuthorIn, TiebaAuthorOut, TiebaPostOut
from app.services.tieba import (
    TiebaServiceError,
    add_author,
    delete_author,
    list_authors,
    list_posts_with_delta,
    refresh_author_posts,
)

router = APIRouter(tags=["tieba"])


def pan_client(request: Request) -> httpx.Client:
    existing = getattr(request.app.state, "pan_http_client", None)
    if existing is not None:
        return existing
    client = httpx.Client(timeout=20, follow_redirects=True)
    request.app.state.pan_http_client = client
    return client


def _author_out(author: TiebaAuthor) -> TiebaAuthorOut:
    return TiebaAuthorOut(
        id=author.id,
        tieba_uid=author.tieba_uid,
        name=author.name,
        home_url=author.home_url,
        avatar_url=author.avatar_url,
        last_synced_at=author.last_synced_at.isoformat() if author.last_synced_at else None,
    )


@router.get("/api/tieba/authors", response_model=list[TiebaAuthorOut])
def read_authors(
    user: User = Depends(get_current_user), session: Session = Depends(get_db)
):
    return [_author_out(row) for row in list_authors(session, user.id)]


@router.post("/api/tieba/authors", response_model=TiebaAuthorOut, status_code=201)
def create_author(
    body: TiebaAuthorIn,
    request: Request,
    user: User = Depends(get_current_user),
    session: Session = Depends(get_db),
):
    try:
        author = add_author(session, user.id, body.query, pan_client(request))
        session.commit()
    except TiebaServiceError as error:
        session.rollback()
        raise HTTPException(status_code=400, detail=str(error)) from error
    return _author_out(author)


@router.delete("/api/tieba/authors/{author_id}", response_model=OkOut)
def remove_author(
    author_id: int,
    user: User = Depends(get_current_user),
    session: Session = Depends(get_db),
):
    try:
        delete_author(session, user.id, author_id)
        session.commit()
    except TiebaServiceError as error:
        session.rollback()
        raise HTTPException(status_code=404, detail=str(error)) from error
    return OkOut(ok=True)


@router.get("/api/tieba/authors/{author_id}/posts", response_model=list[TiebaPostOut])
def read_posts(
    author_id: int,
    user: User = Depends(get_current_user),
    session: Session = Depends(get_db),
):
    try:
        rows = list_posts_with_delta(session, user.id, author_id)
    except TiebaServiceError as error:
        raise HTTPException(status_code=404, detail=str(error)) from error
    return [TiebaPostOut(**row) for row in rows]


@router.post("/api/tieba/authors/{author_id}/refresh", response_model=TiebaAuthorOut)
def refresh_author(
    author_id: int,
    request: Request,
    user: User = Depends(get_current_user),
    session: Session = Depends(get_db),
):
    try:
        author = refresh_author_posts(
            session,
            user.id,
            author_id,
            pan_client(request),
            now=datetime.now(timezone.utc),
            sleeper=lambda _: None,
        )
        session.commit()
    except TiebaServiceError as error:
        session.rollback()
        status = 404 if str(error) == "作者不存在" else 400
        raise HTTPException(status_code=status, detail=str(error)) from error
    return _author_out(author)
