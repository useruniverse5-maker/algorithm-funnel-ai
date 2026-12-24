import asyncio
import csv
import io
import re
from typing import Any
import asyncpg
from fastapi import (
    APIRouter,
    Depends,
    HTTPException,
    Query,
    Request,
    Response,
    WebSocket,
    WebSocketDisconnect,
)
from fastapi.encoders import jsonable_encoder
from pydantic import BaseModel, Field
from app.ads_analyst import fetch_meta_ads_summary
from app.billing import get_billing_overview
from app.config import APP_BASE_URL, IS_PRODUCTION, is_superadmin_email
from app.core.audit import log_audit_event, log_security_event
from app.core.deps import (
    COOKIE_NAME,
    clear_auth_cookies,
    get_client_ip,
    resolve_session_tenant,
    set_session_cookies,
    verify_csrf_protection,
)
from app.core.permissions import (
    ROLE_LABELS,
    assignable_roles_for,
    has_permission,
    normalize_role,
)
from app.core.quotas import (
    evaluate_ai_quota,
    get_currency_catalog,
    get_plan_spec,
    has_active_subscription,
    is_channel_configured,
    is_superadmin_tenant,
    normalize_currency,
    normalize_overage_mode,
)
from app.core.realtime import inbox_hub, is_allowed_origin
from app.database import (
    LEAD_STATUSES,
    bump_user_session_version,
    create_manual_lead,
    fetch_dashboard_data,
    get_knowledge_docs,
    get_lead_detail,
    get_monthly_usage_count,
    get_tenant_by_id,
    get_user_by_email,
    get_user_by_id,
    list_crm_leads,
    list_funnels,
    list_pending_invites,
    list_recent_funnel_runs,
    list_tenant_agents,
    list_tenant_users,
    register_user_session,
    revoke_user_session,
    save_message,
    update_agent,
    update_knowledge_doc,
    update_lead_crm,
)
from app.modules.inventory.service import (
    list_movements,
    list_products,
    list_stock_counts,
)
from app.modules.orders.exports import _safe_csv_cell, query_sales_and_payments
from app.processor import send_outbound_message, set_ai_paused
from app.core.rate_limit import check_rate_limit
from app.redis_client import (
    clear_failed_logins,
    is_login_blocked,
    record_failed_login,
    revoke_session_jti,
)
from app.security import (
    create_session_token,
    get_session_jti,
    verify_password,
    verify_session_token,
)

MAX_MESSAGE_CHARS = 1500
ALL_PERMISSIONS = (
    "inbox.operate",
    "inbox.simulate",
    "orders.view",
    "orders.create",
    "orders.manage",
    "inventory.manage",
    "inventory.count_submit",
    "inventory.count_approve",
    "reports.export_csv",
    "knowledge.edit",
    "funnels.manage",
    "agents.manage",
    "team.manage_agents",
    "team.manage_admins",
    "billing.manage",
    "settings.manage",
)

router = APIRouter()


class LoginPayload(BaseModel):
    email: str = Field(..., min_length=3, max_length=160)
    password: str = Field(..., min_length=1, max_length=200)


class InboxReplyPayload(BaseModel):
    channel: str = Field("whatsapp", max_length=30)
    user_phone: str = Field(..., min_length=1, max_length=60)
    reply_text: str = Field(..., min_length=1, max_length=MAX_MESSAGE_CHARS)


class InboxResumePayload(BaseModel):
    channel: str = Field("whatsapp", max_length=30)
    user_phone: str = Field(..., min_length=1, max_length=60)


class BillingPrefsPayload(BaseModel):
    default_currency: str = Field("MXN", max_length=5)
    billing_currency: str = Field("MXN", max_length=5)
    timezone: str = Field("America/Mexico_City", max_length=60)
    overage_mode: str = Field("pay_as_you_go", max_length=30)
    allowed_widget_origins: str = Field("", max_length=500)


class AgentUpdatePayload(BaseModel):
    agent_name: str = Field(..., min_length=1, max_length=80)
    channel_account_id: str = Field("", max_length=60)
    waba_id: str | None = Field(None, max_length=60)
    system_instructions: str = Field(..., min_length=1, max_length=2000)
    access_token: str = Field("", max_length=1000)


class KnowledgeUpdatePayload(BaseModel):
    title: str = Field(..., min_length=1, max_length=120)
    content: str = Field(..., min_length=1, max_length=4000)


class LeadUpdatePayload(BaseModel):
    status: str = Field("Nuevo", min_length=1, max_length=40)
    notes: str | None = Field(None, max_length=2000)
    assigned_user_id: int | None = None


class LeadCreatePayload(BaseModel):
    client_name: str = Field(..., min_length=1, max_length=80)
    user_phone: str = Field(..., min_length=1, max_length=40)
    channel: str = Field("whatsapp", max_length=30)
    service_needed: str = Field(..., min_length=1, max_length=120)
    project_goal: str = Field("", max_length=500)
    status: str = Field("Nuevo", min_length=1, max_length=40)
    notes: str = Field("", max_length=2000)
    assigned_user_id: int | None = None


def _make_session_token(
    user_id: int, tenant_id: str, email: str, session_version: int = 1
) -> str:
    try:
        return create_session_token(user_id, tenant_id, email, int(session_version))
    except TypeError:
        return create_session_token(user_id, tenant_id, email)


def _verify_api_origin(request: Request) -> None:
    origin = request.headers.get("origin") or request.headers.get("referer") or ""
    host = request.headers.get("host") or ""
    forwarded_host = request.headers.get("x-forwarded-host") or ""
    if not is_allowed_origin(origin, host, APP_BASE_URL, IS_PRODUCTION, forwarded_host):
        raise HTTPException(status_code=403, detail="Origen no autorizado.")


def _public_user(tenant: dict[str, Any]) -> dict[str, Any]:
    role = normalize_role(tenant.get("user_role"))
    return {
        "id": tenant.get("user_id"),
        "email": tenant.get("user_email"),
        "full_name": tenant.get("user_name"),
        "role": role,
        "role_label": ROLE_LABELS.get(role, "Agente"),
        "avatar_url": tenant.get("user_avatar", ""),
        "auth_provider": tenant.get("auth_provider", "local"),
        "is_superadmin": is_superadmin_tenant(tenant),
    }


def _public_tenant(tenant: dict[str, Any]) -> dict[str, Any]:
    return {
        "tenant_id": tenant.get("tenant_id"),
        "company_name": tenant.get("company_name"),
        "website": tenant.get("website", ""),
        "company_logo_url": tenant.get("company_logo_url", ""),
        "industry": tenant.get("industry", ""),
        "country": tenant.get("country", "MX"),
        "onboarding_completed": bool(tenant.get("onboarding_completed", False)),
        "plan_tier": (tenant.get("plan_tier") or "none").lower(),
        "subscription_status": (tenant.get("subscription_status") or "inactive").lower(),
        "has_active_subscription": has_active_subscription(tenant),
        "vip_setup_status": (tenant.get("vip_setup_status") or "none").lower(),
        "default_currency": normalize_currency(tenant.get("default_currency")),
        "billing_currency": normalize_currency(
            tenant.get("billing_currency") or tenant.get("default_currency")
        ),
        "timezone": tenant.get("timezone") or "America/Mexico_City",
        "overage_mode": normalize_overage_mode(tenant.get("overage_mode")),
    }


def sanitize_stock_counts(counts: list[dict[str, Any]], can_approve: bool) -> list[dict[str, Any]]:
    """Oculta system_qty y diff_qty a roles sin permiso de aprobación (conteo ciego real)."""
    safe_list = []
    for c in counts:
        entry = {
            "id": c.get("id"),
            "note": c.get("note", ""),
            "status": c.get("status", ""),
            "submitted_by_label": c.get("submitted_by_label", ""),
            "created_at": c.get("created_at", ""),
            "item_count": len(c.get("items") or []),
        }
        if can_approve:
            entry["items"] = c.get("items") or []
        safe_list.append(entry)
    return safe_list


async def _load_session_tenant(cookie_value: str) -> dict[str, Any] | None:
    return await resolve_session_tenant(cookie_value)


async def require_api_user(request: Request) -> dict[str, Any]:
    tenant = await _load_session_tenant(request.cookies.get(COOKIE_NAME, ""))
    if not tenant:
        raise HTTPException(status_code=401, detail="Sesión no válida o expirada.")
    path = request.url.path or ""
    if not tenant.get("onboarding_completed", False) and path not in {
        "/api/v1/auth/me",
        "/api/v1/auth/session",
        "/api/v1/auth/logout",
        "/api/v1/auth/logout-all",
    }:
        raise HTTPException(
            status_code=403,
            detail="Completa primero el perfil de tu empresa en /onboarding.",
        )
    return tenant


def require_api_permission(permission: str):
    async def _checker(tenant: dict[str, Any] = Depends(require_api_user)) -> dict[str, Any]:
        if not has_permission(tenant.get("user_role"), permission):
            raise HTTPException(status_code=403, detail="No tienes permisos para esta acción.")
        return tenant

    return _checker


# --- Auth JSON API ---
@router.post("/api/v1/auth/login")
async def api_login(request: Request, response: Response, payload: LoginPayload):
    _verify_api_origin(request)
    client_ip = get_client_ip(request)
    clean_email = payload.email.strip().lower()
    brute_key = f"{client_ip}:{clean_email}"
    ok_rl, _ = await check_rate_limit(f"auth:api_login:{client_ip}", max_requests=20, window_seconds=300)
    if not ok_rl or await is_login_blocked(client_ip) or await is_login_blocked(brute_key):
        raise HTTPException(
            status_code=429,
            detail="Demasiados intentos. Espera 15 minutos por seguridad.",
        )

    user = await get_user_by_email(clean_email)
    if not user or not verify_password(payload.password, user["password_hash"]):
        await record_failed_login(client_ip)
        await record_failed_login(brute_key)
        await log_security_event(
            "auth.login_failed",
            tenant_id=user["tenant_id"] if user else "",
            actor_type="user",
            actor_id=str(user["id"]) if user else "",
            actor_label=clean_email,
            entity_type="auth",
            ip_address=client_ip,
            details={"channel": "api_v1", "reason": "invalid_credentials"},
        )
        raise HTTPException(status_code=401, detail="Correo o contraseña incorrectos.")

    if not user.get("is_active", True):
        raise HTTPException(status_code=403, detail="Tu cuenta fue desactivada por la empresa.")

    await clear_failed_logins(client_ip)
    await clear_failed_logins(brute_key)
    token = _make_session_token(
        user["id"], user["tenant_id"], user["email"], int(user.get("session_version", 1))
    )
    jti = get_session_jti(verify_session_token(token), token)
    await register_user_session(
        jti=jti,
        user_id=int(user["id"]),
        tenant_id=user["tenant_id"],
        ip_address=client_ip,
        user_agent=request.headers.get("user-agent", ""),
    )
    set_session_cookies(response, token, jti)
    tenant = await _load_session_tenant(token)
    role = normalize_role(user.get("role"))
    return {
        "user": _public_user(tenant or {}),
        "tenant": _public_tenant(tenant or {}),
        "permissions": [p for p in ALL_PERMISSIONS if has_permission(role, p)],
    }


@router.get("/api/v1/auth/session")
async def api_auth_session(request: Request, response: Response):
    """Endpoint ligero para verificación en vivo (anti-bfcache / multi-tab)."""
    response.headers["Cache-Control"] = "no-store, no-cache, must-revalidate, private, max-age=0"
    response.headers["Pragma"] = "no-cache"
    response.headers["Expires"] = "0"
    response.headers["Vary"] = "Cookie"
    tenant = await _load_session_tenant(request.cookies.get(COOKIE_NAME, ""))
    if not tenant:
        raise HTTPException(
            status_code=401,
            detail="Sesión no válida o expirada.",
            headers={
                "Cache-Control": "no-store, no-cache, must-revalidate, private, max-age=0",
                "Pragma": "no-cache",
                "Expires": "0",
                "Vary": "Cookie",
            },
        )
    return {
        "authenticated": True,
        "user_id": tenant["user_id"],
        "tenant_id": tenant["tenant_id"],
        "email": tenant["user_email"],
        "role": normalize_role(tenant.get("user_role")),
        "is_superadmin": is_superadmin_tenant(tenant),
        "onboarding_completed": bool(tenant.get("onboarding_completed", False)),
    }


@router.get("/api/v1/auth/me")
async def api_me(tenant: dict[str, Any] = Depends(require_api_user)):
    role = normalize_role(tenant.get("user_role"))
    return {
        "user": _public_user(tenant),
        "tenant": _public_tenant(tenant),
        "permissions": [p for p in ALL_PERMISSIONS if has_permission(role, p)],
    }


@router.post("/api/v1/auth/logout")
async def api_logout(request: Request, response: Response):
    _verify_api_origin(request)
    raw_cookie = request.cookies.get(COOKIE_NAME, "")
    session = verify_session_token(raw_cookie)
    jti = get_session_jti(session, raw_cookie)
    verify_csrf_protection(request, session_jti=jti)
    if jti:
        await revoke_session_jti(jti)
        uid = int(session["uid"]) if (session and session.get("uid") is not None) else None
        tid = str(session.get("tid") or "") if session else ""
        await revoke_user_session(jti, user_id=uid, tenant_id=tid)
        await inbox_hub.publish_session_revoked(tid, jti=jti)
    clear_auth_cookies(response)
    return {"ok": True}


@router.post("/api/v1/auth/logout-all")
async def api_logout_all(
    request: Request,
    response: Response,
    tenant: dict[str, Any] = Depends(require_api_user),
):
    _verify_api_origin(request)
    jti = tenant.get("session_jti") or ""
    verify_csrf_protection(request, session_jti=jti)
    if jti:
        await revoke_session_jti(jti)
    await bump_user_session_version(int(tenant["user_id"]))
    await inbox_hub.publish_session_revoked(
        tenant["tenant_id"], jti=jti, user_id=int(tenant["user_id"])
    )
    clear_auth_cookies(response)
    return {"ok": True}


# --- Inbox Omnicanal & WebSocket en Tiempo Real ---
@router.get("/api/v1/inbox")
async def api_inbox(
    response: Response,
    tenant: dict[str, Any] = Depends(require_api_permission("inbox.operate")),
):
    response.headers["Cache-Control"] = "no-store, no-cache, must-revalidate, max-age=0"
    response.headers["Pragma"] = "no-cache"
    response.headers["X-Accel-Buffering"] = "no"
    tid = tenant["tenant_id"]
    conversations, leads = await fetch_dashboard_data(tid)
    agents = await list_tenant_agents(tid)
    safe_agents = [
        {
            "id": a.get("id"),
            "agent_name": a.get("agent_name"),
            "channel": a.get("channel"),
            "is_active": bool(a.get("is_active")),
            "is_configured": is_channel_configured(a, tenant),
        }
        for a in agents
    ]
    return jsonable_encoder(
        {
            "stats": {
                "conversations": len(conversations),
                "escalated": sum(1 for c in conversations if c.get("ai_paused")),
                "leads": len(leads),
                "active_agents": sum(1 for a in safe_agents if a["is_configured"]),
            },
            "conversations": conversations,
            "leads": leads,
            "agents": safe_agents,
        }
    )


@router.post("/api/v1/inbox/reply")
async def api_inbox_reply(
    request: Request,
    payload: InboxReplyPayload,
    tenant: dict[str, Any] = Depends(require_api_permission("inbox.operate")),
):
    _verify_api_origin(request)
    if not has_active_subscription(tenant):
        raise HTTPException(
            status_code=402,
            detail="Activa un plan en Pagos y Suscripción (/billing) para responder mensajes en vivo.",
        )
    tid = tenant["tenant_id"]
    ch = payload.channel.strip()[:30]
    phone = payload.user_phone.strip()[:60]
    text = payload.reply_text.strip()[:MAX_MESSAGE_CHARS]
    if not text:
        raise HTTPException(status_code=400, detail="El mensaje no puede estar vacío.")

    sender_label = f"Asesor: {tenant['user_name']}"
    await save_message(tid, ch, phone, "Usuario", sender_label, text, "human_reply")
    await set_ai_paused(tid, ch, phone, True)
    await send_outbound_message(tid, ch, phone, text)
    await inbox_hub.publish(
        tid,
        "inbox.message",
        {
            "channel": ch,
            "user_phone": phone,
            "sender": sender_label,
            "content": text,
            "ai_paused": True,
        },
    )
    return {"ok": True}


@router.post("/api/v1/inbox/resume")
async def api_inbox_resume(
    request: Request,
    payload: InboxResumePayload,
    tenant: dict[str, Any] = Depends(require_api_permission("inbox.operate")),
):
    _verify_api_origin(request)
    if not has_active_subscription(tenant):
        raise HTTPException(
            status_code=402,
            detail="Activa un plan en Pagos y Suscripción (/billing) para reactivar la IA.",
        )
    tid = tenant["tenant_id"]
    ch = payload.channel.strip()[:30]
    phone = payload.user_phone.strip()[:60]
    await set_ai_paused(tid, ch, phone, False)
    sys_msg = f"Control devuelto al asistente por {tenant['user_name']}."
    await save_message(tid, ch, phone, "Usuario", "Sistema", sys_msg, "system")
    await inbox_hub.publish(
        tid,
        "inbox.ai_status",
        {"channel": ch, "user_phone": phone, "ai_paused": False, "content": sys_msg},
    )
    return {"ok": True}


@router.post("/api/v1/inbox/takeover")
async def api_inbox_takeover(
    request: Request,
    payload: InboxResumePayload,
    tenant: dict[str, Any] = Depends(require_api_permission("inbox.operate")),
):
    _verify_api_origin(request)
    tid = tenant["tenant_id"]
    ch = payload.channel.strip()[:30]
    phone = payload.user_phone.strip()[:60]
    await set_ai_paused(tid, ch, phone, True)
    sys_msg = f"Control humano tomado por {tenant['user_name']}."
    await save_message(tid, ch, phone, "Usuario", "Sistema", sys_msg, "system")
    await inbox_hub.publish(
        tid,
        "inbox.ai_status",
        {"channel": ch, "user_phone": phone, "ai_paused": True, "content": sys_msg},
    )
    return {"ok": True}


def _compute_crm_stats(leads: list[dict[str, Any]]) -> dict[str, Any]:
    counts = {st: 0 for st in LEAD_STATUSES}
    for item in leads:
        st = item.get("status") or "Nuevo"
        if st in counts:
            counts[st] += 1
        else:
            counts["Nuevo"] += 1
    total = len(leads)
    won = counts["Ganado"]
    conv_rate = round((won / total) * 100.0, 1) if total > 0 else 0.0
    return {
        "total": total,
        "nuevo": counts["Nuevo"],
        "calificado": counts["Calificado"],
        "en_seguimiento": counts["En Seguimiento"],
        "propuesta_enviada": counts["Propuesta Enviada"],
        "ganado": won,
        "perdido": counts["Perdido"],
        "conversion_rate": conv_rate,
    }


def _build_leads_csv(leads: list[dict[str, Any]]) -> bytes:
    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow(
        [
            "ID",
            "Nombre",
            "Telefono_Contacto",
            "Canal",
            "Servicio_Interes",
            "Resumen",
            "Estado",
            "Atencion_Actual",
            "Responsable_Actual",
            "Asesor_Asignado",
            "Embudo_Activo",
            "UTM_Source",
            "UTM_Campaign",
            "GCLID",
            "Notas",
            "Fecha_Creacion",
        ]
    )
    for l in leads:
        funnel = l.get("funnel")
        funnel_txt = (
            f"{funnel.get('funnel_name', '')} ({funnel.get('status', '')} · Paso {funnel.get('current_step', 1)})"
            if funnel
            else ""
        )
        writer.writerow(
            [
                _safe_csv_cell(l.get("id")),
                _safe_csv_cell(l.get("client_name")),
                _safe_csv_cell(l.get("user_phone")),
                _safe_csv_cell(l.get("channel")),
                _safe_csv_cell(l.get("service_needed")),
                _safe_csv_cell(l.get("project_goal")),
                _safe_csv_cell(l.get("status")),
                _safe_csv_cell(l.get("handler_badge")),
                _safe_csv_cell(l.get("handler_name")),
                _safe_csv_cell(l.get("assigned_user_name")),
                _safe_csv_cell(funnel_txt),
                _safe_csv_cell(l.get("utm_source")),
                _safe_csv_cell(l.get("utm_campaign")),
                _safe_csv_cell(l.get("gclid")),
                _safe_csv_cell(l.get("notes")),
                _safe_csv_cell(l.get("created_at")),
            ]
        )
    return ("\ufeff" + buf.getvalue()).encode("utf-8")


@router.get("/api/v1/leads")
async def api_list_leads(
    response: Response,
    q: str = Query(""),
    channel: str = Query(""),
    status: str = Query(""),
    handler_mode: str = Query(""),
    assigned: str = Query(""),
    tenant: dict[str, Any] = Depends(require_api_permission("inbox.operate")),
):
    response.headers["Cache-Control"] = "no-store, no-cache, must-revalidate, max-age=0"
    response.headers["Pragma"] = "no-cache"
    response.headers["X-Accel-Buffering"] = "no"
    tid = tenant["tenant_id"]
    all_leads = await list_crm_leads(tid)
    has_filters = any(
        val and val.strip().lower() != "all"
        for val in (q, channel, status, handler_mode, assigned)
    )
    filtered = (
        await list_crm_leads(tid, q=q, channel=channel, status=status, handler_mode=handler_mode, assigned=assigned)
        if has_filters
        else all_leads
    )
    team = [
        {
            "id": m["id"],
            "full_name": m.get("full_name") or m["email"].split("@")[0].title(),
            "email": m["email"],
            "role": normalize_role(m.get("role")),
        }
        for m in await list_tenant_users(tid)
        if m.get("is_active", True)
    ]
    return jsonable_encoder(
        {
            "stats": _compute_crm_stats(all_leads),
            "filtered_count": len(filtered),
            "items": filtered,
            "team": team,
            "statuses": list(LEAD_STATUSES),
            "can_export_csv": has_permission(tenant["user_role"], "reports.export_csv"),
        }
    )


@router.post("/api/v1/leads", status_code=201)
async def api_create_lead(
    request: Request,
    payload: LeadCreatePayload,
    tenant: dict[str, Any] = Depends(require_api_permission("inbox.operate")),
):
    _verify_api_origin(request)
    tid = tenant["tenant_id"]
    if not payload.client_name.strip() or not payload.user_phone.strip() or not payload.service_needed.strip():
        raise HTTPException(status_code=400, detail="Nombre, teléfono y servicio son obligatorios.")
    if payload.status.strip() not in LEAD_STATUSES:
        raise HTTPException(status_code=400, detail="Estado de lead inválido.")
    created = await create_manual_lead(
        tenant_id=tid,
        client_name=payload.client_name,
        user_phone=payload.user_phone,
        channel=payload.channel,
        service_needed=payload.service_needed,
        project_goal=payload.project_goal,
        status=payload.status,
        notes=payload.notes,
        assigned_user_id=payload.assigned_user_id,
    )
    await log_audit_event(
        tid,
        "crm.lead_created",
        "user",
        str(tenant["user_id"]),
        tenant["user_email"],
        "lead",
        str(created.get("id", "")),
        get_client_ip(request),
        after_data={
            "client_name": created.get("client_name"),
            "status": created.get("status"),
            "channel": created.get("channel"),
        },
    )
    await inbox_hub.publish(
        tid,
        "inbox.lead_updated",
        {
            "lead_id": created.get("id"),
            "status": created.get("status"),
            "user_phone": created.get("user_phone"),
        },
    )
    return jsonable_encoder({"ok": True, "lead": created})


@router.get("/api/v1/leads/export.csv")
async def api_export_leads_csv(
    request: Request,
    q: str = Query(""),
    channel: str = Query(""),
    status: str = Query(""),
    handler_mode: str = Query(""),
    assigned: str = Query(""),
    tenant: dict[str, Any] = Depends(require_api_permission("reports.export_csv")),
):
    tid = tenant["tenant_id"]
    rows = await list_crm_leads(
        tid, q=q, channel=channel, status=status, handler_mode=handler_mode, assigned=assigned, limit=2000
    )
    csv_bytes = _build_leads_csv(rows)
    await log_audit_event(
        tid,
        "crm.leads_csv_exported",
        "user",
        str(tenant["user_id"]),
        tenant["user_email"],
        "lead",
        tid,
        get_client_ip(request),
        after_data={"rows": len(rows), "status": status, "channel": channel},
    )
    safe_tid = re.sub(r"[^a-zA-Z0-9_-]", "", tid)[:40] or "empresa"
    filename = f"crm_leads_{safe_tid}.csv"
    return Response(
        content=csv_bytes,
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


@router.get("/api/v1/leads/{lead_id}")
async def api_lead_detail(
    lead_id: int,
    response: Response,
    tenant: dict[str, Any] = Depends(require_api_permission("inbox.operate")),
):
    response.headers["Cache-Control"] = "no-store, no-cache, must-revalidate, max-age=0"
    tid = tenant["tenant_id"]
    lead = await get_lead_detail(tid, lead_id)
    if not lead:
        raise HTTPException(status_code=404, detail="Lead no encontrado.")
    team = [
        {
            "id": m["id"],
            "full_name": m.get("full_name") or m["email"].split("@")[0].title(),
            "email": m["email"],
            "role": normalize_role(m.get("role")),
        }
        for m in await list_tenant_users(tid)
        if m.get("is_active", True)
    ]
    return jsonable_encoder({"lead": lead, "team": team, "statuses": list(LEAD_STATUSES)})


@router.patch("/api/v1/leads/{lead_id}")
async def api_update_lead(
    lead_id: int,
    request: Request,
    payload: LeadUpdatePayload,
    tenant: dict[str, Any] = Depends(require_api_permission("inbox.operate")),
):
    _verify_api_origin(request)
    tid = tenant["tenant_id"]
    if payload.status.strip() not in LEAD_STATUSES:
        raise HTTPException(status_code=400, detail="Estado de lead inválido.")
    update_notes = "notes" in payload.model_fields_set and payload.notes is not None
    update_assignee = "assigned_user_id" in payload.model_fields_set
    updated = await update_lead_crm(
        tid,
        lead_id,
        payload.status,
        payload.notes if update_notes else None,
        payload.assigned_user_id if update_assignee else None,
        update_assignee=update_assignee,
    )
    if not updated:
        raise HTTPException(status_code=404, detail="Lead no encontrado.")
    await log_audit_event(
        tid,
        "crm.lead_updated",
        "user",
        str(tenant["user_id"]),
        tenant["user_email"],
        "lead",
        str(lead_id),
        get_client_ip(request),
        after_data={
            "status": updated["status"],
            "assigned_user_id": updated.get("assigned_user_id"),
            "has_notes": bool(updated.get("notes")),
        },
    )
    await inbox_hub.publish(
        tid,
        "inbox.lead_updated",
        {"lead_id": lead_id, "status": updated["status"], "user_phone": updated["user_phone"]},
    )
    return jsonable_encoder({"ok": True, "lead": updated})


@router.websocket("/ws/inbox")
async def ws_inbox(websocket: WebSocket):
    origin = websocket.headers.get("origin") or ""
    host = websocket.headers.get("host") or ""
    forwarded_host = websocket.headers.get("x-forwarded-host") or ""
    if not is_allowed_origin(origin, host, APP_BASE_URL, IS_PRODUCTION, forwarded_host):
        await websocket.close(code=1008)
        return

    raw_cookie = websocket.cookies.get(COOKIE_NAME, "")
    tenant = await _load_session_tenant(raw_cookie)
    if not tenant:
        await websocket.close(code=4401)
        return
    if not tenant.get("onboarding_completed", False) or not has_permission(
        tenant.get("user_role"), "inbox.operate"
    ):
        await websocket.close(code=1008)
        return

    tid = tenant["tenant_id"]
    uid = int(tenant["user_id"])
    jti = tenant.get("session_jti") or ""
    await inbox_hub.connect(tid, websocket, user_id=uid, jti=jti)
    try:
        await websocket.send_json({"type": "connected", "tenant_id": tid})
        while True:
            try:
                msg = await asyncio.wait_for(websocket.receive_text(), timeout=25.0)
                if msg == "ping":
                    still_valid = await _load_session_tenant(raw_cookie)
                    if not still_valid:
                        await websocket.close(code=4401, reason="session_revoked")
                        break
                    await websocket.send_json({"type": "pong"})
            except asyncio.TimeoutError:
                still_valid = await _load_session_tenant(raw_cookie)
                if not still_valid:
                    await websocket.close(code=4401, reason="session_revoked")
                    break
                # Keepalive frecuente para evitar cierres por inactividad (~100s) en Cloudflare Tunnel
                await websocket.send_json({"type": "ping"})
    except WebSocketDisconnect:
        inbox_hub.disconnect(tid, websocket)
    except Exception:
        inbox_hub.disconnect(tid, websocket)


# --- Módulos operativos JSON ---
@router.get("/api/v1/orders")
async def api_orders(
    date_from: str = Query(""),
    date_to: str = Query(""),
    payment_status: str = Query(""),
    order_status: str = Query(""),
    channel: str = Query(""),
    sort_by: str = Query("date_desc"),
    tenant: dict[str, Any] = Depends(require_api_permission("orders.view")),
):
    rows = await query_sales_and_payments(
        tenant["tenant_id"], date_from, date_to, payment_status, order_status, channel, sort_by
    )
    paid_cents = sum(int(r.get("total_cents") or 0) for r in rows if r.get("payment_status") == "paid")
    return jsonable_encoder(
        {
            "summary": {
                "count": len(rows),
                "total_paid_cents": paid_cents,
                "unpaid_count": sum(1 for r in rows if r.get("payment_status") in {"unpaid", "pending"}),
                "shipped_count": sum(
                    1 for r in rows if r.get("shipping_status") in {"in_transit", "out_for_delivery", "delivered"}
                ),
            },
            "items": rows,
            "can_export_csv": has_permission(tenant["user_role"], "reports.export_csv"),
        }
    )


@router.get("/api/v1/inventory")
async def api_inventory(tenant: dict[str, Any] = Depends(require_api_permission("orders.view"))):
    tid = tenant["tenant_id"]
    role = tenant["user_role"]
    can_manage = has_permission(role, "inventory.manage")
    can_approve = has_permission(role, "inventory.count_approve")

    products = await list_products(tid)
    movements = await list_movements(tid) if can_manage else []
    counts = sanitize_stock_counts(await list_stock_counts(tid), can_approve)

    return jsonable_encoder(
        {
            "default_currency": normalize_currency(tenant.get("default_currency")),
            "can_manage": can_manage,
            "can_approve": can_approve,
            "products": products,
            "movements": movements,
            "counts": counts,
        }
    )


@router.get("/api/v1/team")
async def api_team(tenant: dict[str, Any] = Depends(require_api_permission("team.manage_agents"))):
    tid = tenant["tenant_id"]
    members = [
        {
            "id": m.get("id"),
            "email": m.get("email"),
            "full_name": m.get("full_name") or "",
            "role": normalize_role(m.get("role")),
            "is_active": bool(m.get("is_active")),
            "auth_provider": m.get("auth_provider", "local"),
            "avatar_url": m.get("avatar_url", ""),
            "joined_at": m.get("joined_at", ""),
        }
        for m in await list_tenant_users(tid)
    ]
    invites = [
        {
            "id": i.get("id"),
            "email": i.get("email"),
            "full_name": i.get("full_name", ""),
            "role": normalize_role(i.get("role")),
            "expires_label": i.get("expires_label", ""),
        }
        for i in await list_pending_invites(tid)
    ]
    return jsonable_encoder(
        {
            "members": members,
            "pending_invites": invites,
            "assignable_roles": [
                {"value": r, "label": lbl} for r, lbl in assignable_roles_for(tenant["user_role"])
            ],
        }
    )


@router.get("/api/v1/agents")
async def api_agents(tenant: dict[str, Any] = Depends(require_api_permission("agents.manage"))):
    curr = normalize_currency(tenant.get("billing_currency") or tenant.get("default_currency"))
    plan_spec = get_plan_spec(tenant.get("plan_tier"), curr)
    items = [
        {
            "id": a.get("id"),
            "agent_name": a.get("agent_name"),
            "channel": a.get("channel"),
            "channel_account_id": a.get("channel_account_id", ""),
            "waba_id": a.get("waba_id", ""),
            "is_active": bool(a.get("is_active")),
            "has_token": bool(a.get("access_token")),
            "system_instructions": a.get("system_instructions", ""),
        }
        for a in await list_tenant_agents(tenant["tenant_id"])
    ]
    return {"items": items, "max_agents": int(plan_spec.get("max_agents", 2))}


@router.put("/api/v1/agents/{agent_id}")
async def api_update_agent(
    agent_id: int,
    request: Request,
    payload: AgentUpdatePayload,
    tenant: dict[str, Any] = Depends(require_api_permission("agents.manage")),
):
    _verify_api_origin(request)
    if not has_active_subscription(tenant):
        raise HTTPException(
            status_code=402,
            detail="Activa un plan en Pagos y Suscripción (/billing) para conectar o editar canales en vivo.",
        )
    if not payload.agent_name.strip() or not payload.system_instructions.strip():
        raise HTTPException(
            status_code=400, detail="El nombre y las instrucciones comerciales son obligatorios."
        )
    try:
        if "waba_id" in payload.model_fields_set and payload.waba_id is not None:
            updated = await update_agent(
                tenant["tenant_id"],
                agent_id,
                payload.agent_name,
                payload.channel_account_id,
                payload.system_instructions,
                payload.access_token,
                waba_id=payload.waba_id,
            )
        else:
            updated = await update_agent(
                tenant["tenant_id"],
                agent_id,
                payload.agent_name,
                payload.channel_account_id,
                payload.system_instructions,
                payload.access_token,
            )
    except asyncpg.UniqueViolationError:
        raise HTTPException(
            status_code=409,
            detail="Ese Phone Number ID o cuenta ya está asignado a otro agente.",
        )
    if not updated:
        raise HTTPException(status_code=404, detail="Agente no encontrado.")
    await log_audit_event(
        tenant["tenant_id"],
        "agents.updated",
        "user",
        str(tenant["user_id"]),
        tenant["user_email"],
        "agent",
        str(agent_id),
        get_client_ip(request),
        after_data={
            "agent_name": payload.agent_name.strip()[:80],
            "channel_account_id": payload.channel_account_id.strip()[:60],
            "token_updated": bool(payload.access_token.strip()),
        },
    )
    return {"ok": True}


@router.get("/api/v1/funnels")
async def api_funnels(tenant: dict[str, Any] = Depends(require_api_permission("funnels.manage"))):
    tid = tenant["tenant_id"]
    return jsonable_encoder(
        {
            "funnels": await list_funnels(tid),
            "runs": await list_recent_funnel_runs(tid),
        }
    )


@router.get("/api/v1/knowledge")
async def api_knowledge(tenant: dict[str, Any] = Depends(require_api_user)):
    return jsonable_encoder(
        {
            "can_edit": has_permission(tenant["user_role"], "knowledge.edit"),
            "items": await get_knowledge_docs(tenant["tenant_id"]),
        }
    )


async def _handle_api_knowledge_update(
    doc_id: int,
    request: Request,
    payload: KnowledgeUpdatePayload,
    tenant: dict[str, Any],
) -> dict[str, Any]:
    _verify_api_origin(request)
    clean_title = payload.title.strip()[:120]
    clean_content = payload.content.strip()[:4000]
    if not clean_title or not clean_content:
        raise HTTPException(
            status_code=400, detail="El título y el contenido son obligatorios."
        )
    updated = await update_knowledge_doc(
        tenant["tenant_id"], doc_id, clean_title, clean_content
    )
    if not updated:
        raise HTTPException(status_code=404, detail="Documento no encontrado.")
    await log_audit_event(
        tenant["tenant_id"],
        "knowledge.updated",
        "user",
        str(tenant["user_id"]),
        tenant["user_email"],
        "knowledge_doc",
        str(doc_id),
        get_client_ip(request),
        after_data={"title": updated["title"], "content_len": len(updated["content"])},
    )
    return {"ok": True, "item": updated}


@router.put("/api/v1/knowledge/{doc_id}")
async def api_knowledge_put(
    doc_id: int,
    request: Request,
    payload: KnowledgeUpdatePayload,
    tenant: dict[str, Any] = Depends(require_api_permission("knowledge.edit")),
):
    return await _handle_api_knowledge_update(doc_id, request, payload, tenant)


@router.patch("/api/v1/knowledge/{doc_id}")
async def api_knowledge_patch(
    doc_id: int,
    request: Request,
    payload: KnowledgeUpdatePayload,
    tenant: dict[str, Any] = Depends(require_api_permission("knowledge.edit")),
):
    return await _handle_api_knowledge_update(doc_id, request, payload, tenant)


@router.get("/api/v1/ads/summary")
async def api_ads_summary(
    date_preset: str = Query("yesterday"),
    tenant: dict[str, Any] = Depends(require_api_permission("agents.manage")),
):
    summary = await fetch_meta_ads_summary(
        ad_account_id=tenant.get("meta_ad_account_id", ""),
        access_token=tenant.get("ads_access_token", ""),
        date_preset=date_preset.strip()[:30] or "yesterday",
    )
    return {"date_preset": date_preset, "summary": summary}


@router.get("/api/v1/billing")
async def api_billing(tenant: dict[str, Any] = Depends(require_api_permission("billing.manage"))):
    bill_curr = normalize_currency(tenant.get("billing_currency") or tenant.get("default_currency"))
    used = await get_monthly_usage_count(tenant["tenant_id"])
    quota = evaluate_ai_quota(tenant, used)
    overview = await asyncio.to_thread(get_billing_overview, tenant)
    return jsonable_encoder(
        {
            "plan": get_plan_spec(tenant.get("plan_tier"), bill_curr),
            "catalog": get_currency_catalog(bill_curr),
            "quota": quota,
            "overview": overview,
            "preferences": {
                "default_currency": normalize_currency(tenant.get("default_currency")),
                "billing_currency": bill_curr,
                "timezone": tenant.get("timezone") or "America/Mexico_City",
                "overage_mode": normalize_overage_mode(tenant.get("overage_mode")),
                "allowed_widget_origins": tenant.get("allowed_widget_origins") or "",
            },
        }
    )