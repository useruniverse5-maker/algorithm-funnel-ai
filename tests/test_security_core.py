import base64
from app.auth_helpers import (
    decode_data_uri_image,
    hash_invite_token,
    safe_avatar_src,
    validate_and_encode_image,
    validate_strong_password,
)
from app.security import (
    create_session_token,
    decrypt_secret,
    encrypt_secret,
    hash_password,
    safe_http_url,
    verify_password,
    verify_session_token,
)


def test_strong_password_policy():
    weak_cases = ["12345678", "abcdefgh", "Abcdefgh", "Abcdefg1", "Short1!"]
    for pw in weak_cases:
        ok, _ = validate_strong_password(pw)
        assert not ok, f"Debió rechazar contraseña débil: {pw}"

    ok, err = validate_strong_password("Empresa2026!")
    assert ok and err == ""


def test_avatar_blocks_xss_and_svg():
    assert safe_avatar_src("javascript:alert(1)") == ""
    assert safe_avatar_src("data:image/svg+xml;base64,PHN2Zz4=") == ""
    assert safe_avatar_src("http://sitio-inseguro.com/a.png") == ""
    assert safe_avatar_src("https://cdn.algorithmsoluciones.com/logo.png") != ""


def test_binary_image_magic_bytes_validation():
    fake_script = b"<script>alert('xss')</script>"
    ok, _ = validate_and_encode_image(fake_script)
    assert not ok

    tiny_png = base64.b64decode(
        "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII="
    )
    ok, data_uri = validate_and_encode_image(tiny_png)
    assert ok and data_uri.startswith("data:image/png;base64,")

    ok2, _ = decode_data_uri_image(data_uri)
    assert ok2


def test_aes_encryption_and_passwords():
    secret = "shpat_live_secret_token_2026"
    enc = encrypt_secret(secret)
    assert enc != secret
    assert decrypt_secret(enc) == secret

    h = hash_password("ClaveSegura#99")
    assert verify_password("ClaveSegura#99", h)
    assert not verify_password("OtraClave#99", h)


def test_session_tokens_and_invite_hashing():
    tok = create_session_token(42, "empresa-demo", "admin@demo.com")
    data = verify_session_token(tok)
    assert data is not None
    assert data["tid"] == "empresa-demo"
    assert data["email"] == "admin@demo.com"
    assert verify_session_token(tok + "tampered") is None

    h1 = hash_invite_token("raw_token_abc")
    assert len(h1) == 64 and h1 != "raw_token_abc"
    assert safe_http_url("https://algorithmsoluciones.com") == "https://algorithmsoluciones.com"