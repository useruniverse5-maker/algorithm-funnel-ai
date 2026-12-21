"""
Suite integral End-to-End (E2E) de toda la plataforma whatsapp-ai-agent-pro.
Ejecuta flujos reales contra FastAPI + PostgreSQL + Redis dentro de los contenedores,
mockeando únicamente llamadas HTTP/SMTP/LLM externas para no enviar spam real ni consumir saldo,
y limpiando todos los registros temporales de DB y Redis al finalizar.
"""
import hashlib
import hmac
import json
from pathlib import Path
import secrets
from types import SimpleNamespace
from fastapi.testclient import TestClient
import pytest
from app import agent as agent_mod, database as db, main as app_main, processor, redis_client
from app.agent import AgentDependencies, build_agent
from app.config import APP_SECRET, FREE_TRIAL_DAYS
from app.core.deps import COOKIE_NAME
from app.schemas import SupportDecision
from app.security import create_session_token, decrypt_secret
from app.sms_service import send_sms_message

ORIGIN_HDR = {"origin": "http://testserver"}


def _sign_meta(body_bytes: bytes) -> dict[str, str]:
    if not APP_SECRET:
        return {}
    sig = hmac.new(APP_SECRET.encode("utf-8"), body_bytes, hashlib.sha256).hexdigest()
    return {"x-hub-signature-256": f"sha256={sig}"}


async def _cleanup_tenants(tenant_ids: list[str]) -> None:
    if not db._pool or not tenant_ids:
        return
    async with db._pool.acquire() as conn:
        for tid in tenant_ids:
            for tbl in (
                "stock_count_items",
                "stock_counts",
                "inventory_movements",
                "payments",
                "shipments",
                "orders",
                "products",
                "audit_logs",
                "messages",
                "conversations",
                "qualified_leads",
                "funnel_runs",
                "funnels",
                "knowledge_docs",
                "agents",
                "team_invites",
                "users",
                "tenants",
            ):
                await conn.execute(f"DELETE FROM {tbl} WHERE tenant_id = $1;", tid)

    if redis_client._redis_client:
        for tid in tenant_ids:
            for pattern in (f"ai_paused:{tid}:*", f"ratelimit:{tid}:*", f"rl:widget:{tid}:*"):
                keys = await redis_client._redis_client.keys(pattern)
                if keys:
                    await redis_client._redis_client.delete(*keys)


@pytest.fixture(scope="module")
def e2e_env():
    """Levanta TestClient con lifespan real (Postgres + Redis) y 2 tenants aislados, con limpieza garantizada."""
    with TestClient(app_main.app) as client:
        assert client.portal is not None
        suffix = secrets.token_hex(4)
        created_tids: list[str] = []

        async def _setup():
            tid_a, owner_a_id = await db.register_tenant_and_owner(
                company_name=f"E2E Alpha {suffix}",
                email=f"owner_a_{suffix}@e2e.test",
                password="Password2026!",
                website="https://alpha.e2e.test",
                plan_tier="agency",
                full_name="Ana Dueña",
            )
            created_tids.append(tid_a)
            admin_a_id = await db.create_team_user(
                tid_a, f"admin_a_{suffix}@e2e.test", "Carlos Admin", "admin", "Password2026!"
            )
            agent_a_id = await db.create_team_user(
                tid_a, f"agent_a_{suffix}@e2e.test", "Lucía Agente", "agent", "Password2026!"
            )
            # Asegura suscripción activa en tenant A para pruebas completas
            await db.update_tenant_subscription(tid_a, "agency", "", "", "active")

            tid_b, owner_b_id = await db.register_tenant_and_owner(
                company_name=f"E2E Beta {suffix}",
                email=f"owner_b_{suffix}@e2e.test",
                password="Password2026!",
                website="https://beta.e2e.test",
                plan_tier="agency",
                full_name="Beto OtroTenant",
            )
            created_tids.append(tid_b)
            await db.update_tenant_subscription(tid_b, "agency", "", "", "active")

            return {
                "suffix": suffix,
                "tid_a": tid_a,
                "owner_a": {
                    "id": owner_a_id,
                    "email": f"owner_a_{suffix}@e2e.test",
                    "cookie": create_session_token(owner_a_id, tid_a, f"owner_a_{suffix}@e2e.test", 1),
                },
                "admin_a": {
                    "id": admin_a_id,
                    "email": f"admin_a_{suffix}@e2e.test",
                    "cookie": create_session_token(admin_a_id, tid_a, f"admin_a_{suffix}@e2e.test", 1),
                },
                "agent_a": {
                    "id": agent_a_id,
                    "email": f"agent_a_{suffix}@e2e.test",
                    "cookie": create_session_token(agent_a_id, tid_a, f"agent_a_{suffix}@e2e.test", 1),
                },
                "tid_b": tid_b,
                "owner_b": {
                    "id": owner_b_id,
                    "email": f"owner_b_{suffix}@e2e.test",
                    "cookie": create_session_token(owner_b_id, tid_b, f"owner_b_{suffix}@e2e.test", 1),
                },
            }

        data = client.portal.call(_setup)
        data["client"] = client
        try:
            yield data
        finally:
            client.portal.call(_cleanup_tenants, created_tids)


def _set_cookie(client: TestClient, cookie_val: str) -> None:
    client.cookies.clear()
    client.cookies.set(COOKIE_NAME, cookie_val)


def test_e2e_01_channels_whatsapp_widget_simulator_and_agents(e2e_env, monkeypatch):
    """Prueba WhatsApp (normal + lead + escalado + reactivación), Web Widget, Simulador IA y CRUD/Edición de Agentes."""
    client: TestClient = e2e_env["client"]
    tid_a = e2e_env["tid_a"]
    suffix = e2e_env["suffix"]
    wa_phone_id = f"9001{suffix}"
    wa_user = f"521555{suffix[:6]}"
    outbound_log: list[tuple[str, str, str]] = []

    async def fake_send_outbound(tid, ch, recipient, text):
        outbound_log.append((ch, recipient, text))

    async def fake_llm(prompt, deps):
        low = prompt.lower()
        if "reembolso" in low:
            return SupportDecision(
                reply_text="Paso tu solicitud de reembolso a un especialista humano.",
                intent="human_handoff",
                escalate_to_human=True,
                confidence_score=0.95,
            )
        if "cotizar" in low:
            await db.save_lead(
                deps.tenant_config["tenant_id"],
                deps.channel,
                deps.user_id,
                deps.customer_name,
                "Tienda Shopify Pro",
                "Quiere lanzar e-commerce este mes",
            )
        return SupportDecision(
            reply_text=f"Hola {deps.customer_name}, recibimos tu mensaje en {deps.channel}.",
            intent="sales_inquiry",
            escalate_to_human=False,
            confidence_score=0.98,
        )

    enqueued_jobs: list[dict] = []

    async def fake_enqueue(job: dict) -> bool:
        enqueued_jobs.append(job)
        return True

    monkeypatch.setattr(app_main, "enqueue_job", fake_enqueue)
    monkeypatch.setattr(processor, "send_outbound_message", fake_send_outbound)
    monkeypatch.setattr(processor, "_run_agent_with_fallback", fake_llm)

    # 1) Crear, editar (conservando token AES-256), rotar token y pausar/reactivar agente en /agents
    _set_cookie(client, e2e_env["owner_a"]["cookie"])
    r_create = client.post(
        "/agents/create",
        headers=ORIGIN_HDR,
        data={
            "agent_name": "Bot WA E2E",
            "channel": "whatsapp",
            "channel_account_id": wa_phone_id,
            "access_token": "EAAG_E2E_ORIG_TOKEN_AAA",
            "system_instructions": "Atiende leads de WhatsApp.",
        },
        follow_redirects=False,
    )
    assert r_create.status_code == 303 and "saved=" in r_create.headers["location"]

    agents = client.portal.call(db.list_tenant_agents, tid_a)
    wa_agent = next(a for a in agents if a["channel_account_id"] == wa_phone_id)
    assert wa_agent["access_token"] == "EAAG_E2E_ORIG_TOKEN_AAA"
    assert wa_agent["encrypted_token"] != "EAAG_E2E_ORIG_TOKEN_AAA"

    # Editar SIN token -> conserva el actual
    r_edit1 = client.post(
        "/agents/update",
        headers=ORIGIN_HDR,
        data={
            "agent_id": str(wa_agent["id"]),
            "agent_name": "Bot WA E2E Editado",
            "channel_account_id": wa_phone_id,
            "access_token": "",
            "system_instructions": "Instrucciones actualizadas v2.",
        },
        follow_redirects=False,
    )
    assert r_edit1.status_code == 303 and "saved=" in r_edit1.headers["location"]
    refreshed = client.portal.call(db.get_agent_by_id, tid_a, wa_agent["id"])
    assert refreshed["agent_name"] == "Bot WA E2E Editado"
    assert refreshed["access_token"] == "EAAG_E2E_ORIG_TOKEN_AAA"

    # Editar CON nuevo token -> cifra con AES-256
    r_edit2 = client.post(
        "/agents/update",
        headers=ORIGIN_HDR,
        data={
            "agent_id": str(wa_agent["id"]),
            "agent_name": "Bot WA E2E Final",
            "channel_account_id": wa_phone_id,
            "access_token": "EAAG_E2E_NEW_TOKEN_BBB",
            "system_instructions": "Instrucciones finales v3.",
        },
        follow_redirects=False,
    )
    assert r_edit2.status_code == 303
    refreshed2 = client.portal.call(db.get_agent_by_id, tid_a, wa_agent["id"])
    assert refreshed2["access_token"] == "EAAG_E2E_NEW_TOKEN_BBB"
    assert decrypt_secret(refreshed2["encrypted_token"]) == "EAAG_E2E_NEW_TOKEN_BBB"

    # Toggle pausa y reactivación
    assert client.post("/agents/toggle", headers=ORIGIN_HDR, data={"agent_id": str(wa_agent["id"])}, follow_redirects=False).status_code == 303
    assert client.portal.call(db.get_agent_by_id, tid_a, wa_agent["id"])["is_active"] is False
    assert client.post("/agents/toggle", headers=ORIGIN_HDR, data={"agent_id": str(wa_agent["id"])}, follow_redirects=False).status_code == 303
    assert client.portal.call(db.get_agent_by_id, tid_a, wa_agent["id"])["is_active"] is True

    # 2) WhatsApp Cloud API: flujo normal + calificación de lead + escalado + reactivación
    dec_norm = client.portal.call(
        processor.process_incoming_message, wa_user, "Sofía WA", "Quiero cotizar una tienda", "whatsapp", wa_phone_id
    )
    assert dec_norm.escalate_to_human is False
    assert any(o[0] == "whatsapp" and o[1] == wa_user for o in outbound_log)

    dec_esc = client.portal.call(
        processor.process_incoming_message, wa_user, "Sofía WA", "Quiero un reembolso total", "whatsapp", wa_phone_id
    )
    assert dec_esc.escalate_to_human is True
    assert client.portal.call(processor.is_ai_paused, tid_a, "whatsapp", wa_user) is True

    # Mientras está pausado, el bot NO responde
    dec_muted = client.portal.call(
        processor.process_incoming_message, wa_user, "Sofía WA", "¿Siguen ahí?", "whatsapp", wa_phone_id
    )
    assert dec_muted.reply_text == "[AI Paused - Waiting for human agent]"

    # Reactivar IA desde /inbox/resume -> siguiente mensaje SÍ responde
    r_res = client.post(
        "/inbox/resume",
        headers=ORIGIN_HDR,
        data={"channel": "whatsapp", "user_phone": wa_user},
        follow_redirects=False,
    )
    assert r_res.status_code == 303
    dec_back = client.portal.call(
        processor.process_incoming_message, wa_user, "Sofía WA", "Gracias, ya resuelto", "whatsapp", wa_phone_id
    )
    assert dec_back.escalate_to_human is False
    assert "recibimos tu mensaje" in dec_back.reply_text

    # 3) Chat Web IA (/widget.js + POST /api/widget/chat)
    r_js = client.get(f"/widget.js?tenant={tid_a}")
    assert r_js.status_code == 200
    assert "/api/widget/chat" in r_js.text

    r_chat = client.post(
        "/api/widget/chat",
        json={"tenant_id": tid_a, "visitor_id": f"web_{suffix}", "visitor_name": "Visitante Web", "text": "Hola desde la web"},
    )
    assert r_chat.status_code == 200
    assert "web_widget" in r_chat.json()["reply_text"]

    # 4) Simulador IA en /inbox/simulate
    r_sim = client.post(
        "/inbox/simulate",
        headers=ORIGIN_HDR,
        data={"agent_id": str(wa_agent["id"]), "user_phone": f"+52444{suffix[:6]}", "text": "Prueba simulador E2E"},
        follow_redirects=False,
    )
    assert r_sim.status_code == 303 and r_sim.headers["location"] == "/inbox"


def test_e2e_02_instagram_messenger_and_sms_isolation(e2e_env, monkeypatch):
    """Prueba enrutamiento de Instagram, Messenger y SMS Twilio sin errores 500 y con aislamiento multi-tenant."""
    client: TestClient = e2e_env["client"]
    tid_a = e2e_env["tid_a"]
    tid_b = e2e_env["tid_b"]
    suffix = e2e_env["suffix"]
    ig_id = f"ig_{suffix}"
    fb_id = f"fb_{suffix}"

    async def fake_send_outbound(tid, ch, recipient, text):
        return None

    async def fake_llm(prompt, deps):
        return SupportDecision(
            reply_text=f"Respuesta canal {deps.channel} ok.",
            intent="general",
            escalate_to_human=False,
            confidence_score=0.95,
        )

    enqueued_jobs: list[dict] = []

    async def fake_enqueue(job: dict) -> bool:
        enqueued_jobs.append(job)
        return True

    monkeypatch.setattr(app_main, "enqueue_job", fake_enqueue)
    monkeypatch.setattr(processor, "send_outbound_message", fake_send_outbound)
    monkeypatch.setattr(processor, "_run_agent_with_fallback", fake_llm)

    # Crear agentes IG y Messenger en tenant A
    client.portal.call(db.create_agent, tid_a, "Agente IG E2E", "instagram", ig_id, "", "Atiende Instagram DM")
    client.portal.call(db.create_agent, tid_a, "Agente FB E2E", "messenger", fb_id, "", "Atiende Messenger")

    # Webhook Instagram DM (con firma HMAC válida si APP_SECRET está definido)
    ig_payload = {
        "object": "instagram",
        "entry": [
            {
                "id": ig_id,
                "messaging": [
                    {"sender": {"id": f"ig_user_{suffix}"}, "message": {"mid": f"mid.ig.{suffix}", "text": "Hola por IG"}}
                ],
            }
        ],
    }
    raw_ig = json.dumps(ig_payload).encode("utf-8")
    r_ig_wh = client.post("/webhook", content=raw_ig, headers={"content-type": "application/json", **_sign_meta(raw_ig)})
    assert r_ig_wh.status_code == 200
    assert r_ig_wh.json()["events_processed"] == 1

    # Procesar directamente ambos canales para verificar persistencia y aislamiento
    dec_ig = client.portal.call(
        processor.process_incoming_message, f"ig_user_{suffix}", "Usuario IG", "Hola por IG", "instagram", ig_id
    )
    assert "instagram" in dec_ig.reply_text

    fb_payload = {
        "object": "page",
        "entry": [
            {
                "id": fb_id,
                "messaging": [
                    {"sender": {"id": f"fb_user_{suffix}"}, "message": {"mid": f"mid.fb.{suffix}", "text": "Hola por Messenger"}}
                ],
            }
        ],
    }
    raw_fb = json.dumps(fb_payload).encode("utf-8")
    r_fb_wh = client.post("/webhook", content=raw_fb, headers={"content-type": "application/json", **_sign_meta(raw_fb)})
    assert r_fb_wh.status_code == 200
    assert r_fb_wh.json()["events_processed"] == 1

    dec_fb = client.portal.call(
        processor.process_incoming_message, f"fb_user_{suffix}", "Usuario FB", "Hola por Messenger", "messenger", fb_id
    )
    assert "messenger" in dec_fb.reply_text

    # SMS Twilio (modo seguro simulado sin credenciales Twilio reales -> no falla 500)
    ok_sms, sms_log = client.portal.call(send_sms_message, "+524421119988", "Seguimiento comercial E2E", {})
    assert ok_sms is True and "+524421119988" in sms_log

    # Aislamiento multi-tenant: tenant B NO ve conversaciones de tenant A
    convs_a, _ = client.portal.call(db.fetch_dashboard_data, tid_a)
    convs_b, _ = client.portal.call(db.fetch_dashboard_data, tid_b)
    assert any(c["channel"] == "instagram" and c["user_phone"] == f"ig_user_{suffix}" for c in convs_a)
    assert any(c["channel"] == "messenger" and c["user_phone"] == f"fb_user_{suffix}" for c in convs_a)
    assert not any(c["user_phone"] in {f"ig_user_{suffix}", f"fb_user_{suffix}"} for c in convs_b)


def test_e2e_03_funnels_scheduler_and_auto_pause(e2e_env, monkeypatch):
    """Prueba embudo multipaso, scheduler del worker y pausa automática si el lead responde o un humano toma control."""
    client: TestClient = e2e_env["client"]
    tid_a = e2e_env["tid_a"]
    suffix = e2e_env["suffix"]
    wa_sent: list[tuple[str, str]] = []
    emails_sent: list[dict] = []

    async def fake_outbound(tid, ch, recipient, text):
        wa_sent.append((recipient, text))

    async def fake_email(to_email, subject, body_text, company_name="", tenant_cfg=None):
        emails_sent.append({"to": to_email, "subject": subject, "body": body_text})
        return True

    async def fake_llm(prompt, deps):
        return SupportDecision(
            reply_text="Mensaje automático de seguimiento comercial.",
            intent="sales_inquiry",
            escalate_to_human=False,
            confidence_score=0.95,
        )

    monkeypatch.setattr(processor, "send_outbound_message", fake_outbound)
    monkeypatch.setattr(processor, "send_commercial_email", fake_email)
    monkeypatch.setattr(processor, "_run_agent_with_fallback", fake_llm)

    _set_cookie(client, e2e_env["owner_a"]["cookie"])
    # 1) Crear embudo multipaso para web_form_lead
    r_f = client.post(
        "/funnels/create",
        headers=ORIGIN_HDR,
        data={
            "funnel_name": f"Embudo E2E {suffix}",
            "trigger_event": "web_form_lead",
            "step1_wa_prompt": "Saluda por WhatsApp al lead",
            "step2_delay_mins": "30",
            "step2_email_subject": "Propuesta E2E",
            "step2_email_prompt": "Envía propuesta por email",
            "step3_delay_mins": "60",
            "step3_wa_prompt": "Seguimiento final WA",
            "step3_send_sms": "1",
            "step3_sms_prompt": "SMS rescate E2E",
            "sync_meta_retargeting": "",
        },
        follow_redirects=False,
    )
    assert r_f.status_code == 303 and "saved=" in r_f.headers["location"]

    # 2) Inscribir prospecto #1 vía /funnels/test-trigger
    phone_1 = f"+52551{suffix[:7]}"
    email_1 = f"prospect1_{suffix}@e2e.test"
    r_trig = client.post(
        "/funnels/test-trigger",
        headers=ORIGIN_HDR,
        data={
            "trigger_event": "web_form_lead",
            "prospect_name": "Prospecto Embudo 1",
            "prospect_phone": phone_1,
            "prospect_email": email_1,
            "context_data": "Interesado en embudo E2E",
        },
        follow_redirects=False,
    )
    assert r_trig.status_code == 303

    async def _run_due_for_tenant(target_phone: str):
        due = await db.fetch_due_funnel_runs(limit=50)
        matched = [r for r in due if r["tenant_id"] == tid_a and r["prospect_phone"] == target_phone]
        for r in matched:
            await processor.execute_funnel_step(r)
        return len(matched)

    # Paso 1 (WA inmediato)
    assert client.portal.call(_run_due_for_tenant, phone_1) == 1
    assert any(p == phone_1 for p, _ in wa_sent)

    # Simular paso del tiempo -> Paso 2 vencido (Email HTML)
    async def _rewind_next_run(target_phone: str):
        async with db._pool.acquire() as conn:
            await conn.execute(
                "UPDATE funnel_runs SET next_run_at = NOW() - INTERVAL '2 minutes' WHERE tenant_id = $1 AND prospect_phone = $2;",
                tid_a,
                target_phone,
            )

    client.portal.call(_rewind_next_run, phone_1)
    assert client.portal.call(_run_due_for_tenant, phone_1) == 1
    assert any(e["to"] == email_1 for e in emails_sent)

    # Verificar que está en Paso 3 activo y que al responder el prospecto se PAUSA automáticamente
    runs_before = client.portal.call(db.list_recent_funnel_runs, tid_a)
    run_1 = next(r for r in runs_before if r["prospect_phone"] == phone_1)
    assert run_1["current_step"] == 3 and run_1["status"] == "active"

    # El prospecto responde -> el embudo se pausa automáticamente
    wa_agents = [a for a in client.portal.call(db.list_tenant_agents, tid_a) if a["channel"] == "whatsapp" and a["is_active"]]
    client.portal.call(
        processor.process_incoming_message,
        phone_1,
        "Prospecto Embudo 1",
        "Sí me interesa, hablemos ahora",
        "whatsapp",
        None,
        tid_a,
        wa_agents[0]["id"],
    )
    runs_after_reply = client.portal.call(db.list_recent_funnel_runs, tid_a)
    run_1_after = next(r for r in runs_after_reply if r["prospect_phone"] == phone_1)
    assert run_1_after["status"] == "paused"
    assert "respondió" in run_1_after["last_log"].lower()

    # 3) Prospecto #2: Humano toma control -> embudo se pausa y el scheduler NO ejecuta pasos
    phone_2 = f"+52552{suffix[:7]}"
    client.post(
        "/funnels/test-trigger",
        headers=ORIGIN_HDR,
        data={
            "trigger_event": "web_form_lead",
            "prospect_name": "Prospecto Humano 2",
            "prospect_phone": phone_2,
            "prospect_email": f"prospect2_{suffix}@e2e.test",
            "context_data": "Pide hablar con asesor",
        },
        follow_redirects=False,
    )
    r_take = client.post(
        "/api/v1/inbox/takeover",
        headers=ORIGIN_HDR,
        json={"channel": "whatsapp", "user_phone": phone_2},
    )
    assert r_take.status_code == 200
    runs_p2 = client.portal.call(db.list_recent_funnel_runs, tid_a)
    run_2 = next(r for r in runs_p2 if r["prospect_phone"] == phone_2)
    assert run_2["status"] == "paused"
    assert client.portal.call(_run_due_for_tenant, phone_2) == 0


def test_e2e_04_interactive_crm_detail_status_handler_and_isolation(e2e_env):
    """Prueba CRM interactivo completo: ficha, estado, notas, responsable IA vs Humano vs Escalado y bloqueo cross-tenant."""
    client: TestClient = e2e_env["client"]
    tid_a = e2e_env["tid_a"]
    suffix = e2e_env["suffix"]
    lead_phone = f"+52333{suffix[:6]}"

    lead_id = client.portal.call(
        db.save_lead,
        tid_a,
        "whatsapp",
        lead_phone,
        "Mariana CRM",
        "Automatización Omnicanal",
        "Busca integrar WhatsApp + CRM + Shopify",
    )
    client.portal.call(db.save_message, tid_a, "whatsapp", lead_phone, "Mariana CRM", "👤 Mariana CRM", "Hola quiero info")
    client.portal.call(db.save_message, tid_a, "whatsapp", lead_phone, "Mariana CRM", "🤖 Bot WA E2E Final (sales_inquiry)", "¡Hola Mariana!")
    client.portal.call(processor.set_ai_paused, tid_a, "whatsapp", lead_phone, False)

    _set_cookie(client, e2e_env["owner_a"]["cookie"])
    # 1) HTML /inbox renderiza tarjetas clickables y drawer CRM
    r_ibx = client.get("/inbox")
    assert r_ibx.status_code == 200
    assert 'class="lead-card"' in r_ibx.text
    assert 'id="crmLeadDrawer"' in r_ibx.text
    assert f'data-lead-id="{lead_id}"' in r_ibx.text

    # 2) Detalle inicial -> Atendido por IA
    r_d1 = client.get(f"/api/v1/leads/{lead_id}")
    assert r_d1.status_code == 200
    d1 = r_d1.json()["lead"]
    assert d1["handler_mode"] == "ai"
    assert "Atendido por IA" in d1["handler_badge"]
    assert d1["status"] == "Nuevo"

    # 3) Escalado sin respuesta humana -> Escalado / Esperando humano
    client.portal.call(processor.set_ai_paused, tid_a, "whatsapp", lead_phone, True)
    r_d2 = client.get(f"/api/v1/leads/{lead_id}")
    assert r_d2.json()["lead"]["handler_mode"] == "escalated"

    # 4) Humano toma el control -> Atendido por Humano (+ nombre)
    r_take = client.post(
        "/api/v1/inbox/takeover",
        headers=ORIGIN_HDR,
        json={"channel": "whatsapp", "user_phone": lead_phone},
    )
    assert r_take.status_code == 200
    r_d3 = client.get(f"/api/v1/leads/{lead_id}")
    d3 = r_d3.json()["lead"]
    assert d3["handler_mode"] == "human"
    assert d3["handler_name"] == "Ana Dueña"

    # 5) Actualizar estado, notas y asignar a Carlos Admin
    r_patch = client.patch(
        f"/api/v1/leads/{lead_id}",
        headers=ORIGIN_HDR,
        json={
            "status": "Propuesta Enviada",
            "notes": "Enviar propuesta anual el lunes a las 10 AM.",
            "assigned_user_id": e2e_env["admin_a"]["id"],
        },
    )
    assert r_patch.status_code == 200
    upd = r_patch.json()["lead"]
    assert upd["status"] == "Propuesta Enviada"
    assert upd["notes"] == "Enviar propuesta anual el lunes a las 10 AM."
    assert upd["assigned_user_id"] == e2e_env["admin_a"]["id"]
    assert upd["assigned_user_name"] == "Carlos Admin"

    # 6) Otro tenant NO puede ver ni editar el lead (404 estricto)
    _set_cookie(client, e2e_env["owner_b"]["cookie"])
    assert client.get(f"/api/v1/leads/{lead_id}").status_code == 404
    assert (
        client.patch(
            f"/api/v1/leads/{lead_id}",
            headers=ORIGIN_HDR,
            json={"status": "Ganado", "notes": "Intento cross-tenant", "assigned_user_id": None},
        ).status_code
        == 404
    )


def test_e2e_05_knowledge_inventory_orders_rbac_billing_and_landing(e2e_env):
    """Prueba Base de Conocimiento (CRUD + consulta bot), Inventario/Órdenes, RBAC, Billing y Landing sin '14 días gratis'."""
    client: TestClient = e2e_env["client"]
    tid_a = e2e_env["tid_a"]
    suffix = e2e_env["suffix"]

    # 1) Base de Conocimiento: alta -> consulta por herramienta del bot -> borrado
    _set_cookie(client, e2e_env["owner_a"]["cookie"])
    r_kadd = client.post(
        "/knowledge/add",
        headers=ORIGIN_HDR,
        data={"title": f"Garantía E2E {suffix}", "content": "Garantía oficial de 90 días en implementaciones."},
        follow_redirects=False,
    )
    assert r_kadd.status_code == 303

    ag = build_agent("test")
    search_fn = ag._function_toolset.tools["search_company_knowledge"].function
    deps = AgentDependencies(tenant_config={"tenant_id": tid_a}, agent_config={})
    kb_answer = client.portal.call(search_fn, SimpleNamespace(deps=deps), f"Garantía {suffix}")
    assert "90 días" in kb_answer

    docs = client.portal.call(db.get_knowledge_docs, tid_a)
    doc_id = next(d["id"] for d in docs if suffix in d["title"])
    r_kdel = client.post("/knowledge/delete", headers=ORIGIN_HDR, data={"doc_id": str(doc_id)}, follow_redirects=False)
    assert r_kdel.status_code == 303
    assert not any(d["id"] == doc_id for d in client.portal.call(db.get_knowledge_docs, tid_a))

    # 2) Inventario y Stock + Ventas y Órdenes (alta producto -> orden pagada descuenta stock -> orden pendiente reserva)
    sku = f"SKU-E2E-{suffix[:4].upper()}"
    r_prod = client.post(
        "/inventory/products/create",
        headers=ORIGIN_HDR,
        data={
            "sku": sku,
            "name": "Pack Demo Omnicanal",
            "price": "499.50",
            "currency": "MXN",
            "initial_stock": "10",
            "low_stock_threshold": "3",
        },
        follow_redirects=False,
    )
    assert r_prod.status_code == 303 and "saved=" in r_prod.headers["location"]

    r_plist = client.get("/api/v1/inventory/products")
    assert r_plist.status_code == 200
    prod = next(p for p in r_plist.json()["items"] if p["sku"] == sku)
    assert prod["stock_qty"] == 10 and prod["available_qty"] == 10

    # Orden pagada (descuenta 3 unidades del stock físico -> 7)
    r_ord1 = client.post(
        "/orders/create",
        headers=ORIGIN_HDR,
        data={
            "customer_name": "Cliente Orden Pagada",
            "customer_phone": "+524421001001",
            "customer_email": "pagada@e2e.test",
            "channel": "whatsapp",
            "product_id": str(prod["id"]),
            "quantity": "3",
            "shipping_cost": "0",
            "payment_method": "stripe",
            "initial_payment_status": "paid",
        },
        follow_redirects=False,
    )
    assert r_ord1.status_code == 303 and "saved=" in r_ord1.headers["location"]

    prod_after_paid = next(p for p in client.get("/api/v1/inventory/products").json()["items"] if p["sku"] == sku)
    assert prod_after_paid["stock_qty"] == 7 and prod_after_paid["available_qty"] == 7

    # Orden pendiente (reserva 2 unidades -> físico 7, reservado 2, disponible 5)
    r_ord2 = client.post(
        "/orders/create",
        headers=ORIGIN_HDR,
        data={
            "customer_name": "Cliente Orden Pendiente",
            "customer_phone": "+524421001002",
            "customer_email": "pendiente@e2e.test",
            "channel": "whatsapp",
            "product_id": str(prod["id"]),
            "quantity": "2",
            "shipping_cost": "50",
            "payment_method": "bank_transfer",
            "initial_payment_status": "pending",
        },
        follow_redirects=False,
    )
    assert r_ord2.status_code == 303 and "saved=" in r_ord2.headers["location"]

    prod_after_res = next(p for p in client.get("/api/v1/inventory/products").json()["items"] if p["sku"] == sku)
    assert prod_after_res["stock_qty"] == 7
    assert prod_after_res["reserved_qty"] == 2
    assert prod_after_res["available_qty"] == 5

    # Export CSV contador como Dueño -> 200 CSV con la orden
    r_csv = client.get("/api/v1/exports/accountant.csv")
    assert r_csv.status_code == 200
    assert "Cliente Orden Pagada" in r_csv.text

    # 3) Equipo y Accesos / RBAC: Dueño entra a todo, Agente bloqueado con 403 en módulos restringidos
    assert client.get("/team").status_code == 200
    assert client.get("/billing").status_code == 200
    assert client.get("/settings").status_code == 200

    _set_cookie(client, e2e_env["agent_a"]["cookie"])
    assert client.get("/inbox").status_code == 200
    assert client.get("/orders").status_code == 200
    assert client.get("/billing").status_code == 403
    assert client.get("/settings").status_code == 403
    assert client.get("/team").status_code == 403
    assert client.get("/agents").status_code == 403
    assert client.get("/api/v1/exports/accountant.csv").status_code == 403

    # 4) Pagos y Suscripción + Landing: cero menciones visibles a "14 días gratis" / prueba gratuita
    assert FREE_TRIAL_DAYS == 0
    _set_cookie(client, e2e_env["owner_a"]["cookie"])
    for url in ("/", "/signup", "/signup?plan=growth", "/billing"):
        html_low = client.get(url).text.lower()
        assert "14 días" not in html_low and "14 dias" not in html_low, f"Mención a 14 días en {url}"
        assert "prueba gratuita" not in html_low and "prueba gratis" not in html_low, f"Mención a prueba gratis en {url}"
        assert "free trial" not in html_low, f"Mención a free trial en {url}"

    landing_low = Path("landing/index.html").read_text(encoding="utf-8").lower()
    assert "14 días" not in landing_low and "prueba gratis" not in landing_low and "gratis" not in landing_low
