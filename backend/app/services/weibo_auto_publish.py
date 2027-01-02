from __future__ import annotations

import json
import logging
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

from sqlalchemy import select, update
from sqlalchemy.orm import Session

from app.crud.accounts import get_for_user
from app.models import (
    LibraryItem,
    User,
    WeiboAccount,
    WeiboAutoPublishConfig,
    WeiboAutoPublishDispatch,
)
from app.pans.baidu import DirEntry
from app.pans.errors import LoginRejected, PathNotFound, RateLimited
from app.services.library import clean_title_markers
from app.services.membership import can_use_paid_features
from app.services.tieba_accounts import (
    TiebaAccountServiceError,
    get_account as get_tieba_account,
    get_primary_valid,
    resolve_post_forum,
)
from app.services.weibo import WeiboServiceError, get_account as get_weibo_account
from app.services.weibo_manju import (
    _is_image_name,
    _open_pan_adapter,
    create_manju_post_job,
    get_image_source,
)

logger = logging.getLogger(__name__)

SHANGHAI = ZoneInfo("Asia/Shanghai")
DEFAULT_SCAN_INTERVAL_MINUTES = 30
MIN_SCAN_INTERVAL_MINUTES = 5
MAX_SCAN_INTERVAL_MINUTES = 1440
DEFAULT_POST_INTERVAL_MINUTES = 10
ACTIVE_DEDUP_STATUSES = ("pending", "running", "sent")


@dataclass
class ScanSummary:
    """Result counters for a single user's auto-publish scan."""

    scanned_today: int = 0
    enqueued: int = 0
    skipped_dedup: int = 0
    skipped_no_images: int = 0
    skipped_invalid: int = 0
    skipped_blacklisted: int = 0
    error: str | None = None


def _aware(value: datetime) -> datetime:
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)


def _prefix_sort_key(prefix: str) -> tuple[int, int, str]:
    cleaned = (prefix or "").strip()
    if cleaned.isdigit():
        return (0, int(cleaned), cleaned)
    return (1, 0, cleaned)


def shanghai_day_key(now: datetime) -> str:
    """Return YYYY-MM-DD in Asia/Shanghai timezone."""
    return _aware(now).astimezone(SHANGHAI).strftime("%Y-%m-%d")


def resolve_scan_day_key(
    now: datetime,
    last_scanned_at: datetime | None,
    scan_interval_minutes: int,
) -> str:
    """Resolve target day key; first scan right after midnight targets yesterday."""
    local_now = _aware(now).astimezone(SHANGHAI)
    today_key = local_now.strftime("%Y-%m-%d")
    window_minutes = min(
        max(int(scan_interval_minutes or DEFAULT_SCAN_INTERVAL_MINUTES), 60),
        120,
    )
    minutes_since_midnight = local_now.hour * 60 + local_now.minute
    if minutes_since_midnight < window_minutes and (
        last_scanned_at is None or shanghai_day_key(last_scanned_at) < today_key
    ):
        return (local_now - timedelta(days=1)).strftime("%Y-%m-%d")
    return today_key


def is_library_item_updated_on(item: LibraryItem, day_key: str) -> bool:
    """Check whether a library item was created or updated with a new episode on day_key."""
    if item.created_at is not None and shanghai_day_key(item.created_at) == day_key:
        return True
    if (
        item.previous_episode is not None
        and item.latest_episode is not None
        and item.previous_episode != item.latest_episode
        and item.updated_at is not None
        and shanghai_day_key(item.updated_at) == day_key
    ):
        return True
    return False


def find_today_updated_library_items(
    session: Session,
    user_id: int,
    now: datetime,
    *,
    day_key: str | None = None,
) -> list[LibraryItem]:
    """Find user's library items created or episode-updated on day_key in Shanghai time, sorted by prefix."""
    target_day = day_key or shanghai_day_key(now)
    rows = session.scalars(
        select(LibraryItem).where(LibraryItem.user_id == user_id)
    ).all()
    matched = [row for row in rows if is_library_item_updated_on(row, target_day)]
    return sorted(matched, key=lambda row: _prefix_sort_key(row.prefix))


def build_auto_publish_title(item: LibraryItem) -> str:
    """Build auto-publish post title from cleaned drama name, episode count, and finished flag."""
    title = clean_title_markers(item.name or "") or (item.prefix or "").strip()
    if item.latest_episode is not None and item.latest_episode > 0:
        suffix = f"更新至{item.latest_episode}集"
        if item.finished:
            suffix += "（已完结）"
        return f"{title}{suffix}"
    if item.finished:
        return f"{title}已完结全集"
    return title


def build_dedup_key(day_key: str, item: LibraryItem) -> str:
    """Build per-day deduplication key from day, episode, and finished state."""
    episode_part = str(item.latest_episode) if item.latest_episode is not None else "none"
    finished_part = "1" if item.finished else "0"
    return f"{day_key}:{episode_part}:{finished_part}"


def parse_account_ids(raw_json: str | None) -> list[int]:
    """Parse JSON list of positive integer account IDs while preserving order."""
    if not raw_json:
        return []
    try:
        parsed = json.loads(raw_json)
    except (TypeError, ValueError):
        return []
    if not isinstance(parsed, list):
        return []
    return _normalize_account_ids(parsed)


def parse_blacklist_prefixes(raw_json: str | None) -> list[str]:
    """Parse JSON list of blacklisted drama prefixes while preserving order."""
    if not raw_json:
        return []
    try:
        parsed = json.loads(raw_json)
    except (TypeError, ValueError):
        return []
    if not isinstance(parsed, list):
        return []
    return normalize_blacklist_prefixes(str(item) for item in parsed if item is not None)


def normalize_blacklist_prefixes(values) -> list[str]:
    prefixes: list[str] = []
    seen_keys: set[tuple[int, int | str]] = set()
    for raw in values:
        if isinstance(raw, bool):
            continue
        cleaned = str(raw or "").strip()
        if not cleaned or len(cleaned) > 16:
            continue
        key: tuple[int, int | str] = (
            (0, int(cleaned)) if cleaned.isdigit() else (1, cleaned)
        )
        if key in seen_keys:
            continue
        seen_keys.add(key)
        prefixes.append(cleaned)
    return prefixes


def _build_blacklist_sets(prefixes: list[str]) -> tuple[set[str], set[int]]:
    exact = {p for p in prefixes if p}
    nums = {int(p) for p in prefixes if p.isdigit()}
    return exact, nums


def _is_blacklisted(prefix: str, exact: set[str], nums: set[int]) -> bool:
    cleaned = (prefix or "").strip()
    if not cleaned:
        return False
    if cleaned in exact:
        return True
    return cleaned.isdigit() and int(cleaned) in nums


def _normalize_account_ids(values: list[int] | tuple[int, ...]) -> list[int]:
    ids: list[int] = []
    seen: set[int] = set()
    for raw in values:
        if isinstance(raw, bool):
            continue
        try:
            value = int(raw)
        except (TypeError, ValueError):
            continue
        if value > 0 and value not in seen:
            seen.add(value)
            ids.append(value)
    return ids


def get_or_create_config(
    session: Session, user_id: int, now: datetime
) -> WeiboAutoPublishConfig:
    """Fetch existing auto-publish config for user or create default row."""
    cfg = session.scalars(
        select(WeiboAutoPublishConfig).where(
            WeiboAutoPublishConfig.user_id == user_id
        )
    ).first()
    if cfg is not None:
        return cfg
    moment = _aware(now)
    cfg = WeiboAutoPublishConfig(
        user_id=user_id,
        enabled=False,
        account_mode="all",
        weibo_account_ids_json="[]",
        auto_comment=True,
        auto_tieba=False,
        tieba_account_id=None,
        tieba_forum="",
        scan_interval_minutes=DEFAULT_SCAN_INTERVAL_MINUTES,
        post_interval_minutes=DEFAULT_POST_INTERVAL_MINUTES,
        blacklist_prefixes_json="[]",
        created_at=moment,
        updated_at=moment,
    )
    session.add(cfg)
    session.flush()
    return cfg


def resolve_target_weibo_accounts(
    session: Session,
    user_id: int,
    account_mode: str,
    selected_ids: list[int],
) -> list[WeiboAccount]:
    """Resolve valid target Weibo accounts according to account_mode and selected_ids."""
    if account_mode == "all":
        return list(
            session.scalars(
                select(WeiboAccount)
                .where(
                    WeiboAccount.user_id == user_id,
                    WeiboAccount.status == "valid",
                )
                .order_by(WeiboAccount.id.asc())
            ).all()
        )
    if account_mode == "selected":
        accounts: list[WeiboAccount] = []
        for account_id in _normalize_account_ids(selected_ids):
            account = get_weibo_account(session, user_id, account_id)
            if account is not None and account.status == "valid":
                accounts.append(account)
        return accounts
    raise WeiboServiceError("账号模式无效")


def _resolve_valid_tieba_account(
    session: Session, user_id: int, tieba_account_id: int | None
):
    if tieba_account_id is not None:
        account = get_tieba_account(session, user_id, tieba_account_id)
        if account is None:
            raise WeiboServiceError("贴吧账号不存在")
        if account.status != "valid":
            raise WeiboServiceError(
                f"贴吧「{account.screen_name or account.tieba_uid}」已失效，请重新扫码"
            )
        return account
    account = get_primary_valid(session, user_id)
    if account is None:
        raise WeiboServiceError("请先绑定有效的贴吧发帖账号")
    return account


def update_config(
    session: Session,
    user_id: int,
    *,
    enabled: bool,
    account_mode: str,
    weibo_account_ids: list[int],
    auto_comment: bool,
    auto_tieba: bool,
    tieba_account_id: int | None = None,
    tieba_forum: str = "",
    scan_interval_minutes: int = DEFAULT_SCAN_INTERVAL_MINUTES,
    blacklist_prefixes: list[str] | tuple[str, ...] = (),
    now: datetime,
    client=None,
) -> WeiboAutoPublishConfig:
    """Validate and update a user's auto-publish configuration."""
    moment = _aware(now)
    mode = (account_mode or "").strip()
    if mode not in {"all", "selected"}:
        raise WeiboServiceError("账号模式无效")

    if (
        isinstance(scan_interval_minutes, bool)
        or not isinstance(scan_interval_minutes, int)
        or scan_interval_minutes < MIN_SCAN_INTERVAL_MINUTES
        or scan_interval_minutes > MAX_SCAN_INTERVAL_MINUTES
    ):
        raise WeiboServiceError(
            f"扫描间隔需在 {MIN_SCAN_INTERVAL_MINUTES} 到 {MAX_SCAN_INTERVAL_MINUTES} 分钟之间"
        )

    selected_ids = _normalize_account_ids(weibo_account_ids)
    cleaned_blacklist = normalize_blacklist_prefixes(blacklist_prefixes)
    bl_exact, bl_nums = _build_blacklist_sets(cleaned_blacklist)
    if mode == "selected":
        for account_id in selected_ids:
            if get_weibo_account(session, user_id, account_id) is None:
                raise WeiboServiceError("选择的微博账号不存在")

    resolved_forum = (tieba_forum or "").strip()
    if auto_tieba:
        tieba_account = _resolve_valid_tieba_account(
            session, user_id, tieba_account_id
        )
        if client is not None:
            try:
                resolved_forum = resolve_post_forum(
                    session, client, user_id, tieba_account, resolved_forum
                )
            except TiebaAccountServiceError as error:
                raise WeiboServiceError(str(error)) from error

    target_weibo = resolve_target_weibo_accounts(
        session, user_id, mode, selected_ids
    )
    if enabled:
        if not target_weibo and not auto_tieba:
            raise WeiboServiceError("请至少选择一个有效发布目标（微博或贴吧）")
        source = get_image_source(session, user_id)
        if source is None:
            raise WeiboServiceError("请先配置漫剧配图网盘目录")
        pan_account = get_for_user(session, user_id, source.account_id)
        if pan_account is None:
            raise WeiboServiceError("配图网盘账号不存在")
        if pan_account.status != "valid":
            raise WeiboServiceError("配图网盘登录已失效，请重新登录")

    cfg = get_or_create_config(session, user_id, moment)
    was_enabled = bool(cfg.enabled)

    if was_enabled and not enabled:
        pending_rows = session.scalars(
            select(WeiboAutoPublishDispatch).where(
                WeiboAutoPublishDispatch.user_id == user_id,
                WeiboAutoPublishDispatch.status == "pending",
            )
        ).all()
        for row in pending_rows:
            row.status = "cancelled"
            row.error = "用户关闭自动发布"
            row.updated_at = moment
    elif (not was_enabled) and enabled:
        cfg.last_scanned_at = None

    cfg.enabled = bool(enabled)
    cfg.account_mode = mode
    cfg.weibo_account_ids_json = json.dumps(selected_ids)
    cfg.auto_comment = bool(auto_comment)
    cfg.auto_tieba = bool(auto_tieba)
    cfg.tieba_account_id = tieba_account_id
    cfg.tieba_forum = resolved_forum
    cfg.scan_interval_minutes = scan_interval_minutes
    cfg.blacklist_prefixes_json = json.dumps(cleaned_blacklist, ensure_ascii=False)
    cfg.updated_at = moment

    if cfg.enabled and cleaned_blacklist:
        pending_rows = session.scalars(
            select(WeiboAutoPublishDispatch).where(
                WeiboAutoPublishDispatch.user_id == user_id,
                WeiboAutoPublishDispatch.status == "pending",
            )
        ).all()
        for row in pending_rows:
            if _is_blacklisted(row.prefix, bl_exact, bl_nums):
                row.status = "cancelled"
                row.error = "漫剧已加入黑名单"
                row.updated_at = moment

    session.flush()
    return cfg


def _has_valid_target(
    session: Session, user_id: int, cfg: WeiboAutoPublishConfig
) -> bool:
    selected_ids = parse_account_ids(cfg.weibo_account_ids_json)
    if resolve_target_weibo_accounts(
        session, user_id, cfg.account_mode, selected_ids
    ):
        return True
    if cfg.auto_tieba:
        if cfg.tieba_account_id is not None:
            tieba_account = get_tieba_account(
                session, user_id, cfg.tieba_account_id
            )
            return tieba_account is not None and tieba_account.status == "valid"
        return get_primary_valid(session, user_id) is not None
    return False


def _match_folder_entry(
    prefix: str,
    by_exact: dict[str, DirEntry],
    by_num: dict[int, DirEntry],
) -> DirEntry | None:
    cleaned = (prefix or "").strip()
    if not cleaned:
        return None
    folder = by_exact.get(cleaned)
    if folder is not None:
        return folder
    if cleaned.isdigit():
        return by_num.get(int(cleaned))
    return None


def _validate_scan_context(
    session: Session,
    client,
    user_id: int,
    cfg: WeiboAutoPublishConfig,
    moment: datetime,
    summary: ScanSummary,
) -> tuple[object, object, str, list[DirEntry]] | None:
    cfg.last_scanned_at = moment
    cfg.updated_at = moment
    session.flush()

    if not _has_valid_target(session, user_id, cfg):
        summary.error = "没有可用的微博或贴吧发布账号"
        return None

    source = get_image_source(session, user_id)
    if source is None:
        summary.error = "未配置漫剧配图网盘目录"
        return None
    pan_account = get_for_user(session, user_id, source.account_id)
    if pan_account is None:
        summary.error = "配图网盘账号不存在"
        return None
    if pan_account.status != "valid":
        summary.error = "配图网盘登录已失效，请重新登录"
        return None

    try:
        pan_adapter, pan_cookie = _open_pan_adapter(session, client, pan_account)
        root_children = pan_adapter.list_dir(pan_cookie, source.directory)
    except LoginRejected:
        pan_account.status = "expired"
        pan_account.updated_at = moment
        summary.error = "配图网盘登录已失效，请重新登录"
        return None
    except PathNotFound:
        summary.error = "配图根目录不存在"
        return None
    except RateLimited:
        summary.error = "网盘请求过于频繁，请稍后再试"
        return None
    except WeiboServiceError as error:
        summary.error = str(error)
        return None
    except Exception as error:
        summary.error = f"读取配图目录失败：{error}"
        return None

    return pan_account, pan_adapter, pan_cookie, root_children


def _index_root_folders(
    root_children: list[DirEntry],
) -> tuple[dict[str, DirEntry], dict[int, DirEntry]]:
    folder_by_exact: dict[str, DirEntry] = {}
    folder_by_num: dict[int, DirEntry] = {}
    for entry in root_children:
        if not entry.is_dir:
            continue
        name = (entry.name or "").strip()
        if not name:
            continue
        folder_by_exact.setdefault(name, entry)
        if name.isdigit():
            folder_by_num.setdefault(int(name), entry)
    return folder_by_exact, folder_by_num


def _collect_dispatch_candidates(
    session: Session,
    user_id: int,
    pan_account,
    pan_adapter,
    pan_cookie: str,
    items: list[LibraryItem],
    day_key: str,
    folder_by_exact: dict[str, DirEntry],
    folder_by_num: dict[int, DirEntry],
    blacklist_exact: set[str],
    blacklist_nums: set[int],
    moment: datetime,
    summary: ScanSummary,
) -> tuple[list[tuple[LibraryItem, str, str, str]], bool]:
    existing_pairs = set(
        session.execute(
            select(
                WeiboAutoPublishDispatch.library_item_id,
                WeiboAutoPublishDispatch.dedup_key,
            ).where(
                WeiboAutoPublishDispatch.user_id == user_id,
                WeiboAutoPublishDispatch.publish_date == day_key,
                WeiboAutoPublishDispatch.status.in_(ACTIVE_DEDUP_STATUSES),
            )
        ).all()
    )

    to_enqueue: list[tuple[LibraryItem, str, str, str]] = []
    for item in items:
        prefix = (item.prefix or "").strip()
        cleaned_name = clean_title_markers(item.name or "")
        if not prefix or not cleaned_name:
            summary.skipped_invalid += 1
            continue

        if _is_blacklisted(prefix, blacklist_exact, blacklist_nums):
            summary.skipped_blacklisted += 1
            continue

        dedup_key = build_dedup_key(day_key, item)
        if (item.id, dedup_key) in existing_pairs:
            summary.skipped_dedup += 1
            continue

        folder = _match_folder_entry(prefix, folder_by_exact, folder_by_num)
        if folder is None:
            summary.skipped_no_images += 1
            continue

        try:
            files = pan_adapter.list_dir(pan_cookie, folder.path)
        except PathNotFound:
            summary.skipped_no_images += 1
            continue
        except LoginRejected:
            pan_account.status = "expired"
            pan_account.updated_at = moment
            summary.error = "配图网盘登录已失效，请重新登录"
            return to_enqueue, True
        except RateLimited:
            summary.error = "网盘请求过于频繁，请稍后再试"
            break
        except Exception as error:
            summary.error = f"读取配图目录失败：{error}"
            break

        if not any((not f.is_dir) and _is_image_name(f.name) for f in files):
            summary.skipped_no_images += 1
            continue

        title = build_auto_publish_title(item)
        existing_pairs.add((item.id, dedup_key))
        to_enqueue.append((item, prefix, dedup_key, title))

    return to_enqueue, False


def _enqueue_staggered_dispatches(
    session: Session,
    user_id: int,
    cfg: WeiboAutoPublishConfig,
    day_key: str,
    moment: datetime,
    to_enqueue: list[tuple[LibraryItem, str, str, str]],
) -> int:
    post_gap = timedelta(
        minutes=max(
            1,
            int(cfg.post_interval_minutes or DEFAULT_POST_INTERVAL_MINUTES),
        )
    )
    tail_scheduled = session.scalar(
        select(WeiboAutoPublishDispatch.scheduled_at)
        .where(
            WeiboAutoPublishDispatch.user_id == user_id,
            WeiboAutoPublishDispatch.status == "pending",
        )
        .order_by(WeiboAutoPublishDispatch.scheduled_at.desc())
        .limit(1)
    )
    first_slot = (
        max(moment, _aware(tail_scheduled) + post_gap)
        if tail_scheduled is not None
        else moment
    )

    for index, (item, prefix, dedup_key, title) in enumerate(to_enqueue):
        session.add(
            WeiboAutoPublishDispatch(
                user_id=user_id,
                library_item_id=item.id,
                prefix=prefix,
                publish_date=day_key,
                dedup_key=dedup_key,
                title_snapshot=title,
                status="pending",
                scheduled_at=first_slot + post_gap * index,
                created_at=moment,
                updated_at=moment,
            )
        )
    session.flush()
    return len(to_enqueue)


def scan_user_auto_publish(
    session: Session,
    client,
    user_id: int,
    now: datetime,
    *,
    force: bool = False,
) -> ScanSummary:
    """Scan today's library updates for user and enqueue staggered dispatches."""
    moment = _aware(now)
    summary = ScanSummary()

    cfg_stmt = select(WeiboAutoPublishConfig).where(
        WeiboAutoPublishConfig.user_id == user_id
    )
    if not force:
        cfg_stmt = cfg_stmt.with_for_update(skip_locked=True)
    cfg = session.scalars(cfg_stmt).first()
    if not force:
        if cfg is None or not cfg.enabled:
            return summary
        if cfg.last_scanned_at is not None:
            interval = timedelta(
                minutes=max(
                    1,
                    int(
                        cfg.scan_interval_minutes
                        or DEFAULT_SCAN_INTERVAL_MINUTES
                    ),
                )
            )
            if moment - _aware(cfg.last_scanned_at) < interval:
                return summary

    user = session.get(User, user_id)
    if user is None or not can_use_paid_features(user, moment):
        summary.error = "会员已过期或无权限"
        return summary

    if cfg is None:
        cfg = get_or_create_config(session, user_id, moment)

    prev_scanned_at = cfg.last_scanned_at
    day_key = resolve_scan_day_key(
        moment,
        prev_scanned_at,
        int(cfg.scan_interval_minutes or DEFAULT_SCAN_INTERVAL_MINUTES),
    )

    context = _validate_scan_context(
        session, client, user_id, cfg, moment, summary
    )
    if context is None:
        return summary
    pan_account, pan_adapter, pan_cookie, root_children = context

    items = find_today_updated_library_items(
        session, user_id, moment, day_key=day_key
    )
    summary.scanned_today = len(items)
    if not items:
        return summary

    blacklist_prefixes = parse_blacklist_prefixes(cfg.blacklist_prefixes_json)
    blacklist_exact, blacklist_nums = _build_blacklist_sets(blacklist_prefixes)
    folder_by_exact, folder_by_num = _index_root_folders(root_children)
    to_enqueue, aborted_auth = _collect_dispatch_candidates(
        session,
        user_id,
        pan_account,
        pan_adapter,
        pan_cookie,
        items,
        day_key,
        folder_by_exact,
        folder_by_num,
        blacklist_exact,
        blacklist_nums,
        moment,
        summary,
    )
    if aborted_auth or not to_enqueue:
        return summary

    summary.enqueued = _enqueue_staggered_dispatches(
        session, user_id, cfg, day_key, moment, to_enqueue
    )
    return summary


def enqueue_auto_publish_scans(
    session: Session, client, now: datetime
) -> int:
    """Scan all enabled users' libraries and return total newly enqueued dispatches."""
    user_ids = list(
        session.scalars(
            select(WeiboAutoPublishConfig.user_id)
            .where(WeiboAutoPublishConfig.enabled.is_(True))
            .order_by(WeiboAutoPublishConfig.id.asc())
        ).all()
    )
    total_enqueued = 0
    for uid in user_ids:
        try:
            with session.begin_nested():
                summary = scan_user_auto_publish(session, client, uid, now)
            total_enqueued += summary.enqueued
            if summary.error:
                logger.warning(
                    "weibo_auto_publish scan warning user_id=%s error=%s",
                    uid,
                    summary.error,
                )
        except Exception:
            logger.exception("weibo_auto_publish scan failed user_id=%s", uid)
    return total_enqueued


def list_dispatches(
    session: Session, user_id: int, limit: int = 200
) -> list[WeiboAutoPublishDispatch]:
    """Return auto-publish dispatch records for a user ordered newest first."""
    return list(
        session.scalars(
            select(WeiboAutoPublishDispatch)
            .where(WeiboAutoPublishDispatch.user_id == user_id)
            .order_by(
                WeiboAutoPublishDispatch.scheduled_at.desc(),
                WeiboAutoPublishDispatch.id.desc(),
            )
            .limit(limit)
        ).all()
    )


def cancel_dispatch(
    session: Session, user_id: int, dispatch_id: int, now: datetime
) -> WeiboAutoPublishDispatch:
    """Cancel a user's pending auto-publish dispatch record."""
    moment = _aware(now)
    row = session.get(WeiboAutoPublishDispatch, dispatch_id)
    if row is None or row.user_id != user_id:
        raise WeiboServiceError("调度记录不存在")
    if row.status != "pending":
        raise WeiboServiceError("仅待发送状态的记录可取消")
    row.status = "cancelled"
    row.error = "用户手动取消"
    row.updated_at = moment
    session.flush()
    return row


def reclaim_stale_auto_publish(session: Session, now: datetime) -> None:
    """Mark running auto-publish dispatches older than 15 minutes as failed."""
    moment = _aware(now)
    cutoff = moment - timedelta(minutes=15)
    rows = session.scalars(
        select(WeiboAutoPublishDispatch).where(
            WeiboAutoPublishDispatch.status == "running"
        )
    ).all()
    for row in rows:
        if _aware(row.updated_at) < cutoff:
            row.status = "failed"
            row.error = "worker 异常中断"
            row.updated_at = moment


def _claim_due_dispatch(
    session: Session, moment: datetime
) -> WeiboAutoPublishDispatch | None:
    """Atomically claim one due pending dispatch so concurrent workers cannot double-dispatch."""
    while True:
        candidate_id = session.scalar(
            select(WeiboAutoPublishDispatch.id)
            .where(
                WeiboAutoPublishDispatch.status == "pending",
                WeiboAutoPublishDispatch.scheduled_at <= moment,
            )
            .order_by(
                WeiboAutoPublishDispatch.scheduled_at.asc(),
                WeiboAutoPublishDispatch.id.asc(),
            )
            .limit(1)
            .with_for_update(skip_locked=True)
        )
        if candidate_id is None:
            return None
        claimed = session.execute(
            update(WeiboAutoPublishDispatch)
            .where(
                WeiboAutoPublishDispatch.id == candidate_id,
                WeiboAutoPublishDispatch.status == "pending",
            )
            .values(status="running", updated_at=moment)
        )
        if claimed.rowcount == 1:
            session.commit()
            return session.get(WeiboAutoPublishDispatch, candidate_id)
        session.rollback()


def dispatch_due_auto_publish(session: Session, client, now: datetime) -> bool:
    """Pick one due pending auto-publish dispatch, create its post job, and record outcome."""
    moment = _aware(now)
    row = _claim_due_dispatch(session, moment)
    if row is None:
        return False

    dispatch_id = row.id
    user_id = row.user_id

    try:
        config = session.scalars(
            select(WeiboAutoPublishConfig).where(
                WeiboAutoPublishConfig.user_id == user_id
            )
        ).first()
        user = session.get(User, user_id)
        if (
            config is None
            or not config.enabled
            or user is None
            or not can_use_paid_features(user, moment)
        ):
            row.status = "cancelled"
            row.error = "自动发布已关闭或权限不可用"
            row.updated_at = moment
            session.commit()
            return False

        blacklist_prefixes = parse_blacklist_prefixes(
            config.blacklist_prefixes_json
        )
        bl_exact, bl_nums = _build_blacklist_sets(blacklist_prefixes)
        if _is_blacklisted(row.prefix, bl_exact, bl_nums):
            row.status = "cancelled"
            row.error = "漫剧在黑名单中"
            row.updated_at = moment
            session.commit()
            return False

        valid_weibo = resolve_target_weibo_accounts(
            session,
            user_id,
            config.account_mode,
            parse_account_ids(config.weibo_account_ids_json),
        )
        weibo_ids = [acc.id for acc in valid_weibo]
        if not weibo_ids and not config.auto_tieba:
            row.status = "failed"
            row.error = "无可用微博账号"
            row.updated_at = moment
            session.commit()
            return False

        job = create_manju_post_job(
            session,
            client,
            user_id,
            title=row.title_snapshot,
            code=row.prefix,
            account_ids=weibo_ids,
            weibo_texts=None,
            now=moment,
            auto_comment=bool(config.auto_comment),
            auto_tieba=bool(config.auto_tieba),
            tieba_forum=config.tieba_forum or None,
            tieba_account_id=config.tieba_account_id,
        )
        row.job_id = job.id
        row.status = "sent"
        row.error = None
        row.updated_at = moment
        session.commit()
        return True
    except Exception as error:
        session.rollback()
        try:
            failed_row = session.get(WeiboAutoPublishDispatch, dispatch_id)
            if failed_row is not None:
                failed_row.status = "failed"
                failed_row.error = (str(error).strip() or "自动派发失败")[:500]
                failed_row.updated_at = moment
                session.commit()
        except Exception:
            session.rollback()
            logger.exception(
                "weibo_auto_publish dispatch cleanup failed dispatch_id=%s",
                dispatch_id,
            )
        logger.exception(
            "weibo_auto_publish dispatch failed dispatch_id=%s", dispatch_id
        )
        return False
