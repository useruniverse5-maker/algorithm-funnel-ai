import html
from urllib.parse import quote
from fastapi import APIRouter, Depends, Form, Query, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from app.core.deps import (
    get_client_ip,
    money_to_cents,
    notice_box,
    require_current_tenant,
    require_permission,
    shell,
    verify_same_origin,
)
from app.core.permissions import has_permission
from app.core.quotas import normalize_currency
from app.modules.inventory.service import (
    create_product,
    list_movements,
    list_products,
    list_stock_counts,
    record_stock_movement,
    review_stock_count,
    submit_blind_stock_count,
)

router = APIRouter()


@router.get("/api/v1/inventory/products")
async def api_list_products(tenant: dict = Depends(require_permission("orders.view"))):
    return {"items": await list_products(tenant["tenant_id"])}


@router.get("/inventory", response_class=HTMLResponse)
async def inventory_page(
    saved: str = Query(""),
    error: str = Query(""),
    tenant: dict = Depends(require_current_tenant),
):
    role = tenant["user_role"]
    can_manage = has_permission(role, "inventory.manage")
    can_approve = has_permission(role, "inventory.count_approve")
    default_curr = normalize_currency(tenant.get("default_currency"))

    products = await list_products(tenant["tenant_id"])
    movements = await list_movements(tenant["tenant_id"]) if can_manage else []
    counts = await list_stock_counts(tenant["tenant_id"])

    low_count = sum(1 for p in products if p["available_qty"] <= p["low_stock_threshold"])
    total_reserved = sum(int(p["reserved_qty"]) for p in products)

    curr_opts = "".join(
        f'<option value="{c}"{" selected" if c == default_curr else ""}>{c}</option>'
        for c in ("MXN", "EUR", "USD")
    )

    prod_rows = ""
    prod_options = ""
    blind_inputs = ""
    for p in products:
        price_txt = f"{p['price_cents'] / 100.0:.2f} {p['currency']}"
        low_pill = (
            '<span class="badge" style="background:rgba(239,68,68,0.18);color:#f87171;">⚠️ Stock bajo</span>'
            if p["available_qty"] <= p["low_stock_threshold"]
            else '<span class="badge" style="background:rgba(16,185,129,0.16);color:#10b981;">OK</span>'
        )
        stock_cols = (
            f"<td>{p['stock_qty']}</td><td>{p['reserved_qty']}</td><td><strong>{p['available_qty']}</strong></td>"
            if can_manage
            else f"<td><strong>{p['available_qty']}</strong></td>"
        )
        prod_rows += (
            f"<tr>"
            f"<td><code>{html.escape(p['sku'])}</code></td>"
            f"<td><strong>{html.escape(p['name'])}</strong></td>"
            f"<td>{html.escape(price_txt)}</td>"
            f"{stock_cols}"
            f"<td>{low_pill}</td>"
            f"</tr>"
        )
        prod_options += f'<option value="{p["id"]}">{html.escape(p["sku"])} — {html.escape(p["name"])} (disp: {p["available_qty"]})</option>'
        blind_inputs += (
            f"<div style='display:flex;align-items:center;gap:10px;padding:8px 10px;background:var(--card-2);border:1px solid var(--border);border-radius:10px;'>"
            f"<div style='flex:1;'><code>{html.escape(p['sku'])}</code> · <strong>{html.escape(p['name'])}</strong></div>"
            f"<input class='input' type='number' min='0' name='count_{p['id']}' placeholder='Cantidad física' style='width:150px;'>"
            f"</div>"
        )

    stock_head = (
        "<th>Físico</th><th>Reservado</th><th>Disponible</th>"
        if can_manage
        else "<th>Disponible para venta</th>"
    )
    catalog_table = (
        f'<div class="table-wrap"><table class="clean">'
        f"<thead><tr><th>SKU</th><th>Producto</th><th>Precio</th>{stock_head}<th>Estado</th></tr></thead>"
        f"<tbody>{prod_rows}</tbody></table></div>"
        if prod_rows
        else "<p style='color:var(--muted);font-size:13px;'>Aún no hay productos registrados en el catálogo.</p>"
    )

    admin_forms = ""
    if can_manage:
        admin_forms = f"""
        <div class="card">
          <h3 style="margin-top:0;">➕ Nuevo Producto en Catálogo</h3>
          <form method="post" action="/inventory/products/create" style="display:flex;gap:10px;flex-wrap:wrap;">
            <input class="input" name="sku" placeholder="SKU (ej. CAM-NEG-M)" required maxlength="40" style="width:160px;">
            <input class="input" name="name" placeholder="Nombre del producto" required maxlength="120" style="flex:1;min-width:200px;">
            <input class="input" type="number" step="0.01" min="0" name="price" placeholder="Precio (ej. 399.00)" required style="width:140px;">
            <select name="currency" class="select" style="width:95px;">{curr_opts}</select>
            <input class="input" type="number" min="0" name="initial_stock" value="10" placeholder="Stock inicial" style="width:120px;">
            <input class="input" type="number" min="0" name="low_stock_threshold" value="5" placeholder="Alerta mín." style="width:110px;">
            <button type="submit" class="btn btn-emerald">Guardar Producto</button>
          </form>
        </div>

        <div class="card">
          <h3 style="margin-top:0;">📦 Registrar Entrada / Salida Manual (Kardex)</h3>
          <form method="post" action="/inventory/movements/create" style="display:flex;gap:10px;flex-wrap:wrap;">
            <select name="product_id" class="select" style="flex:1;min-width:220px;" required>{prod_options or '<option value="">Crea un producto primero</option>'}</select>
            <select name="movement_type" class="select" style="width:210px;">
              <option value="purchase_in">+ Entrada proveedor</option>
              <option value="return_in">+ Devolución cliente</option>
              <option value="sale_out">- Salida por venta</option>
              <option value="damage_loss">- Merma / Daño</option>
            </select>
            <input class="input" type="number" min="1" name="quantity" value="1" required style="width:110px;">
            <input class="input" name="note" placeholder="Motivo o factura proveedor" style="flex:1;min-width:180px;">
            <button type="submit" class="btn btn-primary">Registrar</button>
          </form>
        </div>
        """

    blind_card = f"""
    <div class="card">
      <h3 style="margin-top:0;">📋 Conteo Físico de Stock (Conteo Ciego)</h3>
      <p style="color:var(--muted);font-size:12.5px;margin-top:0;">
        Cuenta las cajas reales en bodega e ingresa las cantidades sin ver el stock del sistema. El Dueño o Administrador revisará diferencias antes de ajustar el kardex.
      </p>
      <form method="post" action="/inventory/counts/submit" style="display:flex;flex-direction:column;gap:10px;">
        <input class="input" name="note" placeholder="Nombre de la sesión (ej. Conteo semanal viernes)" required>
        <div style="display:grid;gap:8px;">{blind_inputs or "<span style='color:var(--muted);font-size:13px;'>Sin productos para contar todavía.</span>"}</div>
        <button type="submit" class="btn btn-primary" style="align-self:flex-start;">Enviar Conteo a Revisión</button>
      </form>
    </div>
    """

    counts_html = ""
    for c in counts:
        st_colors = {
            "pending_approval": ("rgba(245,158,11,0.18)", "#f59e0b", "⏳ Pendiente de aprobación"),
            "approved": ("rgba(16,185,129,0.18)", "#10b981", "✅ Aprobado"),
            "rejected": ("rgba(239,68,68,0.18)", "#f87171", "❌ Rechazado"),
        }
        bg, fg, lbl = st_colors.get(c["status"], ("#334155", "#fff", c["status"]))
        items_lines = ""
        if can_approve:
            for it in c["items"]:
                diff = int(it["diff_qty"])
                diff_txt = f"+{diff}" if diff > 0 else str(diff)
                diff_col = "#f87171" if diff < 0 else ("#10b981" if diff > 0 else "var(--muted)")
                items_lines += (
                    f"<div style='font-size:12px;margin-top:4px;'>"
                    f"<code>{html.escape(it['sku'])}</code> {html.escape(it['name'])} — "
                    f"Sistema: <strong>{it['system_qty']}</strong> · Contado: <strong>{it['counted_qty']}</strong> · "
                    f"Diferencia: <strong style='color:{diff_col};'>{diff_txt}</strong></div>"
                )
        else:
            items_lines = f"<div style='font-size:12px;color:var(--muted);margin-top:4px;'>{len(c['items'])} productos enviados (comparativa visible solo para Dueño/Admin).</div>"

        review_btns = ""
        if can_approve and c["status"] == "pending_approval":
            review_btns = f"""
            <div style="display:flex;gap:6px;margin-top:10px;">
              <form method="post" action="/inventory/counts/decision" style="margin:0;">
                <input type="hidden" name="count_id" value="{c['id']}">
                <input type="hidden" name="decision" value="approve">
                <button type="submit" class="btn btn-emerald" style="padding:6px 12px;font-size:12px;">✅ Aprobar y Ajustar Stock</button>
              </form>
              <form method="post" action="/inventory/counts/decision" style="margin:0;">
                <input type="hidden" name="count_id" value="{c['id']}">
                <input type="hidden" name="decision" value="reject">
                <button type="submit" class="btn btn-danger">Rechazar</button>
              </form>
            </div>
            """

        counts_html += f"""
        <div style="padding:12px 14px;background:var(--card-2);border:1px solid var(--border);border-radius:12px;margin-bottom:10px;">
          <div style="display:flex;justify-content:space-between;align-items:center;flex-wrap:wrap;gap:8px;">
            <div><strong>Conteo #{c['id']} — {html.escape(c['note'])}</strong> <span style="font-size:11.5px;color:var(--muted);">por {html.escape(c['submitted_by_label'])} · {html.escape(c['created_at'])}</span></div>
            <span class="badge" style="background:{bg};color:{fg};">{lbl}</span>
          </div>
          {items_lines}
          {review_btns}
        </div>
        """

    kardex_card = ""
    if can_manage:
        m_rows = "".join(
            f"<tr><td>{html.escape(m['created_at'])}</td><td><code>{html.escape(m['sku'])}</code> {html.escape(m['product_name'])}</td>"
            f"<td>{html.escape(m['movement_type'])}</td><td><strong>{'+' if m['qty_delta'] > 0 else ''}{m['qty_delta']}</strong></td>"
            f"<td>{m['stock_after']}</td><td>{html.escape(m['actor_label'])}</td><td style='color:var(--muted);'>{html.escape(m['note'])}</td></tr>"
            for m in movements
        )
        kardex_card = f"""
        <div class="card">
          <h3 style="margin-top:0;">🧾 Kardex Inmutable (Últimos movimientos)</h3>
          {'<div class="table-wrap"><table class="clean"><thead><tr><th>Fecha UTC</th><th>Producto</th><th>Tipo</th><th>Cambio</th><th>Saldo</th><th>Usuario</th><th>Nota</th></tr></thead><tbody>' + m_rows + '</tbody></table></div>' if m_rows else '<p style="color:var(--muted);font-size:13px;margin:0;">Sin movimientos registrados aún.</p>'}
        </div>
        """

    body = f"""
    <h1 style="margin:0 0 8px;font-size:24px;">📦 Inventario, Reservas y Conteo de Stock</h1>
    <p style="color:var(--muted);font-size:14px;margin-top:0;margin-bottom:18px;">
      Stock físico, unidades reservadas por órdenes pendientes, kardex inmutable y conteos físicos con aprobación.
    </p>
    {notice_box(saved, "ok")}{notice_box(error, "err")}

    <div class="kpi-grid">
      <div class="kpi-card"><div class="kpi-lbl">Productos Activos</div><div class="kpi-val">{len(products)}</div></div>
      <div class="kpi-card"><div class="kpi-lbl">Unidades Reservadas</div><div class="kpi-val" style="color:var(--cyan);">{total_reserved}</div></div>
      <div class="kpi-card"><div class="kpi-lbl">Alertas Stock Bajo</div><div class="kpi-val" style="color:{'#f87171' if low_count else 'var(--accent)'};">{low_count}</div></div>
      <div class="kpi-card"><div class="kpi-lbl">Conteos Pendientes</div><div class="kpi-val" style="color:#f59e0b;">{sum(1 for c in counts if c['status'] == 'pending_approval')}</div></div>
    </div>

    {admin_forms}

    <div class="card">
      <h3 style="margin-top:0;">Catálogo y Disponibilidad</h3>
      {catalog_table}
    </div>

    {blind_card}

    <div class="card">
      <h3 style="margin-top:0;">🔍 Historial de Conteos Físicos</h3>
      {counts_html or "<p style='color:var(--muted);font-size:13px;margin:0;'>Todavía no se ha enviado ningún conteo.</p>"}
    </div>

    {kardex_card}
    """
    return shell(tenant, "inventory", "Inventario y Stock", body)


@router.post("/inventory/products/create")
async def inventory_create_product(
    request: Request,
    sku: str = Form(...),
    name: str = Form(...),
    price: str = Form(...),
    currency: str = Form("MXN"),
    initial_stock: int = Form(0),
    low_stock_threshold: int = Form(5),
    tenant: dict = Depends(require_permission("inventory.manage")),
):
    verify_same_origin(request)
    try:
        await create_product(
            tenant["tenant_id"],
            sku,
            name,
            money_to_cents(price),
            normalize_currency(currency),
            initial_stock,
            low_stock_threshold,
            str(tenant["user_id"]),
            tenant["user_email"],
            get_client_ip(request),
        )
    except Exception:
        return RedirectResponse(url="/inventory?error=Ese+SKU+ya+existe+en+tu+catálogo", status_code=303)
    return RedirectResponse(url="/inventory?saved=Producto+agregado+al+catálogo", status_code=303)


@router.post("/inventory/movements/create")
async def inventory_add_movement(
    request: Request,
    product_id: int = Form(...),
    movement_type: str = Form(...),
    quantity: int = Form(...),
    note: str = Form(""),
    tenant: dict = Depends(require_permission("inventory.manage")),
):
    verify_same_origin(request)
    ok, msg = await record_stock_movement(
        tenant["tenant_id"],
        product_id,
        movement_type,
        quantity,
        note,
        str(tenant["user_id"]),
        tenant["user_email"],
        get_client_ip(request),
    )
    param = "saved" if ok else "error"
    return RedirectResponse(url=f"/inventory?{param}={quote(msg)}", status_code=303)


@router.post("/inventory/counts/submit")
async def inventory_submit_count(
    request: Request,
    tenant: dict = Depends(require_permission("inventory.count_submit")),
):
    verify_same_origin(request)
    form = await request.form()
    note = str(form.get("note") or "")
    counts: list[tuple[int, int]] = []
    for k, v in form.items():
        if k.startswith("count_") and str(v).strip() != "":
            try:
                counts.append((int(k.replace("count_", "")), int(str(v).strip())))
            except ValueError:
                pass
    try:
        ok, msg = await submit_blind_stock_count(
            tenant["tenant_id"],
            note,
            counts,
            int(tenant["user_id"]),
            tenant["user_name"],
            get_client_ip(request),
        )
    except Exception as exc:
        ok, msg = False, str(exc)
    param = "saved" if ok else "error"
    return RedirectResponse(url=f"/inventory?{param}={quote(msg)}", status_code=303)


@router.post("/inventory/counts/decision")
async def inventory_review_count(
    request: Request,
    count_id: int = Form(...),
    decision: str = Form(...),
    tenant: dict = Depends(require_permission("inventory.count_approve")),
):
    verify_same_origin(request)
    ok, msg = await review_stock_count(
        tenant["tenant_id"],
        count_id,
        decision == "approve",
        int(tenant["user_id"]),
        tenant["user_email"],
        get_client_ip(request),
    )
    param = "saved" if ok else "error"
    return RedirectResponse(url=f"/inventory?{param}={quote(msg)}", status_code=303)