#!/usr/bin/env python3
"""
word_caption.py — Word-by-word animated Telugu caption system.

Public API used by compose_shorts.py:
    get_word_timings(mp3, hook_lines, line_starts, line_durs) → list[list[WordTiming]]
    make_animated_caption_clip(bg_path, timings, duration, tmpdir, idx, run_fn) → Path

Internal pipeline:
    1. faster-whisper → per-word (text, start, end) in absolute hook-audio seconds
    2. Per-line alignment: whisper words mapped onto original script words
       Fallback: pixel-width-proportional distribution
    3. spring_scale(elapsed) → float ease-out-back bounce curve
    4. render_caption_frame(base_img, timings, t) → PIL Image
       Active word: brand-gold, bounced scale.  Resting: dimmed white.
    5. make_animated_caption_clip: unique-frame cache → concat demuxer → ffmpeg
"""

from __future__ import annotations

import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path

from PIL import Image, ImageDraw

from shape_telugu import measure_word, render_word

sys.stdout.reconfigure(encoding="utf-8")

# ── constants ──────────────────────────────────────────────────────────────────
FONT_SIZE    = 52
ACTIVE_COLOR = (0xFF, 0xD2, 0x3F)   # brand gold  #FFD23F
REST_ALPHA   = 140                    # ~55 % opacity for dimmed resting words
SPACE_PX     = 20                    # inter-word gap (pixels at base font size)
MAX_W_FRAC   = 0.88                  # wrap threshold as fraction of frame width
STRIP_BOTTOM = 90                    # gap between caption block bottom and frame bottom
FPS          = 25


# ── data types ─────────────────────────────────────────────────────────────────
@dataclass
class WordTiming:
    text:  str
    start: float   # seconds, LINE-LOCAL (0 = first frame of this line's clip)
    end:   float


@dataclass
class _WordLayout:
    idx:  int    # index into WordTiming list for this line
    text: str
    cx:   int    # base-layout centre-x (pixels)
    cy:   int    # centre-y (pixels)


# ── Step 1 – faster-whisper transcription ─────────────────────────────────────
_whisper_model = None   # lazy-loaded singleton


def _get_whisper() -> "WhisperModel":
    global _whisper_model
    if _whisper_model is None:
        from faster_whisper import WhisperModel
        _whisper_model = WhisperModel("base", device="cpu", compute_type="int8")
    return _whisper_model


def get_word_timings(
    per_line_mp3s:  list[Path],
    hook_lines:     list[str],
    per_line_durs:  list[float],
    font_size: int = FONT_SIZE,
) -> list[list[WordTiming]]:
    """
    Return per-line word timings (line-local seconds, 0 = start of that line).

    Each line's audio is transcribed independently so there is no line-boundary
    estimation — timestamps are inherently accurate to the synthesised audio.

    Falls back to pixel-width distribution when whisper produces too few tokens.
    """
    result: list[list[WordTiming]] = []

    for i, (mp3, line, dur) in enumerate(zip(per_line_mp3s, hook_lines, per_line_durs)):
        orig_words    = line.split()
        whisper_words = _transcribe_line(mp3)

        if len(whisper_words) >= max(1, len(orig_words) // 2):
            timings = _align_to_words(orig_words, whisper_words, dur, font_size)
            print(f"    Line {i+1}: whisper ({len(whisper_words)} tokens → {len(timings)} words)")
        else:
            timings = _distribute_by_width(orig_words, 0.0, dur, font_size)
            print(f"    Line {i+1}: width fallback ({len(timings)} words, {dur:.2f}s)")

        for wt in timings:
            print(f"      {wt.start:.2f}-{wt.end:.2f}  {wt.text}")

        result.append(timings)

    return result


def _transcribe_line(mp3_path: Path) -> list[WordTiming]:
    """Transcribe one line's MP3; return word timestamps (start=0 relative to file)."""
    model    = _get_whisper()
    segments, _ = model.transcribe(
        str(mp3_path),
        language="te",
        word_timestamps=True,
        beam_size=5,
    )
    out: list[WordTiming] = []
    for seg in segments:
        if seg.words:
            for w in seg.words:
                t = w.word.strip()
                if t:
                    out.append(WordTiming(text=t, start=float(w.start), end=float(w.end)))
    return out


def _align_to_words(
    orig_words:    list[str],
    whisper_words: list[WordTiming],
    dur:           float,
    font_size:     int,
) -> list[WordTiming]:
    """
    Map whisper timestamps (already line-local) onto the original script words.

    If counts match: zip directly (best case).
    Otherwise: use whisper's overall time span, distribute by pixel width inside it.
    """
    if len(whisper_words) == len(orig_words):
        return [
            WordTiming(text=ow, start=ww.start, end=ww.end)
            for ow, ww in zip(orig_words, whisper_words)
        ]
    # Counts differ — keep whisper's time span, distribute widths inside it
    span_start = max(0.0, whisper_words[0].start)
    span_end   = min(dur, whisper_words[-1].end)
    return _distribute_by_width(orig_words, span_start, span_end, font_size)


def _distribute_by_width(
    words:    list[str],
    start_t:  float,
    end_t:    float,
    font_size: int,
) -> list[WordTiming]:
    """Fallback: apportion line duration across words proportional to shaped width."""
    widths = [max(measure_word(w, font_size), 1) for w in words]
    total  = sum(widths)
    dur    = end_t - start_t
    t      = start_t
    result = []
    for word, w in zip(words, widths):
        word_dur = dur * w / total
        result.append(WordTiming(text=word, start=t, end=t + word_dur))
        t += word_dur
    return result


# ── Step 2 – spring bounce curve ──────────────────────────────────────────────
def spring_scale(
    elapsed:   float,
    overshoot: float = 1.20,
    settle:    float = 0.22,
) -> float:
    """
    Ease-out-back: jumps to `overshoot` at elapsed=0, settles to 1.0 by `settle`.
    Uses a cubic ease-out so the bounce decelerates naturally (no oscillation).
    """
    if elapsed <= 0:
        return overshoot
    if elapsed >= settle:
        return 1.0
    t = elapsed / settle          # 0 → 1
    ease = 1.0 - (1.0 - t) ** 3  # cubic ease-out
    return overshoot + (1.0 - overshoot) * ease


# ── Step 3 – layout precomputation ────────────────────────────────────────────
def _layout(
    word_timings: list[WordTiming],
    font_size:    int,
    frame_w:      int,
    frame_h:      int,
) -> tuple[list[_WordLayout], int, int]:
    """
    Precompute base-layout word centres (constant across all frames of a line).

    Returns (layouts, strip_top_y, block_height).
    """
    words  = [wt.text for wt in word_timings]
    max_px = int(frame_w * MAX_W_FRAC)

    # Wrap into lines
    line_h   = int(font_size * 1.48)
    lines:   list[list[str]] = []
    current: list[str]       = []
    cur_w = 0
    for word in words:
        w = measure_word(word, font_size) + SPACE_PX
        if current and cur_w + w > max_px:
            lines.append(current)
            current = [word]
            cur_w   = w
        else:
            current.append(word)
            cur_w  += w
    if current:
        lines.append(current)

    block_h = len(lines) * line_h + 24
    strip_y = frame_h - block_h - STRIP_BOTTOM

    layouts: list[_WordLayout] = []
    word_idx = 0
    for li, line_words in enumerate(lines):
        base_widths  = [measure_word(w, font_size) for w in line_words]
        total_base_w = sum(base_widths) + SPACE_PX * (len(line_words) - 1)
        x_start      = (frame_w - total_base_w) // 2
        cy           = strip_y + li * line_h + 12 + line_h // 2

        pen_x = x_start
        for wi, (word, bw) in enumerate(zip(line_words, base_widths)):
            layouts.append(_WordLayout(
                idx  = word_idx + wi,
                text = word,
                cx   = pen_x + bw // 2,
                cy   = cy,
            ))
            pen_x += bw + SPACE_PX
        word_idx += len(line_words)

    return layouts, strip_y, block_h


# ── Step 3 – per-frame compositor ─────────────────────────────────────────────
def render_caption_frame(
    base_frame:   Image.Image,
    word_timings: list[WordTiming],
    t:            float,
    font_size:    int = FONT_SIZE,
    _layout_cache: dict | None = None,
) -> Image.Image:
    """
    Composite animated word captions onto base_frame at line-local time t.

    Active word : brand gold, spring-bounced scale (1.0-1.2).
    Resting words: dimmed white (~55% opacity), scale 1.0.

    _layout_cache: pass a dict to reuse precomputed layout across many frames
    (avoids re-measuring every render call).

    Returns a new RGB image.
    """
    if not word_timings:
        return base_frame

    frame_w, frame_h = base_frame.size

    # Layout (cached across frames for the same line)
    cache_key = id(word_timings)
    if _layout_cache is not None and cache_key in _layout_cache:
        layouts, strip_y, block_h = _layout_cache[cache_key]
    else:
        layouts, strip_y, block_h = _layout(word_timings, font_size, frame_w, frame_h)
        if _layout_cache is not None:
            _layout_cache[cache_key] = (layouts, strip_y, block_h)

    active_idx = _find_active(word_timings, t)

    # Dark semi-transparent background strip
    overlay = Image.new("RGBA", (frame_w, frame_h), (0, 0, 0, 0))
    ImageDraw.Draw(overlay).rectangle(
        [(0, strip_y - 14), (frame_w, strip_y + block_h + 14)],
        fill=(0, 0, 0, 190),
    )
    result = Image.alpha_composite(base_frame.convert("RGBA"), overlay).convert("RGB")

    for wl in layouts:
        is_active = (wl.idx == active_idx)

        if is_active:
            elapsed = t - word_timings[wl.idx].start
            sc      = spring_scale(elapsed)
            fill    = ACTIVE_COLOR
            a_val   = 255
        else:
            sc    = 1.0
            fill  = (255, 255, 255)
            a_val = REST_ALPHA

        word_img = render_word(wl.text, font_size, fill=fill, stroke_w=2, scale=sc)

        # Centre the (possibly scaled) image on the base-layout centre point
        wx = wl.cx - word_img.width  // 2
        wy = wl.cy - word_img.height // 2

        # Apply per-word opacity for resting words
        if a_val < 255:
            r, g, b, a = word_img.split()
            a = a.point(lambda p: int(p * a_val / 255))
            word_img = Image.merge("RGBA", (r, g, b, a))

        result.paste(word_img, (wx, wy), word_img)

    return result


def _find_active(word_timings: list[WordTiming], t: float) -> int:
    """Index of word active at time t, or -1 if no word is currently active."""
    for i, wt in enumerate(word_timings):
        if wt.start <= t < wt.end:
            return i
    return -1


# ── Step 4/5 – animated clip builder ─────────────────────────────────────────
def make_animated_caption_clip(
    bg_path:      Path,
    word_timings: list[WordTiming],
    duration:     float,
    tmpdir:       Path,
    idx:          int,
    run_fn,                    # compose_shorts._run(cmd, desc)
    font_size:    int = FONT_SIZE,
) -> Path:
    """
    Generate an animated-caption video clip for one hook line.

    Strategy (STEP 5 perf):
      - Unique frame cache keyed by (active_word_idx, bounce_phase_bucket).
        Spring settles in ~0.22s = 5-6 frames at 25fps.  Most frames hit cache.
      - Unique frames written as JPEG (~400 KB each, typically <80 unique frames
        for a full 40s hook).
      - ffmpeg concat demuxer with per-entry duration (no temp-dir bloat from
        writing 1000 identical copies).
    """
    dt       = 1.0 / FPS
    n_frames = max(1, round(duration * FPS))

    frames_dir = tmpdir / f"cap_{idx}"
    frames_dir.mkdir(exist_ok=True)

    bg_img         = Image.open(bg_path).convert("RGB")
    layout_cache: dict = {}
    render_cache: dict[tuple, Image.Image] = {}   # cache_key → rendered PIL image
    file_cache:   dict[tuple, Path]        = {}   # cache_key → saved JPEG path
    file_counter  = [0]

    def _cache_key(fi: int) -> tuple:
        t          = fi * dt
        active_idx = _find_active(word_timings, t)
        if active_idx >= 0:
            elapsed = t - word_timings[active_idx].start
            # Bucket spring phase at 20 ms resolution; cap when settled
            bucket = min(int(elapsed / 0.020), 14)
        else:
            bucket = 99   # "no active word" — all resting
        return (active_idx, bucket)

    concat_lines: list[str] = []

    for fi in range(n_frames):
        t   = fi * dt
        key = _cache_key(fi)

        if key not in file_cache:
            if key not in render_cache:
                render_cache[key] = render_caption_frame(
                    bg_img, word_timings, t, font_size, _layout_cache=layout_cache
                )
            fp = frames_dir / f"u{file_counter[0]:04d}.jpg"
            file_counter[0] += 1
            render_cache[key].save(fp, "JPEG", quality=91)
            file_cache[key] = fp

        # Use forward slashes for ffmpeg on all platforms
        fp_str = str(file_cache[key]).replace("\\", "/")
        concat_lines.append(f"file '{fp_str}'")
        concat_lines.append(f"duration {dt:.6f}")

    concat_txt = frames_dir / "frames.txt"
    concat_txt.write_text("\n".join(concat_lines), encoding="utf-8")

    n_unique = file_counter[0]
    print(f"    Line {idx}: {n_frames} frames, {n_unique} unique renders")

    clip_path = tmpdir / f"clip_{idx}.mp4"
    run_fn([
        "ffmpeg", "-y",
        "-f", "concat", "-safe", "0",
        "-i", str(concat_txt).replace("\\", "/"),
        "-vf", f"fps={FPS}",
        "-c:v", "libx264", "-preset", "medium", "-crf", "19",
        "-pix_fmt", "yuv420p",
        "-an",
        str(clip_path),
    ], f"Encoding animated caption clip {idx+1}")

    return clip_path
