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
    origin: str,
    host: str,
    app_base_url: str,
    is_production: bool,
    forwarded_host: str = "",
) -> bool:
    """Valida Origin/Referer contra Host, X-Forwarded-Host y APP_BASE_URL (protección CSRF/CSWSH)."""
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
    if forwarded_host:
        for fh in forwarded_host.split(","):
            clean_fh = fh.strip().lower()
            if clean_fh:
                allowed.add(clean_fh)
    base_netloc = urlparse(app_base_url or "").netloc.lower()
    if base_netloc:
        allowed.add(base_netloc)
    if not is_production:
        allowed.update({"localhost:5173", "127.0.0.1:5173"})

    return origin_host in allowed


class InboxRealtimeHub:
    def __init__(self) -> None:
        self._clients: dict[str, set[WebSocket]] = {}
        self._socket_meta: dict[WebSocket, tuple[str, int, str]] = {}
        self._redis_pub: Any = None
        self._redis_sub_client: Any = None
        self._listen_task: asyncio.Task | None = None
        self._use_redis: bool = False
        self._stopping: bool = False

    async def start(self, subscribe: bool = True) -> None:
        self._stopping = False
        try:
            import redis.asyncio as aioredis

            self._redis_pub = aioredis.from_url(
                REDIS_URL, decode_responses=True, health_check_interval=30
            )
            await self._redis_pub.ping()
            self._use_redis = True
            if subscribe:
                self._redis_sub_client = aioredis.from_url(
                    REDIS_URL, decode_responses=True, health_check_interval=30
                )
                self._listen_task = asyncio.create_task(self._listen_loop())
                logger.info("Realtime Inbox hub connected to Redis Pub/Sub (pub+sub).")
            else:
                logger.info("Realtime Inbox hub connected to Redis Pub/Sub (publisher only).")
        except Exception as exc:
            logger.warning("Realtime hub running in local memory mode: %s", exc)
            self._redis_pub = None
            self._redis_sub_client = None
            self._use_redis = False

    async def stop(self) -> None:
        self._stopping = True
        self._use_redis = False
        if self._listen_task:
            self._listen_task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self._listen_task
            self._listen_task = None
        if self._redis_sub_client is not None:
            with contextlib.suppress(Exception):
                await self._redis_sub_client.aclose()
            self._redis_sub_client = None
        if self._redis_pub is not None:
            with contextlib.suppress(Exception):
                await self._redis_pub.aclose()
            self._redis_pub = None

    async def _listen_loop(self) -> None:
        import redis.asyncio as aioredis

        while not self._stopping:
            if self._redis_sub_client is None:
                try:
                    self._redis_sub_client = aioredis.from_url(
                        REDIS_URL, decode_responses=True, health_check_interval=30
                    )
                    await self._redis_sub_client.ping()
                except Exception as exc:
                    logger.warning("Redis Pub/Sub reconnect failed: %s", exc)
                    await asyncio.sleep(2.0)
                    continue

            pubsub = self._redis_sub_client.pubsub()
            try:
                await pubsub.subscribe(INBOX_CHANNEL)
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
                    if envelope.get("type") == "session.revoked":
                        data = envelope.get("data") or {}
                        await self.revoke_sessions_local(
                            jti=str(data.get("jti") or ""),
                            user_id=int(data.get("user_id") or 0),
                        )
                    elif tid:
                        await self.broadcast_local(tid, envelope)
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                logger.warning("Redis Pub/Sub listener interrupted, reconnecting: %s", exc)
                with contextlib.suppress(Exception):
                    await self._redis_sub_client.aclose()
                self._redis_sub_client = None
                await asyncio.sleep(1.5)
            finally:
                with contextlib.suppress(Exception):
                    await pubsub.unsubscribe(INBOX_CHANNEL)
                    await pubsub.aclose()

    async def connect(
        self,
        tenant_id: str,
        websocket: WebSocket,
        user_id: int = 0,
        jti: str = "",
    ) -> None:
        await websocket.accept()
        self._clients.setdefault(tenant_id, set()).add(websocket)
        self._socket_meta[websocket] = (tenant_id, int(user_id or 0), (jti or "").strip())

    def disconnect(self, tenant_id: str, websocket: WebSocket) -> None:
        self._socket_meta.pop(websocket, None)
        bucket = self._clients.get(tenant_id)
        if not bucket:
            return
        bucket.discard(websocket)
        if not bucket:
            self._clients.pop(tenant_id, None)

    async def revoke_sessions_local(self, jti: str = "", user_id: int = 0) -> None:
        clean_jti = (jti or "").strip()
        target_uid = int(user_id or 0)
        if not clean_jti and not target_uid:
            return
        to_close: list[tuple[str, WebSocket]] = []
        for ws, (tid, uid, sock_jti) in list(self._socket_meta.items()):
            if (clean_jti and sock_jti == clean_jti) or (target_uid and uid == target_uid):
                to_close.append((tid, ws))
        for tid, ws in to_close:
            self.disconnect(tid, ws)
            with contextlib.suppress(Exception):
                await ws.close(code=4401, reason="session_revoked")

    async def publish_session_revoked(
        self, tenant_id: str, jti: str = "", user_id: int = 0
    ) -> None:
        clean_jti = (jti or "").strip()
        target_uid = int(user_id or 0)
        if not clean_jti and not target_uid:
            return
        await self.revoke_sessions_local(jti=clean_jti, user_id=target_uid)
        envelope = {
            "tenant_id": tenant_id or "",
            "type": "session.revoked",
            "data": {"jti": clean_jti, "user_id": target_uid},
        }
        if self._use_redis and self._redis_pub is not None:
            with contextlib.suppress(Exception):
                await self._redis_pub.publish(INBOX_CHANNEL, json.dumps(envelope))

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
        if self._use_redis:
            payload_str = json.dumps(envelope)
            for attempt in range(2):
                try:
                    if self._redis_pub is None:
                        import redis.asyncio as aioredis

                        self._redis_pub = aioredis.from_url(
                            REDIS_URL, decode_responses=True, health_check_interval=30
                        )
                    await self._redis_pub.publish(INBOX_CHANNEL, payload_str)
                    return
                except Exception as exc:
                    if attempt == 0:
                        with contextlib.suppress(Exception):
                            if self._redis_pub is not None:
                                await self._redis_pub.aclose()
                        self._redis_pub = None
                        continue
                    logger.warning("Redis publish fallback to local: %s", exc)
        elif self._redis_pub is not None:
            try:
                await self._redis_pub.publish(INBOX_CHANNEL, json.dumps(envelope))
                return
            except Exception as exc:
                logger.warning("Redis publish fallback to local: %s", exc)
        await self.broadcast_local(tenant_id, envelope)


inbox_hub = InboxRealtimeHub()