from datetime import datetime, timezone

import httpx
from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import Response
from sqlalchemy.orm import Session

from app.core.deps import get_current_user, get_db, now_utc
from app.models import TiebaAuthor, User
from app.pans.tieba_login import QrLoginFailed, poll_qr, start_qr
from app.schemas import OkOut
from app.schemas.tieba import TiebaAuthorIn, TiebaAuthorOut, TiebaAuthorPinIn, TiebaPostOut
from app.schemas.tieba_account import (
    TiebaAccountBindIn,
    TiebaAccountOut,
    TiebaLikedForumOut,
    TiebaLikedForumsOut,
    TiebaLoginOut,
    TiebaLoginStartIn,
)
from app.services.baidu_login_sessions import LoginSessionStore
from app.services.membership import can_use_paid_features
from app.services.tieba import (
    TiebaServiceError,
    add_author,
    author_post_count,
    delete_author,
    list_authors_with_counts,
    list_posts_with_delta,
    refresh_author_posts,
    set_author_pinned,
)
from app.services.tieba_accounts import (
    TiebaAccountServiceError,
    check_account as check_tieba_account,
    delete_account as delete_tieba_account,
    get_account as get_tieba_account,
    list_account_forums,
    list_accounts as list_tieba_accounts,
    upsert_account as upsert_tieba_account,
)

router = APIRouter(tags=["tieba"])
PAID_ONLY = "该功能仅对付费会员开放"


def _paid(user: User) -> None:
    if not can_use_paid_features(user, now_utc()):
        raise HTTPException(status_code=403, detail=PAID_ONLY)


def pan_client(request: Request) -> httpx.Client:
    existing = getattr(request.app.state, "pan_http_client", None)
    if existing is not None:
        return existing
    client = httpx.Client(timeout=20, follow_redirects=True)
    request.app.state.pan_http_client = client
    return client


def get_tieba_login_store(request: Request) -> LoginSessionStore:
    store = getattr(request.app.state, "tieba_login_sessions", None)
    if store is None:
        store = LoginSessionStore()
        request.app.state.tieba_login_sessions = store
    return store


def _author_out(author: TiebaAuthor, post_count: int = 0) -> TiebaAuthorOut:
    return TiebaAuthorOut(
        id=author.id,
        tieba_uid=author.tieba_uid,
        name=author.name,
        home_url=author.home_url,
        avatar_url=author.avatar_url,
        pinned=bool(getattr(author, "pinned", False)),
        post_count=int(post_count),
        last_synced_at=author.last_synced_at.isoformat() if author.last_synced_at else None,
    )


def _author_out_with_session(session: Session, author: TiebaAuthor) -> TiebaAuthorOut:
    return _author_out(author, post_count=author_post_count(session, author.id))


@router.get("/api/tieba/accounts", response_model=list[TiebaAccountOut])
def read_tieba_accounts(
    user: User = Depends(get_current_user),
    session: Session = Depends(get_db),
):
    _paid(user)
    return [
        TiebaAccountOut.model_validate(row)
        for row in list_tieba_accounts(session, user.id)
    ]


@router.get(
    "/api/tieba/accounts/{account_id}/forums",
    response_model=TiebaLikedForumsOut,
)
def read_tieba_account_forums(
    account_id: int,
    request: Request,
    user: User = Depends(get_current_user),
    session: Session = Depends(get_db),
):
    _paid(user)
    try:
        rows = list_account_forums(
            session, pan_client(request), user.id, account_id
        )
        session.commit()
    except TiebaAccountServiceError as error:
        session.commit()
        raise HTTPException(status_code=422, detail=str(error)) from error
    return TiebaLikedForumsOut(
        forums=[TiebaLikedForumOut(name=row["name"], fid=row.get("fid") or "") for row in rows]
    )


@router.post("/api/tieba/login", response_model=TiebaLoginOut, status_code=201)
def start_tieba_login(
    body: TiebaLoginStartIn,
    request: Request,
    user: User = Depends(get_current_user),
    session: Session = Depends(get_db),
):
    _paid(user)
    if body.account_id is not None and get_tieba_account(
        session, user.id, body.account_id
    ) is None:
        raise HTTPException(status_code=404, detail="账号不存在")
    try:
        started = start_qr(pan_client(request))
    except QrLoginFailed as exc:
        raise HTTPException(
            status_code=502, detail="暂时无法打开贴吧登录，请稍后再试"
        ) from exc
    item = get_tieba_login_store(request).create(
        user_id=user.id,
        account_id=body.account_id,
        sign=started.sign,
        gid=started.gid,
        image=started.image,
        content_type=started.content_type,
    )
    return TiebaLoginOut(id=item.id, status=item.status, nickname=None)


@router.get("/api/tieba/login/{session_id}/qrcode")
def tieba_login_qrcode(
    session_id: str,
    request: Request,
    user: User = Depends(get_current_user),
):
    _paid(user)
    item = get_tieba_login_store(request).get(session_id, user.id)
    if item is None or item.status == "expired":
        raise HTTPException(status_code=404, detail="登录已过期，请重新发起")
    return Response(content=item.image, media_type=item.content_type)


@router.get("/api/tieba/login/{session_id}", response_model=TiebaLoginOut)
def tieba_login_status(
    session_id: str,
    request: Request,
    user: User = Depends(get_current_user),
    session: Session = Depends(get_db),
    now: datetime = Depends(now_utc),
):
    _paid(user)
    store = get_tieba_login_store(request)
    item = store.get(session_id, user.id)
    if item is None:
        raise HTTPException(status_code=404, detail="登录已过期，请重新发起")
    if item.status in {"ready", "expired"}:
        return TiebaLoginOut(id=item.id, status=item.status, nickname=item.nickname)
    try:
        polled = poll_qr(pan_client(request), item.sign, item.gid)
    except QrLoginFailed as exc:
        store.mark(session_id, user.id, "expired")
        raise HTTPException(status_code=502, detail="扫码失败，请重试") from exc
    if polled.state in {"waiting", "scanned"}:
        store.mark(session_id, user.id, polled.state)
        return TiebaLoginOut(id=item.id, status=polled.state, nickname=None)
    if polled.state != "ready" or not polled.cookie:
        store.mark(session_id, user.id, "expired")
        return TiebaLoginOut(id=item.id, status="expired", nickname=None)
    try:
        row = upsert_tieba_account(
            session,
            pan_client(request),
            user.id,
            polled.cookie,
            now,
            account_id=item.account_id,
            profile=polled.profile,
        )
        session.commit()
    except TiebaAccountServiceError as error:
        session.rollback()
        store.mark(session_id, user.id, "expired")
        raise HTTPException(status_code=422, detail=str(error)) from error
    store.mark(
        session_id,
        user.id,
        "ready",
        cookie=polled.cookie,
        nickname=row.screen_name,
    )
    return TiebaLoginOut(id=item.id, status="ready", nickname=row.screen_name)


@router.post("/api/tieba/accounts", response_model=TiebaAccountOut, status_code=201)
def bind_tieba_account(
    body: TiebaAccountBindIn,
    request: Request,
    user: User = Depends(get_current_user),
    session: Session = Depends(get_db),
    now: datetime = Depends(now_utc),
):
    """保留 Cookie 绑定供排障/测试；产品入口以扫码为准。"""
    _paid(user)
    try:
        row = upsert_tieba_account(
            session,
            pan_client(request),
            user.id,
            body.cookie,
            now,
            account_id=body.account_id,
        )
        session.commit()
    except TiebaAccountServiceError as error:
        session.rollback()
        raise HTTPException(status_code=422, detail=str(error)) from error
    return TiebaAccountOut.model_validate(row)


@router.post("/api/tieba/accounts/{account_id}/check", response_model=TiebaAccountOut)
def check_bound_tieba_account(
    account_id: int,
    request: Request,
    user: User = Depends(get_current_user),
    session: Session = Depends(get_db),
    now: datetime = Depends(now_utc),
):
    _paid(user)
    try:
        row = check_tieba_account(
            session, pan_client(request), user.id, account_id, now
        )
        session.commit()
    except TiebaAccountServiceError as error:
        session.rollback()
        raise HTTPException(status_code=422, detail=str(error)) from error
    return TiebaAccountOut.model_validate(row)


@router.delete("/api/tieba/accounts/{account_id}", response_model=OkOut)
def remove_tieba_account(
    account_id: int,
    user: User = Depends(get_current_user),
    session: Session = Depends(get_db),
):
    _paid(user)
    try:
        delete_tieba_account(session, user.id, account_id)
        session.commit()
    except TiebaAccountServiceError as error:
        session.rollback()
        raise HTTPException(status_code=404, detail=str(error)) from error
    return OkOut(ok=True)


@router.get("/api/tieba/authors", response_model=list[TiebaAuthorOut])
def read_authors(
    user: User = Depends(get_current_user), session: Session = Depends(get_db)
):
    return [
        _author_out(author, post_count=count)
        for author, count in list_authors_with_counts(session, user.id)
    ]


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
    return _author_out_with_session(session, author)


@router.patch("/api/tieba/authors/{author_id}/pin", response_model=TiebaAuthorOut)
def pin_author(
    author_id: int,
    body: TiebaAuthorPinIn,
    user: User = Depends(get_current_user),
    session: Session = Depends(get_db),
):
    try:
        author = set_author_pinned(session, user.id, author_id, body.pinned)
        session.commit()
    except TiebaServiceError as error:
        session.rollback()
        raise HTTPException(status_code=404, detail=str(error)) from error
    return _author_out_with_session(session, author)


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
    return _author_out_with_session(session, author)
