import json
from typing import Any
from app import database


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
                json.dumps(before_data or {}, default=str),
                json.dumps(after_data or {}, default=str),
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