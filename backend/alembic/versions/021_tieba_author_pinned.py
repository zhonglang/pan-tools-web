"""tieba author pinned flag

Revision ID: 021_tieba_author_pinned
Revises: 020_tieba_post_meta
Create Date: 2026-11-16
"""

from alembic import op
import sqlalchemy as sa

revision = "021_tieba_author_pinned"
down_revision = "020_tieba_post_meta"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column(
        "tieba_authors",
        sa.Column("pinned", sa.Boolean(), nullable=False, server_default=sa.false()),
    )


def downgrade():
    op.drop_column("tieba_authors", "pinned")
