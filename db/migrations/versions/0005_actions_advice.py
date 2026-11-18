"""этап 9: расширение таблицы actions (категория, срочность, объяснение, отложить, причина)

Revision ID: 0005
Revises: 0004
Create Date: 2026-11-19 14:00:00.000000
"""
from alembic import op
import sqlalchemy as sa


revision = '0005'
down_revision = '0004'
branch_labels = None
depends_on = None

COLS = [
    ('category', sa.String(length=32)), ('urgency', sa.String(length=16)), ('text', sa.Text()),
    ('effect_low', sa.Numeric(18, 2)), ('effect_high', sa.Numeric(18, 2)), ('priority', sa.Float()),
    ('confidence', sa.Float()), ('explanation', sa.JSON()), ('snoozed_until', sa.Date()),
    ('status_reason', sa.Text()), ('created_at', sa.DateTime(timezone=True)), ('updated_at', sa.DateTime(timezone=True)),
    ('closed_at', sa.DateTime(timezone=True)),
]


def upgrade() -> None:
    with op.batch_alter_table('actions') as b:
        for name, typ in COLS:
            b.add_column(sa.Column(name, typ, nullable=True))
    op.create_index('ix_actions_business_status', 'actions', ['business_id', 'status'])


def downgrade() -> None:
    op.drop_index('ix_actions_business_status', table_name='actions')
    with op.batch_alter_table('actions') as b:
        for name, _ in reversed(COLS):
            b.drop_column(name)
