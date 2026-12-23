from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
import hmac
import html
import os
from urllib.parse import quote, urlparse
from fastapi import Depends, HTTPException, Request, Response, status
from app.config import IS_PRODUCTION, is_superadmin_email
from app.core.permissions import has_permission, normalize_role
from app.core.quotas import (
    get_effective_plan_spec,
    has_active_subscription,
    is_superadmin_tenant,
)
from app.database import (
    get_tenant_by_id,
    get_user_by_email,
    get_user_by_id,
    is_db_session_revoked,
)
from app.redis_client import is_session_jti_revoked, revoke_session_jti
from app.security import (
    create_csrf_token,
    get_session_jti,
    sanitize_next_url,
    verify_csrf_token,
    verify_session_token,
)
from app.ui import UI_ICONS, render_app_shell

COOKIE_NAME = "saas_session"
CSRF_COOKIE_NAME = "saas_csrf"
INVITE_OAUTH_COOKIE = "saas_invite_tok"
LAST_INVITE_COOKIE = "saas_last_invite"
SESSION_MAX_AGE_SEC = 604_800
TRUST_PROXY_HEADERS = os.getenv("TRUST_PROXY_HEADERS", "false").strip().lower() == "true"

_ONBOARDING_EXEMPT_PREFIXES = (
    "/onboarding",
    "/logout",
    "/superadmin",
)


class UnauthenticatedRedirectError(Exception):
    def __init__(self, location: str = "/login", clear_cookies: bool = True):
        self.location = location
        self.clear_cookies = clear_cookies


class PermissionDeniedError(Exception):
    def __init__(self, tenant: dict, required_permission: str):
        self.tenant = tenant
        self.required_permission = required_permission


class SubscriptionRequiredError(Exception):
    def __init__(self, tenant: dict, feature_label: str = "esta función"):
        self.tenant = tenant
        self.feature_label = feature_label


def set_session_cookies(response: Response, token: str, jti: str = "") -> None:
    """Emite las cookies de sesión y CSRF con atributos consistentes."""
    response.set_cookie(
        key=COOKIE_NAME,
        value=token,
        path="/",
        httponly=True,
        secure=IS_PRODUCTION,
        samesite="lax",
        max_age=SESSION_MAX_AGE_SEC,
    )
    session_jti = jti or get_session_jti(verify_session_token(token), token)
    csrf_val = create_csrf_token(session_jti)
    if csrf_val:
        response.set_cookie(
            key=CSRF_COOKIE_NAME,
            value=csrf_val,
            path="/",
            httponly=False,
            secure=IS_PRODUCTION,
            samesite="lax",
            max_age=SESSION_MAX_AGE_SEC,
        )


def clear_auth_cookies(response: Response) -> None:
    """Limpia TODAS las cookies de autenticación/CSRF usando exactamente los mismos atributos."""
    for name, is_http_only in (
        (COOKIE_NAME, True),
        (CSRF_COOKIE_NAME, False),
        (INVITE_OAUTH_COOKIE, True),
        (LAST_INVITE_COOKIE, True),
    ):
        response.delete_cookie(
            key=name,
            path="/",
            secure=IS_PRODUCTION,
            httponly=is_http_only,
            samesite="lax",
        )


def verify_csrf_protection(
    request: Request,
    form_csrf_token: str = "",
    session_jti: str = "",
) -> None:
    """Protección CSRF multicapa: Origin/Referer + Double-Submit Cookie / HMAC bound to jti."""
    verify_same_origin(request)
    cookie_csrf = (request.cookies.get(CSRF_COOKIE_NAME) or "").strip()
    submitted = (
        (form_csrf_token or "").strip()
        or (request.headers.get("x-csrf-token") or "").strip()
    )
    if cookie_csrf:
        if not submitted or not hmac.compare_digest(cookie_csrf, submitted):
            raise HTTPException(status_code=403, detail="Token CSRF faltante o inválido.")
        if session_jti and not verify_csrf_token(submitted, session_jti):
            raise HTTPException(status_code=403, detail="Token CSRF no corresponde a la sesión.")
    elif submitted and session_jti:
        if not verify_csrf_token(submitted, session_jti):
            raise HTTPException(status_code=403, detail="Token CSRF inválido.")


def money_to_cents(value: str | int | float | Decimal | None) -> int:
    """Convierte importes a centavos con Decimal exacto (sin errores binarios de float)."""
    if value is None:
        return 0
    raw = str(value).strip().replace(",", ".")
    if not raw:
        return 0
    try:
        dec = Decimal(raw)
    except InvalidOperation:
        return 0
    if dec <= 0:
        return 0
    return int((dec * Decimal("100")).quantize(Decimal("1"), rounding=ROUND_HALF_UP))


def get_client_ip(request: Request) -> str:
    if TRUST_PROXY_HEADERS:
        forwarded = request.headers.get("x-forwarded-for")
        if forwarded:
            return forwarded.split(",")[0].strip()
    return request.client.host if request.client else "unknown"


def verify_same_origin(request: Request) -> None:
    origin = request.headers.get("origin") or request.headers.get("referer")
    host = (request.headers.get("host") or "").strip().lower()
    forwarded_host = (request.headers.get("x-forwarded-host") or "").strip().lower()
    if IS_PRODUCTION and not origin:
        raise HTTPException(status_code=403, detail="Missing Origin/Referer header.")
    if origin and (host or forwarded_host):
        parsed = urlparse(origin)
        allowed = {h for h in [host, *(fh.strip() for fh in forwarded_host.split(","))] if h}
        if parsed.netloc and parsed.netloc.lower() not in allowed:
            raise HTTPException(status_code=403, detail="CSRF origin mismatch blocked.")


def notice_box(text: str, kind: str = "ok") -> str:
    if not text:
        return ""
    if kind == "err":
        return (
            "<div style='display:flex;align-items:center;gap:8px;background:var(--danger-soft);"
            "border:1px solid rgba(220,38,38,0.3);color:var(--danger);padding:11px 14px;"
            f"border-radius:10px;margin-bottom:16px;font-size:13px;font-weight:500;'>{UI_ICONS['alert']}<span>{html.escape(text)}</span></div>"
        )
    return (
        "<div style='display:flex;align-items:center;gap:8px;background:var(--brand-soft);"
        "border:1px solid var(--brand-border);color:var(--brand);padding:11px 14px;"
        f"border-radius:10px;margin-bottom:16px;font-size:13px;font-weight:500;'>{UI_ICONS['check']}<span>{html.escape(text)}</span></div>"
    )


def shell(tenant: dict, active_tab: str, title: str, body: str) -> str:
    plan_spec = get_effective_plan_spec(tenant)
    return render_app_shell(
        company=tenant["company_name"],
        user_email=tenant["user_email"],
        active_tab=active_tab,
        title=title,
        body=body,
        user_name=tenant.get("user_name", ""),
        user_role=tenant.get("user_role", "agent"),
        user_avatar=tenant.get("user_avatar", ""),
        company_logo=tenant.get("company_logo_url", ""),
        is_superadmin=is_superadmin_tenant(tenant),
        has_active_plan=has_active_subscription(tenant),
        plan_label=plan_spec.get("label", ""),
        vip_setup_status=tenant.get("vip_setup_status", "none"),
        user_id=tenant.get("user_id", ""),
        tenant_id=tenant.get("tenant_id", ""),
        csrf_token=tenant.get("csrf_token", ""),
    )


async def resolve_session_tenant_with_reason(cookie_value: str) -> tuple[dict | None, str]:
    """Resuelve y valida una sesión contra firma, Redis, PostgreSQL (revoked_at) y session_version."""
    raw_token = (cookie_value or "").strip()
    if not raw_token:
        return None, "missing"

    session = verify_session_token(raw_token)
    if not session:
        return None, "invalid"

    jti = get_session_jti(session, raw_token)
    if jti:
        if await is_session_jti_revoked(jti):
            return None, "revoked"
        if await is_db_session_revoked(jti):
            await revoke_session_jti(jti)
            return None, "revoked"

    user = None
    uid = session.get("uid") or session.get("user_id")
    if uid is not None:
        try:
            user = await get_user_by_id(int(uid))
        except Exception:
            user = None
    if not user and session.get("email"):
        user = await get_user_by_email(session["email"])

    if not user or user["tenant_id"] != session.get("tid"):
        return None, "invalid"

    if not user.get("is_active", True):
        return None, "inactive"

    token_sv = int(session.get("sv", 1))
    db_sv = int(user.get("session_version", 1))
    if token_sv != db_sv:
        return None, "version_mismatch"

    tenant = await get_tenant_by_id(user["tenant_id"])
    if not tenant:
        return None, "invalid"

    tenant["user_id"] = user["id"]
    tenant["user_email"] = user["email"]
    tenant["user_role"] = normalize_role(user.get("role"))
    tenant["user_name"] = user.get("full_name") or user["email"].split("@")[0].title()
    tenant["user_avatar"] = user.get("avatar_url") or ""
    tenant["auth_provider"] = user.get("auth_provider") or "local"
    tenant["session_version"] = db_sv
    tenant["session_jti"] = jti
    tenant["csrf_token"] = create_csrf_token(jti)
    tenant["is_superadmin"] = bool(user.get("is_superadmin")) or is_superadmin_email(user["email"])
    return tenant, "ok"


async def resolve_session_tenant(cookie_value: str) -> dict | None:
    tenant, _ = await resolve_session_tenant_with_reason(cookie_value)
    return tenant


async def _resolve_authenticated_tenant(request: Request) -> dict:
    raw_cookie = request.cookies.get(COOKIE_NAME, "")
    tenant, reason = await resolve_session_tenant_with_reason(raw_cookie)
    if tenant:
        return tenant

    had_cookie = bool(raw_cookie)
    if reason == "inactive":
        raise UnauthenticatedRedirectError(
            "/login?error=Tu+cuenta+fue+desactivada+por+la+empresa",
            clear_cookies=True,
        )
    if reason == "version_mismatch":
        raise UnauthenticatedRedirectError(
            "/login?error=Tu+sesión+fue+cerrada+por+seguridad.+Inicia+sesión+nuevamente",
            clear_cookies=True,
        )

    login_url = "/login"
    if request.method == "GET":
        req_path = request.url.path or ""
        req_qs = request.url.query or ""
        candidate = f"{req_path}?{req_qs}" if req_qs else req_path
        safe_next = sanitize_next_url(candidate)
        if safe_next and safe_next not in {"/", "/inbox"}:
            login_url = f"/login?next={quote(safe_next, safe='/?=&')}"

    raise UnauthenticatedRedirectError(login_url, clear_cookies=had_cookie)


async def require_authenticated_tenant_raw(request: Request) -> dict:
    """Usado por /onboarding y /superadmin sin forzar redirección circular a /onboarding."""
    return await _resolve_authenticated_tenant(request)


async def require_current_tenant(request: Request) -> dict:
    tenant = await _resolve_authenticated_tenant(request)
    path = request.url.path or "/"
    if not tenant.get("onboarding_completed", False):
        if not any(path.startswith(pfx) for pfx in _ONBOARDING_EXEMPT_PREFIXES):
            raise HTTPException(
                status_code=status.HTTP_303_SEE_OTHER,
                headers={"Location": "/onboarding"},
            )
    return tenant


def require_permission(permission: str):
    async def _checker(tenant: dict = Depends(require_current_tenant)) -> dict:
        if not has_permission(tenant.get("user_role"), permission):
            raise PermissionDeniedError(tenant, permission)
        return tenant

    return _checker


def require_active_subscription(feature_label: str = "esta función"):
    async def _checker(tenant: dict = Depends(require_current_tenant)) -> dict:
        if not has_active_subscription(tenant):
            raise SubscriptionRequiredError(tenant, feature_label)
        return tenant

    return _checker


async def require_superadmin(
    tenant: dict = Depends(require_authenticated_tenant_raw),
) -> dict:
    if not is_superadmin_tenant(tenant):
        raise HTTPException(status_code=403, detail="Acceso exclusivo para Superadmin.")
    return tenant
