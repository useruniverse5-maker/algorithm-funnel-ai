import base64
import hashlib
import re
from app.security import safe_http_url

MAX_IMAGE_BYTES = 250 * 1024
PASSWORD_RULES_TEXT = (
    "Mínimo 8 caracteres, al menos una mayúscula, una minúscula, un número y un carácter especial."
)


def validate_strong_password(password: str) -> tuple[bool, str]:
    pw = password or ""
    missing = []
    if len(pw) < 8:
        missing.append("mínimo 8 caracteres")
    if not any(c.isupper() for c in pw):
        missing.append("una mayúscula")
    if not any(c.islower() for c in pw):
        missing.append("una minúscula")
    if not any(c.isdigit() for c in pw):
        missing.append("un número")
    if not any((not c.isalnum()) and (not c.isspace()) for c in pw):
        missing.append("un carácter especial (ej. !@#$%&*._-)")
    if missing:
        return False, "La contraseña debe incluir: " + ", ".join(missing) + "."
    return True, ""


def hash_invite_token(raw_token: str) -> str:
    return hashlib.sha256((raw_token or "").encode("utf-8")).hexdigest()


def safe_avatar_src(value: str) -> str:
    v = (value or "").strip()
    if not v:
        return ""
    if v.startswith("data:image/"):
        if len(v) > 350_000:
            return ""
        if re.fullmatch(r"data:image/(png|jpeg|jpg|webp|gif);base64,[A-Za-z0-9+/=]+", v):
            return v
        return ""
    cleaned = safe_http_url(v)
    return cleaned if cleaned.startswith("https://") else ""


def validate_and_encode_image(raw_bytes: bytes) -> tuple[bool, str]:
    if not raw_bytes:
        return False, "No se recibió ninguna imagen."
    if len(raw_bytes) > MAX_IMAGE_BYTES:
        return False, "La imagen supera el tamaño máximo permitido (250 KB)."

    mime = ""
    if raw_bytes.startswith(b"\x89PNG\r\n\x1a\n"):
        mime = "image/png"
    elif raw_bytes.startswith(b"\xff\xd8\xff"):
        mime = "image/jpeg"
    elif raw_bytes.startswith((b"GIF87a", b"GIF89a")):
        mime = "image/gif"
    elif raw_bytes.startswith(b"RIFF") and len(raw_bytes) >= 12 and raw_bytes[8:12] == b"WEBP":
        mime = "image/webp"
    else:
        return False, "Formato no válido. Usa JPG, PNG, WebP o GIF."

    encoded = base64.b64encode(raw_bytes).decode("ascii")
    return True, f"data:{mime};base64,{encoded}"


def decode_data_uri_image(data_uri: str) -> tuple[bool, str]:
    v = (data_uri or "").strip()
    m = re.fullmatch(r"data:image/(png|jpeg|webp|gif);base64,([A-Za-z0-9+/=]+)", v)
    if not m:
        return False, "Datos de imagen inválidos."
    try:
        raw = base64.b64decode(m.group(2), validate=True)
    except Exception:
        return False, "No se pudo decodificar la imagen."
    return validate_and_encode_image(raw)


PASSWORD_CHECKLIST_JS = """
<script>
  (function() {
    document.querySelectorAll("[data-pw-check]").forEach(function(inp) {
      var box = document.getElementById(inp.getAttribute("data-pw-check"));
      if (!box) return;
      function paint() {
        var v = inp.value || "";
        var checks = {
          len: v.length >= 8,
          up: /[A-Z]/.test(v),
          lo: /[a-z]/.test(v),
          num: /[0-9]/.test(v),
          sp: /[^A-Za-z0-9\\s]/.test(v)
        };
        Object.keys(checks).forEach(function(k) {
          var el = box.querySelector("[data-rule='" + k + "']");
          if (!el) return;
          el.classList.toggle("ok", checks[k]);
        });
      }
      inp.addEventListener("input", paint);
      paint();
    });
  })();
</script>
"""


def password_checklist_html(box_id: str = "pwRules") -> str:
    return (
        f'<div id="{box_id}" class="pw-rules">'
        '<span data-rule="len">8+ caracteres</span>'
        '<span data-rule="up">Mayúscula</span>'
        '<span data-rule="lo">Minúscula</span>'
        '<span data-rule="num">Número</span>'
        '<span data-rule="sp">Símbolo (!@#$)</span>'
        "</div>"
    )