import time

import httpx
from sqlalchemy import select

from app.services.bootstrap import ensure_admin
from app.core.config import get_settings
from app.core.database import Base, make_engine, make_session_factory
from app.core.deps import now_utc
from app.models import Job
from app.services.shares import execute_share
from app.services.stats import enqueue_daily_syncs, execute_sync
from app.services.tieba import enqueue_tieba_daily, execute_tieba_sync
from app.services.transfers import execute_job, reclaim_stale
from app.services.weibo import execute_weibo_post

JOB_TYPES = ("transfer", "share", "sync", "tieba_sync", "weibo_post")


def run_once(session_factory, client: httpx.Client) -> bool:
    now = now_utc()
    with session_factory() as session:
        reclaim_stale(session, now)
        enqueue_daily_syncs(session, now)
        enqueue_tieba_daily(session, now)
        job = session.scalar(
            select(Job)
            .where(Job.type.in_(JOB_TYPES), Job.status == "running")
            .order_by(Job.id)
        )
        if job is None:
            job = session.scalar(
                select(Job)
                .where(Job.type.in_(JOB_TYPES), Job.status == "pending")
                .order_by(Job.id)
            )
        if job is None:
            session.commit()
            return False
        job_id = job.id
        job_type = job.type
        print(f"[worker] start job={job_id} type={job_type}", flush=True)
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
            print(
                f"[worker] done job={job_id} type={job_type} status={job.status}",
                flush=True,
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
            print(f"[worker] crash job={job_id}: {error!r}", flush=True)
        return True


def main() -> None:
    settings = get_settings()
    engine = make_engine(settings.database_url)
    if settings.auto_create_tables:
        Base.metadata.create_all(engine)
    session_factory = make_session_factory(engine)
    with session_factory() as session:
        ensure_admin(session, settings)
    client = httpx.Client()
    print("[worker] ready", flush=True)
    try:
        while True:
            worked = run_once(session_factory, client)
            if not worked:
                time.sleep(2)
    finally:
        client.close()


if __name__ == "__main__":
    main()
