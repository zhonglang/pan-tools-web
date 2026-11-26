"""weibo_accounts cookie bind

Revision ID: 024_weibo_cookie
Revises: 023_weibo_accounts
Create Date: 2026-11-26
"""

from alembic import op
import sqlalchemy as sa

revision = "024_weibo_cookie"
down_revision = "023_weibo_accounts"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("DELETE FROM weibo_accounts")
    op.alter_column(
        "weibo_accounts",
        "access_token_ciphertext",
        new_column_name="cookie_ciphertext",
        existing_type=sa.Text(),
        existing_nullable=False,
    )
    op.drop_column("weibo_accounts", "expires_at")


def downgrade():
    op.add_column(
        "weibo_accounts",
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.alter_column(
        "weibo_accounts",
        "cookie_ciphertext",
        new_column_name="access_token_ciphertext",
        existing_type=sa.Text(),
        existing_nullable=False,
    )
