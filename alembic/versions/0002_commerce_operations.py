"""commerce operations: products, orders, payments, shipments with RLS

Revision ID: 0002_commerce_operations
Revises: 0001_enterprise_foundation
Create Date: 2026-12-18
"""
from alembic import op

revision = "0002_commerce_operations"
down_revision = "0001_enterprise_foundation"
branch_labels = None
depends_on = None

NEW_TENANT_TABLES = [
    "products",
    "orders",
    "payments",
    "shipments",
]


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE IF NOT EXISTS products (
            id BIGSERIAL PRIMARY KEY,
            tenant_id TEXT NOT NULL REFERENCES tenants(tenant_id) ON DELETE CASCADE,
            sku TEXT NOT NULL,
            name TEXT NOT NULL,
            price_cents BIGINT NOT NULL DEFAULT 0,
            currency CHAR(3) NOT NULL DEFAULT 'EUR',
            stock_qty INTEGER NOT NULL DEFAULT 0,
            low_stock_threshold INTEGER NOT NULL DEFAULT 5,
            is_active BOOLEAN NOT NULL DEFAULT TRUE,
            created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
            UNIQUE (tenant_id, sku)
        );

        CREATE TABLE IF NOT EXISTS orders (
            id BIGSERIAL PRIMARY KEY,
            tenant_id TEXT NOT NULL REFERENCES tenants(tenant_id) ON DELETE CASCADE,
            order_number TEXT NOT NULL,
            channel TEXT NOT NULL DEFAULT 'whatsapp',
            customer_name TEXT NOT NULL,
            customer_phone TEXT NOT NULL DEFAULT '',
            customer_email TEXT NOT NULL DEFAULT '',
            shipping_address TEXT NOT NULL DEFAULT '',
            items_summary TEXT NOT NULL DEFAULT '',
            subtotal_cents BIGINT NOT NULL DEFAULT 0,
            shipping_cents BIGINT NOT NULL DEFAULT 0,
            discount_cents BIGINT NOT NULL DEFAULT 0,
            total_cents BIGINT NOT NULL DEFAULT 0,
            currency CHAR(3) NOT NULL DEFAULT 'EUR',
            order_status TEXT NOT NULL DEFAULT 'pending',
            payment_status TEXT NOT NULL DEFAULT 'unpaid',
            assigned_user_id INTEGER REFERENCES users(id) ON DELETE SET NULL,
            created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
            updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
            UNIQUE (tenant_id, order_number)
        );

        CREATE INDEX IF NOT EXISTS idx_orders_tenant_created
            ON orders (tenant_id, created_at DESC);
        CREATE INDEX IF NOT EXISTS idx_orders_tenant_status
            ON orders (tenant_id, payment_status, order_status);

        CREATE TABLE IF NOT EXISTS payments (
            id BIGSERIAL PRIMARY KEY,
            tenant_id TEXT NOT NULL REFERENCES tenants(tenant_id) ON DELETE CASCADE,
            order_id BIGINT NOT NULL REFERENCES orders(id) ON DELETE CASCADE,
            provider TEXT NOT NULL DEFAULT 'stripe',
            external_payment_id TEXT NOT NULL DEFAULT '',
            payment_link_url TEXT NOT NULL DEFAULT '',
            amount_cents BIGINT NOT NULL DEFAULT 0,
            currency CHAR(3) NOT NULL DEFAULT 'EUR',
            status TEXT NOT NULL DEFAULT 'pending',
            paid_at TIMESTAMPTZ,
            created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
        );

        CREATE INDEX IF NOT EXISTS idx_payments_tenant_paid
            ON payments (tenant_id, paid_at DESC, created_at DESC);

        CREATE TABLE IF NOT EXISTS shipments (
            id BIGSERIAL PRIMARY KEY,
            tenant_id TEXT NOT NULL REFERENCES tenants(tenant_id) ON DELETE CASCADE,
            order_id BIGINT NOT NULL REFERENCES orders(id) ON DELETE CASCADE,
            aggregator TEXT NOT NULL DEFAULT '',
            carrier TEXT NOT NULL DEFAULT '',
            tracking_number TEXT NOT NULL DEFAULT '',
            tracking_url TEXT NOT NULL DEFAULT '',
            label_pdf_url TEXT NOT NULL DEFAULT '',
            shipping_cost_cents BIGINT NOT NULL DEFAULT 0,
            status TEXT NOT NULL DEFAULT 'pending',
            incident_note TEXT NOT NULL DEFAULT '',
            last_event_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
            created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
        );

        CREATE INDEX IF NOT EXISTS idx_shipments_tenant_status
            ON shipments (tenant_id, status, last_event_at DESC);
        """
    )

    for tbl in NEW_TENANT_TABLES:
        op.execute(
            f"""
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
            """
        )


def downgrade() -> None:
    for tbl in reversed(NEW_TENANT_TABLES):
        op.execute(f"DROP POLICY IF EXISTS tenant_isolation_{tbl} ON {tbl};")
        op.execute(f"DROP TABLE IF EXISTS {tbl} CASCADE;")