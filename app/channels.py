from typing import Optional
import httpx

GRAPH_BASE = "https://graph.facebook.com/v26.0"


def normalize_whatsapp_number(phone: str) -> str:
    """Normalizes WhatsApp numbers for Meta Cloud API (fixes Mexico 521 -> 52)."""
    clean = str(phone or "").replace("+", "").strip()
    digits = "".join(ch for ch in clean if ch.isdigit())
    if digits.startswith("521") and len(digits) == 13:
        return "52" + digits[3:]
    return digits or clean


def parse_meta_webhook(payload: dict) -> list[dict]:
    """Normalizes incoming webhooks from WhatsApp, Messenger, Instagram DM, and Meta Lead Ads."""
    events = []
    obj_type = payload.get("object", "")

    for entry in payload.get("entry", []):
        if obj_type == "whatsapp_business_account":
            for change in entry.get("changes", []):
                val = change.get("value", {})
                phone_id = val.get("metadata", {}).get("phone_number_id")
                contacts = val.get("contacts") or []
                first_contact = contacts[0] if contacts and isinstance(contacts[0], dict) else {}
                profile = first_contact.get("profile") if isinstance(first_contact.get("profile"), dict) else {}
                name = str(profile.get("name") or "Cliente WhatsApp")[:80]
                for msg in val.get("messages", []):
                    text = msg.get("text", {}).get("body", "").strip()
                    if text:
                        events.append(
                            {
                                "event_type": "chat_message",
                                "channel": "whatsapp",
                                "channel_account_id": phone_id,
                                "message_id": msg["id"],
                                "sender_id": msg["from"],
                                "sender_name": name,
                                "text": text,
                            }
                        )

        elif obj_type in {"page", "instagram"}:
            channel_name = "messenger" if obj_type == "page" else "instagram"
            page_or_ig_id = entry.get("id")

            # 1. Direct messages
            for msg_event in entry.get("messaging", []):
                if msg_event.get("message", {}).get("is_echo"):
                    continue
                text = msg_event.get("message", {}).get("text", "").strip()
                mid = msg_event.get("message", {}).get("mid")
                sender_psid = msg_event.get("sender", {}).get("id")
                if text and mid and sender_psid:
                    events.append(
                        {
                            "event_type": "chat_message",
                            "channel": channel_name,
                            "channel_account_id": page_or_ig_id,
                            "message_id": mid,
                            "sender_id": sender_psid,
                            "sender_name": f"Usuario {channel_name.capitalize()}",
                            "text": text,
                        }
                    )

            # 2. Meta Lead Ads Instant Form submissions (leadgen)
            for change in entry.get("changes", []):
                if change.get("field") == "leadgen":
                    val = change.get("value", {})
                    leadgen_id = str(val.get("leadgen_id", ""))
                    if leadgen_id:
                        events.append(
                            {
                                "event_type": "meta_lead_ad",
                                "channel": "messenger",
                                "channel_account_id": str(val.get("page_id") or page_or_ig_id),
                                "message_id": f"leadgen.{leadgen_id}",
                                "leadgen_id": leadgen_id,
                                "form_id": str(val.get("form_id", "")),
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


async def send_channel_reply(
    channel: str,
    recipient_id: str,
    text: str,
    channel_account_id: Optional[str],
    access_token: str,
    client: Optional[httpx.AsyncClient] = None,
) -> None:
    if channel in {"web_widget", "meta_ads_copilot", "email_agent"}:
        return

    if not access_token:
        print(f"[{channel.upper()} OUTBOX -> {recipient_id}]: {text}", flush=True)
        return

    http = client or httpx.AsyncClient(timeout=10.0)
    headers = {"Authorization": f"Bearer {access_token}", "Content-Type": "application/json"}

    if channel == "whatsapp":
        if not channel_account_id:
            print(f"[WHATSAPP OUTBOX (No Phone ID) -> {recipient_id}]: {text}", flush=True)
            return
        url = f"{GRAPH_BASE}/{channel_account_id}/messages"
        payload = {
            "messaging_product": "whatsapp",
            "to": normalize_whatsapp_number(recipient_id),
            "type": "text",
            "text": {"body": text},
        }
    elif channel in {"messenger", "instagram"}:
        url = f"{GRAPH_BASE}/me/messages"
        payload = {
            "recipient": {"id": recipient_id},
            "messaging_type": "RESPONSE",
            "message": {"text": text},
        }
    else:
        return

    res = await http.post(url, json=payload, headers=headers)
    if res.status_code >= 400:
        print(f"[{channel.upper()} API ERROR {res.status_code}]: {res.text}", flush=True)