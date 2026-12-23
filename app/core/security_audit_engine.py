from datetime import datetime, timezone
import importlib.metadata
import os
from pathlib import Path
from typing import Any
from app import database as db
from app.config import (
    ALLOW_INSECURE_WEBHOOK,
    APP_SECRET,
    DEBUG,
    DEBUG_DOCS,
    IS_PRODUCTION,
    MASTER_ENCRYPTION_KEY,
    SESSION_SECRET_KEY,
    SUPERADMIN_EMAILS,
)


async def run_security_audit(triggered_by: str = "manual", save_to_db: bool = True) -> dict[str, Any]:
    """Ejecuta una auditoría continua integral (infraestructura, BD, multi-tenant, Superadmin e IA)."""
    findings: list[dict[str, str]] = []
    metrics: dict[str, Any] = {
        "timestamp_utc": datetime.now(timezone.utc).isoformat(),
        "environment": "production" if IS_PRODUCTION else "development",
    }

    def add_finding(severity: str, category: str, title: str, detail: str) -> None:
        findings.append(
            {
                "severity": severity,
                "category": category,
                "title": title,
                "detail": detail,
            }
        )

    # 1. Runtime & Secrets Hygiene
    if IS_PRODUCTION:
        if DEBUG or DEBUG_DOCS:
            add_finding("CRITICAL", "Runtime", "Docs o Debug habilitados en producción", "DEBUG y DEBUG_DOCS deben ser false.")
        if ALLOW_INSECURE_WEBHOOK:
            add_finding("CRITICAL", "Webhooks", "ALLOW_INSECURE_WEBHOOK activo en producción", "Desactiva ALLOW_INSECURE_WEBHOOK inmediatamente.")
        if not APP_SECRET:
            add_finding("HIGH", "Webhooks", "META_APP_SECRET vacío", "Sin META_APP_SECRET no se validarán webhooks de Meta.")
        if len(MASTER_ENCRYPTION_KEY) < 32 or len(SESSION_SECRET_KEY) < 32 or MASTER_ENCRYPTION_KEY == SESSION_SECRET_KEY:
            add_finding("CRITICAL", "Criptografía", "Claves maestras débiles o idénticas", "MASTER_ENCRYPTION_KEY y SESSION_SECRET_KEY deben ser >=32 chars y distintas.")

    # 2. Check .env file permissions if running on host
    env_path = Path("/opt/algorithm/.env")
    if env_path.exists():
        mode = oct(env_path.stat().st_mode)[-3:]
        metrics["env_file_mode"] = mode
        if mode != "600":
            add_finding("HIGH", "Sistema", f"Permisos laxos en /opt/algorithm/.env ({mode})", "Aplica chmod 600 /opt/algorithm/.env.")

    # 3. Superadmin Hygiene & DB Metrics
    if db._pool:
        async with db._pool.acquire() as conn:
            sa_rows = await conn.fetch(
                "SELECT email FROM users WHERE is_superadmin = TRUE AND is_active = TRUE;"
            )
            db_superadmins = sorted({(r["email"] or "").strip().lower() for r in sa_rows})
            metrics["db_superadmins"] = db_superadmins
            metrics["env_superadmins"] = sorted(SUPERADMIN_EMAILS)

            unauthorized_sa = [
                e for e in db_superadmins
                if SUPERADMIN_EMAILS and e not in SUPERADMIN_EMAILS
            ]
            if unauthorized_sa:
                add_finding(
                    "CRITICAL",
                    "Superadmin",
                    "Usuarios con is_superadmin fuera de SUPERADMIN_EMAILS",
                    f"Revisa y revoca acceso a: {', '.join(unauthorized_sa)}",
                )

            # Failed logins & invalid webhook signatures in last 24h
            failed_logins_24h = int(
                await conn.fetchval(
                    """
                    SELECT COUNT(*) FROM audit_logs
                    WHERE action = 'auth.login_failed'
                      AND created_at >= NOW() - INTERVAL '24 hours';
                    """
                )
                or 0
            )
            invalid_wh_24h = int(
                await conn.fetchval(
                    """
                    SELECT COUNT(*) FROM audit_logs
                    WHERE action IN ('webhook.invalid_signature', 'webhook.invalid_google_key')
                      AND created_at >= NOW() - INTERVAL '24 hours';
                    """
                )
                or 0
            )
            metrics["failed_logins_24h"] = failed_logins_24h
            metrics["invalid_webhooks_24h"] = invalid_wh_24h

            if failed_logins_24h >= 25:
                add_finding(
                    "HIGH",
                    "Autenticación",
                    f"Pico de intentos de login fallidos ({failed_logins_24h} en 24h)",
                    "Posible ataque de fuerza bruta o credential stuffing; revisa Fail2ban y logs.",
                )
            elif failed_logins_24h >= 10:
                add_finding(
                    "MEDIUM",
                    "Autenticación",
                    f"Intentos de login fallidos elevados ({failed_logins_24h} en 24h)",
                    "Monitorea IPs recurrentes en auditoría.",
                )

            if invalid_wh_24h >= 15:
                add_finding(
                    "HIGH",
                    "Webhooks",
                    f"Firmas HMAC o llaves de webhook inválidas ({invalid_wh_24h} en 24h)",
                    "Posible intento de spoofing contra /webhook o /webhooks/google-ads.",
                )

            # AI Consumption Anomaly Detection (last 24h per tenant)
            ai_spikes = await conn.fetch(
                """
                SELECT m.tenant_id, t.company_name, t.plan_tier, t.subscription_status, COUNT(*) AS cnt
                FROM messages m
                JOIN tenants t ON t.tenant_id = m.tenant_id
                WHERE (m.sender LIKE 'Asistente:%' OR m.sender LIKE 'Embudo Comercial%' OR m.sender LIKE '🤖%')
                  AND m.created_at >= NOW() - INTERVAL '24 hours'
                GROUP BY m.tenant_id, t.company_name, t.plan_tier, t.subscription_status
                ORDER BY cnt DESC
                LIMIT 10;
                """
            )
            metrics["ai_usage_24h_top"] = [
                {
                    "tenant_id": r["tenant_id"],
                    "company": r["company_name"],
                    "plan": r["plan_tier"],
                    "messages_24h": int(r["cnt"]),
                }
                for r in ai_spikes
            ]
            for r in ai_spikes:
                cnt = int(r["cnt"])
                sub = (r["subscription_status"] or "").lower()
                if sub not in {"active", "trialing"} and r["tenant_id"] != "algorithm" and cnt > 0:
                    add_finding(
                        "CRITICAL",
                        "Paywall / IA",
                        f"Consumo IA detectado en tenant sin suscripción activa ({r['tenant_id']})",
                        f"{cnt} mensajes IA en 24h con estado '{sub}'. Verifica bypass de paywall.",
                    )
                elif cnt >= 500:
                    add_finding(
                        "HIGH",
                        "Costos IA",
                        f"Pico anómalo de consumo IA en {r['company_name']} ({cnt} msgs/24h)",
                        "Valida tráfico legítimo vs spam para proteger cuota de Gemini.",
                    )

            total_tenants = int(await conn.fetchval("SELECT COUNT(*) FROM tenants;") or 0)
            active_tenants = int(
                await conn.fetchval(
                    "SELECT COUNT(*) FROM tenants WHERE subscription_status IN ('active', 'trialing') AND plan_tier IN ('starter', 'growth', 'agency');"
                )
                or 0
            )
            metrics["total_tenants"] = total_tenants
            metrics["active_subscriptions"] = active_tenants

    # 4. Dependency Versions Inventory
    deps_versions = {}
    for pkg in ("fastapi", "cryptography", "pydantic-ai", "google-genai", "stripe", "uvicorn", "redis"):
        try:
            deps_versions[pkg] = importlib.metadata.version(pkg)
        except Exception:
            deps_versions[pkg] = "not-installed"
    metrics["dependencies"] = deps_versions

    # 5. Caddy Access Log 4xx/429 quick scan (when mounted)
    caddy_log = Path("/var/log/caddy/access.log")
    if caddy_log.exists():
        try:
            tail_lines = caddy_log.read_text(encoding="utf-8", errors="ignore").splitlines()[-500:]
            bad_hits = sum(1 for ln in tail_lines if '"status":401' in ln or '"status":403' in ln or '"status":429' in ln)
            metrics["caddy_recent_blocked_hits"] = bad_hits
            if bad_hits >= 150:
                add_finding(
                    "MEDIUM",
                    "Perímetro HTTP",
                    f"Alta actividad bloqueada en Caddy ({bad_hits} eventos 401/403/429 recientes)",
                    "Fail2ban caddy-badbots está protegiendo el perímetro; revisa bots recurrentes.",
                )
        except Exception:
            pass

    crit = sum(1 for f in findings if f["severity"] == "CRITICAL")
    high = sum(1 for f in findings if f["severity"] == "HIGH")
    med = sum(1 for f in findings if f["severity"] == "MEDIUM")
    overall = "CRITICAL" if crit > 0 else ("ALERT" if high > 0 else ("WARN" if med > 0 else "PASS"))

    report_id = None
    if save_to_db and db._pool:
        try:
            report_id = await db.save_security_audit_report(
                triggered_by=triggered_by,
                overall_status=overall,
                critical_count=crit,
                high_count=high,
                medium_count=med,
                findings=findings,
                metrics=metrics,
            )
        except Exception as exc:
            print(f"[SECURITY AUDIT SAVE WARNING]: {exc}")

    return {
        "id": report_id,
        "triggered_by": triggered_by,
        "overall_status": overall,
        "critical_count": crit,
        "high_count": high,
        "medium_count": med,
        "findings": findings,
        "metrics": metrics,
    }
