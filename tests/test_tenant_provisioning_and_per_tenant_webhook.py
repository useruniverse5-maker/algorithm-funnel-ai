"""
Pruebas completas de Fase 1 (alta 100% manual de tenants y credenciales WA desde /superadmin)
y Fase 2 (webhook dedicado por tenant GET/POST /webhook/{tenant_id} con Verify Token y
HMAC-SHA256 propios + compatibilidad total con /webhook global + aislamiento anti-spoofing).
"""
import hashlib
import hmac
import json
import secrets
from fastapi.testclient import TestClient
from app import database as db, main as app_main, processor
from app.core.deps import COOKIE_NAME
from app.security import create_session_token

ORIGIN_HDR = {"origin": "https://testserver"}


def _sign_meta(secret: str, raw_body: bytes) -> str:
    return "sha256=" + hmac.new(secret.encode("utf-8"), raw_body, hashlib.sha256).hexdigest()


def _wa_payload(phone_number_id: str, msg_id: str, sender: str, text: str) -> bytes:
    body = {
        "object": "whatsapp_business_account",
        "entry": [
            {
                "id": "waba_entry_1",
                "changes": [
                    {
                        "field": "messages",
                        "value": {
                            "messaging_product": "whatsapp",
                            "metadata": {"phone_number_id": phone_number_id},
                            "contacts": [{"profile": {"name": "Prospecto Prueba"}}],
                            "messages": [
                                {
                                    "id": msg_id,
                                    "from": sender,
                                    "type": "text",
                                    "text": {"body": text},
                                }
                            ],
                        },
                    }
                ],
            }
        ],
    }
    return json.dumps(body).encode("utf-8")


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


def test_phase1_and_phase2_superadmin_provisioning_and_per_tenant_webhook(monkeypatch):
    suffix = secrets.token_hex(4)
    created_tids: list[str] = []

    with TestClient(app_main.app, base_url="https://testserver") as client:
        try:
            # 1) Create Superadmin user & regular non-superadmin user
            super_email = f"super_prov_{suffix}@empresa.test"
            tid_super, uid_super = client.portal.call(
                db.register_tenant_and_owner,
                f"HQ Super {suffix}",
                super_email,
                "Password2026!",
                "",
                "local",
                "agency",
                "Super Admin",
                "",
                True,
                "active",
            )
            created_tids.append(tid_super)

            async def _promote_super(uid: int):
                async with db._pool.acquire() as conn:
                    await conn.execute("UPDATE users SET is_superadmin = TRUE WHERE id = $1;", uid)

            client.portal.call(_promote_super, uid_super)

            # Regular owner (Tenant B) to verify RBAC + cross-tenant isolation
            owner_b_email = f"owner_b_{suffix}@empresa.test"
            tid_b, uid_b = client.portal.call(
                db.register_tenant_and_owner,
                f"Empresa Beta {suffix}",
                owner_b_email,
                "Password2026!",
                "",
                "local",
                "growth",
                "Dueño Beta",
                "",
                True,
                "active",
            )
            created_tids.append(tid_b)

            phone_a = f"771100{secrets.randbelow(900000) + 100000}"
            phone_b = f"772200{secrets.randbelow(900000) + 100000}"
            waba_a = f"155000{secrets.randbelow(900000) + 100000}"
            token_a = f"EAAG_SECRET_TOKEN_ALFA_{suffix}"
            secret_a = f"meta_app_secret_alfa_{suffix}"
            verify_a = f"verify_tok_alfa_{suffix}"

            # Create WA agent for Tenant B
            client.portal.call(
                db.create_agent,
                tid_b,
                "WA Beta",
                "whatsapp",
                phone_b,
                f"EAAG_TOKEN_BETA_{suffix}",
                "Instrucciones Beta",
                f"166000{secrets.randbelow(900000) + 100000}",
            )

            cookie_super = create_session_token(uid_super, tid_super, super_email, 1)
            cookie_b = create_session_token(uid_b, tid_b, owner_b_email, 1)

            # 2) Non-superadmin cannot call Superadmin provisioning endpoints
            client.cookies.set(COOKIE_NAME, cookie_b)
            r_forb = client.post(
                "/superadmin/tenant/create",
                headers=ORIGIN_HDR,
                data={
                    "company_name": "Hack Co",
                    "owner_name": "Hacker",
                    "owner_email": f"hack_{suffix}@empresa.test",
                    "owner_password": "Password2026!",
                },
                follow_redirects=False,
            )
            assert r_forb.status_code == 403

            # 3) Phase 1: Superadmin creates Tenant A + Owner + Plan + WhatsApp + BYO Meta Webhook in one step
            client.cookies.set(COOKIE_NAME, cookie_super)
            owner_a_email = f"owner_alfa_{suffix}@empresa.test"
            r_create = client.post(
                "/superadmin/tenant/create",
                headers=ORIGIN_HDR,
                data={
                    "company_name": f"Clinica Alfa {suffix}",
                    "owner_name": "Ana Alfa",
                    "owner_email": owner_a_email,
                    "owner_password": "StrongPass2026!",
                    "plan_tier": "growth",
                    "subscription_status": "active",
                    "currency": "MXN",
                    "timezone": "America/Mexico_City",
                    "website": "https://clinica-alfa.test",
                    "wa_agent_name": "Recepción Alfa WA",
                    "wa_phone_id": phone_a,
                    "wa_waba_id": waba_a,
                    "wa_access_token": token_a,
                    "wa_system_instructions": "Atiende citas de Clínica Alfa.",
                    "meta_app_secret": secret_a,
                    "webhook_verify_token": verify_a,
                },
                follow_redirects=False,
            )
            assert r_create.status_code == 303
            assert "saved=" in (r_create.headers.get("location") or "")

            owner_a = client.portal.call(db.get_user_by_email, owner_a_email)
            assert owner_a is not None
            tid_a = owner_a["tenant_id"]
            created_tids.append(tid_a)

            tenant_a = client.portal.call(db.get_tenant_by_id, tid_a)
            assert tenant_a["plan_tier"] == "growth"
            assert tenant_a["subscription_status"] == "active"
            assert tenant_a["onboarding_completed"] is True
            assert tenant_a["webhook_verify_token"] == verify_a
            assert tenant_a["meta_app_secret"] == secret_a
            # Must be encrypted in DB (never stored plaintext)
            assert tenant_a["encrypted_meta_app_secret"] != ""
            assert secret_a not in tenant_a["encrypted_meta_app_secret"]

            agents_a = client.portal.call(db.list_tenant_agents, tid_a)
            assert len(agents_a) == 1
            assert agents_a[0]["channel_account_id"] == phone_a
            assert agents_a[0]["waba_id"] == waba_a
            assert agents_a[0]["access_token"] == token_a
            assert token_a not in agents_a[0]["encrypted_token"]

            # Verify plaintext secrets NEVER leak into /superadmin HTML
            r_sa_html = client.get("/superadmin", follow_redirects=False)
            assert r_sa_html.status_code == 200
            assert token_a not in r_sa_html.text
            assert secret_a not in r_sa_html.text
            assert f"/webhook/{tid_a}" in r_sa_html.text

            # 4) Superadmin updates Tenant A WhatsApp without passing secrets -> preserves encrypted secrets!
            r_wa_upd = client.post(
                "/superadmin/tenant/whatsapp",
                headers=ORIGIN_HDR,
                data={
                    "target_tenant_id": tid_a,
                    "wa_agent_name": "Recepción Alfa V2",
                    "wa_phone_id": phone_a,
                    "wa_waba_id": waba_a,
                    "wa_access_token": "",
                    "wa_system_instructions": "Instrucciones actualizadas Alfa.",
                    "meta_app_secret": "",
                    "webhook_verify_token": verify_a,
                    "rotate_verify_token": "",
                },
                follow_redirects=False,
            )
            assert r_wa_upd.status_code == 303
            assert "saved=" in (r_wa_upd.headers.get("location") or "")
            agents_a2 = client.portal.call(db.list_tenant_agents, tid_a)
            assert agents_a2[0]["agent_name"] == "Recepción Alfa V2"
            assert agents_a2[0]["access_token"] == token_a
            tenant_a2 = client.portal.call(db.get_tenant_by_id, tid_a)
            assert tenant_a2["meta_app_secret"] == secret_a

            # Duplicate Phone Number ID across tenants rejected cleanly
            r_dup = client.post(
                "/superadmin/tenant/whatsapp",
                headers=ORIGIN_HDR,
                data={
                    "target_tenant_id": tid_a,
                    "wa_agent_name": "Dup",
                    "wa_phone_id": phone_b,
                    "wa_waba_id": waba_a,
                    "wa_access_token": "",
                    "wa_system_instructions": "Dup",
                },
                follow_redirects=False,
            )
            assert r_dup.status_code == 303
            assert "error=" in (r_dup.headers.get("location") or "")

            # Verify plaintext secrets NEVER leak into Tenant A /agents HTML or /api/v1/agents JSON
            cookie_a = create_session_token(owner_a["id"], tid_a, owner_a_email, 1)
            client.cookies.set(COOKIE_NAME, cookie_a)
            r_ag_html = client.get("/agents", follow_redirects=False)
            assert r_ag_html.status_code == 200
            assert token_a not in r_ag_html.text
            assert secret_a not in r_ag_html.text
            assert f"/webhook/{tid_a}" in r_ag_html.text

            r_ag_json = client.get("/api/v1/agents", follow_redirects=False)
            assert r_ag_json.status_code == 200
            assert token_a not in r_ag_json.text
            assert secret_a not in r_ag_json.text
            assert r_ag_json.json()["items"][0]["has_token"] is True

            # 5) Phase 2: GET /webhook/{tenant_id} verification
            r_get_ok = client.get(
                f"/webhook/{tid_a}",
                params={
                    "hub.mode": "subscribe",
                    "hub.verify_token": verify_a,
                    "hub.challenge": "987654321",
                },
            )
            assert r_get_ok.status_code == 200
            assert r_get_ok.text == "987654321"

            r_get_bad = client.get(
                f"/webhook/{tid_a}",
                params={
                    "hub.mode": "subscribe",
                    "hub.verify_token": "wrong_token",
                    "hub.challenge": "987654321",
                },
            )
            assert r_get_bad.status_code == 403

            # Tenant B has no per-tenant verify token -> 403
            r_get_unconfigured = client.get(
                f"/webhook/{tid_b}",
                params={
                    "hub.mode": "subscribe",
                    "hub.verify_token": verify_a,
                    "hub.challenge": "987654321",
                },
            )
            assert r_get_unconfigured.status_code == 403

            # Rotate Verify Token via /agents/meta-webhook and confirm old fails, new succeeds
            r_rot = client.post(
                "/agents/meta-webhook",
                headers=ORIGIN_HDR,
                data={"rotate_verify_token": "1"},
                follow_redirects=False,
            )
            assert r_rot.status_code == 303
            tenant_a_rot = client.portal.call(db.get_tenant_by_id, tid_a)
            new_verify_a = tenant_a_rot["webhook_verify_token"]
            assert new_verify_a != verify_a
            assert new_verify_a.startswith("alg_wh_")
            assert tenant_a_rot["meta_app_secret"] == secret_a

            assert (
                client.get(
                    f"/webhook/{tid_a}",
                    params={"hub.mode": "subscribe", "hub.verify_token": verify_a, "hub.challenge": "111"},
                ).status_code
                == 403
            )
            assert (
                client.get(
                    f"/webhook/{tid_a}",
                    params={"hub.mode": "subscribe", "hub.verify_token": new_verify_a, "hub.challenge": "111"},
                ).status_code
                == 200
            )

            # 6) Phase 2: POST /webhook/{tenant_id} HMAC validation, per-tenant token send & anti-spoofing
            dispatched: list[dict] = []

            async def _fake_enqueue(job: dict) -> bool:
                dispatched.append(job)
                return True

            monkeypatch.setattr(app_main, "enqueue_job", _fake_enqueue)

            raw_a = _wa_payload(phone_a, f"wamid.tenant_a.{suffix}", "5214420001111", "Hola Alfa")

            # Missing signature -> 401
            assert client.post(f"/webhook/{tid_a}", content=raw_a).status_code == 401

            # Wrong secret signature -> 401
            assert (
                client.post(
                    f"/webhook/{tid_a}",
                    content=raw_a,
                    headers={"X-Hub-Signature-256": _sign_meta("wrong_secret", raw_a)},
                ).status_code
                == 401
            )

            # Tenant B has no meta_app_secret -> fail-closed 401
            raw_b = _wa_payload(phone_b, f"wamid.tenant_b.{suffix}", "5214420002222", "Hola Beta")
            assert (
                client.post(
                    f"/webhook/{tid_b}",
                    content=raw_b,
                    headers={"X-Hub-Signature-256": _sign_meta(secret_a, raw_b)},
                ).status_code
                == 401
            )

            # Valid HMAC with Tenant A's secret + Tenant A's Phone Number ID -> 200 & dispatched with expected_tenant_id
            r_post_a = client.post(
                f"/webhook/{tid_a}",
                content=raw_a,
                headers={"X-Hub-Signature-256": _sign_meta(secret_a, raw_a)},
            )
            assert r_post_a.status_code == 200
            assert r_post_a.json() == {"status": "accepted", "tenant_id": tid_a, "events_processed": 1}
            assert len(dispatched) == 1
            assert dispatched[0]["channel_account_id"] == phone_a
            assert dispatched[0]["expected_tenant_id"] == tid_a

            # Cross-tenant spoofing: valid HMAC for Tenant A, but Phone Number ID belongs to Tenant B -> 0 processed!
            raw_spoof = _wa_payload(phone_b, f"wamid.spoof.{suffix}", "5214420003333", "Spoof intento")
            r_spoof = client.post(
                f"/webhook/{tid_a}",
                content=raw_spoof,
                headers={"X-Hub-Signature-256": _sign_meta(secret_a, raw_spoof)},
            )
            assert r_spoof.status_code == 200
            assert r_spoof.json()["events_processed"] == 0
            assert len(dispatched) == 1

            # 7) Verify outbound send uses Tenant A's own decrypted access_token (not global .env)
            sent_calls: list[dict] = []

            async def _fake_send_channel_reply(
                channel, recipient_id, text, channel_account_id, access_token, http_client=None
            ):
                sent_calls.append(
                    {
                        "channel": channel,
                        "recipient_id": recipient_id,
                        "channel_account_id": channel_account_id,
                        "access_token": access_token,
                    }
                )
                return {"ok": True, "status_code": 200, "window_expired": False, "detail": "sent"}

            monkeypatch.setattr(processor, "send_channel_reply", _fake_send_channel_reply)
            client.portal.call(
                processor.send_outbound_message,
                tid_a,
                "whatsapp",
                "5214420001111",
                "Respuesta desde Clínica Alfa",
            )
            assert len(sent_calls) == 1
            assert sent_calls[0]["channel_account_id"] == phone_a
            assert sent_calls[0]["access_token"] == token_a

            # 8) Global /webhook remains 100% compatible
            global_secret = f"global_secret_{suffix}"
            global_verify = f"global_verify_{suffix}"
            monkeypatch.setattr(app_main, "APP_SECRET", global_secret)
            monkeypatch.setattr(app_main, "VERIFY_TOKEN", global_verify)

            r_glob_get = client.get(
                "/webhook",
                params={
                    "hub.mode": "subscribe",
                    "hub.verify_token": global_verify,
                    "hub.challenge": "555777",
                },
            )
            assert r_glob_get.status_code == 200
            assert r_glob_get.text == "555777"

            raw_glob = _wa_payload(phone_b, f"wamid.global.{suffix}", "5214420004444", "Hola via global")
            r_glob_post = client.post(
                "/webhook",
                content=raw_glob,
                headers={"X-Hub-Signature-256": _sign_meta(global_secret, raw_glob)},
            )
            assert r_glob_post.status_code == 200
            assert r_glob_post.json()["events_processed"] == 1
            assert len(dispatched) == 2
            assert dispatched[1]["channel_account_id"] == phone_b
            assert "expected_tenant_id" not in dispatched[1]
        finally:
            client.portal.call(_cleanup, created_tids)
