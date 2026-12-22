import html
from urllib.parse import quote
from fastapi import APIRouter, Depends, Form, Query, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from app.billing import (
    VIP_SETUP_AMOUNTS,
    build_sales_whatsapp_url,
    create_vip_setup_checkout_redirect,
    is_stripe_checkout_ready,
    resolve_vip_setup_price_id,
)
from app.config import (
    SALES_CONTACT_EMAIL,
    SALES_WHATSAPP_NUMBER,
    VIP_SETUP_PRICE_MXN,
    VIP_SETUP_PRICE_USD,
)
from app.core.audit import log_audit_event
from app.core.deps import (
    get_client_ip,
    notice_box,
    require_authenticated_tenant_raw,
    require_current_tenant,
    require_permission,
    require_superadmin,
    shell,
    verify_same_origin,
)
from app.core.quotas import (
    get_currency_catalog,
    has_active_subscription,
    normalize_currency,
)
from app.database import (
    complete_tenant_onboarding,
    list_all_tenants_for_superadmin,
    superadmin_update_tenant,
    update_tenant_vip_setup,
)
from app.email_service import send_commercial_email
from app.ui import BRAND_HEAD_ASSETS, SAAS_CSS, THEME_INIT_SCRIPT, UI_ICONS, brand_logo_html

router = APIRouter()

INDUSTRY_OPTIONS = (
    ("E-commerce / Tienda online", "E-commerce / Tienda online"),
    ("Servicios profesionales / Agencia", "Servicios profesionales / Agencia"),
    ("Clínica / Salud / Estética", "Clínica / Salud / Estética"),
    ("Inmobiliaria / Bienes raíces", "Inmobiliaria / Bienes raíces"),
    ("Automotriz / Transporte / Logística", "Automotriz / Transporte / Logística"),
    ("Educación / Cursos / Academia", "Educación / Cursos / Academia"),
    ("Restaurante / Hospitalidad / Turismo", "Restaurante / Hospitalidad / Turismo"),
    ("B2B / Industrial / Manufactura", "B2B / Industrial / Manufactura"),
    ("Otro", "Otro"),
)

COUNTRY_OPTIONS = (
    ("MX", "México", "MXN", "America/Mexico_City"),
    ("US", "Estados Unidos", "USD", "America/New_York"),
    ("ES", "España", "EUR", "Europe/Madrid"),
    ("CO", "Colombia", "USD", "America/Bogota"),
    ("AR", "Argentina", "USD", "America/Argentina/Buenos_Aires"),
    ("CL", "Chile", "USD", "America/Santiago"),
    ("PE", "Perú", "USD", "America/Lima"),
    ("OT", "Otro país", "USD", "America/Mexico_City"),
)

TEAM_SIZE_OPTIONS = (
    ("1", "Solo yo"),
    ("2-5", "2 a 5 personas"),
    ("6-15", "6 a 15 personas"),
    ("16-50", "16 a 50 personas"),
    ("50+", "Más de 50 personas"),
)

GOAL_OPTIONS = (
    ("ventas_whatsapp", "Automatizar ventas por WhatsApp, Instagram y Messenger"),
    ("crm_equipo", "Centralizar CRM, seguimiento y ventas del equipo"),
    ("leads_ads", "Captar y responder al instante leads de Meta Ads / Google Ads"),
    ("shopify_pedidos", "Conectar tienda Shopify, inventario y seguimiento de pedidos"),
    ("operacion_completa", "Implementar operación comercial completa (todo lo anterior)"),
)

TIMEZONE_OPTIONS = (
    ("America/Mexico_City", "México Centro (America/Mexico_City)"),
    ("America/Monterrey", "México Norte (America/Monterrey)"),
    ("America/Tijuana", "México Pacífico (America/Tijuana)"),
    ("America/New_York", "EE. UU. Este (America/New_York)"),
    ("America/Chicago", "EE. UU. Centro (America/Chicago)"),
    ("America/Los_Angeles", "EE. UU. Pacífico (America/Los_Angeles)"),
    ("Europe/Madrid", "España Península (Europe/Madrid)"),
    ("Atlantic/Canary", "España Canarias (Atlantic/Canary)"),
    ("America/Bogota", "Colombia (America/Bogota)"),
    ("America/Lima", "Perú (America/Lima)"),
    ("America/Santiago", "Chile (America/Santiago)"),
    ("America/Argentina/Buenos_Aires", "Argentina (Buenos Aires)"),
)

VIP_STATUS_META = {
    "none": ("Disponible", "rgba(39, 183, 141, 0.22)", "#5eead4"),
    "requested": ("Solicitud recibida · En contacto", "rgba(245, 158, 11, 0.22)", "#fcd34d"),
    "paid": ("Pagada · Especialistas en implementación", "rgba(59, 130, 246, 0.24)", "#93c5fd"),
    "completed": ("Implementación completada", "rgba(16, 185, 129, 0.24)", "#6ee7b7"),
}


def render_vip_setup_card(tenant: dict, default_currency: str = "USD", compact: bool = False) -> str:
    curr = normalize_currency(default_currency)
    vip_status = (tenant.get("vip_setup_status") or "none").strip().lower()
    st_label, st_bg, st_fg = VIP_STATUS_META.get(vip_status, VIP_STATUS_META["none"])
    usd_lbl = f"${VIP_SETUP_PRICE_USD:,} USD"
    mxn_lbl = f"${VIP_SETUP_PRICE_MXN:,} MXN"
    wa_url = build_sales_whatsapp_url(
        tenant, f"Configuración Inicial Llave en Mano ({usd_lbl} / {mxn_lbl})"
    )
    wa_btn_lbl = (
        "Agendar por WhatsApp con un especialista"
        if SALES_WHATSAPP_NUMBER
        else "Hablar con un especialista por correo"
    )
    stripe_ready = is_stripe_checkout_ready() and bool(resolve_vip_setup_price_id(curr))
    chk = UI_ICONS["check"]

    if vip_status in {"paid", "completed"}:
        cta_block = f"""
        <div style="display:flex;align-items:center;gap:10px;flex-wrap:wrap;padding:12px 14px;border-radius:10px;background:rgba(16,185,129,0.14);border:1px solid rgba(16,185,129,0.34);">
          <strong style="color:#6ee7b7;font-size:13.5px;">Estado de tu Configuración Llave en Mano: {html.escape(st_label)}</strong>
          <a href="{html.escape(wa_url, quote=True)}" target="_blank" rel="noopener" class="btn btn-ghost" style="margin-left:auto;background:rgba(255,255,255,0.08);color:#fff;border-color:rgba(255,255,255,0.2);">Contactar a mi especialista</a>
        </div>
        """
    else:
        usd_sel = " selected" if curr == "USD" else ""
        mxn_sel = " selected" if curr == "MXN" else ""
        eur_sel = " selected" if curr == "EUR" else ""
        pay_btn_txt = (
            "Pagar configuración única con tarjeta"
            if stripe_ready
            else "Solicitar enlace de pago / activación VIP"
        )
        cta_block = f"""
        <div style="display:flex;gap:10px;flex-wrap:wrap;align-items:center;">
          <form method="post" action="/billing/vip-setup-checkout" style="display:flex;gap:8px;flex-wrap:wrap;align-items:center;margin:0;">
            <select name="currency" class="select" style="width:auto;min-width:165px;background:#0f2438;color:#ffffff;border-color:rgba(255,255,255,0.22);">
              <option value="USD"{usd_sel}>USD — {html.escape(usd_lbl)}</option>
              <option value="MXN"{mxn_sel}>MXN — {html.escape(mxn_lbl)}</option>
              <option value="EUR"{eur_sel}>EUR — {html.escape(VIP_SETUP_AMOUNTS['EUR'][1])}</option>
            </select>
            <button type="submit" class="btn btn-primary" style="background:#27b78d;border-color:#27b78d;color:#052018;font-weight:800;min-height:42px;padding:0 18px;">
              {html.escape(pay_btn_txt)}
            </button>
          </form>
          <a href="{html.escape(wa_url, quote=True)}" target="_blank" rel="noopener" class="btn btn-ghost" style="background:rgba(255,255,255,0.08);color:#ffffff;border-color:rgba(255,255,255,0.24);min-height:42px;">
            {html.escape(wa_btn_lbl)}
          </a>
        </div>
        """

    title_size = "20px" if compact else "22px"
    return f"""
    <section id="vip-setup" class="vip-card">
      <div style="display:flex;justify-content:space-between;align-items:flex-start;flex-wrap:wrap;gap:14px;">
        <div style="max-width:650px;">
          <div style="display:flex;align-items:center;gap:8px;flex-wrap:wrap;margin-bottom:8px;">
            <span class="badge" style="background:rgba(39,183,141,0.2);color:#5eead4;border-color:rgba(39,183,141,0.38);">IMPLEMENTACIÓN LLAVE EN MANO</span>
            <span class="badge" style="background:{st_bg};color:{st_fg};">{html.escape(st_label)}</span>
          </div>
          <h2 style="margin:0 0 6px;font-size:{title_size};">Configuración Inicial Llave en Mano (Hecho por Especialistas)</h2>
          <p style="margin:0;color:#b8cbe0;font-size:13.5px;line-height:1.55;">
            ¿Prefieres que nuestro equipo técnico y comercial configure toda tu operación de principio a fin y te la entregue probada y lista para vender?
          </p>
        </div>
        <div style="text-align:right;background:rgba(255,255,255,0.06);border:1px solid rgba(255,255,255,0.14);border-radius:12px;padding:12px 16px;min-width:190px;">
          <div style="font-size:11px;text-transform:uppercase;letter-spacing:0.08em;color:#94b0cb;font-weight:700;">Pago único</div>
          <div style="font-size:26px;font-weight:800;color:#ffffff;line-height:1.15;margin-top:2px;" class="tabular">{html.escape(usd_lbl)}</div>
          <div style="font-size:12.5px;color:#5eead4;font-weight:700;margin-top:2px;" class="tabular">o {html.escape(mxn_lbl)}</div>
        </div>
      </div>

      <ul class="vip-list">
        <li><span class="vip-check">{chk}</span><span>Conexión completa y verificada de tus canales oficiales (WhatsApp Cloud API, Instagram DM, Facebook Messenger y Chat Web).</span></li>
        <li><span class="vip-check">{chk}</span><span>Entrenamiento personalizado de tu agente de IA con tu catálogo, precios, políticas, tono de marca y base de conocimiento.</span></li>
        <li><span class="vip-check">{chk}</span><span>Configuración de embudos comerciales automatizados, etapas de CRM y atribución de campañas (Meta Ads / Google Ads).</span></li>
        <li><span class="vip-check">{chk}</span><span>Pruebas reales extremo a extremo con tu equipo, capacitación ejecutiva y entrega lista para generar ventas desde el día 1.</span></li>
      </ul>

      {cta_block}
    </section>
    """


@router.get("/onboarding", response_class=HTMLResponse)
async def onboarding_page(
    error: str = Query(""),
    tenant: dict = Depends(require_authenticated_tenant_raw),
):
    raw_company = (tenant.get("company_name") or "").strip()
    is_auto_placeholder = raw_company.endswith(" Workspace") and not tenant.get("onboarding_completed")
    company_val = "" if is_auto_placeholder else raw_company
    cur_industry = (tenant.get("industry") or "").strip()
    cur_country = (tenant.get("country") or "MX").strip().upper()
    cur_currency = normalize_currency(tenant.get("billing_currency") or tenant.get("default_currency"))
    cur_tz = (tenant.get("timezone") or "America/Mexico_City").strip()
    cur_phone = (tenant.get("contact_phone") or tenant.get("human_agent_phone") or "").strip()
    cur_team = (tenant.get("team_size") or "2-5").strip()
    cur_goal = (tenant.get("primary_goal") or "operacion_completa").strip()
    cur_web = (tenant.get("website") or "").strip()

    ind_opts = '<option value="">Selecciona tu giro o industria...</option>' + "".join(
        f'<option value="{html.escape(v, quote=True)}"{" selected" if cur_industry == v else ""}>{html.escape(lbl)}</option>'
        for v, lbl in INDUSTRY_OPTIONS
    )
    country_opts = "".join(
        f'<option value="{code}" data-curr="{curr}" data-tz="{tz}"{" selected" if cur_country == code else ""}>{html.escape(lbl)}</option>'
        for code, lbl, curr, tz in COUNTRY_OPTIONS
    )
    tz_opts = "".join(
        f'<option value="{tz}"{" selected" if cur_tz == tz else ""}>{html.escape(lbl)}</option>'
        for tz, lbl in TIMEZONE_OPTIONS
    )
    team_opts = "".join(
        f'<option value="{v}"{" selected" if cur_team == v else ""}>{html.escape(lbl)}</option>'
        for v, lbl in TEAM_SIZE_OPTIONS
    )
    goal_opts = "".join(
        f'<option value="{v}"{" selected" if cur_goal == v else ""}>{html.escape(lbl)}</option>'
        for v, lbl in GOAL_OPTIONS
    )

    page = f"""
    <!DOCTYPE html>
    <html lang="es">
    <head>
      <meta charset="UTF-8">
      <meta name="viewport" content="width=device-width, initial-scale=1.0">
      <title>Configura tu empresa — Algorithm Soluciones</title>
      {BRAND_HEAD_ASSETS}
      {THEME_INIT_SCRIPT}
      {SAAS_CSS}
    </head>
    <body>
      <main class="onboarding-wrap">
        <div class="onboarding-card">
          <div style="display:flex;justify-content:space-between;align-items:center;gap:12px;flex-wrap:wrap;margin-bottom:20px;padding-bottom:16px;border-bottom:1px solid var(--border);">
            {brand_logo_html(30)}
            <div style="display:flex;align-items:center;gap:8px;">
              <span class="badge" style="background:var(--brand-soft);color:var(--brand);border-color:var(--brand-border);">Paso 1 de 2 · Perfil de empresa</span>
              <form method="post" action="/logout" style="margin:0;">
                <button type="submit" class="btn btn-ghost" style="padding:5px 10px;min-height:32px;font-size:12px;">Cerrar sesión</button>
              </form>
            </div>
          </div>

          <h1 style="margin:0 0 6px;font-size:25px;">Bienvenido, {html.escape(tenant.get('user_name') or 'empresario')}</h1>
          <p style="margin:0 0 20px;color:var(--muted);font-size:14px;">
            Antes de abrir tu panel operativo, cuéntanos los datos reales de tu empresa para personalizar moneda, zona horaria y operación comercial.
          </p>
          {notice_box(error, "err")}

          <form method="post" action="/onboarding" style="display:flex;flex-direction:column;gap:14px;">
            <div class="onboarding-grid">
              <div>
                <label style="font-size:12px;font-weight:700;color:var(--muted);display:block;margin-bottom:5px;">Nombre oficial de tu empresa o marca *</label>
                <input class="input" name="company_name" value="{html.escape(company_val, quote=True)}" placeholder="Ej. IronTruck Logística, Clínica Aura..." required minlength="2" maxlength="80">
              </div>
              <div>
                <label style="font-size:12px;font-weight:700;color:var(--muted);display:block;margin-bottom:5px;">Industria / Giro *</label>
                <select name="industry" class="select" required>{ind_opts}</select>
              </div>
              <div>
                <label style="font-size:12px;font-weight:700;color:var(--muted);display:block;margin-bottom:5px;">País principal *</label>
                <select name="country" id="obCountry" class="select" required>{country_opts}</select>
              </div>
              <div>
                <label style="font-size:12px;font-weight:700;color:var(--muted);display:block;margin-bottom:5px;">Moneda de operación y cobro *</label>
                <select name="currency" id="obCurrency" class="select" required>
                  <option value="MXN"{" selected" if cur_currency == "MXN" else ""}>Peso Mexicano (MXN)</option>
                  <option value="USD"{" selected" if cur_currency == "USD" else ""}>Dólar Estadounidense (USD)</option>
                  <option value="EUR"{" selected" if cur_currency == "EUR" else ""}>Euro (EUR)</option>
                </select>
              </div>
              <div>
                <label style="font-size:12px;font-weight:700;color:var(--muted);display:block;margin-bottom:5px;">Zona horaria *</label>
                <select name="timezone" id="obTimezone" class="select" required>{tz_opts}</select>
              </div>
              <div>
                <label style="font-size:12px;font-weight:700;color:var(--muted);display:block;margin-bottom:5px;">WhatsApp / Teléfono comercial *</label>
                <input class="input" name="contact_phone" value="{html.escape(cur_phone, quote=True)}" placeholder="+52 55 1234 5678" required minlength="7" maxlength="30">
              </div>
              <div>
                <label style="font-size:12px;font-weight:700;color:var(--muted);display:block;margin-bottom:5px;">Tamaño de tu equipo *</label>
                <select name="team_size" class="select" required>{team_opts}</select>
              </div>
              <div>
                <label style="font-size:12px;font-weight:700;color:var(--muted);display:block;margin-bottom:5px;">Sitio web o tienda (opcional)</label>
                <input class="input" name="website" value="{html.escape(cur_web, quote=True)}" placeholder="https://tuempresa.com" maxlength="120">
              </div>
            </div>

            <div>
              <label style="font-size:12px;font-weight:700;color:var(--muted);display:block;margin-bottom:5px;">¿Cuál es tu objetivo principal con Algorithm Growth OS? *</label>
              <select name="primary_goal" class="select" required>{goal_opts}</select>
            </div>

            <div style="display:flex;justify-content:flex-end;margin-top:6px;">
              <button type="submit" class="btn btn-primary" style="min-height:44px;padding:0 24px;font-size:14px;">
                Guardar empresa y continuar →
              </button>
            </div>
          </form>
        </div>
      </main>
      <script>
        (function() {{
          var cSel = document.getElementById("obCountry");
          var curSel = document.getElementById("obCurrency");
          var tzSel = document.getElementById("obTimezone");
          if (cSel && curSel && tzSel) {{
            cSel.addEventListener("change", function() {{
              var opt = cSel.options[cSel.selectedIndex];
              if (!opt) return;
              var c = opt.getAttribute("data-curr");
              var tz = opt.getAttribute("data-tz");
              if (c) curSel.value = c;
              if (tz) tzSel.value = tz;
            }});
          }}
        }})();
      </script>
    </body>
    </html>
    """
    return HTMLResponse(content=page)


@router.post("/onboarding")
async def onboarding_submit(
    request: Request,
    company_name: str = Form(...),
    industry: str = Form(...),
    country: str = Form("MX"),
    currency: str = Form("MXN"),
    timezone: str = Form("America/Mexico_City"),
    contact_phone: str = Form(...),
    team_size: str = Form("2-5"),
    primary_goal: str = Form("operacion_completa"),
    website: str = Form(""),
    tenant: dict = Depends(require_authenticated_tenant_raw),
):
    verify_same_origin(request)
    clean_name = company_name.strip()
    clean_phone = contact_phone.strip()
    if len(clean_name) < 2:
        return RedirectResponse(url="/onboarding?error=Ingresa+el+nombre+real+de+tu+empresa", status_code=303)
    if len(clean_phone) < 7:
        return RedirectResponse(url="/onboarding?error=Ingresa+un+teléfono+o+WhatsApp+de+contacto+válido", status_code=303)

    clean_curr = normalize_currency(currency)
    await complete_tenant_onboarding(
        tenant_id=tenant["tenant_id"],
        company_name=clean_name,
        industry=industry,
        country=country,
        currency=clean_curr,
        timezone_str=timezone,
        contact_phone=clean_phone,
        team_size=team_size,
        primary_goal=primary_goal,
        website=website,
    )
    await log_audit_event(
        tenant["tenant_id"],
        "onboarding.completed",
        "user",
        str(tenant["user_id"]),
        tenant["user_email"],
        "tenant",
        tenant["tenant_id"],
        get_client_ip(request),
        after_data={
            "company_name": clean_name[:80],
            "industry": industry[:60],
            "country": country[:10],
            "currency": clean_curr,
            "team_size": team_size[:30],
        },
    )
    if has_active_subscription(tenant):
        return RedirectResponse(url="/inbox", status_code=303)
    return RedirectResponse(url="/onboarding/plan", status_code=303)


@router.get("/onboarding/plan", response_class=HTMLResponse)
async def onboarding_choose_plan_page(
    currency: str = Query(""),
    tenant: dict = Depends(require_current_tenant),
):
    bill_curr = normalize_currency(currency or tenant.get("billing_currency") or tenant.get("default_currency"))
    cat = get_currency_catalog(bill_curr)

    curr_pills = "".join(
        f'<a href="/onboarding/plan?currency={c}" class="btn {"btn-primary" if bill_curr == c else "btn-ghost"}" style="padding:5px 12px;min-height:34px;font-size:12px;">{c}</a>'
        for c in ("MXN", "USD", "EUR")
    )

    plan_cards = ""
    for p_key, p_title, featured in (
        ("starter", "STARTER", False),
        ("growth", "GROWTH · RECOMENDADO", True),
        ("agency", "AGENCY / SCALE", False),
    ):
        spec = cat["plans"][p_key]
        border_style = "border:2px solid var(--brand);" if featured else ""
        plan_cards += f"""
        <div class="plan-box" style="{border_style}">
          <div style="display:flex;justify-content:space-between;align-items:center;">
            <strong style="font-size:11.5px;color:var(--brand);letter-spacing:0.06em;">{p_title}</strong>
          </div>
          <div style="font-size:26px;font-weight:800;" class="tabular">{html.escape(spec['monthly_price'])}<span style="font-size:13px;font-weight:500;color:var(--muted);">/mes</span></div>
          <div style="font-size:12.5px;color:var(--muted);flex:1;line-height:1.5;">{html.escape(spec['desc'])}</div>
          <div style="display:flex;gap:6px;flex-wrap:wrap;margin-top:8px;">
            <form method="post" action="/billing/checkout" style="margin:0;flex:1;">
              <input type="hidden" name="plan" value="{p_key}">
              <input type="hidden" name="billing" value="monthly">
              <input type="hidden" name="currency" value="{bill_curr}">
              <button type="submit" class="btn btn-primary" style="width:100%;font-size:12.5px;">Activar mensual</button>
            </form>
            <form method="post" action="/billing/checkout" style="margin:0;flex:1;">
              <input type="hidden" name="plan" value="{p_key}">
              <input type="hidden" name="billing" value="annual">
              <input type="hidden" name="currency" value="{bill_curr}">
              <button type="submit" class="btn btn-ghost" style="width:100%;font-size:12px;">Anual ({html.escape(spec['annual_price'])})</button>
            </form>
          </div>
        </div>
        """

    vip_html = render_vip_setup_card(tenant, default_currency="USD" if bill_curr == "USD" else "MXN", compact=True)

    page = f"""
    <!DOCTYPE html>
    <html lang="es">
    <head>
      <meta charset="UTF-8">
      <meta name="viewport" content="width=device-width, initial-scale=1.0">
      <title>Elige cómo empezar — {html.escape(tenant['company_name'])}</title>
      {BRAND_HEAD_ASSETS}
      {THEME_INIT_SCRIPT}
      {SAAS_CSS}
    </head>
    <body>
      <main style="max-width:1080px;margin:0 auto;padding:28px 18px 48px;">
        <div style="display:flex;justify-content:space-between;align-items:center;gap:12px;flex-wrap:wrap;margin-bottom:22px;">
          {brand_logo_html(30)}
          <div style="display:flex;align-items:center;gap:8px;flex-wrap:wrap;">
            <span class="badge" style="background:var(--brand-soft);color:var(--brand);border-color:var(--brand-border);">Paso 2 de 2 · Activación de {html.escape(tenant['company_name'])}</span>
            <a href="/inbox" class="btn btn-ghost" style="min-height:36px;font-size:12.5px;">Explorar el panel primero (Modo limitado) →</a>
          </div>
        </div>

        <div style="margin-bottom:20px;">
          <h1 style="margin:0 0 6px;font-size:28px;">Tu espacio de trabajo para {html.escape(tenant['company_name'])} está listo</h1>
          <p style="margin:0;color:var(--muted);font-size:14.5px;">
            Elige tu plan mensual para conectar canales oficiales y activar tu asistente de IA, o delega toda la implementación a nuestros especialistas.
          </p>
        </div>

        {vip_html}

        <div class="card">
          <div style="display:flex;justify-content:space-between;align-items:center;flex-wrap:wrap;gap:10px;margin-bottom:14px;">
            <div>
              <h2 style="margin:0;font-size:19px;">Planes de suscripción mensual o anual</h2>
              <div style="font-size:12.5px;color:var(--muted);margin-top:2px;">Sin permanencia forzosa. Ahorra hasta 16% en modalidad anual.</div>
            </div>
            <div style="display:flex;gap:6px;align-items:center;">{curr_pills}</div>
          </div>
          <div class="plan-grid">{plan_cards}</div>
        </div>

        <div style="text-align:center;margin-top:20px;">
          <a href="/inbox" class="btn btn-ghost" style="min-height:42px;padding:0 20px;">
            Continuar al panel en Modo Exploración Limitada (sin activar IA aún)
          </a>
        </div>
      </main>
    </body>
    </html>
    """
    return HTMLResponse(content=page)


@router.post("/billing/vip-setup-checkout")
async def billing_vip_setup_checkout(
    request: Request,
    currency: str = Form("USD"),
    tenant: dict = Depends(require_permission("billing.manage")),
):
    verify_same_origin(request)
    return create_vip_setup_checkout_redirect(tenant, currency)


@router.post("/billing/request-activation")
async def billing_request_activation(
    request: Request,
    requested_item: str = Form("growth"),
    currency: str = Form("MXN"),
    notes: str = Form(""),
    tenant: dict = Depends(require_permission("billing.manage")),
):
    verify_same_origin(request)
    clean_item = requested_item.strip()[:60]
    clean_curr = normalize_currency(currency)
    clean_notes = notes.strip()[:400]

    if clean_item == "vip_setup" and (tenant.get("vip_setup_status") or "none") == "none":
        await update_tenant_vip_setup(
            tenant["tenant_id"],
            "requested",
            notes=f"Solicitud asistida ({clean_curr}): {clean_notes}" if clean_notes else f"Solicitud asistida ({clean_curr})",
        )

    await log_audit_event(
        tenant["tenant_id"],
        "billing.activation_requested",
        "user",
        str(tenant["user_id"]),
        tenant["user_email"],
        "tenant",
        tenant["tenant_id"],
        get_client_ip(request),
        after_data={"requested_item": clean_item, "currency": clean_curr},
    )

    body_txt = (
        f"Nueva solicitud de activación comercial en panel.algorithmsoluciones.com\n\n"
        f"Empresa: {tenant.get('company_name')}\n"
        f"Tenant ID: {tenant.get('tenant_id')}\n"
        f"Usuario: {tenant.get('user_name')} ({tenant.get('user_email')})\n"
        f"Teléfono/WhatsApp: {tenant.get('contact_phone') or 'No especificado'}\n"
        f"Interés: {clean_item} ({clean_curr})\n"
        f"Comentarios: {clean_notes or 'Sin comentarios adicionales'}\n"
    )
    if SALES_CONTACT_EMAIL:
        await send_commercial_email(
            SALES_CONTACT_EMAIL,
            f"[Activación Growth OS] {tenant.get('company_name')} — {clean_item}",
            body_txt,
            company_name="Algorithm Soluciones",
        )
    return RedirectResponse(
        url="/billing?saved=Solicitud+enviada+correctamente.+Nuestro+equipo+te+contactará+en+breve+para+activar+tu+cuenta",
        status_code=303,
    )


@router.get("/superadmin", response_class=HTMLResponse)
async def superadmin_panel_page(
    saved: str = Query(""),
    error: str = Query(""),
    tenant: dict = Depends(require_superadmin),
):
    rows = await list_all_tenants_for_superadmin()
    total_tenants = len(rows)
    active_subs = sum(1 for r in rows if (r.get("subscription_status") or "").lower() in {"active", "trialing"} and (r.get("plan_tier") or "").lower() in {"starter", "growth", "agency"})
    vip_paid = sum(1 for r in rows if (r.get("vip_setup_status") or "").lower() in {"paid", "completed"})
    total_ai = sum(int(r.get("monthly_ai_used") or 0) for r in rows)

    def _opt(cur: str, val: str, lbl: str) -> str:
        sel = " selected" if (cur or "").lower() == val else ""
        return f'<option value="{val}"{sel}>{html.escape(lbl)}</option>'

    table_rows = ""
    for r in rows:
        tid = r["tenant_id"]
        plan_v = (r.get("plan_tier") or "none").lower()
        sub_v = (r.get("subscription_status") or "inactive").lower()
        vip_v = (r.get("vip_setup_status") or "none").lower()
        ob_ok = bool(r.get("onboarding_completed"))
        quota_v = str(r.get("monthly_quota_override") or "")
        notes_v = r.get("vip_setup_notes") or ""
        ob_badge = (
            '<span class="badge" style="background:var(--brand-soft);color:var(--brand);">Completado</span>'
            if ob_ok
            else '<span class="badge" style="background:var(--warning-soft);color:var(--warning);">Pendiente</span>'
        )
        table_rows += f"""
        <tr>
          <td>
            <div style="font-weight:700;color:var(--heading);">{html.escape(r['company_name'])}</div>
            <div style="font-size:11.5px;color:var(--muted);">{html.escape(r['owner_email'])}</div>
            <div style="font-size:11px;color:var(--muted-2);">{html.escape(tid)} · {html.escape(r.get('contact_phone') or 'Sin tel')} · {html.escape(r.get('created_label') or '')}</div>
          </td>
          <td>
            {ob_badge}
            <div style="font-size:11.5px;color:var(--muted);margin-top:4px;" class="tabular">
              IA mes: <strong>{int(r.get('monthly_ai_used') or 0)}</strong> · Canales: <strong>{int(r.get('configured_channels') or 0)}</strong> · Usuarios: <strong>{int(r.get('seats_count') or 0)}</strong>
            </div>
          </td>
          <td>
            <form method="post" action="/superadmin/tenant/update" style="display:grid;grid-template-columns:repeat(auto-fit,minmax(130px,1fr));gap:6px;align-items:center;margin:0;">
              <input type="hidden" name="target_tenant_id" value="{html.escape(tid, quote=True)}">
              <select name="plan_tier" class="select" style="padding:5px 8px;min-height:34px;font-size:12px;">
                {_opt(plan_v, "none", "Plan: Sin plan")}
                {_opt(plan_v, "starter", "Plan: Starter")}
                {_opt(plan_v, "growth", "Plan: Growth")}
                {_opt(plan_v, "agency", "Plan: Agency")}
              </select>
              <select name="subscription_status" class="select" style="padding:5px 8px;min-height:34px;font-size:12px;">
                {_opt(sub_v, "inactive", "Estado: Inactiva")}
                {_opt(sub_v, "active", "Estado: Activa")}
                {_opt(sub_v, "past_due", "Estado: Pago vencido")}
                {_opt(sub_v, "canceled", "Estado: Cancelada")}
              </select>
              <select name="vip_setup_status" class="select" style="padding:5px 8px;min-height:34px;font-size:12px;">
                {_opt(vip_v, "none", "VIP: No contratado")}
                {_opt(vip_v, "requested", "VIP: Solicitado")}
                {_opt(vip_v, "paid", "VIP: Pagado")}
                {_opt(vip_v, "completed", "VIP: Completado")}
              </select>
              <input class="input" type="number" name="monthly_quota_override" value="{html.escape(quota_v, quote=True)}" placeholder="Cuota IA custom" min="0" style="padding:5px 8px;min-height:34px;font-size:12px;">
              <input class="input" type="text" name="vip_setup_notes" value="{html.escape(notes_v, quote=True)}" placeholder="Nota interna / pago" maxlength="200" style="padding:5px 8px;min-height:34px;font-size:12px;">
              <label style="font-size:11.5px;display:flex;align-items:center;gap:4px;color:var(--muted);">
                <input type="checkbox" name="onboarding_completed" value="1"{" checked" if ob_ok else ""}> Onboarding OK
              </label>
              <button type="submit" class="btn btn-primary" style="padding:6px 12px;min-height:34px;font-size:12px;">Guardar</button>
            </form>
          </td>
        </tr>
        """

    body = f"""
    <div style="display:flex;justify-content:space-between;align-items:center;flex-wrap:wrap;gap:10px;margin-bottom:16px;">
      <div>
        <h1 style="margin:0;font-size:24px;">Control Superadmin — Algorithm Growth OS</h1>
        <p style="margin:4px 0 0;color:var(--muted);font-size:13.5px;">Activa planes manualmente (transferencia / SPEI), controla cuotas IA y gestiona implementaciones Llave en Mano.</p>
      </div>
      <span class="role-pill role-super" style="font-size:12px;padding:4px 12px;">Acceso Superadmin verificado</span>
    </div>
    {notice_box(saved, "ok")}{notice_box(error, "err")}

    <div class="kpi-grid">
      <div class="kpi-card"><div class="kpi-lbl">Empresas registradas</div><div class="kpi-val">{total_tenants}</div></div>
      <div class="kpi-card"><div class="kpi-lbl">Suscripciones activas</div><div class="kpi-val" style="color:var(--brand);">{active_subs}</div></div>
      <div class="kpi-card"><div class="kpi-lbl">VIP Setup pagados/listos</div><div class="kpi-val" style="color:var(--info);">{vip_paid}</div></div>
      <div class="kpi-card"><div class="kpi-lbl">Respuestas IA este mes</div><div class="kpi-val">{total_ai}</div></div>
    </div>

    <div class="card" style="padding:0;overflow:hidden;">
      <div class="table-wrap" style="border:none;">
        <table class="clean">
          <thead>
            <tr>
              <th style="min-width:220px;">Empresa / Dueño</th>
              <th style="min-width:170px;">Onboarding y uso</th>
              <th style="min-width:460px;">Control de plan, suscripción y Configuración VIP</th>
            </tr>
          </thead>
          <tbody>{table_rows or '<tr><td colspan="3" style="color:var(--muted);">No hay empresas registradas.</td></tr>'}</tbody>
        </table>
      </div>
    </div>
    """
    return HTMLResponse(content=shell(tenant, "superadmin", "Control Superadmin", body))


@router.post("/superadmin/tenant/update")
async def superadmin_update_tenant_route(
    request: Request,
    target_tenant_id: str = Form(...),
    plan_tier: str = Form("none"),
    subscription_status: str = Form("inactive"),
    vip_setup_status: str = Form("none"),
    vip_setup_notes: str = Form(""),
    monthly_quota_override: str = Form(""),
    onboarding_completed: str = Form(""),
    tenant: dict = Depends(require_superadmin),
):
    verify_same_origin(request)
    quota_int = None
    if monthly_quota_override.strip().isdigit() and int(monthly_quota_override.strip()) > 0:
        quota_int = int(monthly_quota_override.strip())

    await superadmin_update_tenant(
        tenant_id=target_tenant_id.strip(),
        plan_tier=plan_tier.strip().lower(),
        subscription_status=subscription_status.strip().lower(),
        vip_setup_status=vip_setup_status.strip().lower(),
        vip_setup_notes=vip_setup_notes,
        monthly_quota_override=quota_int,
        onboarding_completed=bool(onboarding_completed),
    )
    await log_audit_event(
        target_tenant_id.strip(),
        "superadmin.tenant_updated",
        "superadmin",
        str(tenant["user_id"]),
        tenant["user_email"],
        "tenant",
        target_tenant_id.strip(),
        get_client_ip(request),
        after_data={
            "plan_tier": plan_tier.strip().lower(),
            "subscription_status": subscription_status.strip().lower(),
            "vip_setup_status": vip_setup_status.strip().lower(),
            "monthly_quota_override": quota_int,
            "onboarding_completed": bool(onboarding_completed),
        },
    )
    return RedirectResponse(
        url=f"/superadmin?saved={quote(f'Empresa {target_tenant_id.strip()} actualizada correctamente')}",
        status_code=303,
    )
