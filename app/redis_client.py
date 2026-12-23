import json
import time
from typing import Optional
import redis.asyncio as redis
from app.config import REDIS_URL

_redis_client: Optional[redis.Redis] = None
_LOCAL_SEEN_IDS = set()
_LOCAL_PAUSED = set()
_LOCAL_LOGIN_FAILS: dict[str, list[float]] = {}
_LOCAL_OAUTH_STATES: dict[str, tuple[float, str]] = {}
_LOCAL_RATE_LIMITS: dict[str, list[float]] = {}
_LOCAL_REVOKED_JTIS: dict[str, float] = {}

QUEUE_KEY = "omnichannel:incoming_jobs"


async def init_redis() -> None:
    global _redis_client
    try:
        _redis_client = redis.from_url(
            REDIS_URL, decode_responses=True, max_connections=50
        )
        await _redis_client.ping()
        print("[REDIS]: Shared connection pool ready.")
    except Exception as exc:
        print(f"[REDIS WARNING]: Using local fallback ({exc})")
        _redis_client = None


async def close_redis() -> None:
    global _redis_client
    if _redis_client:
        await _redis_client.aclose()
        _redis_client = None


def get_redis_client() -> Optional[redis.Redis]:
    return _redis_client


async def store_oauth_state(state: str, ttl_sec: int = 600, next_url: str = "") -> None:
    payload = json.dumps({"next": next_url or ""})
    if _redis_client:
        try:
            await _redis_client.set(f"oauth_state:{state}", payload, ex=ttl_sec)
            return
        except Exception:
            pass
    _LOCAL_OAUTH_STATES[state] = (time.time() + ttl_sec, next_url or "")


async def consume_oauth_state_with_meta(state: str) -> tuple[bool, str]:
    if not state:
        return False, ""
    if _redis_client:
        try:
            key = f"oauth_state:{state}"
            raw = await _redis_client.get(key)
            if raw is None:
                return False, ""
            deleted = await _redis_client.delete(key)
            if not deleted:
                return False, ""
            if raw == "1":
                return True, ""
            try:
                data = json.loads(raw)
                return True, str(data.get("next") or "")
            except Exception:
                return True, ""
        except Exception:
            pass
    entry = _LOCAL_OAUTH_STATES.pop(state, None)
    if not entry:
        return False, ""
    exp, next_url = entry
    return (exp > time.time(), next_url if exp > time.time() else "")


async def consume_oauth_state(state: str) -> bool:
    ok, _ = await consume_oauth_state_with_meta(state)
    return ok


async def revoke_session_jti(jti: str, ttl_sec: int = 604_800) -> None:
    clean_jti = (jti or "").strip()
    if not clean_jti:
        return
    ttl = max(60, int(ttl_sec))
    if _redis_client:
        try:
            await _redis_client.set(f"revoked_jti:{clean_jti}", "1", ex=ttl)
            return
        except Exception:
            pass
    _LOCAL_REVOKED_JTIS[clean_jti] = time.time() + ttl


async def is_session_jti_revoked(jti: str) -> bool:
    clean_jti = (jti or "").strip()
    if not clean_jti:
        return False
    if _redis_client:
        try:
            val = await _redis_client.get(f"revoked_jti:{clean_jti}")
            if val is not None:
                return True
        except Exception:
            pass
    exp = _LOCAL_REVOKED_JTIS.get(clean_jti)
    if exp is None:
        return False
    if exp > time.time():
        return True
    _LOCAL_REVOKED_JTIS.pop(clean_jti, None)
    return False


async def is_duplicate_message(message_id: str) -> bool:
    if _redis_client:
        try:
            is_new = await _redis_client.set(f"mid:{message_id}", "1", ex=3600, nx=True)
            return not bool(is_new)
        except Exception:
            pass
    if message_id in _LOCAL_SEEN_IDS:
        return True
    _LOCAL_SEEN_IDS.add(message_id)
    return False


async def is_rate_limited(
    tenant_id: str, sender_key: str, max_msgs: int = 20, window_sec: int = 60
) -> bool:
    key = f"ratelimit:{tenant_id}:{sender_key}"
    if _redis_client:
        try:
            count = await _redis_client.incr(key)
            if count == 1:
                await _redis_client.expire(key, window_sec)
            return count > max_msgs
        except Exception:
            pass
    now = time.time()
    recent = [t for t in _LOCAL_RATE_LIMITS.get(key, []) if now - t < window_sec]
    recent.append(now)
    _LOCAL_RATE_LIMITS[key] = recent
    return len(recent) > max_msgs


async def is_login_blocked(client_ip: str, max_attempts: int = 5) -> bool:
    if _redis_client:
        try:
            val = await _redis_client.get(f"auth_fail:{client_ip}")
            return int(val or 0) >= max_attempts
        except Exception:
            pass
    now = time.time()
    recent = [t for t in _LOCAL_LOGIN_FAILS.get(client_ip, []) if now - t < 900]
    _LOCAL_LOGIN_FAILS[client_ip] = recent
    return len(recent) >= max_attempts


async def record_failed_login(client_ip: str, lockout_sec: int = 900) -> None:
    if _redis_client:
        try:
            key = f"auth_fail:{client_ip}"
            count = await _redis_client.incr(key)
            if count == 1:
                await _redis_client.expire(key, lockout_sec)
            return
        except Exception:
            pass
    _LOCAL_LOGIN_FAILS.setdefault(client_ip, []).append(time.time())


async def clear_failed_logins(client_ip: str) -> None:
    if _redis_client:
        try:
            await _redis_client.delete(f"auth_fail:{client_ip}")
        except Exception:
            pass
    _LOCAL_LOGIN_FAILS.pop(client_ip, None)


async def set_redis_ai_paused(tenant_id: str, channel: str, user_id: str, paused: bool) -> None:
    key = f"ai_paused:{tenant_id}:{channel}:{user_id}"
    if _redis_client:
        try:
            await _redis_client.set(key, "1" if paused else "0", ex=86400)
            _LOCAL_PAUSED.discard(key)
            return
        except Exception:
            pass
    if paused:
        _LOCAL_PAUSED.add(key)
    else:
        _LOCAL_PAUSED.discard(key)


async def is_redis_ai_paused(tenant_id: str, channel: str, user_id: str) -> Optional[bool]:
    key = f"ai_paused:{tenant_id}:{channel}:{user_id}"
    if _redis_client:
        try:
            val = await _redis_client.get(key)
            if val is not None:
                return val == "1"
            return None
        except Exception:
            pass
    return True if key in _LOCAL_PAUSED else None


async def enqueue_job(job: dict) -> bool:
    if not _redis_client:
        return False
    try:
        await _redis_client.lpush(QUEUE_KEY, json.dumps(job))
        return True
    except Exception:
        return False


async def dequeue_job(timeout: int = 5) -> Optional[dict]:
    if not _redis_client:
        return None
    try:
        item = await _redis_client.brpop(QUEUE_KEY, timeout=timeout)
        if item:
            _, raw_payload = item
            return json.loads(raw_payload)
    except Exception:
        pass
    return None