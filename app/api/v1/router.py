import asyncio
from typing import Any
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
from app.billing import get_billing_overview
from app.config import APP_BASE_URL, IS_PRODUCTION
from app.core.audit import log_audit_event
from app.core.deps import COOKIE_NAME, get_client_ip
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
    normalize_currency,
    normalize_overage_mode,
)
from app.core.realtime import inbox_hub, is_allowed_origin
from app.database import (
    bump_user_session_version,
    fetch_dashboard_data,
    get_knowledge_docs,
    get_monthly_usage_count,
    get_tenant_by_id,
    get_user_by_email,
    get_user_by_id,
    list_funnels,
    list_pending_invites,
    list_recent_funnel_runs,
    list_tenant_agents,
    list_tenant_users,
    save_message,
)
from app.modules.inventory.service import (
    list_movements,
    list_products,
    list_stock_counts,
)
from app.modules.orders.exports import query_sales_and_payments
from app.processor import send_outbound_message, set_ai_paused
from app.redis_client import clear_failed_logins, is_login_blocked, record_failed_login
from app.security import create_session_token, verify_password, verify_session_token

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
    if not is_allowed_origin(origin, host, APP_BASE_URL, IS_PRODUCTION):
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
    }


def _public_tenant(tenant: dict[str, Any]) -> dict[str, Any]:
    return {
        "tenant_id": tenant.get("tenant_id"),
        "company_name": tenant.get("company_name"),
        "website": tenant.get("website", ""),
        "company_logo_url": tenant.get("company_logo_url", ""),
        "plan_tier": (tenant.get("plan_tier") or "trial").lower(),
        "subscription_status": (tenant.get("subscription_status") or "trial").lower(),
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
    session = verify_session_token(cookie_value or "")
    if not session:
        return None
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
        return None
    if not user.get("is_active", True):
        return None
    if int(session.get("sv", 1)) != int(user.get("session_version", 1)):
        return None

    tenant = await get_tenant_by_id(user["tenant_id"])
    if not tenant:
        return None

    tenant["user_id"] = user["id"]
    tenant["user_email"] = user["email"]
    tenant["user_role"] = normalize_role(user.get("role"))
    tenant["user_name"] = user.get("full_name") or user["email"].split("@")[0].title()
    tenant["user_avatar"] = user.get("avatar_url") or ""
    tenant["auth_provider"] = user.get("auth_provider") or "local"
    tenant["session_version"] = int(user.get("session_version", 1))
    return tenant


async def require_api_user(request: Request) -> dict[str, Any]:
    tenant = await _load_session_tenant(request.cookies.get(COOKIE_NAME, ""))
    if not tenant:
        raise HTTPException(status_code=401, detail="Sesión no válida o expirada.")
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
    if await is_login_blocked(client_ip) or await is_login_blocked(brute_key):
        raise HTTPException(
            status_code=429,
            detail="Demasiados intentos. Espera 15 minutos por seguridad.",
        )

    user = await get_user_by_email(clean_email)
    if not user or not verify_password(payload.password, user["password_hash"]):
        await record_failed_login(client_ip)
        await record_failed_login(brute_key)
        raise HTTPException(status_code=401, detail="Correo o contraseña incorrectos.")

    if not user.get("is_active", True):
        raise HTTPException(status_code=403, detail="Tu cuenta fue desactivada por la empresa.")

    await clear_failed_logins(client_ip)
    await clear_failed_logins(brute_key)
    token = _make_session_token(
        user["id"], user["tenant_id"], user["email"], int(user.get("session_version", 1))
    )
    response.set_cookie(
        key=COOKIE_NAME,
        value=token,
        httponly=True,
        secure=IS_PRODUCTION,
        samesite="lax",
        max_age=604_800,
    )
    tenant = await _load_session_tenant(token)
    role = normalize_role(user.get("role"))
    return {
        "user": _public_user(tenant or {}),
        "tenant": _public_tenant(tenant or {}),
        "permissions": [p for p in ALL_PERMISSIONS if has_permission(role, p)],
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
    response.delete_cookie(COOKIE_NAME)
    return {"ok": True}


@router.post("/api/v1/auth/logout-all")
async def api_logout_all(
    request: Request,
    response: Response,
    tenant: dict[str, Any] = Depends(require_api_user),
):
    _verify_api_origin(request)
    await bump_user_session_version(int(tenant["user_id"]))
    response.delete_cookie(COOKIE_NAME)
    return {"ok": True}


# --- Inbox Omnicanal & WebSocket en Tiempo Real ---
@router.get("/api/v1/inbox")
async def api_inbox(tenant: dict[str, Any] = Depends(require_api_permission("inbox.operate"))):
    tid = tenant["tenant_id"]
    conversations, leads = await fetch_dashboard_data(tid)
    agents = await list_tenant_agents(tid)
    safe_agents = [
        {
            "id": a.get("id"),
            "agent_name": a.get("agent_name"),
            "channel": a.get("channel"),
            "is_active": bool(a.get("is_active")),
        }
        for a in agents
    ]
    return jsonable_encoder(
        {
            "stats": {
                "conversations": len(conversations),
                "escalated": sum(1 for c in conversations if c.get("ai_paused")),
                "leads": len(leads),
                "active_agents": sum(1 for a in safe_agents if a["is_active"]),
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
    tid = tenant["tenant_id"]
    ch = payload.channel.strip()[:30]
    phone = payload.user_phone.strip()[:60]
    text = payload.reply_text.strip()[:MAX_MESSAGE_CHARS]
    if not text:
        raise HTTPException(status_code=400, detail="El mensaje no puede estar vacío.")

    sender_label = f"🎧 {tenant['user_name']}"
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
    tid = tenant["tenant_id"]
    ch = payload.channel.strip()[:30]
    phone = payload.user_phone.strip()[:60]
    await set_ai_paused(tid, ch, phone, False)
    sys_msg = f"Control devuelto a la IA por {tenant['user_name']}."
    await save_message(tid, ch, phone, "Usuario", "⚙️ Sistema", sys_msg, "system")
    await inbox_hub.publish(
        tid,
        "inbox.ai_status",
        {"channel": ch, "user_phone": phone, "ai_paused": False, "content": sys_msg},
    )
    return {"ok": True}


@router.websocket("/ws/inbox")
async def ws_inbox(websocket: WebSocket):
    origin = websocket.headers.get("origin") or ""
    host = websocket.headers.get("host") or ""
    if not is_allowed_origin(origin, host, APP_BASE_URL, IS_PRODUCTION):
        await websocket.close(code=1008)
        return

    tenant = await _load_session_tenant(websocket.cookies.get(COOKIE_NAME, ""))
    if not tenant or not has_permission(tenant.get("user_role"), "inbox.operate"):
        await websocket.close(code=1008)
        return

    tid = tenant["tenant_id"]
    await inbox_hub.connect(tid, websocket)
    try:
        await websocket.send_json({"type": "connected", "tenant_id": tid})
        while True:
            msg = await websocket.receive_text()
            if msg == "ping":
                await websocket.send_json({"type": "pong"})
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
            "is_active": bool(a.get("is_active")),
            "system_instructions": a.get("system_instructions", ""),
        }
        for a in await list_tenant_agents(tenant["tenant_id"])
    ]
    return {"items": items, "max_agents": int(plan_spec.get("max_agents", 2))}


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