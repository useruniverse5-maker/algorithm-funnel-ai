"""
Pruebas empresariales de ciclo de vida de sesión, anti-bfcache, revocación real
(Redis + PostgreSQL), CSRF en logout, WebSocket revocation, anti Open Redirect
y cambio limpio de cuenta (Superadmin -> cliente normal).
"""
import re
import secrets
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect
from app import config as config_mod, database as db, main as app_main
from app.core.deps import COOKIE_NAME, CSRF_COOKIE_NAME
from app.security import sanitize_next_url

ORIGIN_HDR = {"origin": "https://testserver"}


async def _cleanup(tids: list[str]) -> None:
    if not db._pool or not tids:
        return
    async with db._pool.acquire() as conn:
        for tid in tids:
            for tbl in (
                "user_sessions",
                "audit_logs",
                "messages",
                "conversations",
                "qualified_leads",
                "funnel_runs",
                "funnels",
                "knowledge_docs",
                "agents",
                "team_invites",
                "users",
                "tenants",
            ):
                await conn.execute(f"DELETE FROM {tbl} WHERE tenant_id = $1;", tid)


def _assert_no_store_headers(resp, label: str = "") -> None:
    cc = (resp.headers.get("cache-control") or "").lower()
    assert "no-store" in cc, f"{label}: falta no-store en Cache-Control ({cc})"
    assert "no-cache" in cc, f"{label}: falta no-cache en Cache-Control ({cc})"
    assert "must-revalidate" in cc, f"{label}: falta must-revalidate en Cache-Control ({cc})"
    assert "private" in cc, f"{label}: falta private en Cache-Control ({cc})"
    assert (resp.headers.get("pragma") or "").lower() == "no-cache", f"{label}: falta Pragma: no-cache"
    assert (resp.headers.get("expires") or "") == "0", f"{label}: falta Expires: 0"
    vary = (resp.headers.get("vary") or "").lower()
    assert "cookie" in vary, f"{label}: falta Vary: Cookie ({vary})"


def _extract_csrf_from_html(html_text: str) -> str:
    m = re.search(r'name="csrf_token"\s+value="([^"]+)"', html_text)
    return m.group(1) if m else ""


def test_sanitize_next_url_blocks_open_redirects_and_loops():
    blocked = [
        "",
        "https://evil.com",
        "http://evil.com/inbox",
        "//evil.com",
        "//evil.com/inbox",
        "/\\evil.com",
        "javascript:alert(1)",
        "///evil.com",
        "/inbox\r\nSet-Cookie: a=b",
        "/logout",
        "/logout?foo=1",
        "/login",
        "/signup",
        "/auth/google",
        "/auth/google/callback?code=1",
        "inbox",
    ]
    for bad in blocked:
        assert sanitize_next_url(bad) == "", f"Debió bloquear next={bad!r}"

    assert sanitize_next_url("/inbox") == "/inbox"
    assert sanitize_next_url("/billing") == "/billing"
    assert sanitize_next_url("/superadmin?tab=security") == "/superadmin?tab=security"
    assert sanitize_next_url("/crm?status=Nuevo") == "/crm?status=Nuevo"


def test_cache_headers_revocation_ws_csrf_open_redirect_and_account_switch(monkeypatch):
    suffix = secrets.token_hex(4)
    created_tids: list[str] = []
    sa_email = f"useruniverse5+{suffix}@gmail.com"
    client_email = f"operaciones.irontruck2+{suffix}@gmail.com"
    password = "Password2026!"

    with TestClient(app_main.app, base_url="https://testserver") as client:
        try:
            # Crear cuenta Superadmin y cuenta cliente normal
            tid_sa, uid_sa = client.portal.call(
                db.register_tenant_and_owner,
                f"Algorithm HQ {suffix}",
                sa_email,
                password,
                "https://algorithmsoluciones.com",
                "local",
                "agency",
                "Superadmin HQ",
                "",
                True,
                "active",
            )
            created_tids.append(tid_sa)

            tid_cli, uid_cli = client.portal.call(
                db.register_tenant_and_owner,
                f"IronTruck Operaciones {suffix}",
                client_email,
                password,
                "",
                "local",
                "none",
                "Operaciones IronTruck",
                "",
                True,
                "inactive",
            )
            created_tids.append(tid_cli)

            monkeypatch.setattr(config_mod, "SUPERADMIN_EMAILS", {sa_email})

            # 1) /login sin sesión: tiene headers anti-cache strict
            r_login_get = client.get("/login")
            assert r_login_get.status_code == 200
            _assert_no_store_headers(r_login_get, "GET /login")

            # Asset estático mantiene política cacheable pública (NO no-store)
            r_static = client.get("/static/brand/favicon.ico")
            if r_static.status_code == 200:
                assert "no-store" not in (r_static.headers.get("cache-control") or "").lower()

            # 2) /api/v1/auth/session sin sesión -> 401 con no-store + Vary: Cookie
            r_sess_anon = client.get("/api/v1/auth/session")
            assert r_sess_anon.status_code == 401
            _assert_no_store_headers(r_sess_anon, "GET /api/v1/auth/session (anon)")

            # 3) Protección anti Open Redirect en POST /login
            r_evil_login = client.post(
                "/login",
                headers=ORIGIN_HDR,
                data={"email": sa_email, "password": password, "next": "https://evil.com/phish"},
                follow_redirects=False,
            )
            assert r_evil_login.status_code == 303
            assert r_evil_login.headers["location"] == "/inbox"
            _assert_no_store_headers(r_evil_login, "POST /login")

            # Capturar cookies reales del Superadmin
            sa_session_cookie = client.cookies.get(COOKIE_NAME)
            sa_csrf_cookie = client.cookies.get(CSRF_COOKIE_NAME)
            assert sa_session_cookie, "Debe emitir cookie saas_session"
            assert sa_csrf_cookie, "Debe emitir cookie saas_csrf"
            assert client.portal.call(db.count_active_user_sessions, uid_sa) == 1

            # 4) Cabeceras anti-cache y anti-bfcache en TODAS las rutas privadas y API (sin seguir redirects)
            for route in ("/inbox", "/superadmin", "/billing", "/agents", "/api/v1/inbox", "/api/v1/auth/session"):
                resp = client.get(route, follow_redirects=False)
                assert resp.status_code == 200, f"{route} devolvió {resp.status_code}"
                _assert_no_store_headers(resp, f"GET {route}")

            # Verificar presencia de guard anti-bfcache, multi-tab y WS stop-reconnect en /inbox
            r_inbox_html = client.get("/inbox", follow_redirects=False)
            assert r_inbox_html.status_code == 200
            assert "pageshow" in r_inbox_html.text
            assert "back_forward" in r_inbox_html.text
            assert "/api/v1/auth/session" in r_inbox_html.text
            assert "BroadcastChannel" in r_inbox_html.text
            assert "window.location.replace" in r_inbox_html.text
            assert "4401" in r_inbox_html.text
            form_csrf = _extract_csrf_from_html(r_inbox_html.text)
            assert form_csrf == sa_csrf_cookie

            # /api/v1/auth/session autenticado devuelve 200 con identidad correcta
            r_sess_sa = client.get("/api/v1/auth/session")
            assert r_sess_sa.status_code == 200
            sess_data = r_sess_sa.json()
            assert sess_data["authenticated"] is True
            assert sess_data["user_id"] == uid_sa
            assert sess_data["is_superadmin"] is True

            # GET /login mientras está autenticado redirige 303 -> /inbox (sin rebote a login)
            r_login_while_auth = client.get("/login", follow_redirects=False)
            assert r_login_while_auth.status_code == 303
            assert r_login_while_auth.headers["location"] == "/inbox"

            # Callback OAuth caducado mientras está autenticado redirige limpio a /inbox sin error
            r_stale_oauth = client.get(
                "/auth/google/callback?code=expired&state=consumed",
                follow_redirects=False,
            )
            assert r_stale_oauth.status_code == 303
            assert r_stale_oauth.headers["location"] == "/inbox"

            # GET /logout NUNCA revoca sesión (protección contra prefetch / historial)
            r_get_logout = client.get("/logout", follow_redirects=False)
            assert r_get_logout.status_code == 303
            assert r_get_logout.headers["location"] == "/inbox"
            assert client.get("/api/v1/auth/session").status_code == 200

            # POST /logout sin CSRF válido -> 403 y sesión sigue activa
            r_csrf_fail = client.post(
                "/logout",
                headers=ORIGIN_HDR,
                data={"csrf_token": "forged-token"},
                follow_redirects=False,
            )
            assert r_csrf_fail.status_code == 403
            assert client.get("/api/v1/auth/session").status_code == 200

            # WebSocket /ws/inbox acepta la sesión activa
            with client.websocket_connect(
                "wss://testserver/ws/inbox",
                headers={
                    "origin": "https://testserver",
                    "cookie": f"{COOKIE_NAME}={sa_session_cookie}",
                },
            ) as ws:
                hello = ws.receive_json()
                assert hello["type"] == "connected"
                assert hello["tenant_id"] == tid_sa

            # 5) Logout real con CSRF válido: revoca en Redis + PostgreSQL y limpia cookies con atributos exactos
            r_logout = client.post(
                "/logout",
                headers=ORIGIN_HDR,
                data={"csrf_token": form_csrf},
                follow_redirects=False,
            )
            assert r_logout.status_code == 303
            assert r_logout.headers["location"] == "/login?logged_out=1"
            _assert_no_store_headers(r_logout, "POST /logout")
            set_cookie_hdrs = [v for k, v in r_logout.headers.multi_items() if k.lower() == "set-cookie"]
            assert any(
                f"{COOKIE_NAME}=" in h and "Max-Age=0" in h and "Path=/" in h and "HttpOnly" in h
                for h in set_cookie_hdrs
            )
            assert any(
                f"{CSRF_COOKIE_NAME}=" in h and "Max-Age=0" in h and "Path=/" in h
                for h in set_cookie_hdrs
            )

            # Contador de sesiones activas en PostgreSQL baja a 0
            assert client.portal.call(db.count_active_user_sessions, uid_sa) == 0

            # 6) Reutilizar la cookie ANTERIOR del Superadmin es rechazado irreversiblemente
            client.cookies.set(COOKIE_NAME, sa_session_cookie)
            for html_route in ("/inbox", "/superadmin", "/billing"):
                r_replay = client.get(html_route, follow_redirects=False)
                assert r_replay.status_code == 303, f"Replay en {html_route} debió redirigir 303"
                assert r_replay.headers["location"].startswith("/login")
                _assert_no_store_headers(r_replay, f"Replay {html_route}")

            # Re-inyectar cookie revocada (la respuesta anterior la limpió) para probar API y WS
            client.cookies.set(COOKIE_NAME, sa_session_cookie)
            assert client.get("/api/v1/inbox").status_code == 401
            r_sess_revoked = client.get("/api/v1/auth/session")
            assert r_sess_revoked.status_code == 401
            _assert_no_store_headers(r_sess_revoked, "Replay /api/v1/auth/session")

            # WebSocket rechaza la cookie revocada con código 4401
            ws_rejected = False
            ws_code = None
            try:
                with client.websocket_connect(
                    "wss://testserver/ws/inbox",
                    headers={
                        "origin": "https://testserver",
                        "cookie": f"{COOKIE_NAME}={sa_session_cookie}",
                    },
                ) as ws:
                    ws.receive_text()
            except WebSocketDisconnect as exc:
                ws_rejected = True
                ws_code = exc.code
            assert ws_rejected is True, "WebSocket debió rechazar la sesión revocada"
            assert ws_code == 4401, f"Código de cierre WS esperado 4401, obtenido {ws_code}"

            # 7) Cambio limpio de cuenta en el mismo navegador: Superadmin -> cliente normal
            client.cookies.clear()
            r_cli_login = client.post(
                "/login",
                headers=ORIGIN_HDR,
                data={"email": client_email, "password": password, "next": "/billing"},
                follow_redirects=False,
            )
            assert r_cli_login.status_code == 303
            assert r_cli_login.headers["location"] == "/billing"

            r_sess_cli = client.get("/api/v1/auth/session")
            assert r_sess_cli.status_code == 200
            cli_sess = r_sess_cli.json()
            assert cli_sess["user_id"] == uid_cli
            assert cli_sess["tenant_id"] == tid_cli
            assert cli_sess["is_superadmin"] is False

            # Cero rastros de privilegios Superadmin
            assert client.get("/superadmin").status_code == 403
            r_cli_inbox = client.get("/inbox")
            assert r_cli_inbox.status_code == 200
            assert f"IronTruck Operaciones {suffix}" in r_cli_inbox.text
            assert f"Algorithm HQ {suffix}" not in r_cli_inbox.text
            assert "Control Superadmin" not in r_cli_inbox.text
            assert client.portal.call(db.count_active_user_sessions, uid_cli) == 1

            # Prueba adicional de open redirect con //evil.com tras logout del cliente
            cli_csrf = _extract_csrf_from_html(r_cli_inbox.text)
            assert client.post(
                "/logout",
                headers=ORIGIN_HDR,
                data={"csrf_token": cli_csrf},
                follow_redirects=False,
            ).status_code == 303
            assert client.portal.call(db.count_active_user_sessions, uid_cli) == 0

            r_proto_rel = client.post(
                "/login",
                headers=ORIGIN_HDR,
                data={"email": client_email, "password": password, "next": "//evil.com/steal"},
                follow_redirects=False,
            )
            assert r_proto_rel.status_code == 303
            assert r_proto_rel.headers["location"] == "/inbox"
        finally:
            client.portal.call(_cleanup, created_tids)
