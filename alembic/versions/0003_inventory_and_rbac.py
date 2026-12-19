"""inventory movements, stock reservations, blind stock counts and order-product link

Revision ID: 0003_inventory_and_rbac
Revises: 0002_commerce_operations
Create Date: 2026-12-18
"""
from alembic import op

revision = "0003_inventory_and_rbac"
down_revision = "0002_commerce_operations"
branch_labels = None
depends_on = None

NEW_TABLES = [
    "inventory_movements",
    "stock_counts",
    "stock_count_items",
]


def upgrade() -> None:
    op.execute(
        """
        ALTER TABLE products ADD COLUMN IF NOT EXISTS reserved_qty INTEGER NOT NULL DEFAULT 0;
        ALTER TABLE orders ADD COLUMN IF NOT EXISTS product_id BIGINT REFERENCES products(id) ON DELETE SET NULL;
        ALTER TABLE orders ADD COLUMN IF NOT EXISTS quantity INTEGER NOT NULL DEFAULT 1;
        CREATE INDEX IF NOT EXISTS idx_users_tenant_role ON users (tenant_id, role);

        CREATE TABLE IF NOT EXISTS inventory_movements (
            id BIGSERIAL PRIMARY KEY,
            tenant_id TEXT NOT NULL REFERENCES tenants(tenant_id) ON DELETE CASCADE,
            product_id BIGINT NOT NULL REFERENCES products(id) ON DELETE CASCADE,
            movement_type TEXT NOT NULL,
            qty_delta INTEGER NOT NULL,
            stock_after INTEGER NOT NULL,
            note TEXT NOT NULL DEFAULT '',
            actor_id TEXT NOT NULL DEFAULT '',
            actor_label TEXT NOT NULL DEFAULT '',
            created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
        );
        CREATE INDEX IF NOT EXISTS idx_inv_mov_tenant_time
            ON inventory_movements (tenant_id, id DESC);

        CREATE TABLE IF NOT EXISTS stock_counts (
            id BIGSERIAL PRIMARY KEY,
            tenant_id TEXT NOT NULL REFERENCES tenants(tenant_id) ON DELETE CASCADE,
            note TEXT NOT NULL DEFAULT '',
            status TEXT NOT NULL DEFAULT 'pending_approval',
            submitted_by_id INTEGER REFERENCES users(id) ON DELETE SET NULL,
            submitted_by_label TEXT NOT NULL DEFAULT '',
            reviewed_by_id INTEGER REFERENCES users(id) ON DELETE SET NULL,
            reviewed_by_label TEXT NOT NULL DEFAULT '',
            reviewed_at TIMESTAMPTZ,
            created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
        );
        CREATE INDEX IF NOT EXISTS idx_stock_counts_tenant
            ON stock_counts (tenant_id, id DESC);

        CREATE TABLE IF NOT EXISTS stock_count_items (
            id BIGSERIAL PRIMARY KEY,
            tenant_id TEXT NOT NULL REFERENCES tenants(tenant_id) ON DELETE CASCADE,
            count_id BIGINT NOT NULL REFERENCES stock_counts(id) ON DELETE CASCADE,
            product_id BIGINT NOT NULL REFERENCES products(id) ON DELETE CASCADE,
            system_qty INTEGER NOT NULL,
            counted_qty INTEGER NOT NULL,
            diff_qty INTEGER NOT NULL
        );
        CREATE INDEX IF NOT EXISTS idx_stock_count_items_count
            ON stock_count_items (count_id);
        """
    )

    for tbl in NEW_TABLES:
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
    for tbl in reversed(NEW_TABLES):
        op.execute(f"DROP POLICY IF EXISTS tenant_isolation_{tbl} ON {tbl};")
        op.execute(f"DROP TABLE IF EXISTS {tbl} CASCADE;")