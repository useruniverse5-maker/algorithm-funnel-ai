from datetime import datetime, timezone
import json
import logging
from typing import Any
from app import database

_security_logger = logging.getLogger("algorithm.security.audit")
_SENSITIVE_KEY_PARTS = (
    "password",
    "passwd",
    "secret",
    "token",
    "authorization",
    "cookie",
    "api_key",
    "apikey",
    "private_key",
    "google_key",
    "signature",
)


def _scrub_sensitive(data: Any) -> Any:
    """Recursively strips/redacts any sensitive keys before writing audit logs."""
    if isinstance(data, dict):
        cleaned: dict[str, Any] = {}
        for k, v in data.items():
            key_low = str(k).lower()
            if any(part in key_low for part in _SENSITIVE_KEY_PARTS):
                cleaned[str(k)] = "[REDACTED]"
            else:
                cleaned[str(k)] = _scrub_sensitive(v)
        return cleaned
    if isinstance(data, list):
        return [_scrub_sensitive(item) for item in data[:50]]
    if isinstance(data, str):
        return data[:300]
    return data


def emit_structured_security_log(
    action: str,
    *,
    tenant_id: str = "",
    actor_type: str = "system",
    actor_id: str = "",
    actor_label: str = "",
    entity_type: str = "",
    entity_id: str = "",
    ip_address: str = "",
    details: dict[str, Any] | None = None,
) -> dict[str, Any]:
    record = {
        "ts": datetime.now(timezone.utc).isoformat(),
        "audit_event": action[:80],
        "tenant_id": str(tenant_id)[:64],
        "actor_type": actor_type[:20],
        "actor_id": str(actor_id)[:64],
        "actor_label": actor_label[:120],
        "entity_type": entity_type[:40],
        "entity_id": str(entity_id)[:64],
        "ip_address": ip_address[:64],
        "details": _scrub_sensitive(details or {}),
    }
    _security_logger.info(json.dumps(record, ensure_ascii=False, default=str))
    return record


async def log_security_event(
    action: str,
    *,
    tenant_id: str = "",
    actor_type: str = "system",
    actor_id: str = "",
    actor_label: str = "",
    entity_type: str = "",
    entity_id: str = "",
    ip_address: str = "",
    details: dict[str, Any] | None = None,
) -> None:
    safe_details = _scrub_sensitive(details or {})
    emit_structured_security_log(
        action,
        tenant_id=tenant_id,
        actor_type=actor_type,
        actor_id=actor_id,
        actor_label=actor_label,
        entity_type=entity_type,
        entity_id=entity_id,
        ip_address=ip_address,
        details=safe_details,
    )
    if tenant_id and database._pool:
        await log_audit_event(
            tenant_id=tenant_id,
            action=action,
            actor_type=actor_type,
            actor_id=actor_id,
            actor_label=actor_label,
            entity_type=entity_type,
            entity_id=entity_id,
            ip_address=ip_address,
            after_data=safe_details,
        )


async def log_audit_event(
    tenant_id: str,
    action: str,
    actor_type: str = "user",
    actor_id: str = "",
    actor_label: str = "",
    entity_type: str = "",
    entity_id: str = "",
    ip_address: str = "",
    before_data: dict[str, Any] | None = None,
    after_data: dict[str, Any] | None = None,
) -> None:
    safe_before = _scrub_sensitive(before_data or {})
    safe_after = _scrub_sensitive(after_data or {})
    emit_structured_security_log(
        action,
        tenant_id=tenant_id,
        actor_type=actor_type,
        actor_id=actor_id,
        actor_label=actor_label,
        entity_type=entity_type,
        entity_id=entity_id,
        ip_address=ip_address,
        details={"before": safe_before, "after": safe_after} if (safe_before or safe_after) else None,
    )
    if not database._pool:
        return
    try:
        async with database._pool.acquire() as conn:
            await conn.execute(
                """
                INSERT INTO audit_logs (
                    tenant_id, actor_type, actor_id, actor_label, action,
                    entity_type, entity_id, ip_address, before_data, after_data
                ) VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9::jsonb, $10::jsonb);
                """,
                tenant_id,
                actor_type[:20],
                str(actor_id)[:64],
                actor_label[:120],
                action[:80],
                entity_type[:40],
                str(entity_id)[:64],
                ip_address[:64],
                json.dumps(safe_before, default=str),
                json.dumps(safe_after, default=str),
            )
    except Exception as exc:
        print(f"[AUDIT LOG WARNING]: {exc}")


async def list_audit_logs(tenant_id: str, limit: int = 50) -> list[dict]:
    if not database._pool:
        return []
    async with database._pool.acquire() as conn:
        rows = await conn.fetch(
            """
            SELECT id, actor_type, actor_label, action, entity_type, entity_id,
                   ip_address, before_data, after_data,
                   to_char(created_at, 'YYYY-MM-DD HH24:MI:SS') AS created_at
            FROM audit_logs
            WHERE tenant_id = $1
            ORDER BY id DESC
            LIMIT $2;
            """,
            tenant_id,
            max(1, min(limit, 200)),
        )
        return [dict(r) for r in rows]