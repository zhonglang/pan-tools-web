import logging
import time
from datetime import datetime

import httpx
from sqlalchemy import select, update

from app.services.bootstrap import ensure_admin
from app.core.config import get_settings
from app.core.database import Base, make_engine, make_session_factory
from app.core.deps import now_utc
from app.core.logging import setup_logging
from app.models import Job
from app.services.shares import execute_share
from app.services.stats import enqueue_daily_syncs, execute_sync
from app.services.tieba import enqueue_tieba_daily, execute_tieba_sync
from app.services.transfers import execute_job, reclaim_stale
from app.services.weibo import execute_weibo_post
from app.services.weibo_auto_publish import (
    dispatch_due_auto_publish,
    enqueue_auto_publish_scans,
    reclaim_stale_auto_publish,
)

JOB_TYPES = ("transfer", "share", "sync", "tieba_sync", "weibo_post")
logger = logging.getLogger(__name__)


def _claim_next_pending_job(session, now: datetime) -> Job | None:
    """Atomically claim one pending job so concurrent workers never double-execute."""
    while True:
        candidate_id = session.scalar(
            select(Job.id)
            .where(Job.type.in_(JOB_TYPES), Job.status == "pending")
            .order_by(Job.id)
            .limit(1)
            .with_for_update(skip_locked=True)
        )
        if candidate_id is None:
            return None
        claimed = session.execute(
            update(Job)
            .where(Job.id == candidate_id, Job.status == "pending")
            .values(status="running", updated_at=now)
        )
        if claimed.rowcount == 1:
            session.commit()
            return session.get(Job, candidate_id)
        session.rollback()


def run_once(session_factory, client: httpx.Client) -> bool:
    now = now_utc()
    with session_factory() as session:
        reclaim_stale(session, now)
        reclaim_stale_auto_publish(session, now)
        enqueue_daily_syncs(session, now)
        enqueue_tieba_daily(session, now)
        enqueue_auto_publish_scans(session, client, now)
        session.commit()
        job = _claim_next_pending_job(session, now)
        if job is None and dispatch_due_auto_publish(session, client, now):
            job = _claim_next_pending_job(session, now)
        if job is None:
            session.commit()
            return False
        job_id = job.id
        job_type = job.type
        logger.info("job started job_id=%s type=%s", job_id, job_type)
        try:
            if job.type == "share":
                execute_share(session, client, job, sleeper=time.sleep, now=now)
            elif job.type == "sync":
                execute_sync(session, client, job, sleeper=time.sleep, now=now)
            elif job.type == "tieba_sync":
                execute_tieba_sync(session, client, job, sleeper=time.sleep, now=now)
            elif job.type == "weibo_post":
                execute_weibo_post(session, client, job, now=now)
            else:
                execute_job(session, client, job, sleeper=time.sleep, now=now)
            session.commit()
            logger.info(
                "job finished job_id=%s type=%s status=%s",
                job_id,
                job_type,
                job.status,
            )
        except Exception as error:
            session.rollback()
            try:
                stuck = session.get(Job, job_id)
                if stuck is not None and stuck.status == "running":
                    stuck.status = "failed"
                    stuck.error = (str(error).strip() or "worker 异常")[:500]
                    stuck.updated_at = now_utc()
                    session.commit()
            except Exception:
                session.rollback()
                logger.exception(
                    "job cleanup failed job_id=%s type=%s", job_id, job_type
                )
            logger.exception("job failed job_id=%s type=%s", job_id, job_type)
        return True


def main() -> None:
    settings = get_settings()
    setup_logging(settings.log_level)
    engine = make_engine(settings.database_url)
    if settings.auto_create_tables:
        Base.metadata.create_all(engine)
    session_factory = make_session_factory(engine)
    with session_factory() as session:
        ensure_admin(session, settings)
    client = httpx.Client()
    logger.info("worker ready")
    try:
        while True:
            worked = run_once(session_factory, client)
            if not worked:
                time.sleep(2)
    except KeyboardInterrupt:
        logger.info("worker shutdown requested")
    finally:
        client.close()
        logger.info("worker stopped")


if __name__ == "__main__":
    main()
