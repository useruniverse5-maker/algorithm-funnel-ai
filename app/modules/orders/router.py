import html
import re
import secrets
from urllib.parse import quote, urlencode
from fastapi import APIRouter, Depends, Form, Query, Request
from fastapi.responses import HTMLResponse, RedirectResponse, Response
from app.core.audit import log_audit_event
from app.core.deps import (
    get_client_ip,
    money_to_cents,
    notice_box,
    require_permission,
    shell,
    verify_same_origin,
)
from app.core.permissions import has_permission
from app.core.quotas import normalize_currency
from app.core.tenant_context import tenant_transaction
from app.modules.inventory.service import list_products
from app.modules.orders.exports import build_accountant_csv, query_sales_and_payments
from app.ui import UI_ICONS

router = APIRouter()


@router.get("/api/v1/reports/sales")
async def api_list_sales_report(
    date_from: str = Query(""),
    date_to: str = Query(""),
    payment_status: str = Query(""),
    order_status: str = Query(""),
    channel: str = Query(""),
    sort_by: str = Query("date_desc"),
    tenant: dict = Depends(require_permission("reports.export_csv")),
):
    rows = await query_sales_and_payments(
        tenant["tenant_id"], date_from, date_to, payment_status, order_status, channel, sort_by
    )
    total_paid_cents = sum(r["total_cents"] for r in rows if r["payment_status"] == "paid")
    return {
        "count": len(rows),
        "total_paid": round(total_paid_cents / 100.0, 2),
        "items": rows,
    }


@router.get("/api/v1/exports/accountant.csv")
async def export_accountant_csv(
    request: Request,
    date_from: str = Query(""),
    date_to: str = Query(""),
    payment_status: str = Query(""),
    order_status: str = Query(""),
    channel: str = Query(""),
    sort_by: str = Query("date_desc"),
    tenant: dict = Depends(require_permission("reports.export_csv")),
):
    rows = await query_sales_and_payments(
        tenant["tenant_id"], date_from, date_to, payment_status, order_status, channel, sort_by
    )
    csv_bytes = build_accountant_csv(rows)
    await log_audit_event(
        tenant_id=tenant["tenant_id"],
        action="report.accountant_csv_exported",
        actor_id=str(tenant["user_id"]),
        actor_label=tenant["user_email"],
        entity_type="orders",
        ip_address=get_client_ip(request),
        after_data={
            "rows": len(rows),
            "date_from": date_from,
            "date_to": date_to,
            "payment_status": payment_status,
            "sort_by": sort_by,
        },
    )
    safe_tid = re.sub(r"[^a-zA-Z0-9_-]", "", tenant["tenant_id"])[:40] or "empresa"
    safe_from = re.sub(r"[^0-9-]", "", date_from)[:10] or "inicio"
    safe_to = re.sub(r"[^0-9-]", "", date_to)[:10] or "hoy"
    filename = f"ventas_cobros_{safe_tid}_{safe_from}_{safe_to}.csv"
    return Response(
        content=csv_bytes,
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


@router.get("/orders", response_class=HTMLResponse)
async def orders_page(
    date_from: str = Query(""),
    date_to: str = Query(""),
    payment_status: str = Query(""),
    order_status: str = Query(""),
    channel: str = Query(""),
    sort_by: str = Query("date_desc"),
    saved: str = Query(""),
    error: str = Query(""),
    tenant: dict = Depends(require_permission("orders.view")),
):
    role = tenant["user_role"]
    can_export = has_permission(role, "reports.export_csv")
    can_manage_pay = has_permission(role, "orders.manage")

    rows = await query_sales_and_payments(
        tenant["tenant_id"], date_from, date_to, payment_status, order_status, channel, sort_by
    )
    products = await list_products(tenant["tenant_id"])

    paid_sum = sum(r["total_cents"] for r in rows if r["payment_status"] == "paid") / 100.0
    unpaid_count = sum(1 for r in rows if r["payment_status"] in {"unpaid", "pending"})
    shipped_count = sum(1 for r in rows if r["shipping_status"] in {"in_transit", "out_for_delivery", "delivered"})

    export_qs = urlencode(
        {
            "date_from": date_from,
            "date_to": date_to,
            "payment_status": payment_status,
            "order_status": order_status,
            "channel": channel,
            "sort_by": sort_by,
        }
    )
    export_btn = (
        f'<a href="/api/v1/exports/accountant.csv?{export_qs}" class="btn btn-primary">{UI_ICONS["download"]}<span>Descargar CSV contador</span></a>'
        if can_export
        else ""
    )

    prod_opts = '<option value="">— Venta manual / servicio sin SKU —</option>' + "".join(
        f'<option value="{p["id"]}">{html.escape(p["sku"])} · {html.escape(p["name"])} ({p["price_cents"]/100:.2f} {p["currency"]} · disp: {p["available_qty"]})</option>'
        for p in products
    )

    def _sel(cur: str, val: str) -> str:
        return " selected" if cur == val else ""

    table_rows = ""
    for r in rows:
        pay_color = (
            ("var(--brand-soft)", "var(--brand)")
            if r["payment_status"] == "paid"
            else ("var(--warning-soft)", "var(--warning)")
        )
        pay_action = ""
        if can_manage_pay and r["payment_status"] != "paid":
            pay_action = (
                f'<form method="post" action="/orders/mark-paid" style="display:flex;gap:4px;margin:0;">'
                f'<input type="hidden" name="order_number" value="{html.escape(r["order_number"])}">'
                f'<input class="input" name="external_ref" placeholder="Ref. Stripe/Banco" style="padding:4px 7px;font-size:11px;width:115px;">'
                f'<button type="submit" class="btn btn-emerald" style="padding:4px 8px;font-size:11px;">Cobrado</button>'
                f"</form>"
            )
        ship_action = (
            f'<form method="post" action="/orders/update-shipment" style="display:flex;gap:4px;margin-top:4px;">'
            f'<input type="hidden" name="order_number" value="{html.escape(r["order_number"])}">'
            f'<input class="input" name="carrier" value="{html.escape(r["carrier"])}" placeholder="Paquetería" style="padding:4px 6px;font-size:11px;width:85px;">'
            f'<input class="input" name="tracking_number" value="{html.escape(r["tracking_number"])}" placeholder="Nº Guía" style="padding:4px 6px;font-size:11px;width:105px;">'
            f'<button type="submit" class="btn btn-ghost" style="padding:4px 8px;font-size:11px;">Guardar Guía</button>'
            f"</form>"
        )
        table_rows += (
            f"<tr>"
            f"<td><strong>{html.escape(r['order_number'])}</strong><div style='font-size:11px;color:var(--muted);'>{html.escape(r['order_date_utc'])} · {html.escape(r['channel'])}</div></td>"
            f"<td><strong>{html.escape(r['customer_name'])}</strong><div style='font-size:11px;color:var(--muted);'>{html.escape(r['customer_phone'] or r['customer_email'])}</div></td>"
            f"<td style='font-size:12px;'>{html.escape(r['items_summary'])}</td>"
            f"<td><strong>{r['total_cents'] / 100.0:.2f} {html.escape(r['currency'])}</strong></td>"
            f"<td><span class='badge' style='background:{pay_color[0]};color:{pay_color[1]};'>{html.escape(r['payment_status'])}</span>"
            f"<div style='font-size:11px;color:var(--muted);'>{html.escape(r['payment_method'])} {html.escape(r['external_payment_id'])}</div></td>"
            f"<td>{html.escape(r['shipping_status'] or 'pendiente')}<div style='font-size:11px;color:var(--muted);'>{html.escape(r['carrier'])} {html.escape(r['tracking_number'])}</div></td>"
            f"<td>{pay_action}{ship_action}</td>"
            f"</tr>"
        )

    body = f"""
    <div style="display:flex;justify-content:space-between;align-items:center;flex-wrap:wrap;gap:10px;margin-bottom:14px;">
      <div>
        <h1 style="margin:0;font-size:24px;">Ventas, cobros y envíos</h1>
        <div style="font-size:13px;color:var(--muted);">Ordena, filtra y concilia pedidos. El Dueño y Administradores pueden exportar el CSV limpio para contabilidad.</div>
      </div>
      {export_btn}
    </div>
    {notice_box(saved, "ok")}{notice_box(error, "err")}

    <div class="kpi-grid">
      <div class="kpi-card"><div class="kpi-lbl">Órdenes filtradas</div><div class="kpi-val">{len(rows)}</div></div>
      <div class="kpi-card"><div class="kpi-lbl">Total cobrado</div><div class="kpi-val" style="color:var(--brand);">{paid_sum:.2f}</div></div>
      <div class="kpi-card"><div class="kpi-lbl">Pendientes de cobro</div><div class="kpi-val" style="color:var(--warning);">{unpaid_count}</div></div>
      <div class="kpi-card"><div class="kpi-lbl">En tránsito / entregados</div><div class="kpi-val" style="color:var(--info);">{shipped_count}</div></div>
    </div>

    <div class="card">
      <h3 style="margin-top:0;display:flex;align-items:center;gap:8px;">{UI_ICONS['sliders']}<span>Filtrar y ordenar para revisión</span></h3>
      <form method="get" action="/orders" style="display:flex;gap:8px;flex-wrap:wrap;align-items:center;">
        <input class="input" type="date" name="date_from" value="{html.escape(date_from)}" style="flex:1;min-width:140px;" title="Desde">
        <input class="input" type="date" name="date_to" value="{html.escape(date_to)}" style="flex:1;min-width:140px;" title="Hasta">
        <select name="payment_status" class="select" style="flex:1;min-width:150px;">
          <option value="">Cobro: Todos</option>
          <option value="paid"{_sel(payment_status, "paid")}>Cobrado (paid)</option>
          <option value="pending"{_sel(payment_status, "pending")}>Pendiente</option>
          <option value="unpaid"{_sel(payment_status, "unpaid")}>Sin pagar</option>
          <option value="refunded"{_sel(payment_status, "refunded")}>Reembolsado</option>
        </select>
        <select name="channel" class="select" style="flex:1;min-width:140px;">
          <option value="">Canal: Todos</option>
          <option value="whatsapp"{_sel(channel, "whatsapp")}>WhatsApp</option>
          <option value="instagram"{_sel(channel, "instagram")}>Instagram</option>
          <option value="messenger"{_sel(channel, "messenger")}>Messenger</option>
          <option value="shopify"{_sel(channel, "shopify")}>Shopify</option>
          <option value="web_widget"{_sel(channel, "web_widget")}>Web Chat</option>
          <option value="manual"{_sel(channel, "manual")}>Manual</option>
        </select>
        <select name="sort_by" class="select" style="flex:1;min-width:180px;">
          <option value="date_desc"{_sel(sort_by, "date_desc")}>Ordenar: Más recientes</option>
          <option value="date_asc"{_sel(sort_by, "date_asc")}>Ordenar: Más antiguas</option>
          <option value="total_desc"{_sel(sort_by, "total_desc")}>Ordenar: Mayor importe</option>
          <option value="total_asc"{_sel(sort_by, "total_asc")}>Ordenar: Menor importe</option>
          <option value="customer_asc"{_sel(sort_by, "customer_asc")}>Ordenar: Cliente A–Z</option>
          <option value="status_asc"{_sel(sort_by, "status_asc")}>Ordenar: Estado cobro</option>
        </select>
        <button type="submit" class="btn btn-primary">Aplicar</button>
        <a href="/orders" class="btn btn-ghost">Limpiar</a>
      </form>
    </div>

    <div class="card">
      <h3 style="margin-top:0;display:flex;align-items:center;gap:8px;">{UI_ICONS['plus']}<span>Registrar nueva orden (reserva o descuenta stock)</span></h3>
      <form method="post" action="/orders/create" style="display:flex;flex-direction:column;gap:10px;">
        <div style="display:flex;gap:10px;flex-wrap:wrap;">
          <input class="input" name="customer_name" placeholder="Nombre del cliente" required style="flex:1;min-width:180px;">
          <input class="input" name="customer_phone" placeholder="WhatsApp / Teléfono" style="width:160px;">
          <input class="input" type="email" name="customer_email" placeholder="Correo cliente" style="flex:1;min-width:180px;">
          <select name="channel" class="select" style="width:140px;">
            <option value="whatsapp">WhatsApp</option>
            <option value="manual">Manual</option>
            <option value="shopify">Shopify</option>
            <option value="web_widget">Web</option>
          </select>
        </div>
        <div style="display:flex;gap:10px;flex-wrap:wrap;">
          <select name="product_id" class="select" style="flex:2;min-width:240px;">{prod_opts}</select>
          <input class="input" type="number" min="1" name="quantity" value="1" style="width:90px;" title="Cantidad">
          <input class="input" type="number" step="0.01" min="0" name="manual_price" placeholder="Precio unit. (si es manual)" style="width:180px;">
          <input class="input" type="number" step="0.01" min="0" name="shipping_cost" value="0" placeholder="Envío" style="width:100px;">
        </div>
        <div style="display:flex;gap:10px;flex-wrap:wrap;">
          <input class="input" name="items_note" placeholder="Detalle extra / dirección de envío" style="flex:1;min-width:220px;">
          <select name="payment_method" class="select" style="width:160px;">
            <option value="stripe">Stripe Link</option>
            <option value="bank_transfer">Transferencia</option>
            <option value="cash">Efectivo</option>
          </select>
          <select name="initial_payment_status" class="select" style="width:190px;">
            <option value="pending">Pendiente (Reserva stock)</option>
            <option value="paid">Ya cobrada (Descuenta stock)</option>
          </select>
          <button type="submit" class="btn btn-emerald">Crear Orden</button>
        </div>
      </form>
    </div>

    <div class="card">
      <h3 style="margin-top:0;">Listado de Órdenes</h3>
      {'<div class="table-wrap"><table class="clean"><thead><tr><th>Orden</th><th>Cliente</th><th>Productos</th><th>Total</th><th>Cobro</th><th>Envío</th><th>Acciones</th></tr></thead><tbody>' + table_rows + '</tbody></table></div>' if table_rows else '<p style="color:var(--muted);font-size:13px;margin:0;">No hay órdenes que coincidan con este filtro.</p>'}
    </div>
    """
    return shell(tenant, "orders", "Ventas y Órdenes", body)


@router.post("/orders/create")
async def orders_create(
    request: Request,
    customer_name: str = Form(...),
    customer_phone: str = Form(""),
    customer_email: str = Form(""),
    channel: str = Form("whatsapp"),
    product_id: str = Form(""),
    quantity: int = Form(1),
    manual_price: str = Form(""),
    shipping_cost: str = Form("0"),
    items_note: str = Form(""),
    payment_method: str = Form("stripe"),
    initial_payment_status: str = Form("pending"),
    tenant: dict = Depends(require_permission("orders.create")),
):
    verify_same_origin(request)
    tid = tenant["tenant_id"]
    qty = max(1, int(quantity))
    ship_cents = money_to_cents(shipping_cost)
    pay_status = (
        "paid"
        if initial_payment_status == "paid" and has_permission(tenant["user_role"], "orders.manage")
        else "pending"
    )
    order_num = f"ORD-{secrets.token_hex(3).upper()}"
    pid = int(product_id) if product_id.strip().isdigit() else None

    async with tenant_transaction(tid) as conn:
        currency = normalize_currency(tenant.get("default_currency"))
        if pid is not None:
            prod = await conn.fetchrow(
                "SELECT id, sku, name, price_cents, currency, stock_qty, reserved_qty FROM products WHERE tenant_id = $1 AND id = $2 FOR UPDATE;",
                tid,
                pid,
            )
            if not prod:
                return RedirectResponse(url="/orders?error=Producto+no+encontrado", status_code=303)
            avail = int(prod["stock_qty"]) - int(prod["reserved_qty"])
            if avail < qty:
                return RedirectResponse(
                    url=f"/orders?error=Stock+insuficiente+para+{quote(prod['sku'])}+(disponibles:+{avail})",
                    status_code=303,
                )
            unit_cents = int(prod["price_cents"])
            currency = prod["currency"]
            summary = f"{qty}x {prod['name']} ({prod['sku']})" + (f" · {items_note}" if items_note.strip() else "")

            if pay_status == "paid":
                new_stock = int(prod["stock_qty"]) - qty
                await conn.execute(
                    "UPDATE products SET stock_qty = $3 WHERE tenant_id = $1 AND id = $2;",
                    tid,
                    pid,
                    new_stock,
                )
                await conn.execute(
                    """
                    INSERT INTO inventory_movements (
                        tenant_id, product_id, movement_type, qty_delta, stock_after, note, actor_id, actor_label
                    ) VALUES ($1, $2, 'sale_out', $3, $4, $5, $6, $7);
                    """,
                    tid,
                    pid,
                    -qty,
                    new_stock,
                    f"Venta {order_num}",
                    str(tenant["user_id"]),
                    tenant["user_email"],
                )
            else:
                await conn.execute(
                    "UPDATE products SET reserved_qty = reserved_qty + $3 WHERE tenant_id = $1 AND id = $2;",
                    tid,
                    pid,
                    qty,
                )
                await conn.execute(
                    """
                    INSERT INTO inventory_movements (
                        tenant_id, product_id, movement_type, qty_delta, stock_after, note, actor_id, actor_label
                    ) VALUES ($1, $2, 'reservation', 0, $3, $4, $5, $6);
                    """,
                    tid,
                    pid,
                    int(prod["stock_qty"]),
                    f"Reserva {qty} uds por {order_num}",
                    str(tenant["user_id"]),
                    tenant["user_email"],
                )
        else:
            unit_cents = money_to_cents(manual_price)
            summary = items_note.strip() or "Servicio / Pedido manual"

        subtotal = unit_cents * qty
        total = subtotal + ship_cents
        oid = await conn.fetchval(
            """
            INSERT INTO orders (
                tenant_id, order_number, channel, customer_name, customer_phone, customer_email,
                items_summary, subtotal_cents, shipping_cents, discount_cents, total_cents,
                currency, order_status, payment_status, assigned_user_id, product_id, quantity
            ) VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9, 0, $10, $11, $12, $13, $14, $15, $16)
            RETURNING id;
            """,
            tid,
            order_num,
            channel[:30],
            customer_name.strip()[:80],
            customer_phone.strip()[:30],
            customer_email.strip()[:120],
            summary[:400],
            subtotal,
            ship_cents,
            total,
            currency,
            "confirmed" if pay_status == "paid" else "pending",
            pay_status,
            int(tenant["user_id"]),
            pid,
            qty,
        )
        await conn.execute(
            """
            INSERT INTO payments (tenant_id, order_id, provider, amount_cents, currency, status, paid_at)
            VALUES ($1, $2, $3, $4, $5, $6, CASE WHEN $6 = 'paid' THEN NOW() ELSE NULL END);
            """,
            tid,
            oid,
            payment_method[:30],
            total,
            currency,
            pay_status,
        )

    await log_audit_event(
        tenant_id=tid,
        action="order.created",
        actor_id=str(tenant["user_id"]),
        actor_label=tenant["user_email"],
        entity_type="order",
        entity_id=order_num,
        ip_address=get_client_ip(request),
        after_data={"total_cents": total, "payment_status": pay_status},
    )
    return RedirectResponse(url=f"/orders?saved=Orden+{order_num}+registrada", status_code=303)


@router.post("/orders/mark-paid")
async def orders_mark_paid(
    request: Request,
    order_number: str = Form(...),
    external_ref: str = Form(""),
    tenant: dict = Depends(require_permission("orders.manage")),
):
    verify_same_origin(request)
    tid = tenant["tenant_id"]
    async with tenant_transaction(tid) as conn:
        ord_row = await conn.fetchrow(
            "SELECT * FROM orders WHERE tenant_id = $1 AND order_number = $2 FOR UPDATE;",
            tid,
            order_number,
        )
        if not ord_row or ord_row["payment_status"] == "paid":
            return RedirectResponse(url="/orders?error=Orden+no+encontrada+o+ya+cobrada", status_code=303)

        await conn.execute(
            "UPDATE orders SET payment_status = 'paid', order_status = 'confirmed', updated_at = NOW() WHERE id = $1;",
            ord_row["id"],
        )
        await conn.execute(
            """
            UPDATE payments
            SET status = 'paid', paid_at = NOW(), external_payment_id = COALESCE(NULLIF($3, ''), external_payment_id)
            WHERE tenant_id = $1 AND order_id = $2;
            """,
            tid,
            ord_row["id"],
            external_ref.strip()[:80],
        )
        if ord_row.get("product_id"):
            qty = int(ord_row.get("quantity") or 1)
            prod = await conn.fetchrow(
                "SELECT id, stock_qty, reserved_qty FROM products WHERE tenant_id = $1 AND id = $2 FOR UPDATE;",
                tid,
                ord_row["product_id"],
            )
            if prod:
                new_stock = max(0, int(prod["stock_qty"]) - qty)
                new_res = max(0, int(prod["reserved_qty"]) - qty)
                await conn.execute(
                    "UPDATE products SET stock_qty = $3, reserved_qty = $4 WHERE tenant_id = $1 AND id = $2;",
                    tid,
                    prod["id"],
                    new_stock,
                    new_res,
                )
                await conn.execute(
                    """
                    INSERT INTO inventory_movements (
                        tenant_id, product_id, movement_type, qty_delta, stock_after, note, actor_id, actor_label
                    ) VALUES ($1, $2, 'sale_out', $3, $4, $5, $6, $7);
                    """,
                    tid,
                    prod["id"],
                    -qty,
                    new_stock,
                    f"Cobro confirmado {order_number}",
                    str(tenant["user_id"]),
                    tenant["user_email"],
                )

    await log_audit_event(
        tenant_id=tid,
        action="order.marked_paid",
        actor_id=str(tenant["user_id"]),
        actor_label=tenant["user_email"],
        entity_type="order",
        entity_id=order_number,
        ip_address=get_client_ip(request),
        after_data={"external_ref": external_ref.strip()[:80]},
    )
    return RedirectResponse(url=f"/orders?saved=Cobro+confirmado+para+{order_number}", status_code=303)


@router.post("/orders/update-shipment")
async def orders_update_shipment(
    request: Request,
    order_number: str = Form(...),
    carrier: str = Form(""),
    tracking_number: str = Form(""),
    tenant: dict = Depends(require_permission("orders.create")),
):
    verify_same_origin(request)
    tid = tenant["tenant_id"]
    async with tenant_transaction(tid) as conn:
        ord_row = await conn.fetchrow(
            "SELECT id FROM orders WHERE tenant_id = $1 AND order_number = $2;",
            tid,
            order_number,
        )
        if not ord_row:
            return RedirectResponse(url="/orders?error=Orden+no+encontrada", status_code=303)
        existing = await conn.fetchval(
            "SELECT id FROM shipments WHERE tenant_id = $1 AND order_id = $2 ORDER BY id DESC LIMIT 1;",
            tid,
            ord_row["id"],
        )
        st = "in_transit" if tracking_number.strip() else "pending"
        if existing:
            await conn.execute(
                """
                UPDATE shipments SET carrier = $3, tracking_number = $4, status = $5, last_event_at = NOW()
                WHERE tenant_id = $1 AND id = $2;
                """,
                tid,
                existing,
                carrier.strip()[:40],
                tracking_number.strip()[:80],
                st,
            )
        else:
            await conn.execute(
                """
                INSERT INTO shipments (tenant_id, order_id, aggregator, carrier, tracking_number, status)
                VALUES ($1, $2, 'manual', $3, $4, $5);
                """,
                tid,
                ord_row["id"],
                carrier.strip()[:40],
                tracking_number.strip()[:80],
                st,
            )
        if tracking_number.strip():
            await conn.execute(
                "UPDATE orders SET order_status = 'shipped', updated_at = NOW() WHERE id = $1;",
                ord_row["id"],
            )
    return RedirectResponse(url=f"/orders?saved=Guía+actualizada+en+{order_number}", status_code=303)