"""
Pruebas de las páginas legales públicas (/privacidad, /terminos, /eliminacion-de-datos):
- Respuesta 200 OK sin sesión ni cookies
- Cabeceras estrictas (CSP sin JS, X-Frame-Options DENY, nosniff, Referrer-Policy, Cache-Control 3600)
- Cero JavaScript inline/externo y contenido legal completo + enlace a /login
- Enlaces legales visibles en el pie de página de /login
- Bloqueo de intentos de evasión (/api/admin/privacidad, /inbox?next=/privacidad, /privacidad/extra, POST)
"""
from fastapi.testclient import TestClient
from app import main as app_main

EXPECTED_LEGAL_CSP = (
    "default-src 'none'; "
    "style-src 'self' 'unsafe-inline'; "
    "img-src 'self' data:; "
    "font-src 'self'; "
    "base-uri 'none'; "
    "form-action 'none'; "
    "frame-ancestors 'none'"
)


def test_legal_pages_headers_content_zero_js_and_login_footer():
    client = TestClient(app_main.app, base_url="https://testserver")

    expected_snippets = {
        "/privacidad": [
            "Política de Privacidad y Protección de Datos Personales",
            "24 de diciembre de 2026",
            "Julio César Huerta Pelayo",
            "Prol. Constituyentes Ote. 92, Fraccionamiento Zen, 76246 Santiago de Querétaro, Qro., México",
            "LFPDPPP",
            "RGPD",
            "Google API Services User Data Policy",
            "AES-256",
            "Derechos ARCO",
            "/eliminacion-de-datos",
            'href="/login"',
            "/static/brand/logo-light.png",
        ],
        "/terminos": [
            "Condiciones del Servicio (Términos y Condiciones)",
            "24 de diciembre de 2026",
            "Julio César Huerta Pelayo",
            "Uso Aceptable y Cumplimiento Obligatorio de Políticas de Meta",
            "Propiedad Intelectual",
            "últimos tres (3) meses",
            "Santiago de Querétaro, Querétaro, México",
            "comercial@algorithmsoluciones.com",
            'href="/login"',
            "/static/brand/logo-light.png",
        ],
        "/eliminacion-de-datos": [
            "Instrucciones de Eliminación de Datos de Usuario",
            "24 de diciembre de 2026",
            "Julio César Huerta Pelayo",
            "Solicitud de Eliminación de Datos",
            "Integraciones comerciales",
            "15 días hábiles",
            'href="/privacidad"',
            'href="/login"',
            "/static/brand/logo-light.png",
        ],
    }

    for path, snippets in expected_snippets.items():
        r = client.get(path, follow_redirects=False)
        assert r.status_code == 200, f"{path} debe devolver 200 OK"
        assert r.headers.get("content-security-policy") == EXPECTED_LEGAL_CSP
        assert r.headers.get("x-content-type-options") == "nosniff"
        assert r.headers.get("x-frame-options") == "DENY"
        assert r.headers.get("referrer-policy") == "strict-origin-when-cross-origin"
        assert r.headers.get("cache-control") == "public, max-age=3600"
        assert "<script" not in r.text.lower(), f"{path} no debe contener JavaScript"
        for text in snippets:
            assert text in r.text, f"Falta texto obligatorio en {path}: {text}"

        # Métodos distintos de GET no permitidos
        assert client.post(path, follow_redirects=False).status_code == 405

    # Pie de página en /login incluye los 3 enlaces legales
    r_login = client.get("/login", follow_redirects=False)
    assert r_login.status_code == 200
    assert 'href="/privacidad"' in r_login.text
    assert "Política de Privacidad" in r_login.text
    assert 'href="/terminos"' in r_login.text
    assert "Condiciones del Servicio" in r_login.text
    assert 'href="/eliminacion-de-datos"' in r_login.text
    assert "Eliminación de Datos" in r_login.text


def test_legal_paths_cannot_bypass_authentication():
    client = TestClient(app_main.app, base_url="https://testserver")

    # 1) /api/admin/privacidad -> 404 (no coincide con lista blanca exacta)
    r_admin = client.get("/api/admin/privacidad", follow_redirects=False)
    assert r_admin.status_code in {401, 403, 404}

    # 2) /inbox?next=/privacidad -> redirige a /login (sin bypass de sesión)
    r_inbox = client.get("/inbox?next=/privacidad", follow_redirects=False)
    assert r_inbox.status_code in {302, 303}
    assert r_inbox.headers["location"].startswith("/login")

    # 3) /privacidad/extra y variantes -> 404 (coincidencia estricta, sin startswith)
    for bad in ("/privacidad/extra", "/terminos/extra", "/eliminacion-de-datos/extra"):
        r_bad = client.get(bad, follow_redirects=False)
        assert r_bad.status_code == 404, f"{bad} debió devolver 404"
