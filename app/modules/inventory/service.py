from app.core.audit import log_audit_event
from app.core.tenant_context import tenant_transaction

VALID_MOVEMENTS = {"purchase_in", "sale_out", "return_in", "damage_loss"}


async def list_products(tenant_id: str) -> list[dict]:
    async with tenant_transaction(tenant_id) as conn:
        rows = await conn.fetch(
            """
            SELECT id, sku, name, price_cents, currency, stock_qty, reserved_qty,
                   (stock_qty - reserved_qty) AS available_qty,
                   low_stock_threshold, is_active
            FROM products
            WHERE tenant_id = $1
            ORDER BY id DESC;
            """,
            tenant_id,
        )
        return [dict(r) for r in rows]


async def create_product(
    tenant_id: str,
    sku: str,
    name: str,
    price_cents: int,
    currency: str,
    initial_stock: int,
    low_stock_threshold: int,
    actor_id: str,
    actor_label: str,
    ip_address: str = "",
) -> int:
    clean_sku = sku.strip().upper()[:40]
    clean_curr = (currency.strip().upper() or "EUR")[:3]
    qty = max(0, int(initial_stock))
    async with tenant_transaction(tenant_id) as conn:
        pid = await conn.fetchval(
            """
            INSERT INTO products (
                tenant_id, sku, name, price_cents, currency, stock_qty, reserved_qty, low_stock_threshold
            ) VALUES ($1, $2, $3, $4, $5, $6, 0, $7)
            RETURNING id;
            """,
            tenant_id,
            clean_sku,
            name.strip()[:120],
            max(0, int(price_cents)),
            clean_curr,
            qty,
            max(0, int(low_stock_threshold)),
        )
        if qty > 0:
            await conn.execute(
                """
                INSERT INTO inventory_movements (
                    tenant_id, product_id, movement_type, qty_delta, stock_after, note, actor_id, actor_label
                ) VALUES ($1, $2, 'purchase_in', $3, $3, 'Stock inicial', $4, $5);
                """,
                tenant_id,
                pid,
                qty,
                actor_id,
                actor_label,
            )

    await log_audit_event(
        tenant_id=tenant_id,
        action="inventory.product_created",
        actor_id=actor_id,
        actor_label=actor_label,
        entity_type="product",
        entity_id=str(pid),
        ip_address=ip_address,
        after_data={"sku": clean_sku, "initial_stock": qty, "price_cents": price_cents},
    )
    return int(pid)


async def record_stock_movement(
    tenant_id: str,
    product_id: int,
    movement_type: str,
    quantity: int,
    note: str,
    actor_id: str,
    actor_label: str,
    ip_address: str = "",
) -> tuple[bool, str]:
    if movement_type not in VALID_MOVEMENTS:
        return False, "Tipo de movimiento inválido."
    abs_qty = abs(int(quantity))
    if abs_qty == 0:
        return False, "La cantidad debe ser mayor a 0."

    delta = abs_qty if movement_type in {"purchase_in", "return_in"} else -abs_qty
    async with tenant_transaction(tenant_id) as conn:
        prod = await conn.fetchrow(
            "SELECT id, sku, stock_qty, reserved_qty FROM products WHERE tenant_id = $1 AND id = $2 FOR UPDATE;",
            tenant_id,
            product_id,
        )
        if not prod:
            return False, "Producto no encontrado."
        new_stock = int(prod["stock_qty"]) + delta
        if new_stock < int(prod["reserved_qty"]):
            return False, "No puedes bajar el stock físico por debajo del stock reservado."

        await conn.execute(
            "UPDATE products SET stock_qty = $3 WHERE tenant_id = $1 AND id = $2;",
            tenant_id,
            product_id,
            new_stock,
        )
        await conn.execute(
            """
            INSERT INTO inventory_movements (
                tenant_id, product_id, movement_type, qty_delta, stock_after, note, actor_id, actor_label
            ) VALUES ($1, $2, $3, $4, $5, $6, $7, $8);
            """,
            tenant_id,
            product_id,
            movement_type,
            delta,
            new_stock,
            note.strip()[:250],
            actor_id,
            actor_label,
        )

    await log_audit_event(
        tenant_id=tenant_id,
        action=f"inventory.{movement_type}",
        actor_id=actor_id,
        actor_label=actor_label,
        entity_type="product",
        entity_id=str(product_id),
        ip_address=ip_address,
        before_data={"stock_qty": int(prod["stock_qty"])},
        after_data={"stock_qty": new_stock, "delta": delta},
    )
    return True, "Movimiento registrado en el kardex."


async def list_movements(tenant_id: str, limit: int = 30) -> list[dict]:
    async with tenant_transaction(tenant_id) as conn:
        rows = await conn.fetch(
            """
            SELECT m.id, m.movement_type, m.qty_delta, m.stock_after, m.note, m.actor_label,
                   to_char(m.created_at AT TIME ZONE 'UTC', 'YYYY-MM-DD HH24:MI') AS created_at,
                   p.sku, p.name AS product_name
            FROM inventory_movements m
            JOIN products p ON p.id = m.product_id
            WHERE m.tenant_id = $1
            ORDER BY m.id DESC
            LIMIT $2;
            """,
            tenant_id,
            limit,
        )
        return [dict(r) for r in rows]


async def submit_blind_stock_count(
    tenant_id: str,
    note: str,
    counts: list[tuple[int, int]],
    user_id: int,
    user_label: str,
    ip_address: str = "",
) -> tuple[bool, str]:
    if not counts:
        return False, "Ingresa al menos un producto contado."
    async with tenant_transaction(tenant_id) as conn:
        cid = await conn.fetchval(
            """
            INSERT INTO stock_counts (tenant_id, note, status, submitted_by_id, submitted_by_label)
            VALUES ($1, $2, 'pending_approval', $3, $4)
            RETURNING id;
            """,
            tenant_id,
            note.strip()[:250] or "Conteo físico",
            user_id,
            user_label,
        )
        inserted = 0
        for prod_id, counted in counts:
            prod = await conn.fetchrow(
                "SELECT id, stock_qty FROM products WHERE tenant_id = $1 AND id = $2;",
                tenant_id,
                prod_id,
            )
            if not prod:
                continue
            sys_qty = int(prod["stock_qty"])
            c_qty = max(0, int(counted))
            await conn.execute(
                """
                INSERT INTO stock_count_items (tenant_id, count_id, product_id, system_qty, counted_qty, diff_qty)
                VALUES ($1, $2, $3, $4, $5, $6);
                """,
                tenant_id,
                cid,
                prod_id,
                sys_qty,
                c_qty,
                c_qty - sys_qty,
            )
            inserted += 1
        if inserted == 0:
            raise ValueError("No se encontraron productos válidos.")

    await log_audit_event(
        tenant_id=tenant_id,
        action="inventory.stock_count_submitted",
        actor_id=str(user_id),
        actor_label=user_label,
        entity_type="stock_count",
        entity_id=str(cid),
        ip_address=ip_address,
        after_data={"items_counted": inserted},
    )
    return True, f"Conteo #{cid} enviado a revisión del administrador."


async def list_stock_counts(tenant_id: str) -> list[dict]:
    async with tenant_transaction(tenant_id) as conn:
        counts = await conn.fetch(
            """
            SELECT id, note, status, submitted_by_label, reviewed_by_label,
                   to_char(created_at AT TIME ZONE 'UTC', 'YYYY-MM-DD HH24:MI') AS created_at
            FROM stock_counts
            WHERE tenant_id = $1
            ORDER BY id DESC LIMIT 15;
            """,
            tenant_id,
        )
        result = []
        for c in counts:
            d = dict(c)
            items = await conn.fetch(
                """
                SELECT i.product_id, i.system_qty, i.counted_qty, i.diff_qty, p.sku, p.name
                FROM stock_count_items i
                JOIN products p ON p.id = i.product_id
                WHERE i.count_id = $1 AND i.tenant_id = $2
                ORDER BY i.id ASC;
                """,
                c["id"],
                tenant_id,
            )
            d["items"] = [dict(it) for it in items]
            result.append(d)
        return result


async def review_stock_count(
    tenant_id: str,
    count_id: int,
    approve: bool,
    reviewer_id: int,
    reviewer_label: str,
    ip_address: str = "",
) -> tuple[bool, str]:
    async with tenant_transaction(tenant_id) as conn:
        sc = await conn.fetchrow(
            "SELECT * FROM stock_counts WHERE tenant_id = $1 AND id = $2 FOR UPDATE;",
            tenant_id,
            count_id,
        )
        if not sc:
            return False, "Conteo no encontrado."
        if sc["status"] != "pending_approval":
            return False, "Este conteo ya fue revisado anteriormente."

        if not approve:
            await conn.execute(
                """
                UPDATE stock_counts
                SET status = 'rejected', reviewed_by_id = $3, reviewed_by_label = $4, reviewed_at = NOW()
                WHERE tenant_id = $1 AND id = $2;
                """,
                tenant_id,
                count_id,
                reviewer_id,
                reviewer_label,
            )
            await log_audit_event(
                tenant_id=tenant_id,
                action="inventory.stock_count_rejected",
                actor_id=str(reviewer_id),
                actor_label=reviewer_label,
                entity_type="stock_count",
                entity_id=str(count_id),
                ip_address=ip_address,
            )
            return True, f"Conteo #{count_id} rechazado sin alterar el stock."

        items = await conn.fetch(
            "SELECT * FROM stock_count_items WHERE tenant_id = $1 AND count_id = $2;",
            tenant_id,
            count_id,
        )
        adjustments = []
        for it in items:
            prod = await conn.fetchrow(
                "SELECT id, sku, stock_qty, reserved_qty FROM products WHERE tenant_id = $1 AND id = $2 FOR UPDATE;",
                tenant_id,
                it["product_id"],
            )
            if not prod:
                continue
            target_qty = int(it["counted_qty"])
            if target_qty < int(prod["reserved_qty"]):
                return (
                    False,
                    f"SKU {prod['sku']}: el conteo ({target_qty}) es menor al stock reservado ({prod['reserved_qty']}).",
                )
            delta = target_qty - int(prod["stock_qty"])
            if delta != 0:
                await conn.execute(
                    "UPDATE products SET stock_qty = $3 WHERE tenant_id = $1 AND id = $2;",
                    tenant_id,
                    prod["id"],
                    target_qty,
                )
                await conn.execute(
                    """
                    INSERT INTO inventory_movements (
                        tenant_id, product_id, movement_type, qty_delta, stock_after, note, actor_id, actor_label
                    ) VALUES ($1, $2, 'cycle_count_adj', $3, $4, $5, $6, $7);
                    """,
                    tenant_id,
                    prod["id"],
                    delta,
                    target_qty,
                    f"Ajuste aprobado por conteo #{count_id}",
                    str(reviewer_id),
                    reviewer_label,
                )
                adjustments.append({"sku": prod["sku"], "delta": delta, "new_stock": target_qty})

        await conn.execute(
            """
            UPDATE stock_counts
            SET status = 'approved', reviewed_by_id = $3, reviewed_by_label = $4, reviewed_at = NOW()
            WHERE tenant_id = $1 AND id = $2;
            """,
            tenant_id,
            count_id,
            reviewer_id,
            reviewer_label,
        )

    await log_audit_event(
        tenant_id=tenant_id,
        action="inventory.stock_count_approved",
        actor_id=str(reviewer_id),
        actor_label=reviewer_label,
        entity_type="stock_count",
        entity_id=str(count_id),
        ip_address=ip_address,
        after_data={"adjustments": adjustments},
    )
    return True, f"Conteo #{count_id} aprobado y kardex actualizado."