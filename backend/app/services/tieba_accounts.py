from __future__ import annotations

from datetime import datetime, timezone

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.adapters.tieba_post import (
    TiebaPostError,
    fetch_profile,
    list_liked_forums,
    pick_forum_name,
)
from app.core.config import get_settings
from app.core.crypto import decrypt_cookie, encrypt_cookie
from app.models import TiebaAccount


class TiebaAccountServiceError(Exception):
    pass


def _aware(now: datetime) -> datetime:
    return now if now.tzinfo is not None else now.replace(tzinfo=timezone.utc)


def _decrypt(account: TiebaAccount) -> str:
    return decrypt_cookie(
        account.cookie_ciphertext, get_settings().cookie_fernet_key
    )


def list_accounts(session: Session, user_id: int) -> list[TiebaAccount]:
    return list(
        session.scalars(
            select(TiebaAccount)
            .where(TiebaAccount.user_id == user_id)
            .order_by(TiebaAccount.id)
        )
    )


def get_account(
    session: Session, user_id: int, account_id: int
) -> TiebaAccount | None:
    row = session.get(TiebaAccount, account_id)
    if row is None or row.user_id != user_id:
        return None
    return row


def get_primary_valid(session: Session, user_id: int) -> TiebaAccount | None:
    rows = list_accounts(session, user_id)
    for row in rows:
        if row.status == "valid":
            return row
    return None


def upsert_account(
    session: Session,
    client,
    user_id: int,
    cookie: str,
    now: datetime,
    *,
    account_id: int | None = None,
    profile: dict[str, str] | None = None,
) -> TiebaAccount:
    cleaned = (cookie or "").strip()
    if not cleaned:
        raise TiebaAccountServiceError("请重新扫码绑定")
    resolved = profile
    if resolved is None or not str(resolved.get("uid") or "").strip():
        try:
            resolved = fetch_profile(client, cleaned)
        except TiebaPostError as error:
            raise TiebaAccountServiceError(str(error)) from error
    profile = {
        "uid": str(resolved["uid"]).strip(),
        "screen_name": str(resolved.get("screen_name") or resolved["uid"]).strip(),
        "avatar_url": str(resolved.get("avatar_url") or "").strip(),
    }
    if not profile["uid"]:
        raise TiebaAccountServiceError("无法识别贴吧账号，请重新扫码")
    moment = _aware(now)
    cipher = encrypt_cookie(cleaned, get_settings().cookie_fernet_key)
    target: TiebaAccount | None = None
    if account_id is not None:
        target = get_account(session, user_id, account_id)
        if target is None:
            raise TiebaAccountServiceError("账号不存在")
        if str(target.tieba_uid) != str(profile["uid"]):
            raise TiebaAccountServiceError(
                "Cookie 对应账号与当前条目不一致，请新建绑定"
            )
    if target is None:
        existing = session.scalars(
            select(TiebaAccount).where(
                TiebaAccount.user_id == user_id,
                TiebaAccount.tieba_uid == profile["uid"],
            )
        ).first()
        target = existing
    if target is None:
        target = TiebaAccount(
            user_id=user_id,
            tieba_uid=profile["uid"],
            screen_name=profile["screen_name"],
            avatar_url=profile["avatar_url"] or None,
            cookie_ciphertext=cipher,
            status="valid",
            created_at=moment,
            updated_at=moment,
        )
        session.add(target)
    else:
        target.screen_name = profile["screen_name"]
        target.avatar_url = profile["avatar_url"] or None
        target.cookie_ciphertext = cipher
        target.status = "valid"
        target.updated_at = moment
    session.flush()
    return target


def check_account(
    session: Session, client, user_id: int, account_id: int, now: datetime
) -> TiebaAccount:
    account = get_account(session, user_id, account_id)
    if account is None:
        raise TiebaAccountServiceError("账号不存在")
    cookie = _decrypt(account)
    moment = _aware(now)
    try:
        profile = fetch_profile(client, cookie)
    except TiebaPostError as error:
        if error.expired:
            account.status = "expired"
            account.updated_at = moment
            session.flush()
        raise TiebaAccountServiceError(str(error)) from error
    account.screen_name = profile["screen_name"]
    account.avatar_url = profile["avatar_url"] or None
    account.status = "valid"
    account.updated_at = moment
    session.flush()
    return account


def delete_account(session: Session, user_id: int, account_id: int) -> None:
    account = get_account(session, user_id, account_id)
    if account is None:
        raise TiebaAccountServiceError("账号不存在")
    session.delete(account)
    session.flush()


def mark_expired(session: Session, account: TiebaAccount, now: datetime) -> None:
    account.status = "expired"
    account.updated_at = _aware(now)
    session.flush()


def list_account_forums(
    session: Session, client, user_id: int, account_id: int
) -> list[dict[str, str]]:
    account = get_account(session, user_id, account_id)
    if account is None:
        raise TiebaAccountServiceError("账号不存在")
    if account.status != "valid":
        raise TiebaAccountServiceError(
            f"贴吧「{account.screen_name or account.tieba_uid}」已失效，请重新扫码"
        )
    try:
        return list_liked_forums(client, _decrypt(account))
    except TiebaPostError as error:
        if error.expired:
            mark_expired(session, account, datetime.now(timezone.utc))
        raise TiebaAccountServiceError(str(error)) from error


def resolve_post_forum(
    session: Session,
    client,
    user_id: int,
    account: TiebaAccount,
    preferred: str | None = None,
) -> str:
    """Pick forum from the account's followed list (preferred or first)."""
    try:
        forums = list_liked_forums(client, _decrypt(account))
        return pick_forum_name(forums, preferred)
    except TiebaPostError as error:
        if error.expired:
            mark_expired(session, account, datetime.now(timezone.utc))
        raise TiebaAccountServiceError(str(error)) from error
