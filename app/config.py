import os
from dotenv import load_dotenv

load_dotenv()


def _as_bool(val: str | None, default: bool = False) -> bool:
    if val is None:
        return default
    return val.strip().lower() in {"1", "true", "yes", "on"}


ENVIRONMENT = os.getenv("ENVIRONMENT", "development").strip().lower()
IS_PRODUCTION = ENVIRONMENT == "production"
DEBUG_DOCS = _as_bool(os.getenv("DEBUG_DOCS"), default=not IS_PRODUCTION)
ALLOW_INSECURE_WEBHOOK = _as_bool(
    os.getenv("ALLOW_INSECURE_WEBHOOK"), default=not IS_PRODUCTION
)

APP_BASE_URL = os.getenv("APP_BASE_URL", "http://127.0.0.1:8000").rstrip("/")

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

# Stripe Billing (Suscripciones y Portal de Facturación)
FREE_TRIAL_DAYS = max(0, int(os.getenv("FREE_TRIAL_DAYS", "0") or 0))
STRIPE_SECRET_KEY = os.getenv("STRIPE_SECRET_KEY", "").strip()
STRIPE_WEBHOOK_SECRET = os.getenv("STRIPE_WEBHOOK_SECRET", "").strip()
STRIPE_PRICE_STARTER = os.getenv("STRIPE_PRICE_STARTER", "").strip()
STRIPE_PRICE_GROWTH = os.getenv("STRIPE_PRICE_GROWTH", "").strip()
STRIPE_PRICE_AGENCY = os.getenv("STRIPE_PRICE_AGENCY", "").strip()
STRIPE_PRICE_STARTER_ANNUAL = os.getenv("STRIPE_PRICE_STARTER_ANNUAL", "").strip()
STRIPE_PRICE_GROWTH_ANNUAL = os.getenv("STRIPE_PRICE_GROWTH_ANNUAL", "").strip()
STRIPE_PRICE_AGENCY_ANNUAL = os.getenv("STRIPE_PRICE_AGENCY_ANNUAL", "").strip()

# Claves maestras de cifrado y sesión
MASTER_ENCRYPTION_KEY = os.getenv(
    "MASTER_ENCRYPTION_KEY", "dev-only-change-master-encryption-key-32b"
).strip()
SESSION_SECRET_KEY = os.getenv(
    "SESSION_SECRET_KEY", "dev-only-change-session-secret-key-32b"
).strip()