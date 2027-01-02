from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.database import Base
from app.models import (
    LibraryItem,
    User,
    WeiboAutoPublishConfig,
    WeiboAutoPublishDispatch,
)
from app.pans.baidu import DirEntry
from app.services.weibo import WeiboServiceError
from tests.test_weibo_manju import (
    add_pan_account,
    add_weibo_account,
    install_fake_pan,
    register,
    seed_image_source,
)


def test_auto_publish_models_exist():
    now = datetime(2026, 12, 30, 1, 0, tzinfo=timezone.utc)
    cfg = WeiboAutoPublishConfig(
        user_id=1,
        enabled=True,
        account_mode="all",
        weibo_account_ids_json="[]",
        auto_comment=True,
        auto_tieba=False,
        tieba_account_id=None,
        tieba_forum="",
        scan_interval_minutes=30,
        post_interval_minutes=10,
        created_at=now,
        updated_at=now,
    )
    dispatch = WeiboAutoPublishDispatch(
        user_id=1,
        library_item_id=10,
        prefix="009",
        publish_date="2026-12-30",
        dedup_key="2026-12-30:90:0",
        title_snapshot="朝朝入梦更新至90集",
        status="pending",
        scheduled_at=now,
        created_at=now,
        updated_at=now,
    )
    assert cfg.enabled is True
    assert dispatch.dedup_key == "2026-12-30:90:0"


def test_auto_publish_models_round_trip():
    engine = create_engine("sqlite+pysqlite:///:memory:")
    Base.metadata.create_all(engine)
    now = datetime(2026, 12, 30, 1, 0, tzinfo=timezone.utc)

    with Session(engine) as session:
        user = User(
            email="user@example.com", password_hash="hash", role="user", plan="free"
        )
        session.add(user)
        session.commit()

        cfg = WeiboAutoPublishConfig(user_id=user.id)
        session.add(cfg)
        session.commit()

        saved_cfg = (
            session.query(WeiboAutoPublishConfig).filter_by(user_id=user.id).one()
        )
        assert saved_cfg.enabled is False
        assert saved_cfg.account_mode == "all"
        assert saved_cfg.weibo_account_ids_json == "[]"
        assert saved_cfg.auto_comment is True
        assert saved_cfg.auto_tieba is False
        assert saved_cfg.tieba_account_id is None
        assert saved_cfg.tieba_forum == ""
        assert saved_cfg.scan_interval_minutes == 30
        assert saved_cfg.post_interval_minutes == 10
        assert saved_cfg.created_at is not None
        assert saved_cfg.updated_at is not None

        dispatch = WeiboAutoPublishDispatch(
            user_id=user.id,
            prefix="009",
            publish_date="2026-12-30",
            dedup_key="2026-12-30:90:0",
            scheduled_at=now,
        )
        session.add(dispatch)
        session.commit()

        saved_dispatch = (
            session.query(WeiboAutoPublishDispatch).filter_by(user_id=user.id).one()
        )
        assert saved_dispatch.status == "pending"
        assert saved_dispatch.title_snapshot == ""
        assert saved_dispatch.library_item_id is None
        assert saved_dispatch.job_id is None
        assert saved_dispatch.created_at is not None
        assert saved_dispatch.updated_at is not None

        session.add(WeiboAutoPublishConfig(user_id=user.id))
        with pytest.raises(IntegrityError):
            session.commit()
        session.rollback()


def _utc(dt: datetime) -> datetime:
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def test_today_filter_and_title_formatting(client):
    from app.services.weibo_auto_publish import (
        build_auto_publish_title,
        build_dedup_key,
        find_today_updated_library_items,
    )

    user_id = register(client, email="auto-filter@example.com")
    shanghai = ZoneInfo("Asia/Shanghai")
    now = datetime(2026, 12, 30, 9, 0, tzinfo=shanghai)
    yesterday_utc = datetime(2026, 12, 29, 23, 59, 59, tzinfo=shanghai).astimezone(
        timezone.utc
    )
    today_early_utc = datetime(2026, 12, 30, 0, 0, 1, tzinfo=shanghai).astimezone(
        timezone.utc
    )
    now_utc = now.astimezone(timezone.utc)

    with client.app.state.session_factory() as session:
        item_010 = LibraryItem(
            user_id=user_id,
            prefix="010",
            name="朝云潜行#60#完结",
            finished=True,
            latest_episode=60,
            previous_episode=59,
            created_at=yesterday_utc,
            updated_at=today_early_utc,
        )
        item_002 = LibraryItem(
            user_id=user_id,
            prefix="002",
            name="朝朝入梦#90",
            finished=False,
            latest_episode=90,
            previous_episode=None,
            created_at=now_utc,
            updated_at=now_utc,
        )
        item_003 = LibraryItem(
            user_id=user_id,
            prefix="003",
            name="旧剧无更新",
            finished=False,
            latest_episode=10,
            previous_episode=10,
            created_at=yesterday_utc,
            updated_at=now_utc,
        )
        item_004 = LibraryItem(
            user_id=user_id,
            prefix="004",
            name="昨日剧",
            finished=False,
            latest_episode=5,
            previous_episode=4,
            created_at=yesterday_utc,
            updated_at=yesterday_utc,
        )
        item_005 = LibraryItem(
            user_id=user_id,
            prefix="005",
            name="剧名#完结",
            finished=True,
            latest_episode=None,
            previous_episode=None,
            created_at=now_utc,
            updated_at=now_utc,
        )
        item_006 = LibraryItem(
            user_id=user_id,
            prefix="006",
            name="剧名",
            finished=False,
            latest_episode=None,
            previous_episode=None,
            created_at=now_utc,
            updated_at=now_utc,
        )
        item_008 = LibraryItem(
            user_id=user_id,
            prefix="008",
            name="昨日剧仅改链接",
            finished=False,
            latest_episode=10,
            previous_episode=None,
            created_at=yesterday_utc,
            updated_at=now_utc,
        )
        session.add_all(
            [item_010, item_002, item_003, item_004, item_005, item_006, item_008]
        )
        session.commit()

        rows = find_today_updated_library_items(session, user_id, now)
        assert [row.prefix for row in rows] == ["002", "005", "006", "010"]

        assert build_auto_publish_title(item_002) == "朝朝入梦更新至90集"
        assert build_auto_publish_title(item_010) == "朝云潜行更新至60集（已完结）"
        assert build_auto_publish_title(item_005) == "剧名已完结全集"
        assert build_auto_publish_title(item_006) == "剧名"

        assert build_dedup_key("2026-12-30", item_002) == "2026-12-30:90:0"
        assert build_dedup_key("2026-12-30", item_010) == "2026-12-30:60:1"
        assert build_dedup_key("2026-12-30", item_005) == "2026-12-30:none:1"
        assert build_dedup_key("2026-12-30", item_006) == "2026-12-30:none:0"
        item_zero = LibraryItem(
            user_id=user_id,
            prefix="007",
            name="零集剧",
            finished=False,
            latest_episode=0,
        )
        assert build_dedup_key("2026-12-30", item_zero) == "2026-12-30:0:0"


def test_scan_stagger_ten_minutes_and_skip_missing_images(client, monkeypatch):
    from app.services.weibo_auto_publish import (
        enqueue_auto_publish_scans,
        scan_user_auto_publish,
        update_config,
    )

    user_id = register(client, email="auto-stagger@example.com", plan="paid")
    shanghai = ZoneInfo("Asia/Shanghai")
    nine_am = datetime(2026, 12, 30, 9, 0, tzinfo=shanghai)
    nine_am_utc = nine_am.astimezone(timezone.utc)

    tree: dict[str, list[DirEntry]] = {
        "/漫剧图": [
            DirEntry(name=f"{i:03d}", path=f"/漫剧图/{i:03d}", is_dir=True)
            for i in range(1, 11)
        ]
    }
    for i in range(1, 11):
        code = f"{i:03d}"
        tree[f"/漫剧图/{code}"] = [
            DirEntry(name="1.jpg", path=f"/漫剧图/{code}/1.jpg", is_dir=False)
        ]
    adapter = install_fake_pan(monkeypatch, tree, {})

    with client.app.state.session_factory() as session:
        add_weibo_account(session, user_id, "wb1", "微博一")
        pan_id = add_pan_account(session, user_id, "baidu")
        seed_image_source(session, user_id, pan_id, "/漫剧图")

        update_config(
            session,
            user_id,
            enabled=True,
            account_mode="all",
            weibo_account_ids=[],
            auto_comment=True,
            auto_tieba=False,
            now=nine_am,
        )

        items: list[LibraryItem] = []
        for i in range(1, 12):
            code = f"{i:03d}"
            item = LibraryItem(
                user_id=user_id,
                prefix=code,
                name=f"漫剧{code}",
                finished=False,
                latest_episode=11 if i == 1 else i,
                previous_episode=10 if i == 1 else None,
                created_at=nine_am_utc,
                updated_at=nine_am_utc,
            )
            items.append(item)
        session.add_all(items)
        session.commit()

        summary = scan_user_auto_publish(session, None, user_id, nine_am)
        session.commit()
        assert summary.scanned_today == 11
        assert summary.enqueued == 10
        assert summary.skipped_no_images == 1
        assert summary.error is None

        dispatches = list(
            session.scalars(
                select(WeiboAutoPublishDispatch)
                .where(WeiboAutoPublishDispatch.user_id == user_id)
                .order_by(WeiboAutoPublishDispatch.scheduled_at.asc())
            ).all()
        )
        assert [row.prefix for row in dispatches] == [f"{i:03d}" for i in range(1, 11)]
        assert [
            _utc(row.scheduled_at) for row in dispatches
        ] == [nine_am_utc + timedelta(minutes=10 * i) for i in range(10)]

        # < 30 minutes: skipped by scan interval
        nine_fifteen = nine_am + timedelta(minutes=15)
        assert enqueue_auto_publish_scans(session, None, nine_fifteen) == 0

        # >= 30 minutes: 011 gets images, 001 updates to ep 12, 012 is newly added
        nine_thirty = nine_am + timedelta(minutes=30)
        ten_am_utc = nine_thirty.astimezone(timezone.utc)

        adapter.tree["/漫剧图"].extend(
            [
                DirEntry(name="011", path="/漫剧图/011", is_dir=True),
                DirEntry(name="012", path="/漫剧图/012", is_dir=True),
            ]
        )
        adapter.tree["/漫剧图/011"] = [
            DirEntry(name="1.jpg", path="/漫剧图/011/1.jpg", is_dir=False)
        ]
        adapter.tree["/漫剧图/012"] = [
            DirEntry(name="1.jpg", path="/漫剧图/012/1.jpg", is_dir=False)
        ]

        item_001 = session.scalars(
            select(LibraryItem).where(
                LibraryItem.user_id == user_id, LibraryItem.prefix == "001"
            )
        ).one()
        item_001.previous_episode = 11
        item_001.latest_episode = 12
        item_001.updated_at = ten_am_utc

        session.add(
            LibraryItem(
                user_id=user_id,
                prefix="012",
                name="漫剧012",
                finished=False,
                latest_episode=1,
                previous_episode=None,
                created_at=ten_am_utc,
                updated_at=ten_am_utc,
            )
        )
        session.commit()

        assert enqueue_auto_publish_scans(session, None, nine_thirty) == 3
        session.commit()

        all_dispatches = list(
            session.scalars(
                select(WeiboAutoPublishDispatch)
                .where(WeiboAutoPublishDispatch.user_id == user_id)
                .order_by(WeiboAutoPublishDispatch.scheduled_at.asc())
            ).all()
        )
        assert len(all_dispatches) == 13
        tail = all_dispatches[10:]
        assert [row.prefix for row in tail] == ["001", "011", "012"]
        assert [
            _utc(row.scheduled_at) for row in tail
        ] == [nine_am_utc + timedelta(minutes=100 + 10 * i) for i in range(3)]

        # 002..010 (and 001 ep12, 011, 012) are deduped on forced rescan
        rescan = scan_user_auto_publish(session, None, user_id, nine_thirty, force=True)
        assert rescan.enqueued == 0
        assert rescan.skipped_dedup == 12


def test_update_config_validation_transitions_and_scan_errors(client, monkeypatch):
    from app.services.weibo_auto_publish import (
        parse_account_ids,
        scan_user_auto_publish,
        update_config,
    )
    from tests.test_weibo_manju import add_tieba_account

    user_id = register(client, email="auto-cfg@example.com", plan="paid")
    shanghai = ZoneInfo("Asia/Shanghai")
    nine_am = datetime(2026, 12, 30, 9, 0, tzinfo=shanghai)

    with client.app.state.session_factory() as session:
        # Invalid account_mode
        with pytest.raises(WeiboServiceError):
            update_config(
                session,
                user_id,
                enabled=False,
                account_mode="invalid",
                weibo_account_ids=[],
                auto_comment=True,
                auto_tieba=False,
                now=nine_am,
            )

        # Enabled without image source / targets fails
        with pytest.raises(WeiboServiceError):
            update_config(
                session,
                user_id,
                enabled=True,
                account_mode="all",
                weibo_account_ids=[],
                auto_comment=True,
                auto_tieba=False,
                now=nine_am,
            )

        wb_id = add_weibo_account(session, user_id, "wb-cfg", "微博配置")
        tb_id = add_tieba_account(session, user_id, "tb-cfg", "贴吧配置")

        # Selected missing account fails
        with pytest.raises(WeiboServiceError):
            update_config(
                session,
                user_id,
                enabled=True,
                account_mode="selected",
                weibo_account_ids=[99999],
                auto_comment=True,
                auto_tieba=False,
                now=nine_am,
            )

        # Still fails when image source is missing
        with pytest.raises(WeiboServiceError):
            update_config(
                session,
                user_id,
                enabled=True,
                account_mode="selected",
                weibo_account_ids=[wb_id],
                auto_comment=True,
                auto_tieba=True,
                tieba_account_id=tb_id,
                tieba_forum="漫剧吧",
                now=nine_am,
            )

        pan_id = add_pan_account(session, user_id, "baidu")
        seed_image_source(session, user_id, pan_id, "/漫剧图")

        cfg = update_config(
            session,
            user_id,
            enabled=True,
            account_mode="selected",
            weibo_account_ids=[wb_id, wb_id],
            auto_comment=True,
            auto_tieba=True,
            tieba_account_id=tb_id,
            tieba_forum="漫剧吧",
            now=nine_am,
        )
        assert cfg.enabled is True
        assert parse_account_ids(cfg.weibo_account_ids_json) == [wb_id]
        assert cfg.tieba_forum == "漫剧吧"
        assert cfg.last_scanned_at is None

        # Simulate a scan timestamp and a pending dispatch
        cfg.last_scanned_at = nine_am.astimezone(timezone.utc)
        pending = WeiboAutoPublishDispatch(
            user_id=user_id,
            prefix="001",
            publish_date="2026-12-30",
            dedup_key="2026-12-30:1:0",
            title_snapshot="测试",
            status="pending",
            scheduled_at=nine_am.astimezone(timezone.utc),
        )
        session.add(pending)
        session.commit()

        # Disable: cancels pending dispatches
        cfg = update_config(
            session,
            user_id,
            enabled=False,
            account_mode="selected",
            weibo_account_ids=[wb_id],
            auto_comment=True,
            auto_tieba=False,
            now=nine_am + timedelta(minutes=5),
        )
        session.commit()
        session.refresh(pending)
        assert cfg.enabled is False
        assert pending.status == "cancelled"
        assert pending.error == "用户关闭自动发布"

        # Re-enable: resets last_scanned_at
        cfg = update_config(
            session,
            user_id,
            enabled=True,
            account_mode="all",
            weibo_account_ids=[],
            auto_comment=True,
            auto_tieba=False,
            now=nine_am + timedelta(minutes=10),
        )
        session.commit()
        assert cfg.last_scanned_at is None

        # Pan list_dir failure sets summary.error and returns cleanly
        class FailingAdapter:
            def prepare(self, cookie: str) -> str:
                return cookie

            def list_dir(self, cookie: str, directory: str):
                raise RuntimeError("pan timeout")

        monkeypatch.setattr(
            "app.services.weibo_manju.adapter_for",
            lambda provider, http_client: FailingAdapter(),
        )
        err_summary = scan_user_auto_publish(
            session, None, user_id, nine_am + timedelta(minutes=15)
        )
        assert err_summary.error is not None
        assert "pan timeout" in err_summary.error


def test_tail_scheduling_sent_vs_pending(client, monkeypatch):
    from app.services.weibo_auto_publish import (
        scan_user_auto_publish,
        update_config,
    )

    user_id = register(client, email="auto-tail@example.com", plan="paid")
    shanghai = ZoneInfo("Asia/Shanghai")
    nine_twenty = datetime(2026, 12, 30, 9, 20, tzinfo=shanghai)
    nine_thirty = datetime(2026, 12, 30, 9, 30, tzinfo=shanghai)
    ten_am = datetime(2026, 12, 30, 10, 0, tzinfo=shanghai)
    ten_fifteen = datetime(2026, 12, 30, 10, 15, tzinfo=shanghai)

    tree = {
        "/漫剧图": [
            DirEntry(name="001", path="/漫剧图/001", is_dir=True),
            DirEntry(name="002", path="/漫剧图/002", is_dir=True),
        ],
        "/漫剧图/001": [
            DirEntry(name="1.jpg", path="/漫剧图/001/1.jpg", is_dir=False)
        ],
        "/漫剧图/002": [
            DirEntry(name="1.jpg", path="/漫剧图/002/1.jpg", is_dir=False)
        ],
    }
    install_fake_pan(monkeypatch, tree, {})

    with client.app.state.session_factory() as session:
        add_weibo_account(session, user_id, "wb-tail", "微博尾巴")
        pan_id = add_pan_account(session, user_id, "baidu")
        seed_image_source(session, user_id, pan_id, "/漫剧图")
        update_config(
            session,
            user_id,
            enabled=True,
            account_mode="all",
            weibo_account_ids=[],
            auto_comment=True,
            auto_tieba=False,
            now=nine_twenty,
        )

        # Previous dispatch is already "sent" (even with scheduled_at after nine_twenty)
        session.add(
            WeiboAutoPublishDispatch(
                user_id=user_id,
                prefix="099",
                publish_date="2026-12-30",
                dedup_key="2026-12-30:1:0",
                title_snapshot="已发送剧",
                status="sent",
                scheduled_at=nine_thirty.astimezone(timezone.utc),
            )
        )
        session.add(
            LibraryItem(
                user_id=user_id,
                prefix="001",
                name="新剧一",
                finished=False,
                latest_episode=1,
                created_at=nine_twenty.astimezone(timezone.utc),
                updated_at=nine_twenty.astimezone(timezone.utc),
            )
        )
        session.commit()

        # Only "pending" counts as tail -> starts right at nine_twenty
        summary_one = scan_user_auto_publish(session, None, user_id, nine_twenty)
        session.commit()
        assert summary_one.enqueued == 1
        d1 = session.scalars(
            select(WeiboAutoPublishDispatch).where(
                WeiboAutoPublishDispatch.user_id == user_id,
                WeiboAutoPublishDispatch.prefix == "001",
            )
        ).one()
        assert _utc(d1.scheduled_at) == nine_twenty.astimezone(timezone.utc)

        # Add a "pending" tail at 10:15, then scan 002 at 10:00 -> scheduled at 10:25
        session.add(
            WeiboAutoPublishDispatch(
                user_id=user_id,
                prefix="098",
                publish_date="2026-12-30",
                dedup_key="2026-12-30:1:0",
                title_snapshot="排队中剧",
                status="pending",
                scheduled_at=ten_fifteen.astimezone(timezone.utc),
            )
        )
        session.add(
            LibraryItem(
                user_id=user_id,
                prefix="002",
                name="新剧二",
                finished=False,
                latest_episode=2,
                created_at=ten_am.astimezone(timezone.utc),
                updated_at=ten_am.astimezone(timezone.utc),
            )
        )
        session.commit()

        summary_two = scan_user_auto_publish(
            session, None, user_id, ten_am, force=True
        )
        session.commit()
        assert summary_two.enqueued == 1
        d2 = session.scalars(
            select(WeiboAutoPublishDispatch).where(
                WeiboAutoPublishDispatch.user_id == user_id,
                WeiboAutoPublishDispatch.prefix == "002",
            )
        ).one()
        assert _utc(d2.scheduled_at) == (
            ten_fifteen + timedelta(minutes=10)
        ).astimezone(timezone.utc)


def test_scan_non_image_folder_and_membership_rejection(client, monkeypatch):
    from app.services.weibo_auto_publish import (
        scan_user_auto_publish,
        update_config,
    )

    shanghai = ZoneInfo("Asia/Shanghai")
    nine_am = datetime(2026, 12, 30, 9, 0, tzinfo=shanghai)

    # 1. Free / expired user is rejected cleanly
    free_uid = register(client, email="auto-free@example.com", plan="free")
    with client.app.state.session_factory() as session:
        free_summary = scan_user_auto_publish(
            session, None, free_uid, nine_am, force=True
        )
        assert free_summary.enqueued == 0
        assert free_summary.error is not None

    # 2. Folder containing only non-image files is skipped as skipped_no_images
    paid_uid = register(client, email="auto-nonimg@example.com", plan="paid")
    tree = {
        "/漫剧图": [DirEntry(name="001", path="/漫剧图/001", is_dir=True)],
        "/漫剧图/001": [
            DirEntry(name="readme.txt", path="/漫剧图/001/readme.txt", is_dir=False)
        ],
    }
    install_fake_pan(monkeypatch, tree, {})

    with client.app.state.session_factory() as session:
        add_weibo_account(session, paid_uid, "wb-nonimg", "微博无图")
        pan_id = add_pan_account(session, paid_uid, "baidu")
        seed_image_source(session, paid_uid, pan_id, "/漫剧图")
        update_config(
            session,
            paid_uid,
            enabled=True,
            account_mode="all",
            weibo_account_ids=[],
            auto_comment=True,
            auto_tieba=False,
            now=nine_am,
        )
        session.add(
            LibraryItem(
                user_id=paid_uid,
                prefix="001",
                name="只有文本",
                finished=False,
                latest_episode=1,
                created_at=nine_am.astimezone(timezone.utc),
                updated_at=nine_am.astimezone(timezone.utc),
            )
        )
        session.commit()

        summary = scan_user_auto_publish(session, None, paid_uid, nine_am)
        assert summary.scanned_today == 1
        assert summary.skipped_no_images == 1
        assert summary.enqueued == 0
        assert (
            session.scalars(
                select(WeiboAutoPublishDispatch).where(
                    WeiboAutoPublishDispatch.user_id == paid_uid
                )
            ).all()
            == []
        )


def test_update_config_tieba_account_validation(client):
    from app.models import TiebaAccount
    from app.services.weibo_auto_publish import update_config
    from tests.test_weibo_manju import add_tieba_account

    user_id = register(client, email="auto-tb-val@example.com", plan="paid")
    shanghai = ZoneInfo("Asia/Shanghai")
    nine_am = datetime(2026, 12, 30, 9, 0, tzinfo=shanghai)

    with client.app.state.session_factory() as session:
        pan_id = add_pan_account(session, user_id, "baidu")
        seed_image_source(session, user_id, pan_id, "/漫剧图")

        # auto_tieba=True with no bound Tieba account
        with pytest.raises(WeiboServiceError):
            update_config(
                session,
                user_id,
                enabled=True,
                account_mode="all",
                weibo_account_ids=[],
                auto_comment=True,
                auto_tieba=True,
                tieba_account_id=None,
                now=nine_am,
            )

        # auto_tieba=True with missing tieba_account_id
        with pytest.raises(WeiboServiceError):
            update_config(
                session,
                user_id,
                enabled=True,
                account_mode="all",
                weibo_account_ids=[],
                auto_comment=True,
                auto_tieba=True,
                tieba_account_id=99999,
                now=nine_am,
            )

        # auto_tieba=True with expired tieba_account_id
        tb_id = add_tieba_account(session, user_id, "tb-exp", "失效贴吧")
        tb_row = session.get(TiebaAccount, tb_id)
        assert tb_row is not None
        tb_row.status = "expired"
        session.commit()

        with pytest.raises(WeiboServiceError):
            update_config(
                session,
                user_id,
                enabled=True,
                account_mode="all",
                weibo_account_ids=[],
                auto_comment=True,
                auto_tieba=True,
                tieba_account_id=tb_id,
                now=nine_am,
            )


def test_enqueue_auto_publish_scans_multi_user_and_isolation(client, monkeypatch):
    from app.services import weibo_auto_publish as auto_svc

    shanghai = ZoneInfo("Asia/Shanghai")
    nine_am = datetime(2026, 12, 30, 9, 0, tzinfo=shanghai)
    nine_am_utc = nine_am.astimezone(timezone.utc)

    u_enabled = register(client, email="auto-u1@example.com", plan="paid")
    u_disabled = register(client, email="auto-u2@example.com", plan="paid")
    u_failing = register(client, email="auto-u3@example.com", plan="paid")

    tree = {
        "/漫剧图": [DirEntry(name="001", path="/漫剧图/001", is_dir=True)],
        "/漫剧图/001": [
            DirEntry(name="1.jpg", path="/漫剧图/001/1.jpg", is_dir=False)
        ],
    }
    install_fake_pan(monkeypatch, tree, {})

    with client.app.state.session_factory() as session:
        for uid, enabled in (
            (u_enabled, True),
            (u_disabled, False),
            (u_failing, True),
        ):
            add_weibo_account(session, uid, f"wb-{uid}", f"微博{uid}")
            pan_id = add_pan_account(session, uid, "baidu")
            seed_image_source(session, uid, pan_id, "/漫剧图")
            auto_svc.update_config(
                session,
                uid,
                enabled=enabled,
                account_mode="all",
                weibo_account_ids=[],
                auto_comment=True,
                auto_tieba=False,
                now=nine_am,
            )
            session.add(
                LibraryItem(
                    user_id=uid,
                    prefix="001",
                    name=f"剧{uid}",
                    finished=False,
                    latest_episode=1,
                    created_at=nine_am_utc,
                    updated_at=nine_am_utc,
                )
            )
        session.commit()

        real_scan = auto_svc.scan_user_auto_publish
        scanned_users: list[int] = []

        def wrapped_scan(sess, http_client, uid, now, *, force=False):
            scanned_users.append(uid)
            if uid == u_failing:
                raise RuntimeError("boom")
            return real_scan(sess, http_client, uid, now, force=force)

        monkeypatch.setattr(auto_svc, "scan_user_auto_publish", wrapped_scan)

        total = auto_svc.enqueue_auto_publish_scans(session, None, nine_am)
        session.commit()

        assert total == 1
        assert scanned_users == [u_enabled, u_failing]
        assert u_disabled not in scanned_users


def test_parse_account_ids_ignores_booleans():
    from app.services.weibo_auto_publish import parse_account_ids

    assert parse_account_ids('[true, false, 2, "3", "bad", 0, -1, 2]') == [2, 3]


def test_scan_rate_limited_login_rejected_and_mid_loop_preservation(client, monkeypatch):
    from app.pans.errors import LoginRejected, RateLimited
    from app.services.weibo_auto_publish import scan_user_auto_publish, update_config

    shanghai = ZoneInfo("Asia/Shanghai")
    nine_am = datetime(2026, 12, 30, 9, 0, tzinfo=shanghai)
    nine_am_utc = nine_am.astimezone(timezone.utc)

    # 1. force=True on free user and non-existent user creates no config row
    free_uid = register(client, email="auto-force-free@example.com", plan="free")
    with client.app.state.session_factory() as session:
        s_free = scan_user_auto_publish(session, None, free_uid, nine_am, force=True)
        s_missing = scan_user_auto_publish(session, None, 999999, nine_am, force=True)
        assert s_free.error is not None
        assert s_missing.error is not None
        assert (
            session.scalars(
                select(WeiboAutoPublishConfig).where(
                    WeiboAutoPublishConfig.user_id.in_([free_uid, 999999])
                )
            ).all()
            == []
        )

    # 2. Root RateLimited, mid-loop RateLimited preserving earlier items, and LoginRejected
    uid = register(client, email="auto-pan-errs@example.com", plan="paid")
    with client.app.state.session_factory() as session:
        add_weibo_account(session, uid, "wb-err", "微博错误")
        pan_id = add_pan_account(session, uid, "baidu")
        seed_image_source(session, uid, pan_id, "/漫剧图")
        update_config(
            session,
            uid,
            enabled=True,
            account_mode="all",
            weibo_account_ids=[],
            auto_comment=True,
            auto_tieba=False,
            now=nine_am,
        )
        session.add_all(
            [
                LibraryItem(
                    user_id=uid,
                    prefix="001",
                    name="第一部",
                    finished=False,
                    latest_episode=1,
                    created_at=nine_am_utc,
                    updated_at=nine_am_utc,
                ),
                LibraryItem(
                    user_id=uid,
                    prefix="002",
                    name="第二部",
                    finished=False,
                    latest_episode=2,
                    created_at=nine_am_utc,
                    updated_at=nine_am_utc,
                ),
            ]
        )
        session.commit()

        class RootRateLimitedAdapter:
            def prepare(self, cookie: str) -> str:
                return cookie

            def list_dir(self, cookie: str, directory: str):
                raise RateLimited("too many requests")

        monkeypatch.setattr(
            "app.services.weibo_manju.adapter_for",
            lambda provider, http_client: RootRateLimitedAdapter(),
        )
        s_rl = scan_user_auto_publish(session, None, uid, nine_am, force=True)
        assert s_rl.error == "网盘请求过于频繁，请稍后再试"
        assert s_rl.enqueued == 0

        # Mid-loop RateLimited on /漫剧图/002 preserves already-validated 001
        class MidLoopRateLimitedAdapter:
            def prepare(self, cookie: str) -> str:
                return cookie

            def list_dir(self, cookie: str, directory: str):
                if directory == "/漫剧图":
                    return [
                        DirEntry(name="001", path="/漫剧图/001", is_dir=True),
                        DirEntry(name="002", path="/漫剧图/002", is_dir=True),
                    ]
                if directory == "/漫剧图/001":
                    return [
                        DirEntry(name="1.jpg", path="/漫剧图/001/1.jpg", is_dir=False)
                    ]
                raise RateLimited("rate limit on 002")

        monkeypatch.setattr(
            "app.services.weibo_manju.adapter_for",
            lambda provider, http_client: MidLoopRateLimitedAdapter(),
        )
        s_mid = scan_user_auto_publish(session, None, uid, nine_am, force=True)
        session.commit()
        assert s_mid.error == "网盘请求过于频繁，请稍后再试"
        assert s_mid.enqueued == 1
        enqueued_rows = session.scalars(
            select(WeiboAutoPublishDispatch).where(
                WeiboAutoPublishDispatch.user_id == uid
            )
        ).all()
        assert [row.prefix for row in enqueued_rows] == ["001"]

        # LoginRejected marks pan account expired
        class LoginRejectedAdapter:
            def prepare(self, cookie: str) -> str:
                return cookie

            def list_dir(self, cookie: str, directory: str):
                raise LoginRejected("expired")

        monkeypatch.setattr(
            "app.services.weibo_manju.adapter_for",
            lambda provider, http_client: LoginRejectedAdapter(),
        )
        s_auth = scan_user_auto_publish(session, None, uid, nine_am, force=True)
        session.commit()
        assert s_auth.error == "配图网盘登录已失效，请重新登录"
        from app.models import PanAccount

        pan_row = session.get(PanAccount, pan_id)
        assert pan_row is not None
        assert pan_row.status == "expired"


def test_enqueue_auto_publish_scans_savepoint_rollback_on_db_error(client, monkeypatch):
    from app.services import weibo_auto_publish as auto_svc

    shanghai = ZoneInfo("Asia/Shanghai")
    nine_am = datetime(2026, 12, 30, 9, 0, tzinfo=shanghai)
    nine_am_utc = nine_am.astimezone(timezone.utc)

    u_bad = register(client, email="auto-sp-bad@example.com", plan="paid")
    u_good = register(client, email="auto-sp-good@example.com", plan="paid")

    tree = {
        "/漫剧图": [DirEntry(name="001", path="/漫剧图/001", is_dir=True)],
        "/漫剧图/001": [
            DirEntry(name="1.jpg", path="/漫剧图/001/1.jpg", is_dir=False)
        ],
    }
    install_fake_pan(monkeypatch, tree, {})

    with client.app.state.session_factory() as session:
        for uid in (u_bad, u_good):
            add_weibo_account(session, uid, f"wb-sp-{uid}", f"微博{uid}")
            pan_id = add_pan_account(session, uid, "baidu")
            seed_image_source(session, uid, pan_id, "/漫剧图")
            auto_svc.update_config(
                session,
                uid,
                enabled=True,
                account_mode="all",
                weibo_account_ids=[],
                auto_comment=True,
                auto_tieba=False,
                now=nine_am,
            )
            session.add(
                LibraryItem(
                    user_id=uid,
                    prefix="001",
                    name=f"剧{uid}",
                    finished=False,
                    latest_episode=1,
                    created_at=nine_am_utc,
                    updated_at=nine_am_utc,
                )
            )
        session.commit()

        real_scan = auto_svc.scan_user_auto_publish

        def scan_with_db_failure(sess, http_client, uid, now, *, force=False):
            if uid == u_bad:
                # Dirty the session inside u_bad's savepoint with a NOT NULL IntegrityError
                sess.add(
                    WeiboAutoPublishDispatch(
                        user_id=uid,
                        prefix=None,  # type: ignore[arg-type]
                        publish_date="2026-12-30",
                        dedup_key="2026-12-30:1:0",
                        title_snapshot="bad",
                        status="pending",
                        scheduled_at=nine_am_utc,
                    )
                )
                sess.flush()
            return real_scan(sess, http_client, uid, now, force=force)

        monkeypatch.setattr(auto_svc, "scan_user_auto_publish", scan_with_db_failure)

        # Without savepoint rollback, u_good would crash with PendingRollbackError
        total = auto_svc.enqueue_auto_publish_scans(session, None, nine_am)
        session.commit()

        assert total == 1
        good_dispatches = session.scalars(
            select(WeiboAutoPublishDispatch).where(
                WeiboAutoPublishDispatch.user_id == u_good
            )
        ).all()
        assert len(good_dispatches) == 1


def test_worker_dispatches_due_item_and_isolates_failures(client, monkeypatch):
    import json

    from app.models import Job, JobItem
    from app.services.weibo_auto_publish import update_config
    from app.worker import run_once
    from tests.test_weibo_manju import _enable_doubao

    get_settings = _enable_doubao(monkeypatch)
    try:
        shanghai = ZoneInfo("Asia/Shanghai")
        nine_am = datetime(2026, 12, 30, 9, 0, tzinfo=shanghai)
        nine_am_utc = nine_am.astimezone(timezone.utc)
        ten_past_nine = nine_am_utc + timedelta(minutes=10)

        user_id = register(client, email="auto-worker@example.com", plan="paid")

        tree = {
            "/漫剧图": [
                DirEntry(name="001", path="/漫剧图/001", is_dir=True),
                DirEntry(name="002", path="/漫剧图/002", is_dir=True),
            ],
            "/漫剧图/001": [
                DirEntry(name="1.jpg", path="/漫剧图/001/1.jpg", is_dir=False)
            ],
            "/漫剧图/002": [
                DirEntry(name="1.jpg", path="/漫剧图/002/1.jpg", is_dir=False)
            ],
        }
        files = {
            "/漫剧图/001/1.jpg": b"img-001",
            "/漫剧图/002/1.jpg": b"img-002",
        }
        install_fake_pan(monkeypatch, tree, files)

        chat_calls = {"count": 0}

        def fake_chat(*args, **kwargs):
            chat_calls["count"] += 1
            if chat_calls["count"] == 1:
                raise RuntimeError("豆包临时超时")
            return json.dumps(
                {
                    "weibo": ["一号微博AI文案", "二号微博AI文案"],
                    "tieba": {"title": "贴吧标题", "body": "贴吧正文"},
                },
                ensure_ascii=False,
            )

        monkeypatch.setattr("app.adapters.doubao.chat", fake_chat)

        published_posts: list[tuple[str, int]] = []

        def fake_publish_status(client_obj, cookie, text, images):
            published_posts.append((text, len(images)))
            idx = len(published_posts)
            return {"idstr": f"wb-{idx}", "id": idx, "text": text}

        monkeypatch.setattr("app.services.weibo.publish_status", fake_publish_status)

        comment_calls: list[tuple[str, str]] = []

        def fake_create_comment(client_obj, cookie, mid, content):
            comment_calls.append((mid, content))
            idx = len(comment_calls)
            return {"idstr": f"c-{idx}", "id": f"c-{idx}"}

        monkeypatch.setattr("app.services.weibo.create_comment", fake_create_comment)

        with client.app.state.session_factory() as session:
            add_weibo_account(session, user_id, "wb-w1", "微博一")
            add_weibo_account(session, user_id, "wb-w2", "微博二")
            pan_id = add_pan_account(session, user_id, "baidu")
            seed_image_source(session, user_id, pan_id, "/漫剧图")
            update_config(
                session,
                user_id,
                enabled=True,
                account_mode="all",
                weibo_account_ids=[],
                auto_comment=True,
                auto_tieba=False,
                now=nine_am,
            )
            session.add_all(
                [
                    LibraryItem(
                        user_id=user_id,
                        prefix="001",
                        name="剧一",
                        baidu_url="https://pan.baidu.com/s/link001",
                        latest_episode=10,
                        created_at=nine_am_utc,
                        updated_at=nine_am_utc,
                    ),
                    LibraryItem(
                        user_id=user_id,
                        prefix="002",
                        name="剧二",
                        baidu_url="https://pan.baidu.com/s/link002",
                        latest_episode=20,
                        created_at=nine_am_utc,
                        updated_at=nine_am_utc,
                    ),
                ]
            )
            session.commit()

        # 9:00 AM: scans 001 (9:00) and 002 (9:10); dispatches 001 -> doubao fails
        monkeypatch.setattr("app.worker.now_utc", lambda: nine_am_utc)
        assert run_once(client.app.state.session_factory, None) is False

        with client.app.state.session_factory() as session:
            rows = list(
                session.scalars(
                    select(WeiboAutoPublishDispatch)
                    .where(WeiboAutoPublishDispatch.user_id == user_id)
                    .order_by(WeiboAutoPublishDispatch.prefix.asc())
                ).all()
            )
            assert len(rows) == 2
            d1, d2 = rows
            assert d1.prefix == "001"
            assert d1.status == "failed"
            assert d1.error == "豆包临时超时"
            assert d1.job_id is None

            assert d2.prefix == "002"
            assert d2.status == "pending"
            assert _utc(d2.scheduled_at) == ten_past_nine

        # 9:10 AM: dispatches 002, creates weibo_post Job, and executes it immediately
        monkeypatch.setattr("app.worker.now_utc", lambda: ten_past_nine)
        assert run_once(client.app.state.session_factory, None) is True

        with client.app.state.session_factory() as session:
            d2 = session.scalars(
                select(WeiboAutoPublishDispatch).where(
                    WeiboAutoPublishDispatch.user_id == user_id,
                    WeiboAutoPublishDispatch.prefix == "002",
                )
            ).one()
            assert d2.status == "sent"
            assert d2.job_id is not None

            job = session.get(Job, d2.job_id)
            assert job is not None
            assert job.type == "weibo_post"
            assert job.status == "succeeded"

            items = list(
                session.scalars(
                    select(JobItem)
                    .where(JobItem.job_id == job.id)
                    .order_by(JobItem.id.asc())
                ).all()
            )
            assert len(items) == 2
            assert all(item.status == "succeeded" for item in items)

        assert [text for text, _ in published_posts] == [
            "一号微博AI文案",
            "二号微博AI文案",
        ]
        assert all(img_count == 1 for _, img_count in published_posts)
        assert len(comment_calls) == 2
        assert all("https://pan.baidu.com/s/link002" in content for _, content in comment_calls)
    finally:
        get_settings.cache_clear()


def test_worker_account_mode_all_includes_newly_bound_account_and_optional_tieba(
    client, monkeypatch
):
    import json

    from app.models import Job, JobItem
    from app.services.weibo_auto_publish import update_config
    from app.worker import run_once
    from tests.test_weibo_manju import _enable_doubao, add_tieba_account

    get_settings = _enable_doubao(monkeypatch)
    try:
        shanghai = ZoneInfo("Asia/Shanghai")
        nine_am = datetime(2026, 12, 30, 9, 0, tzinfo=shanghai)
        nine_am_utc = nine_am.astimezone(timezone.utc)

        user_id = register(client, email="auto-all-tb@example.com", plan="paid")
        tree = {
            "/漫剧图": [DirEntry(name="001", path="/漫剧图/001", is_dir=True)],
            "/漫剧图/001": [
                DirEntry(name="1.jpg", path="/漫剧图/001/1.jpg", is_dir=False)
            ],
        }
        install_fake_pan(monkeypatch, tree, {"/漫剧图/001/1.jpg": b"pic-001"})

        monkeypatch.setattr(
            "app.adapters.doubao.chat",
            lambda *args, **kwargs: json.dumps(
                {
                    "weibo": ["微博文案A", "微博文案B"],
                    "tieba": {"title": "贴吧标题", "body": "贴吧正文"},
                },
                ensure_ascii=False,
            ),
        )
        monkeypatch.setattr(
            "app.services.weibo.publish_status",
            lambda client_obj, cookie, text, images: {
                "idstr": "wb-ok",
                "id": 1,
                "text": text,
            },
        )
        monkeypatch.setattr(
            "app.services.weibo.create_comment",
            lambda client_obj, cookie, mid, content: {"idstr": "c-ok", "id": "c-ok"},
        )
        monkeypatch.setattr(
            "app.services.weibo.tieba_create_thread",
            lambda client_obj, cookie, *, forum, title, content, images=None: {
                "tid": "555",
                "fid": "66",
                "forum": forum,
                "url": "https://tieba.baidu.com/p/555",
            },
        )
        monkeypatch.setattr(
            "app.services.weibo.tieba_create_reply",
            lambda client_obj, cookie, *, forum, fid, tid, content: {
                "pid": "p1",
                "tid": tid,
            },
        )
        monkeypatch.setattr(
            "app.services.weibo_manju.resolve_post_forum",
            lambda session, client_obj, uid, account, preferred=None: (
                (preferred or "").strip() or "默认吧"
            ),
        )

        with client.app.state.session_factory() as session:
            add_weibo_account(session, user_id, "wb-init", "初始微博")
            tb_id = add_tieba_account(session, user_id, "tb-1", "贴吧号")
            pan_id = add_pan_account(session, user_id, "baidu")
            seed_image_source(session, user_id, pan_id, "/漫剧图")

            update_config(
                session,
                user_id,
                enabled=True,
                account_mode="all",
                weibo_account_ids=[],
                auto_comment=True,
                auto_tieba=True,
                tieba_account_id=tb_id,
                tieba_forum="漫剧吧",
                now=nine_am,
            )

            # Bind a 2nd Weibo account before dispatch time
            add_weibo_account(session, user_id, "wb-new", "新增微博")

            session.add(
                LibraryItem(
                    user_id=user_id,
                    prefix="001",
                    name="新剧",
                    baidu_url="https://pan.baidu.com/s/tb001",
                    latest_episode=5,
                    created_at=nine_am_utc,
                    updated_at=nine_am_utc,
                )
            )
            session.commit()

        monkeypatch.setattr("app.worker.now_utc", lambda: nine_am_utc)
        assert run_once(client.app.state.session_factory, None) is True

        with client.app.state.session_factory() as session:
            dispatch = session.scalars(
                select(WeiboAutoPublishDispatch).where(
                    WeiboAutoPublishDispatch.user_id == user_id
                )
            ).one()
            assert dispatch.status == "sent"
            assert dispatch.job_id is not None

            job = session.get(Job, dispatch.job_id)
            assert job is not None
            assert job.status == "succeeded"

            items = list(
                session.scalars(
                    select(JobItem)
                    .where(JobItem.job_id == job.id)
                    .order_by(JobItem.id.asc())
                ).all()
            )
            assert len(items) == 3
            assert all(item.status == "succeeded" for item in items)
    finally:
        get_settings.cache_clear()


def test_disable_cancels_pending_and_reclaim_stale_running(client):
    from app.services.weibo_auto_publish import (
        cancel_dispatch,
        list_dispatches,
        reclaim_stale_auto_publish,
        update_config,
    )

    shanghai = ZoneInfo("Asia/Shanghai")
    now = datetime(2026, 12, 30, 10, 0, tzinfo=shanghai)
    now_utc = now.astimezone(timezone.utc)

    user_id = register(client, email="auto-cancel-reclaim@example.com", plan="paid")
    other_id = register(client, email="auto-other@example.com", plan="paid")

    with client.app.state.session_factory() as session:
        add_weibo_account(session, user_id, "wb-cr", "微博CR")
        pan_id = add_pan_account(session, user_id, "baidu")
        seed_image_source(session, user_id, pan_id, "/漫剧图")
        update_config(
            session,
            user_id,
            enabled=True,
            account_mode="all",
            weibo_account_ids=[],
            auto_comment=True,
            auto_tieba=False,
            now=now,
        )

        pending_manual = WeiboAutoPublishDispatch(
            user_id=user_id,
            prefix="001",
            publish_date="2026-12-30",
            dedup_key="2026-12-30:1:0",
            title_snapshot="待取消一",
            status="pending",
            scheduled_at=now_utc,
            updated_at=now_utc,
        )
        pending_disable = WeiboAutoPublishDispatch(
            user_id=user_id,
            prefix="002",
            publish_date="2026-12-30",
            dedup_key="2026-12-30:2:0",
            title_snapshot="待禁用取消",
            status="pending",
            scheduled_at=now_utc + timedelta(minutes=10),
            updated_at=now_utc,
        )
        sent_row = WeiboAutoPublishDispatch(
            user_id=user_id,
            prefix="003",
            publish_date="2026-12-30",
            dedup_key="2026-12-30:3:0",
            title_snapshot="已发送",
            status="sent",
            scheduled_at=now_utc,
            updated_at=now_utc,
        )
        stale_running = WeiboAutoPublishDispatch(
            user_id=user_id,
            prefix="004",
            publish_date="2026-12-30",
            dedup_key="2026-12-30:4:0",
            title_snapshot="超时运行",
            status="running",
            scheduled_at=now_utc - timedelta(minutes=30),
            updated_at=now_utc - timedelta(minutes=16),
        )
        fresh_running = WeiboAutoPublishDispatch(
            user_id=user_id,
            prefix="005",
            publish_date="2026-12-30",
            dedup_key="2026-12-30:5:0",
            title_snapshot="正常运行",
            status="running",
            scheduled_at=now_utc - timedelta(minutes=5),
            updated_at=now_utc - timedelta(minutes=5),
        )
        session.add_all(
            [pending_manual, pending_disable, sent_row, stale_running, fresh_running]
        )
        session.commit()

        # cancel_dispatch: cancels pending
        cancelled = cancel_dispatch(session, user_id, pending_manual.id, now)
        session.commit()
        assert cancelled.status == "cancelled"
        assert cancelled.error == "用户手动取消"

        # cancel_dispatch: rejects non-pending
        with pytest.raises(WeiboServiceError):
            cancel_dispatch(session, user_id, sent_row.id, now)

        # cancel_dispatch: rejects non-owned / non-existent
        with pytest.raises(WeiboServiceError):
            cancel_dispatch(session, other_id, pending_disable.id, now)
        with pytest.raises(WeiboServiceError):
            cancel_dispatch(session, user_id, 999999, now)

        # reclaim_stale_auto_publish: marks >15min running as failed, keeps <15min running
        reclaim_stale_auto_publish(session, now)
        session.commit()
        session.refresh(stale_running)
        session.refresh(fresh_running)
        assert stale_running.status == "failed"
        assert stale_running.error == "worker 异常中断"
        assert fresh_running.status == "running"

        # Disabling enabled cancels remaining pending dispatches
        update_config(
            session,
            user_id,
            enabled=False,
            account_mode="all",
            weibo_account_ids=[],
            auto_comment=True,
            auto_tieba=False,
            now=now + timedelta(minutes=1),
        )
        session.commit()
        session.refresh(pending_disable)
        session.refresh(sent_row)
        assert pending_disable.status == "cancelled"
        assert pending_disable.error == "用户关闭自动发布"
        assert sent_row.status == "sent"

        listed = list_dispatches(session, user_id, limit=3)
        assert [row.prefix for row in listed] == ["002", "003", "001"]


def test_worker_prioritizes_existing_pending_job_before_dispatching(client, monkeypatch):
    import json

    from app.models import Job, JobItem
    from app.services.weibo import create_post_job
    from app.services.weibo_auto_publish import update_config
    from app.worker import run_once
    from tests.test_weibo_manju import _enable_doubao

    get_settings = _enable_doubao(monkeypatch)
    try:
        shanghai = ZoneInfo("Asia/Shanghai")
        nine_am = datetime(2026, 12, 30, 9, 0, tzinfo=shanghai)
        nine_am_utc = nine_am.astimezone(timezone.utc)

        user_id = register(client, email="auto-prio@example.com", plan="paid")
        tree = {
            "/漫剧图": [DirEntry(name="001", path="/漫剧图/001", is_dir=True)],
            "/漫剧图/001": [
                DirEntry(name="1.jpg", path="/漫剧图/001/1.jpg", is_dir=False)
            ],
        }
        install_fake_pan(monkeypatch, tree, {"/漫剧图/001/1.jpg": b"pic-001"})

        chat_calls = {"count": 0}

        def fake_chat(*args, **kwargs):
            chat_calls["count"] += 1
            return json.dumps(
                {
                    "weibo": ["自动发布文案"],
                    "tieba": {"title": "t", "body": "b"},
                },
                ensure_ascii=False,
            )

        monkeypatch.setattr("app.adapters.doubao.chat", fake_chat)

        published_texts: list[str] = []
        monkeypatch.setattr(
            "app.services.weibo.publish_status",
            lambda client_obj, cookie, text, images: (
                published_texts.append(text),
                {"idstr": f"wb-{len(published_texts)}", "id": len(published_texts)},
            )[1],
        )

        with client.app.state.session_factory() as session:
            wb_id = add_weibo_account(session, user_id, "wb-prio", "微博优先")
            pan_id = add_pan_account(session, user_id, "baidu")
            seed_image_source(session, user_id, pan_id, "/漫剧图")
            update_config(
                session,
                user_id,
                enabled=True,
                account_mode="all",
                weibo_account_ids=[],
                auto_comment=False,
                auto_tieba=False,
                now=nine_am,
            )
            session.add(
                LibraryItem(
                    user_id=user_id,
                    prefix="001",
                    name="剧一",
                    latest_episode=1,
                    created_at=nine_am_utc,
                    updated_at=nine_am_utc,
                )
            )
            existing_job = create_post_job(
                session,
                user_id,
                [wb_id],
                "已有待执行微博",
                [],
                nine_am_utc,
            )
            existing_job_id = existing_job.id
            session.commit()

        monkeypatch.setattr("app.worker.now_utc", lambda: nine_am_utc)

        # First run_once: scans (enqueues 001), executes existing pending job WITHOUT dispatching 001
        assert run_once(client.app.state.session_factory, None) is True
        assert chat_calls["count"] == 0
        assert published_texts == ["已有待执行微博"]

        with client.app.state.session_factory() as session:
            existing = session.get(Job, existing_job_id)
            assert existing is not None
            assert existing.status == "succeeded"

            dispatch = session.scalars(
                select(WeiboAutoPublishDispatch).where(
                    WeiboAutoPublishDispatch.user_id == user_id
                )
            ).one()
            assert dispatch.status == "pending"
            assert dispatch.job_id is None

        # Second run_once: no pending Job left, so dispatches 001 and executes its Job
        assert run_once(client.app.state.session_factory, None) is True
        assert chat_calls["count"] == 1
        assert published_texts == ["已有待执行微博", "自动发布文案"]

        with client.app.state.session_factory() as session:
            dispatch = session.scalars(
                select(WeiboAutoPublishDispatch).where(
                    WeiboAutoPublishDispatch.user_id == user_id
                )
            ).one()
            assert dispatch.status == "sent"
            assert dispatch.job_id is not None
            assert dispatch.job_id != existing_job_id

            new_job = session.get(Job, dispatch.job_id)
            assert new_job is not None
            assert new_job.status == "succeeded"
            items = list(
                session.scalars(
                    select(JobItem).where(JobItem.job_id == new_job.id)
                ).all()
            )
            assert len(items) == 1
            assert items[0].status == "succeeded"
    finally:
        get_settings.cache_clear()


def test_dispatch_due_auto_publish_cancels_on_disabled_or_unpaid_and_fails_on_no_targets(
    client,
):
    from app.models import WeiboAccount
    from app.services.weibo_auto_publish import (
        dispatch_due_auto_publish,
        update_config,
    )

    shanghai = ZoneInfo("Asia/Shanghai")
    nine_am = datetime(2026, 12, 30, 9, 0, tzinfo=shanghai)
    nine_am_utc = nine_am.astimezone(timezone.utc)

    # 1. Disabled config -> cancelled
    u_disabled = register(client, email="auto-disp-dis@example.com", plan="paid")
    # 2. Unpaid user -> cancelled
    u_unpaid = register(client, email="auto-disp-unpaid@example.com", plan="paid")
    # 3. No valid Weibo/Tieba target -> failed
    u_notarget = register(client, email="auto-disp-notgt@example.com", plan="paid")

    with client.app.state.session_factory() as session:
        for uid in (u_disabled, u_unpaid, u_notarget):
            wb_id = add_weibo_account(session, uid, f"wb-d-{uid}", f"微博{uid}")
            pan_id = add_pan_account(session, uid, "baidu")
            seed_image_source(session, uid, pan_id, "/漫剧图")
            update_config(
                session,
                uid,
                enabled=True,
                account_mode="all",
                weibo_account_ids=[],
                auto_comment=True,
                auto_tieba=False,
                now=nine_am,
            )
            if uid == u_notarget:
                acc = session.get(WeiboAccount, wb_id)
                assert acc is not None
                acc.status = "expired"

        # Disable u_disabled directly on config row so pending dispatch can be tested
        cfg_dis = session.scalars(
            select(WeiboAutoPublishConfig).where(
                WeiboAutoPublishConfig.user_id == u_disabled
            )
        ).one()
        cfg_dis.enabled = False

        # Downgrade u_unpaid to free
        user_unpaid = session.get(User, u_unpaid)
        assert user_unpaid is not None
        user_unpaid.plan = "free"
        user_unpaid.plan_expires_at = None

        d_dis = WeiboAutoPublishDispatch(
            user_id=u_disabled,
            prefix="001",
            publish_date="2026-12-30",
            dedup_key="2026-12-30:1:0",
            title_snapshot="禁用剧",
            status="pending",
            scheduled_at=nine_am_utc,
        )
        d_unpaid = WeiboAutoPublishDispatch(
            user_id=u_unpaid,
            prefix="002",
            publish_date="2026-12-30",
            dedup_key="2026-12-30:2:0",
            title_snapshot="过期剧",
            status="pending",
            scheduled_at=nine_am_utc + timedelta(minutes=1),
        )
        d_notarget = WeiboAutoPublishDispatch(
            user_id=u_notarget,
            prefix="003",
            publish_date="2026-12-30",
            dedup_key="2026-12-30:3:0",
            title_snapshot="无账号剧",
            status="pending",
            scheduled_at=nine_am_utc + timedelta(minutes=2),
        )
        session.add_all([d_dis, d_unpaid, d_notarget])
        session.commit()

        assert dispatch_due_auto_publish(session, None, nine_am + timedelta(minutes=5)) is False
        assert dispatch_due_auto_publish(session, None, nine_am + timedelta(minutes=5)) is False
        assert dispatch_due_auto_publish(session, None, nine_am + timedelta(minutes=5)) is False

        session.refresh(d_dis)
        session.refresh(d_unpaid)
        session.refresh(d_notarget)

        assert d_dis.status == "cancelled"
        assert d_dis.error == "自动发布已关闭或权限不可用"
        assert _utc(d_dis.updated_at) == (nine_am + timedelta(minutes=5)).astimezone(
            timezone.utc
        )

        assert d_unpaid.status == "cancelled"
        assert d_unpaid.error == "自动发布已关闭或权限不可用"

        assert d_notarget.status == "failed"
        assert d_notarget.error == "无可用微博账号"
        assert _utc(d_notarget.updated_at) == (
            nine_am + timedelta(minutes=5)
        ).astimezone(timezone.utc)


def test_scan_and_dispatch_numeric_equivalent_folder(client, monkeypatch):
    import json

    from app.models import Job
    from app.services.weibo_auto_publish import update_config
    from app.worker import run_once
    from tests.test_weibo_manju import _enable_doubao

    get_settings = _enable_doubao(monkeypatch)
    try:
        shanghai = ZoneInfo("Asia/Shanghai")
        nine_am = datetime(2026, 12, 30, 9, 0, tzinfo=shanghai)
        nine_am_utc = nine_am.astimezone(timezone.utc)

        user_id = register(client, email="auto-num-eq@example.com", plan="paid")
        tree = {
            "/漫剧图": [DirEntry(name="9", path="/漫剧图/9", is_dir=True)],
            "/漫剧图/9": [
                DirEntry(name="cover.jpg", path="/漫剧图/9/cover.jpg", is_dir=False)
            ],
        }
        install_fake_pan(monkeypatch, tree, {"/漫剧图/9/cover.jpg": b"num-9-pic"})

        monkeypatch.setattr(
            "app.adapters.doubao.chat",
            lambda *args, **kwargs: json.dumps(
                {
                    "weibo": ["数字等价目录文案"],
                    "tieba": {"title": "t", "body": "b"},
                },
                ensure_ascii=False,
            ),
        )
        published_posts: list[tuple[str, int]] = []
        monkeypatch.setattr(
            "app.services.weibo.publish_status",
            lambda client_obj, cookie, text, images: (
                published_posts.append((text, len(images))),
                {"idstr": "wb-9", "id": 9, "text": text},
            )[1],
        )
        monkeypatch.setattr(
            "app.services.weibo.create_comment",
            lambda client_obj, cookie, mid, content: {"idstr": "c-9", "id": "c-9"},
        )

        with client.app.state.session_factory() as session:
            add_weibo_account(session, user_id, "wb-num9", "微博九")
            pan_id = add_pan_account(session, user_id, "baidu")
            seed_image_source(session, user_id, pan_id, "/漫剧图")
            update_config(
                session,
                user_id,
                enabled=True,
                account_mode="all",
                weibo_account_ids=[],
                auto_comment=True,
                auto_tieba=False,
                now=nine_am,
            )
            session.add(
                LibraryItem(
                    user_id=user_id,
                    prefix="009",
                    name="九号漫剧",
                    baidu_url="https://pan.baidu.com/s/num009",
                    latest_episode=9,
                    created_at=nine_am_utc,
                    updated_at=nine_am_utc,
                )
            )
            session.commit()

        monkeypatch.setattr("app.worker.now_utc", lambda: nine_am_utc)
        assert run_once(client.app.state.session_factory, None) is True

        with client.app.state.session_factory() as session:
            dispatch = session.scalars(
                select(WeiboAutoPublishDispatch).where(
                    WeiboAutoPublishDispatch.user_id == user_id
                )
            ).one()
            assert dispatch.prefix == "009"
            assert dispatch.status == "sent"
            assert dispatch.job_id is not None

            job = session.get(Job, dispatch.job_id)
            assert job is not None
            assert job.status == "succeeded"

        assert published_posts == [("数字等价目录文案", 1)]
    finally:
        get_settings.cache_clear()


def _assert_utc_iso(value: str | None) -> None:
    assert isinstance(value, str)
    assert value.endswith("Z") or value.endswith("+00:00")


def test_auto_publish_api_lifecycle(client, monkeypatch):
    # Unauthenticated requests -> 401
    client.cookies.clear()
    assert client.get("/api/weibo/manju/auto-publish").status_code == 401
    assert (
        client.put("/api/weibo/manju/auto-publish", json={"enabled": False}).status_code
        == 401
    )
    assert client.post("/api/weibo/manju/auto-publish/scan").status_code == 401
    assert (
        client.post("/api/weibo/manju/auto-publish/dispatches/1/cancel").status_code
        == 401
    )

    # Free user -> 403 on all endpoints
    register(client, email="free-auto@example.com", plan="free")
    assert client.get("/api/weibo/manju/auto-publish").status_code == 403
    assert (
        client.put("/api/weibo/manju/auto-publish", json={"enabled": False}).status_code
        == 403
    )
    assert client.post("/api/weibo/manju/auto-publish/scan").status_code == 403
    assert (
        client.post("/api/weibo/manju/auto-publish/dispatches/1/cancel").status_code
        == 403
    )

    other_uid = register(client, email="other-auto-api@example.com", plan="paid")
    with client.app.state.session_factory() as session:
        other_dispatch = WeiboAutoPublishDispatch(
            user_id=other_uid,
            prefix="888",
            publish_date="2026-12-30",
            dedup_key="2026-12-30:1:0",
            title_snapshot="他人任务",
            status="pending",
            scheduled_at=datetime.now(timezone.utc),
        )
        session.add(other_dispatch)
        session.commit()
        other_dispatch_id = other_dispatch.id

    paid_uid = register(client, email="paid-auto@example.com", plan="paid")

    get_res = client.get("/api/weibo/manju/auto-publish")
    assert get_res.status_code == 200
    body = get_res.json()
    assert body["config"]["enabled"] is False
    assert body["dispatches"] == []

    # GET does not write config row when none exists
    with client.app.state.session_factory() as session:
        assert (
            session.scalars(
                select(WeiboAutoPublishConfig).where(
                    WeiboAutoPublishConfig.user_id == paid_uid
                )
            ).first()
            is None
        )

    # Schema 422 validation checks
    assert (
        client.put(
            "/api/weibo/manju/auto-publish",
            json={"enabled": False, "tieba_forum": "x" * 257},
        ).status_code
        == 422
    )
    assert (
        client.put(
            "/api/weibo/manju/auto-publish",
            json={"enabled": False, "weibo_account_ids": [0]},
        ).status_code
        == 422
    )
    assert (
        client.put(
            "/api/weibo/manju/auto-publish",
            json={"enabled": False, "weibo_account_ids": [True]},
        ).status_code
        == 422
    )

    invalid_put = client.put(
        "/api/weibo/manju/auto-publish",
        json={
            "enabled": True,
            "account_mode": "all",
            "weibo_account_ids": [],
            "auto_comment": True,
            "auto_tieba": False,
        },
    )
    assert invalid_put.status_code == 422

    tree = {
        "/漫剧图": [DirEntry(name="001", path="/漫剧图/001", is_dir=True)],
        "/漫剧图/001": [
            DirEntry(name="cover.jpg", path="/漫剧图/001/cover.jpg", is_dir=False)
        ],
    }
    install_fake_pan(monkeypatch, tree, {"/漫剧图/001/cover.jpg": b"img"})

    now = datetime.now(timezone.utc)
    with client.app.state.session_factory() as session:
        wb_id = add_weibo_account(session, paid_uid, "wb-api", "微博API")
        pan_id = add_pan_account(session, paid_uid, "baidu")
        seed_image_source(session, paid_uid, pan_id, "/漫剧图")
        session.add(
            LibraryItem(
                user_id=paid_uid,
                prefix="001",
                name="API测试漫剧",
                baidu_url="https://pan.baidu.com/s/api001",
                latest_episode=12,
                created_at=now,
                updated_at=now,
            )
        )
        session.commit()

    # POST /scan when enabled=False returns 422 and creates 0 dispatches
    disabled_scan = client.post("/api/weibo/manju/auto-publish/scan")
    assert disabled_scan.status_code == 422
    with client.app.state.session_factory() as session:
        assert (
            session.scalars(
                select(WeiboAutoPublishDispatch).where(
                    WeiboAutoPublishDispatch.user_id == paid_uid
                )
            ).all()
            == []
        )

    put_res = client.put(
        "/api/weibo/manju/auto-publish",
        json={
            "enabled": True,
            "account_mode": "selected",
            "weibo_account_ids": [wb_id],
            "auto_comment": True,
            "auto_tieba": False,
        },
    )
    assert put_res.status_code == 200
    put_body = put_res.json()
    assert put_body["config"]["enabled"] is True
    assert put_body["config"]["account_mode"] == "selected"
    assert put_body["config"]["weibo_account_ids"] == [wb_id]

    scan_res = client.post("/api/weibo/manju/auto-publish/scan")
    assert scan_res.status_code == 200
    scan_body = scan_res.json()
    assert scan_body["enqueued"] == 1
    assert len(scan_body["dispatches"]) == 1
    _assert_utc_iso(scan_body["config"]["last_scanned_at"])
    _assert_utc_iso(scan_body["dispatches"][0]["scheduled_at"])
    _assert_utc_iso(scan_body["dispatches"][0]["created_at"])
    _assert_utc_iso(scan_body["dispatches"][0]["updated_at"])

    # Separate GET after persistence also serializes UTC-aware datetimes
    persisted_get = client.get("/api/weibo/manju/auto-publish")
    assert persisted_get.status_code == 200
    persisted_body = persisted_get.json()
    _assert_utc_iso(persisted_body["config"]["last_scanned_at"])
    _assert_utc_iso(persisted_body["dispatches"][0]["scheduled_at"])
    _assert_utc_iso(persisted_body["dispatches"][0]["created_at"])
    _assert_utc_iso(persisted_body["dispatches"][0]["updated_at"])

    dispatch_id = scan_body["dispatches"][0]["id"]
    assert scan_body["dispatches"][0]["status"] == "pending"

    cancel_res = client.post(
        f"/api/weibo/manju/auto-publish/dispatches/{dispatch_id}/cancel"
    )
    assert cancel_res.status_code == 200
    assert cancel_res.json()["status"] == "cancelled"

    missing_res = client.post(
        "/api/weibo/manju/auto-publish/dispatches/999999/cancel"
    )
    assert missing_res.status_code == 404

    non_owned_res = client.post(
        f"/api/weibo/manju/auto-publish/dispatches/{other_dispatch_id}/cancel"
    )
    assert non_owned_res.status_code == 404

    already_cancelled_res = client.post(
        f"/api/weibo/manju/auto-publish/dispatches/{dispatch_id}/cancel"
    )
    assert already_cancelled_res.status_code == 422


def test_worker_does_not_steal_active_running_job(client, monkeypatch):
    import json
    from app.models import Job, JobItem
    from app.worker import run_once

    user_id = register(client, email="no-steal-running@example.com")
    now = datetime(2026, 12, 30, 19, 0, tzinfo=ZoneInfo("Asia/Shanghai")).astimezone(
        timezone.utc
    )
    posted: list[str] = []
    monkeypatch.setattr(
        "app.services.weibo.publish_status",
        lambda c, cookie, text, images: (
            posted.append(text),
            {"idstr": "wb-1", "text": text},
        )[1],
    )

    with client.app.state.session_factory() as session:
        wb_id = add_weibo_account(session, user_id, "wb-ns", "微不抢")
        job = Job(
            user_id=user_id,
            account_id=None,
            type="weibo_post",
            status="running",
            directory="",
            directory_label="其他worker正在执行中",
            created_at=now - timedelta(seconds=30),
            updated_at=now - timedelta(seconds=10),
        )
        session.add(job)
        session.flush()
        session.add(
            JobItem(
                job_id=job.id,
                status="pending",
                input_text=json.dumps(
                    {"weibo_account_id": wb_id, "text": "不应被第二个worker抢跑"}
                ),
                created_at=now - timedelta(seconds=30),
                updated_at=now - timedelta(seconds=10),
            )
        )
        session.commit()
        job_id = job.id

    # 仅过 10 秒：另一个 worker 正在运行此 Job，当前 worker 不得抢跑
    monkeypatch.setattr("app.worker.now_utc", lambda: now)
    assert run_once(client.app.state.session_factory, None) is False
    assert posted == []

    # 超过 15 分钟卡死阈值：reclaim_stale 回收为 pending 后才可接管执行
    monkeypatch.setattr("app.worker.now_utc", lambda: now + timedelta(minutes=16))
    assert run_once(client.app.state.session_factory, None) is True
    assert posted == ["不应被第二个worker抢跑"]
    with client.app.state.session_factory() as session:
        reclaimed_job = session.get(Job, job_id)
        assert reclaimed_job is not None
        assert reclaimed_job.status == "succeeded"


def test_atomic_claim_and_active_dispatch_unique_index(client):
    from app.models import Job
    from app.worker import _claim_next_pending_job

    user_id = register(client, email="atomic-claim@example.com")
    now = datetime(2026, 12, 30, 19, 10, tzinfo=ZoneInfo("Asia/Shanghai")).astimezone(
        timezone.utc
    )

    with client.app.state.session_factory() as session:
        job = Job(
            user_id=user_id,
            account_id=None,
            type="weibo_post",
            status="pending",
            directory="",
            directory_label="原子拾取测试",
            created_at=now,
            updated_at=now,
        )
        session.add(job)
        item = LibraryItem(
            user_id=user_id,
            prefix="500",
            name="测试剧#1",
            finished=False,
            latest_episode=1,
            previous_episode=None,
            created_at=now,
            updated_at=now,
        )
        session.add(item)
        session.flush()
        session.add(
            WeiboAutoPublishDispatch(
                user_id=user_id,
                library_item_id=item.id,
                prefix="500",
                publish_date="2026-12-30",
                dedup_key="2026-12-30:1:0",
                title_snapshot="测试剧更新至1集",
                status="pending",
                scheduled_at=now,
                created_at=now,
                updated_at=now,
            )
        )
        session.commit()
        item_id = item.id

    with client.app.state.session_factory() as s1, client.app.state.session_factory() as s2:
        from app.services.weibo_auto_publish import _claim_due_dispatch

        claimed_1 = _claim_next_pending_job(s1, now)
        claimed_2 = _claim_next_pending_job(s2, now)
        assert claimed_1 is not None
        assert claimed_1.status == "running"
        assert claimed_2 is None

        d_claim_1 = _claim_due_dispatch(s1, now)
        d_claim_2 = _claim_due_dispatch(s2, now)
        assert d_claim_1 is not None
        assert d_claim_1.status == "running"
        assert d_claim_2 is None

    # Active partial unique index blocks duplicate active (pending/running/sent) dispatch
    with client.app.state.session_factory() as session:
        session.add(
            WeiboAutoPublishDispatch(
                user_id=user_id,
                library_item_id=item_id,
                prefix="500",
                publish_date="2026-12-30",
                dedup_key="2026-12-30:1:0",
                title_snapshot="测试剧更新至1集",
                status="pending",
                scheduled_at=now,
                created_at=now,
                updated_at=now,
            )
        )
        try:
            session.commit()
            raise AssertionError("Expected IntegrityError for duplicate active dispatch")
        except IntegrityError:
            session.rollback()


def test_custom_scan_interval_api_and_worker(client, monkeypatch):
    from app.services.weibo_auto_publish import enqueue_auto_publish_scans

    user_id = register(client, email="custom-interval@example.com")
    base_time = datetime(2026, 12, 30, 9, 0, tzinfo=ZoneInfo("Asia/Shanghai")).astimezone(
        timezone.utc
    )
    tree = {
        "/漫剧图": [DirEntry(name="001", path="/漫剧图/001", is_dir=True)],
        "/漫剧图/001": [DirEntry(name="a.jpg", path="/漫剧图/001/a.jpg", is_dir=False)],
    }
    install_fake_pan(monkeypatch, tree, {"/漫剧图/001/a.jpg": b"img"})

    with client.app.state.session_factory() as session:
        wb_id = add_weibo_account(session, user_id, "wb-ci", "微间隔")
        pan_id = add_pan_account(session, user_id)
        seed_image_source(session, user_id, pan_id)
        session.add(
            LibraryItem(
                user_id=user_id,
                prefix="001",
                name="测试剧A#1",
                finished=False,
                latest_episode=1,
                previous_episode=None,
                created_at=base_time,
                updated_at=base_time,
            )
        )
        session.commit()

    # Invalid intervals rejected with 422
    for bad_interval in (4, 1441, True):
        bad = client.put(
            "/api/weibo/manju/auto-publish",
            json={
                "enabled": True,
                "account_mode": "selected",
                "weibo_account_ids": [wb_id],
                "auto_comment": True,
                "auto_tieba": False,
                "scan_interval_minutes": bad_interval,
            },
        )
        assert bad.status_code == 422

    # Save custom 45-minute interval (and test switching to 30m)
    saved = client.put(
        "/api/weibo/manju/auto-publish",
        json={
            "enabled": True,
            "account_mode": "selected",
            "weibo_account_ids": [wb_id],
            "auto_comment": True,
            "auto_tieba": False,
            "scan_interval_minutes": 45,
        },
    )
    assert saved.status_code == 200
    assert saved.json()["config"]["scan_interval_minutes"] == 45

    with client.app.state.session_factory() as session:
        assert enqueue_auto_publish_scans(session, None, base_time) == 1
        session.commit()

        # Add 2nd item; at +30m (< 45m) should NOT scan yet
        session.add(
            LibraryItem(
                user_id=user_id,
                prefix="002",
                name="测试剧B#2",
                finished=False,
                latest_episode=2,
                previous_episode=None,
                created_at=base_time + timedelta(minutes=20),
                updated_at=base_time + timedelta(minutes=20),
            )
        )
        tree["/漫剧图"].append(DirEntry(name="002", path="/漫剧图/002", is_dir=True))
        tree["/漫剧图/002"] = [DirEntry(name="a.jpg", path="/漫剧图/002/a.jpg", is_dir=False)]
        session.commit()

        assert (
            enqueue_auto_publish_scans(session, None, base_time + timedelta(minutes=30))
            == 0
        )
        assert (
            enqueue_auto_publish_scans(session, None, base_time + timedelta(minutes=45))
            == 1
        )
        session.commit()


def test_blacklist_skips_scan_cancels_pending_and_blocks_dispatch(client, monkeypatch):
    from app.services.weibo_auto_publish import (
        dispatch_due_auto_publish,
        scan_user_auto_publish,
        update_config,
    )

    user_id = register(client, email="blacklist-auto@example.com")
    now = datetime(2027, 1, 2, 12, 0, tzinfo=ZoneInfo("Asia/Shanghai")).astimezone(
        timezone.utc
    )
    tree = {
        "/漫剧图": [
            DirEntry(name=code, path=f"/漫剧图/{code}", is_dir=True)
            for code in ("001", "002", "009", "010")
        ]
    }
    files: dict[str, bytes] = {}
    for code in ("001", "002", "009", "010"):
        tree[f"/漫剧图/{code}"] = [
            DirEntry(name="a.jpg", path=f"/漫剧图/{code}/a.jpg", is_dir=False)
        ]
        files[f"/漫剧图/{code}/a.jpg"] = b"pic"
    install_fake_pan(monkeypatch, tree, files)

    with client.app.state.session_factory() as session:
        wb_id = add_weibo_account(session, user_id, "wb-bl", "黑名单微")
        pan_id = add_pan_account(session, user_id)
        seed_image_source(session, user_id, pan_id)
        for code in ("001", "002", "009", "010"):
            session.add(
                LibraryItem(
                    user_id=user_id,
                    prefix=code,
                    name=f"剧{code}#5",
                    finished=False,
                    latest_episode=5,
                    previous_episode=None,
                    created_at=now,
                    updated_at=now,
                )
            )
        session.commit()

    # Save config with blacklist ["002", "9"] via API ("9" matches "009")
    put_res = client.put(
        "/api/weibo/manju/auto-publish",
        json={
            "enabled": True,
            "account_mode": "selected",
            "weibo_account_ids": [wb_id],
            "auto_comment": True,
            "auto_tieba": False,
            "scan_interval_minutes": 30,
            "blacklist_prefixes": ["002", "9", "002"],
        },
    )
    assert put_res.status_code == 200, put_res.text
    assert put_res.json()["config"]["blacklist_prefixes"] == ["002", "9"]

    scan_res = client.post("/api/weibo/manju/auto-publish/scan")
    assert scan_res.status_code == 200, scan_res.text
    scan_body = scan_res.json()
    assert scan_body["enqueued"] == 2
    assert scan_body["skipped_blacklisted"] == 2
    assert [row["prefix"] for row in scan_body["dispatches"]] == ["010", "001"]

    # Adding 010 to blacklist cancels its pending dispatch while leaving 001 pending
    put_res2 = client.put(
        "/api/weibo/manju/auto-publish",
        json={
            "enabled": True,
            "account_mode": "selected",
            "weibo_account_ids": [wb_id],
            "auto_comment": True,
            "auto_tieba": False,
            "scan_interval_minutes": 30,
            "blacklist_prefixes": ["002", "9", "010"],
        },
    )
    assert put_res2.status_code == 200
    by_prefix = {row["prefix"]: row for row in put_res2.json()["dispatches"]}
    assert by_prefix["010"]["status"] == "cancelled"
    assert "黑名单" in (by_prefix["010"]["error"] or "")
    assert by_prefix["001"]["status"] == "pending"

    # Even if a pending dispatch exists for a blacklisted prefix, dispatch_due_auto_publish cancels it
    with client.app.state.session_factory() as session:
        session.add(
            WeiboAutoPublishDispatch(
                user_id=user_id,
                library_item_id=None,
                prefix="002",
                publish_date="2027-01-02",
                dedup_key="2027-01-02:5:0",
                title_snapshot="剧002更新至5集",
                status="pending",
                scheduled_at=now - timedelta(minutes=1),
                created_at=now,
                updated_at=now,
            )
        )
        session.commit()
        assert dispatch_due_auto_publish(session, None, now) is False
        row_002 = session.scalars(
            select(WeiboAutoPublishDispatch).where(
                WeiboAutoPublishDispatch.user_id == user_id,
                WeiboAutoPublishDispatch.prefix == "002",
            )
        ).one()
        assert row_002.status == "cancelled"
        assert "黑名单" in (row_002.error or "")

        # Removing 002 from blacklist allows scanning it again
        update_config(
            session,
            user_id,
            enabled=True,
            account_mode="selected",
            weibo_account_ids=[wb_id],
            auto_comment=True,
            auto_tieba=False,
            scan_interval_minutes=30,
            blacklist_prefixes=["9", "010"],
            now=now,
        )
        summary = scan_user_auto_publish(session, None, user_id, now, force=True)
        assert summary.enqueued == 1
        assert summary.skipped_blacklisted == 2


def test_midnight_crossover_scan_queries_yesterday_then_today(client, monkeypatch):
    from app.services.weibo_auto_publish import enqueue_auto_publish_scans, update_config

    user_id = register(client, email="midnight-cross@example.com")
    sh = ZoneInfo("Asia/Shanghai")
    yest_2340 = datetime(2027, 1, 1, 23, 40, tzinfo=sh).astimezone(timezone.utc)
    yest_2350 = datetime(2027, 1, 1, 23, 50, tzinfo=sh).astimezone(timezone.utc)
    today_0005 = datetime(2027, 1, 2, 0, 5, tzinfo=sh).astimezone(timezone.utc)
    today_0010 = datetime(2027, 1, 2, 0, 10, tzinfo=sh).astimezone(timezone.utc)
    today_0040 = datetime(2027, 1, 2, 0, 40, tzinfo=sh).astimezone(timezone.utc)

    tree = {
        "/漫剧图": [
            DirEntry(name=code, path=f"/漫剧图/{code}", is_dir=True)
            for code in ("001", "002", "003")
        ]
    }
    for code in ("001", "002", "003"):
        tree[f"/漫剧图/{code}"] = [
            DirEntry(name="a.jpg", path=f"/漫剧图/{code}/a.jpg", is_dir=False)
        ]
    install_fake_pan(monkeypatch, tree, {})

    with client.app.state.session_factory() as session:
        wb_id = add_weibo_account(session, user_id, "wb-mid", "凌晨微")
        pan_id = add_pan_account(session, user_id)
        seed_image_source(session, user_id, pan_id)

        item_001 = LibraryItem(
            user_id=user_id,
            prefix="001",
            name="昨夜更新剧#10",
            finished=False,
            latest_episode=10,
            previous_episode=9,
            created_at=yest_2340 - timedelta(days=2),
            updated_at=yest_2350,
        )
        item_002 = LibraryItem(
            user_id=user_id,
            prefix="002",
            name="昨夜已发剧#20",
            finished=False,
            latest_episode=20,
            previous_episode=19,
            created_at=yest_2340 - timedelta(days=2),
            updated_at=yest_2340 - timedelta(minutes=10),
        )
        item_003 = LibraryItem(
            user_id=user_id,
            prefix="003",
            name="今日凌晨新增剧#1",
            finished=False,
            latest_episode=1,
            previous_episode=None,
            created_at=today_0005,
            updated_at=today_0005,
        )
        session.add_all([item_001, item_002, item_003])
        session.flush()

        cfg = update_config(
            session,
            user_id,
            enabled=True,
            account_mode="selected",
            weibo_account_ids=[wb_id],
            auto_comment=True,
            auto_tieba=False,
            scan_interval_minutes=30,
            now=yest_2340,
        )
        cfg.last_scanned_at = yest_2340

        # 002 already sent at 23:40 on 2027-01-01
        session.add(
            WeiboAutoPublishDispatch(
                user_id=user_id,
                library_item_id=item_002.id,
                prefix="002",
                publish_date="2027-01-01",
                dedup_key="2027-01-01:20:0",
                title_snapshot="昨夜已发剧更新至20集",
                status="sent",
                scheduled_at=yest_2340,
                created_at=yest_2340,
                updated_at=yest_2340,
            )
        )
        session.commit()

        # 00:10 cross-midnight scan: queries yesterday (2027-01-01), dedups 002, enqueues 001 (NOT 003)
        assert enqueue_auto_publish_scans(session, None, today_0010) == 1
        session.commit()
        rows_after_0010 = session.scalars(
            select(WeiboAutoPublishDispatch)
            .where(WeiboAutoPublishDispatch.user_id == user_id)
            .order_by(WeiboAutoPublishDispatch.id.asc())
        ).all()
        assert [(r.prefix, r.publish_date) for r in rows_after_0010] == [
            ("002", "2027-01-01"),
            ("001", "2027-01-01"),
        ]

        # 00:40 next scan: already scanned on 2027-01-02, so now queries today (2027-01-02) -> enqueues 003
        assert enqueue_auto_publish_scans(session, None, today_0040) == 1
        session.commit()
        rows_after_0040 = session.scalars(
            select(WeiboAutoPublishDispatch)
            .where(WeiboAutoPublishDispatch.user_id == user_id)
            .order_by(WeiboAutoPublishDispatch.id.asc())
        ).all()
        assert [(r.prefix, r.publish_date) for r in rows_after_0040] == [
            ("002", "2027-01-01"),
            ("001", "2027-01-01"),
            ("003", "2027-01-02"),
        ]

        # Non-midnight restart (e.g. 14:00 afternoon after yesterday's last scan) queries today, not yesterday
        from app.services.weibo_auto_publish import resolve_scan_day_key

        afternoon_1400 = datetime(2027, 1, 2, 14, 0, tzinfo=sh).astimezone(timezone.utc)
        assert resolve_scan_day_key(afternoon_1400, yest_2340, 30) == "2027-01-02"
        assert resolve_scan_day_key(today_0010, None, 30) == "2027-01-01"

