from datetime import datetime, timezone
import os
from urllib.parse import quote
import stripe
from fastapi import APIRouter, Header, HTTPException, Request
from fastapi.responses import RedirectResponse
from app.config import (
    APP_BASE_URL,
    FREE_TRIAL_DAYS,
    SALES_CONTACT_EMAIL,
    SALES_WHATSAPP_NUMBER,
    STRIPE_PRICE_AGENCY,
    STRIPE_PRICE_AGENCY_ANNUAL,
    STRIPE_PRICE_GROWTH,
    STRIPE_PRICE_GROWTH_ANNUAL,
    STRIPE_PRICE_STARTER,
    STRIPE_PRICE_STARTER_ANNUAL,
    STRIPE_PRICE_VIP_CHICO_MXN,
    STRIPE_PRICE_VIP_CHICO_USD,
    STRIPE_PRICE_VIP_ENTERPRISE_MXN,
    STRIPE_PRICE_VIP_ENTERPRISE_USD,
    STRIPE_PRICE_VIP_MEDIANO_MXN,
    STRIPE_PRICE_VIP_MEDIANO_USD,
    STRIPE_SECRET_KEY,
    STRIPE_WEBHOOK_SECRET,
    VIP_SETUP_CHICO_MXN,
    VIP_SETUP_CHICO_USD,
    VIP_SETUP_ENTERPRISE_MXN,
    VIP_SETUP_ENTERPRISE_USD,
    VIP_SETUP_MEDIANO_MXN,
    VIP_SETUP_MEDIANO_USD,
)
from app.core.audit import log_audit_event
from app.core.quotas import CURRENCY_CONFIG, normalize_currency
from app.database import (
    update_subscription_status_by_sub_id,
    update_tenant_subscription,
    update_tenant_vip_setup,
)

stripe.api_key = STRIPE_SECRET_KEY

PLAN_LIMITS = CURRENCY_CONFIG["MXN"]["plans"]

FALLBACK_PRICES = {
    ("starter", "monthly"): STRIPE_PRICE_STARTER,
    ("growth", "monthly"): STRIPE_PRICE_GROWTH,
    ("agency", "monthly"): STRIPE_PRICE_AGENCY,
    ("starter", "annual"): STRIPE_PRICE_STARTER_ANNUAL or STRIPE_PRICE_STARTER,
    ("growth", "annual"): STRIPE_PRICE_GROWTH_ANNUAL or STRIPE_PRICE_GROWTH,
    ("agency", "annual"): STRIPE_PRICE_AGENCY_ANNUAL or STRIPE_PRICE_AGENCY,
}

VIP_SETUP_TIERS: dict[str, dict] = {
    "chico": {
        "key": "chico",
        "level": "Nivel 1",
        "name": "Negocio Chico / Esencial",
        "badge": "Inicio rápido",
        "price_usd": VIP_SETUP_CHICO_USD,
        "price_mxn": VIP_SETUP_CHICO_MXN,
        "price_usd_label": f"${VIP_SETUP_CHICO_USD:,} USD",
        "price_mxn_label": f"~${VIP_SETUP_CHICO_MXN:,} MXN",
        "summary": "Configuración inicial sencilla y lista para empezar a atender y calificar leads en WhatsApp.",
        "features": [
            "Conexión oficial de WhatsApp Business Cloud API lista para operar",
            "Bots básicos de atención y calificación automática de prospectos",
            "Carga inicial de tu base de conocimiento (servicios, precios y políticas)",
            "Flujo esencial de atención 24/7 + escalamiento a humano en un toque",
        ],
    },
    "mediano": {
        "key": "mediano",
        "level": "Nivel 2",
        "name": "Negocio Mediano / Crecimiento",
        "badge": "Más elegido",
        "price_usd": VIP_SETUP_MEDIANO_USD,
        "price_mxn": VIP_SETUP_MEDIANO_MXN,
        "price_usd_label": f"${VIP_SETUP_MEDIANO_USD:,} USD",
        "price_mxn_label": f"~${VIP_SETUP_MEDIANO_MXN:,} MXN",
        "summary": "Automatización comercial ampliada con múltiples asistentes, CRM y embudos de venta para equipos activos.",
        "features": [
            "Múltiples bots/asistentes especializados (ventas, soporte y seguimiento)",
            "CRM visual y embudos comerciales automatizados (WhatsApp + Email)",
            "Reglas avanzadas de escalamiento a asesores y asignación de leads",
            "Capacitación ejecutiva en vivo para todo tu equipo comercial",
        ],
    },
    "enterprise": {
        "key": "enterprise",
        "level": "Nivel 3",
        "name": "Negocio Grande / Enterprise Todo Incluido",
        "badge": "Llave en mano total",
        "price_usd": VIP_SETUP_ENTERPRISE_USD,
        "price_mxn": VIP_SETUP_ENTERPRISE_MXN,
        "price_usd_label": f"~${VIP_SETUP_ENTERPRISE_USD:,} USD",
        "price_mxn_label": f"${VIP_SETUP_ENTERPRISE_MXN:,} MXN",
        "summary": "Implementación llave en mano total de todo el ecosistema Growth OS con acompañamiento prioritario.",
        "features": [
            "Arquitectura multi-agente avanzada y automatización omnicanal completa",
            "Catálogo, inventario, reservas de stock, órdenes y reportes contables",
            "Embudos comerciales avanzados a medida + atribución Meta Ads y Google Ads",
            "Acompañamiento prioritario de especialistas y puesta en marcha garantizada",
        ],
    },
}

_VIP_PRICE_IDS = {
    ("chico", "USD"): STRIPE_PRICE_VIP_CHICO_USD,
    ("chico", "MXN"): STRIPE_PRICE_VIP_CHICO_MXN,
    ("mediano", "USD"): STRIPE_PRICE_VIP_MEDIANO_USD,
    ("mediano", "MXN"): STRIPE_PRICE_VIP_MEDIANO_MXN,
    ("enterprise", "USD"): STRIPE_PRICE_VIP_ENTERPRISE_USD,
    ("enterprise", "MXN"): STRIPE_PRICE_VIP_ENTERPRISE_MXN,
}

router = APIRouter()


def normalize_vip_tier(tier: str | None) -> str:
    clean = (tier or "chico").strip().lower()
    return clean if clean in VIP_SETUP_TIERS else "chico"


def is_stripe_checkout_ready() -> bool:
    return bool(STRIPE_SECRET_KEY)


def resolve_stripe_price_id(plan_key: str, billing: str, currency: str) -> str:
    curr = normalize_currency(currency)
    p = plan_key.strip().upper()
    ann = "_ANNUAL" if billing == "annual" else ""
    env_specific = os.getenv(f"STRIPE_PRICE_{p}{ann}_{curr}", "").strip()
    if env_specific:
        return env_specific
    return FALLBACK_PRICES.get((plan_key.strip().lower(), billing), "")


def resolve_vip_setup_price_id(tier: str = "chico", currency: str = "USD") -> str:
    clean_tier = normalize_vip_tier(tier)
    curr = "MXN" if (currency or "").strip().upper() == "MXN" else "USD"
    env_val = os.getenv(f"STRIPE_PRICE_VIP_{clean_tier.upper()}_{curr}", "").strip()
    if env_val:
        return env_val
    return _VIP_PRICE_IDS.get((clean_tier, curr), "")


def build_sales_whatsapp_url(
    tenant: dict | None = None,
    subject: str = "Algorithm Growth OS",
    wa_number: str | None = None,
) -> str:
    company = ((tenant or {}).get("company_name") or "").strip()
    email = ((tenant or {}).get("user_email") or "").strip()
    if company or email:
        who = f"soy de {company}" + (f" ({email})" if email else "")
        msg = f"Hola equipo de Algorithm Soluciones, {who}. Me interesa: {subject}. ¿Podemos agendar?"
    else:
        msg = f"Hola equipo de Algorithm Soluciones, me interesa información sobre {subject}."
    custom_digits = "".join(ch for ch in (wa_number or "") if ch.isdigit())
    wa_num = custom_digits or SALES_WHATSAPP_NUMBER or "525568910731"
    return f"https://wa.me/{wa_num}?text={quote(msg)}"


def create_checkout_redirect(
    tenant: dict, plan_key: str, billing: str = "monthly", currency: str | None = None
) -> RedirectResponse:
    clean_plan = plan_key.strip().lower()
    if clean_plan not in {"starter", "growth", "agency"}:
        return RedirectResponse(url="/billing?error=Plan+seleccionado+inválido", status_code=303)
    clean_bill = "annual" if billing.strip().lower() == "annual" else "monthly"
    clean_curr = normalize_currency(currency or tenant.get("billing_currency"))
    price_id = resolve_stripe_price_id(clean_plan, clean_bill, clean_curr)

    if not STRIPE_SECRET_KEY or not price_id:
        return RedirectResponse(
            url=(
                f"/billing?assisted=1&req_plan={quote(clean_plan)}"
                f"&req_billing={quote(clean_bill)}&req_curr={quote(clean_curr)}"
            ),
            status_code=303,
        )

    sub_data: dict = {
        "metadata": {
            "tenant_id": tenant["tenant_id"],
            "plan_tier": clean_plan,
            "billing_currency": clean_curr,
            "checkout_kind": "subscription",
        }
    }
    if FREE_TRIAL_DAYS > 0 and clean_plan == "growth" and not tenant.get("stripe_customer_id"):
        sub_data["trial_period_days"] = FREE_TRIAL_DAYS

    kwargs: dict = {
        "mode": "subscription",
        "line_items": [{"price": price_id, "quantity": 1}],
        "client_reference_id": tenant["tenant_id"],
        "metadata": {
            "tenant_id": tenant["tenant_id"],
            "plan_tier": clean_plan,
            "billing_currency": clean_curr,
            "checkout_kind": "subscription",
        },
        "subscription_data": sub_data,
        "allow_promotion_codes": True,
        "success_url": f"{APP_BASE_URL}/billing?saved=Suscripción+{clean_plan}+activada+correctamente",
        "cancel_url": f"{APP_BASE_URL}/billing?saved=Checkout+cancelado",
    }
    if tenant.get("stripe_customer_id"):
        kwargs["customer"] = tenant["stripe_customer_id"]
    else:
        kwargs["customer_email"] = tenant["user_email"]

    try:
        stripe.api_key = STRIPE_SECRET_KEY
        session = stripe.checkout.Session.create(**kwargs)
        return RedirectResponse(url=session.url, status_code=303)
    except Exception:
        return RedirectResponse(
            url=(
                f"/billing?assisted=1&req_plan={quote(clean_plan)}"
                f"&req_billing={quote(clean_bill)}&req_curr={quote(clean_curr)}"
            ),
            status_code=303,
        )


def create_vip_setup_checkout_redirect(
    tenant: dict, tier: str = "chico", currency: str = "USD"
) -> RedirectResponse:
    clean_tier = normalize_vip_tier(tier)
    clean_curr = "MXN" if (currency or "").strip().upper() == "MXN" else "USD"
    price_id = resolve_vip_setup_price_id(clean_tier, clean_curr)

    if not STRIPE_SECRET_KEY or not price_id:
        return RedirectResponse(
            url=f"/billing?assisted=1&req_plan=vip_{quote(clean_tier)}&req_curr={quote(clean_curr)}",
            status_code=303,
        )

    kwargs: dict = {
        "mode": "payment",
        "line_items": [{"price": price_id, "quantity": 1}],
        "client_reference_id": tenant["tenant_id"],
        "metadata": {
            "tenant_id": tenant["tenant_id"],
            "checkout_kind": "vip_setup",
            "vip_setup_tier": clean_tier,
            "billing_currency": clean_curr,
        },
        "allow_promotion_codes": True,
        "success_url": f"{APP_BASE_URL}/billing?saved=Configuración+Inicial+{quote(VIP_SETUP_TIERS[clean_tier]['name'])}+pagada.+Un+especialista+te+contactará+en+menos+de+24h",
        "cancel_url": f"{APP_BASE_URL}/billing?saved=Pago+de+configuración+inicial+cancelado",
    }
    if tenant.get("stripe_customer_id"):
        kwargs["customer"] = tenant["stripe_customer_id"]
    else:
        kwargs["customer_email"] = tenant["user_email"]

    try:
        stripe.api_key = STRIPE_SECRET_KEY
        session = stripe.checkout.Session.create(**kwargs)
        return RedirectResponse(url=session.url, status_code=303)
    except Exception:
        return RedirectResponse(
            url=f"/billing?assisted=1&req_plan=vip_{quote(clean_tier)}&req_curr={quote(clean_curr)}",
            status_code=303,
        )


def create_customer_portal_redirect(tenant: dict) -> RedirectResponse:
    customer_id = (tenant.get("stripe_customer_id") or "").strip()
    if not STRIPE_SECRET_KEY or not customer_id:
        return RedirectResponse(
            url="/billing?saved=Activa+un+plan+con+tarjeta+primero+para+gestionar+tus+métodos+de+pago+y+facturas",
            status_code=303,
        )
    try:
        stripe.api_key = STRIPE_SECRET_KEY
        portal = stripe.billing_portal.Session.create(
            customer=customer_id,
            return_url=f"{APP_BASE_URL}/billing",
        )
        return RedirectResponse(url=portal.url, status_code=303)
    except Exception:
        return RedirectResponse(
            url="/billing?error=No+se+pudo+abrir+el+portal+de+facturación.+Intenta+nuevamente",
            status_code=303,
        )


def get_billing_overview(tenant: dict) -> dict:
    info = {
        "configured": bool(STRIPE_SECRET_KEY),
        "has_customer": False,
        "cards": [],
        "invoices": [],
        "next_billing_date": "",
        "cancel_at_period_end": False,
        "error": "",
    }
    customer_id = (tenant.get("stripe_customer_id") or "").strip()
    sub_id = (tenant.get("stripe_subscription_id") or "").strip()
    if not STRIPE_SECRET_KEY or not customer_id:
        return info

    stripe.api_key = STRIPE_SECRET_KEY
    info["has_customer"] = True
    try:
        default_pm = ""
        try:
            cust = stripe.Customer.retrieve(customer_id)
            default_pm = ((cust.get("invoice_settings") or {}).get("default_payment_method")) or ""
        except Exception:
            pass

        if sub_id:
            try:
                sub = stripe.Subscription.retrieve(sub_id)
                if not default_pm:
                    default_pm = sub.get("default_payment_method") or ""
                period_end = sub.get("current_period_end")
                if period_end:
                    dt = datetime.fromtimestamp(int(period_end), tz=timezone.utc)
                    info["next_billing_date"] = dt.strftime("%d/%m/%Y")
                info["cancel_at_period_end"] = bool(sub.get("cancel_at_period_end"))
            except Exception:
                pass

        try:
            pms = stripe.PaymentMethod.list(customer=customer_id, type="card", limit=10)
            for pm in pms.get("data", []):
                card = pm.get("card") or {}
                info["cards"].append(
                    {
                        "brand": str(card.get("brand") or "card").upper(),
                        "last4": str(card.get("last4") or "0000"),
                        "exp_month": f"{int(card.get('exp_month') or 1):02d}",
                        "exp_year": str(card.get("exp_year") or ""),
                        "is_default": pm.get("id") == default_pm,
                    }
                )
        except Exception:
            pass

        try:
            invs = stripe.Invoice.list(customer=customer_id, limit=10)
            for inv in invs.get("data", []):
                ts = inv.get("created")
                dt_str = (
                    datetime.fromtimestamp(int(ts), tz=timezone.utc).strftime("%d/%m/%Y")
                    if ts
                    else ""
                )
                amount = (inv.get("amount_paid") or inv.get("amount_due") or 0) / 100.0
                curr = str(inv.get("currency") or "mxn").upper()
                info["invoices"].append(
                    {
                        "number": str(inv.get("number") or inv.get("id") or ""),
                        "date": dt_str,
                        "amount": f"{amount:.2f} {curr}",
                        "status": str(inv.get("status") or ""),
                        "pdf_url": str(inv.get("invoice_pdf") or inv.get("hosted_invoice_url") or ""),
                    }
                )
        except Exception:
            pass
    except Exception:
        info["error"] = "No se pudo consultar la información de facturación en este momento."

    return info


@router.post("/webhooks/stripe")
async def stripe_webhook(request: Request, stripe_signature: str | None = Header(None)):
    if not STRIPE_WEBHOOK_SECRET:
        raise HTTPException(status_code=503, detail="Stripe webhook secret not configured")

    payload = await request.body()
    try:
        event = stripe.Webhook.construct_event(payload, stripe_signature, STRIPE_WEBHOOK_SECRET)
    except Exception:
        raise HTTPException(status_code=400, detail="Invalid Stripe signature")

    etype = event["type"]
    obj = event["data"]["object"]
    metadata = obj.get("metadata") or {}

    if etype == "checkout.session.completed":
        tenant_id = obj.get("client_reference_id") or metadata.get("tenant_id")
        checkout_kind = (metadata.get("checkout_kind") or obj.get("mode") or "subscription").lower()
        if tenant_id and checkout_kind in {"vip_setup", "payment"}:
            vip_tier = normalize_vip_tier(metadata.get("vip_setup_tier") or "chico")
            await update_tenant_vip_setup(
                tenant_id=tenant_id,
                vip_setup_status="paid",
                vip_setup_tier=vip_tier,
                stripe_customer_id=obj.get("customer") or "",
                notes=f"Pagado vía Stripe ({VIP_SETUP_TIERS[vip_tier]['name']} · {metadata.get('billing_currency', 'USD')})",
            )
            await log_audit_event(
                tenant_id,
                "billing.vip_setup_paid",
                "stripe",
                str(obj.get("id") or ""),
                "stripe_webhook",
                "tenant",
                tenant_id,
                after_data={
                    "vip_setup_status": "paid",
                    "vip_setup_tier": vip_tier,
                    "currency": metadata.get("billing_currency", "USD"),
                },
            )
        elif tenant_id:
            plan_tier = metadata.get("plan_tier", "growth")
            await update_tenant_subscription(
                tenant_id=tenant_id,
                plan_tier=plan_tier,
                stripe_customer_id=obj.get("customer") or "",
                stripe_subscription_id=obj.get("subscription") or "",
                subscription_status="active",
            )
            await log_audit_event(
                tenant_id,
                "billing.subscription_activated",
                "stripe",
                str(obj.get("id") or ""),
                "stripe_webhook",
                "tenant",
                tenant_id,
                after_data={"plan_tier": plan_tier, "subscription_status": "active"},
            )
    elif etype == "customer.subscription.updated":
        sub_id = obj.get("id", "")
        if sub_id:
            await update_subscription_status_by_sub_id(sub_id, obj.get("status", "active"))
    elif etype == "customer.subscription.deleted":
        sub_id = obj.get("id", "")
        if sub_id:
            await update_subscription_status_by_sub_id(sub_id, "canceled")
    elif etype == "invoice.payment_failed":
        sub_id = obj.get("subscription", "")
        if sub_id:
            await update_subscription_status_by_sub_id(sub_id, "past_due")

    return {"received": True}
