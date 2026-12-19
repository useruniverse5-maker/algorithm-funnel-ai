import asyncio
from app.core.deps import money_to_cents
from app.core.quotas import evaluate_ai_quota, get_currency_catalog, normalize_currency
from app.core.rate_limit import check_rate_limit, is_widget_origin_allowed


def test_decimal_money_to_cents_avoids_float_errors():
    assert money_to_cents("19.99") == 1999
    assert money_to_cents("0.29") == 29
    assert money_to_cents(1290.50) == 129050
    assert money_to_cents("100.005") == 10001
    assert money_to_cents("-50") == 0
    assert money_to_cents("invalido") == 0


def test_multi_currency_catalog_and_quota_modes():
    assert normalize_currency("mxn") == "MXN"
    assert normalize_currency("eur") == "EUR"
    assert normalize_currency("XXX") == "MXN"
    assert get_currency_catalog("MXN")["plans"]["starter"]["monthly_price"] == "$1,290 MXN"
    assert get_currency_catalog("EUR")["plans"]["starter"]["monthly_price"] == "69 €"

    # Agency en pay_as_you_go rebasa 8,000 -> sigue respondiendo y calcula bloques de 1,000
    t_payg = {"plan_tier": "agency", "billing_currency": "MXN", "overage_mode": "pay_as_you_go"}
    q1 = evaluate_ai_quota(t_payg, 9200)
    assert q1["allow_ai"] is True
    assert q1["exceeded"] is True
    assert q1["overage_msgs"] == 1200
    assert q1["overage_blocks_1k"] == 2

    # Agency en pause_ai rebasa 8,000 -> pausa IA
    t_pause = {"plan_tier": "agency", "billing_currency": "MXN", "overage_mode": "pause_ai"}
    q2 = evaluate_ai_quota(t_pause, 8000)
    assert q2["allow_ai"] is False
    assert q2["exceeded"] is True

    # Trial siempre aplica tope duro
    t_trial = {"plan_tier": "trial", "billing_currency": "MXN", "overage_mode": "pay_as_you_go"}
    q3 = evaluate_ai_quota(t_trial, 250)
    assert q3["allow_ai"] is False

    # Enterprise con cuota personalizada de 50,000
    t_ent = {"plan_tier": "agency", "monthly_quota_override": 50000, "overage_mode": "pause_ai"}
    q4 = evaluate_ai_quota(t_ent, 42000)
    assert q4["allow_ai"] is True
    assert q4["warn_80"] is True
    assert q4["limit"] == 50000


def test_widget_origin_allowlist():
    assert is_widget_origin_allowed("https://cualquier.com", "") is True
    allow = "https://mitienda.mx, https://www.mitienda.mx"
    assert is_widget_origin_allowed("https://mitienda.mx/checkout", allow) is True
    assert is_widget_origin_allowed("https://evil.com", allow) is False
    assert is_widget_origin_allowed("", allow) is False


def test_rate_limiter_blocks_burst():
    async def _run():
        key = "test_widget_burst_unique"
        assert (await check_rate_limit(key, 3, 60))[0] is True
        assert (await check_rate_limit(key, 3, 60))[0] is True
        assert (await check_rate_limit(key, 3, 60))[0] is True
        allowed, rem = await check_rate_limit(key, 3, 60)
        assert allowed is False and rem == 0

    asyncio.run(_run())