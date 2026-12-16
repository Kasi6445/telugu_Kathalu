#!/usr/bin/env python3
"""
shape_telugu.py — Per-word Telugu renderer via HarfBuzz + FreeType.

Renders one Telugu word at a time to a transparent RGBA PIL image.
Supports per-call fill color, stroke, and scale (used for spring-bounce
animation by word_caption.py).

measure_word() gives HarfBuzz-accurate pixel widths for layout decisions
without creating an image.

Standalone test:
    python shape_telugu.py
  → writes word_test.png showing  మొత్తం కొత్త చిన్న యొక్క రహస్యాన్ని
    with correct conjuncts; eyeball before building animation on top.
"""

from __future__ import annotations
import sys
from pathlib import Path
from PIL import Image
import uharfbuzz as hb
import freetype

sys.stdout.reconfigure(encoding="utf-8")

# ── font discovery ─────────────────────────────────────────────────────────────
_FONT_CANDIDATES = [
    r"C:\Windows\Fonts\Nirmala.ttc",
    r"C:\Windows\Fonts\NirmalaB.ttf",
    r"C:\Windows\Fonts\Nirmala.ttf",
    r"C:\Windows\Fonts\Gautami.ttf",
    "/usr/share/fonts/truetype/lohit-telugu/Lohit-Telugu.ttf",
    "/System/Library/Fonts/Supplemental/Kohinoor Telugu.ttc",
]
_FONT_IDX = 0   # TTC face index: 0 = Regular


def _find_font() -> str:
    for p in _FONT_CANDIDATES:
        if Path(p).exists():
            return p
    raise FileNotFoundError(
        "No Telugu font found. Install Nirmala.ttc (Windows) or Lohit-Telugu (Linux)."
    )


# ── per-module caches (safe: each module has its own Face object) ─────────────
_hb_cache: dict[int, hb.Font] = {}
_ft_cache: freetype.Face | None = None


def _hb_font(size: int) -> hb.Font:
    if size not in _hb_cache:
        fp   = _find_font()
        blob = hb.Blob.from_file_path(fp)
        face = hb.Face(blob, index=_FONT_IDX)
        font = hb.Font(face)
        font.scale = (size * 64, size * 64)
        hb.ot_font_set_funcs(font)
        _hb_cache[size] = font
    return _hb_cache[size]


def _ft_face(size: int) -> freetype.Face:
    global _ft_cache
    if _ft_cache is None:
        _ft_cache = freetype.Face(_find_font(), index=_FONT_IDX)
    _ft_cache.set_pixel_sizes(0, size)
    return _ft_cache


# ── public: measurement ────────────────────────────────────────────────────────
def measure_word(text: str, font_size: int) -> int:
    """HarfBuzz-shaped pixel width of text (no image created)."""
    if not text.strip():
        return 0
    font = _hb_font(font_size)
    buf  = hb.Buffer()
    buf.add_str(text)
    buf.guess_segment_properties()
    hb.shape(font, buf)
    return sum(p.x_advance for p in buf.glyph_positions) >> 6


# ── public: per-word renderer ──────────────────────────────────────────────────
def render_word(
    text: str,
    font_size: int,
    fill:         tuple[int, int, int] = (255, 255, 255),
    stroke_color: tuple[int, int, int] = (0, 0, 0),
    stroke_w: int   = 2,
    scale:    float = 1.0,
) -> Image.Image:
    """
    Shape and render one Telugu word → transparent RGBA image.

    The image is sized to the word's shaped bounding box plus stroke padding.
    Caller composites it at the desired position (typically centred on the
    word's base-layout centre point so scale changes grow from the middle).

    scale is applied via PIL-LANCZOS resize after rendering — accurate enough
    for the 1.0-1.25 range used by the spring bounce animation.
    """
    if not text or not text.strip():
        return Image.new("RGBA", (1, 1), (0, 0, 0, 0))

    font_hb = _hb_font(font_size)
    buf     = hb.Buffer()
    buf.add_str(text)
    buf.guess_segment_properties()
    hb.shape(font_hb, buf)

    face_ft = _ft_face(font_size)
    pad     = stroke_w + 4

    total_adv = sum(p.x_advance for p in buf.glyph_positions) >> 6
    canvas_w  = total_adv + pad * 2 + 8
    canvas_h  = int(font_size * 1.6) + pad * 2
    baseline  = int(font_size * 1.15) + pad   # generous: covers ascenders + matras

    canvas = Image.new("RGBA", (max(canvas_w, 1), max(canvas_h, 1)), (0, 0, 0, 0))

    pen_x = pad
    for info, pos in zip(buf.glyph_infos, buf.glyph_positions):
        gid = info.codepoint
        xa  = pos.x_advance >> 6
        xo  = pos.x_offset  >> 6
        yo  = pos.y_offset  >> 6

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
            gy    = baseline - bmt - yo

            if stroke_w > 0:
                sk = Image.new("RGBA", (bm.width, bm.rows), stroke_color + (255,))
                for dx in range(-stroke_w, stroke_w + 1):
                    for dy in range(-stroke_w, stroke_w + 1):
                        if dx == 0 and dy == 0:
                            continue
                        _paste_safe(canvas, sk, gx + dx, gy + dy, alpha)

            fl = Image.new("RGBA", (bm.width, bm.rows), fill + (255,))
            _paste_safe(canvas, fl, gx, gy, alpha)

        pen_x += xa

    if abs(scale - 1.0) > 0.005:
        new_w = max(1, round(canvas.width  * scale))
        new_h = max(1, round(canvas.height * scale))
        canvas = canvas.resize((new_w, new_h), Image.LANCZOS)

    return canvas


# ── internal: bounds-safe paste ────────────────────────────────────────────────
def _paste_safe(
    dst:  Image.Image,
    src:  Image.Image,
    x:    int,
    y:    int,
    mask: Image.Image,
) -> None:
    """Paste src onto dst clipped to dst bounds (avoids out-of-bounds crashes)."""
    dw, dh = dst.size
    sw, sh = src.size
    sx0 = max(0, -x);      sy0 = max(0, -y)
    dx0 = max(0,  x);      dy0 = max(0,  y)
    sx1 = min(sw, dw - x); sy1 = min(sh, dh - y)
    if sx1 <= sx0 or sy1 <= sy0:
        return
    dst.paste(src.crop((sx0, sy0, sx1, sy1)),
              (dx0, dy0),
              mask.crop((sx0, sy0, sx1, sy1)))


# ── standalone conjunct test ───────────────────────────────────────────────────
if __name__ == "__main__":
    test_words = ["మొత్తం", "కొత్త", "చిన్న", "యొక్క", "రహస్యాన్ని"]
    font_size  = 56
    gap        = 24
    pad        = 16
    bg_col     = (30, 30, 30, 255)

    imgs = [
        render_word(w, font_size, fill=(255, 255, 255), stroke_w=2)
        for w in test_words
    ]

    total_w = sum(im.width for im in imgs) + gap * (len(imgs) - 1) + pad * 2
    max_h   = max(im.height for im in imgs) + pad * 2
    canvas  = Image.new("RGBA", (total_w, max_h), bg_col)

    x = pad
    for word, im in zip(test_words, imgs):
        y = (max_h - im.height) // 2
        canvas.paste(im, (x, y), im)
        x += im.width + gap

    out = Path("word_test.png")
    canvas.save(out)
    print(f"✅  Saved {out}  ({total_w}×{max_h})")
    print("   Eyeball conjuncts: మొత్తం  కొత్త  చిన్న  యొక్క  రహస్యాన్ని")
    print("   Each should show ONE fused ligature per conjunct, not split base glyphs.")

    # Also print shaped widths for sanity check
    print("\n   Shaped widths:")
    for w in test_words:
        print(f"     {w!r:20s}  {measure_word(w, font_size)}px")
