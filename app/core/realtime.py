import asyncio
import contextlib
import json
import logging
import os
from typing import Any
from urllib.parse import urlparse
from fastapi import WebSocket

logger = logging.getLogger(__name__)

REDIS_URL = os.getenv("REDIS_URL", "redis://redis:6379/0")
INBOX_CHANNEL = "saas:inbox_events"


def is_allowed_origin(
    origin: str, host: str, app_base_url: str, is_production: bool
) -> bool:
    """Valida Origin/Referer contra Host y APP_BASE_URL (protección CSRF/CSWSH)."""
    raw_origin = (origin or "").strip()
    if not raw_origin:
        return not is_production

    parsed = urlparse(raw_origin)
    if parsed.scheme not in {"http", "https"} or not parsed.netloc:
        return False

    origin_host = parsed.netloc.lower()
    allowed = set()
    if host:
        allowed.add(host.strip().lower())
    base_netloc = urlparse(app_base_url or "").netloc.lower()
    if base_netloc:
        allowed.add(base_netloc)
    if not is_production:
        allowed.update({"localhost:5173", "127.0.0.1:5173"})

    return origin_host in allowed


class InboxRealtimeHub:
    def __init__(self) -> None:
        self._clients: dict[str, set[WebSocket]] = {}
        self._redis_pub: Any = None
        self._redis_sub_client: Any = None
        self._listen_task: asyncio.Task | None = None

    async def start(self) -> None:
        try:
            import redis.asyncio as aioredis

            self._redis_pub = aioredis.from_url(REDIS_URL, decode_responses=True)
            await self._redis_pub.ping()
            self._redis_sub_client = aioredis.from_url(REDIS_URL, decode_responses=True)
            self._listen_task = asyncio.create_task(self._listen_loop())
            logger.info("Realtime Inbox hub connected to Redis Pub/Sub.")
        except Exception as exc:
            logger.warning("Realtime hub running in local memory mode: %s", exc)
            self._redis_pub = None
            self._redis_sub_client = None

    async def stop(self) -> None:
        if self._listen_task:
            self._listen_task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self._listen_task
            self._listen_task = None
        if self._redis_sub_client is not None:
            with contextlib.suppress(Exception):
                await self._redis_sub_client.close()
            self._redis_sub_client = None
        if self._redis_pub is not None:
            with contextlib.suppress(Exception):
                await self._redis_pub.close()
            self._redis_pub = None

    async def _listen_loop(self) -> None:
        if self._redis_sub_client is None:
            return
        pubsub = self._redis_sub_client.pubsub()
        await pubsub.subscribe(INBOX_CHANNEL)
        try:
            async for message in pubsub.listen():
                if message.get("type") != "message":
                    continue
                raw = message.get("data")
                if not isinstance(raw, str):
                    continue
                try:
                    envelope = json.loads(raw)
                except ValueError:
                    continue
                tid = str(envelope.get("tenant_id") or "")
                if tid:
                    await self.broadcast_local(tid, envelope)
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            logger.warning("Redis Pub/Sub listener interrupted: %s", exc)
        finally:
            with contextlib.suppress(Exception):
                await pubsub.unsubscribe(INBOX_CHANNEL)
                await pubsub.close()

    async def connect(self, tenant_id: str, websocket: WebSocket) -> None:
        await websocket.accept()
        self._clients.setdefault(tenant_id, set()).add(websocket)

    def disconnect(self, tenant_id: str, websocket: WebSocket) -> None:
        bucket = self._clients.get(tenant_id)
        if not bucket:
            return
        bucket.discard(websocket)
        if not bucket:
            self._clients.pop(tenant_id, None)

    async def broadcast_local(self, tenant_id: str, payload: dict[str, Any]) -> None:
        sockets = list(self._clients.get(tenant_id, ()))
        for ws in sockets:
            try:
                await ws.send_json(payload)
            except Exception:
                self.disconnect(tenant_id, ws)

    async def publish(
        self, tenant_id: str, event_type: str, data: dict[str, Any] | None = None
    ) -> None:
        envelope = {
            "tenant_id": tenant_id,
            "type": event_type,
            "data": data or {},
        }
        if self._redis_pub is not None:
            try:
                await self._redis_pub.publish(INBOX_CHANNEL, json.dumps(envelope))
                return
            except Exception as exc:
                logger.warning("Redis publish fallback to local: %s", exc)
        await self.broadcast_local(tenant_id, envelope)


inbox_hub = InboxRealtimeHub()