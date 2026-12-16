"""
subtitle_render.py — Telugu text rendering via HarfBuzz + FreeType.

Why HarfBuzz is required:
    PIL's FreeType integration (without RAQM) does not apply OpenType GSUB
    substitutions, so conjuncts such as కొత్త / మొత్తం / చిన్న appear as
    disconnected base glyphs.  HarfBuzz performs full OT shaping before FreeType
    renders each individual shaped glyph bitmap.

Public API (used by compose_shorts.py):
    render_subtitle_frame(frame, text, font_size, max_width_frac) -> Image
    draw_text_wrapped_centered(img, text, cx, y, font_size, max_w,
                               fill, stroke_color, stroke_w) -> int  # returns next_y
    wrap_to_lines(text, font_size, max_px) -> list[str]
    measure_width(text, font_size) -> int
"""

from __future__ import annotations
from pathlib import Path
from PIL import Image, ImageDraw

import uharfbuzz as hb
import freetype

# ── font discovery ────────────────────────────────────────────────────────────
_FONT_CANDIDATES = [
    r"C:\Windows\Fonts\Nirmala.ttc",          # Windows 10/11
    r"C:\Windows\Fonts\NirmalaB.ttf",         # older Windows
    r"C:\Windows\Fonts\Nirmala.ttf",
    r"C:\Windows\Fonts\Gautami.ttf",
    "/usr/share/fonts/truetype/lohit-telugu/Lohit-Telugu.ttf",   # Linux
    "/System/Library/Fonts/Supplemental/Kohinoor Telugu.ttc",    # macOS
]
_FONT_IDX = 0   # TTC face index: 0 = Regular


def _find_font() -> str:
    for p in _FONT_CANDIDATES:
        if Path(p).exists():
            return p
    raise FileNotFoundError(
        "No Telugu font found. Install Nirmala.ttc (Windows) or Lohit-Telugu (Linux)."
    )


# ── font caches ───────────────────────────────────────────────────────────────
_hb_font_cache: dict[int, hb.Font] = {}
_ft_face_cache: freetype.Face | None = None


def _get_hb_font(font_size: int) -> hb.Font:
    if font_size in _hb_font_cache:
        return _hb_font_cache[font_size]
    fp   = _find_font()
    blob = hb.Blob.from_file_path(fp)
    face = hb.Face(blob, index=_FONT_IDX)
    font = hb.Font(face)
    # positions will be in 26.6 fixed-point pixels
    font.scale = (font_size * 64, font_size * 64)
    hb.ot_font_set_funcs(font)
    _hb_font_cache[font_size] = font
    return font


def _get_ft_face(font_size: int) -> freetype.Face:
    global _ft_face_cache
    if _ft_face_cache is None:
        fp = _find_font()
        _ft_face_cache = freetype.Face(fp, index=_FONT_IDX)
    _ft_face_cache.set_pixel_sizes(0, font_size)
    return _ft_face_cache


# ── core measurement ──────────────────────────────────────────────────────────
def measure_width(text: str, font_size: int) -> int:
    """Return shaped pixel width of text (HarfBuzz measurement)."""
    if not text.strip():
        return 0
    font = _get_hb_font(font_size)
    buf  = hb.Buffer()
    buf.add_str(text)
    buf.guess_segment_properties()
    hb.shape(font, buf)
    return sum(p.x_advance for p in buf.glyph_positions) >> 6


def wrap_to_lines(text: str, font_size: int, max_px: int) -> list[str]:
    """Word-wrap Telugu text using shaped pixel widths."""
    words  = text.split()
    lines: list[str] = []
    current = ""
    for word in words:
        candidate = (current + " " + word).strip()
        if measure_width(candidate, font_size) <= max_px:
            current = candidate
        else:
            if current:
                lines.append(current)
            current = word
    if current:
        lines.append(current)
    return lines if lines else [text]


# ── glyph renderer ────────────────────────────────────────────────────────────
def draw_text(
    img: Image.Image,
    text: str,
    x: int,
    baseline_y: int,
    font_size: int,
    fill: tuple[int, int, int] = (255, 255, 255),
    stroke_color: tuple[int, int, int] = (0, 0, 0),
    stroke_w: int = 1,
) -> int:
    """
    Render shaped Telugu text on `img` starting at (x, baseline_y).

    Parameters
    ----------
    x           : left pixel of first glyph (pen start)
    baseline_y  : y-coordinate of text baseline in image space
    stroke_w    : stroke radius in pixels (1 = 8-direction single-px border)

    Returns
    -------
    Total advance width in pixels.
    """
    if not text or not text.strip():
        return 0

    font_hb = _get_hb_font(font_size)
    buf     = hb.Buffer()
    buf.add_str(text)
    buf.guess_segment_properties()
    hb.shape(font_hb, buf)

    face_ft = _get_ft_face(font_size)
    pen_x   = x
    total_w = 0

    # Pre-create solid colour tiles that are reused for each glyph
    _stroke_tile: dict[tuple, Image.Image] = {}
    _fill_tile:   dict[tuple, Image.Image] = {}

    for info, pos in zip(buf.glyph_infos, buf.glyph_positions):
        gid = info.codepoint
        xa  = pos.x_advance >> 6   # advance in whole pixels
        xo  = pos.x_offset  >> 6   # positional offset
        yo  = pos.y_offset   >> 6   # positive = up (font space → subtract in img space)

        face_ft.load_glyph(
            gid,
            freetype.FT_LOAD_RENDER | freetype.FT_LOAD_TARGET_NORMAL,
        )
        bm  = face_ft.glyph.bitmap
        bml = face_ft.glyph.bitmap_left
        bmt = face_ft.glyph.bitmap_top

        if bm.rows > 0 and bm.width > 0:
            alpha = Image.frombytes("L", (bm.width, bm.rows), bytes(bm.buffer))
            gx    = pen_x + xo + bml
            gy    = baseline_y - bmt - yo   # y_offset positive-up → subtract

            sz = (bm.width, bm.rows)

            # stroke (8-direction single-px border)
            if stroke_w > 0:
                if (sz, stroke_color) not in _stroke_tile:
                    _stroke_tile[(sz, stroke_color)] = Image.new("RGB", sz, stroke_color)
                sk = _stroke_tile[(sz, stroke_color)]
                for dx in range(-stroke_w, stroke_w + 1):
                    for dy in range(-stroke_w, stroke_w + 1):
                        if dx == 0 and dy == 0:
                            continue
                        img.paste(sk, (gx + dx, gy + dy), alpha)

            # fill
            if (sz, fill) not in _fill_tile:
                _fill_tile[(sz, fill)] = Image.new("RGB", sz, fill)
            img.paste(_fill_tile[(sz, fill)], (gx, gy), alpha)

        pen_x  += xa
        total_w += xa

    return total_w


def draw_text_centered(
    img: Image.Image,
    text: str,
    cx: int,
    top_y: int,
    font_size: int,
    fill: tuple[int, int, int] = (255, 255, 255),
    stroke_color: tuple[int, int, int] = (0, 0, 0),
    stroke_w: int = 1,
) -> int:
    """
    Render text centered horizontally at cx, with top edge at top_y.
    Returns the line height (for caller to advance y).
    """
    w          = measure_width(text, font_size)
    x          = cx - w // 2
    baseline_y = top_y + font_size   # approximate ascender ≈ font_size
    draw_text(img, text, x, baseline_y, font_size, fill, stroke_color, stroke_w)
    return int(font_size * 1.35)


def draw_text_wrapped_centered(
    img: Image.Image,
    text: str,
    cx: int,
    top_y: int,
    font_size: int,
    max_w: int,
    fill: tuple[int, int, int] = (255, 255, 255),
    stroke_color: tuple[int, int, int] = (0, 0, 0),
    stroke_w: int = 1,
) -> int:
    """
    Word-wrap text, render each line centered at cx.
    Returns y-coordinate immediately below the last line.
    """
    lines  = wrap_to_lines(text, font_size, max_w)
    line_h = int(font_size * 1.35)
    y      = top_y
    for line in lines:
        w = measure_width(line, font_size)
        x = cx - w // 2
        draw_text(img, line, x, y + font_size, font_size, fill, stroke_color, stroke_w)
        y += line_h
    return y


# ── subtitle overlay (main entry point) ──────────────────────────────────────
def render_subtitle_frame(
    frame: Image.Image,
    text: str,
    font_size: int = 52,
    max_width_frac: float = 0.88,
) -> Image.Image:
    """
    Burn HarfBuzz-shaped, wrapped Telugu subtitle into the bottom strip of frame.

    Parameters
    ----------
    frame          : RGB PIL Image (1080×1920)
    text           : subtitle text (one hook line)
    font_size      : font size in pixels
    max_width_frac : max line width as fraction of frame width (0.88 = 950px)

    Returns
    -------
    New RGB Image with subtitle burned in.
    """
    if not text or not text.strip():
        return frame

    w, h   = frame.size
    max_px = int(w * max_width_frac)

    lines  = wrap_to_lines(text, font_size, max_px)
    line_h = int(font_size * 1.35)
    total_h = len(lines) * line_h + 20

    # Position subtitle strip near bottom of frame
    strip_y = h - total_h - 70

    # Dark semi-transparent background strip
    overlay = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    ImageDraw.Draw(overlay).rectangle(
        [(0, strip_y - 14), (w, strip_y + total_h + 14)],
        fill=(0, 0, 0, 180),
    )
    result = Image.alpha_composite(frame.convert("RGBA"), overlay).convert("RGB")

    cx = w // 2
    y  = strip_y
    for line in lines:
        lw = measure_width(line, font_size)
        draw_text(result, line, cx - lw // 2, y + font_size, font_size)
        y += line_h

    return result
