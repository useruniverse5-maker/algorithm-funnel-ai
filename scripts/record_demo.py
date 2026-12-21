"""
Script automatizado con Playwright para grabar el video demo profesional 1920x1080
de Algorithm Operations AI contra el servidor local (http://localhost:8000).

- Usa un tenant temporal aislado ("Algorithm Soluciones Demo") con datos ficticios en español.
- No lee, imprime ni modifica ningún secreto de `.env`.
- Genera:
    ./demo_output/demo_completo.mp4  (H.264 1920x1080 compatible con Windows, WhatsApp y CapCut)
    ./demo_output/screenshots/01_landing.png .. 06_inventory_orders.png
    ./demo_output/guion_demo.md      (guion en español sincronizado con timestamps exactos)
- Elimina completamente el tenant temporal y sus registros de PostgreSQL y Redis al terminar.
"""
from __future__ import annotations

import json
import os
from pathlib import Path
import re
import subprocess
import sys
import threading
import time
from typing import Any
from urllib.parse import quote

from playwright.sync_api import Page, sync_playwright

try:
    import imageio_ffmpeg
except ImportError:
    imageio_ffmpeg = None

REPO_ROOT = Path(__file__).resolve().parents[1]
OUTPUT_DIR = REPO_ROOT / "demo_output"
SCREENSHOTS_DIR = OUTPUT_DIR / "screenshots"
LANDING_HTML = REPO_ROOT / "landing" / "index.html"
BASE_URL = os.getenv("DEMO_BASE_URL", "http://localhost:8000").rstrip("/")

VIEWPORT = {"width": 1920, "height": 1080}


def _docker_py(service: str, code: str) -> str:
    """Ejecuta un snippet Python dentro del contenedor Docker (sin exponer .env en el host)."""
    proc = subprocess.run(
        ["docker", "compose", "exec", "-T", service, "python", "-"],
        input=code,
        text=True,
        capture_output=True,
        cwd=str(REPO_ROOT),
        check=False,
    )
    if proc.returncode != 0:
        raise RuntimeError(
            f"Docker exec ({service}) falló (code={proc.returncode}):\n{proc.stderr}\n{proc.stdout}"
        )
    return proc.stdout


def seed_demo_tenant() -> dict[str, Any]:
    """Crea el tenant temporal 'Algorithm Soluciones Demo' con datos realistas ficticios."""
    script = r'''
import asyncio
import json
import secrets
from app import database as db, processor
from app.modules.inventory.service import create_product
from app.security import create_session_token, encrypt_secret
from app.core.tenant_context import tenant_transaction

async def main():
    await db.init_db()
    suffix = secrets.token_hex(3)
    owner_email = f"alejandro.demo.{suffix}@algorithmdemo.com"
    tid, owner_id = await db.register_tenant_and_owner(
        company_name="Algorithm Soluciones Demo",
        email=owner_email,
        password="DemoPassword2026!",
        website="https://algorithmsoluciones.com",
        plan_tier="agency",
        full_name="Alejandro Morales",
    )
    await db.update_tenant_subscription(tid, "agency", "", "", "active")
    await db.update_tenant_billing_and_region(
        tid, "MXN", "MXN", "America/Mexico_City", "pay_as_you_go", ""
    )

    # Equipo ficticio (3 niveles RBAC)
    admin_id = await db.create_team_user(
        tid, f"valeria.demo.{suffix}@algorithmdemo.com", "Valeria Castillo", "admin", "DemoPassword2026!"
    )
    agent_id = await db.create_team_user(
        tid, f"diego.demo.{suffix}@algorithmdemo.com", "Diego Navarro", "agent", "DemoPassword2026!"
    )

    # Limpiar agentes por defecto y crear los 2 agentes de demostración (sin tokens reales)
    existing_agents = await db.list_tenant_agents(tid)
    for ag in existing_agents:
        await db.delete_agent(tid, ag["id"])

    await db.create_agent(
        tid,
        "Asistente WhatsApp Ventas",
        "whatsapp",
        f"550100{suffix}",
        "",
        "Eres el especialista comercial de Algorithm Soluciones Demo en WhatsApp. "
        "Saluda profesionalmente, responde precios y tiempos usando la base de conocimiento, "
        "registra leads calificados en el CRM e invita a agendar una llamada estratégica de 15 minutos.",
    )
    await db.create_agent(
        tid,
        "Asistente Chat Web 24/7",
        "web_widget",
        f"web-{suffix}",
        "",
        "Atiende visitantes del sitio web de Algorithm Soluciones Demo, resuelve dudas sobre "
        "Shopify, Meta Ads y agentes de IA, y captura datos de contacto calificados.",
    )
    agents = await db.list_tenant_agents(tid)
    wa_agent = next(a for a in agents if a["channel"] == "whatsapp")
    web_agent = next(a for a in agents if a["channel"] == "web_widget")

    # Guardar una marca de token ficticio cifrado SOLO en el agente web para mostrar el badge AES-256 en /agents
    # (El agente WA se deja sin access_token para no intentar llamar a la Graph API con teléfonos ficticios)
    async with db._pool.acquire() as conn:
        await conn.execute(
            "UPDATE agents SET encrypted_token = $2 WHERE id = $1;",
            web_agent["id"],
            encrypt_secret("DEMO_WIDGET_TOKEN_SIMULATED_ONLY"),
        )

    # Base de conocimiento realista en español
    await db.add_knowledge_doc(
        tid,
        "Paquetes de Agentes IA y CRM Omnicanal",
        "Plan Starter: $1,290 MXN/mes (2 agentes, 1,000 respuestas IA/mes, Inbox + CRM + Inventario). "
        "Plan Growth: $2,990 MXN/mes (5 agentes, 3,000 respuestas IA/mes, Shopify, Email HTML y SMS). "
        "Plan Agency: $5,990 MXN/mes (agentes ilimitados, 8,000 respuestas IA/mes y Copiloto Meta Ads).",
    )
    await db.add_knowledge_doc(
        tid,
        "Desarrollo Web, Tiendas Shopify y Campañas Meta Ads",
        "Tiendas Shopify listas para vender desde $25,000 MXN (entrega en 2 a 3 semanas con pasarela de pagos y SEO técnico). "
        "Gestión de campañas Meta Ads + Google Ads enfocadas en leads calificados por WhatsApp desde $8,500 MXN/mes.",
    )
    await db.add_knowledge_doc(
        tid,
        "Políticas de Garantía, Reembolsos y Horarios",
        "Llamadas estratégicas disponibles de lunes a viernes a las 10:30 AM, 4:30 PM y 6:30 PM (hora CDMX). "
        "Cualquier solicitud de reembolso o descuento corporativo especial requiere validación directa con un asesor humano.",
    )

    # Embudo de Venta IA multipaso activo
    async with db._pool.acquire() as conn:
        await conn.execute("DELETE FROM funnels WHERE tenant_id = $1;", tid)
    await db.create_funnel(
        tid,
        "Embudo Captación Ads -> WhatsApp + Email + SMS",
        "meta_lead_ad",
        "Saluda por su nombre al prospecto, confirma su interés comercial y pregunta su objetivo principal de ventas este mes.",
        45,
        "Propuesta estratégica — Algorithm Soluciones",
        "Envía un correo ejecutivo con casos de éxito de automatización WhatsApp + Shopify e invita a reservar una llamada.",
        1440,
        "Haz un seguimiento cordial por WhatsApp ofreciendo dos horarios de llamada de 15 minutos.",
        True,
        "Hola, te enviamos por WhatsApp y correo tu propuesta personalizada de Algorithm Soluciones.",
        True,
    )

    # Conversaciones realistas previas
    # 1) Carlos Mendoza - Clínica Dental Nova (Atendido por IA, Calificado)
    c1_phone = "+525501001001"
    await db.save_message(tid, "whatsapp", c1_phone, "Carlos Mendoza", "👤 Carlos Mendoza", "Hola, dirigimos Clínica Dental Nova y perdemos muchos pacientes que escriben por WhatsApp en la noche.")
    await db.save_message(tid, "whatsapp", c1_phone, "Carlos Mendoza", "🤖 Asistente WhatsApp Ventas (sales_inquiry)", "¡Hola Carlos! Soy el asistente virtual con IA de Algorithm Soluciones. Nuestro Plan Growth ($2,990 MXN/mes) responde 24/7, agenda valoraciones y guarda cada paciente en tu CRM. ¿Te gustaría agendar una demo de 15 min hoy a las 4:30 PM?")
    await db.save_message(tid, "whatsapp", c1_phone, "Carlos Mendoza", "👤 Carlos Mendoza", "Sí perfecto, me interesa mucho para nuestras 3 sucursales.")
    l1_id = await db.save_lead(tid, "whatsapp", c1_phone, "Carlos Mendoza - Clínica Dental Nova", "Plan Growth + WhatsApp IA 24/7", "Automatizar agenda y captación de pacientes en 3 sucursales", status="Calificado")
    await db.update_lead_crm(tid, l1_id, "Calificado", "3 sucursales activas. Prioridad: integración WhatsApp + recordatorios.", admin_id)

    # 2) Sofía Herrera - Boutique Aura (Propuesta Enviada, Atendido por Humano)
    c2_phone = "+525501002002"
    await db.save_message(tid, "instagram", c2_phone, "Sofía Herrera", "👤 Sofía Herrera", "Hola, tenemos tienda en Shopify (Boutique Aura) y queremos recuperar carritos abandonados por WhatsApp y correo.")
    await db.save_message(tid, "instagram", c2_phone, "Sofía Herrera", "🤖 Asistente WhatsApp Ventas (sales_inquiry)", "¡Hola Sofía! Conectamos Shopify de forma nativa para recuperar carritos por WhatsApp, Email HTML con tu marca y SMS. Te paso con nuestra especialista para enviarte la cotización.")
    await db.save_message(tid, "instagram", c2_phone, "Sofía Herrera", "🎧 Valeria Castillo", "¡Hola Sofía! Ya te envié la propuesta del Plan Growth + integración Shopify completa. Quedo pendiente de tus comentarios.")
    await db.set_db_conversation_paused(tid, "instagram", c2_phone, True)
    l2_id = await db.save_lead(tid, "instagram", c2_phone, "Sofía Herrera - Boutique Aura", "Shopify + Recuperación Carritos", "Automatizar recuperación de carritos y pedidos en Shopify", status="Propuesta Enviada")
    await db.update_lead_crm(tid, l2_id, "Propuesta Enviada", "Propuesta enviada por Valeria. Revisión final este viernes.", admin_id)

    # 3) Javier Ruiz - Gimnasio FitPro (En Seguimiento, Escalado esperando humano)
    c3_phone = "+525501003003"
    await db.save_message(tid, "whatsapp", c3_phone, "Javier Ruiz", "👤 Javier Ruiz", "Hola, somos Gimnasio FitPro. Queremos un paquete corporativo para 4 sedes con descuento anual.")
    await db.save_message(tid, "whatsapp", c3_phone, "Javier Ruiz", "🤖 Asistente WhatsApp Ventas (human_handoff)", "Hola Javier, excelente proyecto para tus 4 sedes. Para validar un descuento corporativo especial voy a escalar tu caso con un asesor humano de inmediato.")
    await db.set_db_conversation_paused(tid, "whatsapp", c3_phone, True)
    l3_id = await db.save_lead(tid, "whatsapp", c3_phone, "Javier Ruiz - Gimnasio FitPro", "Plan Agency Corporativo (4 sedes)", "Descuento anual corporativo + campañas Meta Ads", status="En Seguimiento")
    await db.update_lead_crm(tid, l3_id, "En Seguimiento", "Escalado para aprobar tarifa anual de 4 sedes.", agent_id)

    # 4) Mariana López - Inmobiliaria Horizonte (Ganado)
    c4_phone = "+525501004004"
    await db.save_message(tid, "web_widget", c4_phone, "Mariana López", "👤 Mariana López", "Contratamos el Plan Agency anual, ya realizamos la transferencia.")
    await db.save_message(tid, "web_widget", c4_phone, "Mariana López", "🎧 Alejandro Morales", "¡Bienvenida Mariana! Ya activamos tu cuenta Agency y agendamos el onboarding.")
    await db.set_db_conversation_paused(tid, "web_widget", c4_phone, True)
    l4_id = await db.save_lead(tid, "web_widget", c4_phone, "Mariana López - Inmobiliaria Horizonte", "Plan Agency Anual", "Implementación omnicanal para 12 asesores inmobiliarios", status="Ganado")
    await db.update_lead_crm(tid, l4_id, "Ganado", "Contrato anual cerrado y cobrado.", owner_id)

    # 5) Elena Vargas - Clínica Estética Lumina (Nuevo — la usaremos para el mensaje EN VIVO en /inbox!)
    c5_phone = "+525501005005"
    await db.save_message(tid, "whatsapp", c5_phone, "Elena Vargas", "👤 Elena Vargas", "Hola, vi su anuncio de automatización con IA para clínicas estéticas.")
    await db.save_message(tid, "whatsapp", c5_phone, "Elena Vargas", "🤖 Asistente WhatsApp Ventas (general)", "¡Hola Elena! Qué gusto saludarte. Con gusto te comparto cómo ayudamos a clínicas estéticas a responder en segundos por WhatsApp y calificar citas automáticamente. ¿Qué servicios principales promocionan hoy?")
    await db.set_db_conversation_paused(tid, "whatsapp", c5_phone, False)
    l5_id = await db.save_lead(tid, "whatsapp", c5_phone, "Elena Vargas - Clínica Estética Lumina", "Agente WhatsApp IA + Meta Ads", "Captar y calificar citas de medicina estética", status="Nuevo")
    await db.update_lead_crm(tid, l5_id, "Nuevo", "Lead entrante de campaña Meta Ads. Conversación activa con IA.", owner_id)

    # Inscribir 2 prospectos en el embudo activo (con next_run_at futuro para que el worker no los sobreescriba durante el video)
    rids1 = await db.enqueue_funnel_runs_for_trigger(
        tid, "meta_lead_ad", "Carlos Mendoza - Clínica Dental Nova", c1_phone, "carlos@dentalnova.demo", "Interesado en Plan Growth 3 sucursales"
    )
    rids2 = await db.enqueue_funnel_runs_for_trigger(
        tid, "meta_lead_ad", "Elena Vargas - Clínica Estética Lumina", c5_phone, "elena@lumina.demo", "Campaña Meta Lead Ads estética"
    )
    async with db._pool.acquire() as conn:
        for rid in rids1:
            await conn.execute(
                "UPDATE funnel_runs SET current_step = 2, next_run_at = NOW() + INTERVAL '2 hours', last_log = 'Paso 1 WhatsApp enviado correctamente' WHERE id = $1;",
                rid,
            )
        for rid in rids2:
            await conn.execute(
                "UPDATE funnel_runs SET current_step = 1, next_run_at = NOW() + INTERVAL '2 hours', last_log = 'En cola — Paso 1 programado' WHERE id = $1;",
                rid,
            )

    # Inventario: 3 productos realistas
    p1 = await create_product(tid, "SETUP-IA-PRO", "Setup Llave en Mano Omnicanal", 590000, "MXN", 12, 3, str(owner_id), owner_email)
    p2 = await create_product(tid, "PACK-SHOPIFY", "Integración Shopify + Carritos IA", 850000, "MXN", 8, 2, str(owner_id), owner_email)
    p3 = await create_product(tid, "ADS-COPILOT", "Auditoría y Optimización Meta Ads", 390000, "MXN", 15, 4, str(owner_id), owner_email)

    # 2 órdenes realistas en Ventas y Órdenes (una cobrada, una pendiente con reserva)
    async with tenant_transaction(tid) as conn:
        ord1_id = await conn.fetchval(
            """
            INSERT INTO orders (
                tenant_id, order_number, channel, customer_name, customer_email, customer_phone,
                items_summary, subtotal_cents, shipping_cents, discount_cents, total_cents, currency,
                order_status, payment_status, assigned_user_id
            ) VALUES ($1, 'ORD-DEMO-101', 'whatsapp', 'Mariana López (Inmobiliaria Horizonte)', 'mariana@horizonte.demo', $2,
                      '1x Setup Llave en Mano Omnicanal (SETUP-IA-PRO)', 590000, 0, 0, 590000, 'MXN',
                      'confirmed', 'paid', $3)
            RETURNING id;
            """,
            tid, c4_phone, owner_id,
        )
        await conn.execute(
            "INSERT INTO payments (tenant_id, order_id, provider, external_payment_id, amount_cents, currency, status, paid_at) VALUES ($1, $2, 'stripe', 'pi_demo_99101', 590000, 'MXN', 'paid', NOW());",
            tid, ord1_id,
        )
        await conn.execute(
            "INSERT INTO shipments (tenant_id, order_id, carrier, tracking_number, status) VALUES ($1, $2, 'Digital', 'ACTIVADO-2026', 'delivered');",
            tid, ord1_id,
        )
        await conn.execute("UPDATE products SET stock_qty = stock_qty - 1 WHERE id = $1;", p1)

        ord2_id = await conn.fetchval(
            """
            INSERT INTO orders (
                tenant_id, order_number, channel, customer_name, customer_email, customer_phone,
                items_summary, subtotal_cents, shipping_cents, discount_cents, total_cents, currency,
                order_status, payment_status, assigned_user_id
            ) VALUES ($1, 'ORD-DEMO-102', 'instagram', 'Sofía Herrera (Boutique Aura)', 'sofia@boutiqueaura.demo', $2,
                      '1x Integración Shopify + Carritos IA (PACK-SHOPIFY)', 850000, 0, 0, 850000, 'MXN',
                      'pending', 'pending', $3)
            RETURNING id;
            """,
            tid, c2_phone, admin_id,
        )
        await conn.execute(
            "INSERT INTO payments (tenant_id, order_id, provider, external_payment_id, amount_cents, currency, status) VALUES ($1, $2, 'bank_transfer', '', 850000, 'MXN', 'pending');",
            tid, ord2_id,
        )
        await conn.execute(
            "INSERT INTO shipments (tenant_id, order_id, carrier, tracking_number, status) VALUES ($1, $2, '', '', 'pending');",
            tid, ord2_id,
        )
        await conn.execute("UPDATE products SET reserved_qty = reserved_qty + 1 WHERE id = $1;", p2)

    cookie = create_session_token(owner_id, tid, owner_email, 1)
    print(
        json.dumps(
            {
                "tenant_id": tid,
                "owner_id": owner_id,
                "session_cookie": cookie,
                "wa_agent_id": wa_agent["id"],
                "web_agent_id": web_agent["id"],
                "live_phone": c5_phone,
                "live_name": "Elena Vargas",
                "kanban_lead_id": l1_id,
            }
        )
    )
    await db.close_db()

asyncio.run(main())
'''
    raw = _docker_py("api", script)
    # Extrae la última línea JSON ignorando logs de init_db
    for line in reversed(raw.strip().splitlines()):
        line = line.strip()
        if line.startswith("{") and line.endswith("}"):
            return json.loads(line)
    raise RuntimeError(f"No se pudo parsear salida JSON de seed_demo_tenant:\n{raw}")


def trigger_live_incoming_message(tenant_id: str, agent_id: int, phone: str, name: str, text: str) -> None:
    """Dispara un mensaje entrante real desde el contenedor worker para probar Gemini + Redis Pub/Sub + WebSocket en vivo."""
    script = f"""
import asyncio
from app import database as db, processor, redis_client
from app.core.realtime import inbox_hub

async def main():
    await redis_client.init_redis()
    await db.init_db()
    await processor.init_http_client()
    await inbox_hub.start(subscribe=False)
    try:
        dec = await processor.process_incoming_message(
            user_phone={phone!r},
            customer_name={name!r},
            text={text!r},
            channel="whatsapp",
            tenant_id_override={tenant_id!r},
            agent_id_override={int(agent_id)},
        )
        print("LIVE_DECISION:", dec.intent, "escalate=", dec.escalate_to_human)
    finally:
        await inbox_hub.stop()
        await processor.close_http_client()
        await db.close_db()
        await redis_client.close_redis()

asyncio.run(main())
"""
    _docker_py("worker", script)


def cleanup_demo_tenant(tenant_id: str) -> None:
    """Elimina completamente el tenant temporal de demostración de PostgreSQL y Redis."""
    script = f"""
import asyncio
from app import database as db, redis_client

async def main():
    await redis_client.init_redis()
    await db.init_db()
    tid = {tenant_id!r}
    async with db._pool.acquire() as conn:
        for tbl in (
            "stock_count_items",
            "stock_counts",
            "inventory_movements",
            "payments",
            "shipments",
            "orders",
            "products",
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
            await conn.execute(f"DELETE FROM {{tbl}} WHERE tenant_id = $1;", tid)

    if redis_client._redis_client:
        for pat in (f"ai_paused:{{tid}}:*", f"ratelimit:{{tid}}:*", f"rl:widget:{{tid}}:*"):
            keys = await redis_client._redis_client.keys(pat)
            if keys:
                await redis_client._redis_client.delete(*keys)

    await db.close_db()
    await redis_client.close_redis()
    print("DEMO_CLEANUP_OK")

asyncio.run(main())
"""
    _docker_py("api", script)


def smooth_scroll(page: Page, target_y: int, steps: int = 24, delay_ms: int = 55) -> None:
    """Desplazamiento suave con ritmo humano."""
    cur_y = page.evaluate("() => window.scrollY || 0")
    for i in range(1, steps + 1):
        y = int(cur_y + (target_y - cur_y) * (i / steps))
        page.evaluate(f"window.scrollTo(0, {y})")
        page.wait_for_timeout(delay_ms)


def fmt_ts(seconds: float) -> str:
    total = max(0, int(round(seconds)))
    return f"{total // 60:02d}:{total % 60:02d}"


def convert_webm_to_mp4(webm_path: Path, mp4_path: Path) -> tuple[bool, float]:
    """Convierte el video .webm de Playwright a MP4 H.264 nítido y devuelve (ok, duration_secs)."""
    ffmpeg_bin = imageio_ffmpeg.get_ffmpeg_exe() if imageio_ffmpeg else "ffmpeg"
    cmd = [
        ffmpeg_bin,
        "-y",
        "-i",
        str(webm_path),
        "-c:v",
        "libx264",
        "-preset",
        "medium",
        "-crf",
        "19",
        "-pix_fmt",
        "yuv420p",
        "-r",
        "30",
        "-movflags",
        "+faststart",
        str(mp4_path),
    ]
    proc = subprocess.run(cmd, capture_output=True, text=True, check=False)
    if proc.returncode != 0 or not mp4_path.exists() or mp4_path.stat().st_size == 0:
        print(f"[FFMPEG ERROR]: {proc.stderr[-500:]}")
        return False, 0.0

    # Extraer duración exacta del MP4 generado
    probe = subprocess.run([ffmpeg_bin, "-i", str(mp4_path)], capture_output=True, text=True, check=False)
    m = re.search(r"Duration:\s*(\d+):(\d+):(\d+(?:\.\d+)?)", probe.stderr)
    duration = 0.0
    if m:
        duration = int(m.group(1)) * 3600 + int(m.group(2)) * 60 + float(m.group(3))
    return True, duration


def write_voiceover_script(scenes: list[dict[str, Any]], total_duration: float, out_path: Path) -> None:
    """Genera guion_demo.md en español sincronizado con los timestamps exactos medidos."""
    lines = [
        "# Guion Comercial — Demo Algorithm Operations AI",
        "",
        f"- **Duración total del video:** `{fmt_ts(total_duration)}` ({total_duration:.1f} s)",
        "- **Resolución:** `1920x1080` (16:9 Full HD · H.264)",
        "- **Archivo de video:** `demo_output/demo_completo.mp4`",
        "",
        "---",
        "",
    ]
    for idx, sc in enumerate(scenes, start=1):
        lines.extend(
            [
                f"## Escena {idx} · `{fmt_ts(sc['start'])} - {fmt_ts(sc['end'])}` — {sc['title']}",
                f"**Qué se ve en pantalla:** {sc['visual']}",
                "",
                f"> **Voz en off / Subtítulo:** {sc['voiceover']}",
                "",
            ]
        )
    lines.extend(
        [
            "---",
            "",
            "### Cierre recomendado (CTA)",
            "> \"¿Quieres implementar esta máquina omnicanal de ventas, CRM e inventario en tu negocio? Escríbenos hoy para agendar tu demo personalizada y arrancar en menos de 48 horas.\"",
            "",
        ]
    )
    out_path.write_text("\n".join(lines), encoding="utf-8")


def main() -> None:
    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    SCREENSHOTS_DIR.mkdir(parents=True, exist_ok=True)

    print("[1/5] Sembrando tenant temporal 'Algorithm Soluciones Demo'...")
    demo = seed_demo_tenant()
    tenant_id = demo["tenant_id"]
    raw_webm: Path | None = None
    scenes: list[dict[str, Any]] = []

    try:
        print("[2/5] Iniciando grabación 1920x1080 con Playwright...")
        with sync_playwright() as p:
            browser = p.chromium.launch(headless=True)
            context = browser.new_context(
                viewport=VIEWPORT,
                record_video_dir=str(OUTPUT_DIR),
                record_video_size=VIEWPORT,
                locale="es-ES",
                color_scheme="dark",
            )
            # Inyectar cookie de sesión válida para el dueño del tenant demo (sin pasar por OAuth)
            context.add_cookies(
                [
                    {
                        "name": "saas_session",
                        "value": demo["session_cookie"],
                        "url": BASE_URL,
                        "httpOnly": True,
                        "secure": False,
                        "sameSite": "Lax",
                    }
                ]
            )
            page = context.new_page()
            video_start = time.monotonic()

            def mark(title: str, visual: str, voiceover: str) -> dict[str, Any]:
                entry = {
                    "title": title,
                    "start": time.monotonic() - video_start,
                    "end": 0.0,
                    "visual": visual,
                    "voiceover": voiceover,
                }
                scenes.append(entry)
                return entry

            # =========================================================
            # ESCENA 1: LANDING PAGE (Propuesta de valor + Precios)
            # =========================================================
            sc1 = mark(
                "Landing Page — Propuesta de Valor y Planes",
                "Hero principal, vista previa interactiva, comparativa y sección de precios transparentes (sin menciones a prueba gratis).",
                "\"Te presento Algorithm Operations AI: una plataforma todo-en-uno que une WhatsApp con inteligencia artificial, CRM visual, embudos automatizados, inventario y órdenes en un solo panel, sin cobros por asiento.\"",
            )
            landing_uri = LANDING_HTML.resolve().as_uri()
            page.goto(landing_uri, wait_until="networkidle")
            page.wait_for_timeout(2400)
            page.screenshot(path=str(SCREENSHOTS_DIR / "01_landing.png"))

            # Cambiar pestaña interactiva del showcase y hacer scroll suave hacia funciones y precios
            funnel_tab = page.locator("button.mock-tab[data-pane='pane-funnel']")
            if funnel_tab.count():
                funnel_tab.click()
                page.wait_for_timeout(1200)

            smooth_scroll(page, 1450, steps=22, delay_ms=50)
            page.wait_for_timeout(1400)

            # Scroll directo a Precios y alternar Mensual -> Anual
            pricing_y = page.evaluate("() => { const el = document.getElementById('precios'); return el ? el.offsetTop - 60 : 2800; }")
            smooth_scroll(page, int(pricing_y), steps=24, delay_ms=55)
            page.wait_for_timeout(1800)
            bill_annual = page.locator("#billAnnual")
            if bill_annual.count():
                bill_annual.click()
                page.wait_for_timeout(1600)
            sc1["end"] = time.monotonic() - video_start

            # =========================================================
            # ESCENA 2: INBOX OMNICANAL EN TIEMPO REAL + GEMINI EN VIVO
            # =========================================================
            sc2 = mark(
                "Inbox Omnicanal en Tiempo Real + Respuesta IA en Vivo",
                "Bandeja 3 columnas, llegada en vivo de un mensaje por WhatsApp, respuesta automática de Gemini en segundos, actualización del panel CRM y toma de control humano.",
                "\"En el Inbox Omnicanal ves todas las conversaciones de WhatsApp, Instagram, Messenger y Chat Web en tiempo real. Mira cómo llega un nuevo mensaje de Elena Vargas: nuestro agente con Gemini responde automáticamente con precios reales, actualiza el CRM al instante y, con un clic, un asesor humano toma el control sin perder contexto.\"",
            )
            live_chat_key = f"whatsapp::{demo['live_phone']}"
            page.goto(f"{BASE_URL}/inbox?chat={quote(live_chat_key)}", wait_until="networkidle")
            page.wait_for_timeout(2200)

            # Contar burbujas antes de disparar el mensaje en vivo
            active_thread_msgs = page.locator(".thread-pane.active .bubble-wrap")
            before_count = active_thread_msgs.count()

            # Disparar mensaje entrante real desde worker en hilo en segundo plano -> WebSocket actualiza /inbox EN VIVO
            worker_err: list[Exception] = []

            def _bg_worker_msg() -> None:
                try:
                    trigger_live_incoming_message(
                        tenant_id=tenant_id,
                        agent_id=demo["wa_agent_id"],
                        phone=demo["live_phone"],
                        name=demo["live_name"],
                        text=(
                            "Queremos implementar el Plan Growth con WhatsApp IA y Meta Ads para nuestra "
                            "Clínica Estética Lumina este mes. ¿Cuánto cuesta el Plan Growth y qué horarios tienen para llamada?"
                        ),
                    )
                except Exception as exc:
                    worker_err.append(exc)

            t = threading.Thread(target=_bg_worker_msg, daemon=True)
            t.start()

            # Esperar a que aparezcan el mensaje del cliente y la respuesta real de Gemini vía WebSocket
            deadline = time.monotonic() + 30.0
            while time.monotonic() < deadline:
                if active_thread_msgs.count() >= before_count + 2:
                    break
                page.wait_for_timeout(350)
            t.join(timeout=5.0)
            if worker_err:
                raise worker_err[0]

            page.wait_for_timeout(2600)
            page.screenshot(path=str(SCREENSHOTS_DIR / "02_inbox.png"))

            # Tomar control humano y enviar respuesta manual como asesor
            reply_inp = page.locator(".thread-pane.active input[name='reply_text']")
            if reply_inp.count():
                reply_inp.click()
                page.wait_for_timeout(500)
                reply_inp.type(
                    "¡Hola Elena! Soy Alejandro, director comercial. Ya tomé tu caso personalmente y te aparté espacio hoy a las 4:30 PM.",
                    delay=28,
                )
                page.wait_for_timeout(600)
                page.locator(".thread-pane.active form.composer button[type='submit']").click()
                page.wait_for_load_state("networkidle")
                page.wait_for_timeout(2400)
            sc2["end"] = time.monotonic() - video_start

            # =========================================================
            # ESCENA 3: CRM & PIPELINE (Kanban, Drawer, Mover etapa, Tabla)
            # =========================================================
            sc3 = mark(
                "CRM & Pipeline — Kanban Interactivo, Ficha y Vista Tabla",
                "KPIs de conversión, tablero Kanban por etapas, apertura de ficha lateral con atención IA/Humano, movimiento de lead de Calificado a Propuesta Enviada y cambio a Vista Tabla.",
                "\"En la sección CRM & Pipeline tienes visibilidad total de tu embudo: KPIs y tasa de conversión en vivo, tarjetas organizadas por etapa con estado real de atención IA o humano, fichas interactivas con notas y asignación de asesores, movimiento rápido entre etapas y vista de tabla exportable a CSV.\"",
            )
            page.locator("a.sb-link[href='/crm']").click()
            page.wait_for_load_state("networkidle")
            page.wait_for_timeout(2500)
            page.screenshot(path=str(SCREENSHOTS_DIR / "03_crm_kanban.png"))

            # Abrir drawer lateral de Carlos Mendoza (en Calificado)
            kanban_card = page.locator(f".kanban-card[data-lead-id='{demo['kanban_lead_id']}']")
            if kanban_card.count():
                kanban_card.click()
                page.wait_for_selector("#crmLeadBackdrop.open", timeout=6000)
                page.wait_for_timeout(2600)

                # Cambiar estado a "Propuesta Enviada" desde la ficha y guardar
                page.locator("#crmDStatus").select_option("Propuesta Enviada")
                page.wait_for_timeout(500)
                page.locator("#crmDrawerForm button[type='submit']").click()
                page.wait_for_timeout(1400)
                page.locator("#crmLeadClose").click()
                page.wait_for_timeout(1600)

            # Alternar a Vista Tabla
            page.locator("#btnViewTable").click()
            page.wait_for_timeout(2600)
            sc3["end"] = time.monotonic() - video_start

            # =========================================================
            # ESCENA 4: EMBUDOS DE VENTA IA
            # =========================================================
            sc4 = mark(
                "Embudos de Venta IA Multipaso",
                "Embudo automatizado WhatsApp → Email HTML → SMS + Retargeting y listado de ejecuciones activas por prospecto.",
                "\"Con Embudos de Venta IA, cada lead que llega de Meta Ads, Google Ads o tu web entra a una secuencia automática de WhatsApp, correo HTML con tu marca y SMS de rescate, pausándose automáticamente en cuanto el cliente responde o entra un asesor.\"",
            )
            page.locator("a.sb-link[href='/funnels']").click()
            page.wait_for_load_state("networkidle")
            page.wait_for_timeout(2000)
            smooth_scroll(page, 620, steps=18, delay_ms=50)
            page.wait_for_timeout(2200)
            page.screenshot(path=str(SCREENSHOTS_DIR / "04_funnels.png"))
            sc4["end"] = time.monotonic() - video_start

            # =========================================================
            # ESCENA 5: MIS AGENTES IA (Editar) + BASE DE CONOCIMIENTO
            # =========================================================
            sc5 = mark(
                "Mis Agentes IA y Base de Conocimiento",
                "Listado de agentes activos, apertura del formulario de edición (instrucciones y token AES-256 sin exponer credenciales) y consulta de documentos en Base de Conocimiento.",
                "\"Desde Mis Agentes IA puedes crear, pausar o editar cualquier asistente en segundos —ajustando sus instrucciones comerciales mientras tus tokens permanecen cifrados con AES-256— y alimentar toda su memoria en vivo desde la Base de Conocimiento.\"",
            )
            page.locator("a.sb-link[href='/agents']").click()
            page.wait_for_load_state("networkidle")
            page.wait_for_timeout(1600)

            # Scroll hacia las tarjetas de agentes y abrir "Editar"
            edit_btn = page.locator(f"button[data-edit-agent='{demo['wa_agent_id']}']")
            if edit_btn.count():
                edit_btn.scroll_into_view_if_needed()
                page.wait_for_timeout(600)
                edit_btn.click()
                page.wait_for_timeout(2400)
                page.screenshot(path=str(SCREENSHOTS_DIR / "05_agents.png"))
                cancel_btn = page.locator(f"button[data-cancel-agent='{demo['wa_agent_id']}']")
                if cancel_btn.count():
                    cancel_btn.click()
                    page.wait_for_timeout(700)
            else:
                page.screenshot(path=str(SCREENSHOTS_DIR / "05_agents.png"))

            # Breve vista de Base de Conocimiento
            page.locator("a.sb-link[href='/knowledge']").click()
            page.wait_for_load_state("networkidle")
            page.wait_for_timeout(1600)
            smooth_scroll(page, 380, steps=14, delay_ms=50)
            page.wait_for_timeout(1800)
            sc5["end"] = time.monotonic() - video_start

            # =========================================================
            # ESCENA 6: INVENTARIO, ÓRDENES Y EQUIPO (RBAC)
            # =========================================================
            sc6 = mark(
                "Inventario, Ventas/Órdenes y Equipo con Roles RBAC",
                "Control de stock físico y reservado, panel de Ventas y Órdenes con exportación CSV para contador, y gestión de equipo con 3 niveles de acceso (Dueño, Admin, Agente).",
                "\"Finalmente, controlas toda tu operación en el mismo lugar: inventario con stock disponible y reservado en tiempo real, ventas y órdenes listas para exportar al contador, y gestión de equipo con permisos por rol para Dueño, Administrador y Agentes.\"",
            )
            page.locator("a.sb-link[href='/inventory']").click()
            page.wait_for_load_state("networkidle")
            page.wait_for_timeout(2000)
            smooth_scroll(page, 320, steps=12, delay_ms=50)
            page.wait_for_timeout(1400)

            page.locator("a.sb-link[href='/orders']").click()
            page.wait_for_load_state("networkidle")
            page.wait_for_timeout(2400)
            page.screenshot(path=str(SCREENSHOTS_DIR / "06_inventory_orders.png"))

            page.locator("a.sb-link[href='/team']").click()
            page.wait_for_load_state("networkidle")
            page.wait_for_timeout(2400)
            sc6["end"] = time.monotonic() - video_start

            # Cerrar página y contexto para volcar por completo el archivo .webm
            video_obj = page.video
            page.close()
            context.close()
            browser.close()
            if video_obj:
                raw_webm = Path(video_obj.path())

        print("[3/5] Convirtiendo video a MP4 H.264 (demo_completo.mp4)...")
        mp4_path = OUTPUT_DIR / "demo_completo.mp4"
        if not raw_webm or not raw_webm.exists():
            raise RuntimeError("Playwright no generó el archivo de video .webm.")

        ok_mp4, duration = convert_webm_to_mp4(raw_webm, mp4_path)
        if ok_mp4:
            raw_webm.unlink(missing_ok=True)
            print(f"    -> MP4 generado: {mp4_path} ({mp4_path.stat().st_size / (1024*1024):.2f} MB, {duration:.1f} s)")
        else:
            duration = scenes[-1]["end"] if scenes else 0.0
            print(f"    -> Aviso: se conservó el video crudo en {raw_webm}")

        print("[4/5] Generando guion_demo.md sincronizado...")
        guion_path = OUTPUT_DIR / "guion_demo.md"
        write_voiceover_script(scenes, duration, guion_path)
        print(f"    -> Guion guardado: {guion_path}")

    finally:
        print("[5/5] Limpiando tenant temporal de demostración en PostgreSQL y Redis...")
        cleanup_demo_tenant(tenant_id)
        print("    -> Entorno 100% limpio.")


if __name__ == "__main__":
    main()
