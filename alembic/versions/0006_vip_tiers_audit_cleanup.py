"""vip setup 3-tier column, security_audit_reports table, ghost agents cleanup, and superadmin hygiene

Revision ID: 0006_vip_tiers_security_audit
Revises: 0005_onboarding_paywall_vip
Create Date: 2026-12-23
"""
from alembic import op

revision = "0006_vip_tiers_security_audit"
down_revision = "0005_onboarding_paywall_vip"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        """
        ALTER TABLE tenants ADD COLUMN IF NOT EXISTS vip_setup_tier TEXT NOT NULL DEFAULT 'none';

        CREATE TABLE IF NOT EXISTS security_audit_reports (
            id SERIAL PRIMARY KEY,
            triggered_by TEXT NOT NULL DEFAULT 'cron',
            overall_status TEXT NOT NULL DEFAULT 'PASS',
            critical_count INTEGER NOT NULL DEFAULT 0,
            high_count INTEGER NOT NULL DEFAULT 0,
            medium_count INTEGER NOT NULL DEFAULT 0,
            findings_json JSONB NOT NULL DEFAULT '[]'::jsonb,
            metrics_json JSONB NOT NULL DEFAULT '{}'::jsonb,
            created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
        );
        CREATE INDEX IF NOT EXISTS idx_sec_audit_created ON security_audit_reports (id DESC);

        -- Limpia agentes plantilla sin configurar creados antes de la migración 0005 (corrige contador fantasma "2 activas")
        DELETE FROM agents
        WHERE tenant_id <> 'algorithm'
          AND channel_account_id = ''
          AND encrypted_token = ''
          AND agent_name IN ('Asistente Comercial WhatsApp', 'Agente Seguimiento Email');

        -- Higiene de Superadmin: revoca is_superadmin a cualquier correo distinto al dueño oficial
        UPDATE users
        SET is_superadmin = FALSE
        WHERE lower(email) <> 'useruniverse5@gmail.com';

        UPDATE users
        SET is_superadmin = TRUE
        WHERE lower(email) = 'useruniverse5@gmail.com';
        """
    )


def downgrade() -> None:
    op.execute(
        """
        DROP TABLE IF EXISTS security_audit_reports;
        ALTER TABLE tenants DROP COLUMN IF EXISTS vip_setup_tier;
        """
    )
