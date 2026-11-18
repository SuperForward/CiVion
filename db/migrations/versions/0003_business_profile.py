"""этап 5: регион и онбординг бизнеса, остаток денег, мета загрузок, уникальность файла по бизнесу

Revision ID: 0003
Revises: 0002
Create Date: 2026-11-18 22:00:00.000000
"""
from alembic import op
import sqlalchemy as sa


revision = '0003'
down_revision = '0002'
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table('businesses', schema=None) as b:
        b.add_column(sa.Column('region_code', sa.String(length=8), nullable=True))
        b.add_column(sa.Column('onboarding', sa.JSON(), nullable=False, server_default='{}'))
        b.add_column(sa.Column('is_demo', sa.Boolean(), nullable=False, server_default=sa.false()))
    with op.batch_alter_table('business_profile', schema=None) as b:
        b.add_column(sa.Column('cash_balance', sa.Numeric(precision=18, scale=2), nullable=True))
        b.add_column(sa.Column('cash_balance_at', sa.Date(), nullable=True))
        b.add_column(sa.Column('avg_check', sa.Numeric(precision=18, scale=2), nullable=True))
    with op.batch_alter_table('uploads', schema=None) as b:
        b.add_column(sa.Column('meta', sa.JSON(), nullable=False, server_default='{}'))
        b.add_column(sa.Column('size_bytes', sa.Integer(), nullable=False, server_default='0'))
        b.create_unique_constraint('uq_upload_business_sha', ['business_id', 'sha256'])


def downgrade() -> None:
    with op.batch_alter_table('uploads', schema=None) as b:
        b.drop_constraint('uq_upload_business_sha', type_='unique')
        b.drop_column('size_bytes')
        b.drop_column('meta')
    with op.batch_alter_table('business_profile', schema=None) as b:
        b.drop_column('avg_check')
        b.drop_column('cash_balance_at')
        b.drop_column('cash_balance')
    with op.batch_alter_table('businesses', schema=None) as b:
        b.drop_column('is_demo')
        b.drop_column('onboarding')
        b.drop_column('region_code')
