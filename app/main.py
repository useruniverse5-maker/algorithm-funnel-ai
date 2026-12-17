from contextlib import asynccontextmanager
import hashlib
import hmac
import html
import json
import secrets
from urllib.parse import urlencode, urlparse
import uuid
import httpx
from fastapi import BackgroundTasks, Depends, FastAPI, Form, Header, HTTPException, Query, Request, status
from fastapi.responses import HTMLResponse, RedirectResponse, Response
from app.billing import (
    PLAN_LIMITS,
    create_checkout_redirect,
    create_customer_portal_redirect,
    router as billing_router,
)
from app.channels import parse_meta_webhook
from app.config import (
    ALLOW_INSECURE_WEBHOOK,
    APP_BASE_URL,
    APP_SECRET,
    DEBUG_DOCS,
    GOOGLE_CLIENT_ID,
    GOOGLE_CLIENT_SECRET,
    IS_PRODUCTION,
    VERIFY_TOKEN,
)
from app.database import (
    add_knowledge_doc,
    close_db,
    create_agent,
    create_funnel,
    delete_agent,
    delete_knowledge_doc,
    enqueue_funnel_runs_for_trigger,
    fetch_dashboard_data,
    get_knowledge_docs,
    get_monthly_usage_count,
    get_tenant_by_id,
    get_user_by_email,
    get_user_by_id,
    init_db,
    list_funnels,
    list_recent_funnel_runs,
    list_tenant_agents,
    regenerate_webhook_lead_key,
    register_tenant_and_owner,
    save_lead,
    save_message,
    toggle_agent_status,
    toggle_funnel,
    update_tenant_email_branding,
    update_tenant_settings,
    update_user_password,
)
from app.email_service import render_branded_email_html, send_commercial_email
from app.processor import (
    close_http_client,
    init_http_client,
    process_incoming_message,
    send_outbound_message,
    set_ai_paused,
)
from app.redis_client import (
    clear_failed_logins,
    close_redis,
    consume_oauth_state,
    enqueue_job,
    init_redis,
    is_duplicate_message,
    is_login_blocked,
    record_failed_login,
    store_oauth_state,
)
from app.schemas import WidgetChatRequest
from app.security import (
    create_password_reset_token,
    create_session_token,
    validate_production_secrets,
    verify_password,
    verify_password_reset_token,
    verify_session_token,
)
from app.shopify_service import verify_shopify_hmac
from app.ui import SAAS_CSS, THEME_INIT_SCRIPT, render_app_shell, render_landing_page

MAX_MESSAGE_CHARS = 1500
COOKIE_NAME = "saas_session"

CHANNEL_BADGES = {
    "whatsapp": ("🟢 WhatsApp", "#065f46", "#a7f3d0"),
    "messenger": ("🔵 Messenger", "#1e3a8a", "#bfdbfe"),
    "instagram": ("🟣 Instagram", "#701a75", "#f5d0fe"),
    "web_widget": ("🌐 Web Chat", "#0f766e", "#99f6e4"),
    "email_agent": ("✉️ Agente Email", "#3730a3", "#c7d2fe"),
    "sms": ("📲 SMS Twilio", "#4c1d95", "#ddd6fe"),
    "meta_ads_copilot": ("📊 Copiloto Ads", "#92400e", "#fde68a"),
    "meta_lead_ads": ("🎯 Meta Lead Ads", "#831843", "#fbcfe8"),
    "google_ads": ("🔍 Google Ads", "#1e40af", "#bfdbfe"),
    "web_form": ("📝 Formulario Web", "#155e75", "#a5f3fc"),
    "shopify": ("🛍️ Shopify", "#064e3b", "#6ee7b7"),
}

PLAN_LABELS = {
    "starter": "Starter (49 €/mes)",
    "growth": "Growth (119 €/mes · 14 días gratis)",
    "agency": "Agency / Scale (279 €/mes)",
    "setup": "Setup llave en mano",
}

GOOGLE_SVG = (
    '<svg width="18" height="18" viewBox="0 0 48 48" aria-hidden="true">'
    '<path fill="#EA4335" d="M24 9.5c3.54 0 6.71 1.22 9.21 3.6l6.85-6.85C35.9 2.38 30.47 0 24 0 14.62 0 6.51 5.38 2.56 13.22l7.98 6.19C12.43 13.72 17.74 9.5 24 9.5z"/>'
    '<path fill="#4285F4" d="M46.98 24.55c0-1.57-.15-3.09-.38-4.55H24v9.02h12.94c-.58 2.96-2.26 5.48-4.78 7.18l7.73 6c4.51-4.18 7.09-10.36 7.09-17.65z"/>'
    '<path fill="#FBBC05" d="M10.53 28.59c-.48-1.45-.76-2.99-.76-4.59s.27-3.14.76-4.59l-7.98-6.19C.92 16.46 0 20.12 0 24c0 3.88.92 7.54 2.56 10.78l7.97-6.19z"/>'
    '<path fill="#34A853" d="M24 48c6.48 0 11.93-2.13 15.89-5.81l-7.73-6c-2.15 1.45-4.92 2.3-8.16 2.3-6.26 0-11.57-4.22-13.47-9.91l-7.98 6.19C6.51 42.62 14.62 48 24 48z"/>'
    "</svg>"
)

INBOX_JS = """
<script>
  (function() {
    var rows = Array.prototype.slice.call(document.querySelectorAll(".conv-row"));
    var threads = Array.prototype.slice.call(document.querySelectorAll(".thread-pane"));
    var ctxs = Array.prototype.slice.call(document.querySelectorAll(".ctx-pane"));
    var searchInp = document.getElementById("ibxSearch");
    var pills = Array.prototype.slice.call(document.querySelectorAll(".fpill"));
    var simBtn = document.getElementById("toggleSimBtn");
    var simBox = document.getElementById("simPanel");
    var activeChannel = "all";

    function selectChat(idx) {
      rows.forEach(function(r) { r.classList.toggle("active", r.getAttribute("data-idx") === idx); });
      threads.forEach(function(t) { t.classList.toggle("active", t.getAttribute("data-idx") === idx); });
      ctxs.forEach(function(c) { c.classList.toggle("active", c.getAttribute("data-idx") === idx); });
      var activeMsgs = document.querySelector(".thread-pane.active .thread-msgs");
      if (activeMsgs) activeMsgs.scrollTop = activeMsgs.scrollHeight;
    }

    rows.forEach(function(r) {
      r.addEventListener("click", function() { selectChat(r.getAttribute("data-idx")); });
    });

    function applyFilter() {
      var q = (searchInp ? searchInp.value : "").toLowerCase().trim();
      var firstVisible = null;
      rows.forEach(function(r) {
        var ch = r.getAttribute("data-channel") || "";
        var hay = (r.getAttribute("data-search") || "").toLowerCase();
        var okCh = activeChannel === "all" || ch === activeChannel;
        var okQ = !q || hay.indexOf(q) !== -1;
        var show = okCh && okQ;
        r.style.display = show ? "flex" : "none";
        if (show && firstVisible === null) firstVisible = r.getAttribute("data-idx");
      });
      var currentActive = document.querySelector(".conv-row.active");
      if ((!currentActive || currentActive.style.display === "none") && firstVisible !== null) {
        selectChat(firstVisible);
      }
    }

    if (searchInp) searchInp.addEventListener("input", applyFilter);
    pills.forEach(function(p) {
      p.addEventListener("click", function() {
        pills.forEach(function(x) { x.classList.remove("active"); });
        p.classList.add("active");
        activeChannel = p.getAttribute("data-filter") || "all";
        applyFilter();
      });
    });

    if (simBtn && simBox) {
      simBtn.addEventListener("click", function() { simBox.classList.toggle("open"); });
    }

    document.querySelectorAll("[data-focus-reply]").forEach(function(btn) {
      btn.addEventListener("click", function() {
        var inp = document.querySelector(".thread-pane.active input[name='reply_text']");
        if (inp) inp.focus();
      });
    });

    var firstMsgs = document.querySelector(".thread-pane.active .thread-msgs");
    if (firstMsgs) firstMsgs.scrollTop = firstMsgs.scrollHeight;
  })();
</script>
"""


@asynccontextmanager
async def lifespan(app: FastAPI):
    validate_production_secrets()
    await init_redis()
    await init_db()
    await init_http_client()
    yield
    await close_http_client()
    await close_db()
    await close_redis()


app = FastAPI(
    title="Algorithm Funnel AI — Omnichannel Revenue SaaS",
    version="10.0.0",
    docs_url="/docs" if DEBUG_DOCS else None,
    redoc_url=None,
    openapi_url="/openapi.json" if DEBUG_DOCS else None,
    lifespan=lifespan,
)

app.include_router(billing_router)


@app.middleware("http")
async def add_security_headers(request: Request, call_next):
    response = await call_next(request)
    if request.url.path in {"/widget.js", "/api/widget/chat"}:
        response.headers["Access-Control-Allow-Origin"] = "*"
        response.headers["Access-Control-Allow-Methods"] = "GET, POST, OPTIONS"
        response.headers["Access-Control-Allow-Headers"] = "Content-Type"
        return response

    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["X-Frame-Options"] = "DENY"
    response.headers["Referrer-Policy"] = "strict-origin-when-cross-origin"
    response.headers["Permissions-Policy"] = "geolocation=(), microphone=(), camera=()"
    response.headers["Content-Security-Policy"] = (
        "default-src 'self'; img-src 'self' https: data:; style-src 'self' 'unsafe-inline'; "
        "script-src 'self' 'unsafe-inline'; form-action 'self'; frame-ancestors 'none';"
    )
    if IS_PRODUCTION:
        response.headers["Strict-Transport-Security"] = "max-age=31536000; includeSubDomains"
    return response


def _get_client_ip(request: Request) -> str:
    forwarded = request.headers.get("x-forwarded-for")
    if forwarded:
        return forwarded.split(",")[0].strip()
    return request.client.host if request.client else "unknown"


def verify_same_origin(request: Request) -> None:
    origin = request.headers.get("origin") or request.headers.get("referer")
    host = request.headers.get("host")
    if origin and host:
        parsed = urlparse(origin)
        if parsed.netloc and parsed.netloc != host:
            raise HTTPException(status_code=403, detail="CSRF origin mismatch blocked.")


def verify_meta_signature(raw_body: bytes, signature_header: str | None) -> bool:
    if not APP_SECRET:
        return (not IS_PRODUCTION) and ALLOW_INSECURE_WEBHOOK
    if not signature_header or not signature_header.startswith("sha256="):
        return False
    expected = hmac.new(APP_SECRET.encode(), raw_body, hashlib.sha256).hexdigest()
    return hmac.compare_digest(signature_header.split("=", 1)[1], expected)


async def require_current_tenant(request: Request) -> dict:
    session = verify_session_token(request.cookies.get(COOKIE_NAME, ""))
    if not session:
        raise HTTPException(status_code=status.HTTP_303_SEE_OTHER, headers={"Location": "/login"})
    tenant = await get_tenant_by_id(session["tid"])
    if not tenant:
        raise HTTPException(status_code=status.HTTP_303_SEE_OTHER, headers={"Location": "/login"})
    tenant["user_email"] = session["email"]
    return tenant


def _set_auth_cookie(response: RedirectResponse, token: str) -> None:
    response.set_cookie(
        key=COOKIE_NAME,
        value=token,
        httponly=True,
        secure=IS_PRODUCTION,
        samesite="lax",
        max_age=604_800,
    )


# --- Public Landing, Health & Legal ---
@app.get("/", response_class=HTMLResponse)
async def home_landing():
    return render_landing_page()


@app.get("/health")
async def health_check():
    return {"status": "ok", "version": "10.0.0-production-saas"}


@app.get("/privacidad", response_class=HTMLResponse)
async def privacy_policy_page():
    return f"""
    <!DOCTYPE html><html lang="es"><head><meta charset="UTF-8"><meta name="viewport" content="width=device-width, initial-scale=1.0">
    <title>Política de Privacidad — Algorithm Funnel AI</title>{THEME_INIT_SCRIPT}{SAAS_CSS}</head>
    <body style="max-width:780px;margin:48px auto;padding:0 24px;">
      <div class="card" style="padding:34px;">
        <a href="/" style="font-size:12px;color:var(--muted);text-decoration:none;">← Volver al inicio</a>
        <h1 style="margin:14px 0 12px;">Política de Privacidad — Algorithm Soluciones</h1>
        <p style="color:var(--muted);">En Algorithm Funnel AI (algorithmsoluciones.com) tratamos los datos de autenticación (correo electrónico y nombre) y las integraciones conectadas por cada empresa exclusivamente para prestar el servicio de automatización comercial y atención al cliente.</p>
        <p style="color:var(--muted);">Las credenciales de terceros se almacenan cifradas mediante AES-256 y nunca se comparten ni venden a terceros. Para solicitar la eliminación de tu cuenta o datos, escribe a privacidad@algorithmsoluciones.com.</p>
      </div>
    </body></html>
    """


@app.get("/terminos", response_class=HTMLResponse)
async def terms_of_service_page():
    return f"""
    <!DOCTYPE html><html lang="es"><head><meta charset="UTF-8"><meta name="viewport" content="width=device-width, initial-scale=1.0">
    <title>Condiciones del Servicio — Algorithm Funnel AI</title>{THEME_INIT_SCRIPT}{SAAS_CSS}</head>
    <body style="max-width:780px;margin:48px auto;padding:0 24px;">
      <div class="card" style="padding:34px;">
        <a href="/" style="font-size:12px;color:var(--muted);text-decoration:none;">← Volver al inicio</a>
        <h1 style="margin:14px 0 12px;">Condiciones del Servicio — Algorithm Funnel AI</h1>
        <p style="color:var(--muted);">El uso de la plataforma Algorithm Funnel AI está destinado a empresas y profesionales que gestionan comunicaciones comerciales autorizadas a través de WhatsApp Business, Meta Ads, Google Ads, Shopify, SMS y correo electrónico.</p>
        <p style="color:var(--muted);">Cada empresa titular de cuenta es responsable de cumplir las políticas de mensajería y privacidad aplicables a sus contactos. Contacto: soporte@algorithmsoluciones.com.</p>
      </div>
    </body></html>
    """


# --- Authentication: Local, Google OAuth 2.0 & Password Reset ---
@app.get("/login", response_class=HTMLResponse)
async def login_page(error: str = Query(""), info: str = Query("")):
    err_box = (
        f"<div style='background:rgba(239,68,68,0.15);border:1px solid rgba(239,68,68,0.4);color:#fca5a5;padding:10px 12px;border-radius:10px;margin-bottom:14px;font-size:13px;'>{html.escape(error)}</div>"
        if error
        else ""
    )
    info_box = (
        f"<div style='background:rgba(16,185,129,0.15);border:1px solid rgba(16,185,129,0.4);color:#6ee7b7;padding:10px 12px;border-radius:10px;margin-bottom:14px;font-size:13px;'>{html.escape(info)}</div>"
        if info
        else ""
    )
    return f"""
    <!DOCTYPE html><html lang="es">
    <head><meta charset="UTF-8"><meta name="viewport" content="width=device-width, initial-scale=1.0">
    <title>Iniciar Sesión — Algorithm Funnel AI</title>{THEME_INIT_SCRIPT}{SAAS_CSS}</head>
    <body style="display:flex;justify-content:center;align-items:center;min-height:100vh;padding:20px;">
      <div class="card" style="width:100%;max-width:440px;padding:34px;">
        <a href="/" style="font-size:12px;color:var(--muted);text-decoration:none;">← Volver al inicio</a>
        <h2 style="margin:12px 0 6px;">⚡ Bienvenido de nuevo</h2>
        <p style="color:var(--muted);font-size:13px;margin:0 0 18px;">Accede a tus agentes omnicanal de ventas, Shopify y pauta.</p>
        {err_box}{info_box}

        <a href="/auth/google" class="btn btn-ghost" style="width:100%;margin-bottom:16px;background:#fff;color:#0f172a;border-color:#cbd5e1;font-weight:700;">
          {GOOGLE_SVG}<span>Continuar con Google</span>
        </a>

        <div style="display:flex;align-items:center;gap:10px;margin-bottom:16px;color:var(--muted);font-size:12px;">
          <span style="flex:1;height:1px;background:var(--border);"></span>
          <span>o ingresa con tu correo</span>
          <span style="flex:1;height:1px;background:var(--border);"></span>
        </div>

        <form method="post" action="/login" style="display:flex;flex-direction:column;gap:12px;">
          <input class="input" type="email" name="email" placeholder="Correo electrónico" required>
          <input class="input" type="password" name="password" placeholder="Contraseña" required>
          <div style="text-align:right;">
            <a href="/forgot-password" style="font-size:12px;color:var(--cyan);text-decoration:none;">¿Olvidaste tu contraseña?</a>
          </div>
          <button type="submit" class="btn btn-primary" style="width:100%;">Iniciar Sesión</button>
        </form>
        <p style="margin-top:20px;font-size:13px;color:var(--muted);text-align:center;">
          ¿Aún no tienes cuenta? <a href="/signup" style="color:var(--cyan);font-weight:600;">Registra tu empresa</a>
        </p>
      </div>
    </body></html>
    """


@app.post("/login")
async def login_submit(request: Request, email: str = Form(...), password: str = Form(...)):
    verify_same_origin(request)
    client_ip = _get_client_ip(request)
    if await is_login_blocked(client_ip):
        return RedirectResponse(url="/login?error=IP+bloqueada+15+min+por+seguridad", status_code=303)

    user = await get_user_by_email(email)
    if not user or not verify_password(password, user["password_hash"]):
        await record_failed_login(client_ip)
        return RedirectResponse(url="/login?error=Correo+o+contraseña+incorrectos", status_code=303)

    await clear_failed_logins(client_ip)
    token = create_session_token(user["id"], user["tenant_id"], user["email"])
    resp = RedirectResponse(url="/inbox", status_code=303)
    _set_auth_cookie(resp, token)
    return resp


@app.get("/signup", response_class=HTMLResponse)
async def signup_page(
    error: str = Query(""), plan: str = Query("growth"), billing: str = Query("monthly")
):
    err_box = (
        f"<div style='background:rgba(239,68,68,0.15);border:1px solid rgba(239,68,68,0.4);color:#fca5a5;padding:10px 12px;border-radius:10px;margin-bottom:14px;font-size:13px;'>{html.escape(error)}</div>"
        if error
        else ""
    )
    plan_key = plan.strip().lower()
    billing_txt = " · Facturación anual (-20 %)" if billing.strip().lower() == "annual" else ""
    plan_badge = (
        f"<div class='badge' style='background:rgba(99,102,241,0.18);color:#818cf8;border:1px solid rgba(99,102,241,0.35);margin-bottom:14px;'>"
        f"Plan seleccionado: {html.escape(PLAN_LABELS[plan_key])}{html.escape(billing_txt)}</div>"
        if plan_key in PLAN_LABELS
        else ""
    )
    return f"""
    <!DOCTYPE html><html lang="es">
    <head><meta charset="UTF-8"><meta name="viewport" content="width=device-width, initial-scale=1.0">
    <title>Crear Cuenta — Algorithm Funnel AI</title>{THEME_INIT_SCRIPT}{SAAS_CSS}</head>
    <body style="display:flex;justify-content:center;align-items:center;min-height:100vh;padding:20px;">
      <div class="card" style="width:100%;max-width:440px;padding:34px;">
        <a href="/" style="font-size:12px;color:var(--muted);text-decoration:none;">← Volver al inicio</a>
        <h2 style="margin:12px 0 6px;">🚀 Crea tu Cuenta SaaS</h2>
        <p style="color:var(--muted);font-size:13px;margin:0 0 14px;">Activa tu embudo de ventas omnicanal en menos de 2 minutos.</p>
        {plan_badge}{err_box}

        <a href="/auth/google" class="btn btn-ghost" style="width:100%;margin-bottom:16px;background:#fff;color:#0f172a;border-color:#cbd5e1;font-weight:700;">
          {GOOGLE_SVG}<span>Registrarse con Google</span>
        </a>

        <div style="display:flex;align-items:center;gap:10px;margin-bottom:16px;color:var(--muted);font-size:12px;">
          <span style="flex:1;height:1px;background:var(--border);"></span>
          <span>o crea tu cuenta con correo</span>
          <span style="flex:1;height:1px;background:var(--border);"></span>
        </div>

        <form method="post" action="/signup" style="display:flex;flex-direction:column;gap:12px;">
          <input type="hidden" name="plan_tier" value="{html.escape(plan_key if plan_key in {'starter','growth','agency'} else 'growth')}">
          <input class="input" type="text" name="company_name" placeholder="Nombre de tu empresa o tienda" required maxlength="80">
          <input class="input" type="text" name="website" placeholder="Sitio web o tienda Shopify (opcional)" maxlength="120">
          <input class="input" type="email" name="email" placeholder="Correo electrónico corporativo" required>
          <input class="input" type="password" name="password" placeholder="Contraseña segura (mín. 8 caracteres)" required minlength="8">
          <button type="submit" class="btn btn-emerald" style="width:100%;">Crear Cuenta Empresarial</button>
        </form>
        <p style="margin-top:20px;font-size:13px;color:var(--muted);text-align:center;">
          ¿Ya tienes cuenta? <a href="/login" style="color:var(--cyan);font-weight:600;">Inicia sesión</a>
        </p>
      </div>
    </body></html>
    """


@app.post("/signup")
async def signup_submit(
    request: Request,
    company_name: str = Form(...),
    website: str = Form(""),
    email: str = Form(...),
    password: str = Form(...),
    plan_tier: str = Form("growth"),
):
    verify_same_origin(request)
    if len(password) < 8:
        return RedirectResponse(url="/signup?error=La+contraseña+debe+tener+mínimo+8+caracteres", status_code=303)
    if await get_user_by_email(email):
        return RedirectResponse(url="/signup?error=Ese+correo+ya+está+registrado", status_code=303)

    tenant_id, user_id = await register_tenant_and_owner(
        company_name, email, password, website, plan_tier=plan_tier
    )
    token = create_session_token(user_id, tenant_id, email.strip().lower())
    resp = RedirectResponse(url="/funnels?saved=Cuenta+creada.+Explora+tu+embudo+automático", status_code=303)
    _set_auth_cookie(resp, token)
    return resp


@app.get("/auth/google")
async def google_oauth_start(request: Request):
    if not GOOGLE_CLIENT_ID or not GOOGLE_CLIENT_SECRET:
        return RedirectResponse(
            url="/login?error=Configura+GOOGLE_CLIENT_ID+y+GOOGLE_CLIENT_SECRET+en+.env+para+Google+Login",
            status_code=303,
        )
    state = secrets.token_urlsafe(24)
    await store_oauth_state(state)
    base_url = str(request.base_url).rstrip("/") if not IS_PRODUCTION else APP_BASE_URL
    redirect_uri = f"{base_url}/auth/google/callback"
    params = urlencode(
        {
            "client_id": GOOGLE_CLIENT_ID,
            "redirect_uri": redirect_uri,
            "response_type": "code",
            "scope": "openid email profile",
            "state": state,
            "access_type": "online",
            "prompt": "select_account",
        }
    )
    return RedirectResponse(url=f"https://accounts.google.com/o/oauth2/v2/auth?{params}", status_code=302)


@app.get("/auth/google/callback")
async def google_oauth_callback(
    request: Request, code: str = Query(""), state: str = Query(""), error: str = Query("")
):
    if error or not code or not await consume_oauth_state(state):
        return RedirectResponse(url="/login?error=Autenticación+con+Google+cancelada+o+inválida", status_code=303)

    base_url = str(request.base_url).rstrip("/") if not IS_PRODUCTION else APP_BASE_URL
    redirect_uri = f"{base_url}/auth/google/callback"

    async with httpx.AsyncClient(timeout=10.0) as client:
        tok_res = await client.post(
            "https://oauth2.googleapis.com/token",
            data={
                "code": code,
                "client_id": GOOGLE_CLIENT_ID,
                "client_secret": GOOGLE_CLIENT_SECRET,
                "redirect_uri": redirect_uri,
                "grant_type": "authorization_code",
            },
        )
        if tok_res.status_code >= 400:
            return RedirectResponse(url="/login?error=Error+verificando+token+de+Google", status_code=303)
        access_token = tok_res.json().get("access_token", "")

        info_res = await client.get(
            "https://www.googleapis.com/oauth2/v3/userinfo",
            headers={"Authorization": f"Bearer {access_token}"},
        )
        if info_res.status_code >= 400:
            return RedirectResponse(url="/login?error=No+se+pudo+obtener+el+perfil+de+Google", status_code=303)
        profile = info_res.json()

    email = (profile.get("email") or "").strip().lower()
    if not email or not profile.get("email_verified"):
        return RedirectResponse(url="/login?error=Correo+de+Google+no+verificado", status_code=303)

    user = await get_user_by_email(email)
    if user:
        tenant_id, user_id = user["tenant_id"], user["id"]
    else:
        company_guess = (profile.get("name") or email.split("@")[0]).title() + " Workspace"
        tenant_id, user_id = await register_tenant_and_owner(
            company_guess, email, secrets.token_urlsafe(24), auth_provider="google"
        )

    session_tok = create_session_token(user_id, tenant_id, email)
    resp = RedirectResponse(url="/inbox", status_code=303)
    _set_auth_cookie(resp, session_tok)
    return resp


@app.get("/forgot-password", response_class=HTMLResponse)
async def forgot_password_page(sent: str = Query("")):
    msg_box = (
        "<div style='background:rgba(16,185,129,0.15);border:1px solid rgba(16,185,129,0.4);color:#6ee7b7;padding:10px 12px;border-radius:10px;margin-bottom:14px;font-size:13px;'>Si el correo existe en nuestra plataforma, enviamos un enlace seguro para restablecer tu contraseña (válido por 30 minutos).</div>"
        if sent
        else ""
    )
    return f"""
    <!DOCTYPE html><html lang="es">
    <head><meta charset="UTF-8"><meta name="viewport" content="width=device-width, initial-scale=1.0">
    <title>Recuperar Contraseña — Algorithm Funnel AI</title>{THEME_INIT_SCRIPT}{SAAS_CSS}</head>
    <body style="display:flex;justify-content:center;align-items:center;min-height:100vh;padding:20px;">
      <div class="card" style="width:100%;max-width:420px;padding:32px;">
        <a href="/login" style="font-size:12px;color:var(--muted);text-decoration:none;">← Volver a Iniciar Sesión</a>
        <h2 style="margin:12px 0 6px;">🔑 Recuperar Contraseña</h2>
        <p style="color:var(--muted);font-size:13px;margin-top:0;">Ingresa tu correo corporativo y te enviaremos un enlace cifrado de un solo uso.</p>
        {msg_box}
        <form method="post" action="/forgot-password" style="display:flex;flex-direction:column;gap:12px;">
          <input class="input" type="email" name="email" placeholder="Correo electrónico registrado" required>
          <button type="submit" class="btn btn-primary" style="width:100%;">Enviar Enlace de Recuperación</button>
        </form>
      </div>
    </body></html>
    """


@app.post("/forgot-password")
async def forgot_password_submit(request: Request, email: str = Form(...)):
    verify_same_origin(request)
    user = await get_user_by_email(email)
    if user:
        token = create_password_reset_token(user["id"], user["email"], user["password_hash"])
        base_url = str(request.base_url).rstrip("/") if not IS_PRODUCTION else APP_BASE_URL
        reset_link = f"{base_url}/reset-password?token={token}"
        body = (
            f"Recibimos una solicitud para restablecer tu contraseña en Algorithm Funnel AI.\n\n"
            f"Haz clic o copia este enlace (caduca en 30 minutos):\n{reset_link}\n\n"
            f"Si no solicitaste este cambio, ignora este mensaje."
        )
        await send_commercial_email(user["email"], "Restablecer contraseña — Algorithm Funnel AI", body)
    return RedirectResponse(url="/forgot-password?sent=1", status_code=303)


@app.get("/reset-password", response_class=HTMLResponse)
async def reset_password_page(token: str = Query(""), error: str = Query("")):
    err_box = (
        f"<div style='background:rgba(239,68,68,0.15);border:1px solid rgba(239,68,68,0.4);color:#fca5a5;padding:10px 12px;border-radius:10px;margin-bottom:14px;font-size:13px;'>{html.escape(error)}</div>"
        if error
        else ""
    )
    return f"""
    <!DOCTYPE html><html lang="es">
    <head><meta charset="UTF-8"><meta name="viewport" content="width=device-width, initial-scale=1.0">
    <title>Nueva Contraseña — Algorithm Funnel AI</title>{THEME_INIT_SCRIPT}{SAAS_CSS}</head>
    <body style="display:flex;justify-content:center;align-items:center;min-height:100vh;padding:20px;">
      <div class="card" style="width:100%;max-width:420px;padding:32px;">
        <h2 style="margin-top:0;">🛡️ Define tu Nueva Contraseña</h2>
        {err_box}
        <form method="post" action="/reset-password" style="display:flex;flex-direction:column;gap:12px;">
          <input type="hidden" name="token" value="{html.escape(token)}">
          <input class="input" type="password" name="new_password" placeholder="Nueva contraseña (mín. 8 caracteres)" required minlength="8">
          <button type="submit" class="btn btn-emerald" style="width:100%;">Guardar Nueva Contraseña</button>
        </form>
      </div>
    </body></html>
    """


@app.post("/reset-password")
async def reset_password_submit(
    request: Request, token: str = Form(...), new_password: str = Form(...)
):
    verify_same_origin(request)
    if len(new_password) < 8:
        return RedirectResponse(
            url=f"/reset-password?token={token}&error=Mínimo+8+caracteres", status_code=303
        )
    data = verify_password_reset_token(token)
    if not data:
        return RedirectResponse(url="/login?error=El+enlace+caducó+o+ya+fue+usado", status_code=303)

    user = await get_user_by_id(int(data["uid"]))
    if not user:
        return RedirectResponse(url="/login?error=Usuario+no+encontrado", status_code=303)

    expected_fp = hashlib.sha256(user["password_hash"].encode("utf-8")).hexdigest()[:16]
    if not secrets.compare_digest(expected_fp, data["fp"]):
        return RedirectResponse(url="/login?error=Este+enlace+ya+fue+utilizado", status_code=303)

    await update_user_password(user["id"], new_password)
    return RedirectResponse(url="/login?info=Contraseña+actualizada.+Ya+puedes+iniciar+sesión", status_code=303)


@app.post("/logout")
async def logout(request: Request):
    verify_same_origin(request)
    resp = RedirectResponse(url="/login", status_code=303)
    resp.delete_cookie(COOKIE_NAME)
    return resp


# --- Billing Endpoints (Stripe Checkout & Customer Portal) ---
@app.post("/billing/checkout")
async def billing_checkout(
    request: Request,
    plan: str = Form("growth"),
    billing: str = Form("monthly"),
    tenant: dict = Depends(require_current_tenant),
):
    verify_same_origin(request)
    return create_checkout_redirect(tenant, plan, billing)


@app.post("/billing/portal")
async def billing_portal(request: Request, tenant: dict = Depends(require_current_tenant)):
    verify_same_origin(request)
    return create_customer_portal_redirect(tenant)


# --- Webhooks: Meta, Shopify, Google Ads Lead Forms & Universal Web Forms ---
@app.get("/webhook")
async def verify_meta_webhook(
    hub_mode: str | None = Query(None, alias="hub.mode"),
    hub_challenge: str | None = Query(None, alias="hub.challenge"),
    hub_verify_token: str | None = Query(None, alias="hub.verify_token"),
):
    if (
        hub_mode == "subscribe"
        and hub_verify_token
        and secrets.compare_digest(hub_verify_token, VERIFY_TOKEN)
    ):
        return int(hub_challenge) if hub_challenge and hub_challenge.isdigit() else hub_challenge
    raise HTTPException(status_code=403, detail="Invalid verification token")


@app.post("/webhook")
async def unified_meta_webhook(
    request: Request,
    background_tasks: BackgroundTasks,
    x_hub_signature_256: str | None = Header(None),
):
    raw_body = await request.body()
    if len(raw_body) > 250_000:
        raise HTTPException(status_code=413, detail="Payload too large")
    if not verify_meta_signature(raw_body, x_hub_signature_256):
        raise HTTPException(status_code=401, detail="Invalid HMAC signature")

    payload = await request.json()
    events = parse_meta_webhook(payload)

    for ev in events:
        if await is_duplicate_message(ev["message_id"]):
            continue
        if ev.get("event_type") == "meta_lead_ad":
            job = {
                "event_type": "meta_lead_ad",
                "leadgen_id": ev["leadgen_id"],
                "channel_account_id": ev["channel_account_id"],
            }
            await enqueue_job(job)
        else:
            job = {
                "event_type": "chat_message",
                "channel": ev["channel"],
                "channel_account_id": ev["channel_account_id"],
                "sender_id": ev["sender_id"],
                "sender_name": ev["sender_name"],
                "text": ev["text"][:MAX_MESSAGE_CHARS],
            }
            if not await enqueue_job(job):
                background_tasks.add_task(
                    process_incoming_message,
                    ev["sender_id"],
                    ev["sender_name"],
                    ev["text"][:MAX_MESSAGE_CHARS],
                    ev["channel"],
                    ev["channel_account_id"],
                )

    return {"status": "accepted", "events_processed": len(events)}


@app.post("/webhooks/shopify/{tenant_id}")
async def shopify_store_webhook(
    tenant_id: str,
    request: Request,
    x_shopify_hmac_sha256: str | None = Header(None),
    x_shopify_topic: str = Header(""),
):
    raw_body = await request.body()
    if len(raw_body) > 250_000:
        raise HTTPException(status_code=413, detail="Payload too large")
    tenant = await get_tenant_by_id(tenant_id)
    if not tenant:
        raise HTTPException(status_code=404, detail="Tenant not found")

    if not verify_shopify_hmac(
        raw_body, x_shopify_hmac_sha256, tenant.get("shopify_webhook_secret", "")
    ):
        raise HTTPException(status_code=401, detail="Invalid Shopify HMAC signature")

    data = await request.json()
    customer = data.get("customer") or {}
    name = f"{customer.get('first_name', '')} {customer.get('last_name', '')}".strip() or "Cliente Shopify"
    email = (data.get("email") or customer.get("email") or "").strip()
    phone = (
        data.get("phone")
        or customer.get("phone")
        or (data.get("shipping_address") or {}).get("phone")
        or ""
    ).strip()

    items = [li.get("title", "") for li in data.get("line_items", []) if li.get("title")]
    products_txt = ", ".join(items[:4]) or "Productos de tienda"

    if "checkouts" in x_shopify_topic:
        summary = f"Carrito abandonado en Shopify ({products_txt}) - Total: {data.get('total_price', '')} {data.get('currency', '')}"
        await save_lead(tenant_id, "shopify", phone or email or "shopify_checkout", name, "Carrito Abandonado", summary)
        await enqueue_funnel_runs_for_trigger(
            tenant_id, "shopify_abandoned_cart", name, phone, email, summary
        )
    elif "orders" in x_shopify_topic:
        order_name = data.get("name", "#Pedido")
        summary = f"Nuevo pedido Shopify {order_name} ({products_txt})"
        await enqueue_funnel_runs_for_trigger(
            tenant_id, "shopify_new_order", name, phone, email, summary
        )

    return {"status": "received", "topic": x_shopify_topic}


@app.post("/webhooks/leads/{tenant_id}")
async def google_ads_and_web_form_webhook(
    tenant_id: str,
    request: Request,
    key: str = Query(""),
):
    """Receives leads from Google Ads Lead Form Extensions OR any website form (HTML/WordPress/Zapier/Make)."""
    raw_body = await request.body()
    if len(raw_body) > 100_000:
        raise HTTPException(status_code=413, detail="Payload too large")

    tenant = await get_tenant_by_id(tenant_id)
    if not tenant:
        raise HTTPException(status_code=404, detail="Tenant not found")

    expected_key = (tenant.get("webhook_lead_key") or "").strip()
    if not expected_key:
        raise HTTPException(status_code=403, detail="Lead webhook key not initialized")

    data = await request.json()

    if "user_column_data" in data:
        provided_key = str(data.get("google_key") or key or "")
        if not secrets.compare_digest(provided_key, expected_key):
            raise HTTPException(status_code=401, detail="Invalid Google Ads webhook key")

        fields = {
            str(c.get("column_id", "")): str(c.get("string_value", ""))
            for c in data.get("user_column_data", [])
        }
        name = (fields.get("FULL_NAME") or fields.get("FIRST_NAME") or "Lead Google Ads")[:80]
        phone = fields.get("PHONE_NUMBER", "")[:30]
        email = fields.get("EMAIL", "")[:120]
        source = "google_ads"
        trigger = "google_lead_ad"
        summary = f"Google Ads Campaign {data.get('campaign_id', '')} | " + ", ".join(
            f"{k}: {v}" for k, v in fields.items() if v
        )
    else:
        provided_key = str(key or data.get("api_key") or request.headers.get("x-lead-key") or "")
        if not secrets.compare_digest(provided_key, expected_key):
            raise HTTPException(status_code=401, detail="Invalid form webhook key")

        name = str(data.get("name") or data.get("nombre") or "Lead Formulario Web")[:80]
        phone = str(data.get("phone") or data.get("telefono") or data.get("whatsapp") or "")[:30]
        email = str(data.get("email") or data.get("correo") or "")[:120]
        message = str(data.get("message") or data.get("mensaje") or data.get("service") or "Consulta web")[:400]
        source = "web_form"
        trigger = "web_form_lead"
        summary = f"Formulario Web: {message}"

    await save_lead(tenant_id, source, phone or email or "lead", name, source, summary[:500])
    runs = await enqueue_funnel_runs_for_trigger(tenant_id, trigger, name, phone, email, summary[:900])
    return {"status": "received", "source": source, "funnels_triggered": len(runs)}


# --- SaaS Authenticated Pages: 3-Column Omnichannel Inbox ---
@app.get("/inbox", response_class=HTMLResponse)
async def omnichannel_inbox(tenant: dict = Depends(require_current_tenant)):
    tenant_id = tenant["tenant_id"]
    company = tenant["company_name"]
    agents = await list_tenant_agents(tenant_id)
    conversations, leads = await fetch_dashboard_data(tenant_id)

    escalated_count = sum(1 for c in conversations if c["ai_paused"])
    agent_options = "".join(
        f'<option value="{a["id"]}">{html.escape(a["agent_name"])} ({html.escape(a["channel"])})</option>'
        for a in agents
        if a["is_active"]
    ) or '<option value="">Crea un agente primero</option>'

    leads_by_phone: dict[str, list[dict]] = {}
    for l in leads:
        leads_by_phone.setdefault(l["user_phone"], []).append(l)

    recent_leads_global = "".join(
        f"<div style='padding:8px 0;border-bottom:1px solid var(--border);font-size:12px;'>"
        f"<strong>{html.escape(l['client_name'])}</strong> · <span style='color:var(--cyan);'>{html.escape(l['service_needed'])}</span>"
        f"<div style='color:var(--muted);font-size:11px;'>{html.escape(l['channel'])} · {html.escape(l['user_phone'])}</div></div>"
        for l in leads[:5]
    ) or "<div style='color:var(--muted);font-size:12px;'>Sin leads recientes aún.</div>"

    list_html = ""
    threads_html = ""
    ctxs_html = ""

    for idx, conv in enumerate(conversations):
        phone = conv["user_phone"]
        ch = conv["channel"]
        cname = conv.get("customer_name") or phone
        paused = conv["ai_paused"]
        active_cls = " active" if idx == 0 else ""
        ch_label, ch_bg, ch_fg = CHANNEL_BADGES.get(ch, (ch, "#334155", "#f8fafc"))
        initial = html.escape((cname[:1] or phone[:1] or "U").upper())

        msgs = conv["messages"]
        last_msg = msgs[-1] if msgs else {"content": "Sin mensajes todavía", "time": ""}
        preview_txt = html.escape(str(last_msg.get("content", ""))[:65])
        last_time = html.escape(str(last_msg.get("time", "")))
        status_dot = "🔴" if paused else "🟢"
        search_blob = html.escape(f"{cname} {phone} {ch} {last_msg.get('content', '')}", quote=True)

        list_html += f"""
        <button type="button" class="conv-row{active_cls}" data-idx="{idx}" data-channel="{html.escape(ch)}" data-search="{search_blob}">
          <div class="avatar">{initial}</div>
          <div class="conv-meta">
            <div class="conv-top">
              <strong style="overflow:hidden;text-overflow:ellipsis;white-space:nowrap;">{status_dot} {html.escape(cname)}</strong>
              <span style="font-size:11px;color:var(--muted);">{last_time}</span>
            </div>
            <div style="margin-top:2px;">
              <span class="badge" style="background:{ch_bg};color:{ch_fg};padding:2px 7px;font-size:10px;">{html.escape(ch_label)}</span>
            </div>
            <div class="conv-preview">{preview_txt}</div>
          </div>
        </button>
        """

        bubbles = ""
        for m in msgs:
            sender = str(m.get("sender", ""))
            side = "in" if sender.startswith("👤") else "out"
            bubbles += (
                f'<div class="bubble-wrap {side}">'
                f'<div class="bubble-meta">{html.escape(sender)} · {html.escape(str(m.get("time", "")))}</div>'
                f'<div class="bubble">{html.escape(str(m.get("content", "")))}</div>'
                f"</div>"
            )

        status_badge = (
            '<span class="badge" style="background:rgba(239,68,68,0.18);color:#f87171;">🔴 Escalado (IA Pausada)</span>'
            if paused
            else '<span class="badge" style="background:rgba(16,185,129,0.18);color:#10b981;">🟢 IA Activa</span>'
        )
        resume_btn = (
            f'<form method="post" action="/inbox/resume" style="display:inline;margin:0;">'
            f'<input type="hidden" name="channel" value="{html.escape(ch)}">'
            f'<input type="hidden" name="user_phone" value="{html.escape(phone)}">'
            f'<button type="submit" class="btn btn-primary" style="padding:6px 12px;font-size:12px;">▶ Reactivar IA</button></form>'
            if paused
            else ""
        )

        threads_html += f"""
        <div class="thread-pane{active_cls}" data-idx="{idx}">
          <div class="thread-head">
            <div style="display:flex;align-items:center;gap:10px;">
              <div class="avatar">{initial}</div>
              <div>
                <div style="font-weight:700;font-size:14.5px;">{html.escape(cname)}</div>
                <div style="font-size:12px;color:var(--muted);">{html.escape(phone)} · {html.escape(ch_label)}</div>
              </div>
            </div>
            <div style="display:flex;align-items:center;gap:8px;flex-wrap:wrap;">{status_badge}{resume_btn}</div>
          </div>
          <div class="thread-msgs">{bubbles or "<div style='color:var(--muted);font-size:13px;'>Sin mensajes todavía.</div>"}</div>
          <form method="post" action="/inbox/reply" class="composer">
            <input type="hidden" name="channel" value="{html.escape(ch)}">
            <input type="hidden" name="user_phone" value="{html.escape(phone)}">
            <input class="input" name="reply_text" maxlength="1500" placeholder="Responder como equipo {html.escape(company)} (pausa la IA automáticamente)..." required>
            <button type="submit" class="btn btn-emerald">Enviar</button>
          </form>
        </div>
        """

        matched_leads = leads_by_phone.get(phone, [])
        lead_items = "".join(
            f"<div style='padding:8px 0;border-bottom:1px solid var(--border);'>"
            f"<div style='color:var(--cyan);font-weight:700;'>{html.escape(l['service_needed'])}</div>"
            f"<div style='color:var(--muted);margin-top:2px;'>{html.escape(l['project_goal'])}</div>"
            f"</div>"
            for l in matched_leads
        ) or "<div style='color:var(--muted);'>Este contacto aún no tiene ficha calificada en CRM.</div>"

        ctxs_html += f"""
        <div class="ctx-pane{active_cls}" data-idx="{idx}">
          <div class="ctx-box">
            <div class="ctx-title">Perfil de Contacto</div>
            <div style="font-weight:700;font-size:14px;">{html.escape(cname)}</div>
            <div style="color:var(--muted);margin-top:2px;">{html.escape(phone)}</div>
            <div style="margin-top:8px;"><span class="badge" style="background:{ch_bg};color:{ch_fg};">{html.escape(ch_label)}</span></div>
            <div style="margin-top:10px;">
              <button type="button" data-focus-reply="1" class="btn btn-ghost" style="width:100%;font-size:12px;">✍️ Tomar control humano</button>
            </div>
          </div>
          <div class="ctx-box">
            <div class="ctx-title">CRM · Leads de este contacto</div>
            {lead_items}
          </div>
          <div class="ctx-box">
            <div class="ctx-title">Últimos leads globales</div>
            {recent_leads_global}
          </div>
        </div>
        """

    if not conversations:
        inbox_body = """
        <div class="card" style="text-align:center;padding:48px 24px;">
          <h3 style="margin:0 0 8px;">Tu bandeja omnicanal está lista</h3>
          <p style="color:var(--muted);font-size:14px;margin:0 0 16px;">Abre el simulador de arriba para enviar un mensaje de prueba y ver la vista de 3 columnas en acción.</p>
        </div>
        """
    else:
        inbox_body = f"""
        <div class="inbox-shell">
          <div class="ibx-col ibx-list-col">
            <div class="ibx-list-head">
              <input class="input" id="ibxSearch" placeholder="Buscar nombre, teléfono o texto..." style="padding:8px 11px;font-size:12.5px;">
              <div class="filter-pills">
                <button type="button" class="fpill active" data-filter="all">Todos</button>
                <button type="button" class="fpill" data-filter="whatsapp">WA</button>
                <button type="button" class="fpill" data-filter="instagram">IG</button>
                <button type="button" class="fpill" data-filter="messenger">FB</button>
                <button type="button" class="fpill" data-filter="sms">SMS</button>
                <button type="button" class="fpill" data-filter="web_widget">Web</button>
              </div>
            </div>
            <div class="conv-scroll">{list_html}</div>
          </div>
          <div class="ibx-col">{threads_html}</div>
          <aside class="ibx-col ibx-ctx-col">{ctxs_html}</aside>
        </div>
        """

    body = f"""
    <div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:18px;flex-wrap:wrap;gap:10px;">
      <div>
        <h1 style="margin:0;font-size:23px;letter-spacing:-0.02em;">Inbox Omnicanal & CRM</h1>
        <div style="font-size:12.5px;color:var(--muted);">Atención híbrida IA + equipo humano con contexto unificado.</div>
      </div>
      <div style="display:flex;gap:8px;flex-wrap:wrap;">
        <button type="button" id="toggleSimBtn" class="btn btn-primary">🧪 Simulador IA</button>
        <a href="/inbox" class="btn btn-ghost">🔄 Actualizar</a>
      </div>
    </div>

    <div class="kpi-grid">
      <div class="kpi-card"><div class="kpi-lbl">Conversaciones</div><div class="kpi-val">{len(conversations)}</div></div>
      <div class="kpi-card"><div class="kpi-lbl">Escaladas a humano</div><div class="kpi-val" style="color:{'#f87171' if escalated_count else 'var(--accent)'};">{escalated_count}</div></div>
      <div class="kpi-card"><div class="kpi-lbl">Leads Calificados CRM</div><div class="kpi-val" style="color:var(--cyan);">{len(leads)}</div></div>
      <div class="kpi-card"><div class="kpi-lbl">Agentes Activos</div><div class="kpi-val" style="color:var(--accent);">{sum(1 for a in agents if a['is_active'])}</div></div>
    </div>

    <div id="simPanel" class="card sim-panel">
      <div style="font-size:13px;font-weight:700;margin-bottom:10px;">🧪 Simulador Multi-Agente (Prueba WhatsApp, Shopify, Email o Copiloto Meta Ads)</div>
      <form method="post" action="/inbox/simulate" style="display:flex;gap:10px;flex-wrap:wrap;">
        <select name="agent_id" class="select" style="width:240px;" required>{agent_options}</select>
        <input class="input" name="user_phone" value="+34600111222" maxlength="40" style="width:150px;">
        <input class="input" name="text" maxlength="1500" placeholder="Ej: Hola, quiero cotizar una tienda Shopify..." required style="flex:1;min-width:220px;">
        <button type="submit" class="btn btn-emerald">Enviar Prueba</button>
      </form>
    </div>

    {inbox_body}
    {INBOX_JS}
    """
    return render_app_shell(company, tenant["user_email"], "inbox", "Inbox Omnicanal", body)


@app.post("/inbox/simulate")
async def inbox_simulate(
    request: Request,
    agent_id: int = Form(...),
    user_phone: str = Form(...),
    text: str = Form(...),
    tenant: dict = Depends(require_current_tenant),
):
    verify_same_origin(request)
    auto_id = f"sim.{uuid.uuid4().hex[:8]}"
    if not await is_duplicate_message(auto_id):
        await process_incoming_message(
            user_phone.strip()[:40],
            "Prospecto Demo",
            text.strip()[:MAX_MESSAGE_CHARS],
            tenant_id_override=tenant["tenant_id"],
            agent_id_override=agent_id,
        )
    return RedirectResponse(url="/inbox", status_code=303)


@app.post("/inbox/reply")
async def human_reply(
    request: Request,
    channel: str = Form("whatsapp"),
    user_phone: str = Form(...),
    reply_text: str = Form(...),
    tenant: dict = Depends(require_current_tenant),
):
    verify_same_origin(request)
    tenant_id = tenant["tenant_id"]
    clean_reply = reply_text.strip()[:MAX_MESSAGE_CHARS]
    await save_message(
        tenant_id, channel, user_phone, "Usuario", f"🎧 Equipo {tenant['company_name']}", clean_reply, "human_reply"
    )
    await set_ai_paused(tenant_id, channel, user_phone, True)
    await send_outbound_message(tenant_id, channel, user_phone, clean_reply)
    return RedirectResponse(url="/inbox", status_code=303)


@app.post("/inbox/resume")
async def resume_ai(
    request: Request,
    channel: str = Form("whatsapp"),
    user_phone: str = Form(...),
    tenant: dict = Depends(require_current_tenant),
):
    verify_same_origin(request)
    tenant_id = tenant["tenant_id"]
    await set_ai_paused(tenant_id, channel, user_phone, False)
    await save_message(tenant_id, channel, user_phone, "Usuario", "⚙️ Sistema", "Control devuelto a la IA.", "system")
    return RedirectResponse(url="/inbox", status_code=303)


# --- Automated Sales Funnels (/funnels) ---
@app.get("/funnels", response_class=HTMLResponse)
async def funnels_page(saved: str = Query(""), tenant: dict = Depends(require_current_tenant)):
    tenant_id = tenant["tenant_id"]
    funnels = await list_funnels(tenant_id)
    runs = await list_recent_funnel_runs(tenant_id)

    notice = (
        f"<div style='background:rgba(16,185,129,0.15);border:1px solid rgba(16,185,129,0.4);color:#6ee7b7;padding:12px 16px;border-radius:10px;margin-bottom:18px;font-size:13px;'>✅ {html.escape(saved)}</div>"
        if saved
        else ""
    )

    funnels_html = ""
    for f in funnels:
        state_pill = (
            '<span class="badge" style="background:rgba(16,185,129,0.2);color:#6ee7b7;">🟢 Activo</span>'
            if f["is_active"]
            else '<span class="badge" style="background:#334155;color:#94a3b8;">⏸️ Pausado</span>'
        )
        sms_line = (
            f"<div><strong>📲 SMS Rescate (Paso 3):</strong> {html.escape(f.get('step3_sms_prompt') or 'Activado')}</div>"
            if f.get("step3_send_sms")
            else ""
        )
        funnels_html += f"""
        <div class="card">
          <div style="display:flex;justify-content:space-between;align-items:center;flex-wrap:wrap;gap:8px;margin-bottom:10px;">
            <div>
              <strong style="font-size:16px;">🚀 {html.escape(f['funnel_name'])}</strong>
              <span class="badge" style="background:rgba(99,102,241,0.2);color:#a5b4fc;margin-left:8px;">Disparador: {html.escape(f['trigger_event'])}</span>
              {state_pill}
            </div>
            <form method="post" action="/funnels/toggle" style="margin:0;">
              <input type="hidden" name="funnel_id" value="{f['id']}">
              <button type="submit" class="btn btn-ghost" style="padding:6px 12px;font-size:12px;">Activar / Pausar</button>
            </form>
          </div>
          <div style="font-size:13px;color:var(--muted);display:grid;gap:6px;">
            <div><strong>Paso 1 (Inmediato · WhatsApp):</strong> {html.escape(f['step1_wa_prompt'])}</div>
            <div><strong>Paso 2 (+{f['step2_delay_mins']} min · Email HTML con marca):</strong> Asunto "{html.escape(f['step2_email_subject'])}" — {html.escape(f['step2_email_prompt'])}</div>
            <div><strong>Paso 3 (+{f['step3_delay_mins']} min · Follow-up WA + Retargeting):</strong> {html.escape(f['step3_wa_prompt'])}</div>
            {sms_line}
          </div>
        </div>
        """

    runs_html = "".join(
        f"<div style='padding:10px 14px;background:var(--card-2);border:1px solid var(--border);border-radius:10px;margin-bottom:8px;font-size:13px;'>"
        f"<strong>{html.escape(r['prospect_name'])}</strong> ({html.escape(r['prospect_phone'] or r['prospect_email'])}) · "
        f"<span style='color:var(--cyan);'>{html.escape(r['funnel_name'])}</span> · "
        f"Estado: <strong>{html.escape(r['status'])}</strong> (Paso {r['current_step']}) — "
        f"<span style='color:var(--muted);'>{html.escape(r['last_log'] or 'En cola...')}</span>"
        f"</div>"
        for r in runs
    ) or "<p style='color:var(--muted);font-size:13px;'>Aún no se ha disparado ningún embudo automático.</p>"

    body = f"""
    <h1 style="margin:0 0 8px;font-size:24px;">🚀 Embudos de Venta Automatizados</h1>
    <p style="color:var(--muted);font-size:14px;margin-top:0;margin-bottom:22px;">
      Meta Lead Ads, Google Ads, formularios web y Shopify → WhatsApp → Correo HTML con tu marca → SMS de rescate + Retargeting.
    </p>
    {notice}

    <div class="card">
      <h3 style="margin-top:0;font-size:16px;">🧪 Simular Entrada de Lead</h3>
      <form method="post" action="/funnels/test-trigger" style="display:flex;gap:10px;flex-wrap:wrap;">
        <select name="trigger_event" class="select" style="width:230px;">
          <option value="meta_lead_ad">🎯 Formulario Meta Lead Ads</option>
          <option value="google_lead_ad">🔍 Formulario Google Ads</option>
          <option value="web_form_lead">📝 Formulario Web / Landing</option>
          <option value="shopify_abandoned_cart">🛍️ Carrito Abandonado Shopify</option>
          <option value="shopify_new_order">📦 Nuevo Pedido Shopify</option>
        </select>
        <input class="input" name="prospect_name" value="Andrea Gómez" placeholder="Nombre" required style="width:150px;">
        <input class="input" name="prospect_phone" value="+34600111222" placeholder="Teléfono WhatsApp/SMS" style="width:150px;">
        <input class="input" name="prospect_email" value="andrea@ejemplo.com" placeholder="Correo electrónico" style="width:180px;">
        <input class="input" name="context_data" value="Interesada en campaña Ads + Tienda Online" placeholder="Detalle del anuncio o carrito" style="flex:1;min-width:190px;">
        <button type="submit" class="btn btn-emerald">Disparar Embudo</button>
      </form>
    </div>

    <div class="card">
      <h3 style="margin-top:0;font-size:16px;">➕ Crear Nuevo Embudo Omnicanal</h3>
      <form method="post" action="/funnels/create" style="display:flex;flex-direction:column;gap:10px;">
        <div style="display:flex;gap:10px;flex-wrap:wrap;">
          <input class="input" name="funnel_name" placeholder="Nombre del embudo (ej. Rescate Carritos Shopify + SMS)" required style="flex:1;min-width:220px;">
          <select name="trigger_event" class="select" style="width:260px;">
            <option value="meta_lead_ad">Disparador: Meta Lead Ads (FB/IG)</option>
            <option value="google_lead_ad">Disparador: Google Ads Lead Form</option>
            <option value="web_form_lead">Disparador: Formulario Web / Landing</option>
            <option value="shopify_abandoned_cart">Disparador: Carrito Abandonado Shopify</option>
            <option value="shopify_new_order">Disparador: Compra Confirmada Shopify</option>
          </select>
        </div>
        <textarea class="textarea" name="step1_wa_prompt" rows="2" placeholder="Paso 1 (WhatsApp inmediato): Instrucción para que la IA salude y califique..." required></textarea>
        <div style="display:flex;gap:10px;flex-wrap:wrap;">
          <input class="input" type="number" name="step2_delay_mins" value="60" min="1" style="width:160px;" title="Minutos de espera para el correo">
          <input class="input" name="step2_email_subject" placeholder="Asunto del correo con tu branding (Paso 2)" style="flex:1;min-width:220px;">
        </div>
        <textarea class="textarea" name="step2_email_prompt" rows="2" placeholder="Paso 2 (Email HTML IA): Instrucción para redactar el correo..."></textarea>
        <div style="display:flex;gap:10px;flex-wrap:wrap;">
          <input class="input" type="number" name="step3_delay_mins" value="1440" min="1" style="width:160px;" title="Minutos de espera para el paso 3">
          <input class="input" name="step3_wa_prompt" placeholder="Paso 3 (Follow-up WhatsApp final): Instrucción..." style="flex:1;min-width:220px;">
        </div>
        <label style="font-size:13px;color:var(--text);display:flex;align-items:center;gap:8px;">
          <input type="checkbox" name="step3_send_sms" value="1">
          📲 Activar <strong>SMS de rescate (Twilio)</strong> en el Paso 3 si el prospecto dejó teléfono
        </label>
        <input class="input" name="step3_sms_prompt" maxlength="260" placeholder="Texto breve del SMS de rescate (ej. Hola, reservamos tu propuesta/carrito. Revisa tu WhatsApp o correo)">
        <label style="font-size:13px;color:var(--muted);display:flex;align-items:center;gap:8px;">
          <input type="checkbox" name="sync_meta_retargeting" value="1" checked>
          Sincronizar prospecto con Público Personalizado de Meta Ads para Retargeting
        </label>
        <button type="submit" class="btn btn-primary" style="align-self:flex-start;">Guardar Embudo</button>
      </form>
    </div>

    <h3 style="font-size:16px;margin-bottom:12px;">📋 Tus Embudos Configurados</h3>
    {funnels_html}

    <div class="card">
      <h3 style="margin-top:0;font-size:16px;">⚡ Ejecuciones Recientes en Tiempo Real</h3>
      {runs_html}
    </div>
    """
    return render_app_shell(tenant["company_name"], tenant["user_email"], "funnels", "Embudos de Venta", body)


@app.post("/funnels/create")
async def funnels_create(
    request: Request,
    funnel_name: str = Form(...),
    trigger_event: str = Form(...),
    step1_wa_prompt: str = Form(...),
    step2_delay_mins: int = Form(60),
    step2_email_subject: str = Form(""),
    step2_email_prompt: str = Form(""),
    step3_delay_mins: int = Form(1440),
    step3_wa_prompt: str = Form(""),
    step3_send_sms: str = Form(""),
    step3_sms_prompt: str = Form(""),
    sync_meta_retargeting: str = Form(""),
    tenant: dict = Depends(require_current_tenant),
):
    verify_same_origin(request)
    await create_funnel(
        tenant["tenant_id"],
        funnel_name,
        trigger_event,
        step1_wa_prompt,
        step2_delay_mins,
        step2_email_subject,
        step2_email_prompt,
        step3_delay_mins,
        step3_wa_prompt,
        bool(step3_send_sms),
        step3_sms_prompt,
        bool(sync_meta_retargeting),
    )
    return RedirectResponse(url="/funnels?saved=Embudo+omnicanal+creado", status_code=303)


@app.post("/funnels/toggle")
async def funnels_toggle(
    request: Request, funnel_id: int = Form(...), tenant: dict = Depends(require_current_tenant)
):
    verify_same_origin(request)
    await toggle_funnel(tenant["tenant_id"], funnel_id)
    return RedirectResponse(url="/funnels", status_code=303)


@app.post("/funnels/test-trigger")
async def funnels_test_trigger(
    request: Request,
    trigger_event: str = Form(...),
    prospect_name: str = Form(...),
    prospect_phone: str = Form(""),
    prospect_email: str = Form(""),
    context_data: str = Form(""),
    tenant: dict = Depends(require_current_tenant),
):
    verify_same_origin(request)
    await save_lead(
        tenant["tenant_id"],
        trigger_event,
        prospect_phone or prospect_email or "demo",
        prospect_name,
        trigger_event,
        context_data,
    )
    await enqueue_funnel_runs_for_trigger(
        tenant["tenant_id"],
        trigger_event,
        prospect_name,
        prospect_phone,
        prospect_email,
        context_data,
    )
    return RedirectResponse(
        url="/funnels?saved=Embudo+disparado.+El+Worker+ejecutará+el+Paso+1+en+segundos+(recarga+para+ver+el+log)",
        status_code=303,
    )


# --- Agents Management (/agents) ---
@app.get("/agents", response_class=HTMLResponse)
async def agents_page(
    request: Request, saved: str = Query(""), error: str = Query(""), tenant: dict = Depends(require_current_tenant)
):
    agents = await list_tenant_agents(tenant["tenant_id"])
    plan_info = PLAN_LIMITS.get(tenant.get("plan_tier", "growth"), PLAN_LIMITS["growth"])
    notice = (
        f"<div style='background:rgba(16,185,129,0.15);border:1px solid rgba(16,185,129,0.4);color:#6ee7b7;padding:12px 16px;border-radius:10px;margin-bottom:18px;font-size:13px;'>✅ {html.escape(saved)}</div>"
        if saved
        else ""
    )
    err_box = (
        f"<div style='background:rgba(239,68,68,0.15);border:1px solid rgba(239,68,68,0.4);color:#fca5a5;padding:12px 16px;border-radius:10px;margin-bottom:18px;font-size:13px;'>⚠️ {html.escape(error)}</div>"
        if error
        else ""
    )
    base_url = str(request.base_url).rstrip("/") if not IS_PRODUCTION else APP_BASE_URL
    widget_code = f'<script src="{base_url}/widget.js?tenant={tenant["tenant_id"]}" async></script>'

    cards = ""
    for a in agents:
        ch_label, ch_bg, ch_fg = CHANNEL_BADGES.get(a["channel"], (a["channel"], "#334155", "#fff"))
        state_txt = "🟢 Activo" if a["is_active"] else "⏸️ Pausado"
        acct_txt = a["channel_account_id"] or "Sin ID vinculado aún"
        cards += f"""
        <div class="card">
          <div style="display:flex;justify-content:space-between;align-items:center;flex-wrap:wrap;gap:8px;">
            <div>
              <span class="badge" style="background:{ch_bg};color:{ch_fg};">{html.escape(ch_label)}</span>
              <strong style="font-size:16px;margin-left:8px;">{html.escape(a['agent_name'])}</strong>
              <span style="font-size:12px;color:var(--muted);margin-left:8px;">({state_txt} · ID: {html.escape(acct_txt)})</span>
            </div>
            <div style="display:flex;gap:6px;">
              <form method="post" action="/agents/toggle" style="margin:0;">
                <input type="hidden" name="agent_id" value="{a['id']}">
                <button type="submit" class="btn btn-ghost" style="padding:6px 12px;font-size:12px;">Activar / Pausar</button>
              </form>
              <form method="post" action="/agents/delete" style="margin:0;">
                <input type="hidden" name="agent_id" value="{a['id']}">
                <button type="submit" class="btn btn-danger">Eliminar</button>
              </form>
            </div>
          </div>
          <p style="margin:10px 0 0;font-size:13px;color:var(--muted);">{html.escape(a['system_instructions'])}</p>
        </div>
        """

    body = f"""
    <div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:8px;flex-wrap:wrap;gap:8px;">
      <h1 style="margin:0;font-size:24px;">🤖 Mis Agentes Autónomos</h1>
      <span class="badge" style="background:rgba(99,102,241,0.18);color:#818cf8;">{len(agents)} / {plan_info['max_agents']} agentes ({plan_info['label']})</span>
    </div>
    <p style="color:var(--muted);font-size:14px;margin-top:0;margin-bottom:22px;">
      Crea agentes especializados para cada canal de venta y atención de tu empresa.
    </p>
    {notice}{err_box}

    <div class="card">
      <h3 style="margin-top:0;font-size:16px;">➕ Crear Nuevo Agente</h3>
      <form method="post" action="/agents/create" style="display:flex;flex-direction:column;gap:10px;">
        <div style="display:flex;gap:10px;flex-wrap:wrap;">
          <input class="input" name="agent_name" placeholder="Nombre del agente (ej. Closer WhatsApp Shopify)" required maxlength="80" style="flex:1;min-width:220px;">
          <select name="channel" class="select" style="width:240px;" required>
            <option value="whatsapp">🟢 WhatsApp Cloud API</option>
            <option value="email_agent">✉️ Agente de Correo Electrónico</option>
            <option value="instagram">🟣 Instagram Direct (DM)</option>
            <option value="messenger">🔵 Facebook Messenger</option>
            <option value="web_widget">🌐 Chat Web Embebido</option>
            <option value="meta_ads_copilot">📊 Copiloto Analista Meta Ads</option>
          </select>
        </div>
        <div style="display:flex;gap:10px;flex-wrap:wrap;">
          <input class="input" name="channel_account_id" placeholder="Phone Number ID (WA) o Page/IG ID (opcional)" maxlength="60" style="flex:1;min-width:220px;">
          <input class="input" type="password" name="access_token" placeholder="Token permanente de Meta para este canal (cifrado AES-256)" style="flex:1;min-width:220px;">
        </div>
        <textarea class="textarea" name="system_instructions" rows="3" required maxlength="2000"
                  placeholder="Personalidad, objetivo comercial y reglas específicas de este agente..."></textarea>
        <button type="submit" class="btn btn-emerald" style="align-self:flex-start;">Crear Agente</button>
      </form>
    </div>

    <div class="card" style="border-style:dashed;border-color:var(--cyan);">
      <div style="font-size:13px;font-weight:700;margin-bottom:6px;">🌐 Script de Chat Web IA (Pégalo en Shopify, WordPress o tu web)</div>
      <code style="display:block;padding:10px;background:var(--card-2);border-radius:8px;color:var(--cyan);font-size:12px;overflow-x:auto;">{html.escape(widget_code)}</code>
    </div>

    {cards or "<p style='color:var(--muted);'>No tienes agentes creados todavía.</p>"}
    """
    return render_app_shell(tenant["company_name"], tenant["user_email"], "agents", "Mis Agentes IA", body)


@app.post("/agents/create")
async def agents_create(
    request: Request,
    agent_name: str = Form(...),
    channel: str = Form(...),
    channel_account_id: str = Form(""),
    access_token: str = Form(""),
    system_instructions: str = Form(...),
    tenant: dict = Depends(require_current_tenant),
):
    verify_same_origin(request)
    existing = await list_tenant_agents(tenant["tenant_id"])
    plan_info = PLAN_LIMITS.get(tenant.get("plan_tier", "growth"), PLAN_LIMITS["growth"])
    if len(existing) >= plan_info["max_agents"]:
        return RedirectResponse(
            url="/agents?error=Alcanzaste+el+límite+de+agentes+de+tu+plan.+Actualízalo+en+Ajustes",
            status_code=303,
        )
    await create_agent(
        tenant["tenant_id"],
        agent_name,
        channel,
        channel_account_id,
        access_token,
        system_instructions,
    )
    return RedirectResponse(url="/agents?saved=Agente+creado+correctamente", status_code=303)


@app.post("/agents/toggle")
async def agents_toggle(
    request: Request, agent_id: int = Form(...), tenant: dict = Depends(require_current_tenant)
):
    verify_same_origin(request)
    await toggle_agent_status(tenant["tenant_id"], agent_id)
    return RedirectResponse(url="/agents", status_code=303)


@app.post("/agents/delete")
async def agents_delete(
    request: Request, agent_id: int = Form(...), tenant: dict = Depends(require_current_tenant)
):
    verify_same_origin(request)
    await delete_agent(tenant["tenant_id"], agent_id)
    return RedirectResponse(url="/agents", status_code=303)


# --- Knowledge Base (/knowledge) ---
@app.get("/knowledge", response_class=HTMLResponse)
async def knowledge_page(tenant: dict = Depends(require_current_tenant)):
    docs = await get_knowledge_docs(tenant["tenant_id"])
    docs_html = "".join(
        f"""
        <div class="card" style="display:flex;justify-content:space-between;align-items:flex-start;gap:12px;">
          <div>
            <strong style="color:var(--cyan);font-size:15px;">{html.escape(d['title'])}</strong>
            <p style="margin:6px 0 0;font-size:13px;color:var(--muted);">{html.escape(d['content'])}</p>
          </div>
          <form method="post" action="/knowledge/delete" style="margin:0;">
            <input type="hidden" name="doc_id" value="{d['id']}">
            <button type="submit" class="btn btn-danger">Borrar</button>
          </form>
        </div>
        """
        for d in docs
    ) or "<p style='color:var(--muted);font-size:13px;'>Aún no has agregado documentos a la base de conocimiento.</p>"

    body = f"""
    <h1 style="margin:0 0 8px;font-size:24px;">📚 Base de Conocimiento IA</h1>
    <p style="color:var(--muted);font-size:14px;margin-top:0;margin-bottom:22px;">
      Todo lo que guardes aquí alimenta en tiempo real a tus agentes de WhatsApp, Email, Instagram y Web.
    </p>
    <div class="card">
      <h3 style="margin-top:0;font-size:16px;">➕ Añadir Documento o Política</h3>
      <form method="post" action="/knowledge/add" style="display:flex;flex-direction:column;gap:10px;">
        <input class="input" name="title" placeholder="Título (ej. Precios, Tiempos de Envío, Garantías)" required maxlength="120">
        <textarea class="textarea" name="content" rows="4" placeholder="Escribe los detalles exactos..." required maxlength="4000"></textarea>
        <button type="submit" class="btn btn-primary" style="align-self:flex-start;">Guardar en Memoria</button>
      </form>
    </div>
    {docs_html}
    """
    return render_app_shell(tenant["company_name"], tenant["user_email"], "knowledge", "Conocimiento IA", body)


@app.post("/knowledge/add")
async def knowledge_add(
    request: Request,
    title: str = Form(...),
    content: str = Form(...),
    tenant: dict = Depends(require_current_tenant),
):
    verify_same_origin(request)
    await add_knowledge_doc(tenant["tenant_id"], title, content)
    return RedirectResponse(url="/knowledge", status_code=303)


@app.post("/knowledge/delete")
async def knowledge_delete(
    request: Request, doc_id: int = Form(...), tenant: dict = Depends(require_current_tenant)
):
    verify_same_origin(request)
    await delete_knowledge_doc(tenant["tenant_id"], doc_id)
    return RedirectResponse(url="/knowledge", status_code=303)


# --- Settings: Billing (Stripe), Email Branding, Lead Webhooks, Shopify, Meta Ads, Twilio SMS & SMTP ---
@app.get("/settings", response_class=HTMLResponse)
async def settings_page(
    request: Request, saved: str = Query(""), tenant: dict = Depends(require_current_tenant)
):
    notice = (
        f"<div style='background:rgba(16,185,129,0.15);border:1px solid rgba(16,185,129,0.4);color:#6ee7b7;padding:12px 16px;border-radius:10px;margin-bottom:18px;font-size:13px;'>✅ {html.escape(saved)}</div>"
        if saved
        else ""
    )
    base_url = str(request.base_url).rstrip("/") if not IS_PRODUCTION else APP_BASE_URL
    shopify_webhook_url = f"{base_url}/webhooks/shopify/{tenant['tenant_id']}"
    leads_webhook_url = f"{base_url}/webhooks/leads/{tenant['tenant_id']}"
    lead_key = tenant.get("webhook_lead_key", "")

    plan_key = tenant.get("plan_tier", "growth")
    plan_info = PLAN_LIMITS.get(plan_key, PLAN_LIMITS["growth"])
    sub_status = (tenant.get("subscription_status") or "trial").upper()
    used_convs = await get_monthly_usage_count(tenant["tenant_id"])
    pct = min(100, int((used_convs / max(1, plan_info["monthly_convs"])) * 100))

    body = f"""
    <h1 style="margin:0 0 8px;font-size:24px;">⚙️ Facturación, Diseño de Correo e Integraciones</h1>
    <p style="color:var(--muted);font-size:14px;margin-top:0;margin-bottom:22px;">
      Todas tus credenciales externas se cifran con <strong>AES-256</strong> antes de guardarse en PostgreSQL.
    </p>
    {notice}

    <!-- 1. Facturación y Cancelación Stripe -->
    <div class="card">
      <div style="display:flex;justify-content:space-between;align-items:center;flex-wrap:wrap;gap:10px;margin-bottom:12px;">
        <div>
          <h3 style="margin:0;">💳 Plan y Facturación (Stripe)</h3>
          <div style="font-size:13px;color:var(--muted);margin-top:4px;">
            Plan actual: <strong style="color:var(--text);">{html.escape(plan_info['label'])}</strong> ·
            Estado: <span class="badge" style="background:rgba(16,185,129,0.18);color:#10b981;">{html.escape(sub_status)}</span>
          </div>
        </div>
        <form method="post" action="/billing/portal" style="margin:0;">
          <button type="submit" class="btn btn-ghost">🧾 Facturas / Cambiar Tarjeta / Cancelar</button>
        </form>
      </div>
      <div style="margin:12px 0 16px;">
        <div style="display:flex;justify-content:space-between;font-size:12px;color:var(--muted);margin-bottom:6px;">
          <span>Respuestas IA este mes</span>
          <strong>{used_convs} / {plan_info['monthly_convs']} ({pct}%)</strong>
        </div>
        <div style="height:8px;border-radius:999px;background:var(--card-2);border:1px solid var(--border);overflow:hidden;">
          <div style="height:100%;width:{pct}%;background:linear-gradient(90deg,#6366f1,#10b981);"></div>
        </div>
      </div>
      <div style="display:flex;gap:8px;flex-wrap:wrap;">
        <form method="post" action="/billing/checkout" style="margin:0;">
          <input type="hidden" name="plan" value="starter"><input type="hidden" name="billing" value="monthly">
          <button type="submit" class="btn btn-ghost">Activar Starter (49 €/mes)</button>
        </form>
        <form method="post" action="/billing/checkout" style="margin:0;">
          <input type="hidden" name="plan" value="growth"><input type="hidden" name="billing" value="monthly">
          <button type="submit" class="btn btn-primary">Activar Growth (119 €/mes)</button>
        </form>
        <form method="post" action="/billing/checkout" style="margin:0;">
          <input type="hidden" name="plan" value="agency"><input type="hidden" name="billing" value="monthly">
          <button type="submit" class="btn btn-emerald">Activar Agency (279 €/mes)</button>
        </form>
      </div>
    </div>

    <!-- 2. Diseñador Visual de Correo Electrónico -->
    <div class="card">
      <div style="display:flex;justify-content:space-between;align-items:center;flex-wrap:wrap;gap:10px;margin-bottom:14px;">
        <div>
          <h3 style="margin:0;">🎨 Diseño Visual de Correo Electrónico (Branding)</h3>
          <div style="font-size:12.5px;color:var(--muted);">Personaliza el logotipo, la foto principal, color de marca y botón CTA de los correos que envía tu IA.</div>
        </div>
        <a href="/settings/email-preview" target="_blank" rel="noopener" class="btn btn-ghost">👁️ Ver Vista Previa HTML</a>
      </div>
      <form method="post" action="/settings/email-branding" style="display:flex;flex-direction:column;gap:12px;">
        <div style="display:flex;gap:10px;flex-wrap:wrap;">
          <input class="input" name="email_logo_url" value="{html.escape(tenant.get('email_logo_url', ''))}" placeholder="URL HTTPS de tu Logotipo (ej. https://tudominio.com/logo.png)" style="flex:1;min-width:240px;">
          <div style="display:flex;align-items:center;gap:8px;">
            <label style="font-size:12px;color:var(--muted);">Color:</label>
            <input type="color" name="email_brand_color" value="{html.escape(tenant.get('email_brand_color', '#6366f1'))}" style="width:44px;height:38px;border:1px solid var(--border);border-radius:8px;background:transparent;cursor:pointer;">
          </div>
        </div>
        <input class="input" name="email_banner_url" value="{html.escape(tenant.get('email_banner_url', ''))}" placeholder="URL HTTPS de Foto / Banner principal del correo (ej. producto, portada o equipo)">
        <div style="display:flex;gap:10px;flex-wrap:wrap;">
          <input class="input" name="email_cta_text" value="{html.escape(tenant.get('email_cta_text', ''))}" placeholder="Texto del botón (ej. Agendar llamada de 15 min)" style="flex:1;min-width:200px;">
          <input class="input" name="email_cta_url" value="{html.escape(tenant.get('email_cta_url', ''))}" placeholder="Enlace HTTPS del botón (ej. https://calendly.com/...)" style="flex:1;min-width:220px;">
        </div>
        <textarea class="textarea" name="email_signature" rows="2" placeholder="Firma comercial al final del correo (Nombre, Cargo, Empresa)">{html.escape(tenant.get('email_signature', ''))}</textarea>
        <button type="submit" class="btn btn-primary" style="align-self:flex-start;">Guardar Diseño de Correo</button>
      </form>
      <hr style="border-color:var(--border);margin:16px 0;">
      <form method="post" action="/settings/test-email" style="display:flex;gap:8px;flex-wrap:wrap;align-items:center;">
        <input class="input" type="email" name="test_email" value="{html.escape(tenant['user_email'])}" placeholder="Correo destino para prueba" required style="max-width:280px;">
        <button type="submit" class="btn btn-ghost">📨 Enviar Correo de Prueba</button>
      </form>
    </div>

    <!-- 3. Webhook Google Ads & Formularios Web -->
    <div class="card" style="border-style:dashed;border-color:var(--cyan);">
      <div style="display:flex;justify-content:space-between;align-items:center;flex-wrap:wrap;gap:8px;">
        <h3 style="margin:0;">🎯 Captación Google Ads Lead Forms y Formularios Web</h3>
        <form method="post" action="/settings/rotate-lead-key" style="margin:0;">
          <button type="submit" class="btn btn-ghost" style="font-size:12px;">🔁 Rotar llave secreta</button>
        </form>
      </div>
      <div style="font-size:12.5px;color:var(--muted);margin:8px 0;">
        Pega esta URL y clave en <strong>Google Ads → Formularios para clientes potenciales → Webhook</strong> o en WordPress / Make / Zapier:
      </div>
      <div style="font-size:12px;display:grid;gap:6px;">
        <div><strong>URL Webhook:</strong> <code style="color:var(--cyan);">{html.escape(leads_webhook_url)}</code></div>
        <div><strong>Google Key / API Key:</strong> <code style="color:#10b981;">{html.escape(lead_key)}</code></div>
        <div><strong>URL directa para formularios web:</strong> <code style="color:var(--muted);word-break:break-all;">{html.escape(leads_webhook_url)}?key={html.escape(lead_key)}</code></div>
      </div>
    </div>

    <!-- 4. Perfil, Shopify, Meta Ads, Twilio SMS y SMTP -->
    <form method="post" action="/settings" class="card" style="display:flex;flex-direction:column;gap:14px;">
      <h3 style="margin:0;">🏢 Perfil de Empresa y Escalado</h3>
      <input class="input" name="company_name" value="{html.escape(tenant['company_name'])}" placeholder="Nombre de la empresa" required>
      <input class="input" name="website" value="{html.escape(tenant.get('website', ''))}" placeholder="Sitio web (https://...)">
      <input class="input" name="call_slots" value="{html.escape(tenant.get('call_slots', ''))}" placeholder="Horarios disponibles" required>
      <textarea class="textarea" name="escalation_rules" rows="2" required>{html.escape(tenant.get('escalation_rules', ''))}</textarea>
      <input class="input" name="human_agent_phone" value="{html.escape(tenant.get('human_agent_phone', ''))}" placeholder="WhatsApp supervisor humano (ej. 34600111222)">

      <hr style="border-color:var(--border);width:100%;">
      <h3 style="margin:0;">🛍️ Tienda Shopify (Pedidos, Stock y Carritos Abandonados)</h3>
      <div style="font-size:12px;color:var(--cyan);">URL Webhook para Shopify (<code>checkouts/create</code> y <code>orders/create</code>): <code>{html.escape(shopify_webhook_url)}</code></div>
      <input class="input" name="shopify_domain" value="{html.escape(tenant.get('shopify_domain', ''))}" placeholder="Dominio Shopify (ej. mitienda.myshopify.com)">
      <input class="input" type="password" name="new_shopify_token" placeholder="{'•••• Token Shopify guardado (deja vacío para conservar)' if tenant.get('shopify_access_token') else 'Shopify Admin API Access Token (shpat_...)'}">
      <input class="input" type="password" name="new_shopify_secret" placeholder="{'•••• Webhook Secret guardado' if tenant.get('shopify_webhook_secret') else 'Shopify Webhook Signing Secret (obligatorio en producción)'}">

      <hr style="border-color:var(--border);width:100%;">
      <h3 style="margin:0;">📊 Meta Ads & Retargeting Audiences</h3>
      <input class="input" name="meta_ad_account_id" value="{html.escape(tenant.get('meta_ad_account_id', ''))}" placeholder="Meta Ad Account ID (ej. act_123456789)">
      <input class="input" name="meta_audience_id" value="{html.escape(tenant.get('meta_audience_id', ''))}" placeholder="Meta Custom Audience ID para Retargeting">
      <input class="input" type="password" name="new_ads_token" placeholder="{'•••• Token Meta Ads guardado' if tenant.get('ads_access_token') else 'Meta Marketing API Token (ads_read, ads_management)'}">

      <hr style="border-color:var(--border);width:100%;">
      <h3 style="margin:0;">📲 SMS de Rescate (Tu cuenta Twilio — BYO Twilio)</h3>
      <div style="display:flex;gap:10px;flex-wrap:wrap;">
        <input class="input" name="twilio_account_sid" value="{html.escape(tenant.get('twilio_account_sid', ''))}" placeholder="Twilio Account SID (AC...)" style="flex:1;min-width:220px;">
        <input class="input" name="twilio_from_number" value="{html.escape(tenant.get('twilio_from_number', ''))}" placeholder="Número emisor (+34... o +1...)" style="width:210px;">
      </div>
      <input class="input" type="password" name="new_twilio_token" placeholder="{'•••• Auth Token Twilio cifrado guardado' if tenant.get('twilio_auth_token') else 'Twilio Auth Token (se cifra con AES-256)'}">

      <hr style="border-color:var(--border);width:100%;">
      <h3 style="margin:0;">✉️ Servidor de Correo SMTP (Para el Agente de Email IA)</h3>
      <div style="display:flex;gap:10px;flex-wrap:wrap;">
        <input class="input" name="smtp_host" value="{html.escape(tenant.get('smtp_host', ''))}" placeholder="Servidor SMTP (ej. smtp.resend.com o smtp.gmail.com)" style="flex:1;min-width:200px;">
        <input class="input" type="number" name="smtp_port" value="{tenant.get('smtp_port', 587)}" style="width:110px;">
      </div>
      <input class="input" name="smtp_user" value="{html.escape(tenant.get('smtp_user', ''))}" placeholder="Correo o usuario SMTP">
      <input class="input" type="password" name="new_smtp_pass" placeholder="{'•••• Contraseña SMTP guardada' if tenant.get('smtp_password') else 'Contraseña o App Password SMTP'}">

      <button type="submit" class="btn btn-emerald" style="align-self:flex-start;">Guardar Todas las Integraciones</button>
    </form>
    """
    return render_app_shell(tenant["company_name"], tenant["user_email"], "settings", "Ajustes e Integraciones", body)


@app.get("/settings/email-preview", response_class=HTMLResponse)
async def settings_email_preview(tenant: dict = Depends(require_current_tenant)):
    sample_body = (
        f"Hola Andrea,\n\n"
        f"Gracias por ponerte en contacto con {tenant['company_name']}. "
        f"Hemos revisado tu solicitud y preparamos una propuesta clara para ayudarte a escalar tus resultados esta misma semana.\n\n"
        f"Si tienes 15 minutos mañana, pulsa el botón de abajo o respóndenos directamente a este correo."
    )
    return render_branded_email_html(sample_body, company_name=tenant["company_name"], tenant_cfg=tenant)


@app.post("/settings/email-branding")
async def settings_save_email_branding(
    request: Request,
    email_logo_url: str = Form(""),
    email_banner_url: str = Form(""),
    email_brand_color: str = Form("#6366f1"),
    email_cta_text: str = Form(""),
    email_cta_url: str = Form(""),
    email_signature: str = Form(""),
    tenant: dict = Depends(require_current_tenant),
):
    verify_same_origin(request)
    await update_tenant_email_branding(
        tenant["tenant_id"],
        email_logo_url,
        email_banner_url,
        email_brand_color,
        email_cta_text,
        email_cta_url,
        email_signature,
    )
    return RedirectResponse(url="/settings?saved=Diseño+de+correo+guardado.+Abre+la+Vista+Previa+para+revisarlo", status_code=303)


@app.post("/settings/test-email")
async def settings_send_test_email(
    request: Request,
    test_email: str = Form(...),
    tenant: dict = Depends(require_current_tenant),
):
    verify_same_origin(request)
    sample_body = (
        f"Hola,\n\nEste es un correo de prueba con tu plantilla visual personalizada de {tenant['company_name']}.\n\n"
        f"Si ves tu logotipo, foto, color y botón correctamente, tu Agente de Email IA está listo para enviar campañas."
    )
    ok = await send_commercial_email(
        test_email,
        f"Prueba de diseño — {tenant['company_name']}",
        sample_body,
        company_name=tenant["company_name"],
        tenant_cfg=tenant,
    )
    msg = "Correo+de+prueba+enviado+(revisa+tu+bandeja+o+logs+de+Docker+si+SMTP+está+vacío)" if ok else "No+se+pudo+enviar+el+correo+de+prueba"
    return RedirectResponse(url=f"/settings?saved={msg}", status_code=303)


@app.post("/settings/rotate-lead-key")
async def settings_rotate_lead_key(
    request: Request, tenant: dict = Depends(require_current_tenant)
):
    verify_same_origin(request)
    await regenerate_webhook_lead_key(tenant["tenant_id"])
    return RedirectResponse(url="/settings?saved=Nueva+llave+secreta+de+webhook+generada", status_code=303)


@app.post("/settings")
async def settings_save(
    request: Request,
    company_name: str = Form(...),
    website: str = Form(""),
    call_slots: str = Form(...),
    escalation_rules: str = Form(...),
    human_agent_phone: str = Form(""),
    shopify_domain: str = Form(""),
    new_shopify_token: str = Form(""),
    new_shopify_secret: str = Form(""),
    meta_ad_account_id: str = Form(""),
    meta_audience_id: str = Form(""),
    new_ads_token: str = Form(""),
    twilio_account_sid: str = Form(""),
    new_twilio_token: str = Form(""),
    twilio_from_number: str = Form(""),
    smtp_host: str = Form(""),
    smtp_port: int = Form(587),
    smtp_user: str = Form(""),
    new_smtp_pass: str = Form(""),
    tenant: dict = Depends(require_current_tenant),
):
    verify_same_origin(request)
    await update_tenant_settings(
        tenant["tenant_id"],
        company_name,
        website,
        call_slots,
        escalation_rules,
        human_agent_phone,
        meta_ad_account_id,
        meta_audience_id,
        new_ads_token,
        shopify_domain,
        new_shopify_token,
        new_shopify_secret,
        smtp_host,
        smtp_port,
        smtp_user,
        new_smtp_pass,
        twilio_account_sid,
        new_twilio_token,
        twilio_from_number,
    )
    return RedirectResponse(url="/settings?saved=Todas+las+integraciones+fueron+guardadas+y+cifradas", status_code=303)


# --- Embeddable Web Chat Widget ---
@app.get("/widget.js")
async def embeddable_widget_script(request: Request, tenant: str = Query("algorithm")):
    base_url = str(request.base_url).rstrip("/") if not IS_PRODUCTION else APP_BASE_URL
    api_js = json.dumps(f"{base_url}/api/widget/chat")
    tenant_js = json.dumps(tenant)
    js = f"""
    (function() {{
      const API = {api_js};
      const TENANT = {tenant_js};
      let vid = localStorage.getItem("saas_vid");
      if (!vid) {{ vid = "web_" + Math.random().toString(36).slice(2, 10); localStorage.setItem("saas_vid", vid); }}
      const btn = document.createElement("button");
      btn.textContent = "💬 Chat IA";
      Object.assign(btn.style, {{position:"fixed",bottom:"20px",right:"20px",zIndex:"99999",background:"linear-gradient(135deg,#6366f1,#8b5cf6)",color:"#fff",border:"none",borderRadius:"999px",padding:"13px 20px",fontWeight:"bold",cursor:"pointer",boxShadow:"0 6px 20px rgba(99,102,241,0.4)"}});
      const box = document.createElement("div");
      Object.assign(box.style, {{display:"none",position:"fixed",bottom:"80px",right:"20px",width:"330px",height:"420px",zIndex:"99999",background:"#0b1120",color:"#fff",borderRadius:"16px",border:"1px solid #1e293b",flexDirection:"column",overflow:"hidden",fontFamily:"system-ui,sans-serif",boxShadow:"0 14px 35px rgba(0,0,0,0.5)"}});
      box.innerHTML = '<div style="padding:14px;background:#111827;border-bottom:1px solid #1e293b;font-weight:bold;font-size:14px;">⚡ Asistente Virtual</div><div id="saas-msgs" style="flex:1;padding:12px;overflow-y:auto;font-size:13px;"></div><form id="saas-form" style="display:flex;border-top:1px solid #1e293b;"><input id="saas-inp" placeholder="Escribe tu consulta..." style="flex:1;padding:12px;border:none;background:#090d16;color:#fff;outline:none;"><button style="background:#10b981;color:#fff;border:none;padding:0 16px;font-weight:bold;cursor:pointer;">Enviar</button></form>';
      document.body.appendChild(btn); document.body.appendChild(box);
      const msgs = box.querySelector("#saas-msgs");
      function addMsg(content, isUser) {{
        const row = document.createElement("div");
        row.style.margin = "6px 0";
        row.style.textAlign = isUser ? "right" : "left";
        const span = document.createElement("span");
        span.textContent = content;
        span.style.background = isUser ? "#6366f1" : "#1e293b";
        span.style.padding = "7px 11px";
        span.style.borderRadius = "10px";
        span.style.display = "inline-block";
        row.appendChild(span);
        msgs.appendChild(row);
        msgs.scrollTop = msgs.scrollHeight;
      }}
      btn.onclick = () => {{ box.style.display = box.style.display === "none" ? "flex" : "none"; }};
      box.querySelector("#saas-form").onsubmit = async (e) => {{
        e.preventDefault();
        const inp = box.querySelector("#saas-inp");
        const txt = inp.value.trim(); if (!txt) return;
        inp.value = "";
        addMsg(txt, true);
        const res = await fetch(API, {{method:"POST",headers:{{"Content-Type":"application/json"}},body:JSON.stringify({{tenant_id:TENANT,visitor_id:vid,text:txt}})}});
        const data = await res.json();
        addMsg(data.reply_text || "...", false);
      }};
    }})();
    """
    return Response(content=js, media_type="application/javascript")


@app.options("/api/widget/chat")
async def widget_chat_options():
    return Response(status_code=204)


@app.post("/api/widget/chat")
async def widget_chat_endpoint(req: WidgetChatRequest):
    decision = await process_incoming_message(
        user_phone=req.visitor_id.strip()[:40],
        customer_name=req.visitor_name.strip()[:60],
        text=req.text.strip()[:MAX_MESSAGE_CHARS],
        channel="web_widget",
        tenant_id_override=req.tenant_id.strip()[:50],
    )
    return {"reply_text": decision.reply_text, "escalated": decision.escalate_to_human}