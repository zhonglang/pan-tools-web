from __future__ import annotations

import json
import uuid
from datetime import datetime, timezone
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.adapters.tieba_post import (
    TiebaPostError,
    create_reply as tieba_create_reply,
    create_thread as tieba_create_thread,
)
from app.adapters.weibo import (
    WeiboApiError,
    create_comment,
    fetch_profile,
    publish_status,
)
from app.core.config import get_settings
from app.core.crypto import decrypt_cookie, encrypt_cookie
from app.models import Job, JobItem, TiebaAccount, WeiboAccount
from app.services.tieba_accounts import mark_expired as mark_tieba_expired
from app.services.transfers import finish_job, publish

MEDIA_ROOT = Path(__file__).resolve().parents[2] / "data" / "weibo_uploads"


class WeiboServiceError(Exception):
    pass


def _aware(now: datetime) -> datetime:
    return now if now.tzinfo is not None else now.replace(tzinfo=timezone.utc)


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
    cookie: str,
    now: datetime,
) -> WeiboAccount:
    moment = _aware(now)
    ciphertext = encrypt_cookie(cookie, get_settings().cookie_fernet_key)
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
            cookie_ciphertext=ciphertext,
            status="valid",
            created_at=moment,
            updated_at=moment,
        )
        session.add(existing)
    else:
        existing.screen_name = screen_name or existing.screen_name
        existing.avatar_url = avatar_url or existing.avatar_url
        existing.cookie_ciphertext = ciphertext
        existing.status = "valid"
        existing.updated_at = moment
    session.flush()
    return existing


def mark_expired(session: Session, account: WeiboAccount, now: datetime) -> None:
    account.status = "expired"
    account.updated_at = _aware(now)
    session.flush()


def check_account(
    session: Session, client, user_id: int, account_id: int, now: datetime
) -> WeiboAccount:
    account = get_account(session, user_id, account_id)
    if account is None:
        raise WeiboServiceError("账号不存在")
    moment = _aware(now)
    cookie = decrypt_cookie(account.cookie_ciphertext, get_settings().cookie_fernet_key)
    try:
        profile = fetch_profile(client, cookie)
        account.screen_name = profile["screen_name"] or account.screen_name
        if profile.get("avatar_url"):
            account.avatar_url = profile["avatar_url"]
        account.status = "valid"
        account.updated_at = moment
    except WeiboApiError as error:
        mark_expired(session, account, moment)
        if error.expired:
            raise WeiboServiceError("登录已失效，请重新扫码") from error
        raise WeiboServiceError(str(error)) from error
    session.flush()
    return account


def create_post_job(
    session: Session,
    user_id: int,
    account_ids: list[int],
    text: str,
    images: list[tuple[str, bytes]],
    now: datetime,
    *,
    texts: list[str] | None = None,
    per_account_images: dict[int, list[tuple[str, bytes]]] | None = None,
    directory_label: str | None = None,
    comment: str | None = None,
    comment_expected: bool = False,
    tieba_payload: dict | None = None,
) -> Job:
    moment = _aware(now)
    body = (text or "").strip()
    if not account_ids and tieba_payload is None:
        raise WeiboServiceError("请选择微博账号")
    accounts: list[WeiboAccount] = []
    for account_id in account_ids:
        account = get_account(session, user_id, account_id)
        if account is None:
            raise WeiboServiceError("账号不存在")
        if account.status != "valid":
            raise WeiboServiceError(f"「{account.screen_name}」已失效，请重新扫码")
        accounts.append(account)

    if accounts:
        if texts is not None:
            cleaned_texts = [str(item).strip() for item in texts]
            if len(cleaned_texts) != len(accounts):
                raise WeiboServiceError("文案条数必须与账号数一致")
            if any(not item for item in cleaned_texts):
                raise WeiboServiceError("文案不能为空")
        else:
            cleaned_texts = [body] * len(accounts)
    else:
        cleaned_texts = []

    if per_account_images is not None:
        for account in accounts:
            rows = per_account_images.get(account.id) or []
            if len(rows) > 9:
                raise WeiboServiceError("最多上传 9 张图片")
        has_any_image = any(
            per_account_images.get(account.id) for account in accounts
        )
        if accounts and not any(cleaned_texts) and not has_any_image:
            raise WeiboServiceError("文案和图片不能同时为空")
        media_rel = ""
        if has_any_image:
            key = uuid.uuid4().hex
            root = MEDIA_ROOT / key
            root.mkdir(parents=True, exist_ok=True)
            for account in accounts:
                rows = per_account_images.get(account.id) or []
                if not rows:
                    continue
                folder = root / str(account.id)
                folder.mkdir(parents=True, exist_ok=True)
                for index, (filename, raw) in enumerate(rows):
                    safe = Path(filename).name or f"image-{index}.jpg"
                    (folder / f"{index:02d}_{safe}").write_bytes(raw)
            media_rel = key
    else:
        if accounts and not body and not images:
            raise WeiboServiceError("文案和图片不能同时为空")
        if len(images) > 9:
            raise WeiboServiceError("最多上传 9 张图片")
        media_rel = ""
        if images:
            key = uuid.uuid4().hex
            folder = MEDIA_ROOT / key
            folder.mkdir(parents=True, exist_ok=True)
            for index, (filename, raw) in enumerate(images):
                safe = Path(filename).name or f"image-{index}.jpg"
                (folder / f"{index:02d}_{safe}").write_bytes(raw)
            media_rel = key

    tieba_label = (
        str(tieba_payload.get("title") or "").strip() if tieba_payload else ""
    )
    label_source = (
        directory_label
        or body
        or (cleaned_texts[0] if cleaned_texts else "")
        or tieba_label
        or "分享图片"
    )
    job = Job(
        user_id=user_id,
        account_id=None,
        type="weibo_post",
        status="pending",
        directory=media_rel,
        directory_label=label_source[:80],
        created_at=moment,
        updated_at=moment,
    )
    session.add(job)
    session.flush()
    comment_body = (comment or "").strip()
    for account, item_text in zip(accounts, cleaned_texts, strict=True):
        payload: dict = {"weibo_account_id": account.id, "text": item_text}
        if comment_expected:
            payload["comment_expected"] = True
            payload["comment"] = comment_body
        session.add(
            JobItem(
                job_id=job.id,
                status="pending",
                input_text=json.dumps(payload, ensure_ascii=False),
                created_at=moment,
                updated_at=moment,
            )
        )
    if tieba_payload is not None:
        session.add(
            JobItem(
                job_id=job.id,
                status="pending",
                input_text=json.dumps(tieba_payload, ensure_ascii=False),
                created_at=moment,
                updated_at=moment,
            )
        )
    session.flush()
    return job


def _load_images_from_dir(folder: Path) -> list[tuple[str, bytes]]:
    if not folder.is_dir():
        return []
    rows: list[tuple[str, bytes]] = []
    for path in sorted(folder.iterdir()):
        if path.is_file():
            rows.append((path.name, path.read_bytes()))
    return rows


def _load_images(media_key: str) -> list[tuple[str, bytes]]:
    if not media_key:
        return []
    return _load_images_from_dir(MEDIA_ROOT / media_key)


def _load_images_for_account(media_key: str, account_id: int) -> list[tuple[str, bytes]]:
    if not media_key:
        return []
    folder = MEDIA_ROOT / media_key / str(account_id)
    if folder.is_dir():
        return _load_images_from_dir(folder)
    return _load_images(media_key)


def retry_failed_post(
    session: Session, user_id: int, job_id: int, now: datetime
) -> Job:
    moment = _aware(now)
    job = session.get(Job, job_id)
    if job is None or job.user_id != user_id or job.type != "weibo_post":
        raise WeiboServiceError("任务不存在")
    if job.status in {"pending", "running"}:
        raise WeiboServiceError("任务正在执行，请稍后再试")
    if job.status not in {"failed", "partial"}:
        raise WeiboServiceError("仅失败或部分成功的发博任务可重发")
    items = list(
        session.scalars(
            select(JobItem).where(JobItem.job_id == job.id).order_by(JobItem.id)
        ).all()
    )
    failed = [item for item in items if item.status == "failed"]
    if not failed:
        raise WeiboServiceError("没有可重发的失败条目")
    for item in failed:
        payload = json.loads(item.input_text)
        if payload.get("channel") == "tieba":
            account = session.get(TiebaAccount, int(payload["tieba_account_id"]))
            if account is None or account.user_id != user_id:
                raise WeiboServiceError("贴吧账号不存在，请重新绑定后再发")
            if account.status != "valid":
                raise WeiboServiceError(
                    f"贴吧「{account.screen_name or account.tieba_uid}」已失效，请重新绑定后再重发"
                )
        else:
            account_id = int(payload["weibo_account_id"])
            account = get_account(session, user_id, account_id)
            if account is None:
                raise WeiboServiceError("账号不存在，请重新绑定后再发")
            if account.status != "valid":
                raise WeiboServiceError(
                    f"「{account.screen_name or account.weibo_uid}」已失效，请重新扫码后再重发"
                )
        item.status = "pending"
        item.error = None
        item.result = None
        item.attempts = int(item.attempts or 0) + 1
        item.updated_at = moment
    job.status = "pending"
    job.error = None
    job.updated_at = moment
    session.flush()
    return job


def _execute_tieba_item(
    session: Session,
    client,
    job: Job,
    item: JobItem,
    payload: dict,
    media_key: str,
    moment: datetime,
) -> None:
    account_id = int(payload["tieba_account_id"])
    account = session.get(TiebaAccount, account_id)
    if account is None or account.user_id != job.user_id:
        raise WeiboServiceError("贴吧账号不存在")
    if account.status != "valid":
        raise WeiboServiceError("贴吧登录已失效，请重新绑定")
    cookie = decrypt_cookie(
        account.cookie_ciphertext, get_settings().cookie_fernet_key
    )
    image_account_id = int(payload.get("image_account_id") or 0)
    images = (
        _load_images_for_account(media_key, image_account_id)
        if image_account_id
        else _load_images(media_key)
    )
    forum = str(payload.get("forum") or "").strip()
    title = str(payload.get("title") or "").strip()
    text = str(payload.get("text") or "").strip()
    posted = tieba_create_thread(
        client,
        cookie,
        forum=forum,
        title=title,
        content=text,
        images=images,
    )
    result_payload: dict = {
        "channel": "tieba",
        "tid": posted["tid"],
        "url": posted["url"],
        "forum": posted["forum"],
        "screen_name": account.screen_name,
        "title": title,
        "images": int(posted.get("images") or 0),
    }
    comment_text = str(payload.get("comment") or "").strip()
    comment_expected = bool(payload.get("comment_expected"))
    if comment_text:
        try:
            reply = tieba_create_reply(
                client,
                cookie,
                forum=forum,
                fid=posted["fid"],
                tid=posted["tid"],
                content=comment_text,
            )
            result_payload["comment_id"] = reply.get("pid") or ""
        except TiebaPostError as comment_error:
            result_payload["comment_error"] = str(comment_error)[:300]
            if comment_error.expired:
                mark_tieba_expired(session, account, moment)
        except Exception as comment_error:  # noqa: BLE001
            result_payload["comment_error"] = (
                str(comment_error).strip() or "评论失败"
            )[:300]
    elif comment_expected:
        result_payload["comment_skipped"] = "资源库无可用网盘链接，已跳过评论"
    item.status = "succeeded"
    item.error = None
    item.result = json.dumps(result_payload, ensure_ascii=False)


def execute_weibo_post(session: Session, client, job: Job, now: datetime) -> None:
    moment = _aware(now)
    job.status = "running"
    job.updated_at = moment
    publish(session)
    media_key = job.directory or ""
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
            if payload.get("channel") == "tieba":
                _execute_tieba_item(
                    session, client, job, item, payload, media_key, moment
                )
            else:
                account_id = int(payload["weibo_account_id"])
                text = str(payload.get("text") or "")
                account = session.get(WeiboAccount, account_id)
                if account is None or account.user_id != job.user_id:
                    raise WeiboServiceError("账号不存在")
                if account.status != "valid":
                    raise WeiboServiceError("登录已失效，请重新扫码")
                cookie = decrypt_cookie(
                    account.cookie_ciphertext, get_settings().cookie_fernet_key
                )
                images = _load_images_for_account(media_key, account_id)
                result = publish_status(client, cookie, text, images)
                status_id = str(result.get("idstr") or result.get("id") or "")
                result_payload: dict = {
                    "id": status_id,
                    "text": result.get("text") or result.get("content") or text,
                    "screen_name": account.screen_name,
                }
                comment_text = str(payload.get("comment") or "").strip()
                comment_expected = bool(payload.get("comment_expected"))
                if comment_text:
                    try:
                        comment_result = create_comment(
                            client, cookie, status_id, comment_text
                        )
                        result_payload["comment_id"] = str(
                            comment_result.get("idstr")
                            or comment_result.get("id")
                            or ""
                        )
                    except WeiboApiError as comment_error:
                        result_payload["comment_error"] = str(comment_error)[:300]
                        if comment_error.expired:
                            mark_expired(session, account, moment)
                    except Exception as comment_error:  # noqa: BLE001
                        result_payload["comment_error"] = (
                            str(comment_error).strip() or "评论失败"
                        )[:300]
                elif comment_expected:
                    result_payload["comment_skipped"] = (
                        "资源库无可用网盘链接，已跳过评论"
                    )
                item.status = "succeeded"
                item.error = None
                item.result = json.dumps(result_payload, ensure_ascii=False)
        except TiebaPostError as error:
            item.status = "failed"
            item.error = str(error)[:500]
            if error.expired:
                try:
                    data = json.loads(item.input_text)
                    account = session.get(
                        TiebaAccount, int(data["tieba_account_id"])
                    )
                    if account is not None:
                        mark_tieba_expired(session, account, moment)
                except Exception:
                    pass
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
