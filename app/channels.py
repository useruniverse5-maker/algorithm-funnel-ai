from typing import Any, Optional
import httpx

GRAPH_BASE = "https://graph.facebook.com/v26.0"


def normalize_whatsapp_number(phone: str) -> str:
    """Normalizes WhatsApp numbers for Meta Cloud API (fixes Mexico 521 -> 52)."""
    clean = str(phone or "").replace("+", "").strip()
    digits = "".join(ch for ch in clean if ch.isdigit())
    if digits.startswith("521") and len(digits) == 13:
        return "52" + digits[3:]
    return digits or clean


def _extract_whatsapp_message_content(msg: dict) -> tuple[str, str]:
    """Extracts displayable text and media_type ('', 'audio', 'image', 'document', 'video', 'location', 'sticker')."""
    msg_type = str(msg.get("type") or "").strip().lower()

    # Plain text (explicit or implicit)
    text_body = str((msg.get("text") or {}).get("body") or "").strip()
    if text_body and (not msg_type or msg_type == "text"):
        return text_body, ""

    # Interactive button / list replies -> treat as normal user text for AI
    if msg_type == "interactive" or isinstance(msg.get("interactive"), dict):
        inter = msg.get("interactive") or {}
        btn_reply = inter.get("button_reply") or {}
        list_reply = inter.get("list_reply") or {}
        selected = (
            str(btn_reply.get("title") or "").strip()
            or str(list_reply.get("title") or "").strip()
            or str(list_reply.get("description") or "").strip()
            or str(btn_reply.get("id") or list_reply.get("id") or "").strip()
        )
        return selected, ""

    # Legacy template quick-reply button -> treat as normal user text
    if msg_type == "button" or isinstance(msg.get("button"), dict):
        btn = msg.get("button") or {}
        selected = str(btn.get("text") or btn.get("payload") or "").strip()
        return selected, ""

    if msg_type == "audio":
        return "[Audio recibido]", "audio"

    if msg_type == "image":
        caption = str((msg.get("image") or {}).get("caption") or "").strip()
        return (f"[Imagen recibida] {caption}" if caption else "[Imagen recibida]"), "image"

    if msg_type == "document":
        doc = msg.get("document") or {}
        fname = str(doc.get("filename") or "").strip()[:120]
        caption = str(doc.get("caption") or "").strip()
        base = f"[Documento: {fname}]" if fname else "[Documento recibido]"
        return (f"{base} {caption}" if caption else base), "document"

    if msg_type == "video":
        caption = str((msg.get("video") or {}).get("caption") or "").strip()
        return (f"[Video recibido] {caption}" if caption else "[Video recibido]"), "video"

    if msg_type == "location":
        loc = msg.get("location") or {}
        lat = loc.get("latitude")
        lng = loc.get("longitude")
        loc_name = str(loc.get("name") or loc.get("address") or "").strip()[:120]
        coords = f"{lat}, {lng}" if (lat is not None and lng is not None) else "coordenadas"
        base = f"[Ubicación: {coords}]"
        return (f"{base} — {loc_name}" if loc_name else base), "location"

    if msg_type == "sticker":
        return "[Sticker recibido]", "sticker"

    if text_body:
        return text_body, ""
    return "", ""


def parse_meta_webhook(payload: dict) -> list[dict]:
    """Normalizes incoming webhooks from WhatsApp (text, media, interactive, Coexistence echoes), Messenger, Instagram DM, and Meta Lead Ads."""
    events: list[dict] = []
    obj_type = payload.get("object", "")

    for entry in payload.get("entry", []):
        if obj_type == "whatsapp_business_account":
            for change in entry.get("changes", []):
                field = str(change.get("field") or "").strip()
                val = change.get("value") or {}
                phone_id = (val.get("metadata") or {}).get("phone_number_id")

                # WhatsApp Coexistence echoes (messages sent by the business owner from the mobile app)
                if field == "smb_message_echoes":
                    echo_items = val.get("message_echoes") or val.get("messages") or []
                    for echo in echo_items:
                        echo_id = str(echo.get("id") or "").strip()
                        customer_phone = str(echo.get("to") or "").strip()
                        text, media_type = _extract_whatsapp_message_content(echo)
                        if echo_id and customer_phone and text:
                            events.append(
                                {
                                    "event_type": "whatsapp_echo",
                                    "channel": "whatsapp",
                                    "channel_account_id": str(phone_id or ""),
                                    "message_id": echo_id,
                                    "user_phone": customer_phone,
                                    "text": text,
                                    "media_type": media_type,
                                }
                            )
                    continue

                contacts = val.get("contacts") or []
                first_contact = contacts[0] if contacts and isinstance(contacts[0], dict) else {}
                profile = first_contact.get("profile") if isinstance(first_contact.get("profile"), dict) else {}
                name = str(profile.get("name") or "Cliente WhatsApp")[:80]
                for msg in val.get("messages", []):
                    msg_id = str(msg.get("id") or "").strip()
                    sender_from = str(msg.get("from") or "").strip()
                    text, media_type = _extract_whatsapp_message_content(msg)
                    if msg_id and sender_from and text:
                        events.append(
                            {
                                "event_type": "chat_message",
                                "channel": "whatsapp",
                                "channel_account_id": str(phone_id or ""),
                                "message_id": msg_id,
                                "sender_id": sender_from,
                                "sender_name": name,
                                "text": text,
                                "media_type": media_type,
                            }
                        )

        elif obj_type in {"page", "instagram"}:
            channel_name = "messenger" if obj_type == "page" else "instagram"
            entry_id = str(entry.get("id") or "").strip()

            # 1. Direct messages (standard Meta messaging array for Page / Instagram DM)
            for msg_event in entry.get("messaging", []):
                msg_obj = msg_event.get("message") or {}
                if msg_obj.get("is_echo"):
                    continue
                text = str(msg_obj.get("text") or "").strip()
                mid = msg_obj.get("mid")
                sender_psid = str((msg_event.get("sender") or {}).get("id") or "").strip()
                recipient_id = str((msg_event.get("recipient") or {}).get("id") or "").strip()
                account_id = entry_id or recipient_id
                if text and mid and sender_psid:
                    events.append(
                        {
                            "event_type": "chat_message",
                            "channel": channel_name,
                            "channel_account_id": account_id,
                            "message_id": str(mid),
                            "sender_id": sender_psid,
                            "sender_name": f"Usuario {channel_name.capitalize()}",
                            "text": text,
                        }
                    )

            # 2. Meta Lead Ads Instant Form submissions (leadgen) & IG Graph changes.messages
            for change in entry.get("changes", []):
                field = change.get("field")
                val = change.get("value") or {}
                if field == "leadgen":
                    leadgen_id = str(val.get("leadgen_id", "")).strip()
                    if leadgen_id:
                        events.append(
                            {
                                "event_type": "meta_lead_ad",
                                "channel": "messenger",
                                "channel_account_id": str(val.get("page_id") or entry_id),
                                "message_id": f"leadgen.{leadgen_id}",
                                "leadgen_id": leadgen_id,
                                "form_id": str(val.get("form_id", "")),
                            }
                        )
                elif field == "messages" and obj_type == "instagram":
                    msg_obj = val.get("message") or {}
                    if msg_obj.get("is_echo"):
                        continue
                    text = str(msg_obj.get("text") or "").strip()
                    mid = msg_obj.get("mid")
                    sender_psid = str((val.get("sender") or {}).get("id") or "").strip()
                    recipient_id = str((val.get("recipient") or {}).get("id") or "").strip()
                    account_id = entry_id or recipient_id
                    if text and mid and sender_psid:
                        events.append(
                            {
                                "event_type": "chat_message",
                                "channel": "instagram",
                                "channel_account_id": account_id,
                                "message_id": str(mid),
                                "sender_id": sender_psid,
                                "sender_name": "Usuario Instagram",
                                "text": text,
                            }
                        )
    return events


async def fetch_meta_lead_details(
    leadgen_id: str, access_token: str, client: Optional[httpx.AsyncClient] = None
) -> dict:
    """Retrieves full_name, email, and phone_number from Meta Graph API for a Lead Ad submission."""
    if not access_token:
        return {
            "full_name": "Lead Meta Ads",
            "email": "",
            "phone_number": "",
            "raw_summary": f"Lead ID {leadgen_id} (configura token Meta para descargar campos)",
        }
    http = client or httpx.AsyncClient(timeout=10.0)
    url = f"{GRAPH_BASE}/{leadgen_id}"
    res = await http.get(url, params={"access_token": access_token})
    if res.status_code >= 400:
        return {
            "full_name": "Lead Meta Ads",
            "email": "",
            "phone_number": "",
            "raw_summary": f"Error Graph API leadgen: {res.text[:150]}",
        }
    data = res.json()
    fields = {}
    for item in data.get("field_data", []):
        vals = item.get("values", [])
        if vals:
            fields[item.get("name", "")] = vals[0]

    name = fields.get("full_name") or fields.get("first_name") or "Prospecto Meta Ads"
    email = fields.get("email", "")
    phone = fields.get("phone_number", "")
    summary = ", ".join(f"{k}: {v}" for k, v in fields.items())
    return {
        "full_name": name,
        "email": email,
        "phone_number": phone,
        "raw_summary": summary or f"Formulario Meta Lead Ads ({leadgen_id})",
    }


def _classify_meta_error(status_code: int, body_text: str) -> dict[str, Any]:
    """Identifies Meta Graph API errors including the 24-hour messaging window policy."""
    error_code = None
    error_subcode = None
    message = body_text[:300]
    try:
        parsed = httpx.Response(status_code=status_code, text=body_text).json()
        err = parsed.get("error") or {}
        error_code = err.get("code")
        error_subcode = err.get("error_subcode")
        message = str(err.get("message") or message)
    except Exception:
        pass

    msg_low = message.lower()
    window_expired = (
        error_code in {10, 131047}
        or error_subcode in {2018278, 2534022}
        or "outside of allowed window" in msg_low
        or "24 hour" in msg_low
        or "24-hour" in msg_low
        or "re-engagement" in msg_low
    )
    return {
        "ok": False,
        "status_code": status_code,
        "error_code": error_code,
        "error_subcode": error_subcode,
        "window_expired": window_expired,
        "detail": (
            "Ventana de mensajería de 24h expirada en Meta. Espera un nuevo mensaje del cliente o usa plantilla aprobada."
            if window_expired
            else message
        ),
    }


async def send_channel_reply(
    channel: str,
    recipient_id: str,
    text: str,
    channel_account_id: Optional[str],
    access_token: str,
    client: Optional[httpx.AsyncClient] = None,
) -> dict[str, Any]:
    if channel in {"web_widget", "meta_ads_copilot", "email_agent", "google_ads", "web_form"}:
        return {"ok": True, "skipped": True, "detail": "internal_channel"}

    if not access_token:
        print(f"[{channel.upper()} OUTBOX -> {recipient_id}]: {text}", flush=True)
        return {"ok": True, "simulated": True, "detail": "no_access_token"}

    http = client or httpx.AsyncClient(timeout=10.0)
    headers = {"Authorization": f"Bearer {access_token}", "Content-Type": "application/json"}

    if channel == "whatsapp":
        if not channel_account_id:
            print(f"[WHATSAPP OUTBOX (No Phone ID) -> {recipient_id}]: {text}", flush=True)
            return {"ok": False, "status_code": 0, "window_expired": False, "detail": "missing_phone_number_id"}
        url = f"{GRAPH_BASE}/{channel_account_id}/messages"
        payload = {
            "messaging_product": "whatsapp",
            "to": normalize_whatsapp_number(recipient_id),
            "type": "text",
            "text": {"body": text},
        }
    elif channel in {"messenger", "instagram"}:
        clean_acct = str(channel_account_id or "").strip()
        target_node = clean_acct if clean_acct else "me"
        url = f"{GRAPH_BASE}/{target_node}/messages"
        payload = {
            "recipient": {"id": recipient_id},
            "messaging_type": "RESPONSE",
            "message": {"text": text},
        }
    else:
        return {"ok": True, "skipped": True, "detail": "unsupported_channel"}

    try:
        res = await http.post(url, json=payload, headers=headers)
    except Exception as exc:
        print(f"[{channel.upper()} NETWORK ERROR]: {exc}", flush=True)
        return {"ok": False, "status_code": 0, "window_expired": False, "detail": str(exc)}

    if res.status_code >= 400:
        err_info = _classify_meta_error(res.status_code, res.text)
        print(f"[{channel.upper()} API ERROR {res.status_code}]: {err_info['detail']}", flush=True)
        return err_info

    return {"ok": True, "status_code": res.status_code, "window_expired": False, "detail": "sent"}
