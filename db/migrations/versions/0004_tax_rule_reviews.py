"""этап 7: очередь изменений налогового законодательства (tax_rule_reviews)

Revision ID: 0004
Revises: 0003
Create Date: 2026-11-19 10:00:00.000000
"""
from alembic import op
import sqlalchemy as sa


revision = '0004'
down_revision = '0003'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        'tax_rule_reviews',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('kind', sa.String(length=8), nullable=False),
        sa.Column('ref', sa.String(length=64), nullable=False),
        sa.Column('number', sa.String(length=64), nullable=True),
        sa.Column('title', sa.Text(), nullable=False),
        sa.Column('published_on', sa.Date(), nullable=True),
        sa.Column('url', sa.String(length=512), nullable=True),
        sa.Column('status', sa.String(length=16), nullable=False, server_default='new'),
        sa.Column('reviewer', sa.String(length=320), nullable=True),
        sa.Column('note', sa.Text(), nullable=True),
        sa.Column('reviewed_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('kind', 'ref', name='uq_tax_review_ref'),
    )
    op.create_index('ix_tax_rule_reviews_published_on', 'tax_rule_reviews', ['published_on'])
    op.create_index('ix_tax_rule_reviews_status', 'tax_rule_reviews', ['status'])


def downgrade() -> None:
    op.drop_index('ix_tax_rule_reviews_status', table_name='tax_rule_reviews')
    op.drop_index('ix_tax_rule_reviews_published_on', table_name='tax_rule_reviews')
    op.drop_table('tax_rule_reviews')
