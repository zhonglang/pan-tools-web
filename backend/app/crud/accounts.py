from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from app.models import (
    AccountStatDay,
    DownloadTask,
    Job,
    JobItem,
    LibrarySyncSource,
    LinkedRenameMember,
    PanAccount,
    ShareLink,
    ShareStatSnapshot,
    UploadTask,
)


def get_for_user(session: Session, user_id: int, account_id: int) -> PanAccount | None:
    return session.scalar(
        select(PanAccount).where(
            PanAccount.id == account_id, PanAccount.user_id == user_id
        )
    )


def list_for_user(session: Session, user_id: int) -> list[PanAccount]:
    return list(
        session.scalars(
            select(PanAccount)
            .where(PanAccount.user_id == user_id)
            .order_by(PanAccount.id)
        ).all()
    )


def list_baidu(session: Session, user_id: int) -> list[PanAccount]:
    return list(
        session.scalars(
            select(PanAccount).where(
                PanAccount.user_id == user_id, PanAccount.provider == "baidu"
            )
        ).all()
    )


def list_drives(session: Session, user_id: int) -> list[PanAccount]:
    return list(
        session.scalars(
            select(PanAccount)
            .where(
                PanAccount.user_id == user_id,
                PanAccount.provider.in_(("baidu", "quark", "xunlei")),
            )
            .order_by(PanAccount.id)
        ).all()
    )


def count_valid(session: Session, user_id: int, provider: str) -> int:
    count = session.scalar(
        select(func.count())
        .select_from(PanAccount)
        .where(
            PanAccount.user_id == user_id,
            PanAccount.provider == provider,
            PanAccount.status == "valid",
        )
    )
    return int(count or 0)


def count_valid_baidu(session: Session, user_id: int) -> int:
    return count_valid(session, user_id, "baidu")


def add(session: Session, account: PanAccount) -> PanAccount:
    session.add(account)
    session.commit()
    session.refresh(account)
    return account


def delete_for_user(session: Session, user_id: int, account_id: int) -> bool:
    account = get_for_user(session, user_id, account_id)
    if account is None:
        return False
    job_ids = list(
        session.scalars(select(Job.id).where(Job.account_id == account_id)).all()
    )
    if job_ids:
        session.execute(delete(JobItem).where(JobItem.job_id.in_(job_ids)))
    session.execute(
        delete(ShareStatSnapshot).where(ShareStatSnapshot.account_id == account_id)
    )
    session.execute(delete(ShareLink).where(ShareLink.account_id == account_id))
    session.execute(
        delete(AccountStatDay).where(AccountStatDay.account_id == account_id)
    )
    session.execute(delete(Job).where(Job.account_id == account_id))
    session.execute(delete(DownloadTask).where(DownloadTask.account_id == account_id))
    session.execute(delete(UploadTask).where(UploadTask.account_id == account_id))
    session.execute(
        delete(LinkedRenameMember).where(LinkedRenameMember.account_id == account_id)
    )
    session.execute(
        delete(LibrarySyncSource).where(LibrarySyncSource.account_id == account_id)
    )
    session.delete(account)
    session.commit()
    return True
