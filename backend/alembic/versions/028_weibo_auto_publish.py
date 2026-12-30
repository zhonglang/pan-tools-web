"""weibo auto publish configs and dispatches

Revision ID: 028_weibo_auto_publish
Revises: 027_tieba_accounts
Create Date: 2026-12-30
"""

from alembic import op
import sqlalchemy as sa

revision = "028_weibo_auto_publish"
down_revision = "027_tieba_accounts"
branch_labels = None
depends_on = None


def upgrade():
    conn = op.get_bind()
    if not conn.execute(
        sa.text("SELECT to_regclass('public.weibo_auto_publish_configs') IS NOT NULL")
    ).scalar():
        op.create_table(
            "weibo_auto_publish_configs",
            sa.Column("id", sa.Integer(), primary_key=True),
            sa.Column(
                "user_id",
                sa.Integer(),
                sa.ForeignKey("users.id"),
                nullable=False,
                index=True,
            ),
            sa.Column(
                "enabled",
                sa.Boolean(),
                nullable=False,
                server_default=sa.false(),
            ),
            sa.Column(
                "account_mode",
                sa.String(length=16),
                nullable=False,
                server_default="all",
            ),
            sa.Column(
                "weibo_account_ids_json",
                sa.Text(),
                nullable=False,
                server_default="[]",
            ),
            sa.Column(
                "auto_comment",
                sa.Boolean(),
                nullable=False,
                server_default=sa.true(),
            ),
            sa.Column(
                "auto_tieba",
                sa.Boolean(),
                nullable=False,
                server_default=sa.false(),
            ),
            sa.Column("tieba_account_id", sa.Integer(), nullable=True),
            sa.Column(
                "tieba_forum",
                sa.String(length=256),
                nullable=False,
                server_default="",
            ),
            sa.Column(
                "scan_interval_minutes",
                sa.Integer(),
                nullable=False,
                server_default="60",
            ),
            sa.Column(
                "post_interval_minutes",
                sa.Integer(),
                nullable=False,
                server_default="10",
            ),
            sa.Column("last_scanned_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
            sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
            sa.UniqueConstraint("user_id", name="uq_weibo_auto_publish_configs_user"),
        )

    if not conn.execute(
        sa.text("SELECT to_regclass('public.weibo_auto_publish_dispatches') IS NOT NULL")
    ).scalar():
        op.create_table(
            "weibo_auto_publish_dispatches",
            sa.Column("id", sa.Integer(), primary_key=True),
            sa.Column(
                "user_id",
                sa.Integer(),
                sa.ForeignKey("users.id"),
                nullable=False,
                index=True,
            ),
            sa.Column(
                "library_item_id",
                sa.Integer(),
                sa.ForeignKey("library_items.id", ondelete="SET NULL"),
                nullable=True,
            ),
            sa.Column("prefix", sa.String(length=16), nullable=False),
            sa.Column(
                "publish_date", sa.String(length=10), nullable=False, index=True
            ),
            sa.Column("dedup_key", sa.String(length=64), nullable=False),
            sa.Column(
                "title_snapshot",
                sa.String(length=512),
                nullable=False,
                server_default="",
            ),
            sa.Column(
                "status",
                sa.String(length=16),
                nullable=False,
                server_default="pending",
                index=True,
            ),
            sa.Column(
                "scheduled_at", sa.DateTime(timezone=True), nullable=False, index=True
            ),
            sa.Column(
                "job_id",
                sa.Integer(),
                sa.ForeignKey("jobs.id", ondelete="SET NULL"),
                nullable=True,
            ),
            sa.Column("error", sa.Text(), nullable=True),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
            sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        )

    op.execute(
        "CREATE INDEX IF NOT EXISTS ix_weibo_auto_publish_dispatches_queue "
        "ON weibo_auto_publish_dispatches (user_id, status, scheduled_at)"
    )
    op.execute(
        "CREATE INDEX IF NOT EXISTS ix_weibo_auto_publish_dispatches_dedup "
        "ON weibo_auto_publish_dispatches (user_id, library_item_id, dedup_key)"
    )


def downgrade():
    op.execute("DROP INDEX IF EXISTS ix_weibo_auto_publish_dispatches_dedup")
    op.execute("DROP INDEX IF EXISTS ix_weibo_auto_publish_dispatches_queue")
    op.drop_table("weibo_auto_publish_dispatches")
    op.drop_table("weibo_auto_publish_configs")
