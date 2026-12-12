"""weibo manju image source from pan

Revision ID: 026_weibo_manju_image_source
Revises: 025_weibo_manju
Create Date: 2026-11-30
"""

from alembic import op
import sqlalchemy as sa

revision = "026_weibo_manju_image_source"
down_revision = "025_weibo_manju"
branch_labels = None
depends_on = None


def upgrade():
    conn = op.get_bind()
    if conn.execute(
        sa.text("SELECT to_regclass('public.weibo_manju_image_sources') IS NOT NULL")
    ).scalar():
        return
    op.create_table(
        "weibo_manju_image_sources",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column(
            "user_id", sa.Integer(), sa.ForeignKey("users.id"), nullable=False, index=True
        ),
        sa.Column(
            "account_id", sa.Integer(), sa.ForeignKey("pan_accounts.id"), nullable=False
        ),
        sa.Column("directory", sa.String(length=1024), nullable=False),
        sa.Column("label", sa.String(length=512), nullable=False, server_default=""),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("user_id"),
    )


def downgrade():
    op.drop_table("weibo_manju_image_sources")
