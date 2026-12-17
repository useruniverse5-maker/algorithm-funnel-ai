from typing import Optional
import httpx


def _normalize_e164(phone: str) -> str:
    raw = (phone or "").strip()
    digits = "".join(ch for ch in raw if ch.isdigit())
    if not digits:
        return ""
    return f"+{digits}"


async def send_sms_message(
    to_phone: str,
    body_text: str,
    tenant_cfg: dict | None = None,
    client: Optional[httpx.AsyncClient] = None,
) -> tuple[bool, str]:
    """
    Sends an SMS via the tenant's own Twilio credentials (BYO Twilio model).
    Falls back to a clean simulation log if Twilio is not configured yet.
    """
    to_e164 = _normalize_e164(to_phone)
    if not to_e164:
        return False, "Teléfono inválido para SMS"

    t_cfg = tenant_cfg or {}
    account_sid = (t_cfg.get("twilio_account_sid") or "").strip()
    auth_token = (t_cfg.get("twilio_auth_token") or "").strip()
    from_number = (t_cfg.get("twilio_from_number") or "").strip()

    clean_body = (body_text or "").strip()[:300]
    if "stop" not in clean_body.lower():
        clean_body = f"{clean_body} (Responde STOP para cancelar)"

    if not account_sid or not auth_token or not from_number:
        print(f"[SMS SIMULATED OUTBOX -> {to_e164}]: {clean_body}")
        return True, f"SMS simulado hacia {to_e164} (configura Twilio en Ajustes para envío real)"

    url = f"https://api.twilio.com/2010-04-01/Accounts/{account_sid}/Messages.json"
    payload = {
        "To": to_e164,
        "From": from_number,
        "Body": clean_body,
    }

    http = client or httpx.AsyncClient(timeout=10.0)
    try:
        res = await http.post(url, data=payload, auth=(account_sid, auth_token))
        if res.status_code >= 400:
            err = res.text[:160]
            print(f"[TWILIO SMS ERROR {res.status_code}]: {err}")
            return False, f"Error Twilio ({res.status_code})"
        return True, f"SMS real enviado a {to_e164}"
    except Exception as exc:
        print(f"[TWILIO SMS EXCEPTION]: {exc}")
        return False, "Error de red enviando SMS"