"""linked rename groups

Revision ID: 018_linked_rename_groups
Revises: 017_library_previous_episode
Create Date: 2026-11-08
"""

from alembic import op
import sqlalchemy as sa

revision = "018_linked_rename_groups"
down_revision = "017_library_previous_episode"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column(
        "linked_rename_members",
        sa.Column("group_order", sa.Integer(), nullable=False, server_default="0"),
    )


def downgrade():
    op.drop_column("linked_rename_members", "group_order")
