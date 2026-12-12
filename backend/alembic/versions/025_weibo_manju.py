"""app_settings and weibo_manju_runs

Revision ID: 025_weibo_manju
Revises: 024_weibo_cookie
Create Date: 2026-11-26
"""

from alembic import op
import sqlalchemy as sa

revision = "025_weibo_manju"
down_revision = "024_weibo_cookie"
branch_labels = None
depends_on = None


def upgrade():
    conn = op.get_bind()
    if not conn.execute(
        sa.text("SELECT to_regclass('public.app_settings') IS NOT NULL")
    ).scalar():
        op.create_table(
            "app_settings",
            sa.Column("key", sa.String(length=64), primary_key=True),
            sa.Column("value", sa.Text(), nullable=False, server_default=""),
        )
    if not conn.execute(
        sa.text("SELECT to_regclass('public.weibo_manju_runs') IS NOT NULL")
    ).scalar():
        op.create_table(
            "weibo_manju_runs",
            sa.Column("id", sa.Integer(), primary_key=True),
            sa.Column(
                "user_id", sa.Integer(), sa.ForeignKey("users.id"), nullable=False
            ),
            sa.Column(
                "job_id", sa.Integer(), sa.ForeignKey("jobs.id"), nullable=True
            ),
            sa.Column(
                "title", sa.String(length=512), nullable=False, server_default=""
            ),
            sa.Column("code", sa.String(length=64), nullable=True),
            sa.Column(
                "tieba_title",
                sa.String(length=512),
                nullable=False,
                server_default="",
            ),
            sa.Column("tieba_body", sa.Text(), nullable=False, server_default=""),
            sa.Column(
                "weibo_texts_json", sa.Text(), nullable=False, server_default="[]"
            ),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        )
    op.execute(
        "CREATE INDEX IF NOT EXISTS ix_weibo_manju_runs_user_id "
        "ON weibo_manju_runs (user_id)"
    )
    op.execute(
        "CREATE INDEX IF NOT EXISTS ix_weibo_manju_runs_job_id "
        "ON weibo_manju_runs (job_id)"
    )


def downgrade():
    op.execute("DROP INDEX IF EXISTS ix_weibo_manju_runs_job_id")
    op.execute("DROP INDEX IF EXISTS ix_weibo_manju_runs_user_id")
    op.drop_table("weibo_manju_runs")
    op.drop_table("app_settings")
