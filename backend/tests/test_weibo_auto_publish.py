from datetime import datetime, timezone

from app.models import WeiboAutoPublishConfig, WeiboAutoPublishDispatch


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
