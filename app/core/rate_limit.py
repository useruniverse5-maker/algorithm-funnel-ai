from collections import deque
import time
from urllib.parse import urlparse
from app import redis_client

# Fallback local por si Redis no expone cliente directo o en pruebas unitarias
_MEM_BUCKETS: dict[str, deque[float]] = {}


def _extract_origin(url_or_origin: str) -> str:
    raw = (url_or_origin or "").strip()
    if not raw:
        return ""
    parsed = urlparse(raw)
    if parsed.scheme in {"http", "https"} and parsed.netloc:
        return f"{parsed.scheme.lower()}://{parsed.netloc.lower()}"
    return ""


def is_widget_origin_allowed(origin_header: str, allowed_origins_csv: str) -> bool:
    """Si la empresa dejó vacío el campo, permite cualquier web; si configuró dominios, valida estrictamente."""
    allowed_raw = [x.strip() for x in (allowed_origins_csv or "").split(",") if x.strip()]
    if not allowed_raw:
        return True
    incoming = _extract_origin(origin_header)
    if not incoming:
        return False
    allowed_set = {_extract_origin(item) for item in allowed_raw}
    allowed_set.discard("")
    return incoming in allowed_set


async def check_rate_limit(bucket_key: str, max_requests: int, window_seconds: int) -> tuple[bool, int]:
    """Devuelve (permitido, restantes). Usa Redis si está activo; si no, ventana deslizante en memoria."""
    getter = getattr(redis_client, "get_redis_client", None)
    r_conn = getter() if callable(getter) else None
    if r_conn is None:
        r_conn = (
            getattr(redis_client, "_redis_client", None)
            or getattr(redis_client, "_redis", None)
            or getattr(redis_client, "redis_client", None)
        )
    if r_conn is not None:
        try:
            key = f"rl:{bucket_key}"
            current = await r_conn.incr(key)
            if current == 1:
                await r_conn.expire(key, window_seconds)
            else:
                ttl = await r_conn.ttl(key)
                if ttl == -1:
                    await r_conn.expire(key, window_seconds)
            remaining = max(0, max_requests - int(current))
            return int(current) <= max_requests, remaining
        except Exception:
            pass

    now = time.monotonic()
    q = _MEM_BUCKETS.setdefault(bucket_key, deque())
    cutoff = now - window_seconds
    while q and q[0] <= cutoff:
        q.popleft()
    if len(q) >= max_requests:
        return False, 0
    q.append(now)
    return True, max(0, max_requests - len(q))