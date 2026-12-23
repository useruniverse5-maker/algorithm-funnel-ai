"""
Pruebas integrales de negocio SaaS:
1) Onboarding obligatorio (Google/Email) + bloqueo backend antes de completarlo
2) Paywall real en backend (0 consumo Gemini, 0 canales/embudos/equipo sin plan activo)
3) Oferta de Configuración Inicial Llave en Mano ($1,000 USD / MXN) + fallback elegante sin Stripe
4) Desbloqueo automático vía webhook de Stripe (suscripción + pago único VIP)
5) Bypass de Superadmin y panel de control /superadmin
6) Conteo real de canales activos (0 en cuentas nuevas)
"""
import secrets
from fastapi.testclient import TestClient
import pytest
from app import billing as billing_mod, config as config_mod, database as db, main as app_main, processor
from app.core.deps import COOKIE_NAME
from app.core.quotas import has_active_subscription, is_channel_configured
from app.schemas import SupportDecision
from app.security import create_session_token

ORIGIN_HDR = {"origin": "http://testserver"}


async def _cleanup(tids: list[str]) -> None:
    if not db._pool or not tids:
        return
    async with db._pool.acquire() as conn:
        for tid in tids:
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


def test_mandatory_onboarding_paywall_stripe_vip_and_superadmin(monkeypatch):
    suffix = secrets.token_hex(4)
    created_tids: list[str] = []
    llm_calls: list[str] = []

    async def spy_llm(prompt, deps):
        llm_calls.append(prompt)
        return SupportDecision(
            reply_text="Respuesta IA",
            intent="sales_inquiry",
            escalate_to_human=False,
            confidence_score=0.95,
        )

    async def noop_outbound(*args, **kwargs):
        return {"ok": True}

    async def noop_email(*args, **kwargs):
        return True

    monkeypatch.setattr(processor, "_run_agent_with_fallback", spy_llm)
    monkeypatch.setattr(processor, "send_outbound_message", noop_outbound)
    monkeypatch.setattr(app_main, "send_commercial_email", noop_email)

    with TestClient(app_main.app) as client:
        try:
            # 1) Registro de empresa nueva: inicia sin onboarding y sin plan activo
            owner_email = f"nuevo_{suffix}@empresa.test"
            tid, uid = client.portal.call(
                db.register_tenant_and_owner,
                f"Nuevo {suffix} Workspace",
                owner_email,
                "Password2026!",
                "",
                "google",
                "none",
                "Nuevo Cliente",
                "",
                False,
                "inactive",
            )
            created_tids.append(tid)
            owner_cookie = create_session_token(uid, tid, owner_email, 1)
            client.cookies.set(COOKIE_NAME, owner_cookie)

            # Sin onboarding: cualquier módulo operativo redirige obligatoriamente a /onboarding
            for protected in ("/inbox", "/crm", "/agents", "/funnels", "/billing"):
                r_redir = client.get(protected, follow_redirects=False)
                assert r_redir.status_code == 303, f"{protected} debe redirigir a /onboarding"
                assert r_redir.headers["location"] == "/onboarding"

            # API JSON también bloquea con 403 antes de completar onboarding
            r_api_pre = client.get("/api/v1/leads")
            assert r_api_pre.status_code == 403

            # GET /onboarding limpia placeholder "* Workspace"
            r_ob_get = client.get("/onboarding")
            assert r_ob_get.status_code == 200
            assert "Paso 1 de 2" in r_ob_get.text
            assert f"Nuevo {suffix} Workspace" not in r_ob_get.text

            # Completar onboarding real -> redirige a /onboarding/plan (Paso 2)
            r_ob_post = client.post(
                "/onboarding",
                headers=ORIGIN_HDR,
                data={
                    "company_name": f"Logística Norte {suffix}",
                    "industry": "Automotriz / Transporte / Logística",
                    "country": "MX",
                    "currency": "MXN",
                    "timezone": "America/Mexico_City",
                    "contact_phone": "+524421234567",
                    "team_size": "6-15",
                    "primary_goal": "operacion_completa",
                    "website": "https://logisticanorte.mx",
                },
                follow_redirects=False,
            )
            assert r_ob_post.status_code == 303
            assert r_ob_post.headers["location"] == "/onboarding/plan"

            # Paso 2 muestra planes y oferta VIP $1,000 USD / MXN
            r_plan = client.get("/onboarding/plan")
            assert r_plan.status_code == 200
            assert f"Logística Norte {suffix}" in r_plan.text
            assert "$1,000 USD" in r_plan.text
            assert "Configuración Inicial Llave en Mano" in r_plan.text

            # 2) En /inbox sin plan: muestra 0 canales activos (nunca 2) y banner Modo Exploración
            r_inbox = client.get("/inbox")
            assert r_inbox.status_code == 200
            assert 'id="kpiAgents" style="color:var(--brand);">0</div>' in r_inbox.text
            assert "Modo Exploración" in r_inbox.text
            assert "paywallModalBackdrop" in r_inbox.text

            # Paywall REAL en backend: bloquea agentes, embudos, equipo, simulador y widget (0 llamadas a Gemini)
            r_ag_block = client.post(
                "/agents/create",
                headers=ORIGIN_HDR,
                data={
                    "agent_name": "Bot WA",
                    "channel": "whatsapp",
                    "channel_account_id": f"wa_{suffix}",
                    "access_token": "tok_123",
                    "system_instructions": "Vende",
                },
                follow_redirects=False,
            )
            assert r_ag_block.status_code == 303
            assert "/billing?error=" in r_ag_block.headers["location"]
            assert len(client.portal.call(db.list_tenant_agents, tid)) == 0

            r_fun_block = client.post(
                "/funnels/create",
                headers=ORIGIN_HDR,
                data={
                    "funnel_name": "Embudo Blocked",
                    "trigger_event": "meta_lead_ad",
                    "step1_wa_prompt": "Hola",
                },
                follow_redirects=False,
            )
            assert r_fun_block.status_code == 303
            assert "/billing?error=" in r_fun_block.headers["location"]

            r_team_block = client.post(
                "/team/create",
                headers=ORIGIN_HDR,
                data={
                    "full_name": "Vendedor 1",
                    "email": f"vendedor_{suffix}@empresa.test",
                    "role": "agent",
                    "auth_mode": "invite",
                },
                follow_redirects=False,
            )
            assert r_team_block.status_code == 303
            assert "/billing?error=" in r_team_block.headers["location"]

            r_sim_block = client.post(
                "/inbox/simulate",
                headers=ORIGIN_HDR,
                data={"agent_id": "1", "user_phone": "+5215550001111", "text": "Hola"},
                follow_redirects=False,
            )
            assert r_sim_block.status_code == 303
            assert "/billing?error=" in r_sim_block.headers["location"]

            r_widget_block = client.post(
                "/api/widget/chat",
                json={"tenant_id": tid, "visitor_id": "v1", "text": "Precio?"},
            )
            assert r_widget_block.status_code == 402
            assert len(llm_calls) == 0

            # 3) Fallback elegante cuando Stripe no está configurado (sin 500) + solicitud VIP
            monkeypatch.setattr(billing_mod, "STRIPE_SECRET_KEY", "")
            r_chk_fb = client.post(
                "/billing/checkout",
                headers=ORIGIN_HDR,
                data={"plan": "growth", "billing": "monthly", "currency": "MXN"},
                follow_redirects=False,
            )
            assert r_chk_fb.status_code == 303
            assert "/billing?assisted=1" in r_chk_fb.headers["location"]

            r_vip_fb = client.post(
                "/billing/vip-setup-checkout",
                headers=ORIGIN_HDR,
                data={"tier": "chico", "currency": "USD"},
                follow_redirects=False,
            )
            assert r_vip_fb.status_code == 303
            assert "req_plan=vip_chico" in r_vip_fb.headers["location"]

            r_bill_page = client.get("/billing?assisted=1&req_plan=vip_setup")
            assert r_bill_page.status_code == 200
            assert "$1,000 USD" in r_bill_page.text
            assert "Activa tu cuenta hoy con un especialista" in r_bill_page.text

            # Usuario normal NO puede entrar a /superadmin -> 403
            assert client.get("/superadmin").status_code == 403

            # 4) Webhook Stripe activa plan Growth y luego marca VIP Setup pagado
            monkeypatch.setattr(billing_mod, "STRIPE_WEBHOOK_SECRET", "whsec_test_123")

            def fake_construct_sub(payload, sig, secret):
                return {
                    "type": "checkout.session.completed",
                    "data": {
                        "object": {
                            "id": "cs_sub_1",
                            "mode": "subscription",
                            "client_reference_id": tid,
                            "customer": "cus_test_1",
                            "subscription": "sub_test_1",
                            "metadata": {
                                "tenant_id": tid,
                                "plan_tier": "growth",
                                "checkout_kind": "subscription",
                            },
                        }
                    },
                }

            monkeypatch.setattr(billing_mod.stripe.Webhook, "construct_event", fake_construct_sub)
            r_wh_sub = client.post(
                "/webhooks/stripe",
                content=b"{}",
                headers={"stripe-signature": "t=1,v1=ok"},
            )
            assert r_wh_sub.status_code == 200

            t_after = client.portal.call(db.get_tenant_by_id, tid)
            assert t_after["plan_tier"] == "growth"
            assert t_after["subscription_status"] == "active"
            assert has_active_subscription(t_after) is True

            # Ahora SÍ puede crear canal oficial y el contador de canales activos sube a 1
            r_ag_ok = client.post(
                "/agents/create",
                headers=ORIGIN_HDR,
                data={
                    "agent_name": "WhatsApp Ventas",
                    "channel": "whatsapp",
                    "channel_account_id": f"wa_live_{suffix}",
                    "access_token": "EAAG_real_token",
                    "system_instructions": "Vende logística.",
                },
                follow_redirects=False,
            )
            assert r_ag_ok.status_code == 303
            assert "/agents?saved=" in r_ag_ok.headers["location"]
            r_inbox_live = client.get("/inbox")
            assert 'id="kpiAgents" style="color:var(--brand);">1</div>' in r_inbox_live.text

            # Webhook Stripe pago único VIP Setup
            def fake_construct_vip(payload, sig, secret):
                return {
                    "type": "checkout.session.completed",
                    "data": {
                        "object": {
                            "id": "cs_vip_1",
                            "mode": "payment",
                            "client_reference_id": tid,
                            "customer": "cus_test_1",
                            "metadata": {
                                "tenant_id": tid,
                                "checkout_kind": "vip_setup",
                                "billing_currency": "USD",
                            },
                        }
                    },
                }

            monkeypatch.setattr(billing_mod.stripe.Webhook, "construct_event", fake_construct_vip)
            assert (
                client.post(
                    "/webhooks/stripe",
                    content=b"{}",
                    headers={"stripe-signature": "t=1,v1=ok"},
                ).status_code
                == 200
            )
            t_vip = client.portal.call(db.get_tenant_by_id, tid)
            assert t_vip["vip_setup_status"] == "paid"

            # 5) Superadmin bypass (incluso sin plan en su propio tenant) + gestión manual de clientes
            sa_email = f"owner_boss_{suffix}@algorithmsoluciones.com"
            sa_tid, sa_uid = client.portal.call(
                db.register_tenant_and_owner,
                f"Algorithm HQ {suffix}",
                sa_email,
                "Password2026!",
                "https://algorithmsoluciones.com",
                "google",
                "none",
                "Dueño Principal",
                "",
                True,
                "inactive",
            )
            created_tids.append(sa_tid)
            monkeypatch.setattr(config_mod, "SUPERADMIN_EMAILS", {sa_email})
            sa_cookie = create_session_token(sa_uid, sa_tid, sa_email, 1)
            client.cookies.set(COOKIE_NAME, sa_cookie)

            # Superadmin puede crear agentes aunque su tenant figure en none/inactive (bypass total)
            r_sa_ag = client.post(
                "/agents/create",
                headers=ORIGIN_HDR,
                data={
                    "agent_name": "WA Superadmin",
                    "channel": "whatsapp",
                    "channel_account_id": f"wa_sa_{suffix}",
                    "access_token": "tok_sa",
                    "system_instructions": "Atiende VIP",
                },
                follow_redirects=False,
            )
            assert r_sa_ag.status_code == 303
            assert "/agents?saved=" in r_sa_ag.headers["location"]

            # Superadmin accede a /superadmin y actualiza manualmente un cliente (transferencia / VIP completado)
            r_sa_page = client.get("/superadmin")
            assert r_sa_page.status_code == 200
            assert f"Logística Norte {suffix}" in r_sa_page.text

            r_sa_upd = client.post(
                "/superadmin/tenant/update",
                headers=ORIGIN_HDR,
                data={
                    "target_tenant_id": tid,
                    "plan_tier": "agency",
                    "subscription_status": "active",
                    "vip_setup_status": "completed",
                    "vip_setup_notes": "Pagado por SPEI y entregado",
                    "monthly_quota_override": "15000",
                    "onboarding_completed": "1",
                },
                follow_redirects=False,
            )
            assert r_sa_upd.status_code == 303
            t_manual = client.portal.call(db.get_tenant_by_id, tid)
            assert t_manual["plan_tier"] == "agency"
            assert t_manual["vip_setup_status"] == "completed"
            assert t_manual["monthly_quota_override"] == 15000
        finally:
            client.portal.call(_cleanup, created_tids)


def test_is_channel_configured_ignores_empty_template_agents():
    assert is_channel_configured({"channel": "whatsapp", "is_active": True, "channel_account_id": ""}) is False
    assert is_channel_configured({"channel": "whatsapp", "is_active": True, "channel_account_id": "12345"}) is True
    assert is_channel_configured({"channel": "email_agent", "is_active": True, "channel_account_id": ""}, {"smtp_host": ""}) is False
    assert is_channel_configured({"channel": "email_agent", "is_active": True, "channel_account_id": ""}, {"smtp_host": "smtp.hostinger.com"}) is True
