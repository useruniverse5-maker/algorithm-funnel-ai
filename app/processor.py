import asyncio
from contextvars import ContextVar
from typing import Optional
import httpx
from app.ads_analyst import sync_lead_to_meta_custom_audience
from app.agent import AgentDependencies, backup_agent, fallback_agent, support_agent
from app.channels import fetch_meta_lead_details, send_channel_reply
from app.config import DEFAULT_PHONE_NUMBER_ID, DEFAULT_WHATSAPP_TOKEN
from app.core.ai_guardrails import (
    check_ai_circuit_breaker,
    sanitize_ai_input,
    sanitize_ai_output,
)
from app.core.quotas import evaluate_ai_quota, has_active_subscription, is_superadmin_tenant
from app.core.realtime import inbox_hub
from app.database import (
    advance_funnel_run,
    enqueue_funnel_runs_for_trigger,
    find_existing_conversation_phone,
    get_agent_by_id,
    get_default_web_agent,
    get_monthly_usage_count,
    get_recent_context,
    get_tenant_by_id,
    is_db_conversation_paused,
    list_tenant_agents,
    pause_active_funnel_runs_for_contact,
    resolve_agent_for_webhook,
    save_lead,
    save_message,
    set_db_conversation_paused,
    tenant_has_superadmin_owner,
    upsert_web_attribution_lead,
)
from app.email_service import send_commercial_email
from app.redis_client import is_rate_limited, is_redis_ai_paused, set_redis_ai_paused
from app.schemas import SupportDecision
from app.sms_service import send_sms_message

_http_client: Optional[httpx.AsyncClient] = None
_active_outbound_agent: ContextVar[Optional[dict]] = ContextVar("active_outbound_agent", default=None)


async def init_http_client() -> None:
    global _http_client
    _http_client = httpx.AsyncClient(timeout=10.0)


async def close_http_client() -> None:
    if _http_client:
        await _http_client.aclose()


async def is_ai_paused(tenant_id: str, channel: str, user_id: str) -> bool:
    cached = await is_redis_ai_paused(tenant_id, channel, user_id)
    if cached is not None:
        return cached
    return await is_db_conversation_paused(tenant_id, channel, user_id)


async def set_ai_paused(tenant_id: str, channel: str, user_id: str, paused: bool) -> None:
    await set_db_conversation_paused(tenant_id, channel, user_id, paused)
    await set_redis_ai_paused(tenant_id, channel, user_id, paused)
    if paused:
        await pause_active_funnel_runs_for_contact(
            tenant_id,
            user_id,
            "Pausado automáticamente: control tomado por equipo humano",
        )


async def send_outbound_message(
    tenant_id: str,
    channel: str,
    recipient_id: str,
    text: str,
) -> dict:
    ctx_agent = _active_outbound_agent.get()
    if ctx_agent and ctx_agent.get("tenant_id") == tenant_id and ctx_agent.get("channel") == channel:
        agent_cfg = ctx_agent
    else:
        agents = await list_tenant_agents(tenant_id)
        agent_cfg = next((a for a in agents if a["channel"] == channel and a["is_active"]), None)
    acct_id = agent_cfg.get("channel_account_id") if agent_cfg else None
    token = agent_cfg.get("access_token") if agent_cfg else ""

    if channel == "whatsapp" and tenant_id == "algorithm":
        acct_id = acct_id or DEFAULT_PHONE_NUMBER_ID
        token = token or DEFAULT_WHATSAPP_TOKEN

    return await send_channel_reply(channel, recipient_id, text, acct_id, token, _http_client)


async def _is_tenant_allowed_to_run_ai(tenant_cfg: dict) -> tuple[bool, str]:
    effective_tenant = dict(tenant_cfg)
    if not is_superadmin_tenant(effective_tenant):
        try:
            if await tenant_has_superadmin_owner(effective_tenant.get("tenant_id", "")):
                effective_tenant["is_superadmin_tenant"] = True
        except Exception:
            pass

    if not has_active_subscription(effective_tenant):
        return (
            False,
            "Plan requerido: tu cuenta está en Modo Exploración. Activa un plan en Pagos y Suscripción (/billing) para habilitar respuestas con IA y canales en vivo.",
        )

    status = (effective_tenant.get("subscription_status") or "inactive").lower()
    if status in {"canceled", "past_due", "unpaid"} and not is_superadmin_tenant(effective_tenant):
        return False, "Suscripción pausada por facturación. Actualiza tu plan en /billing."

    used = await get_monthly_usage_count(effective_tenant["tenant_id"])
    quota = evaluate_ai_quota(effective_tenant, used)
    if not quota["allow_ai"]:
        return (
            False,
            f"Cuota mensual alcanzada ({quota['used']}/{quota['limit']} respuestas IA en modo pausa). "
            "Cambia de plan o activa excedente automático en /billing.",
        )
    cb_ok, cb_reason = await check_ai_circuit_breaker(effective_tenant["tenant_id"])
    if not cb_ok:
        return False, cb_reason
    return True, ""


async def _run_agent_with_fallback(prompt: str, deps: AgentDependencies) -> SupportDecision:
    """Tries 3 distinct Gemini model pools with hard output token cap and guardrail sanitization."""
    safe_prompt, _ = sanitize_ai_input(prompt, max_chars=1200)
    candidates = [
        ("PRIMARY", support_agent, 20.0),
        ("BACKUP-1", backup_agent, 25.0),
        ("BACKUP-2", fallback_agent, 25.0),
    ]
    for label, agent_instance, wait_secs in candidates:
        try:
            result = await asyncio.wait_for(
                agent_instance.run(
                    safe_prompt,
                    deps=deps,
                    model_settings={"max_tokens": 450, "temperature": 0.4},
                ),
                timeout=wait_secs,
            )
            out = result.output
            out.reply_text = sanitize_ai_output(out.reply_text, max_chars=1500)
            return out
        except Exception as err:
            print(f"[{label} GEMINI ERROR]: {type(err).__name__}")

    return SupportDecision(
        reply_text="Un momento por favor, te comunico ahora mismo con un especialista de nuestro equipo.",
        intent="human_handoff",
        escalate_to_human=True,
        confidence_score=0.0,
    )


_MEDIA_ACK_LABELS = {
    "audio": "tu nota de voz",
    "image": "tu imagen",
    "document": "tu documento",
    "video": "tu video",
    "location": "tu ubicación",
    "sticker": "tu mensaje",
}


async def process_whatsapp_echo(
    user_phone: str,
    text: str,
    channel_account_id: Optional[str] = None,
    expected_tenant_id: Optional[str] = None,
) -> bool:
    """Processes WhatsApp Coexistence echoes (messages sent from the business mobile app).

    Saves the message as outbound in /inbox and pauses AI so the bot never talks over the human owner.
    """
    clean_phone = str(user_phone or "").strip()
    clean_text = str(text or "").strip()[:1500]
    if not clean_phone or not clean_text:
        return False

    agent_cfg = (
        await resolve_agent_for_webhook(
            "whatsapp", channel_account_id, expected_tenant_id=expected_tenant_id
        )
        if expected_tenant_id
        else await resolve_agent_for_webhook("whatsapp", channel_account_id)
    )
    if not agent_cfg:
        return False

    tenant_id = agent_cfg["tenant_id"]
    canonical_phone = await find_existing_conversation_phone(
        tenant_id, "whatsapp", clean_phone
    )
    sender_label = "Asesor (WhatsApp móvil)"
    await save_message(
        tenant_id,
        "whatsapp",
        canonical_phone,
        "Usuario",
        sender_label,
        clean_text,
        "human_reply",
    )
    await set_ai_paused(tenant_id, "whatsapp", canonical_phone, True)
    if canonical_phone != clean_phone:
        await set_ai_paused(tenant_id, "whatsapp", clean_phone, True)

    await inbox_hub.publish(
        tenant_id,
        "inbox.message",
        {
            "channel": "whatsapp",
            "user_phone": canonical_phone,
            "sender": sender_label,
            "content": clean_text,
            "ai_paused": True,
        },
    )
    return True


async def process_incoming_message(
    user_phone: str,
    customer_name: str,
    text: str,
    channel: str = "whatsapp",
    channel_account_id: Optional[str] = None,
    tenant_id_override: Optional[str] = None,
    agent_id_override: Optional[int] = None,
    attribution: Optional[dict] = None,
    media_type: str = "",
    expected_tenant_id: Optional[str] = None,
) -> SupportDecision:
    if tenant_id_override and agent_id_override:
        agent_cfg = await get_agent_by_id(tenant_id_override, agent_id_override)
    elif tenant_id_override and channel == "web_widget":
        agent_cfg = await get_default_web_agent(tenant_id_override)
    else:
        agent_cfg = (
            await resolve_agent_for_webhook(
                channel, channel_account_id, expected_tenant_id=expected_tenant_id
            )
            if expected_tenant_id
            else await resolve_agent_for_webhook(channel, channel_account_id)
        )

    if not agent_cfg:
        return SupportDecision(
            reply_text="No active agent configured for this channel.",
            intent="human_handoff",
            escalate_to_human=True,
            confidence_score=0.0,
        )

    tenant_id = agent_cfg["tenant_id"]
    active_channel = "web_widget" if channel == "web_widget" else agent_cfg["channel"]
    tenant_cfg = await get_tenant_by_id(tenant_id)
    if not tenant_cfg:
        return SupportDecision(
            reply_text="Tenant not found.",
            intent="human_handoff",
            escalate_to_human=True,
            confidence_score=0.0,
        )

    if await is_rate_limited(tenant_id, f"{active_channel}:{user_phone}"):
        return SupportDecision(
            reply_text="Rate limit exceeded.",
            intent="human_handoff",
            escalate_to_human=False,
            confidence_score=1.0,
        )

    recent_history = await get_recent_context(tenant_id, active_channel, user_phone, limit=8)
    user_sender = f"Cliente: {customer_name}"
    await save_message(
        tenant_id, active_channel, user_phone, customer_name, user_sender, text
    )
    if active_channel == "web_widget" and attribution:
        has_attr = any(
            str(attribution.get(k) or "").strip()
            for k in ("utm_source", "utm_medium", "utm_campaign", "gclid")
        )
        if has_attr:
            await upsert_web_attribution_lead(
                tenant_id=tenant_id,
                visitor_id=user_phone,
                visitor_name=customer_name,
                text_preview=text[:240],
                utm_source=str(attribution.get("utm_source") or ""),
                utm_medium=str(attribution.get("utm_medium") or ""),
                utm_campaign=str(attribution.get("utm_campaign") or ""),
                gclid=str(attribution.get("gclid") or ""),
            )
            await inbox_hub.publish(
                tenant_id,
                "inbox.lead_updated",
                {"channel": active_channel, "user_phone": user_phone},
            )
    await pause_active_funnel_runs_for_contact(
        tenant_id,
        user_phone,
        "Pausado automáticamente: el prospecto respondió",
    )
    await inbox_hub.publish(
        tenant_id,
        "inbox.message",
        {
            "channel": active_channel,
            "user_phone": user_phone,
            "customer_name": customer_name,
            "sender": user_sender,
            "content": text,
        },
    )

    if await is_ai_paused(tenant_id, active_channel, user_phone):
        return SupportDecision(
            reply_text="[AI Paused - Waiting for human agent]",
            intent="human_handoff",
            escalate_to_human=True,
            confidence_score=1.0,
        )

    allowed, reason = await _is_tenant_allowed_to_run_ai(tenant_cfg)
    if not allowed:
        await set_ai_paused(tenant_id, active_channel, user_phone, True)
        await save_message(
            tenant_id, active_channel, user_phone, customer_name, "Sistema", reason, "system"
        )
        await inbox_hub.publish(
            tenant_id,
            "inbox.message",
            {
                "channel": active_channel,
                "user_phone": user_phone,
                "customer_name": customer_name,
                "sender": "Sistema",
                "content": reason,
                "ai_paused": True,
            },
        )
        return SupportDecision(
            reply_text="Un especialista de nuestro equipo te responderá en breve.",
            intent="human_handoff",
            escalate_to_human=True,
            confidence_score=0.0,
        )

    clean_media = (media_type or "").strip().lower()
    if clean_media:
        media_noun = _MEDIA_ACK_LABELS.get(clean_media, "tu archivo")
        ack_text = (
            f"Recibimos {media_noun} correctamente. "
            "Un asesor de nuestro equipo lo revisará y te responderá en seguida."
        )
        # Re-check pause right before sending outbound
        if await is_ai_paused(tenant_id, active_channel, user_phone):
            print(
                f"[AI ABORTED IN-FLIGHT]: tenant={tenant_id} channel={active_channel} "
                f"user={user_phone} — human took control before media ack.",
                flush=True,
            )
            return SupportDecision(
                reply_text="[AI Aborted In-Flight - Human took control]",
                intent="human_handoff",
                escalate_to_human=True,
                confidence_score=1.0,
            )
        agent_label = agent_cfg.get("agent_name", "Asistente")
        ai_sender = f"Asistente: {agent_label} (human_handoff)"
        await save_message(
            tenant_id,
            active_channel,
            user_phone,
            customer_name,
            ai_sender,
            ack_text,
            "human_handoff",
        )
        tok_ctx = _active_outbound_agent.set(agent_cfg)
        try:
            await send_outbound_message(tenant_id, active_channel, user_phone, ack_text)
        finally:
            _active_outbound_agent.reset(tok_ctx)

        await set_ai_paused(tenant_id, active_channel, user_phone, True)
        human_phone = tenant_cfg.get("human_agent_phone") or ""
        if human_phone:
            alert = (
                f"ADJUNTO RECIBIDO ({active_channel.upper()}) EN {tenant_cfg['company_name'].upper()}\n"
                f"Usuario: {customer_name} ({user_phone})\n"
                f"Contenido: {text}\n"
                f"Revisa y responde desde tu panel en /inbox"
            )
            await send_outbound_message(tenant_id, "whatsapp", human_phone, alert)

        await inbox_hub.publish(
            tenant_id,
            "inbox.message",
            {
                "channel": active_channel,
                "user_phone": user_phone,
                "customer_name": customer_name,
                "sender": ai_sender,
                "content": ack_text,
                "ai_paused": True,
            },
        )
        return SupportDecision(
            reply_text=ack_text,
            intent="human_handoff",
            escalate_to_human=True,
            confidence_score=1.0,
        )

    deps = AgentDependencies(
        tenant_config=tenant_cfg,
        agent_config=agent_cfg,
        channel=active_channel,
        user_id=user_phone,
        customer_name=customer_name,
        recent_history=recent_history,
        attribution=attribution,
    )
    decision = await _run_agent_with_fallback(text, deps)

    # In-flight race condition guard: if a human took control or replied while Gemini was generating,
    # abort sending the AI response so the bot never talks over the human advisor.
    if await is_ai_paused(tenant_id, active_channel, user_phone):
        print(
            f"[AI ABORTED IN-FLIGHT]: tenant={tenant_id} channel={active_channel} "
            f"user={user_phone} — human took control while Gemini was responding.",
            flush=True,
        )
        return SupportDecision(
            reply_text="[AI Aborted In-Flight - Human took control]",
            intent="human_handoff",
            escalate_to_human=True,
            confidence_score=1.0,
        )

    agent_label = agent_cfg.get("agent_name", "Asistente")
    ai_sender = f"Asistente: {agent_label} ({decision.intent})"
    await save_message(
        tenant_id,
        active_channel,
        user_phone,
        customer_name,
        ai_sender,
        decision.reply_text,
        decision.intent,
    )
    tok_ctx = _active_outbound_agent.set(agent_cfg)
    try:
        await send_outbound_message(tenant_id, active_channel, user_phone, decision.reply_text)
    finally:
        _active_outbound_agent.reset(tok_ctx)

    if decision.escalate_to_human:
        await set_ai_paused(tenant_id, active_channel, user_phone, True)
        human_phone = tenant_cfg.get("human_agent_phone") or ""
        if human_phone:
            alert = (
                f"ESCALADO ({active_channel.upper()}) EN {tenant_cfg['company_name'].upper()}\n"
                f"Usuario: {customer_name} ({user_phone})\n"
                f"Mensaje: {text}\n"
                f"Responde desde tu panel en /inbox"
            )
            await send_outbound_message(tenant_id, "whatsapp", human_phone, alert)

    await inbox_hub.publish(
        tenant_id,
        "inbox.message",
        {
            "channel": active_channel,
            "user_phone": user_phone,
            "customer_name": customer_name,
            "sender": ai_sender,
            "content": decision.reply_text,
            "ai_paused": bool(decision.escalate_to_human),
        },
    )

    return decision


async def process_meta_lead_ad_event(
    leadgen_id: str,
    page_id: str,
    expected_tenant_id: Optional[str] = None,
) -> None:
    agent_cfg = (
        await resolve_agent_for_webhook(
            "messenger", page_id, expected_tenant_id=expected_tenant_id
        )
        if expected_tenant_id
        else await resolve_agent_for_webhook("messenger", page_id)
    )
    if not agent_cfg:
        return
    tenant_id = agent_cfg["tenant_id"]
    token = agent_cfg.get("access_token") or ""
    details = await fetch_meta_lead_details(leadgen_id, token, _http_client)

    name = details["full_name"]
    phone = details["phone_number"]
    email = details["email"]
    summary = details["raw_summary"]

    await save_lead(tenant_id, "meta_lead_ads", phone or email or leadgen_id, name, "Meta Lead Ad", summary)
    await enqueue_funnel_runs_for_trigger(
        tenant_id, "meta_lead_ad", name, phone, email, summary
    )


async def execute_funnel_step(run: dict) -> None:
    """Executes the current step of an automated omnichannel sales funnel (WA -> Branded Email -> WA/SMS/Retargeting)."""
    run_id = run["id"]
    tenant_id = run["tenant_id"]
    step = int(run["current_step"])
    name = run["prospect_name"]
    phone = run["prospect_phone"]
    email = run["prospect_email"]
    ctx_data = run["context_data"]

    tenant_cfg = await get_tenant_by_id(tenant_id)
    if not tenant_cfg:
        await advance_funnel_run(run_id, step, 0, "Tenant no encontrado", completed=True)
        return

    allowed, reason = await _is_tenant_allowed_to_run_ai(tenant_cfg)
    if not allowed:
        await advance_funnel_run(run_id, step, 0, f"Detenido: {reason}", completed=True)
        return

    if phone and await is_ai_paused(tenant_id, "whatsapp", phone):
        await pause_active_funnel_runs_for_contact(
            tenant_id,
            phone,
            "Pausado automáticamente: conversación bajo control humano",
        )
        return

    agents = await list_tenant_agents(tenant_id)
    wa_agent = next((a for a in agents if a["channel"] == "whatsapp" and a["is_active"]), None) or (
        agents[0] if agents else {"agent_name": "Funnel AI", "channel": "whatsapp", "system_instructions": ""}
    )

    deps = AgentDependencies(
        tenant_config=tenant_cfg,
        agent_config=wa_agent,
        channel="whatsapp",
        user_id=phone or email,
        customer_name=name,
    )

    # PASO 1: Mensaje inmediato por WhatsApp
    if step == 1:
        log_txt = "Paso 1 omitido (prospecto sin teléfono)"
        if phone:
            prompt = (
                f"Prospecto: {name}. Datos capturados: {ctx_data}. "
                f"Instrucción del embudo para WhatsApp: {run['step1_wa_prompt']}"
            )
            dec = await _run_agent_with_fallback(prompt, deps)
            msg_text = (
                dec.reply_text
                if dec.intent != "human_handoff"
                else f"¡Hola {name}! Gracias por tu interés en {tenant_cfg['company_name']}. ¿En qué podemos ayudarte hoy?"
            )

            await save_message(tenant_id, "whatsapp", phone, name, "Embudo Comercial (Paso 1 WA)", msg_text, "sales_inquiry")
            await send_outbound_message(tenant_id, "whatsapp", phone, msg_text)
            await inbox_hub.publish(
                tenant_id,
                "inbox.message",
                {"channel": "whatsapp", "user_phone": phone, "customer_name": name, "sender": "Embudo Comercial (Paso 1 WA)", "content": msg_text},
            )
            log_txt = f"Paso 1 WhatsApp enviado a {phone}"

        await advance_funnel_run(run_id, 2, int(run["step2_delay_mins"]), log_txt, completed=False)

    # PASO 2: Correo electrónico profesional con branding (logo, foto, color, botón CTA)
    elif step == 2:
        log_txt = "Paso 2 omitido (prospecto sin correo)"
        if email and "@" in email and run.get("step2_email_prompt"):
            prompt = (
                f"Redacta únicamente el cuerpo de un correo electrónico persuasivo y profesional para {name} ({email}). "
                f"Contexto del prospecto: {ctx_data}. Instrucción: {run['step2_email_prompt']}"
            )
            dec = await _run_agent_with_fallback(prompt, deps)
            email_body = (
                dec.reply_text
                if dec.intent != "human_handoff"
                else (
                    f"Hola {name},\n\nGracias por ponerte en contacto con {tenant_cfg['company_name']}. "
                    f"Quedamos a tu disposición para ayudarte a alcanzar tu objetivo."
                )
            )

            subject = run.get("step2_email_subject") or f"Seguimiento — {tenant_cfg['company_name']}"
            sent = await send_commercial_email(
                email, subject, email_body, company_name=tenant_cfg["company_name"], tenant_cfg=tenant_cfg
            )
            log_txt = f"Paso 2 Email HTML {'enviado' if sent else 'fallido'} a {email}"

        await advance_funnel_run(run_id, 3, int(run["step3_delay_mins"]), log_txt, completed=False)

    # PASO 3: Seguimiento WhatsApp + SMS opcional (Twilio) + Retargeting Meta Ads
    elif step == 3:
        logs = []
        if phone and run.get("step3_wa_prompt"):
            prompt = (
                f"Prospecto: {name}. Contexto: {ctx_data}. "
                f"Instrucción seguimiento final WhatsApp: {run['step3_wa_prompt']}"
            )
            dec = await _run_agent_with_fallback(prompt, deps)
            followup_text = (
                dec.reply_text
                if dec.intent != "human_handoff"
                else f"Hola {name}, ¿pudiste revisar nuestra información? Avísame si deseas agendar una breve llamada."
            )

            await save_message(tenant_id, "whatsapp", phone, name, "Embudo Comercial (Paso 3 Follow-up)", followup_text, "sales_inquiry")
            await send_outbound_message(tenant_id, "whatsapp", phone, followup_text)
            await inbox_hub.publish(
                tenant_id,
                "inbox.message",
                {"channel": "whatsapp", "user_phone": phone, "customer_name": name, "sender": "Embudo Comercial (Paso 3 Follow-up)", "content": followup_text},
            )
            logs.append(f"Follow-up WA enviado a {phone}")

        if phone and run.get("step3_send_sms"):
            sms_base = (run.get("step3_sms_prompt") or "").strip()
            sms_text = sms_base or f"Hola {name}, te escribimos de {tenant_cfg['company_name']}. Revisa tu correo y WhatsApp para continuar."
            _, sms_log = await send_sms_message(phone, sms_text, tenant_cfg=tenant_cfg, client=_http_client)
            await save_message(tenant_id, "sms", phone, name, "Embudo Comercial (SMS Rescate)", sms_text, "sales_inquiry")
            await inbox_hub.publish(
                tenant_id,
                "inbox.message",
                {"channel": "sms", "user_phone": phone, "customer_name": name, "sender": "Embudo Comercial (SMS Rescate)", "content": sms_text},
            )
            logs.append(sms_log)

        if run.get("sync_meta_retargeting"):
            sync_res = await sync_lead_to_meta_custom_audience(
                tenant_cfg.get("meta_audience_id", ""),
                tenant_cfg.get("ads_access_token", ""),
                email=email,
                phone=phone,
            )
            logs.append(sync_res)

        await advance_funnel_run(
            run_id, 4, 0, " | ".join(logs) or "Embudo completado", completed=True
        )