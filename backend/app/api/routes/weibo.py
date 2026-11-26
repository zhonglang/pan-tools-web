from datetime import datetime
from pathlib import Path
from urllib.parse import quote

import httpx
from fastapi import APIRouter, Depends, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import RedirectResponse
from sqlalchemy.orm import Session

from app.adapters.weibo import (
    WeiboApiError,
    build_authorize_url,
    exchange_code,
    fetch_user,
)
from app.api.routes.transfers import to_job
from app.core.config import get_settings
from app.core.deps import get_current_user, get_db, now_utc
from app.crud.jobs import items_for
from app.models import User
from app.schemas import JobOut
from app.schemas.weibo import OkOut, WeiboAccountOut, WeiboOAuthStartOut
from app.services.membership import can_use_paid_features
from app.services.weibo import (
    WeiboServiceError,
    create_post_job,
    delete_account,
    list_accounts,
    require_weibo_config,
    upsert_account,
)
from app.services.weibo_oauth import issue_state, take_state

router = APIRouter(prefix="/api/weibo", tags=["weibo"])
PAID_ONLY = "该功能仅对付费会员开放"
ALLOWED_IMAGE_TYPES = {
    "image/jpeg": ".jpg",
    "image/png": ".png",
    "image/gif": ".gif",
}


def _paid(user: User) -> None:
    if not can_use_paid_features(user, now_utc()):
        raise HTTPException(status_code=403, detail=PAID_ONLY)


def _pan_client(request: Request) -> httpx.Client:
    client = getattr(request.app.state, "pan_http_client", None)
    if client is None:
        client = httpx.Client()
        request.app.state.pan_http_client = client
    return client


def _frontend_weibo(query: str) -> str:
    base = (get_settings().weibo_frontend_base or "").rstrip("/")
    if not base:
        base = ""
    return f"{base}/weibo?{query}"


@router.get("/accounts", response_model=list[WeiboAccountOut])
def read_accounts(
    user: User = Depends(get_current_user),
    session: Session = Depends(get_db),
):
    _paid(user)
    return [WeiboAccountOut.model_validate(row) for row in list_accounts(session, user.id)]


@router.get("/oauth/start", response_model=WeiboOAuthStartOut)
def oauth_start(user: User = Depends(get_current_user)):
    _paid(user)
    try:
        app_key, _, redirect_uri, _ = require_weibo_config()
    except WeiboServiceError as error:
        raise HTTPException(status_code=422, detail=str(error)) from error
    state = issue_state(user.id)
    return WeiboOAuthStartOut(
        authorize_url=build_authorize_url(app_key, redirect_uri, state)
    )


@router.get("/oauth/callback")
def oauth_callback(
    request: Request,
    code: str | None = None,
    state: str | None = None,
    session: Session = Depends(get_db),
    now: datetime = Depends(now_utc),
):
    if not code or not state:
        return RedirectResponse(_frontend_weibo("error=" + quote("缺少授权参数")))
    user_id = take_state(state)
    if user_id is None:
        return RedirectResponse(_frontend_weibo("error=" + quote("授权已过期，请重试")))
    try:
        app_key, app_secret, redirect_uri, _ = require_weibo_config()
        token = exchange_code(
            _pan_client(request),
            app_key=app_key,
            app_secret=app_secret,
            redirect_uri=redirect_uri,
            code=code,
        )
        profile = fetch_user(_pan_client(request), token["access_token"], token["uid"])
        avatar = profile.get("avatar_large")
        if not isinstance(avatar, str):
            avatar = profile.get("profile_image_url")
        if not isinstance(avatar, str):
            avatar = None
        upsert_account(
            session,
            user_id,
            weibo_uid=token["uid"],
            screen_name=str(
                profile.get("screen_name") or profile.get("name") or token["uid"]
            ),
            avatar_url=avatar,
            access_token=token["access_token"],
            expires_in=token["expires_in"],
            now=now,
        )
        session.commit()
    except (WeiboApiError, WeiboServiceError) as error:
        session.rollback()
        return RedirectResponse(_frontend_weibo("error=" + quote(str(error))))
    except Exception:
        session.rollback()
        return RedirectResponse(_frontend_weibo("error=" + quote("绑定失败")))
    return RedirectResponse(_frontend_weibo("bound=1"))


@router.delete("/accounts/{account_id}", response_model=OkOut)
def unbind_account(
    account_id: int,
    user: User = Depends(get_current_user),
    session: Session = Depends(get_db),
):
    _paid(user)
    try:
        delete_account(session, user.id, account_id)
        session.commit()
    except WeiboServiceError as error:
        session.rollback()
        raise HTTPException(status_code=404, detail=str(error)) from error
    return OkOut(ok=True)


@router.post("/posts", response_model=JobOut, status_code=201)
async def create_post(
    text: str = Form(default=""),
    account_ids: list[int] = Form(default=[]),
    images: list[UploadFile] | None = File(default=None),
    user: User = Depends(get_current_user),
    session: Session = Depends(get_db),
    now: datetime = Depends(now_utc),
):
    _paid(user)
    files: list[tuple[str, bytes]] = []
    for upload in images or []:
        content_type = (upload.content_type or "").lower()
        if content_type not in ALLOWED_IMAGE_TYPES:
            raise HTTPException(status_code=422, detail="仅支持 JPG/PNG/GIF 图片")
        data = await upload.read()
        if not data:
            continue
        if len(data) > 5 * 1024 * 1024:
            raise HTTPException(status_code=422, detail="单张图片需小于 5MB")
        name = Path(upload.filename or "image.jpg").name
        files.append((name, data))
    try:
        job = create_post_job(session, user.id, list(account_ids), text, files, now)
        session.commit()
    except WeiboServiceError as error:
        session.rollback()
        raise HTTPException(status_code=422, detail=str(error)) from error
    return to_job(job, items_for(session, job.id))
