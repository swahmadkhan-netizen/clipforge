"""Auto thumbnail per clip: huge 2-4 words, centre safe zone.

Frame is grabbed at 1s, darkened with a centre scrim, and the words are
drawn huge (readable at tiny list size) inside the middle band of the
1080x1920 frame — nothing important at the very top/bottom where YouTube
UI sits. Colours/template come from Settings. Pillow is used when present;
otherwise an ffmpeg drawtext fallback keeps the app working.
"""
from __future__ import annotations
import os, textwrap
from .subproc import run_hidden
from .seo import DEFAULT_THUMBNAIL, THUMBNAIL_TEMPLATES

_FONT_CANDIDATES = [
    r"C:\Windows\Fonts\arialbd.ttf", r"C:\Windows\Fonts\Arial Bold.ttf",
    "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
    "/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf",
]


def _run(cmd):
    r = run_hidden(cmd, capture_output=True, text=True, timeout=300)
    if r.returncode != 0:
        raise RuntimeError(f"{cmd[0]} failed: {r.stderr[-500:]}")
    return r


def resolve_style(settings_thumb: dict | None) -> dict:
    style = {**DEFAULT_THUMBNAIL, **(settings_thumb or {})}
    template = THUMBNAIL_TEMPLATES.get(style.get("template"))
    if template and not (settings_thumb or {}).get("_custom_colours"):
        # Template colours win unless the user tweaked colours by hand
        # (the dashboard sends _custom_colours when a colour picker changes).
        style.update(template)
    style["words"] = max(2, min(4, int(style.get("words", 3) or 3)))
    try:
        style["font_scale"] = max(0.7, min(1.4, float(style.get("font_scale", 1.0))))
    except Exception:
        style["font_scale"] = 1.0
    return style


def wrap_words(text: str, words: int) -> list[str]:
    """2-4 huge words -> 1-2 centred lines."""
    parts = (text or "WAIT FOR IT").upper().split()[:max(2, min(4, words))]
    if len(parts) <= 2:
        return [" ".join(parts)]
    mid = (len(parts) + 1) // 2
    return [" ".join(parts[:mid]), " ".join(parts[mid:])]


def _hex(color: str, fallback=(255, 210, 63)) -> tuple:
    c = str(color or "").strip().lstrip("#")
    try:
        return tuple(int(c[i:i + 2], 16) for i in (0, 2, 4))
    except Exception:
        return fallback


def make_thumbnail(video: str, out: str, text: str,
                   settings_thumb: dict | None = None) -> dict:
    style = resolve_style(settings_thumb)
    lines = wrap_words(text, style["words"])
    frame = out + ".frame.jpg"
    _run(["ffmpeg", "-y", "-ss", "1", "-i", video, "-frames:v", "1",
          "-vf", "scale=1080:1920:force_original_aspect_ratio=increase,"
                 "crop=1080:1920", frame])
    try:
        from PIL import Image, ImageDraw, ImageFont, ImageEnhance
    except Exception:
        return _ffmpeg_fallback(frame, out, lines, style)
    img = Image.open(frame).convert("RGB").resize((1080, 1920))
    img = ImageEnhance.Brightness(img).enhance(0.82)
    img = ImageEnhance.Color(img).enhance(1.15)
    # Centre scrim (safe zone ~35%-65% height) so text pops on any frame.
    scrim = Image.new("L", (1, 1920), 0)
    for y in range(1920):
        t = abs(y - 960) / 620
        scrim.putpixel((0, y), int(150 * max(0.0, 1 - t)))
    img = Image.composite(Image.new("RGB", img.size, (0, 0, 0)), img,
                          scrim.resize(img.size))
    draw = ImageDraw.Draw(img)
    font_path = next((f for f in _FONT_CANDIDATES if os.path.isfile(f)), None)
    size = int(190 * style["font_scale"])
    while size > 60:
        font = (ImageFont.truetype(font_path, size) if font_path
                else ImageFont.load_default())
        widest = max(draw.textlength(line, font=font) for line in lines)
        if widest <= 960:  # 60px side margins
            break
        size -= 10
    stroke = max(6, size // 12)
    line_h = int(size * 1.12)
    y = 960 - (line_h * len(lines)) // 2
    # Accent bar above the words.
    bar_w = 220
    draw.rounded_rectangle([(1080 - bar_w) // 2, y - 46,
                            (1080 + bar_w) // 2, y - 26], radius=10,
                           fill=_hex(style["accent_color"], (255, 59, 48)))
    for line in lines:
        w = draw.textlength(line, font=font)
        draw.text(((1080 - w) / 2, y), line, font=font,
                  fill=_hex(style["text_color"]),
                  stroke_width=stroke,
                  stroke_fill=_hex(style["stroke_color"], (0, 0, 0)))
        y += line_h
    img.save(out, "JPEG", quality=90)
    os.remove(frame)
    return {"path": out, "text": " ".join(lines), "lines": lines,
            "style": style, "engine": "pillow", "size": [1080, 1920]}


def _ffmpeg_fallback(frame: str, out: str, lines: list[str], style: dict) -> dict:
    text = "\\n".join(lines).replace("'", "").replace(":", " ")
    color = str(style["text_color"]).lstrip("#")
    stroke = str(style["stroke_color"]).lstrip("#")
    size = int(170 * style["font_scale"])
    _run(["ffmpeg", "-y", "-i", frame, "-vf",
          (f"drawtext=text='{text}':fontsize={size}:fontcolor=0x{color}:"
           f"borderw=10:bordercolor=0x{stroke}:"
           "x=(w-text_w)/2:y=(h-text_h)/2"), out])
    os.remove(frame)
    return {"path": out, "text": " ".join(lines), "lines": lines,
            "style": style, "engine": "ffmpeg", "size": [1080, 1920]}
