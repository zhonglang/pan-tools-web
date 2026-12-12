"""library_items xunlei_url_backup

Revision ID: 022_library_xunlei_url_backup
Revises: 021_tieba_author_pinned
Create Date: 2026-11-17
"""

from alembic import op
import sqlalchemy as sa

revision = "022_library_xunlei_url_backup"
down_revision = "021_tieba_author_pinned"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column(
        "library_items",
        sa.Column("xunlei_url_backup", sa.Text(), nullable=False, server_default=""),
    )


def downgrade():
    op.drop_column("library_items", "xunlei_url_backup")
