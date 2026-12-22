"""onboarding fields, paywall defaults, vip setup tracking, and superadmin flag

Revision ID: 0005_onboarding_paywall_vip
Revises: 0004_hardening_currency_quotas
Create Date: 2026-12-23
"""
from alembic import op

revision = "0005_onboarding_paywall_vip"
down_revision = "0004_hardening_currency_quotas"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        """
        ALTER TABLE tenants ADD COLUMN IF NOT EXISTS onboarding_completed BOOLEAN NOT NULL DEFAULT FALSE;
        ALTER TABLE tenants ADD COLUMN IF NOT EXISTS industry TEXT NOT NULL DEFAULT '';
        ALTER TABLE tenants ADD COLUMN IF NOT EXISTS country TEXT NOT NULL DEFAULT 'MX';
        ALTER TABLE tenants ADD COLUMN IF NOT EXISTS contact_phone TEXT NOT NULL DEFAULT '';
        ALTER TABLE tenants ADD COLUMN IF NOT EXISTS team_size TEXT NOT NULL DEFAULT '';
        ALTER TABLE tenants ADD COLUMN IF NOT EXISTS primary_goal TEXT NOT NULL DEFAULT '';
        ALTER TABLE tenants ADD COLUMN IF NOT EXISTS vip_setup_status TEXT NOT NULL DEFAULT 'none';
        ALTER TABLE tenants ADD COLUMN IF NOT EXISTS vip_setup_paid_at TIMESTAMPTZ;
        ALTER TABLE tenants ADD COLUMN IF NOT EXISTS vip_setup_notes TEXT NOT NULL DEFAULT '';

        ALTER TABLE users ADD COLUMN IF NOT EXISTS is_superadmin BOOLEAN NOT NULL DEFAULT FALSE;

        -- Marca la cuenta matriz y tenants con suscripción activa como onboarding completado
        UPDATE tenants
        SET onboarding_completed = TRUE,
            subscription_status = 'active'
        WHERE tenant_id = 'algorithm';

        UPDATE tenants
        SET onboarding_completed = TRUE
        WHERE subscription_status IN ('active', 'trialing');

        -- Cuentas en trial antiguo sin suscripción activa pasan a modo exploración sin plan (none/inactive)
        UPDATE tenants
        SET plan_tier = 'none',
            subscription_status = 'inactive'
        WHERE tenant_id <> 'algorithm'
          AND subscription_status = 'trial'
          AND plan_tier = 'trial';
        """
    )


def downgrade() -> None:
    op.execute(
        """
        ALTER TABLE users DROP COLUMN IF EXISTS is_superadmin;
        ALTER TABLE tenants DROP COLUMN IF EXISTS vip_setup_notes;
        ALTER TABLE tenants DROP COLUMN IF EXISTS vip_setup_paid_at;
        ALTER TABLE tenants DROP COLUMN IF EXISTS vip_setup_status;
        ALTER TABLE tenants DROP COLUMN IF EXISTS primary_goal;
        ALTER TABLE tenants DROP COLUMN IF EXISTS team_size;
        ALTER TABLE tenants DROP COLUMN IF EXISTS contact_phone;
        ALTER TABLE tenants DROP COLUMN IF EXISTS country;
        ALTER TABLE tenants DROP COLUMN IF EXISTS industry;
        ALTER TABLE tenants DROP COLUMN IF EXISTS onboarding_completed;
        """
    )
