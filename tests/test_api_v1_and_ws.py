import asyncio
from fastapi import FastAPI
from fastapi.testclient import TestClient
from app.api.v1.router import (
    _public_tenant,
    router as api_v1_router,
    sanitize_stock_counts,
)
from app.core.realtime import InboxRealtimeHub, is_allowed_origin


class _DummyWebSocket:
    def __init__(self) -> None:
        self.accepted = False
        self.messages: list[dict] = []

    async def accept(self) -> None:
        self.accepted = True

    async def send_json(self, payload: dict) -> None:
        self.messages.append(payload)


def test_origin_guard_strict_in_production():
    assert is_allowed_origin("https://app.midominio.com", "app.midominio.com", "https://app.midominio.com", True) is True
    assert is_allowed_origin("https://evil.com", "app.midominio.com", "https://app.midominio.com", True) is False
    assert is_allowed_origin("", "app.midominio.com", "https://app.midominio.com", True) is False
    assert is_allowed_origin("http://localhost:5173", "127.0.0.1:8000", "http://127.0.0.1:8000", False) is True


def test_realtime_hub_isolates_tenants():
    async def _run() -> None:
        hub = InboxRealtimeHub()
        ws_a = _DummyWebSocket()
        ws_b = _DummyWebSocket()
        await hub.connect("tenant_a", ws_a)  # type: ignore[arg-type]
        await hub.connect("tenant_b", ws_b)  # type: ignore[arg-type]

        await hub.publish("tenant_a", "inbox.message", {"content": "secreto A"})
        assert len(ws_a.messages) == 1
        assert ws_a.messages[0]["data"]["content"] == "secreto A"
        assert len(ws_b.messages) == 0

        hub.disconnect("tenant_a", ws_a)  # type: ignore[arg-type]
        await hub.publish("tenant_a", "inbox.message", {"content": "despues"})
        assert len(ws_a.messages) == 1

    asyncio.run(_run())


def test_api_v1_returns_401_json_without_session():
    test_app = FastAPI()
    test_app.include_router(api_v1_router)
    client = TestClient(test_app)

    r_me = client.get("/api/v1/auth/me")
    assert r_me.status_code == 401
    assert "detail" in r_me.json()

    r_inbox = client.get("/api/v1/inbox")
    assert r_inbox.status_code == 401


def test_blind_count_redaction_and_tenant_secret_stripping():
    raw_tenant = {
        "tenant_id": "t1",
        "company_name": "Tienda Demo",
        "shopify_access_token": "shpat_secret",
        "ads_access_token": "EAAG_secret",
        "twilio_auth_token": "tw_secret",
        "smtp_password": "smtp_secret",
        "webhook_lead_key": "lead_secret",
    }
    pub = _public_tenant(raw_tenant)
    assert pub["company_name"] == "Tienda Demo"
    for secret_key in (
        "shopify_access_token",
        "ads_access_token",
        "twilio_auth_token",
        "smtp_password",
        "webhook_lead_key",
    ):
        assert secret_key not in pub

    raw_counts = [
        {
            "id": 7,
            "note": "Conteo viernes",
            "status": "pending_approval",
            "submitted_by_label": "Luis",
            "created_at": "2026-12-19",
            "items": [{"sku": "A1", "system_qty": 50, "counted_qty": 47, "diff_qty": -3}],
        }
    ]
    agent_view = sanitize_stock_counts(raw_counts, can_approve=False)
    assert "items" not in agent_view[0]
    assert agent_view[0]["item_count"] == 1

    owner_view = sanitize_stock_counts(raw_counts, can_approve=True)
    assert owner_view[0]["items"][0]["diff_qty"] == -3