"""weibo_accounts for oauth multi-post

Revision ID: 023_weibo_accounts
Revises: 022_library_xunlei_url_backup
Create Date: 2026-11-26
"""

from alembic import op
import sqlalchemy as sa

revision = "023_weibo_accounts"
down_revision = "022_library_xunlei_url_backup"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "weibo_accounts",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("user_id", sa.Integer(), sa.ForeignKey("users.id"), nullable=False),
        sa.Column("weibo_uid", sa.String(length=64), nullable=False),
        sa.Column("screen_name", sa.String(length=256), nullable=False, server_default=""),
        sa.Column("avatar_url", sa.String(length=1024), nullable=True),
        sa.Column("access_token_ciphertext", sa.Text(), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("status", sa.String(length=16), nullable=False, server_default="valid"),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("user_id", "weibo_uid", name="uq_weibo_accounts_user_uid"),
    )
    op.create_index("ix_weibo_accounts_user_id", "weibo_accounts", ["user_id"])


def downgrade():
    op.drop_index("ix_weibo_accounts_user_id", table_name="weibo_accounts")
    op.drop_table("weibo_accounts")
