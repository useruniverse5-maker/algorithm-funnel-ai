"""
Pruebas de las 5 mejoras del panel Algorithm Soluciones:
1) Edición in-place en /knowledge + PUT/PATCH /api/v1/knowledge/{id} + refresco inmediato en IA
2) Sincronización bidireccional del botón de Control Humano en /inbox (header + panel derecho)
3) Eliminación de horarios hardcodeados en agendamiento (booking) del asistente IA
4) Validación de embudo activo en /funnels/test-trigger
5) Teléfono actualizado (+52 442 537 3030 / SPECIALIST_WHATSAPP_NUMBER) en /agents
"""
import asyncio
import secrets
from types import SimpleNamespace
from fastapi.testclient import TestClient
from app import agent as agent_mod, config as config_mod, database as db, main as app_main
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


def test_ai_booking_never_proposes_hardcoded_slots_and_asks_timezone():
    ag = agent_mod.build_agent("gemini-3.1-flash-lite")
    check_fn = ag._function_toolset.tools["check_call_slots"].function

    # Caso 1: tenant con valor legacy hardcodeado "10:30 AM, 4:30 PM, 6:30 PM" -> ignorado
    deps_legacy = agent_mod.AgentDependencies(
        tenant_config={
            "tenant_id": "t_booking",
            "company_name": "IronTruck",
            "timezone": "America/Mexico_City",
            "call_slots": "10:30 AM, 4:30 PM, 6:30 PM",
        },
        agent_config={"agent_name": "Closer IA"},
    )
    res_legacy = asyncio.run(check_fn(SimpleNamespace(deps=deps_legacy)))
    assert "10:30" not in res_legacy
    assert "4:30" not in res_legacy
    assert "6:30" not in res_legacy
    assert "zona horaria" in res_legacy.lower()
    assert "escalate_to_human=True" in res_legacy

    # Caso 2: tenant sin call_slots -> pide día, franja y zona horaria y escala a humano
    deps_empty = agent_mod.AgentDependencies(
        tenant_config={
            "tenant_id": "t_booking_2",
            "company_name": "Algorithm",
            "timezone": "Europe/Madrid",
            "call_slots": "",
        },
        agent_config={"agent_name": "Closer IA"},
    )
    res_empty = asyncio.run(check_fn(SimpleNamespace(deps=deps_empty)))
    assert "10:30" not in res_empty
    assert "Europe/Madrid" in res_empty
    assert "google calendar" in res_empty.lower()

    # Caso 3: tenant con integración real de Google Calendar
    deps_cal = agent_mod.AgentDependencies(
        tenant_config={
            "tenant_id": "t_booking_3",
            "company_name": "Algorithm",
            "timezone": "America/Mexico_City",
            "call_slots": "https://calendar.app.google/demo-slot",
        },
        agent_config={"agent_name": "Closer IA"},
    )
    res_cal = asyncio.run(check_fn(SimpleNamespace(deps=deps_cal)))
    assert "https://calendar.app.google/demo-slot" in res_cal


def test_five_panel_improvements_end_to_end():
    suffix = secrets.token_hex(4)
    created_tids: list[str] = []

    with TestClient(app_main.app, base_url="https://testserver") as client:
        try:
            owner_a_email = f"owner_five_a_{suffix}@empresa.test"
            tid_a, uid_a = client.portal.call(
                db.register_tenant_and_owner,
                f"Empresa Mejoras A {suffix}",
                owner_a_email,
                "Password2026!",
                "https://empresa-a.test",
                "local",
                "growth",
                "Dueño A",
                "",
                True,
                "active",
            )
            created_tids.append(tid_a)

            agent_a_email = f"agent_five_a_{suffix}@empresa.test"
            uid_agent_a = client.portal.call(
                db.create_team_user,
                tid_a,
                agent_a_email,
                "Agente A",
                "agent",
                "Password2026!",
                "local",
            )

            owner_b_email = f"owner_five_b_{suffix}@empresa.test"
            tid_b, uid_b = client.portal.call(
                db.register_tenant_and_owner,
                f"Empresa Mejoras B {suffix}",
                owner_b_email,
                "Password2026!",
                "",
                "local",
                "growth",
                "Dueño B",
                "",
                True,
                "active",
            )
            created_tids.append(tid_b)

            cookie_owner_a = create_session_token(uid_a, tid_a, owner_a_email, 1)
            cookie_agent_a = create_session_token(uid_agent_a, tid_a, agent_a_email, 1)
            cookie_owner_b = create_session_token(uid_b, tid_b, owner_b_email, 1)

            client.cookies.set(COOKIE_NAME, cookie_owner_a)

            # ------------------------------------------------------------------
            # 1) Base de Conocimiento: Editar in-place + PUT/PATCH + memoria IA
            # ------------------------------------------------------------------
            r_add = client.post(
                "/knowledge/add",
                headers=ORIGIN_HDR,
                data={
                    "title": "Tarifa Inicial",
                    "content": "Plan base en $1,000 MXN mensuales.",
                },
                follow_redirects=False,
            )
            assert r_add.status_code == 303
            docs = client.portal.call(db.get_knowledge_docs, tid_a)
            assert len(docs) == 1
            doc_id = docs[0]["id"]

            r_kb_page = client.get("/knowledge", follow_redirects=False)
            assert r_kb_page.status_code == 200
            assert f'data-edit-doc="{doc_id}"' in r_kb_page.text
            assert "Editar" in r_kb_page.text
            assert "Guardar cambios" in r_kb_page.text
            assert "Cancelar" in r_kb_page.text
            assert "Borrar" in r_kb_page.text

            # PATCH /api/v1/knowledge/{doc_id} actualiza en DB
            r_patch = client.patch(
                f"/api/v1/knowledge/{doc_id}",
                headers=ORIGIN_HDR,
                json={
                    "title": "Tarifa Actualizada 2026",
                    "content": "Plan Growth actualizado a $2,990 MXN con soporte prioritario.",
                },
            )
            assert r_patch.status_code == 200
            assert r_patch.json()["ok"] is True
            assert r_patch.json()["item"]["title"] == "Tarifa Actualizada 2026"

            # PUT /api/v1/knowledge/{doc_id} también funciona
            r_put = client.put(
                f"/api/v1/knowledge/{doc_id}",
                headers=ORIGIN_HDR,
                json={
                    "title": "Tarifa Definitiva 2026",
                    "content": "Plan Enterprise con implementación llave en mano garantizada.",
                },
            )
            assert r_put.status_code == 200
            assert r_put.json()["item"]["title"] == "Tarifa Definitiva 2026"

            # La memoria que consulta el agente de IA refleja el cambio de inmediato
            ag = agent_mod.build_agent("gemini-3.1-flash-lite")
            search_fn = ag._function_toolset.tools["search_company_knowledge"].function
            deps_a = agent_mod.AgentDependencies(
                tenant_config={"tenant_id": tid_a},
                agent_config={},
            )
            kb_result = client.portal.call(
                search_fn, SimpleNamespace(deps=deps_a), "Enterprise"
            )
            assert "Tarifa Definitiva 2026" in kb_result
            assert "llave en mano garantizada" in kb_result
            assert "Tarifa Inicial" not in kb_result

            # RBAC: Agente sin knowledge.edit recibe 403
            client.cookies.set(COOKIE_NAME, cookie_agent_a)
            assert (
                client.patch(
                    f"/api/v1/knowledge/{doc_id}",
                    headers=ORIGIN_HDR,
                    json={"title": "Hack", "content": "No permitido"},
                ).status_code
                == 403
            )

            # Anti-IDOR: Dueño de otra empresa recibe 404
            client.cookies.set(COOKIE_NAME, cookie_owner_b)
            assert (
                client.patch(
                    f"/api/v1/knowledge/{doc_id}",
                    headers=ORIGIN_HDR,
                    json={"title": "IDOR", "content": "Cross tenant"},
                ).status_code
                == 404
            )

            # Volver a Dueño A
            client.cookies.set(COOKIE_NAME, cookie_owner_a)

            # ------------------------------------------------------------------
            # 2) Inbox: Sincronización bidireccional del botón Control Humano
            # ------------------------------------------------------------------
            test_phone = "+524421998877"
            client.portal.call(
                db.save_message,
                tid_a,
                "whatsapp",
                test_phone,
                "Carlos Prospecto",
                "Cliente: Carlos Prospecto",
                "Hola, quiero agendar una demo.",
                "booking",
            )

            # Estado inicial: IA activa -> ambos controles muestran "Tomar control humano"
            r_ibx_ai = client.get("/inbox", follow_redirects=False)
            assert r_ibx_ai.status_code == 200
            assert 'data-paused="false"' in r_ibx_ai.text
            assert 'data-ai-toggle="takeover"' in r_ibx_ai.text
            assert "syncConversationControlUi" in r_ibx_ai.text
            assert 'class="ctx-control-wrap" data-paused="false"' in r_ibx_ai.text

            # Tomar control humano -> ambos controles (arriba y panel derecho) muestran "Devolver control a IA"
            r_tk = client.post(
                "/api/v1/inbox/takeover",
                headers=ORIGIN_HDR,
                json={"channel": "whatsapp", "user_phone": test_phone},
            )
            assert r_tk.status_code == 200

            r_ibx_human = client.get("/inbox", follow_redirects=False)
            assert r_ibx_human.status_code == 200
            assert 'class="thread-status-wrap" data-paused="true"' in r_ibx_human.text
            assert 'class="ctx-control-wrap" data-paused="true"' in r_ibx_human.text
            assert "Control humano activo" in r_ibx_human.text
            assert r_ibx_human.text.count('data-ai-toggle="resume"') >= 2
            assert 'data-ai-toggle="takeover"' not in r_ibx_human.text.split("<script>")[0]

            # Devolver control a IA -> ambos controles vuelven a "Tomar control humano"
            r_res = client.post(
                "/api/v1/inbox/resume",
                headers=ORIGIN_HDR,
                json={"channel": "whatsapp", "user_phone": test_phone},
            )
            assert r_res.status_code == 200
            r_ibx_back = client.get("/inbox", follow_redirects=False)
            assert 'class="thread-status-wrap" data-paused="false"' in r_ibx_back.text
            assert 'class="ctx-control-wrap" data-paused="false"' in r_ibx_back.text

            # ------------------------------------------------------------------
            # 4) Embudos Comerciales: validación si NO existe embudo activo
            # ------------------------------------------------------------------
            r_trig_empty = client.post(
                "/funnels/test-trigger",
                headers=ORIGIN_HDR,
                data={
                    "trigger_event": "google_lead_ad",
                    "prospect_name": "Sin Embudo",
                    "prospect_phone": "+524420001122",
                    "prospect_email": "sin@embudo.test",
                    "context_data": "Prueba sin embudo",
                },
                follow_redirects=False,
            )
            assert r_trig_empty.status_code == 303
            loc_err = r_trig_empty.headers["location"]
            assert "/funnels?error=" in loc_err
            assert "saved=" not in loc_err

            # Verificar que la alerta de error se renderiza en /funnels
            r_fun_err_page = client.get(loc_err, follow_redirects=False)
            assert r_fun_err_page.status_code == 200
            assert "No hay ningún embudo activo configurado para esta fuente" in r_fun_err_page.text

            # Crear embudo activo para google_lead_ad -> ahora SÍ dispara con ?saved=Embudo+disparado
            r_create_fun = client.post(
                "/funnels/create",
                headers=ORIGIN_HDR,
                data={
                    "funnel_name": "Embudo Google Ads Activo",
                    "trigger_event": "google_lead_ad",
                    "step1_wa_prompt": "Saluda al prospecto.",
                },
                follow_redirects=False,
            )
            assert r_create_fun.status_code == 303

            r_trig_ok = client.post(
                "/funnels/test-trigger",
                headers=ORIGIN_HDR,
                data={
                    "trigger_event": "google_lead_ad",
                    "prospect_name": "Con Embudo",
                    "prospect_phone": "+524420003344",
                    "prospect_email": "con@embudo.test",
                    "context_data": "Prueba válida",
                },
                follow_redirects=False,
            )
            assert r_trig_ok.status_code == 303
            assert r_trig_ok.headers["location"] == "/funnels?saved=Embudo+disparado"

            # ------------------------------------------------------------------
            # 5) /agents: botón "Conectar con especialista" usa +52 442 537 3030
            # ------------------------------------------------------------------
            assert config_mod.SPECIALIST_WHATSAPP_NUMBER == "524425373030"
            r_agents = client.get("/agents", follow_redirects=False)
            assert r_agents.status_code == 200
            assert "Conectar con especialista (+52 442 537 3030)" in r_agents.text
            assert "https://wa.me/524425373030?text=" in r_agents.text
            assert "525568910731" not in r_agents.text
        finally:
            client.portal.call(_cleanup, created_tids)
