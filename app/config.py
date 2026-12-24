import os
from dotenv import load_dotenv

load_dotenv()


def _as_bool(val: str | None, default: bool = False) -> bool:
    if val is None:
        return default
    return val.strip().lower() in {"1", "true", "yes", "on"}


ENVIRONMENT = (os.getenv("ENVIRONMENT") or os.getenv("ENV") or "development").strip().lower()
IS_PRODUCTION = ENVIRONMENT == "production"
DEBUG = (not IS_PRODUCTION) and _as_bool(os.getenv("DEBUG"), default=not IS_PRODUCTION)
DEBUG_DOCS = (not IS_PRODUCTION) and _as_bool(os.getenv("DEBUG_DOCS"), default=not IS_PRODUCTION)
ALLOW_INSECURE_WEBHOOK = (not IS_PRODUCTION) and _as_bool(
    os.getenv("ALLOW_INSECURE_WEBHOOK"), default=not IS_PRODUCTION
)

APP_BASE_URL = (
    os.getenv("APP_BASE_URL")
    or os.getenv("PUBLIC_BASE_URL")
    or ("https://panel.algorithmsoluciones.com" if IS_PRODUCTION else "http://127.0.0.1:8000")
).rstrip("/")
PUBLIC_BASE_URL = APP_BASE_URL

_DEFAULT_CORS_ORIGINS = (
    "https://panel.algorithmsoluciones.com,https://algorithmsoluciones.com"
    if IS_PRODUCTION
    else "http://127.0.0.1:8000,http://localhost:8000,https://panel.algorithmsoluciones.com,https://algorithmsoluciones.com"
)
CORS_ALLOWED_ORIGINS: list[str] = [
    origin.strip().rstrip("/").lower()
    for origin in os.getenv("CORS_ALLOWED_ORIGINS", _DEFAULT_CORS_ORIGINS).split(",")
    if origin.strip()
]
if APP_BASE_URL and APP_BASE_URL.lower() not in CORS_ALLOWED_ORIGINS:
    CORS_ALLOWED_ORIGINS.append(APP_BASE_URL.lower())

REDIS_URL = os.getenv("REDIS_URL", "redis://localhost:6379/0")
DATABASE_URL = os.getenv(
    "DATABASE_URL", "postgresql://agent_user:agent_password@db:5432/agent_memory"
)

APP_SECRET = os.getenv("META_APP_SECRET", "").strip()
VERIFY_TOKEN = os.getenv("WEBHOOK_VERIFY_TOKEN", "algorithm_verify_2026").strip()
DEFAULT_WHATSAPP_TOKEN = os.getenv("WHATSAPP_ACCESS_TOKEN", "").strip()
DEFAULT_PHONE_NUMBER_ID = os.getenv("WHATSAPP_PHONE_NUMBER_ID", "").strip()
DEFAULT_HUMAN_AGENT_PHONE = os.getenv("HUMAN_AGENT_PHONE", "").strip()

# Google OAuth 2.0
GOOGLE_CLIENT_ID = os.getenv("GOOGLE_CLIENT_ID", "").strip()
GOOGLE_CLIENT_SECRET = os.getenv("GOOGLE_CLIENT_SECRET", "").strip()

# Platform SMTP fallback (recuperación de contraseñas y correos sin SMTP propio)
SMTP_HOST = os.getenv("SMTP_HOST", "").strip()
SMTP_PORT = int(os.getenv("SMTP_PORT", "587"))
SMTP_USER = os.getenv("SMTP_USER", "").strip()
SMTP_PASSWORD = os.getenv("SMTP_PASSWORD", "").strip()
SMTP_FROM_EMAIL = os.getenv("SMTP_FROM_EMAIL", SMTP_USER or "noreply@algorithmsoluciones.com").strip()

# Stripe Billing (Suscripciones, Pago Único VIP y Portal de Facturación)
FREE_TRIAL_DAYS = max(0, int(os.getenv("FREE_TRIAL_DAYS", "0") or 0))
STRIPE_SECRET_KEY = os.getenv("STRIPE_SECRET_KEY", "").strip()
STRIPE_WEBHOOK_SECRET = os.getenv("STRIPE_WEBHOOK_SECRET", "").strip()
STRIPE_PRICE_STARTER = os.getenv("STRIPE_PRICE_STARTER", "").strip()
STRIPE_PRICE_GROWTH = os.getenv("STRIPE_PRICE_GROWTH", "").strip()
STRIPE_PRICE_AGENCY = os.getenv("STRIPE_PRICE_AGENCY", "").strip()
STRIPE_PRICE_STARTER_ANNUAL = os.getenv("STRIPE_PRICE_STARTER_ANNUAL", "").strip()
STRIPE_PRICE_GROWTH_ANNUAL = os.getenv("STRIPE_PRICE_GROWTH_ANNUAL", "").strip()
STRIPE_PRICE_AGENCY_ANNUAL = os.getenv("STRIPE_PRICE_AGENCY_ANNUAL", "").strip()

# Configuración Inicial Llave en Mano por Especialistas (3 Niveles)
VIP_SETUP_CHICO_USD = int(os.getenv("VIP_SETUP_CHICO_USD", os.getenv("VIP_SETUP_PRICE_USD", "1000")) or 1000)
VIP_SETUP_CHICO_MXN = int(os.getenv("VIP_SETUP_CHICO_MXN", os.getenv("VIP_SETUP_PRICE_MXN", "19500")) or 19500)
VIP_SETUP_MEDIANO_USD = int(os.getenv("VIP_SETUP_MEDIANO_USD", "2200") or 2200)
VIP_SETUP_MEDIANO_MXN = int(os.getenv("VIP_SETUP_MEDIANO_MXN", "42000") or 42000)
VIP_SETUP_ENTERPRISE_USD = int(os.getenv("VIP_SETUP_ENTERPRISE_USD", "3850") or 3850)
VIP_SETUP_ENTERPRISE_MXN = int(os.getenv("VIP_SETUP_ENTERPRISE_MXN", "75000") or 75000)

# Backwards compatibility aliases
VIP_SETUP_PRICE_USD = VIP_SETUP_CHICO_USD
VIP_SETUP_PRICE_MXN = VIP_SETUP_CHICO_MXN
VIP_SETUP_PRICE_EUR = int(os.getenv("VIP_SETUP_PRICE_EUR", "950") or 950)

STRIPE_PRICE_VIP_CHICO_USD = os.getenv("STRIPE_PRICE_VIP_CHICO_USD", os.getenv("STRIPE_PRICE_VIP_SETUP_USD", "")).strip()
STRIPE_PRICE_VIP_CHICO_MXN = os.getenv("STRIPE_PRICE_VIP_CHICO_MXN", os.getenv("STRIPE_PRICE_VIP_SETUP_MXN", "")).strip()
STRIPE_PRICE_VIP_MEDIANO_USD = os.getenv("STRIPE_PRICE_VIP_MEDIANO_USD", "").strip()
STRIPE_PRICE_VIP_MEDIANO_MXN = os.getenv("STRIPE_PRICE_VIP_MEDIANO_MXN", "").strip()
STRIPE_PRICE_VIP_ENTERPRISE_USD = os.getenv("STRIPE_PRICE_VIP_ENTERPRISE_USD", "").strip()
STRIPE_PRICE_VIP_ENTERPRISE_MXN = os.getenv("STRIPE_PRICE_VIP_ENTERPRISE_MXN", "").strip()
STRIPE_PRICE_VIP_SETUP_USD = STRIPE_PRICE_VIP_CHICO_USD
STRIPE_PRICE_VIP_SETUP_MXN = STRIPE_PRICE_VIP_CHICO_MXN
STRIPE_PRICE_VIP_SETUP_EUR = os.getenv("STRIPE_PRICE_VIP_SETUP_EUR", "").strip()

# Contacto Comercial / Ventas Asistidas y Superadmin de Plataforma
SALES_WHATSAPP_NUMBER = "".join(
    ch for ch in os.getenv("SALES_WHATSAPP_NUMBER", "525568910731").strip() if ch.isdigit()
)
SALES_WHATSAPP_DISPLAY = os.getenv("SALES_WHATSAPP_DISPLAY", "+52 55 6891 0731").strip()


def _format_whatsapp_display(raw_env: str, digits: str) -> str:
    clean = (raw_env or "").strip()
    if clean and any(ch.isspace() for ch in clean):
        return clean if clean.startswith("+") else f"+{clean}"
    d = digits or ""
    if len(d) == 12 and d.startswith("52"):
        return f"+52 {d[2:5]} {d[5:8]} {d[8:]}"
    return f"+{d}" if d else "+52 442 537 3030"


_RAW_SPECIALIST_WA = os.getenv("SPECIALIST_WHATSAPP_NUMBER", "+524425373030").strip()
SPECIALIST_WHATSAPP_NUMBER = (
    "".join(ch for ch in _RAW_SPECIALIST_WA if ch.isdigit()) or "524425373030"
)
SPECIALIST_WHATSAPP_DISPLAY = (
    os.getenv("SPECIALIST_WHATSAPP_DISPLAY", "").strip()
    or _format_whatsapp_display(_RAW_SPECIALIST_WA, SPECIALIST_WHATSAPP_NUMBER)
)
SALES_CONTACT_EMAIL = os.getenv(
    "SALES_CONTACT_EMAIL", "comercial@algorithmsoluciones.com"
).strip()
SUPERADMIN_EMAILS: set[str] = {
    e.strip().lower()
    for e in os.getenv("SUPERADMIN_EMAILS", "").split(",")
    if e.strip()
}


def is_superadmin_email(email: str | None) -> bool:
    clean = (email or "").strip().lower()
    return bool(clean and clean in SUPERADMIN_EMAILS)

# Claves maestras de cifrado y sesión
MASTER_ENCRYPTION_KEY = os.getenv(
    "MASTER_ENCRYPTION_KEY", "dev-only-change-master-encryption-key-32b"
).strip()
SESSION_SECRET_KEY = os.getenv(
    "SESSION_SECRET_KEY", "dev-only-change-session-secret-key-32b"
).strip()