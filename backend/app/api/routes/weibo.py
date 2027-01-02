from datetime import datetime, timezone
from pathlib import Path
from typing import overload

import httpx
from fastapi import APIRouter, Depends, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import Response
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.adapters.weibo import WeiboApiError, fetch_profile
from app.api.routes.transfers import to_job
from app.core.deps import get_current_user, get_db, now_utc
from app.crud.jobs import items_for
from app.models import User, WeiboAutoPublishConfig, WeiboAutoPublishDispatch
from app.pans.weibo_login import QrLoginFailed, poll_qr, start_qr
from app.schemas import JobOut
from app.schemas.weibo import OkOut, WeiboAccountOut, WeiboLoginOut, WeiboLoginStartIn
from app.schemas.weibo_auto_publish import (
    WeiboAutoPublishConfigIn,
    WeiboAutoPublishConfigOut,
    WeiboAutoPublishDispatchOut,
    WeiboAutoPublishScanOut,
    WeiboAutoPublishStateOut,
)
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
from app.services.weibo_auto_publish import (
    DEFAULT_POST_INTERVAL_MINUTES,
    DEFAULT_SCAN_INTERVAL_MINUTES,
    cancel_dispatch,
    list_dispatches,
    parse_account_ids,
    parse_blacklist_prefixes,
    scan_user_auto_publish,
    update_config,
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


@overload
def _utc_dt(dt: None) -> None: ...


@overload
def _utc_dt(dt: datetime) -> datetime: ...


def _utc_dt(dt: datetime | None) -> datetime | None:
    if dt is None:
        return None
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def _get_auto_config(
    session: Session, user_id: int
) -> WeiboAutoPublishConfig | None:
    return session.scalar(
        select(WeiboAutoPublishConfig).where(
            WeiboAutoPublishConfig.user_id == user_id
        )
    )


def _auto_config_out(
    row: WeiboAutoPublishConfig | None,
) -> WeiboAutoPublishConfigOut:
    if row is None:
        return WeiboAutoPublishConfigOut(
            enabled=False,
            account_mode="all",
            weibo_account_ids=[],
            auto_comment=True,
            auto_tieba=False,
            tieba_account_id=None,
            tieba_forum="",
            scan_interval_minutes=DEFAULT_SCAN_INTERVAL_MINUTES,
            post_interval_minutes=DEFAULT_POST_INTERVAL_MINUTES,
            blacklist_prefixes=[],
            last_scanned_at=None,
        )
    return WeiboAutoPublishConfigOut(
        enabled=bool(row.enabled),
        account_mode=row.account_mode,  # type: ignore[arg-type]
        weibo_account_ids=parse_account_ids(row.weibo_account_ids_json),
        auto_comment=bool(row.auto_comment),
        auto_tieba=bool(row.auto_tieba),
        tieba_account_id=row.tieba_account_id,
        tieba_forum=row.tieba_forum or "",
        scan_interval_minutes=row.scan_interval_minutes,
        post_interval_minutes=row.post_interval_minutes,
        blacklist_prefixes=parse_blacklist_prefixes(row.blacklist_prefixes_json),
        last_scanned_at=_utc_dt(row.last_scanned_at),
    )


def _auto_dispatch_out(row: WeiboAutoPublishDispatch) -> WeiboAutoPublishDispatchOut:
    return WeiboAutoPublishDispatchOut(
        id=row.id,
        library_item_id=row.library_item_id,
        prefix=row.prefix,
        publish_date=row.publish_date,
        dedup_key=row.dedup_key,
        title_snapshot=row.title_snapshot,
        status=row.status,
        scheduled_at=_utc_dt(row.scheduled_at),
        job_id=row.job_id,
        error=row.error,
        created_at=_utc_dt(row.created_at),
        updated_at=_utc_dt(row.updated_at),
    )


def _auto_state_out(
    session: Session, user_id: int, cfg: WeiboAutoPublishConfig | None
) -> WeiboAutoPublishStateOut:
    return WeiboAutoPublishStateOut(
        config=_auto_config_out(cfg),
        dispatches=[
            _auto_dispatch_out(row) for row in list_dispatches(session, user_id)
        ],
    )


@router.get("/manju/auto-publish", response_model=WeiboAutoPublishStateOut)
def get_manju_auto_publish(
    user: User = Depends(get_current_user),
    session: Session = Depends(get_db),
):
    _paid(user)
    cfg = _get_auto_config(session, user.id)
    return _auto_state_out(session, user.id, cfg)


@router.put("/manju/auto-publish", response_model=WeiboAutoPublishStateOut)
def put_manju_auto_publish(
    body: WeiboAutoPublishConfigIn,
    request: Request,
    user: User = Depends(get_current_user),
    session: Session = Depends(get_db),
    now: datetime = Depends(now_utc),
):
    _paid(user)
    try:
        cfg = update_config(
            session,
            user.id,
            enabled=body.enabled,
            account_mode=body.account_mode,
            weibo_account_ids=body.weibo_account_ids,
            auto_comment=body.auto_comment,
            auto_tieba=body.auto_tieba,
            tieba_account_id=body.tieba_account_id,
            tieba_forum=body.tieba_forum,
            scan_interval_minutes=body.scan_interval_minutes,
            blacklist_prefixes=body.blacklist_prefixes,
            now=now,
            client=_pan_client(request),
        )
        session.commit()
    except WeiboServiceError as error:
        session.rollback()
        raise HTTPException(status_code=422, detail=str(error)) from error
    return _auto_state_out(session, user.id, cfg)


@router.post("/manju/auto-publish/scan", response_model=WeiboAutoPublishScanOut)
def scan_manju_auto_publish(
    request: Request,
    user: User = Depends(get_current_user),
    session: Session = Depends(get_db),
    now: datetime = Depends(now_utc),
):
    _paid(user)
    cfg = _get_auto_config(session, user.id)
    if cfg is None or not cfg.enabled:
        raise HTTPException(status_code=422, detail="请先开启自动发布开关")
    summary = scan_user_auto_publish(
        session, _pan_client(request), user.id, now, force=True
    )
    session.commit()
    return WeiboAutoPublishScanOut(
        scanned_today=summary.scanned_today,
        enqueued=summary.enqueued,
        skipped_dedup=summary.skipped_dedup,
        skipped_no_images=summary.skipped_no_images,
        skipped_invalid=summary.skipped_invalid,
        skipped_blacklisted=summary.skipped_blacklisted,
        error=summary.error,
        config=_auto_config_out(cfg),
        dispatches=[
            _auto_dispatch_out(row) for row in list_dispatches(session, user.id)
        ],
    )


@router.post(
    "/manju/auto-publish/dispatches/{dispatch_id}/cancel",
    response_model=WeiboAutoPublishDispatchOut,
)
def cancel_manju_auto_publish_dispatch(
    dispatch_id: int,
    user: User = Depends(get_current_user),
    session: Session = Depends(get_db),
    now: datetime = Depends(now_utc),
):
    _paid(user)
    try:
        row = cancel_dispatch(session, user.id, dispatch_id, now)
        session.commit()
    except WeiboServiceError as error:
        session.rollback()
        detail = str(error)
        status_code = 404 if detail == "调度记录不存在" else 422
        raise HTTPException(status_code=status_code, detail=detail) from error
    return _auto_dispatch_out(row)
