import asyncio
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText
import html
import smtplib
import ssl
from app.config import SMTP_FROM_EMAIL, SMTP_HOST, SMTP_PASSWORD, SMTP_PORT, SMTP_USER
from app.security import safe_hex_color, safe_http_url, sanitize_header_value


def render_branded_email_html(
    body_text: str,
    company_name: str = "Algorithm Soluciones",
    tenant_cfg: dict | None = None,
) -> str:
    """
    Generates a responsive, email-client-safe HTML email (Gmail, Outlook, Apple Mail)
    customized with the tenant's logo, hero photo/banner, brand color, CTA button, and signature.
    """
    t_cfg = tenant_cfg or {}
    brand_color = safe_hex_color(t_cfg.get("email_brand_color", "#6366f1"))
    logo_url = safe_http_url(t_cfg.get("email_logo_url", ""))
    banner_url = safe_http_url(t_cfg.get("email_banner_url", ""))
    cta_text = html.escape((t_cfg.get("email_cta_text") or "").strip()[:60])
    cta_url = safe_http_url(t_cfg.get("email_cta_url", ""))
    signature = (t_cfg.get("email_signature") or "").strip()
    website = safe_http_url(t_cfg.get("website", ""))

    safe_company = html.escape(company_name or "Equipo Comercial")

    header_block = (
        f'<img src="{html.escape(logo_url, quote=True)}" alt="{safe_company}" '
        f'style="max-height:48px;max-width:220px;display:block;margin:0 auto;border:0;" />'
        if logo_url
        else f'<div style="font-size:20px;font-weight:800;color:#0f172a;letter-spacing:-0.02em;">{safe_company}</div>'
    )

    banner_block = (
        f'<tr><td style="padding:0;">'
        f'<img src="{html.escape(banner_url, quote=True)}" alt="Imagen destacada" '
        f'style="width:100%;max-width:600px;height:auto;display:block;border:0;" />'
        f"</td></tr>"
        if banner_url
        else ""
    )

    paragraphs = "".join(
        f'<p style="margin:0 0 14px;font-size:15px;line-height:1.62;color:#334155;">{html.escape(line)}</p>'
        for line in (body_text or "").strip().splitlines()
        if line.strip()
    )

    cta_block = (
        f'<div style="margin:26px 0 10px;text-align:center;">'
        f'<a href="{html.escape(cta_url, quote=True)}" '
        f'style="display:inline-block;background-color:{brand_color};color:#ffffff;'
        f'text-decoration:none;font-weight:700;font-size:15px;padding:13px 28px;'
        f'border-radius:10px;">{cta_text}</a></div>'
        if cta_text and cta_url
        else ""
    )

    sig_html = (
        "<br/>".join(html.escape(line) for line in signature.splitlines() if line.strip())
        if signature
        else f"Atentamente,<br/><strong>Equipo {safe_company}</strong>"
    )
    web_link = (
        f'<div style="margin-top:6px;"><a href="{html.escape(website, quote=True)}" '
        f'style="color:{brand_color};text-decoration:none;">{html.escape(website)}</a></div>'
        if website
        else ""
    )

    return f"""<!DOCTYPE html>
<html lang="es">
<head><meta charset="UTF-8"><meta name="viewport" content="width=device-width,initial-scale=1.0"></head>
<body style="margin:0;padding:0;background-color:#f1f5f9;font-family:-apple-system,BlinkMacSystemFont,'Segoe UI',Roboto,Helvetica,Arial,sans-serif;">
  <table role="presentation" width="100%" cellspacing="0" cellpadding="0" style="background-color:#f1f5f9;padding:28px 12px;">
    <tr>
      <td align="center">
        <table role="presentation" width="100%" cellspacing="0" cellpadding="0" style="max-width:600px;background-color:#ffffff;border-radius:14px;overflow:hidden;border:1px solid #e2e8f0;">
          <tr><td style="height:6px;background-color:{brand_color};line-height:6px;font-size:6px;">&nbsp;</td></tr>
          <tr>
            <td align="center" style="padding:24px 28px 18px;border-bottom:1px solid #f1f5f9;">
              {header_block}
            </td>
          </tr>
          {banner_block}
          <tr>
            <td style="padding:28px 32px 24px;">
              {paragraphs}
              {cta_block}
              <div style="margin-top:26px;padding-top:18px;border-top:1px solid #e2e8f0;font-size:13.5px;line-height:1.55;color:#475569;">
                {sig_html}
              </div>
            </td>
          </tr>
          <tr>
            <td align="center" style="background-color:#f8fafc;padding:16px 24px;font-size:12px;color:#64748b;border-top:1px solid #e2e8f0;">
              <div>Enviado por {safe_company}</div>
              {web_link}
              <div style="margin-top:6px;font-size:11px;color:#94a3b8;">Si no deseas recibir más seguimiento comercial, responde a este correo indicando BAJA.</div>
            </td>
          </tr>
        </table>
      </td>
    </tr>
  </table>
</body>
</html>"""


def _send_smtp_sync(
    host: str,
    port: int,
    user: str,
    password: str,
    from_addr: str,
    to_addr: str,
    subject: str,
    plain_body: str,
    html_body: str,
) -> None:
    msg = MIMEMultipart("alternative")
    msg["Subject"] = sanitize_header_value(subject, 180)
    msg["From"] = sanitize_header_value(from_addr, 140)
    msg["To"] = sanitize_header_value(to_addr, 140)
    msg.attach(MIMEText(plain_body, "plain", "utf-8"))
    msg.attach(MIMEText(html_body, "html", "utf-8"))

    ssl_ctx = ssl.create_default_context()
    if int(port) == 465:
        with smtplib.SMTP_SSL(host, port, timeout=12, context=ssl_ctx) as server:
            server.ehlo()
            if user and password:
                server.login(user, password)
            server.sendmail(from_addr, [to_addr], msg.as_string())
    else:
        with smtplib.SMTP(host, port, timeout=12) as server:
            server.ehlo()
            server.starttls(context=ssl_ctx)
            server.ehlo()
            if user and password:
                server.login(user, password)
            server.sendmail(from_addr, [to_addr], msg.as_string())


async def send_commercial_email(
    to_email: str,
    subject: str,
    body_text: str,
    company_name: str = "Algorithm Soluciones",
    tenant_cfg: dict | None = None,
) -> bool:
    clean_to = sanitize_header_value(to_email, 140)
    if not clean_to or "@" not in clean_to:
        return False

    t_cfg = tenant_cfg or {}
    host = (t_cfg.get("smtp_host") or SMTP_HOST or "").strip()
    port = int(t_cfg.get("smtp_port") or SMTP_PORT or 587)
    user = (t_cfg.get("smtp_user") or SMTP_USER or "").strip()
    password = (t_cfg.get("smtp_password") or SMTP_PASSWORD or "").strip()
    from_addr = (t_cfg.get("smtp_user") or SMTP_FROM_EMAIL or "").strip()

    html_card = render_branded_email_html(body_text, company_name=company_name, tenant_cfg=t_cfg)

    if not host:
        print(f"[EMAIL SIMULATED OUTBOX -> {clean_to}] Subject: {subject}\n{body_text}\n")
        return True

    try:
        await asyncio.to_thread(
            _send_smtp_sync,
            host,
            port,
            user,
            password,
            from_addr,
            clean_to,
            subject,
            body_text,
            html_card,
        )
        return True
    except Exception as exc:
        print(f"[SMTP ERROR -> {clean_to}]: {exc}")
        return False