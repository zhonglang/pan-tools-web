"""tieba post forum/reply/published meta

Revision ID: 020_tieba_post_meta
Revises: 019_tieba_views
Create Date: 2026-11-16
"""

from alembic import op
import sqlalchemy as sa

revision = "020_tieba_post_meta"
down_revision = "019_tieba_views"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column(
        "tieba_posts",
        sa.Column("forum_name", sa.String(length=256), nullable=False, server_default=""),
    )
    op.add_column(
        "tieba_posts",
        sa.Column("reply_count", sa.Integer(), nullable=False, server_default="0"),
    )
    op.add_column(
        "tieba_posts",
        sa.Column("published_at", sa.DateTime(timezone=True), nullable=True),
    )


def downgrade():
    op.drop_column("tieba_posts", "published_at")
    op.drop_column("tieba_posts", "reply_count")
    op.drop_column("tieba_posts", "forum_name")
