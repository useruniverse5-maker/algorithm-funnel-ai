"""
Pruebas de los 3 fixes críticos del flujo WhatsApp:
1) Race condition in-flight: humano toma control mientras Gemini responde -> aborta envío IA
2) Multimedia (audio, image, document, video, location, sticker) e interactive (button/list)
3) Ecos de WhatsApp Coexistence (smb_message_echoes) -> guarda saliente en /inbox y pausa IA
"""
import asyncio
import hashlib
import hmac
import json
import secrets
from fastapi.testclient import TestClient
from app import channels, database as db, main as app_main, processor, redis_client
from app.core.deps import COOKIE_NAME
from app.schemas import SupportDecision
from app.security import create_session_token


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


def test_parse_whatsapp_multimedia_interactive_and_coexistence_echoes():
    payload = {
        "object": "whatsapp_business_account",
        "entry": [
            {
                "changes": [
                    {
                        "field": "messages",
                        "value": {
                            "metadata": {"phone_number_id": "PHONE_99"},
                            "contacts": [{"profile": {"name": "Laura Cliente"}, "wa_id": "5215511112222"}],
                            "messages": [
                                {"id": "wamid.aud1", "from": "5215511112222", "type": "audio", "audio": {"id": "a1"}},
                                {
                                    "id": "wamid.img1",
                                    "from": "5215511112222",
                                    "type": "image",
                                    "image": {"id": "i1", "caption": "Comprobante SPEI"},
                                },
                                {
                                    "id": "wamid.doc1",
                                    "from": "5215511112222",
                                    "type": "document",
                                    "document": {"id": "d1", "filename": "cotizacion.pdf"},
                                },
                                {"id": "wamid.vid1", "from": "5215511112222", "type": "video", "video": {"id": "v1"}},
                                {
                                    "id": "wamid.loc1",
                                    "from": "5215511112222",
                                    "type": "location",
                                    "location": {"latitude": 20.5888, "longitude": -100.3899, "name": "Bodega Qro"},
                                },
                                {"id": "wamid.stk1", "from": "5215511112222", "type": "sticker", "sticker": {"id": "s1"}},
                                {
                                    "id": "wamid.int1",
                                    "from": "5215511112222",
                                    "type": "interactive",
                                    "interactive": {
                                        "type": "button_reply",
                                        "button_reply": {"id": "btn_demo", "title": "Agendar demo"},
                                    },
                                },
                                {
                                    "id": "wamid.int2",
                                    "from": "5215511112222",
                                    "type": "interactive",
                                    "interactive": {
                                        "type": "list_reply",
                                        "list_reply": {"id": "plan_growth", "title": "Plan Growth"},
                                    },
                                },
                            ],
                        },
                    },
                    {
                        "field": "smb_message_echoes",
                        "value": {
                            "metadata": {"phone_number_id": "PHONE_99"},
                            "message_echoes": [
                                {
                                    "id": "wamid.echo1",
                                    "from": "524425373030",
                                    "to": "5215511112222",
                                    "type": "text",
                                    "text": {"body": "Hola Laura, soy el dueño, ya te atiendo."},
                                }
                            ],
                        },
                    },
                ]
            }
        ],
    }

    events = channels.parse_meta_webhook(payload)
    by_id = {e["message_id"]: e for e in events}

    assert by_id["wamid.aud1"]["text"] == "[Audio recibido]"
    assert by_id["wamid.aud1"]["media_type"] == "audio"

    assert by_id["wamid.img1"]["text"] == "[Imagen recibida] Comprobante SPEI"
    assert by_id["wamid.img1"]["media_type"] == "image"

    assert by_id["wamid.doc1"]["text"] == "[Documento: cotizacion.pdf]"
    assert by_id["wamid.doc1"]["media_type"] == "document"

    assert by_id["wamid.vid1"]["text"] == "[Video recibido]"
    assert by_id["wamid.vid1"]["media_type"] == "video"

    assert "[Ubicación: 20.5888, -100.3899]" in by_id["wamid.loc1"]["text"]
    assert "Bodega Qro" in by_id["wamid.loc1"]["text"]
    assert by_id["wamid.loc1"]["media_type"] == "location"

    assert by_id["wamid.stk1"]["text"] == "[Sticker recibido]"
    assert by_id["wamid.stk1"]["media_type"] == "sticker"

    # Interactive button & list -> texto normal sin media_type
    assert by_id["wamid.int1"]["text"] == "Agendar demo"
    assert by_id["wamid.int1"]["media_type"] == ""
    assert by_id["wamid.int2"]["text"] == "Plan Growth"
    assert by_id["wamid.int2"]["media_type"] == ""

    # Coexistence echo
    assert by_id["wamid.echo1"]["event_type"] == "whatsapp_echo"
    assert by_id["wamid.echo1"]["user_phone"] == "5215511112222"
    assert by_id["wamid.echo1"]["text"] == "Hola Laura, soy el dueño, ya te atiendo."


def test_inflight_pause_aborts_ai_send_without_talking_over_human(monkeypatch, capsys):
    """Si un humano toma control mientras Gemini genera respuesta, el bot aborta el envío."""

    async def _run() -> None:
        paused_state = {"val": False}
        saved_msgs: list[tuple] = []
        sent_outbound: list[tuple] = []

        async def fake_is_ai_paused(tid, ch, phone):
            return paused_state["val"]

        async def fake_resolve_agent(ch, acct):
            return {
                "id": 1,
                "tenant_id": "t-race",
                "agent_name": "Closer IA",
                "channel": "whatsapp",
                "channel_account_id": "PHONE_RACE",
                "access_token": "tok",
                "system_instructions": "Ayuda",
                "is_active": True,
            }

        async def fake_get_tenant(tid):
            return {
                "tenant_id": tid,
                "company_name": "Race Co",
                "subscription_status": "active",
                "plan_tier": "growth",
                "overage_mode": "pay_as_you_go",
            }

        async def fake_save_message(tid, ch, phone, cname, sender, content, intent=None):
            saved_msgs.append((sender, content, intent))

        async def fake_recent_ctx(*args, **kwargs):
            return ""

        async def fake_usage(*args, **kwargs):
            return 1

        async def fake_is_rl(*args, **kwargs):
            return False

        async def fake_pause_funnels(*args, **kwargs):
            return 0

        async def fake_publish(*args, **kwargs):
            return None

        async def fake_send_outbound(tid, ch, phone, text):
            sent_outbound.append((ch, phone, text))
            return {"ok": True}

        async def slow_gemini_while_human_takes_over(prompt, deps):
            # Simula que el humano hace clic en "Tomar control humano" mientras Gemini procesa
            paused_state["val"] = True
            return SupportDecision(
                reply_text="Respuesta tardía de la IA que NO debe enviarse",
                intent="sales_inquiry",
                escalate_to_human=False,
                confidence_score=0.95,
            )

        monkeypatch.setattr(processor, "is_ai_paused", fake_is_ai_paused)
        monkeypatch.setattr(processor, "resolve_agent_for_webhook", fake_resolve_agent)
        monkeypatch.setattr(processor, "get_tenant_by_id", fake_get_tenant)
        monkeypatch.setattr(processor, "save_message", fake_save_message)
        monkeypatch.setattr(processor, "get_recent_context", fake_recent_ctx)
        monkeypatch.setattr(processor, "get_monthly_usage_count", fake_usage)
        monkeypatch.setattr(processor, "is_rate_limited", fake_is_rl)
        monkeypatch.setattr(processor, "pause_active_funnel_runs_for_contact", fake_pause_funnels)
        monkeypatch.setattr(processor.inbox_hub, "publish", fake_publish)
        monkeypatch.setattr(processor, "send_outbound_message", fake_send_outbound)
        monkeypatch.setattr(processor, "_run_agent_with_fallback", slow_gemini_while_human_takes_over)

        res = await processor.process_incoming_message(
            user_phone="5215599990000",
            customer_name="Cliente Carrera",
            text="¿Cuánto cuesta el plan?",
            channel="whatsapp",
            channel_account_id="PHONE_RACE",
        )

        assert res.reply_text == "[AI Aborted In-Flight - Human took control]"
        assert len(sent_outbound) == 0, "La IA NO debe enviar nada si el humano tomó control en vuelo"
        assert len(saved_msgs) == 1, "Solo debe guardarse el mensaje entrante del cliente, no la respuesta abortada"
        assert saved_msgs[0][0].startswith("Cliente:")

        out_log = capsys.readouterr().out
        assert "[AI ABORTED IN-FLIGHT]" in out_log

    asyncio.run(_run())


def test_whatsapp_media_interactive_and_coexistence_echo_e2e(monkeypatch):
    suffix = secrets.token_hex(4)
    created_tids: list[str] = []
    phone_id = f"wa_hard_{suffix}"
    secret = "meta_app_secret_hardening_test"
    llm_calls: list[str] = []
    outbound_calls: list[tuple[str, str, str]] = []

    async def fake_llm(prompt, deps):
        llm_calls.append(prompt)
        return SupportDecision(
            reply_text=f"Entendido sobre: {prompt}",
            intent="sales_inquiry",
            escalate_to_human=False,
            confidence_score=0.95,
        )

    async def spy_outbound(tid, ch, phone, text):
        outbound_calls.append((ch, phone, text))
        return {"ok": True}

    async def no_redis_queue(job):
        return False  # fuerza ejecución inmediata en background_tasks dentro de TestClient

    monkeypatch.setattr(app_main, "APP_SECRET", secret)
    monkeypatch.setattr(app_main, "enqueue_job", no_redis_queue)
    monkeypatch.setattr(processor, "_run_agent_with_fallback", fake_llm)
    monkeypatch.setattr(processor, "send_outbound_message", spy_outbound)

    def _signed_post(client: TestClient, body: dict):
        raw = json.dumps(body).encode("utf-8")
        sig = "sha256=" + hmac.new(secret.encode(), raw, hashlib.sha256).hexdigest()
        return client.post(
            "/webhook",
            content=raw,
            headers={"Content-Type": "application/json", "X-Hub-Signature-256": sig},
        )

    with TestClient(app_main.app, base_url="https://testserver") as client:
        try:
            owner_email = f"owner_wa_{suffix}@empresa.test"
            tid, uid = client.portal.call(
                db.register_tenant_and_owner,
                f"WhatsApp Hardening Co {suffix}",
                owner_email,
                "Password2026!",
                "",
                "local",
                "growth",
                "Dueño WA",
                "",
                True,
                "active",
            )
            created_tids.append(tid)
            client.portal.call(
                db.create_agent,
                tid,
                "Asistente WA",
                "whatsapp",
                phone_id,
                "EAAG_tok_test",
                "Atiende prospectos.",
            )

            # 1) Mensaje interactive (botón seleccionado) -> se procesa como mensaje normal por Gemini
            customer_a = f"521551100{suffix[:4]}"
            r_int = _signed_post(
                client,
                {
                    "object": "whatsapp_business_account",
                    "entry": [
                        {
                            "changes": [
                                {
                                    "field": "messages",
                                    "value": {
                                        "metadata": {"phone_number_id": phone_id},
                                        "contacts": [{"profile": {"name": "Ana Botón"}, "wa_id": customer_a}],
                                        "messages": [
                                            {
                                                "id": f"wamid.int.{suffix}",
                                                "from": customer_a,
                                                "type": "interactive",
                                                "interactive": {
                                                    "type": "button_reply",
                                                    "button_reply": {"id": "opt_1", "title": "Quiero cotizar"},
                                                },
                                            }
                                        ],
                                    },
                                }
                            ]
                        }
                    ],
                },
            )
            assert r_int.status_code == 200
            assert "Quiero cotizar" in llm_calls
            assert any("Entendido sobre: Quiero cotizar" in m[2] for m in outbound_calls)
            assert client.portal.call(processor.is_ai_paused, tid, "whatsapp", customer_a) is False

            # 2) Eco de WhatsApp Coexistence (smb_message_echoes) -> guarda saliente y PAUSA la IA
            outbound_before_echo = len(outbound_calls)
            llm_before_echo = len(llm_calls)
            r_echo = _signed_post(
                client,
                {
                    "object": "whatsapp_business_account",
                    "entry": [
                        {
                            "changes": [
                                {
                                    "field": "smb_message_echoes",
                                    "value": {
                                        "metadata": {"phone_number_id": phone_id},
                                        "message_echoes": [
                                            {
                                                "id": f"wamid.echo.{suffix}",
                                                "from": "524425373030",
                                                "to": customer_a,
                                                "type": "text",
                                                "text": {"body": "Hola Ana, te atiendo desde mi celular."},
                                            }
                                        ],
                                    },
                                }
                            ]
                        }
                    ],
                },
            )
            assert r_echo.status_code == 200
            assert len(outbound_calls) == outbound_before_echo, "El eco NO debe reenviar nada a Meta"
            assert len(llm_calls) == llm_before_echo, "El eco NO debe invocar a Gemini"
            assert client.portal.call(processor.is_ai_paused, tid, "whatsapp", customer_a) is True

            # Siguiente mensaje del cliente tras eco del dueño -> el bot se mantiene 100% en silencio
            r_after_echo = _signed_post(
                client,
                {
                    "object": "whatsapp_business_account",
                    "entry": [
                        {
                            "changes": [
                                {
                                    "field": "messages",
                                    "value": {
                                        "metadata": {"phone_number_id": phone_id},
                                        "contacts": [{"profile": {"name": "Ana Botón"}, "wa_id": customer_a}],
                                        "messages": [
                                            {
                                                "id": f"wamid.postecho.{suffix}",
                                                "from": customer_a,
                                                "type": "text",
                                                "text": {"body": "Perfecto, gracias!"},
                                            }
                                        ],
                                    },
                                }
                            ]
                        }
                    ],
                },
            )
            assert r_after_echo.status_code == 200
            assert len(llm_calls) == llm_before_echo
            assert len(outbound_calls) == outbound_before_echo

            # 3) Audio multimedia de otro cliente -> aparece en /inbox, NO llama a Gemini, envía acuse y pausa IA
            customer_b = f"521552200{suffix[:4]}"
            llm_before_audio = len(llm_calls)
            r_aud = _signed_post(
                client,
                {
                    "object": "whatsapp_business_account",
                    "entry": [
                        {
                            "changes": [
                                {
                                    "field": "messages",
                                    "value": {
                                        "metadata": {"phone_number_id": phone_id},
                                        "contacts": [{"profile": {"name": "Luis Audio"}, "wa_id": customer_b}],
                                        "messages": [
                                            {
                                                "id": f"wamid.aud.{suffix}",
                                                "from": customer_b,
                                                "type": "audio",
                                                "audio": {"id": "media_aud_1"},
                                            }
                                        ],
                                    },
                                }
                            ]
                        }
                    ],
                },
            )
            assert r_aud.status_code == 200
            assert len(llm_calls) == llm_before_audio, "Un audio NO debe pasar a Gemini para inventar contenido"
            assert any("nota de voz" in m[2].lower() for m in outbound_calls if m[1] == customer_b)
            assert client.portal.call(processor.is_ai_paused, tid, "whatsapp", customer_b) is True

            # Verificar en /api/v1/inbox que tanto el eco saliente como [Audio recibido] están visibles
            client.cookies.set(COOKIE_NAME, create_session_token(uid, tid, owner_email, 1))
            r_ibx = client.get("/api/v1/inbox")
            assert r_ibx.status_code == 200
            convs = {c["user_phone"]: c for c in r_ibx.json()["conversations"]}

            assert convs[customer_a]["ai_paused"] is True
            assert any(
                m["sender"] == "Asesor (WhatsApp móvil)"
                and "desde mi celular" in m["content"]
                for m in convs[customer_a]["messages"]
            )

            assert convs[customer_b]["ai_paused"] is True
            assert any(m["content"] == "[Audio recibido]" for m in convs[customer_b]["messages"])
        finally:
            client.portal.call(_cleanup, created_tids)
