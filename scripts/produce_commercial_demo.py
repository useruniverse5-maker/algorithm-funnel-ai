"""
Productor automatizado de video demo comercial estilo Screen Studio (1920x1080, 30 fps)
para Algorithm Operations AI.

Toma como entrada:
  - demo_output/demo_completo.mp4

Genera:
  - demo_output/demo_comercial_final.mp4          (H.264 + AAC + subtítulos .ass quemados + música ducked)
  - demo_output/capcut_assets/demo_visual_sin_subtitulos.mp4
  - demo_output/capcut_assets/voz_off.mp3
  - demo_output/capcut_assets/subtitulos.srt
  - demo_output/capcut_assets/guion_comercial.md
  - demo_output/qa_frames/frame_01_intro.png .. frame_04_outro.png (para verificación visual)

No lee ni modifica `.env`.
"""
from __future__ import annotations

import asyncio
import math
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
from typing import Any
import wave

import edge_tts
import imageio_ffmpeg
import numpy as np
from PIL import Image, ImageDraw, ImageFilter, ImageFont

REPO_ROOT = Path(__file__).resolve().parents[1]
OUTPUT_DIR = REPO_ROOT / "demo_output"
CAPCUT_DIR = OUTPUT_DIR / "capcut_assets"
QA_DIR = OUTPUT_DIR / "qa_frames"
SOURCE_VIDEO = OUTPUT_DIR / "demo_completo.mp4"
FINAL_VIDEO = OUTPUT_DIR / "demo_comercial_final.mp4"

FFMPEG = imageio_ffmpeg.get_ffmpeg_exe()
VOICE = os.getenv("DEMO_TTS_VOICE", "es-MX-JorgeNeural")
VOICE_RATE = "+5%"

W, H = 1920, 1080
FPS = 30
XFADE_DUR = 0.35

# Ventana flotante estilo Screen Studio (exacta 16:9 = 1696x954)
WIN_W, WIN_H = 1696, 954
WIN_X = (W - WIN_W) // 2  # 112
WIN_Y = 58
WIN_RADIUS = 24

FONT_BOLD = r"C:\Windows\Fonts\segoeuib.ttf"
FONT_REG = r"C:\Windows\Fonts\segoeui.ttf"
FONT_LIGHT = r"C:\Windows\Fonts\segoeuisl.ttf"


SCENES: list[dict[str, Any]] = [
    {
        "id": "intro",
        "kind": "card",
        "pill": "ALGORITHM SOLUCIONES · IA OMNICANAL",
        "title": "Portada / Gancho Comercial",
        "voice": "¿Cuántas ventas pierdes cada semana por tardar en contestar WhatsApp?",
        "min_dur": 3.8,
        "zoom": False,
    },
    {
        "id": "s1_landing",
        "kind": "clip",
        "src_start": 0.0,
        "src_end": 22.0,
        "pill": "PLATAFORMA OMNICANAL IA",
        "title": "Landing — Propuesta de Valor y Planes",
        "voice": (
            "Con Algorithm Soluciones conviertes cada mensaje, anuncio y visita web "
            "en ventas automáticas las 24 horas, desde un solo panel y sin cobros por asiento."
        ),
        "zoom": False,
    },
    {
        "id": "s2_inbox",
        "kind": "clip",
        "src_start": 22.0,
        "src_end": 47.0,
        "pill": "INBOX IA EN TIEMPO REAL",
        "title": "Inbox Omnicanal + Gemini en Vivo + Control Humano",
        "voice": (
            "En el Inbox en vivo, tu agente con Gemini responde en segundos usando precios y horarios reales, "
            "registra el lead al instante y deja que un asesor humano tome el control con un solo clic."
        ),
        "zoom": True,
    },
    {
        "id": "s3_crm",
        "kind": "clip",
        "src_start": 47.0,
        "src_end": 59.0,
        "pill": "CRM & PIPELINE KANBAN",
        "title": "CRM Kanban Interactivo, Ficha y Vista Tabla",
        "voice": (
            "Tu CRM Kanban clasifica cada oportunidad por etapa, muestra en tiempo real si atiende la IA o tu equipo, "
            "y te permite mover tarjetas, guardar notas y exportar a Excel o CSV."
        ),
        "zoom": True,
    },
    {
        "id": "s4_funnels",
        "kind": "clip",
        "src_start": 59.0,
        "src_end": 66.0,
        "pill": "EMBUDOS AUTOMÁTICOS IA",
        "title": "Embudos de Venta IA Multipaso",
        "voice": (
            "Los embudos automáticos hacen seguimiento por WhatsApp, correo con tu marca y SMS, "
            "y se pausan solos en cuanto el prospecto responde o entra tu equipo."
        ),
        "zoom": False,
    },
    {
        "id": "s5_agents",
        "kind": "clip",
        "src_start": 66.0,
        "src_end": 77.0,
        "pill": "AGENTES IA & CONOCIMIENTO",
        "title": "Mis Agentes IA y Base de Conocimiento",
        "voice": (
            "Edita las instrucciones de tus agentes en segundos con tokens cifrados AES-256 "
            "y actualiza precios o políticas en vivo desde tu Base de Conocimiento."
        ),
        "zoom": False,
    },
    {
        "id": "s6_ops",
        "kind": "clip",
        "src_start": 77.0,
        "src_end": 87.3,
        "pill": "INVENTARIO, ÓRDENES & EQUIPO",
        "title": "Inventario, Ventas/Órdenes y Roles RBAC",
        "voice": (
            "Además controlas inventario, órdenes listas para tu contador "
            "y permisos por rol para Dueño, Administradores y Agentes en un mismo lugar."
        ),
        "zoom": False,
    },
    {
        "id": "outro",
        "kind": "card",
        "pill": "EMPIEZA HOY",
        "title": "Cierre CTA — algorithmsoluciones.com",
        "voice": "Pon tu negocio a vender veinticuatro siete. Solicita tu demo en algorithmsoluciones.com.",
        "min_dur": 5.2,
        "zoom": False,
    },
]


def _run_ffmpeg(args: list[str], cwd: Path | None = None) -> subprocess.CompletedProcess:
    cmd = [FFMPEG, "-hide_banner", "-loglevel", "error", "-y", *args]
    proc = subprocess.run(cmd, cwd=str(cwd) if cwd else None, capture_output=True, text=True, check=False)
    if proc.returncode != 0:
        raise RuntimeError(f"FFmpeg error:\nCMD: {' '.join(cmd)}\nSTDERR: {proc.stderr}")
    return proc


def probe_duration(path: Path) -> float:
    proc = subprocess.run([FFMPEG, "-i", str(path)], capture_output=True, text=True, check=False)
    m = re.search(r"Duration:\s*(\d+):(\d+):(\d+(?:\.\d+)?)", proc.stderr)
    if not m:
        raise RuntimeError(f"No se pudo medir duración de {path}:\n{proc.stderr[-400:]}")
    return int(m.group(1)) * 3600 + int(m.group(2)) * 60 + float(m.group(3))


def _load_font(path: str, size: int) -> ImageFont.FreeTypeFont:
    try:
        return ImageFont.truetype(path, size=size)
    except Exception:
        return ImageFont.load_default()


def _make_dark_gradient_bg() -> Image.Image:
    """Fondo degradado elegante #070B19 -> #111C38 con brillos radiales sutiles cian e índigo."""
    y = np.linspace(0.0, 1.0, H, dtype=np.float32)[:, None]
    x = np.linspace(0.0, 1.0, W, dtype=np.float32)[None, :]

    # Base gradient (#070B19 -> #111C38)
    r = 7.0 + (17.0 - 7.0) * (0.65 * y + 0.35 * x)
    g = 11.0 + (28.0 - 11.0) * (0.65 * y + 0.35 * x)
    b = 25.0 + (56.0 - 25.0) * (0.65 * y + 0.35 * x)

    # Radial glow 1 (top-left indigo/purple)
    d1 = np.exp(-(((x - 0.14) / 0.36) ** 2 + ((y - 0.12) / 0.42) ** 2))
    r += 42.0 * d1
    g += 46.0 * d1
    b += 112.0 * d1

    # Radial glow 2 (bottom-right cyan/emerald)
    d2 = np.exp(-(((x - 0.86) / 0.38) ** 2 + ((y - 0.86) / 0.44) ** 2))
    r += 12.0 * d2
    g += 68.0 * d2
    b += 92.0 * d2

    # Radial glow 3 (top-right emerald hint)
    d3 = np.exp(-(((x - 0.82) / 0.28) ** 2 + ((y - 0.10) / 0.32) ** 2))
    r += 8.0 * d3
    g += 52.0 * d3
    b += 44.0 * d3

    arr = np.stack([np.clip(r, 0, 255), np.clip(g, 0, 255), np.clip(b, 0, 255)], axis=-1).astype(np.uint8)
    return Image.fromarray(arr, mode="RGB")


def _wrap_text(draw: ImageDraw.ImageDraw, text: str, font: ImageFont.FreeTypeFont, max_w: int) -> list[str]:
    words = text.split()
    lines: list[str] = []
    cur = ""
    for w in words:
        test = f"{cur} {w}".strip()
        bbox = draw.textbbox((0, 0), test, font=font)
        if bbox[2] - bbox[0] <= max_w or not cur:
            cur = test
        else:
            lines.append(cur)
            cur = w
    if cur:
        lines.append(cur)
    return lines


def build_backdrop_and_mask(tmp_dir: Path) -> tuple[Path, Path]:
    """Crea fondo con sombra suave para la ventana flotante y máscara de esquinas redondeadas."""
    bg = _make_dark_gradient_bg().convert("RGBA")

    # Sombra suave detrás de la ventana flotante
    shadow = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    sdraw = ImageDraw.Draw(shadow)
    sdraw.rounded_rectangle(
        [WIN_X - 4, WIN_Y + 14, WIN_X + WIN_W + 4, WIN_Y + WIN_H + 26],
        radius=WIN_RADIUS + 6,
        fill=(0, 0, 0, 175),
    )
    shadow = shadow.filter(ImageFilter.GaussianBlur(radius=28))
    bg = Image.alpha_composite(bg, shadow).convert("RGB")
    bg_path = tmp_dir / "backdrop.png"
    bg.save(bg_path)

    # Máscara alfa de esquinas redondeadas (con supersampling 2x para bordes sedosos)
    ss = 2
    mask_hi = Image.new("L", (WIN_W * ss, WIN_H * ss), 0)
    mdraw = ImageDraw.Draw(mask_hi)
    mdraw.rounded_rectangle(
        [0, 0, WIN_W * ss - 1, WIN_H * ss - 1],
        radius=WIN_RADIUS * ss,
        fill=255,
    )
    mask = mask_hi.resize((WIN_W, WIN_H), Image.Resampling.LANCZOS)
    mask_path = tmp_dir / "frame_mask.png"
    mask.save(mask_path)
    return bg_path, mask_path


def build_frame_overlay(pill_text: str, out_path: Path) -> Path:
    """Crea overlay transparente con borde luminoso sutil del marco flotante + píldora superior izquierda."""
    ov = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    draw = ImageDraw.Draw(ov)

    # Borde luminoso sutil alrededor de la ventana flotante
    draw.rounded_rectangle(
        [WIN_X, WIN_Y, WIN_X + WIN_W, WIN_Y + WIN_H],
        radius=WIN_RADIUS,
        outline=(56, 189, 248, 95),
        width=2,
    )
    draw.rounded_rectangle(
        [WIN_X - 1, WIN_Y - 1, WIN_X + WIN_W + 1, WIN_Y + WIN_H + 1],
        radius=WIN_RADIUS + 1,
        outline=(99, 102, 241, 45),
        width=2,
    )

    # Píldora moderna discreta en esquina superior izquierda (fuera del contenido de la app)
    font_pill = _load_font(FONT_BOLD, 20)
    txt = pill_text.upper()
    tb = draw.textbbox((0, 0), txt, font=font_pill)
    tw, th = tb[2] - tb[0], tb[3] - tb[1]

    px, py = WIN_X, 12
    pad_x, pad_y = 18, 8
    dot_r = 5
    pill_w = pad_x + dot_r * 2 + 12 + tw + pad_x
    pill_h = th + pad_y * 2 + 2

    draw.rounded_rectangle(
        [px, py, px + pill_w, py + pill_h],
        radius=pill_h // 2,
        fill=(10, 17, 36, 232),
        outline=(56, 189, 248, 155),
        width=2,
    )
    cx = px + pad_x + dot_r
    cy = py + pill_h // 2
    draw.ellipse([cx - dot_r, cy - dot_r, cx + dot_r, cy + dot_r], fill=(16, 185, 129, 255))
    draw.text((cx + dot_r + 11, py + pad_y - 2), txt, font=font_pill, fill=(224, 242, 254, 255))

    # Marca discreta superior derecha
    font_brand = _load_font(FONT_REG, 19)
    brand_txt = "algorithmsoluciones.com"
    bb = draw.textbbox((0, 0), brand_txt, font=font_brand)
    bw = bb[2] - bb[0]
    draw.text((WIN_X + WIN_W - bw - 4, 17), brand_txt, font=font_brand, fill=(148, 163, 184, 210))

    ov.save(out_path)
    return out_path


def build_intro_card(out_path: Path) -> Path:
    """Portada comercial de alto impacto (gancho visual)."""
    img = _make_dark_gradient_bg().convert("RGBA")
    draw = ImageDraw.Draw(img)

    # Panel central sutil con borde luminoso
    box = [190, 170, W - 190, H - 170]
    draw.rounded_rectangle(box, radius=32, fill=(11, 18, 36, 210), outline=(56, 189, 248, 90), width=2)

    # Píldora superior
    f_eyebrow = _load_font(FONT_BOLD, 24)
    eyebrow = "ALGORITHM SOLUCIONES  ·  VENTAS Y SOPORTE CON IA"
    eb = draw.textbbox((0, 0), eyebrow, font=f_eyebrow)
    ew, eh = eb[2] - eb[0], eb[3] - eb[1]
    ex = (W - (ew + 64)) // 2
    ey = 245
    draw.rounded_rectangle(
        [ex, ey, ex + ew + 64, ey + eh + 24],
        radius=999,
        fill=(16, 185, 129, 36),
        outline=(16, 185, 129, 175),
        width=2,
    )
    draw.ellipse([ex + 22, ey + (eh + 24) // 2 - 6, ex + 34, ey + (eh + 24) // 2 + 6], fill=(16, 185, 129, 255))
    draw.text((ex + 46, ey + 9), eyebrow, font=f_eyebrow, fill=(167, 243, 208, 255))

    # Titular gancho grande
    f_h1 = _load_font(FONT_BOLD, 74)
    headline = "¿Cuántas ventas pierdes cada semana por tardar en contestar WhatsApp?"
    lines = _wrap_text(draw, headline, f_h1, W - 520)
    y_cursor = 365
    for idx, line in enumerate(lines):
        lb = draw.textbbox((0, 0), line, font=f_h1)
        lw = lb[2] - lb[0]
        color = (56, 189, 248, 255) if idx == len(lines) - 1 else (248, 250, 252, 255)
        draw.text(((W - lw) // 2, y_cursor), line, font=f_h1, fill=color)
        y_cursor += 96

    # Línea acento esmeralda-cian
    draw.rounded_rectangle([W // 2 - 110, y_cursor + 24, W // 2 + 110, y_cursor + 31], radius=4, fill=(16, 185, 129, 255))

    # Subtítulo valor
    f_sub = _load_font(FONT_REG, 30)
    sub = "Responde en segundos 24/7  ·  CRM Kanban  ·  Embudos IA  ·  Control Humano en 1 Clic"
    sb = draw.textbbox((0, 0), sub, font=f_sub)
    draw.text(((W - (sb[2] - sb[0])) // 2, y_cursor + 64), sub, font=f_sub, fill=(148, 163, 184, 255))

    img.convert("RGB").save(out_path)
    return out_path


def build_outro_card(out_path: Path) -> Path:
    """Cierre CTA de alto impacto."""
    img = _make_dark_gradient_bg().convert("RGBA")
    draw = ImageDraw.Draw(img)

    box = [190, 160, W - 190, H - 160]
    draw.rounded_rectangle(box, radius=32, fill=(11, 18, 36, 218), outline=(16, 185, 129, 120), width=2)

    f_eyebrow = _load_font(FONT_BOLD, 24)
    eyebrow = "ALGORITHM OPERATIONS AI"
    eb = draw.textbbox((0, 0), eyebrow, font=f_eyebrow)
    draw.text(((W - (eb[2] - eb[0])) // 2, 240), eyebrow, font=f_eyebrow, fill=(56, 189, 248, 255))

    f_h1 = _load_font(FONT_BOLD, 82)
    h1 = "Pon tu negocio a vender 24/7"
    hb = draw.textbbox((0, 0), h1, font=f_h1)
    draw.text(((W - (hb[2] - hb[0])) // 2, 315), h1, font=f_h1, fill=(248, 250, 252, 255))

    f_sub = _load_font(FONT_REG, 32)
    sub = "WhatsApp IA  ·  CRM & Pipeline  ·  Embudos Automáticos  ·  Inventario y Órdenes"
    sb = draw.textbbox((0, 0), sub, font=f_sub)
    draw.text(((W - (sb[2] - sb[0])) // 2, 440), sub, font=f_sub, fill=(148, 163, 184, 255))

    # Botón CTA brillante
    f_cta = _load_font(FONT_BOLD, 38)
    cta = "Solicita tu demo  →  algorithmsoluciones.com"
    cb = draw.textbbox((0, 0), cta, font=f_cta)
    cw, ch = cb[2] - cb[0], cb[3] - cb[1]
    bx = (W - (cw + 110)) // 2
    by = 555
    draw.rounded_rectangle(
        [bx, by, bx + cw + 110, by + ch + 46],
        radius=20,
        fill=(16, 185, 129, 255),
    )
    draw.text((bx + 55, by + 18), cta, font=f_cta, fill=(7, 11, 25, 255))

    f_foot = _load_font(FONT_REG, 24)
    foot = "Implementación llave en mano  ·  Usuarios ilimitados  ·  Seguridad empresarial AES-256"
    fb = draw.textbbox((0, 0), foot, font=f_foot)
    draw.text(((W - (fb[2] - fb[0])) // 2, 745), foot, font=f_foot, fill=(203, 213, 225, 235))

    img.convert("RGB").save(out_path)
    return out_path


async def generate_tts_clips(tmp_dir: Path) -> list[dict[str, Any]]:
    """Genera los clips de voz en off con edge-tts y mide la duración real de cada uno."""
    results = []
    for sc in SCENES:
        mp3_path = tmp_dir / f"voice_{sc['id']}.mp3"
        comm = edge_tts.Communicate(sc["voice"], voice=VOICE, rate=VOICE_RATE)
        await comm.save(str(mp3_path))
        dur = probe_duration(mp3_path)
        item = dict(sc)
        item["audio_path"] = mp3_path
        item["audio_dur"] = dur
        results.append(item)
    return results


def synthesize_ambient_music(duration_sec: float, wav_path: Path, sample_rate: int = 44100) -> Path:
    """
    Genera una pista ambiental tech/corporativa cálida, suave y limpia (acordes maj7/add9
    con envolvente respiratoria y pulso muy sutil — sin timbres robóticos ni agresivos).
    """
    n_samples = int(math.ceil(duration_sec * sample_rate))
    t = np.arange(n_samples, dtype=np.float64) / sample_rate

    # Progresión cálida de 4 acordes (4s por acorde = 16s loop): Cmaj9 -> Am9 -> Fmaj7 -> G6
    chords = [
        [130.81, 196.00, 246.94, 293.66, 329.63],  # Cmaj9
        [110.00, 164.81, 196.00, 246.94, 261.63],  # Am9
        [87.31, 130.81, 164.81, 220.00, 261.63],   # Fmaj7
        [98.00, 146.83, 196.00, 246.94, 329.63],   # G6
    ]
    chord_len = 4.0
    left = np.zeros(n_samples, dtype=np.float64)
    right = np.zeros(n_samples, dtype=np.float64)

    n_chords = int(math.ceil(duration_sec / chord_len))
    for ci in range(n_chords):
        start_s = ci * chord_len
        end_s = min(duration_sec, (ci + 1) * chord_len)
        i0 = int(start_s * sample_rate)
        i1 = int(end_s * sample_rate)
        if i1 <= i0:
            continue
        seg_t = t[i0:i1] - start_s
        seg_len = end_s - start_s

        # Envolvente suave con crossfade para cambios de acorde imperceptibles
        env = np.ones_like(seg_t)
        fade = min(0.85, seg_len * 0.35)
        rise = seg_t < fade
        env[rise] = 0.5 - 0.5 * np.cos(np.pi * seg_t[rise] / fade)
        fall = seg_t > (seg_len - fade)
        env[fall] = np.minimum(env[fall], 0.5 - 0.5 * np.cos(np.pi * (seg_len - seg_t[fall]) / fade))

        # Pulso respiratorio ultra suave a 110 BPM / 2 (suave sensación de avance moderno)
        pulse = 0.88 + 0.12 * np.sin(2.0 * np.pi * (110.0 / 120.0) * seg_t)

        freqs = chords[ci % len(chords)]
        pad_l = np.zeros_like(seg_t)
        pad_r = np.zeros_like(seg_t)
        for fi, f in enumerate(freqs):
            gain = 0.24 if fi == 0 else (0.14 if fi < 3 else 0.08)
            # Ligero detune estéreo cálido (±0.25%)
            pad_l += gain * np.sin(2.0 * np.pi * (f * 0.9985) * seg_t + fi * 0.7)
            pad_r += gain * np.sin(2.0 * np.pi * (f * 1.0015) * seg_t + fi * 1.1)
            # 2do armónico muy suave para calidez analógica
            pad_l += (gain * 0.18) * np.sin(2.0 * np.pi * (f * 2.0) * seg_t)
            pad_r += (gain * 0.18) * np.sin(2.0 * np.pi * (f * 2.0) * seg_t + 0.3)

        left[i0:i1] += pad_l * env * pulse
        right[i0:i1] += pad_r * env * pulse

    # Fade-in global (1.2s) y fade-out global (2.2s)
    fi_n = min(int(1.2 * sample_rate), n_samples // 4)
    fo_n = min(int(2.2 * sample_rate), n_samples // 3)
    if fi_n > 0:
        ramp = np.linspace(0.0, 1.0, fi_n)
        left[:fi_n] *= ramp
        right[:fi_n] *= ramp
    if fo_n > 0:
        ramp = np.linspace(1.0, 0.0, fo_n)
        left[-fo_n:] *= ramp
        right[-fo_n:] *= ramp

    # Normalizar con headroom suave
    peak = max(float(np.max(np.abs(left))), float(np.max(np.abs(right))), 1e-6)
    scale = 0.45 / peak
    stereo = np.stack([left * scale, right * scale], axis=-1)
    pcm = (np.clip(stereo, -1.0, 1.0) * 32767.0).astype(np.int16)

    with wave.open(str(wav_path), "wb") as wf:
        wf.setnchannels(2)
        wf.setsampwidth(2)
        wf.setframerate(sample_rate)
        wf.writeframes(pcm.tobytes())
    return wav_path


def render_card_clip(image_path: Path, duration: float, out_mp4: Path) -> None:
    """Renderiza portada o cierre con zoom cinematográfico muy sutil (1.0 -> 1.03)."""
    n_frames = max(1, int(round(duration * FPS)))
    vf = (
        f"scale=2048:1152:flags=lanczos,"
        f"zoompan=z='1+0.03*on/{n_frames}':x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)':"
        f"d={n_frames}:s={W}x{H}:fps={FPS},format=yuv420p"
    )
    _run_ffmpeg(
        [
            "-loop", "1",
            "-i", str(image_path),
            "-t", f"{duration:.3f}",
            "-vf", vf,
            "-r", str(FPS),
            "-c:v", "libx264",
            "-preset", "fast",
            "-crf", "18",
            "-pix_fmt", "yuv420p",
            str(out_mp4),
        ]
    )


def render_screen_scene(
    src_video: Path,
    src_start: float,
    src_end: float,
    target_dur: float,
    backdrop_path: Path,
    mask_path: Path,
    overlay_path: Path,
    zoom_enabled: bool,
    out_mp4: Path,
) -> None:
    """
    Recorta una escena de demo_completo.mp4, ajusta velocidad suavemente al audio,
    aplica zoom-in sutil (en Inbox y CRM), esquinas redondeadas + sombra sobre fondo degradado
    y coloca la píldora de módulo arriba a la izquierda.
    """
    src_dur = max(0.5, src_end - src_start)
    pts_factor = target_dur / src_dur
    # Evitar acelerar excesivamente o ralentizar de más
    pts_factor = max(0.45, min(1.85, pts_factor))
    effective_dur = src_dur * pts_factor
    extra_pad = max(0.0, target_dur - effective_dur)

    # Cadena de procesamiento del video de pantalla
    screen_chain = (
        f"[0:v]trim=start={src_start:.3f}:end={src_end:.3f},setpts=(PTS-STARTPTS)*{pts_factor:.5f}"
    )
    if extra_pad > 0.02:
        screen_chain += f",tpad=stop_mode=clone:stop_duration={extra_pad + 0.1:.3f}"
    screen_chain += f",fps={FPS},trim=duration={target_dur:.3f},setpts=PTS-STARTPTS"

    if zoom_enabled:
        # Zoom sutil 1.0x -> 1.07x con recorte nítido centrado ligeramente hacia la zona de acción
        screen_chain += (
            f",scale=w='trunc(iw*(1+0.07*min(t/{target_dur:.3f},1))/2)*2':"
            f"h='trunc(ih*(1+0.07*min(t/{target_dur:.3f},1))/2)*2':eval=frame:flags=lanczos,"
            f"crop={W}:{H}:'(iw-{W})/2':'(ih-{H})/2'"
        )

    screen_chain += f",scale={WIN_W}:{WIN_H}:flags=lanczos,format=rgba[scr];"

    filter_complex = (
        screen_chain
        + "[2:v]format=gray[msk];"
        + "[scr][msk]alphamerge[rounded];"
        + f"[1:v]format=rgba[bg];"
        + f"[bg][rounded]overlay={WIN_X}:{WIN_Y}:shortest=1[comp1];"
        + "[comp1][3:v]overlay=0:0:shortest=1,format=yuv420p[outv]"
    )

    _run_ffmpeg(
        [
            "-i", str(src_video),
            "-loop", "1", "-i", str(backdrop_path),
            "-loop", "1", "-i", str(mask_path),
            "-loop", "1", "-i", str(overlay_path),
            "-filter_complex", filter_complex,
            "-map", "[outv]",
            "-t", f"{target_dur:.3f}",
            "-r", str(FPS),
            "-c:v", "libx264",
            "-preset", "fast",
            "-crf", "18",
            "-pix_fmt", "yuv420p",
            str(out_mp4),
        ]
    )


def concat_with_xfade(clip_paths: list[Path], clip_durs: list[float], out_mp4: Path) -> None:
    """Une todos los clips con transiciones xfade suaves de 0.35s."""
    inputs: list[str] = []
    for cp in clip_paths:
        inputs.extend(["-i", str(cp)])

    filters: list[str] = []
    cur_label = "[0:v]"
    accum = clip_durs[0]
    for idx in range(1, len(clip_paths)):
        offset = max(0.0, accum - XFADE_DUR)
        next_label = f"[v{idx}]"
        filters.append(
            f"{cur_label}[{idx}:v]xfade=transition=fade:duration={XFADE_DUR:.3f}:offset={offset:.3f}{next_label}"
        )
        cur_label = next_label
        accum = offset + clip_durs[idx]

    filter_complex = ";".join(filters)
    _run_ffmpeg(
        [
            *inputs,
            "-filter_complex", filter_complex,
            "-map", cur_label,
            "-r", str(FPS),
            "-c:v", "libx264",
            "-preset", "medium",
            "-crf", "21",
            "-pix_fmt", "yuv420p",
            "-movflags", "+faststart",
            str(out_mp4),
        ]
    )


def split_caption_chunks(text: str, max_chars: int = 58) -> list[str]:
    """Divide una frase en bloques cortos bien equilibrados para subtítulos modernos."""
    # Primero separar por puntuación natural
    raw_parts = re.split(r"(?<=[.,;?¡!])\s+", text.strip())
    chunks: list[str] = []
    for part in raw_parts:
        if len(part) <= max_chars:
            chunks.append(part)
        else:
            words = part.split()
            cur = ""
            for w in words:
                cand = f"{cur} {w}".strip()
                if len(cand) <= max_chars or not cur:
                    cur = cand
                else:
                    chunks.append(cur)
                    cur = w
            if cur:
                chunks.append(cur)
    # Fusionar bloques muy cortitos (<18 chars) con el vecino si cabe
    merged: list[str] = []
    for c in chunks:
        if merged and len(c) < 20 and len(merged[-1]) + 1 + len(c) <= max_chars + 10:
            merged[-1] = f"{merged[-1]} {c}"
        else:
            merged.append(c)
    return merged


def _fmt_srt(sec: float) -> str:
    ms = max(0, int(round(sec * 1000)))
    hh = ms // 3_600_000
    mm = (ms % 3_600_000) // 60_000
    ss = (ms % 60_000) // 1000
    rem = ms % 1000
    return f"{hh:02d}:{mm:02d}:{ss:02d},{rem:03d}"


def _fmt_ass(sec: float) -> str:
    cs = max(0, int(round(sec * 100)))
    hh = cs // 360_000
    mm = (cs % 360_000) // 6_000
    ss = (cs % 6_000) // 100
    rem = cs % 100
    return f"{hh}:{mm:02d}:{ss:02d}.{rem:02d}"


def _fmt_mmss(sec: float) -> str:
    s = max(0, int(round(sec)))
    return f"{s // 60:02d}:{s % 60:02d}"


def build_subtitles(timeline: list[dict[str, Any]], srt_path: Path, ass_path: Path) -> None:
    """Genera subtítulos sincronizados en formato .srt (CapCut) y .ass (quemado moderno)."""
    cues: list[tuple[float, float, str]] = []
    for item in timeline:
        v_start = item["voice_start"]
        v_dur = item["audio_dur"]
        chunks = split_caption_chunks(item["voice"], max_chars=56)
        total_chars = sum(max(1, len(c)) for c in chunks)
        cursor = v_start
        for ch in chunks:
            share = v_dur * (max(1, len(ch)) / total_chars)
            cues.append((cursor, cursor + share, ch))
            cursor += share

    # Escribir SRT
    srt_lines: list[str] = []
    for idx, (t0, t1, txt) in enumerate(cues, start=1):
        srt_lines.extend([str(idx), f"{_fmt_srt(t0)} --> {_fmt_srt(t1)}", txt, ""])
    srt_path.write_text("\n".join(srt_lines), encoding="utf-8")

    # Escribir ASS estilo moderno (caja oscura semitransparente abajo, texto blanco nítido)
    ass_header = """[Script Info]
ScriptType: v4.00+
PlayResX: 1920
PlayResY: 1080
WrapStyle: 2
ScaledBorderAndShadow: yes

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Default,Segoe UI,40,&H00FFFFFF,&H0038BDF8,&H40070B19,&H40070B19,1,0,0,0,100,100,0.4,0,3,14,0,2,140,140,28,1

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""
    ass_events = []
    for t0, t1, txt in cues:
        clean = txt.replace("\n", " ").replace("{", "(").replace("}", ")")
        ass_events.append(f"Dialogue: 0,{_fmt_ass(t0)},{_fmt_ass(t1)},Default,,0,0,0,,{clean}")
    ass_path.write_text(ass_header + "\n".join(ass_events) + "\n", encoding="utf-8")


def write_commercial_script_md(timeline: list[dict[str, Any]], total_dur: float, out_path: Path) -> None:
    lines = [
        "# Guion Comercial — Algorithm Soluciones (Demo Final)",
        "",
        f"- **Duración total:** `{_fmt_mmss(total_dur)}` ({total_dur:.1f} s)",
        f"- **Voz neural:** `{VOICE}` (velocidad `{VOICE_RATE}`)",
        "- **Video final:** `demo_output/demo_comercial_final.mp4`",
        "- **Assets para CapCut:** `demo_output/capcut_assets/` (`demo_visual_sin_subtitulos.mp4`, `voz_off.mp3`, `subtitulos.srt`)",
        "",
        "---",
        "",
    ]
    for idx, item in enumerate(timeline, start=1):
        lines.extend(
            [
                f"## {idx}. `{_fmt_mmss(item['start'])} - {_fmt_mmss(item['end'])}` · {item['title']}",
                f"- **Píldora en pantalla:** `{item['pill']}`",
                f"> **Locución:** \"{item['voice']}\"",
                "",
            ]
        )
    out_path.write_text("\n".join(lines), encoding="utf-8")


def main() -> None:
    if not SOURCE_VIDEO.exists():
        raise FileNotFoundError(f"No se encontró el video fuente: {SOURCE_VIDEO}")

    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    CAPCUT_DIR.mkdir(parents=True, exist_ok=True)
    QA_DIR.mkdir(parents=True, exist_ok=True)

    with tempfile.TemporaryDirectory(prefix="alg_demo_prod_") as tmp_str:
        tmp_dir = Path(tmp_str)

        print(f"[1/7] Generando locución neural en español ({VOICE}, {VOICE_RATE})...")
        items = asyncio.run(generate_tts_clips(tmp_dir))

        # Calcular duraciones sincronizadas por escena (considerando solapamiento xfade=0.35s)
        for i, it in enumerate(items):
            pad_after = 0.70 if i == len(items) - 1 else 0.75
            dur = it["audio_dur"] + 0.25 + pad_after
            if it.get("min_dur"):
                dur = max(dur, float(it["min_dur"]))
            it["clip_dur"] = round(dur, 3)

        # Calcular timestamps exactos en la línea de tiempo final con xfade
        cursor = 0.0
        for i, it in enumerate(items):
            if i > 0:
                cursor -= XFADE_DUR
            it["start"] = cursor
            it["end"] = cursor + it["clip_dur"]
            it["voice_start"] = cursor + (0.22 if i == 0 else 0.30)
            cursor = it["end"]
        total_dur = cursor

        print(f"[2/7] Creando assets gráficos Screen Studio (1920x1080)...")
        bg_path, mask_path = build_backdrop_and_mask(tmp_dir)
        intro_img = build_intro_card(tmp_dir / "intro_card.png")
        outro_img = build_outro_card(tmp_dir / "outro_card.png")

        print(f"[3/7] Renderizando {len(items)} escenas con marco flotante, píldoras y zooms suaves...")
        clip_paths: list[Path] = []
        clip_durs: list[float] = []
        for it in items:
            out_clip = tmp_dir / f"clip_{it['id']}.mp4"
            if it["id"] == "intro":
                render_card_clip(intro_img, it["clip_dur"], out_clip)
            elif it["id"] == "outro":
                render_card_clip(outro_img, it["clip_dur"], out_clip)
            else:
                ov_path = build_frame_overlay(it["pill"], tmp_dir / f"ov_{it['id']}.png")
                render_screen_scene(
                    src_video=SOURCE_VIDEO,
                    src_start=it["src_start"],
                    src_end=it["src_end"],
                    target_dur=it["clip_dur"],
                    backdrop_path=bg_path,
                    mask_path=mask_path,
                    overlay_path=ov_path,
                    zoom_enabled=bool(it.get("zoom")),
                    out_mp4=out_clip,
                )
            clip_paths.append(out_clip)
            clip_durs.append(it["clip_dur"])

        print("[4/7] Ensamblando video visual maestro con transiciones xfade...")
        visual_master = CAPCUT_DIR / "demo_visual_sin_subtitulos.mp4"
        concat_with_xfade(clip_paths, clip_durs, visual_master)
        actual_video_dur = probe_duration(visual_master)

        print("[5/7] Sincronizando pista de voz (voz_off.mp3) y música ambiental con ducking...")
        voice_master = CAPCUT_DIR / "voz_off.mp3"
        v_inputs: list[str] = []
        v_filters: list[str] = []
        v_labels: list[str] = []
        for idx, it in enumerate(items):
            v_inputs.extend(["-i", str(it["audio_path"])])
            delay_ms = max(0, int(round(it["voice_start"] * 1000)))
            lbl = f"[va{idx}]"
            v_filters.append(
                f"[{idx}:a]aformat=sample_rates=44100:channel_layouts=stereo,"
                f"adelay={delay_ms}|{delay_ms}{lbl}"
            )
            v_labels.append(lbl)
        v_filters.append(
            f"{''.join(v_labels)}amix=inputs={len(items)}:duration=longest:normalize=0,"
            f"apad=whole_dur={actual_video_dur:.3f},atrim=0:{actual_video_dur:.3f},"
            f"loudnorm=I=-16:TP=-1.5:LRA=11[vout]"
        )
        _run_ffmpeg(
            [
                *v_inputs,
                "-filter_complex", ";".join(v_filters),
                "-map", "[vout]",
                "-c:a", "libmp3lame",
                "-b:a", "192k",
                str(voice_master),
            ]
        )

        # Música ambiental + ducking automático bajo la voz (-24 dB)
        music_wav = synthesize_ambient_music(actual_video_dur + 0.5, tmp_dir / "ambient.wav")
        mixed_audio = tmp_dir / "audio_mix.m4a"
        _run_ffmpeg(
            [
                "-i", str(voice_master),
                "-i", str(music_wav),
                "-filter_complex",
                (
                    "[0:a]asplit=2[v_main][v_sc];"
                    "[1:a]volume=-22dB[m_low];"
                    "[m_low][v_sc]sidechaincompress=threshold=0.025:ratio=6:attack=25:release=320[m_duck];"
                    "[v_main][m_duck]amix=inputs=2:duration=first:normalize=0,"
                    f"atrim=0:{actual_video_dur:.3f},alimiter=limit=0.95[aout]"
                ),
                "-map", "[aout]",
                "-c:a", "aac",
                "-b:a", "192k",
                str(mixed_audio),
            ]
        )

        print("[6/7] Generando subtítulos (.srt / .ass) y renderizando demo_comercial_final.mp4...")
        srt_path = CAPCUT_DIR / "subtitulos.srt"
        ass_path = tmp_dir / "subtitulos.ass"
        build_subtitles(items, srt_path, ass_path)
        write_commercial_script_md(items, actual_video_dur, CAPCUT_DIR / "guion_comercial.md")

        # Quemar subtítulos ASS ejecutando ffmpeg con cwd=tmp_dir para evitar problemas de rutas Windows
        _run_ffmpeg(
            [
                "-i", str(visual_master),
                "-i", str(mixed_audio),
                "-vf", "ass=subtitulos.ass",
                "-map", "0:v:0",
                "-map", "1:a:0",
                "-c:v", "libx264",
                "-preset", "medium",
                "-crf", "22",
                "-pix_fmt", "yuv420p",
                "-c:a", "copy",
                "-movflags", "+faststart",
                "-shortest",
                str(FINAL_VIDEO),
            ],
            cwd=tmp_dir,
        )

        # Verificar peso < 25 MB; si excediera, recomprimir suavemente a CRF 24
        size_mb = FINAL_VIDEO.stat().st_size / (1024 * 1024)
        if size_mb > 24.5:
            print(f"    -> Peso inicial {size_mb:.2f} MB > 24.5 MB, optimizando a CRF 24...")
            opt_path = tmp_dir / "demo_opt.mp4"
            _run_ffmpeg(
                [
                    "-i", str(FINAL_VIDEO),
                    "-c:v", "libx264",
                    "-preset", "medium",
                    "-crf", "24",
                    "-pix_fmt", "yuv420p",
                    "-c:a", "copy",
                    "-movflags", "+faststart",
                    str(opt_path),
                ]
            )
            shutil.move(str(opt_path), str(FINAL_VIDEO))
            size_mb = FINAL_VIDEO.stat().st_size / (1024 * 1024)

        print("[7/7] Extrayendo 4 frames QA (Intro, Inbox, CRM, Cierre)...")
        qa_points = [
            ("frame_01_intro.png", items[0]["start"] + 1.8),
            ("frame_02_inbox.png", items[2]["start"] + min(5.0, items[2]["clip_dur"] * 0.5)),
            ("frame_03_crm.png", items[3]["start"] + min(4.0, items[3]["clip_dur"] * 0.45)),
            ("frame_04_outro.png", items[-1]["start"] + 2.2),
        ]
        for fname, ts in qa_points:
            _run_ffmpeg(
                [
                    "-ss", f"{max(0.0, ts):.3f}",
                    "-i", str(FINAL_VIDEO),
                    "-frames:v", "1",
                    str(QA_DIR / fname),
                ]
            )

        final_dur = probe_duration(FINAL_VIDEO)
        print(f"PRODUCTION_OK | duration={final_dur:.1f}s | size={size_mb:.2f}MB | path={FINAL_VIDEO}")


if __name__ == "__main__":
    main()
