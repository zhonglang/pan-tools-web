from datetime import datetime, timezone

import pytest
from sqlalchemy import create_engine
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.database import Base
from app.models import User, WeiboAutoPublishConfig, WeiboAutoPublishDispatch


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
        scan_interval_minutes=60,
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
        assert saved_cfg.scan_interval_minutes == 60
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
