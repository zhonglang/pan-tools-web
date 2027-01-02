"""weibo auto publish blacklist prefixes

Revision ID: 030_weibo_auto_publish_blacklist
Revises: 029_weibo_auto_publish_active_uq
Create Date: 2027-01-02
"""

from alembic import op
import sqlalchemy as sa

revision = "030_weibo_auto_publish_blacklist"
down_revision = "029_weibo_auto_publish_active_uq"
branch_labels = None
depends_on = None

TABLE_NAME = "weibo_auto_publish_configs"
COLUMN_NAME = "blacklist_prefixes_json"


def upgrade():
    conn = op.get_bind()
    inspector = sa.inspect(conn)
    if not inspector.has_table(TABLE_NAME):
        return
    existing = {col["name"] for col in inspector.get_columns(TABLE_NAME)}
    if COLUMN_NAME in existing:
        return
    op.add_column(
        TABLE_NAME,
        sa.Column(
            COLUMN_NAME,
            sa.Text(),
            nullable=False,
            server_default="[]",
        ),
    )


def downgrade():
    conn = op.get_bind()
    inspector = sa.inspect(conn)
    if not inspector.has_table(TABLE_NAME):
        return
    existing = {col["name"] for col in inspector.get_columns(TABLE_NAME)}
    if COLUMN_NAME in existing:
        op.drop_column(TABLE_NAME, COLUMN_NAME)
