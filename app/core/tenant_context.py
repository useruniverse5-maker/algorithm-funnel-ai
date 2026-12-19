from contextlib import asynccontextmanager
from typing import AsyncIterator
import asyncpg
from app import database


@asynccontextmanager
async def tenant_transaction(tenant_id: str) -> AsyncIterator[asyncpg.Connection]:
    if not database._pool:
        raise RuntimeError("PostgreSQL pool is not initialized.")
    clean_tid = (tenant_id or "").strip()
    if not clean_tid:
        raise ValueError("tenant_id is required for tenant_transaction.")

    async with database._pool.acquire() as conn:
        async with conn.transaction():
            await conn.execute(
                "SELECT set_config('app.current_tenant_id', $1, true);",
                clean_tid,
            )
            yield conn