import hashlib
import httpx


async def fetch_meta_ads_summary(
    ad_account_id: str, access_token: str, date_preset: str = "yesterday"
) -> str:
    """Fetches campaign spend, CTR, and lead conversion metrics from Meta Marketing API v26.0."""
    if not ad_account_id or not access_token:
        return (
            "Meta Ads no está conectado todavía en esta cuenta. Pide al administrador que añada "
            "el Ad Account ID (act_...) y el Marketing API Token en la pestaña 'Empresa & Ads'."
        )

    clean_acct = ad_account_id if ad_account_id.startswith("act_") else f"act_{ad_account_id}"
    url = f"https://graph.facebook.com/v26.0/{clean_acct}/insights"
    params = {
        "fields": "campaign_name,spend,impressions,clicks,ctr,actions",
        "level": "campaign",
        "date_preset": date_preset,
        "access_token": access_token,
    }
    async with httpx.AsyncClient(timeout=12.0) as client:
        res = await client.get(url, params=params)
        if res.status_code >= 400:
            return f"Error leyendo métricas de Meta Ads ({res.status_code}): {res.text[:220]}"
        data = res.json().get("data", [])

    if not data:
        return f"Sin gasto ni actividad registrada en {clean_acct} para el periodo '{date_preset}'."

    lines = []
    for row in data:
        name = row.get("campaign_name", "Campaña")
        spend = row.get("spend", "0")
        ctr = round(float(row.get("ctr", 0)), 2)
        leads = 0
        for act in row.get("actions", []):
            if act.get("action_type") in {
                "lead",
                "onsite_conversion.messaging_conversation_started_7d",
            }:
                leads += int(float(act.get("value", 0)))
        cpl = round(float(spend) / leads, 2) if leads > 0 else "N/A"
        lines.append(
            f"- {name}: Gasto ${spend} | CTR {ctr}% | Leads/Chats: {leads} | CPL: ${cpl}"
        )

    return "\n".join(lines)


async def sync_lead_to_meta_custom_audience(
    audience_id: str, access_token: str, email: str = "", phone: str = ""
) -> str:
    """Hashes prospect email/phone with SHA-256 and uploads to a Meta Custom Audience for retargeting ads."""
    if not audience_id or not access_token:
        return "Retargeting Meta Ads omitido (sin Audience ID configurado)."

    schema = []
    row = []
    if email and "@" in email:
        schema.append("EMAIL")
        row.append(hashlib.sha256(email.strip().lower().encode("utf-8")).hexdigest())
    if phone:
        digits = "".join(ch for ch in phone if ch.isdigit())
        if digits:
            schema.append("PHONE")
            row.append(hashlib.sha256(digits.encode("utf-8")).hexdigest())

    if not schema:
        return "Sin email ni teléfono válido para sincronizar audiencia."

    url = f"https://graph.facebook.com/v26.0/{audience_id}/users"
    payload = {
        "payload": {"schema": schema, "data": [row]},
        "access_token": access_token,
    }
    async with httpx.AsyncClient(timeout=10.0) as client:
        res = await client.post(url, json=payload)
        if res.status_code >= 400:
            return f"Error sincronizando audiencia Meta ({res.status_code}): {res.text[:140]}"
    return f"Sincronizado en Audiencia Retargeting Meta ({audience_id})"