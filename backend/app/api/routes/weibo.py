from datetime import datetime
from pathlib import Path

import httpx
from fastapi import APIRouter, Depends, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import Response
from sqlalchemy.orm import Session

from app.adapters.weibo import WeiboApiError, fetch_profile
from app.api.routes.transfers import to_job
from app.core.deps import get_current_user, get_db, now_utc
from app.crud.jobs import items_for
from app.models import User
from app.pans.weibo_login import QrLoginFailed, poll_qr, start_qr
from app.schemas import JobOut
from app.schemas.weibo import OkOut, WeiboAccountOut, WeiboLoginOut, WeiboLoginStartIn
from app.schemas.weibo_manju import (
    WeiboManjuCodeItemOut,
    WeiboManjuCodesOut,
    WeiboManjuGenerateIn,
    WeiboManjuGenerateOut,
    WeiboManjuPostIn,
    WeiboManjuTiebaOut,
)
from app.services.baidu_login_sessions import LoginSessionStore
from app.services.membership import can_use_paid_features
from app.services.tieba_accounts import (
    TiebaAccountServiceError,
    get_account as get_tieba_account,
    get_primary_valid as get_primary_tieba_account,
    resolve_post_forum,
)
from app.services.weibo import (
    WeiboServiceError,
    check_account,
    create_post_job,
    delete_account,
    get_account,
    list_accounts,
    retry_failed_post,
    upsert_account,
)
from app.services.weibo_manju import (
    create_manju_post_job,
    generate_copy,
    list_available_codes,
)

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


def get_weibo_login_store(request: Request) -> LoginSessionStore:
    store = getattr(request.app.state, "weibo_login_sessions", None)
    if store is None:
        store = LoginSessionStore()
        request.app.state.weibo_login_sessions = store
    return store


@router.get("/accounts", response_model=list[WeiboAccountOut])
def read_accounts(
    user: User = Depends(get_current_user),
    session: Session = Depends(get_db),
):
    _paid(user)
    return [WeiboAccountOut.model_validate(row) for row in list_accounts(session, user.id)]


@router.post("/login", response_model=WeiboLoginOut, status_code=201)
def start_weibo_login(
    body: WeiboLoginStartIn,
    request: Request,
    user: User = Depends(get_current_user),
    session: Session = Depends(get_db),
):
    _paid(user)
    if body.account_id is not None and get_account(session, user.id, body.account_id) is None:
        raise HTTPException(status_code=404, detail="账号不存在")
    try:
        started = start_qr(_pan_client(request))
    except QrLoginFailed as exc:
        raise HTTPException(
            status_code=502, detail="暂时无法打开微博登录，请稍后再试"
        ) from exc
    item = get_weibo_login_store(request).create(
        user_id=user.id,
        account_id=body.account_id,
        sign=started.qrid,
        gid="weibo",
        image=started.image,
        content_type=started.content_type,
    )
    return WeiboLoginOut(id=item.id, status=item.status, nickname=None)


@router.get("/login/{session_id}/qrcode")
def weibo_login_qrcode(
    session_id: str,
    request: Request,
    user: User = Depends(get_current_user),
):
    _paid(user)
    item = get_weibo_login_store(request).get(session_id, user.id)
    if item is None or item.status == "expired":
        raise HTTPException(status_code=404, detail="登录已过期，请重新发起")
    return Response(content=item.image, media_type=item.content_type)


@router.get("/login/{session_id}", response_model=WeiboLoginOut)
def weibo_login_status(
    session_id: str,
    request: Request,
    user: User = Depends(get_current_user),
    session: Session = Depends(get_db),
    now: datetime = Depends(now_utc),
):
    _paid(user)
    store = get_weibo_login_store(request)
    item = store.get(session_id, user.id)
    if item is None:
        raise HTTPException(status_code=404, detail="登录已过期，请重新发起")
    if item.status in {"ready", "expired"}:
        return WeiboLoginOut(id=item.id, status=item.status, nickname=item.nickname)
    try:
        polled = poll_qr(_pan_client(request), item.sign)
    except QrLoginFailed as exc:
        store.mark(session_id, user.id, "expired")
        raise HTTPException(status_code=502, detail=str(exc) or "扫码失败") from exc
    if polled.status in {"waiting", "scanned"}:
        store.mark(session_id, user.id, polled.status)
        return WeiboLoginOut(id=item.id, status=polled.status, nickname=None)
    if polled.status != "ready" or not polled.cookie:
        store.mark(session_id, user.id, "expired")
        return WeiboLoginOut(id=item.id, status="expired", nickname=None)
    try:
        profile = fetch_profile(_pan_client(request), polled.cookie)
        # 点「重新扫码」时必须扫回同一个微博 UID，避免误更新别的号、原号仍失效
        if item.account_id is not None:
            target = get_account(session, user.id, item.account_id)
            if target is None:
                raise WeiboServiceError("账号不存在")
            if str(profile["uid"]) != str(target.weibo_uid):
                raise WeiboServiceError(
                    f"扫码账号是「{profile['screen_name']}」，"
                    f"与「{target.screen_name}」不一致，请用原账号重新扫码"
                )
        upsert_account(
            session,
            user.id,
            weibo_uid=profile["uid"],
            screen_name=profile["screen_name"],
            avatar_url=profile["avatar_url"] or None,
            cookie=polled.cookie,
            now=now,
        )
        session.commit()
        store.mark(
            session_id,
            user.id,
            "ready",
            cookie=polled.cookie,
            nickname=profile["screen_name"],
        )
        return WeiboLoginOut(
            id=item.id, status="ready", nickname=profile["screen_name"]
        )
    except (WeiboApiError, WeiboServiceError) as error:
        session.rollback()
        store.mark(session_id, user.id, "expired")
        raise HTTPException(status_code=422, detail=str(error)) from error


@router.post("/accounts/{account_id}/check", response_model=WeiboAccountOut)
def check_weibo_account(
    account_id: int,
    request: Request,
    user: User = Depends(get_current_user),
    session: Session = Depends(get_db),
    now: datetime = Depends(now_utc),
):
    _paid(user)
    try:
        account = check_account(session, _pan_client(request), user.id, account_id, now)
        session.commit()
    except WeiboServiceError as error:
        detail = str(error)
        if detail == "账号不存在":
            session.rollback()
            raise HTTPException(status_code=404, detail=detail) from error
        session.commit()
        raise HTTPException(status_code=422, detail=detail) from error
    return WeiboAccountOut.model_validate(account)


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


@router.post("/posts/{job_id}/retry", response_model=JobOut)
def retry_post(
    job_id: int,
    user: User = Depends(get_current_user),
    session: Session = Depends(get_db),
    now: datetime = Depends(now_utc),
):
    _paid(user)
    try:
        job = retry_failed_post(session, user.id, job_id, now)
        session.commit()
    except WeiboServiceError as error:
        session.rollback()
        detail = str(error)
        code = 404 if detail == "任务不存在" else 422
        raise HTTPException(status_code=code, detail=detail) from error
    return to_job(job, items_for(session, job.id))


@router.post("/posts", response_model=JobOut, status_code=201)
async def create_post(
    request: Request,
    text: str = Form(default=""),
    account_ids: list[int] = Form(default=[]),
    images: list[UploadFile] | None = File(default=None),
    publish_tieba: bool = Form(default=False),
    tieba_account_id: int | None = Form(default=None),
    tieba_forum: str = Form(default=""),
    tieba_title: str = Form(default=""),
    tieba_body: str = Form(default=""),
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
        tieba_payload: dict | None = None
        if publish_tieba:
            cleaned_title = tieba_title.strip()
            cleaned_body = tieba_body.strip() or text.strip()
            if not cleaned_title:
                raise WeiboServiceError("请填写贴吧标题")
            if not cleaned_body and not files:
                raise WeiboServiceError("请填写贴吧正文或添加图片")
            if tieba_account_id is not None:
                tieba_account = get_tieba_account(session, user.id, tieba_account_id)
                if tieba_account is None:
                    raise WeiboServiceError("贴吧账号不存在")
                if tieba_account.status != "valid":
                    raise WeiboServiceError(
                        f"贴吧「{tieba_account.screen_name or tieba_account.tieba_uid}」已失效，请重新绑定"
                    )
            else:
                tieba_account = get_primary_tieba_account(session, user.id)
                if tieba_account is None:
                    raise WeiboServiceError("请先绑定有效的贴吧发帖账号")
            try:
                forum = resolve_post_forum(
                    session,
                    _pan_client(request),
                    user.id,
                    tieba_account,
                    tieba_forum.strip() or None,
                )
            except TiebaAccountServiceError as err:
                raise WeiboServiceError(str(err)) from err
            tieba_payload = {
                "channel": "tieba",
                "tieba_account_id": tieba_account.id,
                "forum": forum,
                "title": cleaned_title,
                "text": cleaned_body,
                "image_account_id": 0,
            }
        job = create_post_job(
            session,
            user.id,
            list(account_ids),
            text,
            files,
            now,
            tieba_payload=tieba_payload,
        )
        session.commit()
    except WeiboServiceError as error:
        session.rollback()
        raise HTTPException(status_code=422, detail=str(error)) from error
    return to_job(job, items_for(session, job.id))


@router.get("/manju/codes", response_model=WeiboManjuCodesOut)
def get_manju_codes(
    request: Request,
    user: User = Depends(get_current_user),
    session: Session = Depends(get_db),
):
    _paid(user)
    try:
        result = list_available_codes(session, _pan_client(request), user.id)
        session.commit()
    except WeiboServiceError as error:
        session.commit()
        raise HTTPException(status_code=422, detail=str(error)) from error
    return WeiboManjuCodesOut(
        configured=bool(result["configured"]),
        codes=[WeiboManjuCodeItemOut(**row) for row in result["codes"]],
    )


@router.post("/manju/generate", response_model=WeiboManjuGenerateOut)
def generate_manju_copy(
    body: WeiboManjuGenerateIn,
    request: Request,
    user: User = Depends(get_current_user),
    session: Session = Depends(get_db),
):
    _paid(user)
    try:
        result = generate_copy(
            session, _pan_client(request), body.title, body.account_count
        )
    except WeiboServiceError as error:
        raise HTTPException(status_code=422, detail=str(error)) from error
    return WeiboManjuGenerateOut(
        weibo_texts=result["weibo_texts"],
        tieba=WeiboManjuTiebaOut(**result["tieba"]),
    )


@router.post("/manju/posts", response_model=JobOut, status_code=201)
def create_manju_post(
    body: WeiboManjuPostIn,
    request: Request,
    user: User = Depends(get_current_user),
    session: Session = Depends(get_db),
    now: datetime = Depends(now_utc),
):
    _paid(user)
    tieba = None
    if body.tieba is not None:
        tieba = {"title": body.tieba.title, "body": body.tieba.body}
    try:
        job = create_manju_post_job(
            session,
            _pan_client(request),
            user.id,
            title=body.title,
            code=body.code,
            account_ids=list(body.account_ids),
            weibo_texts=body.weibo_texts,
            now=now,
            tieba=tieba,
            auto_comment=body.auto_comment,
            auto_tieba=body.auto_tieba,
            tieba_forum=body.tieba_forum,
            tieba_account_id=body.tieba_account_id,
        )
        session.commit()
    except WeiboServiceError as error:
        session.rollback()
        raise HTTPException(status_code=422, detail=str(error)) from error
    return to_job(job, items_for(session, job.id))
