"""weibo auto publish active dispatch unique index

Revision ID: 029_weibo_auto_publish_active_uq
Revises: 028_weibo_auto_publish
Create Date: 2026-12-30
"""

from alembic import op
import sqlalchemy as sa

revision = "029_weibo_auto_publish_active_uq"
down_revision = "028_weibo_auto_publish"
branch_labels = None
depends_on = None

INDEX_NAME = "uq_weibo_auto_publish_dispatches_active"
TABLE_NAME = "weibo_auto_publish_dispatches"
WHERE_SQL = (
    "library_item_id IS NOT NULL AND status IN ('pending', 'running', 'sent')"
)


def upgrade():
    conn = op.get_bind()
    inspector = sa.inspect(conn)
    if not inspector.has_table(TABLE_NAME):
        return
    existing = {idx["name"] for idx in inspector.get_indexes(TABLE_NAME)}
    if INDEX_NAME in existing:
        return
    op.create_index(
        INDEX_NAME,
        TABLE_NAME,
        ["user_id", "library_item_id", "dedup_key"],
        unique=True,
        postgresql_where=sa.text(WHERE_SQL),
        sqlite_where=sa.text(WHERE_SQL),
    )


def downgrade():
    conn = op.get_bind()
    inspector = sa.inspect(conn)
    if not inspector.has_table(TABLE_NAME):
        return
    existing = {idx["name"] for idx in inspector.get_indexes(TABLE_NAME)}
    if INDEX_NAME in existing:
        op.drop_index(INDEX_NAME, table_name=TABLE_NAME)
