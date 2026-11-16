"""tieba views monitoring tables

Revision ID: 019_tieba_views
Revises: 018_linked_rename_groups
Create Date: 2026-11-16
"""

from alembic import op
import sqlalchemy as sa

revision = "019_tieba_views"
down_revision = "018_linked_rename_groups"
branch_labels = None
depends_on = None


def upgrade():
    op.alter_column(
        "jobs",
        "account_id",
        existing_type=sa.Integer(),
        nullable=True,
    )
    op.create_table(
        "tieba_authors",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("user_id", sa.Integer(), sa.ForeignKey("users.id"), nullable=False),
        sa.Column("tieba_uid", sa.String(length=64), nullable=False),
        sa.Column("name", sa.String(length=256), nullable=False, server_default=""),
        sa.Column("home_url", sa.String(length=1024), nullable=False, server_default=""),
        sa.Column("avatar_url", sa.String(length=1024), nullable=True),
        sa.Column("last_synced_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("user_id", "tieba_uid", name="uq_tieba_authors_user_uid"),
    )
    op.create_index("ix_tieba_authors_user_id", "tieba_authors", ["user_id"])
    op.create_table(
        "tieba_posts",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column(
            "author_id",
            sa.Integer(),
            sa.ForeignKey("tieba_authors.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("tid", sa.String(length=32), nullable=False),
        sa.Column("title", sa.String(length=512), nullable=False, server_default=""),
        sa.Column("url", sa.String(length=1024), nullable=False, server_default=""),
        sa.Column("view_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("last_seen_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("author_id", "tid", name="uq_tieba_posts_author_tid"),
    )
    op.create_index("ix_tieba_posts_author_id", "tieba_posts", ["author_id"])
    op.create_table(
        "tieba_post_view_days",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column(
            "post_id",
            sa.Integer(),
            sa.ForeignKey("tieba_posts.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("stat_date", sa.Date(), nullable=False),
        sa.Column("view_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("post_id", "stat_date", name="uq_tieba_post_view_day"),
    )
    op.create_index("ix_tieba_post_view_days_post_id", "tieba_post_view_days", ["post_id"])


def downgrade():
    op.drop_index("ix_tieba_post_view_days_post_id", table_name="tieba_post_view_days")
    op.drop_table("tieba_post_view_days")
    op.drop_index("ix_tieba_posts_author_id", table_name="tieba_posts")
    op.drop_table("tieba_posts")
    op.drop_index("ix_tieba_authors_user_id", table_name="tieba_authors")
    op.drop_table("tieba_authors")
    op.alter_column(
        "jobs",
        "account_id",
        existing_type=sa.Integer(),
        nullable=False,
    )
