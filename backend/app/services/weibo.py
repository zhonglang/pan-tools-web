from __future__ import annotations

import json
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.adapters.weibo import WeiboApiError, publish_status
from app.core.config import get_settings
from app.core.crypto import decrypt_cookie, encrypt_cookie
from app.models import Job, JobItem, WeiboAccount
from app.services.transfers import finish_job, publish

MEDIA_ROOT = Path(__file__).resolve().parents[2] / "data" / "weibo_uploads"


class WeiboServiceError(Exception):
    pass


def _aware(now: datetime) -> datetime:
    return now if now.tzinfo is not None else now.replace(tzinfo=timezone.utc)


def require_weibo_config() -> tuple[str, str, str, str]:
    settings = get_settings()
    if not settings.weibo_app_key or not settings.weibo_app_secret:
        raise WeiboServiceError("未配置微博开放平台")
    if not settings.weibo_redirect_uri:
        raise WeiboServiceError("未配置微博回调地址")
    rip = settings.weibo_rip or "127.0.0.1"
    return (
        settings.weibo_app_key,
        settings.weibo_app_secret,
        settings.weibo_redirect_uri,
        rip,
    )


def list_accounts(session: Session, user_id: int) -> list[WeiboAccount]:
    return list(
        session.scalars(
            select(WeiboAccount)
            .where(WeiboAccount.user_id == user_id)
            .order_by(WeiboAccount.id.desc())
        ).all()
    )


def get_account(
    session: Session, user_id: int, account_id: int
) -> WeiboAccount | None:
    account = session.get(WeiboAccount, account_id)
    if account is None or account.user_id != user_id:
        return None
    return account


def delete_account(session: Session, user_id: int, account_id: int) -> None:
    account = get_account(session, user_id, account_id)
    if account is None:
        raise WeiboServiceError("账号不存在")
    session.delete(account)
    session.flush()


def upsert_account(
    session: Session,
    user_id: int,
    *,
    weibo_uid: str,
    screen_name: str,
    avatar_url: str | None,
    access_token: str,
    expires_in: int,
    now: datetime,
) -> WeiboAccount:
    moment = _aware(now)
    expires_at = moment + timedelta(seconds=max(int(expires_in), 60))
    ciphertext = encrypt_cookie(access_token, get_settings().cookie_fernet_key)
    existing = session.scalar(
        select(WeiboAccount).where(
            WeiboAccount.user_id == user_id, WeiboAccount.weibo_uid == weibo_uid
        )
    )
    if existing is None:
        existing = WeiboAccount(
            user_id=user_id,
            weibo_uid=weibo_uid,
            screen_name=screen_name or weibo_uid,
            avatar_url=avatar_url,
            access_token_ciphertext=ciphertext,
            expires_at=expires_at,
            status="valid",
            created_at=moment,
            updated_at=moment,
        )
        session.add(existing)
    else:
        existing.screen_name = screen_name or existing.screen_name
        existing.avatar_url = avatar_url or existing.avatar_url
        existing.access_token_ciphertext = ciphertext
        existing.expires_at = expires_at
        existing.status = "valid"
        existing.updated_at = moment
    session.flush()
    return existing


def mark_expired(session: Session, account: WeiboAccount, now: datetime) -> None:
    account.status = "expired"
    account.updated_at = _aware(now)
    session.flush()


def create_post_job(
    session: Session,
    user_id: int,
    account_ids: list[int],
    text: str,
    images: list[tuple[str, bytes]],
    now: datetime,
) -> Job:
    moment = _aware(now)
    body = (text or "").strip()
    if not body and not images:
        raise WeiboServiceError("文案和图片不能同时为空")
    if len(images) > 9:
        raise WeiboServiceError("最多上传 9 张图片")
    if not account_ids:
        raise WeiboServiceError("请选择微博账号")
    accounts: list[WeiboAccount] = []
    for account_id in account_ids:
        account = get_account(session, user_id, account_id)
        if account is None:
            raise WeiboServiceError("账号不存在")
        if account.status != "valid":
            raise WeiboServiceError(f"「{account.screen_name}」已失效，请重新授权")
        if _aware(account.expires_at) <= moment:
            mark_expired(session, account, moment)
            raise WeiboServiceError(f"「{account.screen_name}」授权已过期，请重新授权")
        accounts.append(account)

    media_rel = ""
    if images:
        key = uuid.uuid4().hex
        folder = MEDIA_ROOT / key
        folder.mkdir(parents=True, exist_ok=True)
        for index, (filename, raw) in enumerate(images):
            safe = Path(filename).name or f"image-{index}.jpg"
            (folder / f"{index:02d}_{safe}").write_bytes(raw)
        media_rel = key

    job = Job(
        user_id=user_id,
        account_id=None,
        type="weibo_post",
        status="pending",
        directory=media_rel,
        directory_label=(body or "分享图片")[:80],
        created_at=moment,
        updated_at=moment,
    )
    session.add(job)
    session.flush()
    for account in accounts:
        session.add(
            JobItem(
                job_id=job.id,
                status="pending",
                input_text=json.dumps(
                    {"weibo_account_id": account.id, "text": body},
                    ensure_ascii=False,
                ),
                created_at=moment,
                updated_at=moment,
            )
        )
    session.flush()
    return job


def _load_images(media_key: str) -> list[tuple[str, bytes]]:
    if not media_key:
        return []
    folder = MEDIA_ROOT / media_key
    if not folder.is_dir():
        return []
    rows: list[tuple[str, bytes]] = []
    for path in sorted(folder.iterdir()):
        if path.is_file():
            rows.append((path.name, path.read_bytes()))
    return rows


def execute_weibo_post(session: Session, client, job: Job, now: datetime) -> None:
    moment = _aware(now)
    job.status = "running"
    job.updated_at = moment
    publish(session)
    _, _, _, rip = require_weibo_config()
    images = _load_images(job.directory or "")
    items = list(
        session.scalars(
            select(JobItem).where(JobItem.job_id == job.id).order_by(JobItem.id)
        ).all()
    )
    for item in items:
        if item.status != "pending":
            continue
        item.status = "running"
        item.updated_at = moment
        publish(session)
        try:
            payload = json.loads(item.input_text)
            account_id = int(payload["weibo_account_id"])
            text = str(payload.get("text") or "")
            account = session.get(WeiboAccount, account_id)
            if account is None or account.user_id != job.user_id:
                raise WeiboServiceError("账号不存在")
            if account.status != "valid" or _aware(account.expires_at) <= moment:
                mark_expired(session, account, moment)
                raise WeiboServiceError("授权已过期，请重新授权")
            token = decrypt_cookie(
                account.access_token_ciphertext, get_settings().cookie_fernet_key
            )
            result = publish_status(client, token, text, rip, images)
            item.status = "succeeded"
            item.error = None
            item.result = json.dumps(
                {
                    "id": str(result.get("idstr") or result.get("id") or ""),
                    "text": result.get("text"),
                    "screen_name": account.screen_name,
                },
                ensure_ascii=False,
            )
        except WeiboApiError as error:
            item.status = "failed"
            item.error = str(error)[:500]
            if error.expired:
                try:
                    data = json.loads(item.input_text)
                    account = session.get(WeiboAccount, int(data["weibo_account_id"]))
                    if account is not None:
                        mark_expired(session, account, moment)
                except Exception:
                    pass
        except Exception as error:
            item.status = "failed"
            item.error = (str(error).strip() or "发博失败")[:500]
        item.updated_at = datetime.now(timezone.utc)
        publish(session)
    finish_job(job, items, datetime.now(timezone.utc))
    publish(session)


def weibo_status_url(weibo_uid: str, status_id: str) -> str:
    if weibo_uid and status_id:
        return f"https://weibo.com/{weibo_uid}/{status_id}"
    return ""
