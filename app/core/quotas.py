import math
from app.config import FREE_TRIAL_DAYS

SUPPORTED_CURRENCIES = {"MXN", "EUR", "USD"}
VALID_OVERAGE_MODES = {"pay_as_you_go", "pause_ai"}

_TRIAL_LABEL_ES = f"Prueba gratuita ({FREE_TRIAL_DAYS} días)" if FREE_TRIAL_DAYS > 0 else "Cuenta inicial (Pendiente de suscripción)"
_TRIAL_LABEL_EN = f"Free Trial ({FREE_TRIAL_DAYS} days)" if FREE_TRIAL_DAYS > 0 else "Starter Account (Pending subscription)"

CURRENCY_CONFIG: dict[str, dict] = {
    "MXN": {
        "symbol": "$",
        "suffix": " MXN",
        "overage_per_1k": "$290 MXN",
        "plans": {
            "trial": {"label": _TRIAL_LABEL_ES, "monthly_price": "$0 MXN", "annual_price": "$0 MXN", "monthly_convs": 250, "max_agents": 2},
            "starter": {"label": "Starter", "monthly_price": "$1,290 MXN", "annual_price": "$1,090 MXN", "monthly_convs": 1000, "max_agents": 2, "desc": "2 agentes · 1,000 respuestas IA/mes · Inbox CRM + Inventario + Webhooks"},
            "growth": {"label": "Growth", "monthly_price": "$2,990 MXN", "annual_price": "$2,490 MXN", "monthly_convs": 3000, "max_agents": 5, "desc": "5 agentes · 3,000 respuestas IA/mes · Shopify + Email HTML + SMS + CSV Contador"},
            "agency": {"label": "Agency / Scale", "monthly_price": "$5,990 MXN", "annual_price": "$4,990 MXN", "monthly_convs": 8000, "max_agents": 99, "desc": "Agentes ilimitados · 8,000 respuestas IA/mes · Copiloto Ads + Excedente flexible"},
        },
    },
    "EUR": {
        "symbol": "",
        "suffix": " €",
        "overage_per_1k": "15 €",
        "plans": {
            "trial": {"label": _TRIAL_LABEL_ES, "monthly_price": "0 €", "annual_price": "0 €", "monthly_convs": 250, "max_agents": 2},
            "starter": {"label": "Starter", "monthly_price": "69 €", "annual_price": "58 €", "monthly_convs": 1000, "max_agents": 2, "desc": "2 agentes · 1.000 respuestas IA/mes · Inbox CRM + Inventario + Webhooks"},
            "growth": {"label": "Growth", "monthly_price": "149 €", "annual_price": "124 €", "monthly_convs": 3000, "max_agents": 5, "desc": "5 agentes · 3.000 respuestas IA/mes · Shopify + Email HTML + SMS + CSV Contador"},
            "agency": {"label": "Agency / Scale", "monthly_price": "329 €", "annual_price": "274 €", "monthly_convs": 8000, "max_agents": 99, "desc": "Agentes ilimitados · 8.000 respuestas IA/mes · Copiloto Ads + Excedente flexible"},
        },
    },
    "USD": {
        "symbol": "$",
        "suffix": " USD",
        "overage_per_1k": "$15 USD",
        "plans": {
            "trial": {"label": _TRIAL_LABEL_EN, "monthly_price": "$0 USD", "annual_price": "$0 USD", "monthly_convs": 250, "max_agents": 2},
            "starter": {"label": "Starter", "monthly_price": "$69 USD", "annual_price": "$58 USD", "monthly_convs": 1000, "max_agents": 2, "desc": "2 agentes · 1,000 respuestas IA/mes · Inbox CRM + Inventario + Webhooks"},
            "growth": {"label": "Growth", "monthly_price": "$149 USD", "annual_price": "$124 USD", "monthly_convs": 3000, "max_agents": 5, "desc": "5 agentes · 3,000 respuestas IA/mes · Shopify + Email HTML + SMS + CSV Contador"},
            "agency": {"label": "Agency / Scale", "monthly_price": "$329 USD", "annual_price": "$274 USD", "monthly_convs": 8000, "max_agents": 99, "desc": "Agentes ilimitados · 8,000 respuestas IA/mes · Copiloto Ads + Excedente flexible"},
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
    key = (plan_tier or "trial").strip().lower()
    return cat["plans"].get(key, cat["plans"]["trial"])


def evaluate_ai_quota(tenant: dict, used_count: int) -> dict:
    """Evalúa si la IA puede responder y calcula alertas y bloques de excedente (por millar)."""
    currency = normalize_currency(tenant.get("billing_currency") or tenant.get("default_currency"))
    plan_spec = get_plan_spec(tenant.get("plan_tier"), currency)
    override = tenant.get("monthly_quota_override")
    limit = int(override) if (override is not None and int(override) > 0) else int(plan_spec["monthly_convs"])

    used = max(0, int(used_count))
    mode = normalize_overage_mode(tenant.get("overage_mode"))
    pct = int(round((used / max(1, limit)) * 100))
    overage_msgs = max(0, used - limit)
    overage_blocks = math.ceil(overage_msgs / 1000) if overage_msgs > 0 else 0

    # En prueba gratuita siempre aplicamos tope duro para evitar abuso sin tarjeta.
    is_trial = (tenant.get("plan_tier") or "trial").strip().lower() == "trial"
    effective_mode = "pause_ai" if is_trial else mode
    allow_ai = (used < limit) or (effective_mode == "pay_as_you_go")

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
        "warn_80": pct >= 80 and used < limit,
        "exceeded": used >= limit,
    }