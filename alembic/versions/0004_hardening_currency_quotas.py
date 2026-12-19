"""hardening session_version, multi-currency, timezone, widget origins and AI quotas

Revision ID: 0004_hardening_currency_quotas
Revises: 0003_inventory_and_rbac
Create Date: 2026-12-19
"""
from alembic import op

revision = "0004_hardening_currency_quotas"
down_revision = "0003_inventory_and_rbac"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        """
        ALTER TABLE tenants ADD COLUMN IF NOT EXISTS default_currency CHAR(3) NOT NULL DEFAULT 'MXN';
        ALTER TABLE tenants ADD COLUMN IF NOT EXISTS billing_currency CHAR(3) NOT NULL DEFAULT 'MXN';
        ALTER TABLE tenants ADD COLUMN IF NOT EXISTS timezone TEXT NOT NULL DEFAULT 'America/Mexico_City';
        ALTER TABLE tenants ADD COLUMN IF NOT EXISTS overage_mode TEXT NOT NULL DEFAULT 'pay_as_you_go';
        ALTER TABLE tenants ADD COLUMN IF NOT EXISTS monthly_quota_override INTEGER;
        ALTER TABLE tenants ADD COLUMN IF NOT EXISTS allowed_widget_origins TEXT NOT NULL DEFAULT '';
        ALTER TABLE tenants ADD COLUMN IF NOT EXISTS quota_alert_sent_month TEXT NOT NULL DEFAULT '';

        ALTER TABLE users ADD COLUMN IF NOT EXISTS session_version INTEGER NOT NULL DEFAULT 1;
        """
    )


def downgrade() -> None:
    op.execute(
        """
        ALTER TABLE users DROP COLUMN IF EXISTS session_version;
        ALTER TABLE tenants DROP COLUMN IF EXISTS quota_alert_sent_month;
        ALTER TABLE tenants DROP COLUMN IF EXISTS allowed_widget_origins;
        ALTER TABLE tenants DROP COLUMN IF EXISTS monthly_quota_override;
        ALTER TABLE tenants DROP COLUMN IF EXISTS overage_mode;
        ALTER TABLE tenants DROP COLUMN IF EXISTS timezone;
        ALTER TABLE tenants DROP COLUMN IF EXISTS billing_currency;
        ALTER TABLE tenants DROP COLUMN IF EXISTS default_currency;
        """
    )