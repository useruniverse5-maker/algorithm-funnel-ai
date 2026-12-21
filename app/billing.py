from datetime import datetime, timezone
import os
import stripe
from fastapi import APIRouter, Header, HTTPException, Request
from fastapi.responses import RedirectResponse
from app.config import (
    APP_BASE_URL,
    FREE_TRIAL_DAYS,
    STRIPE_PRICE_AGENCY,
    STRIPE_PRICE_AGENCY_ANNUAL,
    STRIPE_PRICE_GROWTH,
    STRIPE_PRICE_GROWTH_ANNUAL,
    STRIPE_PRICE_STARTER,
    STRIPE_PRICE_STARTER_ANNUAL,
    STRIPE_SECRET_KEY,
    STRIPE_WEBHOOK_SECRET,
)
from app.core.quotas import CURRENCY_CONFIG, normalize_currency
from app.database import (
    update_subscription_status_by_sub_id,
    update_tenant_subscription,
)

stripe.api_key = STRIPE_SECRET_KEY

# Compatibilidad con el resto de la app (límites base)
PLAN_LIMITS = CURRENCY_CONFIG["MXN"]["plans"]

FALLBACK_PRICES = {
    ("starter", "monthly"): STRIPE_PRICE_STARTER,
    ("growth", "monthly"): STRIPE_PRICE_GROWTH,
    ("agency", "monthly"): STRIPE_PRICE_AGENCY,
    ("starter", "annual"): STRIPE_PRICE_STARTER_ANNUAL or STRIPE_PRICE_STARTER,
    ("growth", "annual"): STRIPE_PRICE_GROWTH_ANNUAL or STRIPE_PRICE_GROWTH,
    ("agency", "annual"): STRIPE_PRICE_AGENCY_ANNUAL or STRIPE_PRICE_AGENCY,
}

router = APIRouter()


def resolve_stripe_price_id(plan_key: str, billing: str, currency: str) -> str:
    """Busca primero STRIPE_PRICE_<PLAN>_<ANNUAL?>_<CURR> (ej. STRIPE_PRICE_GROWTH_MXN) y luego el genérico."""
    curr = normalize_currency(currency)
    p = plan_key.strip().upper()
    ann = "_ANNUAL" if billing == "annual" else ""
    env_specific = os.getenv(f"STRIPE_PRICE_{p}{ann}_{curr}", "").strip()
    if env_specific:
        return env_specific
    return FALLBACK_PRICES.get((plan_key.strip().lower(), billing), "")


def create_checkout_redirect(
    tenant: dict, plan_key: str, billing: str = "monthly", currency: str | None = None
) -> RedirectResponse:
    clean_plan = plan_key.strip().lower()
    clean_bill = "annual" if billing.strip().lower() == "annual" else "monthly"
    clean_curr = normalize_currency(currency or tenant.get("billing_currency"))
    price_id = resolve_stripe_price_id(clean_plan, clean_bill, clean_curr)

    if not STRIPE_SECRET_KEY or not price_id:
        return RedirectResponse(
            url="/billing?error=Los+pagos+en+línea+para+esta+moneda+están+en+activación.+Contacta+a+soporte",
            status_code=303,
        )

    sub_data: dict = {
        "metadata": {
            "tenant_id": tenant["tenant_id"],
            "plan_tier": clean_plan,
            "billing_currency": clean_curr,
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

    session = stripe.checkout.Session.create(**kwargs)
    return RedirectResponse(url=session.url, status_code=303)


def create_customer_portal_redirect(tenant: dict) -> RedirectResponse:
    customer_id = (tenant.get("stripe_customer_id") or "").strip()
    if not STRIPE_SECRET_KEY or not customer_id:
        return RedirectResponse(
            url="/billing?saved=Activa+un+plan+primero+para+gestionar+tus+tarjetas+y+facturas",
            status_code=303,
        )
    portal = stripe.billing_portal.Session.create(
        customer=customer_id,
        return_url=f"{APP_BASE_URL}/billing",
    )
    return RedirectResponse(url=portal.url, status_code=303)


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

    if etype == "checkout.session.completed":
        tenant_id = obj.get("client_reference_id") or obj.get("metadata", {}).get("tenant_id")
        plan_tier = obj.get("metadata", {}).get("plan_tier", "growth")
        if tenant_id:
            await update_tenant_subscription(
                tenant_id=tenant_id,
                plan_tier=plan_tier,
                stripe_customer_id=obj.get("customer", ""),
                stripe_subscription_id=obj.get("subscription", ""),
                subscription_status="active",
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