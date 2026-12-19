"""enterprise foundation: audit_logs and tenant RLS policies

Revision ID: 0001_enterprise_foundation
Revises:
Create Date: 2026-12-18
"""
from alembic import op

revision = "0001_enterprise_foundation"
down_revision = None
branch_labels = None
depends_on = None

TENANT_TABLES = [
    "agents",
    "funnels",
    "funnel_runs",
    "knowledge_docs",
    "conversations",
    "messages",
    "qualified_leads",
    "audit_logs",
]


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE IF NOT EXISTS audit_logs (
            id BIGSERIAL PRIMARY KEY,
            tenant_id TEXT NOT NULL REFERENCES tenants(tenant_id) ON DELETE CASCADE,
            actor_type TEXT NOT NULL DEFAULT 'user',
            actor_id TEXT NOT NULL DEFAULT '',
            actor_label TEXT NOT NULL DEFAULT '',
            action TEXT NOT NULL,
            entity_type TEXT NOT NULL DEFAULT '',
            entity_id TEXT NOT NULL DEFAULT '',
            ip_address TEXT NOT NULL DEFAULT '',
            before_data JSONB NOT NULL DEFAULT '{}'::jsonb,
            after_data JSONB NOT NULL DEFAULT '{}'::jsonb,
            created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
        );

        CREATE INDEX IF NOT EXISTS idx_audit_logs_tenant_time
            ON audit_logs (tenant_id, created_at DESC);
        CREATE INDEX IF NOT EXISTS idx_audit_logs_entity
            ON audit_logs (tenant_id, entity_type, entity_id);
        """
    )

    for tbl in TENANT_TABLES:
        op.execute(
            f"""
            DO $$
            BEGIN
                IF EXISTS (
                    SELECT 1 FROM information_schema.tables
                    WHERE table_schema = 'public' AND table_name = '{tbl}'
                ) THEN
                    ALTER TABLE {tbl} ENABLE ROW LEVEL SECURITY;
                    DROP POLICY IF EXISTS tenant_isolation_{tbl} ON {tbl};
                    CREATE POLICY tenant_isolation_{tbl} ON {tbl}
                        USING (
                            current_setting('app.current_tenant_id', true) IS NULL
                            OR current_setting('app.current_tenant_id', true) = ''
                            OR tenant_id = current_setting('app.current_tenant_id', true)
                        )
                        WITH CHECK (
                            current_setting('app.current_tenant_id', true) IS NULL
                            OR current_setting('app.current_tenant_id', true) = ''
                            OR tenant_id = current_setting('app.current_tenant_id', true)
                        );
                END IF;
            END $$;
            """
        )


def downgrade() -> None:
    for tbl in TENANT_TABLES:
        op.execute(
            f"""
            DO $$
            BEGIN
                IF EXISTS (
                    SELECT 1 FROM information_schema.tables
                    WHERE table_schema = 'public' AND table_name = '{tbl}'
                ) THEN
                    DROP POLICY IF EXISTS tenant_isolation_{tbl} ON {tbl};
                    ALTER TABLE {tbl} DISABLE ROW LEVEL SECURITY;
                END IF;
            END $$;
            """
        )
    op.execute("DROP TABLE IF EXISTS audit_logs;")