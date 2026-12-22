"""
Pruebas E2E reales para canales Meta (Instagram DM y Facebook Messenger),
Google Ads Lead Form Extensions, atribución UTM/gclid en Chat Web y Ads Analyst.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import secrets
from types import SimpleNamespace
from fastapi.testclient import TestClient
import pytest

from app import (
    agent as agent_mod,
    channels as channels_mod,
    database as db,
    main as app_main,
    processor,
    redis_client,
)
from app.core.deps import COOKIE_NAME
from app.schemas import SupportDecision
from app.security import create_session_token

ORIGIN_HDR = {"origin": "http://testserver"}


async def _cleanup_tenants(tenant_ids: list[str]) -> None:
    if not db._pool or not tenant_ids:
        return
    async with db._pool.acquire() as conn:
        for tid in tenant_ids:
            for tbl in (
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
            for pattern in (f"ai_paused:{tid}:*", f"ratelimit:{tid}:*"):
                keys = await redis_client._redis_client.keys(pattern)
                if keys:
                    await redis_client._redis_client.delete(*keys)


def _sign_meta(raw_body: bytes, secret: str) -> str:
    digest = hmac.new(secret.encode("utf-8"), raw_body, hashlib.sha256).hexdigest()
    return f"sha256={digest}"


def _auth(client: TestClient, cookie_val: str) -> None:
    client.cookies.clear()
    client.cookies.set(COOKIE_NAME, cookie_val)


@pytest.fixture(scope="module")
def omni_env():
    with TestClient(app_main.app) as client:
        assert client.portal is not None
        suffix = secrets.token_hex(4)
        created_tids: list[str] = []

        async def _setup():
            tid_a, owner_a_id = await db.register_tenant_and_owner(
                company_name=f"Omni Alpha {suffix}",
                email=f"omni_a_{suffix}@e2e.test",
                password="Password2026!",
                plan_tier="agency",
                subscription_status="active",
                onboarding_completed=True,
                full_name="Valentina Directora",
            )
            created_tids.append(tid_a)

            tid_b, owner_b_id = await db.register_tenant_and_owner(
                company_name=f"Omni Beta {suffix}",
                email=f"omni_b_{suffix}@e2e.test",
                password="Password2026!",
                plan_tier="agency",
                subscription_status="active",
                onboarding_completed=True,
                full_name="Carlos Beta",
            )
            created_tids.append(tid_b)

            ig_id_a = f"ig_biz_{suffix}_a"
            fb_id_a = f"fb_page_{suffix}_a"
            await db.create_agent(
                tid_a,
                "Asistente Instagram Alpha",
                "instagram",
                ig_id_a,
                f"EAAG_IG_TOKEN_{suffix}",
                "Atiende consultas de Instagram DM y registra leads en CRM.",
            )
            await db.create_agent(
                tid_a,
                "Asistente Messenger Alpha",
                "messenger",
                fb_id_a,
                f"EAAG_FB_TOKEN_{suffix}",
                "Atiende consultas de Facebook Messenger y registra leads en CRM.",
            )
            await db.create_agent(
                tid_a,
                "Chat Web Alpha",
                "web_widget",
                "",
                "",
                "Atiende visitantes web y califica oportunidades.",
            )
            await db.create_funnel(
                tenant_id=tid_a,
                funnel_name="Embudo Google Ads Inmediato",
                trigger_event="google_lead_ad",
                step1_wa_prompt="Saluda al prospecto de Google Ads y confirma horario de llamada.",
                step2_delay_mins=30,
                step2_email_subject="Propuesta solicitada",
                step2_email_prompt="Envía resumen ejecutivo.",
                step3_delay_mins=1440,
                step3_wa_prompt="Seguimiento final.",
                step3_send_sms=False,
                step3_sms_prompt="",
                sync_meta_retargeting=False,
            )

            tenant_a = await db.get_tenant_by_id(tid_a)
            return {
                "suffix": suffix,
                "tid_a": tid_a,
                "tid_b": tid_b,
                "ig_id_a": ig_id_a,
                "fb_id_a": fb_id_a,
                "lead_key_a": tenant_a["webhook_lead_key"],
                "owner_a": {
                    "id": owner_a_id,
                    "cookie": create_session_token(owner_a_id, tid_a, f"omni_a_{suffix}@e2e.test", 1),
                },
                "owner_b": {
                    "id": owner_b_id,
                    "cookie": create_session_token(owner_b_id, tid_b, f"omni_b_{suffix}@e2e.test", 1),
                },
            }

        env = client.portal.call(_setup)
        env["client"] = client
        try:
            yield env
        finally:
            client.portal.call(_cleanup_tenants, created_tids)


def test_instagram_dm_signed_e2e_inbox_crm_takeover_and_isolation(omni_env, monkeypatch):
    client: TestClient = omni_env["client"]
    suffix = omni_env["suffix"]
    tid_a = omni_env["tid_a"]
    ig_id_a = omni_env["ig_id_a"]
    secret = f"meta_app_secret_{suffix}"

    monkeypatch.setattr(app_main, "APP_SECRET", secret)

    # Forzar ejecución inline (sin worker externo) y capturar llamadas a Graph API
    async def fake_enqueue(_job):
        return False

    outbound_calls: list[dict] = []

    class FakeResp:
        def __init__(self, status_code: int, text: str):
            self.status_code = status_code
            self.text = text

    class FakeHttp:
        async def post(self, url, json=None, headers=None):
            outbound_calls.append({"url": url, "json": json, "headers": headers})
            return FakeResp(200, '{"message_id": "m_ig_ok"}')

    async def fake_run_agent(prompt: str, deps):
        await db.save_lead(
            tenant_id=deps.tenant_config["tenant_id"],
            channel=deps.channel,
            user_phone=deps.user_id,
            client_name="Camila Instagram",
            service_needed="Campaña Instagram + CRM",
            project_goal=prompt[:200],
        )
        return SupportDecision(
            reply_text=f"Hola desde {deps.agent_config['agent_name']} ({deps.channel})",
            intent="sales_inquiry",
            escalate_to_human=False,
            confidence_score=0.96,
        )

    monkeypatch.setattr(app_main, "enqueue_job", fake_enqueue)
    monkeypatch.setattr(processor, "_http_client", FakeHttp())
    monkeypatch.setattr(processor, "_run_agent_with_fallback", fake_run_agent)

    ig_sender = f"ig_psid_{suffix}"
    payload = {
        "object": "instagram",
        "entry": [
            {
                "id": ig_id_a,
                "messaging": [
                    {
                        "sender": {"id": ig_sender},
                        "recipient": {"id": ig_id_a},
                        "message": {
                            "mid": f"mid.ig.signed.{suffix}",
                            "text": "Hola, quiero cotizar CRM y campañas desde Instagram",
                        },
                    }
                ],
            }
        ],
    }
    raw = json.dumps(payload).encode("utf-8")

    # 1) Firma HMAC inválida -> 401
    r_bad = client.post(
        "/webhook",
        content=raw,
        headers={"Content-Type": "application/json", "X-Hub-Signature-256": "sha256=invalida"},
    )
    assert r_bad.status_code == 401

    # 2) Firma HMAC válida -> procesado y enrutado a Tenant A por ig_account_id
    r_ok = client.post(
        "/webhook",
        content=raw,
        headers={
            "Content-Type": "application/json",
            "X-Hub-Signature-256": _sign_meta(raw, secret),
        },
    )
    assert r_ok.status_code == 200
    assert r_ok.json()["events_processed"] == 1

    # Verifica envío saliente Graph API con el IG Account ID y token correcto
    assert len(outbound_calls) == 1
    assert f"/{ig_id_a}/messages" in outbound_calls[0]["url"]
    assert outbound_calls[0]["json"]["recipient"]["id"] == ig_sender
    assert f"EAAG_IG_TOKEN_{suffix}" in outbound_calls[0]["headers"]["Authorization"]

    # 3) Verificar visibilidad en /inbox (filtro IG), /api/v1/inbox y /crm (canal instagram)
    _auth(client, omni_env["owner_a"]["cookie"])
    ibx_html = client.get("/inbox")
    assert ibx_html.status_code == 200
    assert 'data-filter="instagram"' in ibx_html.text
    assert ig_sender in ibx_html.text

    ibx_data = client.get("/api/v1/inbox").json()
    ig_convs = [c for c in ibx_data["conversations"] if c["channel"] == "instagram" and c["user_phone"] == ig_sender]
    assert len(ig_convs) == 1
    assert any("Asistente Instagram Alpha" in m["content"] for m in ig_convs[0]["messages"])

    crm_ig = client.get("/api/v1/leads?channel=instagram").json()["items"]
    assert any(l["user_phone"] == ig_sender and l["channel"] == "instagram" for l in crm_ig)

    # 4) Control humano: takeover pausa IA y resume devuelve control
    r_take = client.post(
        "/api/v1/inbox/takeover",
        headers=ORIGIN_HDR,
        json={"channel": "instagram", "user_phone": ig_sender},
    )
    assert r_take.status_code == 200
    assert client.portal.call(processor.is_ai_paused, tid_a, "instagram", ig_sender) is True

    r_res = client.post(
        "/api/v1/inbox/resume",
        headers=ORIGIN_HDR,
        json={"channel": "instagram", "user_phone": ig_sender},
    )
    assert r_res.status_code == 200
    assert client.portal.call(processor.is_ai_paused, tid_a, "instagram", ig_sender) is False

    # 5) Aislamiento cross-tenant: Tenant B jamás ve conversación ni lead de Tenant A
    _auth(client, omni_env["owner_b"]["cookie"])
    ibx_b = client.get("/api/v1/inbox").json()
    assert not any(c["user_phone"] == ig_sender for c in ibx_b["conversations"])
    leads_b = client.get("/api/v1/leads").json()["items"]
    assert not any(l["user_phone"] == ig_sender for l in leads_b)

    # 6) IG Account ID desconocido nunca cae al tenant 'algorithm'
    unknown_agent = client.portal.call(db.resolve_agent_for_webhook, "instagram", f"ig_unknown_{suffix}")
    assert unknown_agent is None


def test_messenger_signed_e2e_inbox_crm_takeover_and_24h_window(omni_env, monkeypatch):
    client: TestClient = omni_env["client"]
    suffix = omni_env["suffix"]
    tid_a = omni_env["tid_a"]
    fb_id_a = omni_env["fb_id_a"]
    secret = f"meta_fb_secret_{suffix}"

    monkeypatch.setattr(app_main, "APP_SECRET", secret)

    async def fake_enqueue(_job):
        return False

    outbound_calls: list[dict] = []

    class FakeResp:
        def __init__(self, status_code: int, text: str):
            self.status_code = status_code
            self.text = text

    class FakeHttp:
        async def post(self, url, json=None, headers=None):
            outbound_calls.append({"url": url, "json": json, "headers": headers})
            return FakeResp(200, '{"message_id": "m_fb_ok"}')

    async def fake_run_agent(prompt: str, deps):
        await db.save_lead(
            tenant_id=deps.tenant_config["tenant_id"],
            channel=deps.channel,
            user_phone=deps.user_id,
            client_name="Luis Messenger",
            service_needed="Implementación Messenger",
            project_goal=prompt[:200],
        )
        return SupportDecision(
            reply_text=f"Respuesta {deps.agent_config['agent_name']} ({deps.channel})",
            intent="sales_inquiry",
            escalate_to_human=False,
            confidence_score=0.94,
        )

    monkeypatch.setattr(app_main, "enqueue_job", fake_enqueue)
    monkeypatch.setattr(processor, "_http_client", FakeHttp())
    monkeypatch.setattr(processor, "_run_agent_with_fallback", fake_run_agent)

    fb_sender = f"fb_psid_{suffix}"
    payload = {
        "object": "page",
        "entry": [
            {
                "id": fb_id_a,
                "messaging": [
                    {
                        "sender": {"id": fb_sender},
                        "recipient": {"id": fb_id_a},
                        "message": {
                            "mid": f"mid.fb.signed.{suffix}",
                            "text": "Buenas tardes, busco información de planes por Facebook Messenger",
                        },
                    }
                ],
            }
        ],
    }
    raw = json.dumps(payload).encode("utf-8")

    r_ok = client.post(
        "/webhook",
        content=raw,
        headers={
            "Content-Type": "application/json",
            "X-Hub-Signature-256": _sign_meta(raw, secret),
        },
    )
    assert r_ok.status_code == 200
    assert len(outbound_calls) == 1
    assert f"/{fb_id_a}/messages" in outbound_calls[0]["url"]
    assert f"EAAG_FB_TOKEN_{suffix}" in outbound_calls[0]["headers"]["Authorization"]

    _auth(client, omni_env["owner_a"]["cookie"])
    ibx_html = client.get("/inbox")
    assert 'data-filter="messenger"' in ibx_html.text
    assert fb_sender in ibx_html.text

    crm_fb = client.get("/api/v1/leads?channel=messenger").json()["items"]
    assert any(l["user_phone"] == fb_sender and l["channel"] == "messenger" for l in crm_fb)

    # Control humano + aislamiento cross-tenant
    assert client.post(
        "/api/v1/inbox/takeover",
        headers=ORIGIN_HDR,
        json={"channel": "messenger", "user_phone": fb_sender},
    ).status_code == 200
    assert client.portal.call(processor.is_ai_paused, tid_a, "messenger", fb_sender) is True

    _auth(client, omni_env["owner_b"]["cookie"])
    assert not any(c["user_phone"] == fb_sender for c in client.get("/api/v1/inbox").json()["conversations"])
    assert not any(l["user_phone"] == fb_sender for l in client.get("/api/v1/leads").json()["items"])

    # Manejo limpio de ventana de 24h expirada en Graph API
    class Fake24hHttp:
        async def post(self, url, **kwargs):
            return FakeResp(
                400,
                json.dumps(
                    {
                        "error": {
                            "message": "(#10) This message is sent outside of allowed window.",
                            "code": 10,
                            "error_subcode": 2018278,
                        }
                    }
                ),
            )

    res_24h = client.portal.call(
        channels_mod.send_channel_reply,
        "messenger",
        fb_sender,
        "Seguimiento tardío",
        fb_id_a,
        "token_test",
        Fake24hHttp(),
    )
    assert res_24h["ok"] is False
    assert res_24h["window_expired"] is True
    assert "24h" in res_24h["detail"]


def test_google_ads_lead_form_webhook_custom_key_funnel_and_crm(omni_env):
    client: TestClient = omni_env["client"]
    suffix = omni_env["suffix"]
    tid_a = omni_env["tid_a"]

    # 1) Configurar google_key personalizada en /settings
    _auth(client, omni_env["owner_a"]["cookie"])
    custom_key = f"gads_key_{suffix}_secure"
    r_key = client.post(
        "/settings/lead-key",
        headers=ORIGIN_HDR,
        data={"google_key": custom_key},
        follow_redirects=False,
    )
    assert r_key.status_code == 303
    settings_html = client.get("/settings").text
    assert f"/webhooks/google-ads/{tid_a}" in settings_html
    assert custom_key in settings_html

    lead_phone = f"+52442555{suffix[:4]}"
    gcl_val = f"CjwKCAiA_test_gclid_{suffix}"
    gads_payload = {
        "lead_id": f"gads_lead_{suffix}",
        "api_version": "1.0",
        "form_id": 99887766,
        "campaign_id": 1122334455,
        "campaign_name": "Busqueda CRM Queretaro",
        "gcl_id": gcl_val,
        "google_key": "llave_incorrecta",
        "user_column_data": [
            {"column_id": "FULL_NAME", "string_value": "Sofía Google Ads"},
            {"column_id": "PHONE_NUMBER", "string_value": lead_phone},
            {"column_id": "EMAIL", "string_value": f"sofia_{suffix}@empresa.mx"},
        ],
    }

    # 2) Rechazo con google_key inválida -> 401
    r_bad = client.post(f"/webhooks/google-ads/{tid_a}", json=gads_payload)
    assert r_bad.status_code == 401

    # 3) Envío válido con google_key correcta -> crea lead, conversación y dispara embudo
    gads_payload["google_key"] = custom_key
    r_ok = client.post(f"/webhooks/google-ads/{tid_a}", json=gads_payload)
    assert r_ok.status_code == 200
    body = r_ok.json()
    assert body["source"] == "google_ads"
    assert body["campaign"] == "Busqueda CRM Queretaro"
    assert body["gclid"] == gcl_val
    assert body["funnels_triggered"] >= 1

    # 4) Visible en /crm (con campaña, utm_source y gclid) y en /inbox
    _auth(client, omni_env["owner_a"]["cookie"])
    crm_items = client.get("/api/v1/leads?channel=google_ads").json()["items"]
    matched = [l for l in crm_items if l["user_phone"] == lead_phone]
    assert len(matched) == 1
    assert matched[0]["utm_source"] == "google_ads"
    assert matched[0]["utm_campaign"] == "Busqueda CRM Queretaro"
    assert matched[0]["gclid"] == gcl_val
    assert matched[0]["funnel"] is not None
    assert "Google Ads" in matched[0]["funnel"]["funnel_name"]

    ibx_convs = client.get("/api/v1/inbox").json()["conversations"]
    assert any(c["channel"] == "google_ads" and c["user_phone"] == lead_phone for c in ibx_convs)

    # 5) Aislamiento: Tenant B no ve el lead de Google Ads de Tenant A
    _auth(client, omni_env["owner_b"]["cookie"])
    assert not any(l["user_phone"] == lead_phone for l in client.get("/api/v1/leads").json()["items"])


def test_web_widget_utm_gclid_attribution_and_ads_analyst_guard(omni_env, monkeypatch):
    client: TestClient = omni_env["client"]
    suffix = omni_env["suffix"]
    tid_a = omni_env["tid_a"]

    # 1) /widget.js incluye captura automática de utm_source, utm_campaign y gclid
    r_js = client.get(f"/widget.js?tenant={tid_a}")
    assert r_js.status_code == 200
    assert "utm_source" in r_js.text
    assert "utm_campaign" in r_js.text
    assert "gclid" in r_js.text

    async def fake_run_agent(_prompt, deps):
        return SupportDecision(
            reply_text="Gracias por escribir desde la web.",
            intent="sales_inquiry",
            escalate_to_human=False,
            confidence_score=0.95,
        )

    monkeypatch.setattr(processor, "_run_agent_with_fallback", fake_run_agent)

    visitor_id = f"web_vis_{suffix}"
    gcl_web = f"EAIaIQobChMI_{suffix}"
    r_chat = client.post(
        "/api/widget/chat",
        json={
            "tenant_id": tid_a,
            "visitor_id": visitor_id,
            "visitor_name": "Ricardo Web Ads",
            "text": "Vi su anuncio en Google y quiero una demo del CRM",
            "utm_source": "google",
            "utm_medium": "cpc",
            "utm_campaign": "Search_Growth_OS_MX",
            "gclid": gcl_web,
        },
    )
    assert r_chat.status_code == 200

    # Verificar persistencia de atribución en CRM y CSV
    _auth(client, omni_env["owner_a"]["cookie"])
    web_leads = [
        l for l in client.get("/api/v1/leads?channel=web_widget").json()["items"]
        if l["user_phone"] == visitor_id
    ]
    assert len(web_leads) == 1
    assert web_leads[0]["utm_source"] == "google"
    assert web_leads[0]["utm_campaign"] == "Search_Growth_OS_MX"
    assert web_leads[0]["gclid"] == gcl_web

    csv_text = client.get("/api/v1/leads/export.csv").text
    assert "Search_Growth_OS_MX" in csv_text
    assert gcl_web in csv_text

    # 2) Ads Analyst: funciona para usuarios autorizados del panel y 100% bloqueado en chats externos
    async def fake_fetch_ads(ad_account_id, access_token, date_preset="yesterday"):
        return f"- Campaña Ventas ({date_preset}): Gasto $480 | CTR 2.9% | CPL $8.20"

    monkeypatch.setattr(agent_mod, "fetch_meta_ads_summary", fake_fetch_ads)
    from app.api.v1 import router as api_v1_router_mod
    monkeypatch.setattr(api_v1_router_mod, "fetch_meta_ads_summary", fake_fetch_ads)

    # Autorizado en panel -> 200 con métricas
    r_ads = client.get("/api/v1/ads/summary?date_preset=last_7d")
    assert r_ads.status_code == 200
    assert "Campaña Ventas (last_7d)" in r_ads.json()["summary"]

    # Bloqueado en canales externos de clientes (whatsapp, instagram, messenger, web_widget)
    ag = agent_mod.build_agent("gemini-2.5-flash")
    ads_tool = ag._function_toolset.tools["analyze_meta_ads_campaigns"].function
    for ext_ch in ("whatsapp", "instagram", "messenger", "web_widget"):
        deps = agent_mod.AgentDependencies(
            tenant_config={"tenant_id": tid_a, "meta_ad_account_id": "act_999", "ads_access_token": "tok"},
            agent_config={"agent_name": "Bot", "channel": ext_ch},
            channel=ext_ch,
            user_id="ext_user",
        )
        res = client.portal.call(ads_tool, SimpleNamespace(deps=deps), "yesterday")
        assert "ACCESO RESTRINGIDO" in res
        assert "480" not in res
