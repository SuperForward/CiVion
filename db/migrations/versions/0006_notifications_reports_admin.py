"""этап 10: уведомления, отчёты, отключение аккаунта, тур

Revision ID: 0006
Revises: 0005
Create Date: 2026-11-19 18:00:00.000000
"""
from alembic import op
import sqlalchemy as sa


revision = '0006'
down_revision = '0005'
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table('users') as b:
        b.add_column(sa.Column('is_active', sa.Boolean(), nullable=False, server_default=sa.true()))
        b.add_column(sa.Column('tour_done_at', sa.DateTime(timezone=True), nullable=True))
    op.create_table(
        'notification_prefs',
        sa.Column('user_id', sa.Integer(), nullable=False),
        sa.Column('channels', sa.JSON(), nullable=False),
        sa.Column('frequency', sa.String(length=16), nullable=False),
        sa.Column('quiet_from', sa.String(length=5), nullable=True),
        sa.Column('quiet_to', sa.String(length=5), nullable=True),
        sa.Column('tz_offset_min', sa.Integer(), nullable=False, server_default='180'),
        sa.Column('kinds', sa.JSON(), nullable=False),
        sa.Column('telegram_chat_id', sa.String(length=32), nullable=True),
        sa.Column('telegram_code_hash', sa.String(length=64), nullable=True),
        sa.Column('telegram_code_expires', sa.DateTime(timezone=True), nullable=True),
        sa.Column('last_digest_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(['user_id'], ['users.id'], ondelete='CASCADE'),
        sa.PrimaryKeyConstraint('user_id'),
    )
    op.create_index('ix_notification_prefs_telegram_code_hash', 'notification_prefs', ['telegram_code_hash'])
    op.create_table(
        'notification_deliveries',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('user_id', sa.Integer(), nullable=False),
        sa.Column('alert_id', sa.Integer(), nullable=True),
        sa.Column('channel', sa.String(length=16), nullable=False),
        sa.Column('status', sa.String(length=16), nullable=False),
        sa.Column('mode', sa.String(length=16), nullable=False),
        sa.Column('dedupe_key', sa.String(length=64), nullable=True),
        sa.Column('at', sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(['user_id'], ['users.id'], ondelete='CASCADE'),
        sa.ForeignKeyConstraint(['alert_id'], ['alerts.id'], ondelete='CASCADE'),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('alert_id', 'user_id', 'channel', name='uq_deliv_alert_channel'),
    )
    op.create_index('ix_notification_deliveries_user_id', 'notification_deliveries', ['user_id'])
    op.create_index('ix_notification_deliveries_dedupe_key', 'notification_deliveries', ['dedupe_key'])
    op.create_index('ix_deliv_user_channel_at', 'notification_deliveries', ['user_id', 'channel', 'at'])
    op.create_table(
        'reports',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('business_id', sa.Integer(), nullable=False),
        sa.Column('period', sa.Date(), nullable=False),
        sa.Column('status', sa.String(length=16), nullable=False),
        sa.Column('filename', sa.String(length=255), nullable=True),
        sa.Column('size_bytes', sa.Integer(), nullable=True),
        sa.Column('pages', sa.Integer(), nullable=True),
        sa.Column('error', sa.Text(), nullable=True),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('finished_at', sa.DateTime(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(['business_id'], ['businesses.id'], ondelete='CASCADE'),
        sa.PrimaryKeyConstraint('id'),
    )
    op.create_index('ix_reports_business_id', 'reports', ['business_id'])
    # быстрые выборки для уведомлений и админки
    op.create_index('ix_alerts_created_at', 'alerts', ['created_at'])
    op.create_index('ix_audit_log_at', 'audit_log', ['at'])


def downgrade() -> None:
    op.drop_index('ix_audit_log_at', table_name='audit_log')
    op.drop_index('ix_alerts_created_at', table_name='alerts')
    op.drop_index('ix_reports_business_id', table_name='reports')
    op.drop_table('reports')
    op.drop_index('ix_deliv_user_channel_at', table_name='notification_deliveries')
    op.drop_table('notification_deliveries')
    op.drop_index('ix_notification_prefs_telegram_code_hash', table_name='notification_prefs')
    op.drop_table('notification_prefs')
    with op.batch_alter_table('users') as b:
        b.drop_column('tour_done_at')
        b.drop_column('is_active')
