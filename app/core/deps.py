from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
import html
import os
from urllib.parse import urlparse
from fastapi import Depends, HTTPException, Request, status
from app.config import IS_PRODUCTION, is_superadmin_email
from app.core.permissions import has_permission, normalize_role
from app.core.quotas import (
    get_effective_plan_spec,
    has_active_subscription,
    is_superadmin_tenant,
)
from app.database import get_tenant_by_id, get_user_by_email, get_user_by_id
from app.security import verify_session_token
from app.ui import UI_ICONS, render_app_shell

COOKIE_NAME = "saas_session"
TRUST_PROXY_HEADERS = os.getenv("TRUST_PROXY_HEADERS", "false").strip().lower() == "true"

_ONBOARDING_EXEMPT_PREFIXES = (
    "/onboarding",
    "/logout",
    "/superadmin",
)


class PermissionDeniedError(Exception):
    def __init__(self, tenant: dict, required_permission: str):
        self.tenant = tenant
        self.required_permission = required_permission


class SubscriptionRequiredError(Exception):
    def __init__(self, tenant: dict, feature_label: str = "esta función"):
        self.tenant = tenant
        self.feature_label = feature_label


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
    )


async def _resolve_authenticated_tenant(request: Request) -> dict:
    session = verify_session_token(request.cookies.get(COOKIE_NAME, ""))
    if not session:
        raise HTTPException(status_code=status.HTTP_303_SEE_OTHER, headers={"Location": "/login"})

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
        raise HTTPException(status_code=status.HTTP_303_SEE_OTHER, headers={"Location": "/login"})

    if not user.get("is_active", True):
        raise HTTPException(
            status_code=status.HTTP_303_SEE_OTHER,
            headers={"Location": "/login?error=Tu+cuenta+fue+desactivada+por+la+empresa"},
        )

    token_sv = int(session.get("sv", 1))
    db_sv = int(user.get("session_version", 1))
    if token_sv != db_sv:
        raise HTTPException(
            status_code=status.HTTP_303_SEE_OTHER,
            headers={"Location": "/login?error=Tu+sesión+fue+cerrada+por+seguridad.+Inicia+sesión+nuevamente"},
        )

    tenant = await get_tenant_by_id(user["tenant_id"])
    if not tenant:
        raise HTTPException(status_code=status.HTTP_303_SEE_OTHER, headers={"Location": "/login"})

    tenant["user_id"] = user["id"]
    tenant["user_email"] = user["email"]
    tenant["user_role"] = normalize_role(user.get("role"))
    tenant["user_name"] = user.get("full_name") or user["email"].split("@")[0].title()
    tenant["user_avatar"] = user.get("avatar_url") or ""
    tenant["auth_provider"] = user.get("auth_provider") or "local"
    tenant["session_version"] = db_sv
    tenant["is_superadmin"] = bool(user.get("is_superadmin")) or is_superadmin_email(user["email"])
    return tenant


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
