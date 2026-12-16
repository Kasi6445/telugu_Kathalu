#!/usr/bin/env python3
"""
compose_shorts.py v3 — Generate a 30-45s 9:16 YouTube Short from a Telugu Kathalu story JSON.

Pipeline:
  1. generate_hook_script()  — one Gemini call: start + hook lines + scene IDs
  2. synthesize_hook()       — Gemini TTS per-line (no Chirp fallback)
  3. _fit_9x16_blurfill()   — blur-fill background (no center-crop; 1024×1024 images)
  4. ffmpeg                  — CRF 19, preset medium, yuv420p, AAC 128k

No captions/subtitles on video frames — clean visual only.

Usage:
    python compose_shorts.py story.json
    python compose_shorts.py story.json --output my_short.mp4
    python compose_shorts.py story.json --scenes 2,4   # force these image scene IDs
"""

import os
import sys
import re
import json
import argparse
import tempfile
import subprocess
from pathlib import Path

sys.stdout.reconfigure(encoding="utf-8")

try:
    from PIL import Image, ImageDraw, ImageFont, ImageFilter, ImageEnhance
except ImportError:
    print("❌  Missing Pillow. Run: pip install Pillow")
    sys.exit(1)

import requests

# ── subtitle renderer — used only for CTA card and start-frame title ──────────
try:
    from subtitle_render import draw_text_wrapped_centered
    _SUBTITLE_OK = True
except ImportError as _e:
    _SUBTITLE_OK = False
    print(f"⚠️   subtitle_render import failed ({_e}) — title text on cards will be skipped.")

# ── config ────────────────────────────────────────────────────────────────────
R2_BASE_URL = "https://pub-558b12062e854257a35815cd84959ad0.r2.dev"
SHORT_W     = 1080
SHORT_H     = 1920
BRAND_GREEN = "#1a7a4a"
BRAND_GOLD  = "#f5c518"
BG_DARK     = "#0d1117"

CTA_LINE = "మొత్తం కథ వినడం కోసం telugukathalu.in ని విజిట్ చేయండి"

# voice calibration (chars/sec at natural narration pace) — mirrors lib/tts.py
_VOICE_CPS: dict[str, float] = {
    "Kore":       14.0,
    "Charon":     11.0,
    "Fenrir":     16.0,
    "Leda":       12.5,
    "Gacrux":     13.5,
    "Iapetus":    13.0,
    "Enceladus":  12.0,
}
_DEFAULT_CPS = 16.0


# ── font helpers ──────────────────────────────────────────────────────────────
_TELUGU_FONT_PATHS = [
    r"C:\Windows\Fonts\Nirmala.ttc",
    r"C:\Windows\Fonts\NirmalaB.ttf",
    r"C:\Windows\Fonts\Nirmala.ttf",
    r"C:\Windows\Fonts\Gautami.ttf",
    "/usr/share/fonts/truetype/lohit-telugu/Lohit-Telugu.ttf",
    "/System/Library/Fonts/Supplemental/Kohinoor Telugu.ttc",
]


def _font(size: int) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    for p in _TELUGU_FONT_PATHS:
        if Path(p).exists():
            try:
                return ImageFont.truetype(p, size)
            except Exception:
                continue
    return ImageFont.load_default()


# ── low-level helpers ─────────────────────────────────────────────────────────
def _run(cmd: list[str], desc: str = "") -> None:
    if desc:
        print(f"    {desc}")
    r = subprocess.run(cmd, capture_output=True, text=True)
    if r.returncode != 0:
        print(f"❌  ffmpeg error:\n{r.stderr[-2000:]}")
        raise RuntimeError(f"ffmpeg failed: {' '.join(cmd[:4])}")


def _download(url: str, dest: Path) -> Path:
    from lib.security import safe_media_url
    safe_media_url(url)
    limit = 20 * 1024 * 1024
    with requests.get(url, timeout=(10, 30), stream=True, allow_redirects=False) as response:
        if 300 <= response.status_code < 400:
            raise ValueError("Media redirects are not allowed")
        if response.status_code == 404:
            raise FileNotFoundError("Asset not found in R2")
        response.raise_for_status()
        safe_media_url(response.url)
        if int(response.headers.get("Content-Length", "0")) > limit:
            raise ValueError("Media asset exceeds 20 MiB limit")
        size = 0
        with dest.open("wb") as output:
            for chunk in response.iter_content(chunk_size=65536):
                size += len(chunk)
                if size > limit:
                    raise ValueError("Media asset exceeds 20 MiB limit")
                output.write(chunk)
    return dest


def _probe_duration(path: str | Path) -> float:
    result = subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries", "format=duration",
         "-of", "default=noprint_wrappers=1:nokey=1", str(path)],
        capture_output=True, text=True,
    )
    try:
        return float(result.stdout.strip())
    except ValueError:
        return 0.0


# ── image: blur-fill 9:16 ────────────────────────────────────────────────────
def _fit_9x16_blurfill(src: Path, dst: Path) -> Path:
    """
    Convert a square image (1024×1024) to 9:16 (1080×1920) without cropping.

    - Background: scale to fill height (1920px), crop width to 1080, Gaussian
      blur r=40, darken 0.65× — cinematic blurred letterbox.
    - Foreground: keep at native 1024×1024 (no upscale), paste centered.
    """
    img = Image.open(src).convert("RGB")
    native_w, native_h = img.size

    # Background layer: scale to cover full SHORT_H
    bg_scale = SHORT_H / native_h
    bg_w     = int(native_w * bg_scale)
    bg       = img.resize((bg_w, SHORT_H), Image.LANCZOS)
    # Center-crop to SHORT_W
    left = (bg_w - SHORT_W) // 2
    bg   = bg.crop((left, 0, left + SHORT_W, SHORT_H))
    bg   = bg.filter(ImageFilter.GaussianBlur(radius=40))
    bg   = ImageEnhance.Brightness(bg).enhance(0.65)

    # Foreground: use native size (don't upscale — spec §6)
    fg_w = min(native_w, SHORT_W)
    if fg_w < native_w:
        scale = fg_w / native_w
        fg = img.resize((fg_w, int(native_h * scale)), Image.LANCZOS)
    else:
        fg = img  # native fits; 1024 < 1080 so we keep 1024×1024

    fg_x = (SHORT_W - fg.width)  // 2
    fg_y = (SHORT_H - fg.height) // 2
    bg.paste(fg, (fg_x, fg_y))
    bg.save(dst, "JPEG", quality=92)
    return dst


# ── Start frame (blur-fill + title overlay) ──────────────────────────────────
def _create_start_frame(bg_path: Path, title: str, dst: Path) -> Path:
    """
    Blur-fill frame for the start clip, with the story title overlaid at the top.
    The start_line animated captions will still be added by word_caption at render time.
    """
    frame = Image.open(bg_path).convert("RGB")
    w, h  = frame.size
    cx    = w // 2

    if _SUBTITLE_OK:
        from PIL import ImageDraw as _ID
        # Semi-transparent dark band at the top for title legibility
        overlay = Image.new("RGBA", (w, h), (0, 0, 0, 0))
        _ID.Draw(overlay).rectangle([(0, 60), (w, 260)], fill=(0, 0, 0, 170))
        frame = Image.alpha_composite(frame.convert("RGBA"), overlay).convert("RGB")

        draw_text_wrapped_centered(
            frame, title,
            cx, 80, 66, w - 120,
            fill=(0xF5, 0xC5, 0x18),       # brand gold
            stroke_color=(0, 0, 0), stroke_w=2,
        )

    frame.save(dst, "JPEG", quality=92)
    return dst


# ── CTA card ──────────────────────────────────────────────────────────────────
def _create_cta_card(story: dict, out: Path) -> Path:
    """
    End-card: dark bg, branding, CTA text.

    All Telugu text goes through subtitle_render.draw_text_wrapped_centered()
    (HarfBuzz shaped) so conjuncts are correct.  No raw ImageDraw.text() for
    Telugu — that path has no OpenType shaping on this platform.
    """
    img  = Image.new("RGB", (SHORT_W, SHORT_H), BG_DARK)
    draw = ImageDraw.Draw(img)

    cx   = SHORT_W // 2
    max_w = SHORT_W - 120

    # Brand colour bars
    draw.rectangle([(0, 0),             (SHORT_W, 14)],      fill=BRAND_GREEN)
    draw.rectangle([(0, SHORT_H - 14),  (SHORT_W, SHORT_H)], fill=BRAND_GREEN)

    # Starting y: centers ~650px of content in 1892px usable area
    y = 635

    if _SUBTITLE_OK:
        # ── Title (HarfBuzz, gold) ────────────────────────────────────────────
        title  = story.get("title", "")
        gold   = (0xF5, 0xC5, 0x18)   # BRAND_GOLD
        y = draw_text_wrapped_centered(
            img, title, cx, y, 80, max_w,
            fill=gold, stroke_color=(0x90, 0x70, 0x00), stroke_w=1,
        )
        y += 30

        # ── Thin divider ──────────────────────────────────────────────────────
        draw.line([(120, y), (SHORT_W - 120, y)], fill="#444444", width=2)
        y += 50

        # ── "మొత్తం కథ వినండి!" (HarfBuzz, white) ────────────────────────────
        y = draw_text_wrapped_centered(
            img, "మొత్తం కథ వినండి!", cx, y, 68, max_w,
            fill=(255, 255, 255), stroke_color=(0, 0, 0), stroke_w=1,
        )
        y += 40

        # ── Down-arrow triangle (PIL polygon, no emoji) ───────────────────────
        tri = 55
        draw.polygon(
            [(cx - tri, y), (cx + tri, y), (cx, y + tri)],
            fill=gold,
        )
        y += tri + 60

        # ── Website URL (Latin — PIL is fine) ────────────────────────────────
        f_url = _font(60)
        draw.text((cx, y), "telugukathalu.in", font=f_url,
                  fill=BRAND_GREEN, anchor="mm")
        y += 80

        # ── Tagline (HarfBuzz, grey) ──────────────────────────────────────────
        draw_text_wrapped_centered(
            img, "రోజూ కొత్త కథలు", cx, y, 44, max_w,
            fill=(0xAA, 0xAA, 0xAA), stroke_color=(0, 0, 0), stroke_w=1,
        )

    else:
        # Fallback when subtitle_render is not available (no HarfBuzz)
        f_big  = _font(80)
        f_med  = _font(68)
        f_url  = _font(60)
        f_tag  = _font(44)
        for text, fnt, col in [
            (story.get("title", ""),    f_big, BRAND_GOLD),
            ("మొత్తం కథ వినండి!",      f_med, "white"),
        ]:
            draw.text((cx, y), text, font=fnt, fill=col, anchor="mm")
            y += 90
        tri = 55
        draw.polygon([(cx - tri, y), (cx + tri, y), (cx, y + tri)], fill=BRAND_GOLD)
        y += tri + 60
        draw.text((cx, y), "telugukathalu.in", font=f_url, fill=BRAND_GREEN, anchor="mm")
        y += 80
        draw.text((cx, y), "రోజూ కొత్త కథలు", font=f_tag, fill="#aaaaaa", anchor="mm")

    img.save(out, "JPEG", quality=90)
    return out


# ── ffmpeg clip builders ──────────────────────────────────────────────────────
def _make_silent_clip(frame_path: Path, duration: float, out_path: Path) -> Path:
    """Static image → silent video of exact duration."""
    _run([
        "ffmpeg", "-y",
        "-loop", "1", "-framerate", "25",
        "-i", str(frame_path),
        "-t", f"{duration:.4f}",
        "-c:v", "libx264", "-preset", "medium", "-crf", "19",
        "-pix_fmt", "yuv420p",
        "-an",
        "-movflags", "+faststart",
        str(out_path),
    ], f"Encoding silent clip → {out_path.name}")
    return out_path


def _make_cta_clip(cta_image: Path, cta_audio: Path, out_path: Path) -> Path:
    """CTA image + spoken CTA audio → mp4 clip."""
    _run([
        "ffmpeg", "-y",
        "-loop", "1", "-framerate", "25",
        "-i", str(cta_image),
        "-i", str(cta_audio),
        "-c:v", "libx264", "-preset", "medium", "-crf", "19",
        "-pix_fmt", "yuv420p",
        "-c:a", "aac", "-b:a", "128k",
        "-shortest",
        "-movflags", "+faststart",
        str(out_path),
    ], f"Encoding CTA clip → {out_path.name}")
    return out_path


# ── Gemini hook-script generation ─────────────────────────────────────────────
def generate_hook_script(story: dict) -> dict:
    """
    One Gemini call: write a 25-30s hook script (opening→tension→cliffhanger)
    and select 2-4 scene image IDs.

    Returns
    -------
    {
      "hook_lines": ["opening ...", "tension ...", "cliffhanger question"],
      "image_scene_ids": [2, 4, 5]
    }
    """
    from lib.config import make_client
    from google.genai import types

    scenes = story.get("scenes", [])
    valid_ids = [s["id"] for s in scenes]
    scene_summaries = "\n".join(
        f"Scene {s['id']}: {s['text'][:150].strip()}"
        for s in scenes
    )

    prompt = f"""You are writing a YouTube Shorts teaser for a Telugu children's story.
The teaser structure is: START → HOOK → (CTA is added separately, do not write it).

Story title : {story.get('title', '')}
Category    : {story.get('category', '')}
Moral (DO NOT REVEAL THIS): {story.get('moral', '')}

Full story scenes (for context only — do NOT copy scene text verbatim):
{scene_summaries}

Write the script in this EXACT structure:

── START (exactly 1 line) ──────────────────────────────────────────────────────
  A punchy, viewer-addressing attention-grabber. NOT story content.
  Speaks directly to the viewer to make them lean in.
  MUST NOT mention any plot, character, or setting from the story.
  Examples:
    "మీకు ఒక అద్భుతమైన కథ చెప్తాను!"
    "ఈ రోజు కథ మీరు మర్చిపోలేరు!"
    "చిన్నారులూ, ఒక రహస్యం వినండి..."
  ≤ 8 words. Warm, energetic, child-facing.

── HOOK (exactly 4 lines) ──────────────────────────────────────────────────────
  HOOK LINE 1 — CHARACTER INTRODUCTION:
    Introduce WHO this character is and their normal world — BEFORE any conflict.
    The audience must know and like the character BEFORE trouble arrives.
    DO NOT mention any conflict, problem, or unusual event here.
    Pattern: "ఒక [place]లో [character_name] అనే [brief warm description] ఉండేది/ఉండేవాడు."
    OR:      "[character_name] [what they love doing / their daily world]."
    This line must make the listener feel: "Oh, I know this person."

  HOOK LINE 2 — THE TURN:
    NOW the unexpected event or conflict arrives — "కానీ ఒక రోజు..."
    Something changes the character's normal world. Keep it to ONE clear event.

  HOOK LINE 3 — STAKES:
    Why does this matter? What will be lost if the character fails?
    Make the listener worried FOR the character they just met in line 1.

  HOOK LINE 4 — CLIFFHANGER (MUST be last):
    A suspenseful question that withholds the resolution entirely.
    Pattern: "చివరికి ఏం జరిగిందో తెలుసుకోవాలంటే..."
    NEVER reveal the moral or ending here.

STRICT RULES:
- start_line : EXACTLY 1 entry, ≤ 8 words, viewer-facing (no plot)
- hook_lines : EXACTLY 4 entries [character-intro, the-turn, stakes, cliffhanger]
- hook_lines[0] MUST introduce the character/world — NO conflict in this line
- hook_lines[3] MUST be the cliffhanger question
- Each hook_line: ≤ 10 words
- Total words across all 4 hook_lines: 55-70 words
- Do NOT copy scene text verbatim
- Do NOT mention telugukathalu.in

Also choose 2-4 scene IDs from {valid_ids} whose images best illustrate this narrative in order.

Respond ONLY with this JSON (no markdown, no explanation):
{{
  "start_line": "attention-grabber, viewer-facing, ≤8 words",
  "hook_lines": [
    "character intro — who they are, their normal world (≤10 words, NO conflict)",
    "the turn — unexpected event arrives (≤10 words)",
    "stakes — what will be lost (≤10 words)",
    "cliffhanger question — MUST be last (≤10 words)"
  ],
  "image_scene_ids": [2, 4]
}}"""

    client = make_client()
    resp   = client.models.generate_content(
        model="gemini-2.5-flash",
        contents=prompt,
        config=types.GenerateContentConfig(
            response_mime_type="application/json",
            temperature=0.75,
        ),
    )
    raw = resp.text.strip()
    raw = re.sub(r"^```json\s*|^```\s*|```\s*$", "", raw, flags=re.MULTILINE)
    result = json.loads(raw)

    # Validate image_scene_ids
    valid_set = set(valid_ids)
    ids = [int(i) for i in result.get("image_scene_ids", valid_ids[:3])
           if int(i) in valid_set]
    result["image_scene_ids"] = ids[:4] if ids else valid_ids[:3]

    hook_lines = result.get("hook_lines", [])
    if not hook_lines:
        raise ValueError("Gemini returned no hook_lines")

    if not result.get("start_line"):
        result["start_line"] = "ఈ రోజు కథ మీకు నచ్చేస్తుంది!"

    return result


# ── TTS synthesis ─────────────────────────────────────────────────────────────
def synthesize_hook(
    start_line: str,
    hook_lines: list[str],
    cta_line: str,
    voice_name: str,
    cache_dir: Path,
) -> tuple[Path, list[Path], Path, Path]:
    """
    Synthesise the start line + each hook line as separate MP3s (Gemini TTS only).
    Separate files give whisper per-line context → accurate word-sync.
    Concatenates start + hook lines into hook_narration.mp3 for video mux.

    Cache layout: hook_start.mp3, hook_line_0.mp3 … hook_line_N.mp3,
                  hook_narration.mp3, hook_cta.mp3
    Re-runs reuse cached files ($0.00).

    Returns (start_mp3, per_line_mp3s, hook_narration_mp3, cta_mp3).
    """
    from lib.tts import synthesize_scene

    n          = len(hook_lines)
    start_mp3  = cache_dir / "hook_start.mp3"
    line_paths = [cache_dir / f"hook_line_{i}.mp3" for i in range(n)]
    hook_mp3   = cache_dir / "hook_narration.mp3"
    cta_mp3    = cache_dir / "hook_cta.mp3"

    # ── start line ────────────────────────────────────────────────────────────
    if start_mp3.exists():
        print("    hook_start.mp3 — using cache")
    else:
        print("    Synthesizing start line …")
        synthesize_scene(
            start_line, voice_name, start_mp3,
            scene_num=1, total_scenes=n + 1,
            scene_context="YouTube Shorts opener — warm, energetic attention-grabber for children",
            gemini_only=True,
        )

    # ── per-line hook synthesis ────────────────────────────────────────────────
    for i, (line, path) in enumerate(zip(hook_lines, line_paths)):
        if path.exists():
            print(f"    hook_line_{i}.mp3 — using cache")
        else:
            print(f"    Synthesizing hook line {i+1}/{n} …")
            synthesize_scene(
                line, voice_name, path,
                scene_num=i + 2, total_scenes=n + 1,
                scene_context="YouTube Shorts teaser narration — one punchy hook line",
                gemini_only=True,
            )

    # ── concat start + hook lines → hook_narration.mp3 ────────────────────────
    all_parts   = [start_mp3] + line_paths
    need_concat = (
        not hook_mp3.exists()
        or any(p.stat().st_mtime > hook_mp3.stat().st_mtime for p in all_parts)
    )
    if need_concat:
        concat_txt = cache_dir / "_hook_concat.txt"
        concat_txt.write_text(
            "\n".join(f"file '{p.name}'" for p in all_parts),
            encoding="utf-8",
        )
        _run([
            "ffmpeg", "-y",
            "-f", "concat", "-safe", "0",
            "-i", str(concat_txt),
            "-c", "copy",
            str(hook_mp3),
        ], "Concatenating start + hook audio")
    else:
        print("    hook_narration.mp3 — using cache")

    # ── CTA (announcement prompt — avoids repetition from storytelling prompt) ──
    if cta_mp3.exists():
        print("    hook_cta.mp3       — using cache")
    else:
        print("    Synthesizing CTA narration …")
        synthesize_scene(
            cta_line, voice_name, cta_mp3,
            scene_num=1, total_scenes=1,
            gemini_only=True,
            prompt_style="announcement",
        )

    return start_mp3, line_paths, hook_mp3, cta_mp3


# ── main composer ─────────────────────────────────────────────────────────────
def compose_short(
    story_json_path: str,
    output_path: str | None = None,
    forced_scene_ids: list[int] | None = None,
) -> str:
    """
    Compose a 9:16 YouTube Short.

    Parameters
    ----------
    story_json_path : path to story .json (schema v2, may be a draft without slug)
    output_path     : .mp4 destination (default: next to JSON as <slug>_short.mp4)
    forced_scene_ids: skip Gemini and use these scene image IDs

    Returns
    -------
    str — path to the output .mp4
    """
    story_json_path = Path(story_json_path)
    story    = json.loads(story_json_path.read_text(encoding="utf-8"))
    slug     = story.get("slug") or story["id"]
    story_id = story["id"]
    scenes   = story["scenes"]
    voice    = story.get("voice", "te-IN-Chirp3-HD-Leda")
    id_to_scene = {s["id"]: s for s in scenes}

    if output_path is None:
        output_path = str(story_json_path.parent / f"{slug}_short.mp4")

    print(f"\n🎬  Composing Short: {story.get('title', slug)}")
    print(f"    Story ID : {story_id}")
    print(f"    Voice    : {voice}")
    print(f"    Scenes   : {len(scenes)} total")

    cache_dir = story_json_path.parent

    # ── 1. Hook script ────────────────────────────────────────────────────────
    if forced_scene_ids is not None:
        image_scene_ids = [s for s in forced_scene_ids if s in id_to_scene]
        hook_lines  = [id_to_scene[s]["text"][:100].strip() for s in image_scene_ids]
        start_line  = "ఈ రోజు కథ మీకు నచ్చేస్తుంది!"
        print(f"\n    Forced scene IDs: {image_scene_ids}")
        print(f"    Start line: {start_line}")
    else:
        print("\n🤖  Generating hook script …")
        script          = generate_hook_script(story)
        start_line      = script["start_line"]
        hook_lines      = script["hook_lines"]
        image_scene_ids = script["image_scene_ids"]
        print(f"    Start    : {start_line}")
        print(f"    Images   : {image_scene_ids}")
        print(f"    Hook lines ({len(hook_lines)}):")
        for i, line in enumerate(hook_lines):
            print(f"      [{i+1}] {line}")

    # ── 2. Synthesize TTS (Gemini only, per-line) ─────────────────────────────
    print("\n🎙️  Synthesizing hook audio (Gemini TTS, per-line) …")
    start_mp3, line_mp3s, hook_mp3, cta_mp3 = synthesize_hook(
        start_line, hook_lines, CTA_LINE, voice, cache_dir
    )

    # Actual durations from ffprobe — no char-count guessing
    start_dur      = _probe_duration(start_mp3)
    clip_durations = [_probe_duration(p) for p in line_mp3s]
    hook_dur  = start_dur + sum(clip_durations)
    cta_dur   = _probe_duration(cta_mp3)
    total_est = hook_dur + cta_dur
    print(f"    Start: {start_dur:.1f}s  Hook lines: {[f'{d:.1f}s' for d in clip_durations]}")
    print(f"    Hook total: {hook_dur:.1f}s  CTA: {cta_dur:.1f}s  Total≈: {total_est:.1f}s")
    if total_est > 60:
        print("    ⚠️  Estimated total > 60s — result may not qualify as a Short")

    n_lines  = len(hook_lines)
    n_images = len(image_scene_ids)

    with tempfile.TemporaryDirectory() as _tmp:
        tmpdir = Path(_tmp)

        # ── 3. Download images ─────────────────────────────────────────────────
        print("\n📥  Downloading images …")
        img_paths: dict[int, Path] = {}
        for sid in image_scene_ids:
            url  = f"{R2_BASE_URL}/stories/{story_id}/images/scene{sid}.jpg"
            dest = tmpdir / f"raw_{sid}.jpg"
            _download(url, dest)
            img_paths[sid] = dest
            print(f"    scene{sid}.jpg ✓")

        # ── 4. Build clips: start + hook lines (blur-fill only, no captions) ────
        print("\n🖼️  Building story frames …")
        silent_clips: list[Path] = []

        # ── 4a. START clip (blur-fill + title overlay, no caption) ───────────
        first_sid = image_scene_ids[0]
        bf_start  = tmpdir / "bf_start.jpg"
        _fit_9x16_blurfill(img_paths[first_sid], bf_start)
        start_bg  = tmpdir / "start_bg.jpg"
        _create_start_frame(bf_start, story.get("title", ""), start_bg)
        start_clip = tmpdir / "clip_start.mp4"
        _make_silent_clip(start_bg, start_dur, start_clip)
        silent_clips.append(start_clip)
        print(f"    Start: {start_dur:.1f}s — {start_line}")

        # ── 4b. HOOK line clips (blur-fill only) ──────────────────────────────
        for i, (line, dur) in enumerate(zip(hook_lines, clip_durations)):
            sid      = image_scene_ids[i % n_images]
            bf_path  = tmpdir / f"bf_{i}.jpg"
            _fit_9x16_blurfill(img_paths[sid], bf_path)
            clip_path = tmpdir / f"clip_{i}.mp4"
            _make_silent_clip(bf_path, dur, clip_path)
            silent_clips.append(clip_path)
            print(f"    Line {i+1}/{n_lines}: {dur:.1f}s — {line[:45]}…" if len(line) > 45 else f"    Line {i+1}/{n_lines}: {dur:.1f}s — {line}")

        # ── 5. Concat silent clips → hook video ───────────────────────────────
        concat_txt = tmpdir / "hook_concat.txt"
        concat_txt.write_text(
            "\n".join(f"file '{p}'" for p in silent_clips), encoding="utf-8"
        )
        hook_video_silent = tmpdir / "hook_video_silent.mp4"
        _run([
            "ffmpeg", "-y",
            "-f", "concat", "-safe", "0",
            "-i", str(concat_txt),
            "-c", "copy",
            str(hook_video_silent),
        ], "Concatenating silent story clips")

        # Mux with hook audio
        hook_video = tmpdir / "hook_video.mp4"
        _run([
            "ffmpeg", "-y",
            "-i", str(hook_video_silent),
            "-i", str(hook_mp3),
            "-c:v", "copy",
            "-c:a", "aac", "-b:a", "128k",
            "-shortest",
            str(hook_video),
        ], "Adding hook narration audio")

        # ── 6. CTA card + CTA clip ─────────────────────────────────────────────
        print("\n🎨  Building CTA card …")
        cta_img  = tmpdir / "cta.jpg"
        cta_clip = tmpdir / "cta.mp4"
        _create_cta_card(story, cta_img)
        _make_cta_clip(cta_img, cta_mp3, cta_clip)

        # ── 7. Final concat: hook_video + cta_clip ────────────────────────────
        print("\n🔗  Combining hook + CTA …")
        final_txt = tmpdir / "final.txt"
        final_txt.write_text(
            f"file '{hook_video}'\nfile '{cta_clip}'", encoding="utf-8"
        )
        _run([
            "ffmpeg", "-y",
            "-f", "concat", "-safe", "0",
            "-i", str(final_txt),
            "-c:v", "libx264", "-preset", "medium", "-crf", "19",
            "-pix_fmt", "yuv420p",
            "-c:a", "aac", "-b:a", "128k",
            "-movflags", "+faststart",
            output_path,
        ], f"Writing final Short → {Path(output_path).name}")

    # ── duration check ────────────────────────────────────────────────────────
    dur = _probe_duration(output_path)
    print(f"\n✅  Short saved: {output_path}")
    print(f"    Duration : {dur:.1f}s", end="")
    if dur > 60:
        print("  ⚠️  Over 60s — aim for 30-45s")
    elif dur < 15:
        print("  ⚠️  Under 15s — may be too short")
    else:
        print("  ✓ qualifies as a YouTube Short")

    return output_path


# ── frame extractor for visual QA ────────────────────────────────────────────
def extract_qa_frames(video_path: str, out_dir: Path | None = None) -> list[Path]:
    """Extract hook / mid / CTA frames for visual review."""
    dur   = _probe_duration(video_path)
    times = [2.0, dur * 0.45, dur - 3.0]
    labels = ["hook", "mid", "cta"]

    out_dir = out_dir or Path(video_path).parent
    frames: list[Path] = []
    for t, label in zip(times, labels):
        if t < 0:
            t = 0.5
        fp = out_dir / f"qa_{label}.jpg"
        _run([
            "ffmpeg", "-y", "-ss", f"{t:.2f}",
            "-i", video_path,
            "-vframes", "1", "-q:v", "2", str(fp),
        ])
        frames.append(fp)
        print(f"    QA frame: {fp.name}  (t={t:.1f}s)")
    return frames


# ── CLI ───────────────────────────────────────────────────────────────────────
def main() -> None:
    parser = argparse.ArgumentParser(
        description="Generate a 30-45s 9:16 YouTube Short from a Telugu Kathalu story JSON",
    )
    parser.add_argument("story_json", help="Path to story .json file")
    parser.add_argument("--output",  default=None, help="Output .mp4 path")
    parser.add_argument(
        "--scenes", default=None,
        help="Comma-separated scene IDs for images (skips Gemini hook script), e.g. 2,4",
    )
    parser.add_argument(
        "--qa", action="store_true",
        help="Extract 3 QA frames (hook/mid/CTA) after encoding",
    )
    args = parser.parse_args()

    forced = None
    if args.scenes:
        forced = [int(s.strip()) for s in args.scenes.split(",")]

    out = compose_short(args.story_json, args.output, forced)

    if args.qa:
        print("\n📸  Extracting QA frames …")
        frames = extract_qa_frames(out)
        for f in frames:
            print(f"    {f}")

    print(f"\n📋  Next step: python upload_youtube.py {out} {args.story_json}")


if __name__ == "__main__":
    main()
