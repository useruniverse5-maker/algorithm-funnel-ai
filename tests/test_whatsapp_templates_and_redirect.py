"""
Pruebas de:
1) Campo waba_id en canales WhatsApp (/agents, /agents/create, /agents/update, /api/v1/agents)
2) Módulo Plantillas WhatsApp (/templates, POST /templates/create) con Graph API mockeada
3) Validación anti-path-traversal de waba_id y normalización de nombres de plantilla
4) Redirect 301 en Caddyfile de /eliminacion-datos -> /eliminacion-de-datos
"""
import asyncio
import json
from pathlib import Path
import secrets
import httpx
from fastapi.testclient import TestClient
from app import channels, database as db, main as app_main
from app.core.deps import COOKIE_NAME
from app.security import create_session_token

ORIGIN_HDR = {"origin": "https://testserver"}


async def _cleanup(tids: list[str]) -> None:
    if not db._pool or not tids:
        return
    async with db._pool.acquire() as conn:
        for tid in tids:
            for tbl in (
                "user_sessions",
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


def test_waba_id_and_template_name_validation():
    assert channels.sanitize_waba_id("109876543210987") == "109876543210987"
    assert channels.sanitize_waba_id(" 12345678 ") == "12345678"
    assert channels.sanitize_waba_id("../me") == ""
    assert channels.sanitize_waba_id("1234/messages") == ""
    assert channels.sanitize_waba_id("abc123456") == ""
    assert channels.sanitize_waba_id("123") == ""
    assert channels.sanitize_waba_id("") == ""

    assert channels.normalize_template_name("Confirmacion Cita 2026!") == "confirmacion_cita_2026"
    assert channels.normalize_template_name("seguimiento-lead") == "seguimiento_lead"
    assert channels.normalize_template_name("!!!") == ""


def test_graph_api_whatsapp_templates_list_and_create_mocked():
    captured_requests: list[dict] = []

    def _handler(request: httpx.Request) -> httpx.Response:
        captured_requests.append(
            {
                "method": request.method,
                "url": str(request.url),
                "auth": request.headers.get("authorization"),
                "body": json.loads(request.content.decode("utf-8")) if request.content else None,
            }
        )
        if request.method == "GET":
            return httpx.Response(
                200,
                json={
                    "data": [
                        {
                            "id": "tpl_001",
                            "name": "bienvenida_algorithm",
                            "status": "APPROVED",
                            "category": "UTILITY",
                            "language": "es_MX",
                            "components": [
                                {"type": "BODY", "text": "Hola {{1}}, bienvenido a Algorithm Soluciones."}
                            ],
                        }
                    ]
                },
            )
        if request.method == "POST":
            return httpx.Response(
                200,
                json={"id": "tpl_002", "status": "PENDING", "category": "UTILITY"},
            )
        return httpx.Response(405, json={"error": {"message": "Method not allowed"}})

    async def _run():
        transport = httpx.MockTransport(_handler)
        async with httpx.AsyncClient(transport=transport) as mock_http:
            listed = await channels.list_whatsapp_templates(
                "109876543210987", "EAAG_fake_token", client=mock_http
            )
            assert listed["ok"] is True
            assert len(listed["items"]) == 1
            assert listed["items"][0]["name"] == "bienvenida_algorithm"
            assert listed["items"][0]["status"] == "APPROVED"
            assert "Algorithm Soluciones" in listed["items"][0]["body"]

            created = await channels.create_whatsapp_template(
                waba_id="109876543210987",
                access_token="EAAG_fake_token",
                name="Confirmacion Cita",
                category="UTILITY",
                language="es_MX",
                body_text="Hola {{1}}, confirmamos tu cita.",
                client=mock_http,
            )
            assert created["ok"] is True
            assert created["id"] == "tpl_002"
            assert created["name"] == "confirmacion_cita"
            assert created["status"] == "PENDING"

            # SSRF / path traversal blocked before hitting network
            bad = await channels.list_whatsapp_templates("../me", "EAAG_fake_token", client=mock_http)
            assert bad["ok"] is False

    asyncio.run(_run())
    assert len(captured_requests) == 2
    assert captured_requests[0]["method"] == "GET"
    assert "/109876543210987/message_templates" in captured_requests[0]["url"]
    assert captured_requests[0]["auth"] == "Bearer EAAG_fake_token"
    assert captured_requests[1]["method"] == "POST"
    assert captured_requests[1]["url"].endswith("/109876543210987/message_templates")
    assert captured_requests[1]["body"] == {
        "name": "confirmacion_cita",
        "category": "UTILITY",
        "language": "es_MX",
        "components": [{"type": "BODY", "text": "Hola {{1}}, confirmamos tu cita."}],
    }


def test_waba_id_and_templates_panel_end_to_end(monkeypatch):
    suffix = secrets.token_hex(4)
    created_tids: list[str] = []

    with TestClient(app_main.app, base_url="https://testserver") as client:
        try:
            # 1) Unauthenticated /templates -> 303 redirect to /login?next=/templates with no-store
            r_anon = client.get("/templates", follow_redirects=False)
            assert r_anon.status_code == 303
            assert r_anon.headers.get("location") == "/login?next=/templates"
            assert "no-store" in (r_anon.headers.get("cache-control") or "").lower()

            owner_email = f"owner_tpl_{suffix}@empresa.test"
            tid, uid_owner = client.portal.call(
                db.register_tenant_and_owner,
                f"Empresa Templates {suffix}",
                owner_email,
                "Password2026!",
                "",
                "local",
                "growth",
                "Dueño Templates",
                "",
                True,
                "active",
            )
            created_tids.append(tid)

            agent_email = f"agent_tpl_{suffix}@empresa.test"
            uid_agent = client.portal.call(
                db.create_team_user,
                tid,
                agent_email,
                "Agente Sin Permiso",
                "agent",
                "Password2026!",
                "local",
            )

            unpaid_email = f"unpaid_tpl_{suffix}@empresa.test"
            tid_unpaid, uid_unpaid = client.portal.call(
                db.register_tenant_and_owner,
                f"Empresa Unpaid {suffix}",
                unpaid_email,
                "Password2026!",
                "",
                "local",
                "starter",
                "Dueño Sin Plan",
                "",
                True,
                "inactive",
            )
            created_tids.append(tid_unpaid)

            cookie_owner = create_session_token(uid_owner, tid, owner_email, 1)
            cookie_agent = create_session_token(uid_agent, tid, agent_email, 1)
            cookie_unpaid = create_session_token(uid_unpaid, tid_unpaid, unpaid_email, 1)

            client.cookies.set(COOKIE_NAME, cookie_owner)

            # 2) Reject non-numeric WABA ID on /agents/create
            r_bad_waba = client.post(
                "/agents/create",
                headers=ORIGIN_HDR,
                data={
                    "agent_name": "WhatsApp Malo",
                    "channel": "whatsapp",
                    "channel_account_id": f"999000{suffix}",
                    "waba_id": "../evil",
                    "access_token": "tok_test_123",
                    "system_instructions": "Atiende clientes",
                },
                follow_redirects=False,
            )
            assert r_bad_waba.status_code == 303
            assert "error=" in (r_bad_waba.headers.get("location") or "")

            # 3) Create WhatsApp agent with valid waba_id
            phone_id = f"100200300{secrets.randbelow(9000) + 1000}"
            r_create = client.post(
                "/agents/create",
                headers=ORIGIN_HDR,
                data={
                    "agent_name": "WhatsApp Principal",
                    "channel": "whatsapp",
                    "channel_account_id": phone_id,
                    "waba_id": "109876543210987",
                    "access_token": "EAAG_test_token_123",
                    "system_instructions": "Atiende y califica prospectos.",
                },
                follow_redirects=False,
            )
            assert r_create.status_code == 303
            assert "saved=" in (r_create.headers.get("location") or "")

            agents = client.portal.call(db.list_tenant_agents, tid)
            wa_agent = next(a for a in agents if a["channel"] == "whatsapp")
            assert wa_agent["waba_id"] == "109876543210987"

            # Verify /agents page renders waba_id and sidebar link to /templates
            r_agents = client.get("/agents", follow_redirects=False)
            assert r_agents.status_code == 200
            assert "109876543210987" in r_agents.text
            assert 'href="/templates"' in r_agents.text
            assert "Plantillas WhatsApp" in r_agents.text

            # 4) Update waba_id via POST /agents/update
            r_upd = client.post(
                "/agents/update",
                headers=ORIGIN_HDR,
                data={
                    "agent_id": str(wa_agent["id"]),
                    "agent_name": "WhatsApp Principal",
                    "channel_account_id": phone_id,
                    "waba_id": "209876543210988",
                    "access_token": "",
                    "system_instructions": "Atiende y califica prospectos.",
                },
                follow_redirects=False,
            )
            assert r_upd.status_code == 303
            assert "saved=" in (r_upd.headers.get("location") or "")
            updated_agent = client.portal.call(db.get_agent_by_id, tid, wa_agent["id"])
            assert updated_agent["waba_id"] == "209876543210988"

            # 5) Mock Meta Graph API for /templates GET & POST
            list_calls: list[tuple[str, str]] = []
            create_calls: list[dict] = []

            async def _fake_list(waba_id: str, access_token: str, limit: int = 50, client=None):
                list_calls.append((waba_id, access_token))
                return {
                    "ok": True,
                    "status_code": 200,
                    "detail": "ok",
                    "items": [
                        {
                            "id": "tpl_live_1",
                            "name": "confirmacion_pedido",
                            "status": "APPROVED",
                            "category": "UTILITY",
                            "language": "es_MX",
                            "body": "Tu pedido {{1}} ha sido confirmado.",
                        },
                        {
                            "id": "tpl_live_2",
                            "name": "promo_verano",
                            "status": "PENDING",
                            "category": "MARKETING",
                            "language": "es",
                            "body": "Aprovecha 20% de descuento esta semana.",
                        },
                    ],
                }

            async def _fake_create(
                waba_id: str,
                access_token: str,
                name: str,
                category: str,
                language: str,
                body_text: str,
                client=None,
            ):
                create_calls.append(
                    {
                        "waba_id": waba_id,
                        "name": name,
                        "category": category,
                        "language": language,
                        "body_text": body_text,
                    }
                )
                if name == "error_meta":
                    return {
                        "ok": False,
                        "status_code": 400,
                        "detail": "Template name already exists in Meta.",
                    }
                return {
                    "ok": True,
                    "status_code": 200,
                    "id": "tpl_new_99",
                    "name": channels.normalize_template_name(name),
                    "status": "PENDING",
                    "category": category,
                    "language": language,
                    "detail": "created",
                }

            monkeypatch.setattr(app_main, "list_whatsapp_templates", _fake_list)
            monkeypatch.setattr(app_main, "create_whatsapp_template", _fake_create)

            r_tpl = client.get("/templates", follow_redirects=False)
            assert r_tpl.status_code == 200
            assert "no-store" in (r_tpl.headers.get("cache-control") or "").lower()
            assert "confirmacion_pedido" in r_tpl.text
            assert "promo_verano" in r_tpl.text
            assert "Aprobada" in r_tpl.text
            assert "En revisión" in r_tpl.text
            assert "Refrescar" in r_tpl.text
            assert list_calls == [("209876543210988", "EAAG_test_token_123")]

            # Create template happy path
            r_tpl_create = client.post(
                "/templates/create",
                headers=ORIGIN_HDR,
                data={
                    "agent_id": str(wa_agent["id"]),
                    "name": "recordatorio_cita",
                    "category": "UTILITY",
                    "language": "es_MX",
                    "body_text": "Hola {{1}}, te recordamos tu cita mañana.",
                },
                follow_redirects=False,
            )
            assert r_tpl_create.status_code == 303
            loc_ok = r_tpl_create.headers.get("location") or ""
            assert loc_ok.startswith(f"/templates?agent_id={wa_agent['id']}&saved=")
            assert len(create_calls) == 1
            assert create_calls[0]["waba_id"] == "209876543210988"
            assert create_calls[0]["name"] == "recordatorio_cita"

            # Create template Meta error path
            r_tpl_err = client.post(
                "/templates/create",
                headers=ORIGIN_HDR,
                data={
                    "agent_id": str(wa_agent["id"]),
                    "name": "error_meta",
                    "category": "UTILITY",
                    "language": "es_MX",
                    "body_text": "Cuerpo de prueba",
                },
                follow_redirects=False,
            )
            assert r_tpl_err.status_code == 303
            assert "&error=" in (r_tpl_err.headers.get("location") or "")

            # 6) RBAC: agent role cannot access /templates or POST /templates/create
            client.cookies.set(COOKIE_NAME, cookie_agent)
            assert client.get("/templates", follow_redirects=False).status_code == 403
            assert (
                client.post(
                    "/templates/create",
                    headers=ORIGIN_HDR,
                    data={
                        "agent_id": str(wa_agent["id"]),
                        "name": "no_autorizado",
                        "category": "UTILITY",
                        "language": "es_MX",
                        "body_text": "No debe pasar",
                    },
                    follow_redirects=False,
                ).status_code
                == 403
            )

            # 7) Paywall: inactive subscription redirected to /billing on POST /templates/create
            client.cookies.set(COOKIE_NAME, cookie_unpaid)
            r_paywall = client.post(
                "/templates/create",
                headers=ORIGIN_HDR,
                data={
                    "agent_id": "0",
                    "name": "plan_inactivo",
                    "category": "UTILITY",
                    "language": "es_MX",
                    "body_text": "No debe pasar sin plan",
                },
                follow_redirects=False,
            )
            assert r_paywall.status_code == 303
            assert (r_paywall.headers.get("location") or "").startswith("/billing?error=")
        finally:
            client.portal.call(_cleanup, created_tids)


def test_caddyfile_has_301_redirect_for_eliminacion_datos():
    caddy_text = (Path(__file__).resolve().parent.parent / "Caddyfile").read_text(encoding="utf-8")
    assert "@legal_eliminacion_alias" in caddy_text
    assert "path /eliminacion-datos" in caddy_text
    assert "redir * /eliminacion-de-datos 301" in caddy_text
    assert "path /eliminacion-de-datos" in caddy_text


def test_inbox_reply_surfaces_meta_rejection_alert_and_error_classification(monkeypatch):
    # 1) Generic Meta code 10 (asset permission error) must NOT be mislabeled as 24h window expired
    err_perm = channels._classify_meta_error(
        400,
        json.dumps(
            {
                "error": {
                    "message": "(#10) Viewer cannot access the provided Paid Message Account 1549375670366820",
                    "code": 10,
                    "type": "OAuthException",
                }
            }
        ),
    )
    assert err_perm["ok"] is False
    assert err_perm["window_expired"] is False
    assert "Paid Message Account" in err_perm["detail"]

    # 2) Subcode 2018278 / code 131047 must still be classified as 24h window expired
    err_24h = channels._classify_meta_error(
        400,
        json.dumps(
            {
                "error": {
                    "message": "Re-engagement message",
                    "code": 131047,
                }
            }
        ),
    )
    assert err_24h["window_expired"] is True

    # 3) /inbox/reply shows visible red error alert when Meta rejects outbound message
    suffix = secrets.token_hex(4)
    created_tids: list[str] = []

    with TestClient(app_main.app, base_url="https://testserver") as client:
        try:
            owner_email = f"owner_inbox_err_{suffix}@empresa.test"
            tid, uid_owner = client.portal.call(
                db.register_tenant_and_owner,
                f"Empresa Inbox Err {suffix}",
                owner_email,
                "Password2026!",
                "",
                "local",
                "growth",
                "Dueño Inbox",
                "",
                True,
                "active",
            )
            created_tids.append(tid)
            client.cookies.set(COOKIE_NAME, create_session_token(uid_owner, tid, owner_email, 1))

            async def _fake_send_fail(tenant_id, channel, recipient_id, text):
                return {
                    "ok": False,
                    "status_code": 403,
                    "error_code": 131005,
                    "window_expired": False,
                    "detail": "(#131005) Access denied",
                }

            monkeypatch.setattr(app_main, "send_outbound_message", _fake_send_fail)
            r_fail = client.post(
                "/inbox/reply",
                headers=ORIGIN_HDR,
                data={
                    "channel": "whatsapp",
                    "user_phone": "5214442603601",
                    "reply_text": "Hola, confirmando seguimiento.",
                },
                follow_redirects=False,
            )
            assert r_fail.status_code == 303
            loc_fail = r_fail.headers.get("location") or ""
            assert loc_fail.startswith("/inbox?error=")
            assert "131005" in loc_fail

            r_inbox_err = client.get(loc_fail, follow_redirects=False)
            assert r_inbox_err.status_code == 200
            assert "No se pudo entregar en WhatsApp" in r_inbox_err.text
            assert "(#131005) Access denied" in r_inbox_err.text

            async def _fake_send_ok(tenant_id, channel, recipient_id, text):
                return {"ok": True, "status_code": 200, "window_expired": False, "detail": "sent"}

            monkeypatch.setattr(app_main, "send_outbound_message", _fake_send_ok)
            r_ok = client.post(
                "/inbox/reply",
                headers=ORIGIN_HDR,
                data={
                    "channel": "whatsapp",
                    "user_phone": "5214442603601",
                    "reply_text": "Segundo intento exitoso.",
                },
                follow_redirects=False,
            )
            assert r_ok.status_code == 303
            assert r_ok.headers.get("location") == "/inbox"
        finally:
            client.portal.call(_cleanup, created_tids)
