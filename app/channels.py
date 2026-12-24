import re
from typing import Any, Optional
import httpx

GRAPH_BASE = "https://graph.facebook.com/v26.0"

WHATSAPP_TEMPLATE_CATEGORIES = ("UTILITY", "MARKETING", "AUTHENTICATION")
WHATSAPP_TEMPLATE_LANGUAGES = (
    ("es_MX", "Español (México)"),
    ("es", "Español"),
    ("es_ES", "Español (España)"),
    ("en_US", "English (US)"),
)


def sanitize_waba_id(waba_id: str) -> str:
    """Strictly validates WhatsApp Business Account ID as digits-only (prevents Graph API path traversal)."""
    clean = str(waba_id or "").strip()
    if re.fullmatch(r"\d{5,32}", clean):
        return clean
    return ""


def normalize_template_name(name: str) -> str:
    """Normalizes a WhatsApp template name to Meta's required lowercase alphanumeric + underscore format."""
    raw = str(name or "").strip().lower()
    raw = re.sub(r"[\s\-]+", "_", raw)
    raw = re.sub(r"[^a-z0-9_]", "", raw)
    raw = re.sub(r"_+", "_", raw).strip("_")[:512]
    return raw if re.fullmatch(r"[a-z0-9_]{1,512}", raw) else ""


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


def _extract_template_body(components: Any) -> str:
    if not isinstance(components, list):
        return ""
    for comp in components:
        if isinstance(comp, dict) and str(comp.get("type") or "").upper() == "BODY":
            return str(comp.get("text") or "").strip()
    return ""


async def list_whatsapp_templates(
    waba_id: str,
    access_token: str,
    limit: int = 50,
    client: Optional[httpx.AsyncClient] = None,
) -> dict[str, Any]:
    """Fetches WhatsApp Business message templates via Meta Graph API (whatsapp_business_management)."""
    clean_waba = sanitize_waba_id(waba_id)
    if not clean_waba:
        return {
            "ok": False,
            "items": [],
            "status_code": 400,
            "detail": "WABA ID no configurado o inválido (debe contener solo dígitos).",
        }
    clean_token = str(access_token or "").strip()
    if not clean_token:
        return {
            "ok": False,
            "items": [],
            "status_code": 400,
            "detail": "Token de acceso de WhatsApp no configurado en este canal.",
        }

    url = f"{GRAPH_BASE}/{clean_waba}/message_templates"
    headers = {"Authorization": f"Bearer {clean_token}"}
    params = {
        "fields": "id,name,status,category,language,components",
        "limit": min(max(int(limit), 1), 100),
    }

    try:
        if client is not None:
            res = await client.get(url, headers=headers, params=params)
        else:
            async with httpx.AsyncClient(timeout=12.0) as http:
                res = await http.get(url, headers=headers, params=params)
    except Exception as exc:
        print(f"[WHATSAPP TEMPLATES LIST NETWORK ERROR]: {exc}", flush=True)
        return {"ok": False, "items": [], "status_code": 0, "detail": str(exc)}

    if res.status_code >= 400:
        err_info = _classify_meta_error(res.status_code, res.text)
        print(f"[WHATSAPP TEMPLATES LIST ERROR {res.status_code}]: {err_info['detail']}", flush=True)
        return {
            "ok": False,
            "items": [],
            "status_code": res.status_code,
            "detail": err_info["detail"],
        }

    try:
        payload = res.json()
    except Exception:
        return {
            "ok": False,
            "items": [],
            "status_code": res.status_code,
            "detail": "Respuesta inesperada de Meta Graph API.",
        }

    raw_items = payload.get("data") or []
    items = []
    for item in raw_items:
        if not isinstance(item, dict):
            continue
        items.append(
            {
                "id": str(item.get("id") or ""),
                "name": str(item.get("name") or ""),
                "status": str(item.get("status") or "UNKNOWN").upper(),
                "category": str(item.get("category") or "").upper(),
                "language": str(item.get("language") or ""),
                "body": _extract_template_body(item.get("components")),
            }
        )
    return {"ok": True, "items": items, "status_code": res.status_code, "detail": "ok"}


async def create_whatsapp_template(
    waba_id: str,
    access_token: str,
    name: str,
    category: str,
    language: str,
    body_text: str,
    client: Optional[httpx.AsyncClient] = None,
) -> dict[str, Any]:
    """Creates a WhatsApp Business message template via Meta Graph API (whatsapp_business_management)."""
    clean_waba = sanitize_waba_id(waba_id)
    if not clean_waba:
        return {
            "ok": False,
            "status_code": 400,
            "detail": "WABA ID no configurado o inválido (debe contener solo dígitos).",
        }
    clean_token = str(access_token or "").strip()
    if not clean_token:
        return {
            "ok": False,
            "status_code": 400,
            "detail": "Token de acceso de WhatsApp no configurado en este canal.",
        }
    clean_name = normalize_template_name(name)
    if not clean_name:
        return {
            "ok": False,
            "status_code": 400,
            "detail": "Nombre de plantilla inválido. Usa solo letras minúsculas, números y guiones bajos.",
        }
    clean_cat = str(category or "").strip().upper()
    if clean_cat not in WHATSAPP_TEMPLATE_CATEGORIES:
        return {
            "ok": False,
            "status_code": 400,
            "detail": "Categoría inválida. Debe ser UTILITY, MARKETING o AUTHENTICATION.",
        }
    clean_lang = str(language or "").strip()
    if not re.fullmatch(r"[a-z]{2}(?:_[A-Z]{2})?", clean_lang):
        return {
            "ok": False,
            "status_code": 400,
            "detail": "Idioma inválido (ej. es_MX, es, es_ES o en_US).",
        }
    clean_body = str(body_text or "").strip()
    if not clean_body or len(clean_body) > 1024:
        return {
            "ok": False,
            "status_code": 400,
            "detail": "El cuerpo de la plantilla es obligatorio y debe tener máximo 1024 caracteres.",
        }

    url = f"{GRAPH_BASE}/{clean_waba}/message_templates"
    headers = {
        "Authorization": f"Bearer {clean_token}",
        "Content-Type": "application/json",
    }
    payload = {
        "name": clean_name,
        "category": clean_cat,
        "language": clean_lang,
        "components": [
            {
                "type": "BODY",
                "text": clean_body,
            }
        ],
    }

    try:
        if client is not None:
            res = await client.post(url, json=payload, headers=headers)
        else:
            async with httpx.AsyncClient(timeout=12.0) as http:
                res = await http.post(url, json=payload, headers=headers)
    except Exception as exc:
        print(f"[WHATSAPP TEMPLATES CREATE NETWORK ERROR]: {exc}", flush=True)
        return {"ok": False, "status_code": 0, "detail": str(exc)}

    if res.status_code >= 400:
        err_info = _classify_meta_error(res.status_code, res.text)
        print(f"[WHATSAPP TEMPLATES CREATE ERROR {res.status_code}]: {err_info['detail']}", flush=True)
        return {
            "ok": False,
            "status_code": res.status_code,
            "detail": err_info["detail"],
        }

    try:
        data = res.json()
    except Exception:
        data = {}
    return {
        "ok": True,
        "status_code": res.status_code,
        "id": str(data.get("id") or ""),
        "name": clean_name,
        "status": str(data.get("status") or "PENDING").upper(),
        "category": str(data.get("category") or clean_cat).upper(),
        "language": clean_lang,
        "detail": "created",
    }
