import stripe
from fastapi import APIRouter, Header, HTTPException, Request
from fastapi.responses import RedirectResponse
from app.config import (
    APP_BASE_URL,
    STRIPE_PRICE_AGENCY,
    STRIPE_PRICE_AGENCY_ANNUAL,
    STRIPE_PRICE_GROWTH,
    STRIPE_PRICE_GROWTH_ANNUAL,
    STRIPE_PRICE_STARTER,
    STRIPE_PRICE_STARTER_ANNUAL,
    STRIPE_SECRET_KEY,
    STRIPE_WEBHOOK_SECRET,
)
from app.database import (
    update_subscription_status_by_sub_id,
    update_tenant_subscription,
)

stripe.api_key = STRIPE_SECRET_KEY

PLAN_LIMITS = {
    "starter": {"label": "Starter (49 €/mes)", "monthly_convs": 500, "max_agents": 1},
    "growth": {"label": "Growth (119 €/mes)", "monthly_convs": 2500, "max_agents": 5},
    "agency": {"label": "Agency / Scale (279 €/mes)", "monthly_convs": 8000, "max_agents": 99},
}

PRICE_LOOKUP = {
    ("starter", "monthly"): STRIPE_PRICE_STARTER,
    ("growth", "monthly"): STRIPE_PRICE_GROWTH,
    ("agency", "monthly"): STRIPE_PRICE_AGENCY,
    ("starter", "annual"): STRIPE_PRICE_STARTER_ANNUAL or STRIPE_PRICE_STARTER,
    ("growth", "annual"): STRIPE_PRICE_GROWTH_ANNUAL or STRIPE_PRICE_GROWTH,
    ("agency", "annual"): STRIPE_PRICE_AGENCY_ANNUAL or STRIPE_PRICE_AGENCY,
}

router = APIRouter()


def create_checkout_redirect(tenant: dict, plan_key: str, billing: str = "monthly") -> RedirectResponse:
    clean_plan = plan_key.strip().lower()
    clean_bill = "annual" if billing.strip().lower() == "annual" else "monthly"
    price_id = PRICE_LOOKUP.get((clean_plan, clean_bill), "")

    if not STRIPE_SECRET_KEY or not price_id:
        return RedirectResponse(
            url="/settings?saved=Configura+STRIPE_SECRET_KEY+y+STRIPE_PRICE_*+en+.env+para+activar+pagos",
            status_code=303,
        )

    sub_data: dict = {"metadata": {"tenant_id": tenant["tenant_id"], "plan_tier": clean_plan}}
    if clean_plan == "growth" and not tenant.get("stripe_customer_id"):
        sub_data["trial_period_days"] = 14

    kwargs: dict = {
        "mode": "subscription",
        "line_items": [{"price": price_id, "quantity": 1}],
        "client_reference_id": tenant["tenant_id"],
        "metadata": {"tenant_id": tenant["tenant_id"], "plan_tier": clean_plan},
        "subscription_data": sub_data,
        "allow_promotion_codes": True,
        "success_url": f"{APP_BASE_URL}/settings?saved=Suscripcion+{clean_plan}+activada+en+Stripe",
        "cancel_url": f"{APP_BASE_URL}/settings?saved=Checkout+cancelado",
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
            url="/settings?saved=Aun+no+hay+una+suscripcion+Stripe+vinculada+a+esta+cuenta",
            status_code=303,
        )
    portal = stripe.billing_portal.Session.create(
        customer=customer_id,
        return_url=f"{APP_BASE_URL}/settings",
    )
    return RedirectResponse(url=portal.url, status_code=303)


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
        st = obj.get("status", "active")
        if sub_id:
            await update_subscription_status_by_sub_id(sub_id, st)

    elif etype == "customer.subscription.deleted":
        sub_id = obj.get("id", "")
        if sub_id:
            await update_subscription_status_by_sub_id(sub_id, "canceled")

    elif etype == "invoice.payment_failed":
        sub_id = obj.get("subscription", "")
        if sub_id:
            await update_subscription_status_by_sub_id(sub_id, "past_due")

    return {"received": True}