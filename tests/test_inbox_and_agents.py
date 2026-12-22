import asyncio
import asyncpg
from fastapi.testclient import TestClient
import pytest
from app import channels, main as app_main, processor, redis_client
from app.api.v1 import router as api_v1_router_mod
from app.core.deps import COOKIE_NAME, require_current_tenant
from app.core.realtime import InboxRealtimeHub, is_allowed_origin
from app.schemas import SupportDecision
from app.security import decrypt_secret, encrypt_secret


class _FakeRedis:
    def __init__(self) -> None:
        self.store: dict[str, str] = {}
        self.published: list[tuple[str, str]] = []

    async def ping(self) -> bool:
        return True

    async def set(self, key: str, value: str, ex: int | None = None, nx: bool = False):
        if nx and key in self.store:
            return False
        self.store[key] = value
        return True

    async def get(self, key: str):
        return self.store.get(key)

    async def delete(self, key: str) -> int:
        return 1 if self.store.pop(key, None) is not None else 0

    async def publish(self, channel: str, message: str) -> int:
        self.published.append((channel, message))
        return 1

    async def aclose(self) -> None:
        return None


def test_cross_container_resume_never_uses_stale_local_paused(monkeypatch):
    """Reproduce y valida el fix: worker pausa -> API reactiva -> worker debe responder."""

    async def _run() -> None:
        fake_redis = _FakeRedis()
        monkeypatch.setattr(redis_client, "_redis_client", fake_redis)
        redis_client._LOCAL_PAUSED.clear()

        tid, ch, phone = "tenant-test", "whatsapp", "5215500001111"
        key = f"ai_paused:{tid}:{ch}:{phone}"

        # 1) Worker pausa la conversación
        await redis_client.set_redis_ai_paused(tid, ch, phone, True)
        assert await redis_client.is_redis_ai_paused(tid, ch, phone) is True

        # Simula estado residual en _LOCAL_PAUSED del proceso worker
        redis_client._LOCAL_PAUSED.add(key)

        # 2) API reactiva la IA (escribe "0" en Redis sin poder limpiar memoria del worker)
        await fake_redis.set(key, "0", ex=86400)
        assert await redis_client.is_redis_ai_paused(tid, ch, phone) is False

        # 3) Aunque la clave haya expirado/borrado en Redis, nunca debe caer en _LOCAL_PAUSED
        await fake_redis.delete(key)
        assert await redis_client.is_redis_ai_paused(tid, ch, phone) is None

        redis_client._LOCAL_PAUSED.clear()

    asyncio.run(_run())


def test_process_incoming_message_replies_after_resume(monkeypatch):
    """Verifica que tras devolver control a la IA, el siguiente mensaje de WhatsApp sí recibe respuesta."""

    async def _run() -> None:
        fake_redis = _FakeRedis()
        monkeypatch.setattr(redis_client, "_redis_client", fake_redis)
        redis_client._LOCAL_PAUSED.clear()

        db_paused = {"state": True}
        sent_outbound: list[tuple[str, str, str]] = []
        published_events: list[tuple[str, str, dict]] = []

        async def fake_set_db_paused(tid, ch, phone, paused):
            db_paused["state"] = paused

        async def fake_is_db_paused(tid, ch, phone):
            return db_paused["state"]

        async def fake_resolve_agent(ch, acct):
            return {
                "id": 1,
                "tenant_id": "t-demo",
                "agent_name": "Agente WA",
                "channel": "whatsapp",
                "channel_account_id": "12345",
                "access_token": "tok",
                "system_instructions": "Ayuda al cliente.",
                "is_active": True,
            }

        async def fake_get_tenant(tid):
            return {
                "tenant_id": tid,
                "company_name": "Demo Co",
                "subscription_status": "active",
                "plan_tier": "agency",
                "overage_mode": "pay_as_you_go",
            }

        async def fake_save_message(*args, **kwargs):
            return None

        async def fake_recent_ctx(*args, **kwargs):
            return ""

        async def fake_usage(*args, **kwargs):
            return 5

        async def fake_is_rl(*args, **kwargs):
            return False

        async def fake_run_agent(prompt, deps):
            return SupportDecision(
                reply_text="¡Hola! Ya estoy de vuelta para ayudarte.",
                intent="general",
                escalate_to_human=False,
                confidence_score=0.95,
            )

        async def fake_send_outbound(tid, ch, phone, text):
            sent_outbound.append((ch, phone, text))

        async def fake_publish(tid, ev_type, data=None):
            published_events.append((tid, ev_type, data or {}))

        monkeypatch.setattr(processor, "set_db_conversation_paused", fake_set_db_paused)
        monkeypatch.setattr(processor, "is_db_conversation_paused", fake_is_db_paused)
        monkeypatch.setattr(processor, "resolve_agent_for_webhook", fake_resolve_agent)
        monkeypatch.setattr(processor, "get_tenant_by_id", fake_get_tenant)
        monkeypatch.setattr(processor, "save_message", fake_save_message)
        monkeypatch.setattr(processor, "get_recent_context", fake_recent_ctx)
        monkeypatch.setattr(processor, "get_monthly_usage_count", fake_usage)
        monkeypatch.setattr(processor, "is_rate_limited", fake_is_rl)
        monkeypatch.setattr(processor, "_run_agent_with_fallback", fake_run_agent)
        monkeypatch.setattr(processor, "send_outbound_message", fake_send_outbound)
        monkeypatch.setattr(processor.inbox_hub, "publish", fake_publish)

        # Paso 1: pausado inicialmente -> no responde
        await processor.set_ai_paused("t-demo", "whatsapp", "5215500001111", True)
        res_paused = await processor.process_incoming_message(
            "5215500001111", "Cliente Demo", "Hola pausado", channel="whatsapp"
        )
        assert res_paused.reply_text == "[AI Paused - Waiting for human agent]"
        assert len(sent_outbound) == 0

        # Paso 2: devolver control a la IA (simula POST /inbox/resume)
        await processor.set_ai_paused("t-demo", "whatsapp", "5215500001111", False)

        # Paso 3: siguiente mensaje de WhatsApp -> el bot SÍ responde
        res_active = await processor.process_incoming_message(
            "5215500001111", "Cliente Demo", "Hola de nuevo", channel="whatsapp"
        )
        assert res_active.reply_text == "¡Hola! Ya estoy de vuelta para ayudarte."
        assert res_active.escalate_to_human is False
        assert len(sent_outbound) == 1
        assert sent_outbound[0][2] == "¡Hola! Ya estoy de vuelta para ayudarte."
        assert len(published_events) >= 2

    asyncio.run(_run())


def test_parse_meta_webhook_without_profile_key():
    """Evita KeyError: 'profile' cuando Meta envía contactos sin campo profile."""
    payload = {
        "object": "whatsapp_business_account",
        "entry": [
            {
                "changes": [
                    {
                        "value": {
                            "metadata": {"phone_number_id": "100200300"},
                            "contacts": [{"wa_id": "5215500001111"}],
                            "messages": [
                                {
                                    "id": "wamid.123",
                                    "from": "5215500001111",
                                    "text": {"body": "Hola sin profile"},
                                }
                            ],
                        }
                    }
                ]
            }
        ],
    }
    events = channels.parse_meta_webhook(payload)
    assert len(events) == 1
    assert events[0]["sender_name"] == "Cliente WhatsApp"
    assert events[0]["text"] == "Hola sin profile"


def test_cloudflare_tunnel_origin_and_worker_redis_publish():
    """Valida X-Forwarded-Host para Cloudflare Tunnel y publicación Redis Pub/Sub desde worker."""
    assert (
        is_allowed_origin(
            "https://mi-tunel.trycloudflare.com",
            "localhost:8000",
            "http://127.0.0.1:8000",
            True,
            forwarded_host="mi-tunel.trycloudflare.com",
        )
        is True
    )
    assert (
        is_allowed_origin(
            "https://evil.com",
            "localhost:8000",
            "http://127.0.0.1:8000",
            True,
            forwarded_host="mi-tunel.trycloudflare.com",
        )
        is False
    )

    async def _run():
        hub = InboxRealtimeHub()
        fake_pub = _FakeRedis()
        hub._redis_pub = fake_pub
        hub._use_redis = True
        await hub.publish("t1", "inbox.message", {"content": "hola cloudflare"})
        assert len(fake_pub.published) == 1
        assert fake_pub.published[0][0] == "saas:inbox_events"
        assert "hola cloudflare" in fake_pub.published[0][1]

    asyncio.run(_run())


def test_agents_edit_ui_and_token_preservation(monkeypatch):
    """Prueba completa de /agents (botón Editar) y /agents/update conservando o rotando token AES-256."""
    stored_agents = [
        {
            "id": 7,
            "tenant_id": "t-acme",
            "agent_name": "Closer WA Original",
            "channel": "whatsapp",
            "channel_account_id": "111222333",
            "encrypted_token": encrypt_secret("EAAG_SUPER_SECRET_OLD"),
            "access_token": "EAAG_SUPER_SECRET_OLD",
            "system_instructions": "Instrucciones iniciales.",
            "is_active": True,
        }
    ]
    audit_calls: list[dict] = []

    async def fake_list_agents(tid):
        return [a for a in stored_agents if a["tenant_id"] == tid]

    async def fake_update_agent(tid, agent_id, name, acct_id, instr, token=""):
        for a in stored_agents:
            if a["tenant_id"] == tid and a["id"] == agent_id:
                if acct_id == "DUPLICADO":
                    raise asyncpg.UniqueViolationError("duplicate key")
                a["agent_name"] = name.strip()[:80]
                a["channel_account_id"] = acct_id.strip()[:60]
                a["system_instructions"] = instr.strip()[:2000]
                if (token or "").strip():
                    a["encrypted_token"] = encrypt_secret(token.strip())
                    a["access_token"] = decrypt_secret(a["encrypted_token"])
                return True
        return False

    async def fake_audit(*args, **kwargs):
        audit_calls.append({"args": args, "kwargs": kwargs})

    fake_tenant = {
        "tenant_id": "t-acme",
        "company_name": "Acme Demo",
        "plan_tier": "agency",
        "subscription_status": "active",
        "onboarding_completed": True,
        "user_id": 10,
        "user_email": "owner@acme.com",
        "user_role": "owner",
        "user_name": "Dueño Acme",
        "user_avatar": "",
        "company_logo_url": "",
    }

    monkeypatch.setattr(app_main, "list_tenant_agents", fake_list_agents)
    monkeypatch.setattr(app_main, "update_agent", fake_update_agent)
    monkeypatch.setattr(app_main, "log_audit_event", fake_audit)
    monkeypatch.setattr(api_v1_router_mod, "list_tenant_agents", fake_list_agents)
    monkeypatch.setattr(api_v1_router_mod, "update_agent", fake_update_agent)
    monkeypatch.setattr(api_v1_router_mod, "log_audit_event", fake_audit)

    app_main.app.dependency_overrides[require_current_tenant] = lambda: fake_tenant
    try:
        client = TestClient(app_main.app)

        # 1) GET /agents muestra botón Editar y formulario, pero NUNCA expone el token en claro
        r_page = client.get("/agents")
        assert r_page.status_code == 200
        assert 'data-edit-agent="7"' in r_page.text
        assert "Editar" in r_page.text
        assert 'action="/agents/update"' in r_page.text
        assert "Closer WA Original" in r_page.text
        assert "EAAG_SUPER_SECRET_OLD" not in r_page.text

        # 2) POST /agents/update con token vacío -> actualiza campos y conserva el token actual
        same_origin_headers = {"origin": "http://testserver"}
        r_upd1 = client.post(
            "/agents/update",
            headers=same_origin_headers,
            data={
                "agent_id": "7",
                "agent_name": "Closer WA Editado",
                "channel_account_id": "444555666",
                "access_token": "",
                "system_instructions": "Nuevas instrucciones comerciales.",
            },
            follow_redirects=False,
        )
        assert r_upd1.status_code == 303
        assert "saved=" in r_upd1.headers["location"]
        assert stored_agents[0]["agent_name"] == "Closer WA Editado"
        assert stored_agents[0]["channel_account_id"] == "444555666"
        assert stored_agents[0]["system_instructions"] == "Nuevas instrucciones comerciales."
        assert stored_agents[0]["access_token"] == "EAAG_SUPER_SECRET_OLD"
        assert decrypt_secret(stored_agents[0]["encrypted_token"]) == "EAAG_SUPER_SECRET_OLD"

        # 3) POST /agents/update con nuevo token -> cifra con AES-256 y reemplaza
        r_upd2 = client.post(
            "/agents/update",
            headers=same_origin_headers,
            data={
                "agent_id": "7",
                "agent_name": "Closer WA Rotado",
                "channel_account_id": "444555666",
                "access_token": "EAAG_NEW_ROTATED_TOKEN",
                "system_instructions": "Instrucciones finales.",
            },
            follow_redirects=False,
        )
        assert r_upd2.status_code == 303
        assert stored_agents[0]["encrypted_token"] != "EAAG_NEW_ROTATED_TOKEN"
        assert decrypt_secret(stored_agents[0]["encrypted_token"]) == "EAAG_NEW_ROTATED_TOKEN"
        assert len(audit_calls) == 2

        # 4) Phone Number ID duplicado -> redirige con error limpio (sin 500)
        r_dup = client.post(
            "/agents/update",
            headers=same_origin_headers,
            data={
                "agent_id": "7",
                "agent_name": "Duplicado",
                "channel_account_id": "DUPLICADO",
                "access_token": "",
                "system_instructions": "Test",
            },
            follow_redirects=False,
        )
        assert r_dup.status_code == 303
        assert "error=" in r_dup.headers["location"]

        # 5) CSRF cross-origin bloqueado con 403
        r_csrf = client.post(
            "/agents/update",
            headers={"origin": "https://evil.example"},
            data={
                "agent_id": "7",
                "agent_name": "Hack",
                "channel_account_id": "0",
                "access_token": "",
                "system_instructions": "Hack",
            },
            follow_redirects=False,
        )
        assert r_csrf.status_code == 403
    finally:
        app_main.app.dependency_overrides.pop(require_current_tenant, None)


def test_inbox_page_has_realtime_headers_and_ws_csp(monkeypatch):
    """Verifica headers anti-caché Cloudflare, CSP ws:/wss: y cliente realtime en /inbox."""

    async def fake_list_agents(tid):
        return []

    async def fake_dashboard(tid):
        return [], []

    fake_tenant = {
        "tenant_id": "t-acme",
        "company_name": "Acme Demo",
        "plan_tier": "agency",
        "subscription_status": "active",
        "onboarding_completed": True,
        "user_id": 10,
        "user_email": "owner@acme.com",
        "user_role": "owner",
        "user_name": "Dueño Acme",
        "user_avatar": "",
        "company_logo_url": "",
    }
    monkeypatch.setattr(app_main, "list_tenant_agents", fake_list_agents)
    monkeypatch.setattr(app_main, "fetch_dashboard_data", fake_dashboard)
    app_main.app.dependency_overrides[require_current_tenant] = lambda: fake_tenant
    try:
        client = TestClient(app_main.app)
        resp = client.get("/inbox")
        assert resp.status_code == 200
        assert "no-store" in resp.headers.get("cache-control", "")
        assert resp.headers.get("x-accel-buffering") == "no"
        assert "connect-src 'self' ws: wss:" in resp.headers.get("content-security-policy", "")
        assert "/ws/inbox" in resp.text
        assert "wsStatusBadge" in resp.text
    finally:
        app_main.app.dependency_overrides.pop(require_current_tenant, None)
