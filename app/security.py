import base64
import hashlib
import hmac
import re
import secrets
from typing import Optional
from urllib.parse import urlparse, urlsplit
from cryptography.fernet import Fernet, InvalidToken
from itsdangerous import BadSignature, SignatureExpired, URLSafeTimedSerializer
from app.config import APP_SECRET, IS_PRODUCTION, MASTER_ENCRYPTION_KEY, SESSION_SECRET_KEY

_HEX_COLOR_RE = re.compile(r"^#[0-9a-fA-F]{6}$")
_AUTH_LOOP_PREFIXES = ("/logout", "/login", "/signup", "/auth/")


def validate_production_secrets() -> None:
    """Fail-fast security check in production to prevent weak default keys."""
    if not IS_PRODUCTION:
        return
    if "dev-only-" in MASTER_ENCRYPTION_KEY or len(MASTER_ENCRYPTION_KEY) < 32:
        raise RuntimeError(
            "FATAL SECURITY ERROR: Set a strong 64-char MASTER_ENCRYPTION_KEY in .env for production."
        )
    if "dev-only-" in SESSION_SECRET_KEY or len(SESSION_SECRET_KEY) < 32:
        raise RuntimeError(
            "FATAL SECURITY ERROR: Set a strong 64-char SESSION_SECRET_KEY in .env for production."
        )
    if MASTER_ENCRYPTION_KEY == SESSION_SECRET_KEY:
        raise RuntimeError(
            "FATAL SECURITY ERROR: MASTER_ENCRYPTION_KEY and SESSION_SECRET_KEY must be distinct."
        )
    if not APP_SECRET:
        print("[SECURITY WARNING]: META_APP_SECRET is empty; Meta webhooks will be rejected.")


def safe_http_url(url: str) -> str:
    """Allows only valid http/https URLs to block javascript:/data: injection in emails and UI."""
    clean = (url or "").strip()
    if not clean:
        return ""
    parsed = urlparse(clean)
    if parsed.scheme in {"http", "https"} and parsed.netloc:
        return clean[:500]
    return ""


def safe_hex_color(color: str, default: str = "#6366f1") -> str:
    clean = (color or "").strip()
    return clean if _HEX_COLOR_RE.match(clean) else default


def sanitize_header_value(value: str, max_len: int = 200) -> str:
    """Strips CR/LF characters to prevent SMTP/HTTP header injection."""
    return re.sub(r"[\r\n]+", " ", (value or "")).strip()[:max_len]


def _get_fernet() -> Fernet:
    digest = hashlib.sha256(MASTER_ENCRYPTION_KEY.encode("utf-8")).digest()
    return Fernet(base64.urlsafe_b64encode(digest))


def encrypt_secret(plain_text: str) -> str:
    clean = (plain_text or "").strip()
    if not clean:
        return ""
    return _get_fernet().encrypt(clean.encode("utf-8")).decode("utf-8")


def decrypt_secret(cipher_text: str) -> str:
    clean = (cipher_text or "").strip()
    if not clean:
        return ""
    try:
        return _get_fernet().decrypt(clean.encode("utf-8")).decode("utf-8")
    except InvalidToken:
        return ""


def hash_password(password: str) -> str:
    salt = secrets.token_hex(16)
    dk = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt.encode("utf-8"), 310_000)
    return f"pbkdf2_sha256${salt}${dk.hex()}"


def verify_password(password: str, stored_hash: str) -> bool:
    try:
        algo, salt, expected_hex = stored_hash.split("$", 2)
        if algo != "pbkdf2_sha256":
            return False
        dk = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt.encode("utf-8"), 310_000)
        return hmac.compare_digest(dk.hex(), expected_hex)
    except Exception:
        return False


def sanitize_next_url(next_url: Optional[str]) -> str:
    """Strictly validates internal relative redirect targets (anti Open Redirect & loop guard)."""
    raw = (next_url or "").strip()
    if not raw or len(raw) > 512:
        return ""
    if any(ord(ch) < 32 or ord(ch) == 127 for ch in raw):
        return ""
    if "\\" in raw or not raw.startswith("/") or raw.startswith("//"):
        return ""
    parsed = urlsplit(raw)
    if parsed.scheme or parsed.netloc:
        return ""
    path = parsed.path or ""
    if not path.startswith("/") or path.startswith("//"):
        return ""
    low_path = path.lower()
    if any(low_path == pfx.rstrip("/") or low_path.startswith(pfx) for pfx in _AUTH_LOOP_PREFIXES):
        return ""
    return f"{path}?{parsed.query}" if parsed.query else path


_session_serializer = URLSafeTimedSerializer(SESSION_SECRET_KEY, salt="saas-session-v10")
_reset_serializer = URLSafeTimedSerializer(SESSION_SECRET_KEY, salt="password-reset-v10")


def create_session_token(
    user_id: int,
    tenant_id: str,
    email: str,
    session_version: int = 1,
    jti: Optional[str] = None,
) -> str:
    clean_jti = (jti or "").strip() or secrets.token_hex(16)
    return _session_serializer.dumps(
        {
            "uid": user_id,
            "tid": tenant_id,
            "email": email,
            "sv": int(session_version),
            "jti": clean_jti,
        }
    )


def get_session_jti(session_payload: Optional[dict], raw_token: str = "") -> str:
    if isinstance(session_payload, dict):
        jti = str(session_payload.get("jti") or "").strip()
        if jti:
            return jti
    if raw_token:
        return "tok_" + hashlib.sha256(raw_token.encode("utf-8")).hexdigest()[:32]
    return ""


def create_csrf_token(session_jti: str) -> str:
    """Derives an HMAC-SHA256 CSRF token bound to the current session jti."""
    clean_jti = (session_jti or "").strip()
    if not clean_jti:
        return ""
    return hmac.new(
        SESSION_SECRET_KEY.encode("utf-8"),
        f"csrf:{clean_jti}".encode("utf-8"),
        hashlib.sha256,
    ).hexdigest()


def verify_csrf_token(candidate: Optional[str], session_jti: str) -> bool:
    clean_candidate = (candidate or "").strip()
    expected = create_csrf_token(session_jti)
    if not clean_candidate or not expected:
        return False
    return hmac.compare_digest(clean_candidate, expected)


def verify_session_token(token: str, max_age_sec: int = 604_800) -> Optional[dict]:
    if not token:
        return None
    try:
        data = _session_serializer.loads(token, max_age=max_age_sec)
        if isinstance(data, dict) and "uid" in data and "tid" in data:
            return data
    except (BadSignature, SignatureExpired):
        return None
    return None


def create_password_reset_token(user_id: int, email: str, password_hash: str) -> str:
    fp = hashlib.sha256(password_hash.encode("utf-8")).hexdigest()[:16]
    return _reset_serializer.dumps({"uid": user_id, "email": email, "fp": fp})


def verify_password_reset_token(token: str, max_age_sec: int = 1800) -> Optional[dict]:
    if not token:
        return None
    try:
        data = _reset_serializer.loads(token, max_age=max_age_sec)
        if isinstance(data, dict) and "uid" in data and "fp" in data:
            return data
    except (BadSignature, SignatureExpired):
        return None
    return None