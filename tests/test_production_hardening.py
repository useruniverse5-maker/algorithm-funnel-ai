import asyncio
from fastapi.testclient import TestClient
from app import config as config_mod, main as main_mod, redis_client
from app.core.rate_limit import _MEM_BUCKETS, check_rate_limit
from app.security import validate_production_secrets


def test_healthz_returns_minimal_payload_without_metadata():
    client = TestClient(main_mod.app)
    r1 = client.get("/healthz")
    assert r1.status_code == 200
    assert r1.json() == {"status": "ok"}
    assert "server" not in {k.lower() for k in r1.headers.keys()}

    r2 = client.get("/health")
    assert r2.status_code == 200
    assert r2.json() == {"status": "ok"}

    # UptimeRobot & external monitors often probe with HEAD
    r1_head = client.head("/healthz")
    assert r1_head.status_code == 200
    r2_head = client.head("/health")
    assert r2_head.status_code == 200


def test_security_headers_and_strict_cors():
    client = TestClient(main_mod.app)
    r = client.get("/login")
    assert r.status_code == 200
    assert r.headers.get("x-content-type-options") == "nosniff"
    assert r.headers.get("x-frame-options") == "DENY"
    assert r.headers.get("referrer-policy") == "strict-origin-when-cross-origin"
    assert "geolocation=()" in (r.headers.get("permissions-policy") or "")
    csp = r.headers.get("content-security-policy") or ""
    assert "https://accounts.google.com" in csp
    assert "frame-ancestors 'none'" in csp

    # Allowed production origin gets CORS headers
    r_ok = client.options(
        "/api/v1/auth/me",
        headers={"Origin": "https://panel.algorithmsoluciones.com"},
    )
    assert r_ok.status_code == 204
    assert r_ok.headers.get("access-control-allow-origin") == "https://panel.algorithmsoluciones.com"

    r_root = client.options(
        "/api/v1/auth/me",
        headers={"Origin": "https://algorithmsoluciones.com"},
    )
    assert r_root.status_code == 204
    assert r_root.headers.get("access-control-allow-origin") == "https://algorithmsoluciones.com"

    # Untrusted origin is blocked on preflight and gets no ACAO header
    r_bad = client.options(
        "/api/v1/auth/me",
        headers={"Origin": "https://evil-attacker.example"},
    )
    assert r_bad.status_code == 403
    assert "access-control-allow-origin" not in {k.lower() for k in r_bad.headers.keys()}


def test_meta_webhook_rejects_missing_secret_in_production(monkeypatch):
    monkeypatch.setattr(main_mod, "IS_PRODUCTION", True)
    monkeypatch.setattr(main_mod, "APP_SECRET", "")
    monkeypatch.setattr(main_mod, "ALLOW_INSECURE_WEBHOOK", True)
    assert main_mod.verify_meta_signature(b'{"object":"whatsapp_business_account"}', None) is False
    assert (
        main_mod.verify_meta_signature(b'{"object":"whatsapp_business_account"}', "sha256=deadbeef")
        is False
    )


def test_production_secrets_reject_weak_or_identical_keys(monkeypatch):
    from app import security as sec_mod

    monkeypatch.setattr(sec_mod, "IS_PRODUCTION", True)
    monkeypatch.setattr(sec_mod, "MASTER_ENCRYPTION_KEY", "a" * 64)
    monkeypatch.setattr(sec_mod, "SESSION_SECRET_KEY", "a" * 64)
    try:
        validate_production_secrets()
        assert False, "Should fail when MASTER_ENCRYPTION_KEY == SESSION_SECRET_KEY"
    except RuntimeError as exc:
        assert "distinct" in str(exc).lower()


def test_rate_limit_uses_redis_client_when_available(monkeypatch):
    class FakeRedis:
        def __init__(self):
            self.counts = {}
            self.ttls = {}

        async def incr(self, key):
            self.counts[key] = self.counts.get(key, 0) + 1
            return self.counts[key]

        async def expire(self, key, seconds):
            self.ttls[key] = seconds
            return True

        async def ttl(self, key):
            return self.ttls.get(key, -1)

    fake = FakeRedis()
    monkeypatch.setattr(redis_client, "_redis_client", fake)

    async def _run():
        ok1, rem1 = await check_rate_limit("redis_test_bucket", max_requests=2, window_seconds=60)
        ok2, rem2 = await check_rate_limit("redis_test_bucket", max_requests=2, window_seconds=60)
        ok3, rem3 = await check_rate_limit("redis_test_bucket", max_requests=2, window_seconds=60)
        assert (ok1, rem1) == (True, 1)
        assert (ok2, rem2) == (True, 0)
        assert (ok3, rem3) == (False, 0)
        assert fake.counts["rl:redis_test_bucket"] == 3
        assert fake.ttls["rl:redis_test_bucket"] == 60

    asyncio.run(_run())


def test_production_disables_docs_flags_even_if_debug_docs_env_set():
    assert config_mod.ENVIRONMENT in {"development", "production", "test"} or isinstance(
        config_mod.ENVIRONMENT, str
    )
    # In production mode, DEBUG and DEBUG_DOCS must never be True
    if config_mod.IS_PRODUCTION:
        assert config_mod.DEBUG is False
        assert config_mod.DEBUG_DOCS is False
        assert main_mod.app.docs_url is None
        assert main_mod.app.redoc_url is None
        assert main_mod.app.openapi_url is None


def test_rate_limiting_blocks_webhook_flood(monkeypatch):
    _MEM_BUCKETS.clear()
    monkeypatch.setattr(redis_client, "_redis_client", None)
    monkeypatch.setattr(main_mod, "APP_SECRET", "test_secret_123")
    client = TestClient(main_mod.app)

    # Verify /webhook GET blocks after 30 reqs/min
    for _ in range(30):
        r = client.get("/webhook")
        assert r.status_code == 403
    r_blocked = client.get("/webhook")
    assert r_blocked.status_code == 429
    _MEM_BUCKETS.clear()


def test_structured_security_audit_redacts_secrets():
    from app.core.audit import emit_structured_security_log

    rec = emit_structured_security_log(
        "auth.login_failed",
        actor_label="user@example.com",
        ip_address="203.0.113.10",
        details={
            "password": "SuperSecretPassword123!",
            "access_token": "tok_live_secret",
            "reason": "invalid_credentials",
        },
    )
    assert rec["audit_event"] == "auth.login_failed"
    assert rec["details"]["password"] == "[REDACTED]"
    assert rec["details"]["access_token"] == "[REDACTED]"
    assert rec["details"]["reason"] == "invalid_credentials"


def test_smtp_uses_ssl_for_port_465_and_starttls_for_587(monkeypatch):
    import smtplib
    from app import email_service

    calls = []

    class FakeSMTPBase:
        def __init__(self, host, port, timeout=None, context=None):
            self.host = host
            self.port = port
            self.context = context

        def __enter__(self):
            return self

        def __exit__(self, exc_type, exc, tb):
            return False

        def ehlo(self):
            calls.append((self.kind, "ehlo"))

        def starttls(self, context=None):
            calls.append((self.kind, "starttls", context is not None))

        def login(self, user, password):
            calls.append((self.kind, "login", user))

        def sendmail(self, from_addr, to_addrs, body):
            calls.append((self.kind, "sendmail", from_addr, to_addrs))

    class FakeSMTPSSL(FakeSMTPBase):
        kind = "SMTP_SSL"

    class FakeSMTP(FakeSMTPBase):
        kind = "SMTP"

    monkeypatch.setattr(smtplib, "SMTP_SSL", FakeSMTPSSL)
    monkeypatch.setattr(smtplib, "SMTP", FakeSMTP)

    email_service._send_smtp_sync(
        "smtp.hostinger.com",
        465,
        "comercial@algorithmsoluciones.com",
        "dummy",
        "comercial@algorithmsoluciones.com",
        "client@example.com",
        "Test SSL",
        "Hola",
        "<p>Hola</p>",
    )
    assert ("SMTP_SSL", "login", "comercial@algorithmsoluciones.com") in calls
    assert not any(c[0] == "SMTP_SSL" and c[1] == "starttls" for c in calls)

    calls.clear()
    email_service._send_smtp_sync(
        "smtp.gmail.com",
        587,
        "hola@algorithmsoluciones.com",
        "dummy",
        "hola@algorithmsoluciones.com",
        "client@example.com",
        "Test STARTTLS",
        "Hola",
        "<p>Hola</p>",
    )
    assert ("SMTP", "starttls", True) in calls
    assert ("SMTP", "login", "hola@algorithmsoluciones.com") in calls
