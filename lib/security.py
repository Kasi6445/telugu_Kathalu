"""Offline validation shared by publishing and static rendering."""
import hashlib
import json
import math
import re
from pathlib import Path
from urllib.parse import urlsplit

MEDIA_HOSTS = {"www.telugukathalu.in", "telugukathalu.in", "pub-558b12062e854257a35815cd84959ad0.r2.dev"}
SCORE_FIELDS = ("telugu_grammar", "emotional_depth", "moral_clarity", "narrative_flow")

def valid_slug(value):
    if not isinstance(value, str) or not re.fullmatch(r"[a-z0-9-]{1,180}", value):
        raise ValueError("Invalid story slug")
    return value

def timestamp_path(base, timestamp):
    if not isinstance(timestamp, str) or not re.fullmatch(r"\d{8}_\d{6}", timestamp):
        raise ValueError("Expected timestamp YYYYMMDD_HHMMSS")
    base = Path(base)
    if base.is_symlink() or (hasattr(base, "is_junction") and base.is_junction()):
        raise ValueError("Linked base directories are not allowed")
    base = base.resolve()
    target = base / timestamp
    if target.is_symlink() or (hasattr(target, "is_junction") and target.is_junction()):
        raise ValueError("Linked story directories are not allowed")
    if target.resolve().parent != base:
        raise ValueError("Story directory escapes its base")
    return target

def reject_links(path):
    path = Path(path)
    for item in [path, *path.rglob("*")]:
        if item.is_symlink() or (hasattr(item, "is_junction") and item.is_junction()):
            raise ValueError("Linked files or directories are not allowed")

def safe_media_url(value):
    if not isinstance(value, str) or not value or any(c in value for c in '\\<>"\'\r\n'):
        raise ValueError("Invalid media URL")
    parsed = urlsplit(value)
    if parsed.scheme or parsed.netloc:
        if parsed.scheme != "https" or parsed.hostname not in MEDIA_HOSTS or parsed.username or parsed.password or parsed.port not in (None, 443):
            raise ValueError("Unapproved media origin")
    elif value.startswith("//") or any(part == ".." for part in parsed.path.split("/")):
        raise ValueError("Invalid relative media path")
    return value

def validate_content(story):
    if not isinstance(story, dict):
        raise ValueError("Story must be an object")
    for key in ("title", "moral"):
        if not isinstance(story.get(key), str) or not story[key].strip():
            raise ValueError(f"Missing story {key}")
    scenes = story.get("scenes")
    if not isinstance(scenes, list) or not 1 <= len(scenes) <= 100:
        raise ValueError("Story must have 1-100 scenes")
    ids = set()
    for scene in scenes:
        if not isinstance(scene, dict) or type(scene.get("id")) is not int or not 1 <= scene["id"] <= 100 or scene["id"] in ids:
            raise ValueError("Invalid or duplicate scene ID")
        ids.add(scene["id"])
        if not isinstance(scene.get("text"), str) or not scene["text"].strip():
            raise ValueError("Missing scene text")
    if story.get("thumbnail"):
        safe_media_url(story["thumbnail"])
    if story.get("slug"):
        valid_slug(story["slug"])

def validate_scores(result):
    if not isinstance(result, dict) or result.get("content_safety") != "ok":
        raise ValueError("Explicit content safety approval required")
    values = [result.get(key) for key in SCORE_FIELDS]
    if any(type(value) not in (int, float) or not math.isfinite(value) or not 1 <= value <= 10 for value in values):
        raise ValueError("Invalid validation scores")
    if sum(values) / len(values) < 7:
        raise ValueError("Story validation score below threshold")

def content_digest(story):
    content = {key: value for key, value in story.items() if key != "_validation"}
    return hashlib.sha256(json.dumps(content, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()).hexdigest()

def record_validation(story, scores):
    validate_content(story)
    validate_scores(scores)
    if scores.get("passed") is not True:
        raise ValueError("Passing validation required")
    story["_validation"] = {**{key: scores[key] for key in SCORE_FIELDS}, "content_safety": "ok", "passed": True, "content_sha256": content_digest(story)}

def require_validation(story):
    validate_content(story)
    result = story.get("_validation", {})
    validate_scores(result)
    if result.get("passed") is not True or result.get("content_sha256") != content_digest(story):
        raise ValueError("Draft is unvalidated or changed after validation; run scripts/validate_draft.py")
