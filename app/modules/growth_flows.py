import html
from urllib.parse import quote
import asyncpg
from fastapi import APIRouter, Depends, Form, Query, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from app.auth_helpers import validate_strong_password
from app.billing import (
    VIP_SETUP_TIERS,
    build_sales_whatsapp_url,
    create_vip_setup_checkout_redirect,
    is_stripe_checkout_ready,
    normalize_vip_tier,
    resolve_vip_setup_price_id,
)
from app.channels import sanitize_waba_id
from app.config import (
    APP_BASE_URL,
    SALES_CONTACT_EMAIL,
    SALES_WHATSAPP_DISPLAY,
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
from app.core.security_audit_engine import run_security_audit
from app.database import (
    complete_tenant_onboarding,
    get_tenant_by_id,
    get_user_by_email,
    list_all_tenants_for_superadmin,
    list_recent_security_alerts,
    list_security_audit_reports,
    register_tenant_and_owner,
    superadmin_update_tenant,
    update_tenant_billing_and_region,
    update_tenant_meta_webhook_creds,
    update_tenant_vip_setup,
    upsert_tenant_whatsapp_agent,
)
from app.email_service import send_commercial_email
from app.ui import (
    BRAND_HEAD_ASSETS,
    SAAS_CSS,
    THEME_INIT_SCRIPT,
    UI_ICONS,
    brand_logo_html,
    build_session_guard_script,
)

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

VIP_TIER_LABELS = {
    "none": "Ninguno",
    "chico": "Nivel 1 — Negocio Chico ($1,000 USD)",
    "mediano": "Nivel 2 — Negocio Mediano ($2,200 USD)",
    "enterprise": "Nivel 3 — Enterprise ($75,000 MXN)",
}


def render_vip_setup_card(tenant: dict, default_currency: str = "USD", compact: bool = False) -> str:
    """Renderiza la escalera de 3 niveles de Configuración Inicial Llave en Mano por Especialistas."""
    curr = "MXN" if (default_currency or "").strip().upper() == "MXN" else "USD"
    vip_status = (tenant.get("vip_setup_status") or "none").strip().lower()
    vip_tier_active = (tenant.get("vip_setup_tier") or "none").strip().lower()
    st_label, st_bg, st_fg = VIP_STATUS_META.get(vip_status, VIP_STATUS_META["none"])
    chk = UI_ICONS["check"]

    status_banner = ""
    if vip_status in {"paid", "completed"}:
        tier_lbl = VIP_TIER_LABELS.get(vip_tier_active, "Implementación Llave en Mano")
        wa_support = build_sales_whatsapp_url(tenant, f"Seguimiento de {tier_lbl}")
        status_banner = f"""
        <div style="display:flex;align-items:center;gap:10px;flex-wrap:wrap;padding:12px 14px;border-radius:10px;background:rgba(16,185,129,0.16);border:1px solid rgba(16,185,129,0.38);margin-bottom:16px;">
          <strong style="color:#6ee7b7;font-size:13.5px;">Tu paquete contratado: {html.escape(tier_lbl)} · {html.escape(st_label)}</strong>
          <a href="{html.escape(wa_support, quote=True)}" target="_blank" rel="noopener" class="btn btn-ghost" style="margin-left:auto;background:rgba(255,255,255,0.08);color:#fff;border-color:rgba(255,255,255,0.22);min-height:36px;">WhatsApp especialista ({html.escape(SALES_WHATSAPP_DISPLAY)})</a>
        </div>
        """

    tier_cards = ""
    for t_key in ("chico", "mediano", "enterprise"):
        t = VIP_SETUP_TIERS[t_key]
        is_featured = t_key == "mediano"
        is_owned = vip_tier_active == t_key and vip_status in {"paid", "completed"}
        primary_price = t["price_mxn_label"] if curr == "MXN" else t["price_usd_label"]
        alt_price = t["price_usd_label"] if curr == "MXN" else t["price_mxn_label"]
        stripe_ready = is_stripe_checkout_ready() and bool(resolve_vip_setup_price_id(t_key, curr))
        wa_url = build_sales_whatsapp_url(
            tenant,
            f"Configuración Inicial {t['level']} — {t['name']} ({t['price_usd_label']} / {t['price_mxn_label']})",
        )
        feats_html = "".join(
            f'<li style="display:flex;align-items:flex-start;gap:7px;font-size:12.5px;color:#dbe6f3;line-height:1.45;"><span class="vip-check">{chk}</span><span>{html.escape(feat)}</span></li>'
            for feat in t["features"]
        )
        border_css = "border:2px solid #27b78d;background:rgba(39,183,141,0.10);" if (is_featured or is_owned) else "border:1px solid rgba(255,255,255,0.14);background:rgba(255,255,255,0.05);"
        pay_label = "Pagar con tarjeta" if stripe_ready else "Solicitar pago único"
        tier_cards += f"""
        <div style="{border_css}border-radius:14px;padding:18px;display:flex;flex-direction:column;gap:10px;">
          <div style="display:flex;justify-content:space-between;align-items:center;gap:6px;flex-wrap:wrap;">
            <span class="badge" style="background:rgba(39,183,141,0.22);color:#5eead4;">{html.escape(t['level'])}</span>
            <span class="badge" style="background:rgba(255,255,255,0.1);color:#e2e8f0;">{html.escape('Contratado' if is_owned else t['badge'])}</span>
          </div>
          <h3 style="margin:0;font-size:17px;color:#ffffff;">{html.escape(t['name'])}</h3>
          <div>
            <div style="font-size:24px;font-weight:800;color:#ffffff;line-height:1.15;" class="tabular">{html.escape(primary_price)}</div>
            <div style="font-size:12px;color:#5eead4;font-weight:700;margin-top:2px;" class="tabular">o {html.escape(alt_price)} · Pago único</div>
          </div>
          <p style="margin:0;font-size:12.5px;color:#b8cbe0;line-height:1.45;">{html.escape(t['summary'])}</p>
          <ul style="list-style:none;padding:0;margin:4px 0 10px;display:flex;flex-direction:column;gap:7px;flex:1;">{feats_html}</ul>
          <form method="post" action="/billing/vip-setup-checkout" style="margin:0;display:flex;flex-direction:column;gap:6px;">
            <input type="hidden" name="tier" value="{t_key}">
            <div style="display:flex;gap:6px;">
              <select name="currency" class="select" style="width:92px;min-height:38px;padding:4px 8px;background:#0f2438;color:#ffffff;border-color:rgba(255,255,255,0.22);font-size:12px;">
                <option value="USD"{" selected" if curr == "USD" else ""}>USD</option>
                <option value="MXN"{" selected" if curr == "MXN" else ""}>MXN</option>
              </select>
              <button type="submit" class="btn btn-primary" style="flex:1;background:#27b78d;border-color:#27b78d;color:#052018;font-weight:800;min-height:38px;font-size:12.5px;">{html.escape(pay_label)}</button>
            </div>
          </form>
          <a href="{html.escape(wa_url, quote=True)}" target="_blank" rel="noopener" class="btn btn-ghost" style="width:100%;background:rgba(255,255,255,0.08);color:#ffffff;border-color:rgba(255,255,255,0.22);min-height:38px;font-size:12px;">
            WhatsApp ({html.escape(SALES_WHATSAPP_DISPLAY)})
          </a>
        </div>
        """

    title_size = "20px" if compact else "22px"
    return f"""
    <section id="vip-setup" class="vip-card">
      <div style="display:flex;justify-content:space-between;align-items:flex-start;flex-wrap:wrap;gap:12px;margin-bottom:16px;">
        <div style="max-width:740px;">
          <div style="display:flex;align-items:center;gap:8px;flex-wrap:wrap;margin-bottom:8px;">
            <span class="badge" style="background:rgba(39,183,141,0.2);color:#5eead4;border-color:rgba(39,183,141,0.38);">PAGO ÚNICO · HECHO POR ESPECIALISTAS</span>
            <span class="badge" style="background:{st_bg};color:{st_fg};">{html.escape(st_label)}</span>
          </div>
          <h2 style="margin:0 0 6px;font-size:{title_size};">Configuración Inicial Llave en Mano (3 Niveles)</h2>
          <p style="margin:0;color:#b8cbe0;font-size:13.5px;line-height:1.55;">
            Servicio opcional de implementación única (complementario a tu suscripción mensual SaaS). Nuestro equipo diseña, conecta, entrena y te entrega el sistema listo para vender.
          </p>
        </div>
      </div>
      {status_banner}
      <div style="display:grid;grid-template-columns:repeat(auto-fit,minmax(250px,1fr));gap:14px;">
        {tier_cards}
      </div>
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
      {build_session_guard_script(user_id=tenant.get("user_id", ""), tenant_id=tenant.get("tenant_id", ""))}
    </head>
    <body>
      <main class="onboarding-wrap">
        <div class="onboarding-card">
          <div style="display:flex;justify-content:space-between;align-items:center;gap:12px;flex-wrap:wrap;margin-bottom:20px;padding-bottom:16px;border-bottom:1px solid var(--border);">
            {brand_logo_html(30)}
            <div style="display:flex;align-items:center;gap:8px;">
              <span class="badge" style="background:var(--brand-soft);color:var(--brand);border-color:var(--brand-border);">Paso 1 de 2 · Perfil de empresa</span>
              <form method="post" action="/logout" style="margin:0;">
                <input type="hidden" name="csrf_token" value="{html.escape(tenant.get('csrf_token', ''), quote=True)}">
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
                <input class="input" name="company_name" value="{html.escape(company_val, quote=True)}" placeholder="Ej. Clínica Aura, Distribuidora Norte..." required minlength="2" maxlength="80">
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

    vip_html = render_vip_setup_card(tenant, default_currency="MXN" if bill_curr == "MXN" else "USD", compact=True)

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
      {build_session_guard_script(user_id=tenant.get("user_id", ""), tenant_id=tenant.get("tenant_id", ""))}
    </head>
    <body>
      <main style="max-width:1120px;margin:0 auto;padding:28px 18px 48px;">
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
            Elige tu plan mensual para conectar WhatsApp y encender tu asistente IA, o contrata uno de nuestros 3 niveles de Configuración Inicial Llave en Mano por Especialistas.
          </p>
        </div>

        {vip_html}

        <div class="card">
          <div style="display:flex;justify-content:space-between;align-items:center;flex-wrap:wrap;gap:10px;margin-bottom:14px;">
            <div>
              <h2 style="margin:0;font-size:19px;">Suscripción mensual o anual del SaaS</h2>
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
    tier: str = Form("chico"),
    currency: str = Form("USD"),
    tenant: dict = Depends(require_permission("billing.manage")),
):
    verify_same_origin(request)
    return create_vip_setup_checkout_redirect(tenant, tier=tier, currency=currency)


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

    if clean_item.startswith("vip_") and (tenant.get("vip_setup_status") or "none") == "none":
        req_tier = normalize_vip_tier(clean_item.replace("vip_", "").replace("setup", "chico"))
        await update_tenant_vip_setup(
            tenant["tenant_id"],
            "requested",
            vip_setup_tier=req_tier,
            notes=f"Solicitud asistida ({req_tier} · {clean_curr}): {clean_notes}" if clean_notes else f"Solicitud asistida ({req_tier} · {clean_curr})",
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
    tab: str = Query("tenants"),
    saved: str = Query(""),
    error: str = Query(""),
    tenant: dict = Depends(require_superadmin),
):
    active_subtab = "security" if tab == "security" else "tenants"
    tabs_nav = f"""
    <div style="display:flex;gap:8px;margin-bottom:16px;flex-wrap:wrap;">
      <a href="/superadmin?tab=tenants" class="btn {'btn-primary' if active_subtab == 'tenants' else 'btn-ghost'}" style="min-height:38px;">Empresas y Planes</a>
      <a href="/superadmin?tab=security" class="btn {'btn-primary' if active_subtab == 'security' else 'btn-ghost'}" style="min-height:38px;">{UI_ICONS['shield']}<span>Seguridad y Auditoría</span></a>
    </div>
    """

    if active_subtab == "security":
        reports = await list_security_audit_reports(limit=10)
        alerts = await list_recent_security_alerts(limit=20)
        latest = reports[0] if reports else None
        overall = (latest or {}).get("overall_status", "SIN EJECUTAR")
        st_col = "var(--brand)" if overall == "PASS" else ("var(--warning)" if overall in {"WARN", "ALERT"} else "var(--danger)")

        findings_html = ""
        if latest and latest.get("findings_json"):
            for f in latest["findings_json"]:
                sev = f.get("severity", "INFO")
                sc = "var(--danger)" if sev == "CRITICAL" else ("var(--warning)" if sev in {"HIGH", "MEDIUM"} else "var(--info)")
                findings_html += (
                    f"<div style='padding:10px 12px;border:1px solid var(--border);border-radius:10px;margin-bottom:8px;background:var(--card-2);'>"
                    f"<div style='display:flex;justify-content:space-between;gap:8px;'><strong>{html.escape(f.get('title', ''))}</strong>"
                    f"<span class='badge' style='color:{sc};'>{html.escape(sev)} · {html.escape(f.get('category', ''))}</span></div>"
                    f"<div style='font-size:12.5px;color:var(--muted);margin-top:4px;'>{html.escape(f.get('detail', ''))}</div></div>"
                )
        else:
            findings_html = "<p style='color:var(--brand);font-size:13.5px;margin:0;font-weight:600;'>Sin hallazgos críticos ni anomalías detectadas en la última auditoría.</p>"

        rep_rows = "".join(
            f"<tr><td>#{r['id']}</td><td>{html.escape(r['created_label'])}</td><td>{html.escape(r['triggered_by'])}</td>"
            f"<td><strong>{html.escape(r['overall_status'])}</strong></td>"
            f"<td>{r['critical_count']} / {r['high_count']} / {r['medium_count']}</td></tr>"
            for r in reports
        ) or "<tr><td colspan='5' style='color:var(--muted);'>Aún no hay reportes guardados. Ejecuta tu primera auditoría arriba.</td></tr>"

        alert_rows = "".join(
            f"<tr><td>{html.escape(a['created_label'])}</td><td><code>{html.escape(a['action'])}</code></td>"
            f"<td>{html.escape(a['tenant_id'] or '—')}</td><td>{html.escape(a['actor_label'] or '—')}</td>"
            f"<td>{html.escape(a['ip_address'] or '—')}</td></tr>"
            for a in alerts
        ) or "<tr><td colspan='5' style='color:var(--muted);'>Sin alertas de seguridad recientes.</td></tr>"

        body = f"""
        <div style="display:flex;justify-content:space-between;align-items:center;flex-wrap:wrap;gap:10px;margin-bottom:14px;">
          <div>
            <h1 style="margin:0;font-size:24px;">Seguridad y Auditoría Continua</h1>
            <p style="margin:4px 0 0;color:var(--muted);font-size:13.5px;">Monitoreo permanente exclusivo de Superadmin: integridad de paywall, Superadmin, logins fallidos, webhooks e IA.</p>
          </div>
          <form method="post" action="/superadmin/security/run-audit" style="margin:0;">
            <button type="submit" class="btn btn-primary">{UI_ICONS['shield']}<span>Ejecutar auditoría ahora</span></button>
          </form>
        </div>
        {tabs_nav}
        {notice_box(saved, "ok")}{notice_box(error, "err")}

        <div class="kpi-grid">
          <div class="kpi-card"><div class="kpi-lbl">Estado general</div><div class="kpi-val" style="color:{st_col};">{html.escape(overall)}</div></div>
          <div class="kpi-card"><div class="kpi-lbl">Críticas</div><div class="kpi-val" style="color:var(--danger);">{(latest or {}).get('critical_count', 0)}</div></div>
          <div class="kpi-card"><div class="kpi-lbl">Altas</div><div class="kpi-val" style="color:var(--warning);">{(latest or {}).get('high_count', 0)}</div></div>
          <div class="kpi-card"><div class="kpi-lbl">Logins fallidos (24h)</div><div class="kpi-val">{((latest or {}).get('metrics_json') or {}).get('failed_logins_24h', 0)}</div></div>
        </div>

        <div class="card">
          <h3 style="margin-top:0;">Hallazgos de la última auditoría ({html.escape((latest or {}).get('created_label', '—'))})</h3>
          {findings_html}
        </div>

        <div class="card">
          <h3 style="margin-top:0;">Historial de auditorías programadas y manuales</h3>
          <div class="table-wrap"><table class="clean">
            <thead><tr><th>ID</th><th>Fecha UTC</th><th>Origen</th><th>Estado</th><th>Crít / Alt / Med</th></tr></thead>
            <tbody>{rep_rows}</tbody>
          </table></div>
        </div>

        <div class="card">
          <h3 style="margin-top:0;">Eventos críticos de seguridad recientes</h3>
          <div class="table-wrap"><table class="clean">
            <thead><tr><th>Fecha UTC</th><th>Evento</th><th>Empresa</th><th>Actor</th><th>IP</th></tr></thead>
            <tbody>{alert_rows}</tbody>
          </table></div>
        </div>
        """
        return HTMLResponse(content=shell(tenant, "superadmin", "Seguridad y Auditoría", body))

    rows = await list_all_tenants_for_superadmin()
    total_tenants = len(rows)
    active_subs = sum(1 for r in rows if (r.get("subscription_status") or "").lower() in {"active", "trialing"} and (r.get("plan_tier") or "").lower() in {"starter", "growth", "agency"})
    vip_paid = sum(1 for r in rows if (r.get("vip_setup_status") or "").lower() in {"paid", "completed"})
    total_ai = sum(int(r.get("monthly_ai_used") or 0) for r in rows)

    def _opt(cur: str, val: str, lbl: str) -> str:
        sel = " selected" if (cur or "").lower() == val else ""
        return f'<option value="{val}"{sel}>{html.escape(lbl)}</option>'

    base_public_url = (APP_BASE_URL or "https://panel.algorithmsoluciones.com").rstrip("/")
    tz_select_opts = "".join(
        f'<option value="{tz}">{html.escape(lbl)}</option>' for tz, lbl in TIMEZONE_OPTIONS
    )

    table_rows = ""
    for r in rows:
        tid = r["tenant_id"]
        plan_v = (r.get("plan_tier") or "none").lower()
        sub_v = (r.get("subscription_status") or "inactive").lower()
        vip_v = (r.get("vip_setup_status") or "none").lower()
        vip_tier_v = (r.get("vip_setup_tier") or "none").lower()
        ob_ok = bool(r.get("onboarding_completed"))
        quota_v = str(r.get("monthly_quota_override") or "")
        notes_v = r.get("vip_setup_notes") or ""
        wa_name = r.get("wa_agent_name") or "Asistente WhatsApp"
        wa_phone = r.get("wa_phone_id") or ""
        wa_waba = r.get("wa_waba_id") or ""
        wa_has_tok = bool(r.get("wa_has_token"))
        wa_instr = r.get("wa_instructions") or ""
        wh_verify = r.get("webhook_verify_token") or ""
        has_wh_secret = bool(r.get("has_meta_app_secret"))
        tenant_wh_url = f"{base_public_url}/webhook/{tid}"

        ob_badge = (
            '<span class="badge" style="background:var(--brand-soft);color:var(--brand);">Completado</span>'
            if ob_ok
            else '<span class="badge" style="background:var(--warning-soft);color:var(--warning);">Pendiente</span>'
        )
        wa_badge = (
            '<span class="badge" style="background:var(--brand-soft);color:var(--brand);">WA listo</span>'
            if (wa_phone and wa_has_tok)
            else '<span class="badge" style="background:var(--surface-2);color:var(--muted);">WA pendiente</span>'
        )
        wh_badge = (
            '<span class="badge" style="background:var(--brand-soft);color:var(--brand);">Webhook BYO activo</span>'
            if (has_wh_secret and wh_verify)
            else '<span class="badge" style="background:var(--surface-2);color:var(--muted);">Webhook global</span>'
        )
        wa_tok_ph = (
            "Token guardado y cifrado (dejar vacío para conservar)"
            if wa_has_tok
            else "Access Token permanente de WhatsApp Cloud API"
        )
        wh_sec_ph = (
            "App Secret guardado y cifrado (vacío para conservar)"
            if has_wh_secret
            else "Meta App Secret propio del cliente (solo BYO Meta App)"
        )
        table_rows += f"""
        <tr>
          <td>
            <div style="font-weight:700;color:var(--heading);">{html.escape(r['company_name'])}</div>
            <div style="font-size:11.5px;color:var(--muted);">{html.escape(r['owner_email'])}</div>
            <div style="font-size:11px;color:var(--muted-2);">{html.escape(tid)} · {html.escape(r.get('contact_phone') or 'Sin tel')} · {html.escape(r.get('created_label') or '')}</div>
          </td>
          <td>
            <div style="display:flex;gap:4px;flex-wrap:wrap;">{ob_badge}{wa_badge}{wh_badge}</div>
            <div style="font-size:11.5px;color:var(--muted);margin-top:4px;" class="tabular">
              IA mes: <strong>{int(r.get('monthly_ai_used') or 0)}</strong> · Canales: <strong>{int(r.get('configured_channels') or 0)}</strong> · Usuarios: <strong>{int(r.get('seats_count') or 0)}</strong>
            </div>
          </td>
          <td>
            <form method="post" action="/superadmin/tenant/update" style="display:grid;grid-template-columns:repeat(auto-fit,minmax(130px,1fr));gap:6px;align-items:center;margin:0;">
              <input type="hidden" name="target_tenant_id" value="{html.escape(tid, quote=True)}">
              <select name="plan_tier" class="select" style="padding:5px 8px;min-height:34px;font-size:12px;">
                {_opt(plan_v, "none", "SaaS: Sin plan")}
                {_opt(plan_v, "starter", "SaaS: Starter")}
                {_opt(plan_v, "growth", "SaaS: Growth")}
                {_opt(plan_v, "agency", "SaaS: Agency")}
              </select>
              <select name="subscription_status" class="select" style="padding:5px 8px;min-height:34px;font-size:12px;">
                {_opt(sub_v, "inactive", "Estado: Inactiva")}
                {_opt(sub_v, "active", "Estado: Activa")}
                {_opt(sub_v, "past_due", "Estado: Pago vencido")}
                {_opt(sub_v, "canceled", "Estado: Cancelada")}
              </select>
              <select name="vip_setup_tier" class="select" style="padding:5px 8px;min-height:34px;font-size:12px;">
                {_opt(vip_tier_v, "none", "Impl.: Ninguno")}
                {_opt(vip_tier_v, "chico", "Impl.: Nivel 1 Chico")}
                {_opt(vip_tier_v, "mediano", "Impl.: Nivel 2 Mediano")}
                {_opt(vip_tier_v, "enterprise", "Impl.: Nivel 3 Enterprise")}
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
            <details style="margin-top:8px;padding:8px 10px;border:1px solid var(--border);border-radius:8px;background:var(--card-2);">
              <summary style="cursor:pointer;font-size:12px;font-weight:700;color:var(--brand);">Configurar WhatsApp y Webhook propio</summary>
              <form method="post" action="/superadmin/tenant/whatsapp" style="display:flex;flex-direction:column;gap:8px;margin-top:10px;">
                <input type="hidden" name="target_tenant_id" value="{html.escape(tid, quote=True)}">
                <div style="display:grid;grid-template-columns:repeat(auto-fit,minmax(160px,1fr));gap:6px;">
                  <input class="input" name="wa_agent_name" value="{html.escape(wa_name, quote=True)}" placeholder="Nombre asistente WA" maxlength="80" style="padding:6px 8px;font-size:12px;">
                  <input class="input" name="wa_phone_id" value="{html.escape(wa_phone, quote=True)}" placeholder="Phone Number ID" maxlength="60" style="padding:6px 8px;font-size:12px;">
                  <input class="input" name="wa_waba_id" value="{html.escape(wa_waba, quote=True)}" placeholder="WABA ID (numérico)" maxlength="60" inputmode="numeric" style="padding:6px 8px;font-size:12px;">
                </div>
                <input class="input" type="password" name="wa_access_token" autocomplete="new-password" placeholder="{html.escape(wa_tok_ph, quote=True)}" style="padding:6px 8px;font-size:12px;">
                <textarea class="textarea" name="wa_system_instructions" rows="2" maxlength="2000" placeholder="Instrucciones comerciales del asistente WhatsApp..." style="font-size:12px;">{html.escape(wa_instr)}</textarea>
                <div style="border-top:1px dashed var(--border);padding-top:8px;font-size:11.5px;color:var(--muted);">
                  <div><strong>Webhook BYO Meta App (opcional):</strong> <code>{html.escape(tenant_wh_url)}</code></div>
                  <div style="display:grid;grid-template-columns:repeat(auto-fit,minmax(180px,1fr));gap:6px;margin-top:6px;">
                    <input class="input" type="password" name="meta_app_secret" autocomplete="new-password" placeholder="{html.escape(wh_sec_ph, quote=True)}" style="padding:6px 8px;font-size:12px;">
                    <input class="input" name="webhook_verify_token" value="{html.escape(wh_verify, quote=True)}" placeholder="Verify Token (se autogenera si vacío)" maxlength="120" style="padding:6px 8px;font-size:12px;">
                  </div>
                  <label style="display:inline-flex;align-items:center;gap:5px;margin-top:6px;">
                    <input type="checkbox" name="rotate_verify_token" value="1"> Rotar Verify Token automáticamente
                  </label>
                </div>
                <div>
                  <button type="submit" class="btn btn-primary" style="padding:6px 12px;min-height:32px;font-size:12px;">Guardar credenciales WhatsApp</button>
                </div>
              </form>
            </details>
          </td>
        </tr>
        """

    body = f"""
    <div style="display:flex;justify-content:space-between;align-items:center;flex-wrap:wrap;gap:10px;margin-bottom:14px;">
      <div>
        <h1 style="margin:0;font-size:24px;">Control Superadmin — Algorithm Growth OS</h1>
        <p style="margin:4px 0 0;color:var(--muted);font-size:13.5px;">Da de alta clientes nuevos llave en mano, activa planes manualmente, configura credenciales WhatsApp por tenant y audita la seguridad.</p>
      </div>
      <span class="role-pill role-super" style="font-size:12px;padding:4px 12px;">Superadmin: {html.escape(tenant['user_email'])}</span>
    </div>
    {tabs_nav}
    {notice_box(saved, "ok")}{notice_box(error, "err")}

    <div class="kpi-grid">
      <div class="kpi-card"><div class="kpi-lbl">Empresas registradas</div><div class="kpi-val">{total_tenants}</div></div>
      <div class="kpi-card"><div class="kpi-lbl">Suscripciones activas</div><div class="kpi-val" style="color:var(--brand);">{active_subs}</div></div>
      <div class="kpi-card"><div class="kpi-lbl">Implementaciones VIP</div><div class="kpi-val" style="color:var(--info);">{vip_paid}</div></div>
      <div class="kpi-card"><div class="kpi-lbl">Respuestas IA este mes</div><div class="kpi-val">{total_ai}</div></div>
    </div>

    <details class="card" style="margin-bottom:16px;border-color:var(--brand-border);">
      <summary style="cursor:pointer;font-weight:700;font-size:15px;color:var(--heading);">+ Dar de alta nueva empresa (Tenant + Dueño + WhatsApp)</summary>
      <form method="post" action="/superadmin/tenant/create" style="display:flex;flex-direction:column;gap:12px;margin-top:14px;">
        <div style="display:grid;grid-template-columns:repeat(auto-fit,minmax(210px,1fr));gap:10px;">
          <div>
            <label style="font-size:11.5px;color:var(--muted);display:block;margin-bottom:4px;">Nombre de la empresa *</label>
            <input class="input" name="company_name" placeholder="Ej. Clínica Aura" required minlength="2" maxlength="80">
          </div>
          <div>
            <label style="font-size:11.5px;color:var(--muted);display:block;margin-bottom:4px;">Nombre completo del dueño *</label>
            <input class="input" name="owner_name" placeholder="Ej. Ana López" required maxlength="80">
          </div>
          <div>
            <label style="font-size:11.5px;color:var(--muted);display:block;margin-bottom:4px;">Correo del dueño *</label>
            <input class="input" type="email" name="owner_email" placeholder="dueno@empresa.com" required maxlength="160">
          </div>
          <div>
            <label style="font-size:11.5px;color:var(--muted);display:block;margin-bottom:4px;">Contraseña inicial segura *</label>
            <input class="input" type="password" name="owner_password" autocomplete="new-password" placeholder="Mín. 8 chars, mayús, núm y símbolo" required minlength="8">
          </div>
          <div>
            <label style="font-size:11.5px;color:var(--muted);display:block;margin-bottom:4px;">Plan SaaS</label>
            <select name="plan_tier" class="select">
              <option value="growth" selected>Growth</option>
              <option value="starter">Starter</option>
              <option value="agency">Agency / Scale</option>
              <option value="none">Sin plan</option>
            </select>
          </div>
          <div>
            <label style="font-size:11.5px;color:var(--muted);display:block;margin-bottom:4px;">Estado suscripción</label>
            <select name="subscription_status" class="select">
              <option value="active" selected>Activa</option>
              <option value="inactive">Inactiva</option>
            </select>
          </div>
          <div>
            <label style="font-size:11.5px;color:var(--muted);display:block;margin-bottom:4px;">Moneda</label>
            <select name="currency" class="select">
              <option value="MXN" selected>MXN</option>
              <option value="USD">USD</option>
              <option value="EUR">EUR</option>
            </select>
          </div>
          <div>
            <label style="font-size:11.5px;color:var(--muted);display:block;margin-bottom:4px;">Zona horaria</label>
            <select name="timezone" class="select">{tz_select_opts}</select>
          </div>
          <div>
            <label style="font-size:11.5px;color:var(--muted);display:block;margin-bottom:4px;">Sitio web (opcional)</label>
            <input class="input" name="website" placeholder="https://empresa.com" maxlength="120">
          </div>
        </div>

        <div style="border-top:1px solid var(--border);padding-top:12px;">
          <div style="font-size:12.5px;font-weight:700;margin-bottom:8px;">Credenciales WhatsApp Cloud API del cliente (opcional — se pueden añadir después)</div>
          <div style="display:grid;grid-template-columns:repeat(auto-fit,minmax(210px,1fr));gap:10px;">
            <input class="input" name="wa_agent_name" placeholder="Nombre del asistente (ej. Asistente Ventas)" maxlength="80">
            <input class="input" name="wa_phone_id" placeholder="Phone Number ID" maxlength="60">
            <input class="input" name="wa_waba_id" placeholder="WABA ID (numérico)" maxlength="60" inputmode="numeric">
            <input class="input" type="password" name="wa_access_token" autocomplete="new-password" placeholder="Access Token permanente (cifrado)">
          </div>
          <textarea class="textarea" name="wa_system_instructions" rows="2" maxlength="2000" style="margin-top:8px;" placeholder="Instrucciones comerciales del asistente (opcional)"></textarea>
          <div style="display:grid;grid-template-columns:repeat(auto-fit,minmax(240px,1fr));gap:10px;margin-top:8px;">
            <input class="input" type="password" name="meta_app_secret" autocomplete="new-password" placeholder="Meta App Secret propio (solo si usa su propia Meta App)">
            <input class="input" name="webhook_verify_token" placeholder="Webhook Verify Token propio (opcional, autogenerado si vacío)" maxlength="120">
          </div>
        </div>

        <div>
          <button type="submit" class="btn btn-primary">Crear empresa y activar</button>
        </div>
      </form>
    </details>

    <div class="card" style="padding:0;overflow:hidden;">
      <div class="table-wrap" style="border:none;">
        <table class="clean">
          <thead>
            <tr>
              <th style="min-width:220px;">Empresa / Dueño</th>
              <th style="min-width:170px;">Onboarding y uso</th>
              <th style="min-width:500px;">Control de plan SaaS y Configuración Inicial (3 niveles)</th>
            </tr>
          </thead>
          <tbody>{table_rows or '<tr><td colspan="3" style="color:var(--muted);">No hay empresas registradas.</td></tr>'}</tbody>
        </table>
      </div>
    </div>
    """
    return HTMLResponse(content=shell(tenant, "superadmin", "Control Superadmin", body))


@router.post("/superadmin/security/run-audit")
async def superadmin_run_security_audit(
    request: Request,
    tenant: dict = Depends(require_superadmin),
):
    verify_same_origin(request)
    report = await run_security_audit(triggered_by=f"superadmin:{tenant['user_email']}", save_to_db=True)
    summary_msg = (
        f"Auditoría completada — Estado: {report['overall_status']} "
        f"({report['critical_count']} críticas, {report['high_count']} altas)"
    )
    return RedirectResponse(
        url=f"/superadmin?tab=security&saved={quote(summary_msg)}",
        status_code=303,
    )


@router.post("/superadmin/tenant/update")
async def superadmin_update_tenant_route(
    request: Request,
    target_tenant_id: str = Form(...),
    plan_tier: str = Form("none"),
    subscription_status: str = Form("inactive"),
    vip_setup_tier: str = Form("none"),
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
        vip_setup_tier=vip_setup_tier.strip().lower(),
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
            "vip_setup_tier": vip_setup_tier.strip().lower(),
            "vip_setup_status": vip_setup_status.strip().lower(),
            "monthly_quota_override": quota_int,
            "onboarding_completed": bool(onboarding_completed),
        },
    )
    return RedirectResponse(
        url=f"/superadmin?saved={quote(f'Empresa {target_tenant_id.strip()} actualizada correctamente')}",
        status_code=303,
    )


@router.post("/superadmin/tenant/create")
async def superadmin_create_tenant_route(
    request: Request,
    company_name: str = Form(...),
    owner_name: str = Form(...),
    owner_email: str = Form(...),
    owner_password: str = Form(...),
    plan_tier: str = Form("growth"),
    subscription_status: str = Form("active"),
    currency: str = Form("MXN"),
    timezone: str = Form("America/Mexico_City"),
    website: str = Form(""),
    wa_agent_name: str = Form(""),
    wa_phone_id: str = Form(""),
    wa_waba_id: str = Form(""),
    wa_access_token: str = Form(""),
    wa_system_instructions: str = Form(""),
    meta_app_secret: str = Form(""),
    webhook_verify_token: str = Form(""),
    tenant: dict = Depends(require_superadmin),
):
    verify_same_origin(request)
    clean_company = company_name.strip()
    clean_email = owner_email.strip().lower()
    clean_waba = wa_waba_id.strip()
    if len(clean_company) < 2 or not clean_email:
        return RedirectResponse(
            url="/superadmin?error=Nombre+de+empresa+y+correo+del+dueño+son+obligatorios",
            status_code=303,
        )
    ok_pw, err_pw = validate_strong_password(owner_password)
    if not ok_pw:
        return RedirectResponse(url=f"/superadmin?error={quote(err_pw)}", status_code=303)
    if clean_waba and not sanitize_waba_id(clean_waba):
        return RedirectResponse(
            url="/superadmin?error=El+WABA+ID+debe+ser+numérico+(5+a+32+dígitos)",
            status_code=303,
        )
    if await get_user_by_email(clean_email):
        return RedirectResponse(
            url="/superadmin?error=Ese+correo+de+dueño+ya+está+registrado",
            status_code=303,
        )

    safe_plan = plan_tier.strip().lower() if plan_tier.strip().lower() in {"none", "starter", "growth", "agency"} else "growth"
    safe_sub = subscription_status.strip().lower() if subscription_status.strip().lower() in {"active", "inactive", "trialing"} else "active"
    clean_curr = normalize_currency(currency)

    new_tid, new_uid = await register_tenant_and_owner(
        company_name=clean_company,
        email=clean_email,
        password=owner_password,
        website=website,
        auth_provider="local",
        plan_tier=safe_plan,
        full_name=owner_name.strip()[:80],
        onboarding_completed=True,
        subscription_status=safe_sub,
    )
    await update_tenant_billing_and_region(
        tenant_id=new_tid,
        default_currency=clean_curr,
        billing_currency=clean_curr,
        timezone=timezone.strip()[:60] or "America/Mexico_City",
        overage_mode="pay_as_you_go",
        allowed_widget_origins="",
    )

    wa_configured = False
    if wa_phone_id.strip() or clean_waba or wa_access_token.strip():
        try:
            await upsert_tenant_whatsapp_agent(
                tenant_id=new_tid,
                agent_name=wa_agent_name or f"Asistente WhatsApp {clean_company[:40]}",
                channel_account_id=wa_phone_id,
                waba_id=clean_waba,
                access_token=wa_access_token,
                system_instructions=wa_system_instructions,
            )
            wa_configured = True
        except asyncpg.UniqueViolationError:
            return RedirectResponse(
                url=f"/superadmin?error={quote(f'Empresa {new_tid} creada, pero ese Phone Number ID ya pertenece a otro cliente')}",
                status_code=303,
            )

    wh_meta = {"has_meta_app_secret": False, "webhook_verify_token": ""}
    if meta_app_secret.strip() or webhook_verify_token.strip():
        wh_meta = await update_tenant_meta_webhook_creds(
            tenant_id=new_tid,
            meta_app_secret=meta_app_secret,
            webhook_verify_token=webhook_verify_token,
        )

    await log_audit_event(
        new_tid,
        "superadmin.tenant_created",
        "superadmin",
        str(tenant["user_id"]),
        tenant["user_email"],
        "tenant",
        new_tid,
        get_client_ip(request),
        after_data={
            "company_name": clean_company[:80],
            "owner_email": clean_email,
            "owner_user_id": new_uid,
            "plan_tier": safe_plan,
            "subscription_status": safe_sub,
            "wa_configured": wa_configured,
            "wa_token_configured": bool(wa_access_token.strip()),
            "has_meta_app_secret": bool(wh_meta.get("has_meta_app_secret")),
        },
    )
    return RedirectResponse(
        url=f"/superadmin?saved={quote(f'Empresa {clean_company} ({new_tid}) creada y activada correctamente')}",
        status_code=303,
    )


@router.post("/superadmin/tenant/whatsapp")
async def superadmin_update_tenant_whatsapp_route(
    request: Request,
    target_tenant_id: str = Form(...),
    wa_agent_name: str = Form("Asistente WhatsApp"),
    wa_phone_id: str = Form(""),
    wa_waba_id: str = Form(""),
    wa_access_token: str = Form(""),
    wa_system_instructions: str = Form(""),
    meta_app_secret: str = Form(""),
    webhook_verify_token: str = Form(""),
    rotate_verify_token: str = Form(""),
    tenant: dict = Depends(require_superadmin),
):
    verify_same_origin(request)
    tid = target_tenant_id.strip()
    target = await get_tenant_by_id(tid)
    if not target:
        return RedirectResponse(url="/superadmin?error=Empresa+no+encontrada", status_code=303)

    clean_waba = wa_waba_id.strip()
    if clean_waba and not sanitize_waba_id(clean_waba):
        return RedirectResponse(
            url="/superadmin?error=El+WABA+ID+debe+ser+numérico+(5+a+32+dígitos)",
            status_code=303,
        )

    agent_id = 0
    action_taken = "unchanged"
    if wa_phone_id.strip() or clean_waba or wa_access_token.strip() or wa_system_instructions.strip():
        try:
            agent_id, action_taken = await upsert_tenant_whatsapp_agent(
                tenant_id=tid,
                agent_name=wa_agent_name,
                channel_account_id=wa_phone_id,
                waba_id=clean_waba,
                access_token=wa_access_token,
                system_instructions=wa_system_instructions,
            )
        except asyncpg.UniqueViolationError:
            return RedirectResponse(
                url="/superadmin?error=Ese+Phone+Number+ID+ya+está+asignado+a+otro+cliente",
                status_code=303,
            )

    wh_meta = await update_tenant_meta_webhook_creds(
        tenant_id=tid,
        meta_app_secret=meta_app_secret,
        webhook_verify_token=webhook_verify_token,
        rotate_verify_token=bool(rotate_verify_token),
    )

    await log_audit_event(
        tid,
        "superadmin.tenant_whatsapp_updated",
        "superadmin",
        str(tenant["user_id"]),
        tenant["user_email"],
        "agent",
        str(agent_id or tid),
        get_client_ip(request),
        after_data={
            "action": action_taken,
            "wa_phone_id": wa_phone_id.strip()[:60],
            "wa_waba_id": clean_waba[:60],
            "token_updated": bool(wa_access_token.strip()),
            "has_meta_app_secret": bool(wh_meta.get("has_meta_app_secret")),
            "verify_token_rotated": bool(rotate_verify_token),
        },
    )
    return RedirectResponse(
        url=f"/superadmin?saved={quote(f'Credenciales WhatsApp y Webhook actualizadas para {tid}')}",
        status_code=303,
    )
