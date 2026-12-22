"""
Pruebas integrales para la sección dedicada /crm (CRM & Pipeline):
carga de vista, KPIs, Kanban drag & drop / cambio de etapa preservando notas,
filtros (búsqueda, canal, estado, atención IA/Escalado/Humano, asesor),
creación manual, exportación CSV con RBAC/anti-inyección y aislamiento cross-tenant.
"""
import secrets
from fastapi.testclient import TestClient
import pytest
from app import database as db, main as app_main, processor, redis_client
from app.core.deps import COOKIE_NAME
from app.security import create_session_token

ORIGIN_HDR = {"origin": "http://testserver"}


async def _cleanup_crm_tenants(tenant_ids: list[str]) -> None:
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


@pytest.fixture(scope="module")
def crm_env():
    with TestClient(app_main.app) as client:
        assert client.portal is not None
        suffix = secrets.token_hex(4)
        created_tids: list[str] = []

        async def _setup():
            tid_a, owner_a_id = await db.register_tenant_and_owner(
                company_name=f"CRM Alpha {suffix}",
                email=f"crm_owner_a_{suffix}@e2e.test",
                password="Password2026!",
                plan_tier="agency",
                subscription_status="active",
                onboarding_completed=True,
                full_name="Sofía Dueña",
            )
            created_tids.append(tid_a)
            admin_a_id = await db.create_team_user(
                tid_a, f"crm_admin_a_{suffix}@e2e.test", "Diego Admin", "admin", "Password2026!"
            )
            agent_a_id = await db.create_team_user(
                tid_a, f"crm_agent_a_{suffix}@e2e.test", "Paula Agente", "agent", "Password2026!"
            )

            tid_b, owner_b_id = await db.register_tenant_and_owner(
                company_name=f"CRM Beta {suffix}",
                email=f"crm_owner_b_{suffix}@e2e.test",
                password="Password2026!",
                plan_tier="agency",
                subscription_status="active",
                onboarding_completed=True,
                full_name="Mateo Beta",
            )
            created_tids.append(tid_b)

            return {
                "suffix": suffix,
                "tid_a": tid_a,
                "tid_b": tid_b,
                "owner_a": {
                    "id": owner_a_id,
                    "cookie": create_session_token(owner_a_id, tid_a, f"crm_owner_a_{suffix}@e2e.test", 1),
                },
                "admin_a": {
                    "id": admin_a_id,
                    "cookie": create_session_token(admin_a_id, tid_a, f"crm_admin_a_{suffix}@e2e.test", 1),
                },
                "agent_a": {
                    "id": agent_a_id,
                    "cookie": create_session_token(agent_a_id, tid_a, f"crm_agent_a_{suffix}@e2e.test", 1),
                },
                "owner_b": {
                    "id": owner_b_id,
                    "cookie": create_session_token(owner_b_id, tid_b, f"crm_owner_b_{suffix}@e2e.test", 1),
                },
            }

        env = client.portal.call(_setup)
        env["client"] = client
        try:
            yield env
        finally:
            client.portal.call(_cleanup_crm_tenants, created_tids)


def _auth(client: TestClient, cookie_val: str) -> None:
    client.cookies.clear()
    client.cookies.set(COOKIE_NAME, cookie_val)


def test_crm_page_renders_kanban_table_kpis_sidebar_and_rbac(crm_env):
    """Verifica carga de /crm, menú lateral, 6 etapas Kanban, switch Kanban/Tabla, drawer, modal y RBAC CSV."""
    client: TestClient = crm_env["client"]

    # Dueño ve /crm completo con botón Exportar CSV
    _auth(client, crm_env["owner_a"]["cookie"])
    r_owner = client.get("/crm")
    assert r_owner.status_code == 200
    assert "no-store" in r_owner.headers.get("cache-control", "")
    assert r_owner.headers.get("x-accel-buffering") == "no"
    assert 'href="/crm"' in r_owner.text
    assert "CRM &amp; Pipeline" in r_owner.text or "CRM & Pipeline" in r_owner.text
    for stage in ("Nuevo", "Calificado", "En Seguimiento", "Propuesta Enviada", "Ganado", "Perdido"):
        assert f'data-status="{stage}"' in r_owner.text
    assert "btnViewKanban" in r_owner.text
    assert "btnViewTable" in r_owner.text
    assert "crmLeadDrawer" in r_owner.text
    assert "crmNewLeadBtn" in r_owner.text
    assert 'id="crmExportCsvBtn"' in r_owner.text
    assert "inbox.lead_updated" in r_owner.text

    # Agente puede entrar a /crm pero NO ve botón de Exportar CSV
    _auth(client, crm_env["agent_a"]["cookie"])
    r_agent = client.get("/crm")
    assert r_agent.status_code == 200
    assert 'id="crmExportCsvBtn"' not in r_agent.text


def test_crm_create_move_stage_filters_csv_and_tenant_isolation(crm_env):
    """Prueba creación manual, cambio de etapa (conservando notas/asesor), filtros, CSV y aislamiento cross-tenant."""
    client: TestClient = crm_env["client"]
    tid_a = crm_env["tid_a"]
    suffix = crm_env["suffix"]

    _auth(client, crm_env["owner_a"]["cookie"])

    # 1) Crear 3 leads en canales distintos (uno con fórmula peligrosa para probar sanitización CSV)
    r1 = client.post(
        "/api/v1/leads",
        headers=ORIGIN_HDR,
        json={
            "client_name": "Elena Shopify",
            "user_phone": f"+525501{suffix[:6]}",
            "channel": "whatsapp",
            "service_needed": "Tienda Shopify",
            "project_goal": "Lanzar tienda online",
            "status": "Calificado",
            "notes": "Presupuesto confirmado $30k",
            "assigned_user_id": crm_env["admin_a"]["id"],
        },
    )
    assert r1.status_code == 201
    lead_1 = r1.json()["lead"]
    assert lead_1["status"] == "Calificado"
    assert lead_1["assigned_user_name"] == "Diego Admin"

    r2 = client.post(
        "/api/v1/leads",
        headers=ORIGIN_HDR,
        json={
            "client_name": '=HYPERLINK("http://evil.com","Click")',
            "user_phone": f"+525502{suffix[:6]}",
            "channel": "instagram",
            "service_needed": "Campaña Meta Ads",
            "project_goal": "Escalar leads",
            "status": "Ganado",
            "notes": "Cerrado plan anual",
            "assigned_user_id": None,
        },
    )
    assert r2.status_code == 201
    lead_2 = r2.json()["lead"]

    r3 = client.post(
        "/api/v1/leads",
        headers=ORIGIN_HDR,
        json={
            "client_name": "Roberto Web",
            "user_phone": f"+525503{suffix[:6]}",
            "channel": "web_widget",
            "service_needed": "Agente IA",
            "project_goal": "Automatizar soporte",
            "status": "Nuevo",
            "notes": "",
            "assigned_user_id": None,
        },
    )
    assert r3.status_code == 201
    lead_3 = r3.json()["lead"]

    # Simular estados en vivo: lead_1 escalado, lead_3 tomado por humano, lead_2 atendido por IA
    client.portal.call(db.save_message, tid_a, "whatsapp", lead_1["user_phone"], "Elena Shopify", "🤖 Bot WA", "Escalando")
    client.portal.call(processor.set_ai_paused, tid_a, "whatsapp", lead_1["user_phone"], True)

    client.post(
        "/api/v1/inbox/takeover",
        headers=ORIGIN_HDR,
        json={"channel": "web_widget", "user_phone": lead_3["user_phone"]},
    )

    # 2) Mover etapa de lead_1 vía Kanban (solo {"status": "Propuesta Enviada"}) -> NO debe borrar notas ni asesor
    r_move = client.patch(
        f"/api/v1/leads/{lead_1['id']}",
        headers=ORIGIN_HDR,
        json={"status": "Propuesta Enviada"},
    )
    assert r_move.status_code == 200
    moved = r_move.json()["lead"]
    assert moved["status"] == "Propuesta Enviada"
    assert moved["notes"] == "Presupuesto confirmado $30k"
    assert moved["assigned_user_id"] == crm_env["admin_a"]["id"]

    # 3) KPIs y tasa de conversión (1 Ganado de 3 Total = 33.3%)
    r_all = client.get("/api/v1/leads")
    assert r_all.status_code == 200
    payload_all = r_all.json()
    assert payload_all["stats"]["total"] == 3
    assert payload_all["stats"]["propuesta_enviada"] == 1
    assert payload_all["stats"]["ganado"] == 1
    assert payload_all["stats"]["conversion_rate"] == 33.3

    # 4) Filtros: búsqueda, canal, estado, handler_mode (ai/escalated/human), asesor
    assert len(client.get("/api/v1/leads?q=Shopify").json()["items"]) == 1
    assert len(client.get("/api/v1/leads?channel=instagram").json()["items"]) == 1
    assert len(client.get("/api/v1/leads?status=Propuesta+Enviada").json()["items"]) == 1
    assert [x["id"] for x in client.get("/api/v1/leads?handler_mode=escalated").json()["items"]] == [lead_1["id"]]
    assert [x["id"] for x in client.get("/api/v1/leads?handler_mode=human").json()["items"]] == [lead_3["id"]]
    assert [x["id"] for x in client.get("/api/v1/leads?handler_mode=ai").json()["items"]] == [lead_2["id"]]
    assert [x["id"] for x in client.get(f"/api/v1/leads?assigned={crm_env['admin_a']['id']}").json()["items"]] == [lead_1["id"]]
    assert len(client.get("/api/v1/leads?assigned=unassigned").json()["items"]) == 2

    # 5) Exportación CSV: Dueño OK (BOM UTF-8 + protección formula injection), Agente 403
    r_csv = client.get("/api/v1/leads/export.csv")
    assert r_csv.status_code == 200
    assert r_csv.content.decode("utf-8").startswith("\ufeff")
    assert "'=HYPERLINK" in r_csv.text
    assert "Elena Shopify" in r_csv.text

    r_csv_filtered = client.get("/api/v1/leads/export.csv?status=Propuesta+Enviada")
    assert "Elena Shopify" in r_csv_filtered.text
    assert "Roberto Web" not in r_csv_filtered.text

    _auth(client, crm_env["agent_a"]["cookie"])
    assert client.get("/api/v1/leads/export.csv").status_code == 403

    # 6) Aislamiento cross-tenant: Tenant B NO ve leads de Tenant A ni puede moverlos
    _auth(client, crm_env["owner_b"]["cookie"])
    assert client.get("/api/v1/leads").json()["items"] == []
    assert "Elena Shopify" not in client.get("/api/v1/leads/export.csv").text
    assert client.get(f"/api/v1/leads/{lead_1['id']}").status_code == 404
    assert (
        client.patch(
            f"/api/v1/leads/{lead_1['id']}",
            headers=ORIGIN_HDR,
            json={"status": "Perdido"},
        ).status_code
        == 404
    )
