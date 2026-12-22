import math
from app.config import (
    FREE_TRIAL_DAYS,
    VIP_SETUP_PRICE_EUR,
    VIP_SETUP_PRICE_MXN,
    VIP_SETUP_PRICE_USD,
    is_superadmin_email,
)

SUPPORTED_CURRENCIES = {"MXN", "EUR", "USD"}
VALID_OVERAGE_MODES = {"pay_as_you_go", "pause_ai"}
PAID_PLAN_TIERS = {"starter", "growth", "agency"}
ACTIVE_SUBSCRIPTION_STATUSES = {"active", "trialing"}
VIP_SETUP_STATUSES = {"none", "requested", "paid", "completed"}

_FREE_LABEL_ES = (
    f"Prueba gratuita ({FREE_TRIAL_DAYS} días)"
    if FREE_TRIAL_DAYS > 0
    else "Modo Exploración (Sin plan activo)"
)
_FREE_CONVS = 250 if FREE_TRIAL_DAYS > 0 else 0
_FREE_AGENTS = 2 if FREE_TRIAL_DAYS > 0 else 0
_FREE_FUNNELS = 1 if FREE_TRIAL_DAYS > 0 else 0

_NONE_PLAN_MXN = {
    "label": _FREE_LABEL_ES,
    "monthly_price": "$0 MXN",
    "annual_price": "$0 MXN",
    "monthly_convs": _FREE_CONVS,
    "max_agents": _FREE_AGENTS,
    "max_seats": 1,
    "max_funnels": _FREE_FUNNELS,
    "desc": "Recorrido guiado del panel · Activa un plan para conectar canales en vivo y habilitar respuestas con IA",
}
_NONE_PLAN_EUR = {
    "label": _FREE_LABEL_ES,
    "monthly_price": "0 €",
    "annual_price": "0 €",
    "monthly_convs": _FREE_CONVS,
    "max_agents": _FREE_AGENTS,
    "max_seats": 1,
    "max_funnels": _FREE_FUNNELS,
    "desc": "Recorrido guiado del panel · Activa un plan para conectar canales en vivo y habilitar respuestas con IA",
}
_NONE_PLAN_USD = {
    "label": _FREE_LABEL_ES,
    "monthly_price": "$0 USD",
    "annual_price": "$0 USD",
    "monthly_convs": _FREE_CONVS,
    "max_agents": _FREE_AGENTS,
    "max_seats": 1,
    "max_funnels": _FREE_FUNNELS,
    "desc": "Recorrido guiado del panel · Activa un plan para conectar canales en vivo y habilitar respuestas con IA",
}

CURRENCY_CONFIG: dict[str, dict] = {
    "MXN": {
        "symbol": "$",
        "suffix": " MXN",
        "overage_per_1k": "$290 MXN",
        "vip_setup_price": f"${VIP_SETUP_PRICE_MXN:,} MXN",
        "vip_setup_amount": VIP_SETUP_PRICE_MXN,
        "plans": {
            "none": _NONE_PLAN_MXN,
            "trial": _NONE_PLAN_MXN,
            "starter": {
                "label": "Starter",
                "monthly_price": "$1,290 MXN",
                "annual_price": "$1,090 MXN",
                "monthly_convs": 1000,
                "max_agents": 2,
                "max_seats": 3,
                "max_funnels": 2,
                "desc": "2 canales en vivo · 1,000 respuestas IA/mes · 3 usuarios · 2 embudos · Inbox CRM + Inventario + Órdenes",
            },
            "growth": {
                "label": "Growth",
                "monthly_price": "$2,990 MXN",
                "annual_price": "$2,490 MXN",
                "monthly_convs": 3000,
                "max_agents": 5,
                "max_seats": 10,
                "max_funnels": 10,
                "desc": "5 canales en vivo · 3,000 respuestas IA/mes · 10 usuarios · 10 embudos · Shopify + Email HTML + SMS + CSV Contador",
            },
            "agency": {
                "label": "Agency / Scale",
                "monthly_price": "$5,990 MXN",
                "annual_price": "$4,990 MXN",
                "monthly_convs": 8000,
                "max_agents": 99,
                "max_seats": 50,
                "max_funnels": 99,
                "desc": "Canales ilimitados · 8,000 respuestas IA/mes · 50 usuarios · Embudos ilimitados · Copiloto Meta Ads + Excedente flexible",
            },
        },
    },
    "EUR": {
        "symbol": "",
        "suffix": " €",
        "overage_per_1k": "15 €",
        "vip_setup_price": f"{VIP_SETUP_PRICE_EUR:,} €",
        "vip_setup_amount": VIP_SETUP_PRICE_EUR,
        "plans": {
            "none": _NONE_PLAN_EUR,
            "trial": _NONE_PLAN_EUR,
            "starter": {
                "label": "Starter",
                "monthly_price": "69 €",
                "annual_price": "58 €",
                "monthly_convs": 1000,
                "max_agents": 2,
                "max_seats": 3,
                "max_funnels": 2,
                "desc": "2 canales en vivo · 1.000 respuestas IA/mes · 3 usuarios · 2 embudos · Inbox CRM + Inventario + Órdenes",
            },
            "growth": {
                "label": "Growth",
                "monthly_price": "149 €",
                "annual_price": "124 €",
                "monthly_convs": 3000,
                "max_agents": 5,
                "max_seats": 10,
                "max_funnels": 10,
                "desc": "5 canales en vivo · 3.000 respuestas IA/mes · 10 usuarios · 10 embudos · Shopify + Email HTML + SMS + CSV Contador",
            },
            "agency": {
                "label": "Agency / Scale",
                "monthly_price": "329 €",
                "annual_price": "274 €",
                "monthly_convs": 8000,
                "max_agents": 99,
                "max_seats": 50,
                "max_funnels": 99,
                "desc": "Canales ilimitados · 8.000 respuestas IA/mes · 50 usuarios · Embudos ilimitados · Copiloto Meta Ads + Excedente flexible",
            },
        },
    },
    "USD": {
        "symbol": "$",
        "suffix": " USD",
        "overage_per_1k": "$15 USD",
        "vip_setup_price": f"${VIP_SETUP_PRICE_USD:,} USD",
        "vip_setup_amount": VIP_SETUP_PRICE_USD,
        "plans": {
            "none": _NONE_PLAN_USD,
            "trial": _NONE_PLAN_USD,
            "starter": {
                "label": "Starter",
                "monthly_price": "$69 USD",
                "annual_price": "$58 USD",
                "monthly_convs": 1000,
                "max_agents": 2,
                "max_seats": 3,
                "max_funnels": 2,
                "desc": "2 canales en vivo · 1,000 respuestas IA/mes · 3 usuarios · 2 embudos · Inbox CRM + Inventario + Órdenes",
            },
            "growth": {
                "label": "Growth",
                "monthly_price": "$149 USD",
                "annual_price": "$124 USD",
                "monthly_convs": 3000,
                "max_agents": 5,
                "max_seats": 10,
                "max_funnels": 10,
                "desc": "5 canales en vivo · 3,000 respuestas IA/mes · 10 usuarios · 10 embudos · Shopify + Email HTML + SMS + CSV Contador",
            },
            "agency": {
                "label": "Agency / Scale",
                "monthly_price": "$329 USD",
                "annual_price": "$274 USD",
                "monthly_convs": 8000,
                "max_agents": 99,
                "max_seats": 50,
                "max_funnels": 99,
                "desc": "Canales ilimitados · 8,000 respuestas IA/mes · 50 usuarios · Embudos ilimitados · Copiloto Meta Ads + Excedente flexible",
            },
        },
    },
}


def normalize_currency(code: str | None) -> str:
    clean = (code or "").strip().upper()
    return clean if clean in SUPPORTED_CURRENCIES else "MXN"


def normalize_overage_mode(mode: str | None) -> str:
    clean = (mode or "").strip().lower()
    return clean if clean in VALID_OVERAGE_MODES else "pay_as_you_go"


def get_currency_catalog(currency: str | None) -> dict:
    return CURRENCY_CONFIG[normalize_currency(currency)]


def get_plan_spec(plan_tier: str | None, currency: str | None = "MXN") -> dict:
    cat = get_currency_catalog(currency)
    key = (plan_tier or "none").strip().lower()
    return cat["plans"].get(key, cat["plans"]["none"])


def is_superadmin_tenant(tenant: dict | None) -> bool:
    if not tenant:
        return False
    if bool(tenant.get("is_superadmin")) or bool(tenant.get("is_superadmin_tenant")):
        return True
    if is_superadmin_email(tenant.get("user_email")):
        return True
    return False


def has_active_subscription(tenant: dict | None) -> bool:
    """Verdadera validación de paywall en backend: solo cuentas pagas activas o Superadmin."""
    if not tenant:
        return False
    if is_superadmin_tenant(tenant):
        return True
    status = (tenant.get("subscription_status") or "inactive").strip().lower()
    plan = (tenant.get("plan_tier") or "none").strip().lower()
    if status in ACTIVE_SUBSCRIPTION_STATUSES and plan in PAID_PLAN_TIERS:
        return True
    if FREE_TRIAL_DAYS > 0 and status == "trial":
        return True
    return False


def get_effective_plan_spec(tenant: dict | None) -> dict:
    if not tenant:
        return get_plan_spec("none", "MXN")
    curr = normalize_currency(tenant.get("billing_currency") or tenant.get("default_currency"))
    if is_superadmin_tenant(tenant):
        plan = (tenant.get("plan_tier") or "agency").strip().lower()
        return get_plan_spec(plan if plan in PAID_PLAN_TIERS else "agency", curr)
    if not has_active_subscription(tenant):
        return get_plan_spec("none", curr)
    return get_plan_spec(tenant.get("plan_tier"), curr)


def is_channel_configured(agent: dict, tenant: dict | None = None) -> bool:
    """Cuenta únicamente canales realmente configurados y activos (evita mostrar '2' en cuentas nuevas)."""
    if not agent or not agent.get("is_active"):
        return False
    ch = (agent.get("channel") or "").strip().lower()
    acct_id = (agent.get("channel_account_id") or "").strip()
    has_token = bool((agent.get("access_token") or "").strip() or (agent.get("encrypted_token") or "").strip())
    if ch in {"whatsapp", "instagram", "messenger"}:
        return bool(acct_id)
    if ch == "web_widget":
        return bool(has_active_subscription(tenant)) if tenant is not None else True
    if ch == "email_agent":
        if tenant is None:
            return bool(acct_id or has_token)
        return bool((tenant.get("smtp_host") or "").strip() or acct_id)
    if ch == "meta_ads_copilot":
        if tenant is None:
            return bool(acct_id or has_token)
        return bool((tenant.get("meta_ad_account_id") or "").strip() or acct_id)
    return bool(acct_id or has_token)


def evaluate_ai_quota(tenant: dict, used_count: int) -> dict:
    """Evalúa si la IA puede responder y calcula alertas y bloques de excedente (por millar)."""
    currency = normalize_currency(tenant.get("billing_currency") or tenant.get("default_currency"))
    plan_key = (tenant.get("plan_tier") or "none").strip().lower()
    superadmin = is_superadmin_tenant(tenant)
    plan_spec = get_plan_spec("agency" if (superadmin and plan_key not in PAID_PLAN_TIERS) else plan_key, currency)
    override = tenant.get("monthly_quota_override")
    limit = int(override) if (override is not None and int(override) > 0) else int(plan_spec["monthly_convs"])

    used = max(0, int(used_count))
    mode = normalize_overage_mode(tenant.get("overage_mode"))
    pct = int(round((used / max(1, limit)) * 100)) if limit > 0 else (100 if used > 0 else 0)
    overage_msgs = max(0, used - limit)
    overage_blocks = math.ceil(overage_msgs / 1000) if overage_msgs > 0 else 0

    is_unpaid = (plan_key in {"none", "trial"}) and not superadmin
    effective_mode = "pause_ai" if is_unpaid else mode
    if limit <= 0 and not superadmin:
        allow_ai = False
    else:
        allow_ai = superadmin or (used < limit) or (effective_mode == "pay_as_you_go")

    return {
        "used": used,
        "limit": limit,
        "pct": pct,
        "currency": currency,
        "overage_mode": effective_mode,
        "overage_msgs": overage_msgs,
        "overage_blocks_1k": overage_blocks,
        "overage_price_label": get_currency_catalog(currency)["overage_per_1k"],
        "allow_ai": allow_ai,
        "warn_80": limit > 0 and pct >= 80 and used < limit,
        "exceeded": (limit > 0 and used >= limit) or (limit <= 0 and not superadmin),
    }
