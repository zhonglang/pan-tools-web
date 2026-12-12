"""tieba posting accounts

Revision ID: 027_tieba_accounts
Revises: 026_weibo_manju_image_source
Create Date: 2026-11-30
"""

from alembic import op
import sqlalchemy as sa

revision = "027_tieba_accounts"
down_revision = "026_weibo_manju_image_source"
branch_labels = None
depends_on = None


def upgrade():
    conn = op.get_bind()
    if conn.execute(
        sa.text("SELECT to_regclass('public.tieba_accounts') IS NOT NULL")
    ).scalar():
        return
    op.create_table(
        "tieba_accounts",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column(
            "user_id", sa.Integer(), sa.ForeignKey("users.id"), nullable=False, index=True
        ),
        sa.Column("tieba_uid", sa.String(length=64), nullable=False),
        sa.Column("screen_name", sa.String(length=256), nullable=False, server_default=""),
        sa.Column("avatar_url", sa.String(length=1024), nullable=True),
        sa.Column("cookie_ciphertext", sa.Text(), nullable=False),
        sa.Column("status", sa.String(length=16), nullable=False, server_default="valid"),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("user_id", "tieba_uid", name="uq_tieba_accounts_user_uid"),
    )


def downgrade():
    op.drop_table("tieba_accounts")
