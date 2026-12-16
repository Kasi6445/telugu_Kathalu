#!/usr/bin/env python3
"""
upload_youtube.py — Upload Telugu Kathalu Shorts to YouTube

Usage:
    python upload_youtube.py <video.mp4> <story.json>
    python upload_youtube.py <video.mp4> <story.json> --privacy unlisted
    python upload_youtube.py <video.mp4> <story.json> --privacy public

First run opens a browser for YouTube OAuth authorisation.
All subsequent runs auto-refresh the token from youtube_token.json.
"""

import os
import sys
import json
import argparse
from pathlib import Path
from datetime import datetime, timezone

# ── dependency check ─────────────────────────────────────────────────────────
try:
    from google.oauth2.credentials import Credentials
    from google_auth_oauthlib.flow import InstalledAppFlow
    from google.auth.transport.requests import Request
    from googleapiclient.discovery import build
    from googleapiclient.http import MediaFileUpload
    from googleapiclient.errors import HttpError
except ImportError:
    print("❌  Missing dependencies.  Run:")
    print("    pip install google-auth google-auth-oauthlib google-auth-httplib2 google-api-python-client")
    sys.exit(1)

# ── paths & constants ─────────────────────────────────────────────────────────
_HERE           = Path(__file__).parent
CLIENT_SECRETS  = Path(os.environ.get("YOUTUBE_CLIENT_SECRETS", str(_HERE / "client_secrets.json")))
TOKEN_FILE      = Path(os.environ.get("YOUTUBE_TOKEN_FILE", str(Path(os.environ.get("LOCALAPPDATA", str(Path.home() / ".local/share"))) / "TeluguKathalu" / "youtube_token.json")))
UPLOAD_LOG      = _HERE / "youtube_uploads.json"

SCOPES          = ["https://www.googleapis.com/auth/youtube.upload"]
WEBSITE_BASE    = "https://telugukathalu.in"

# YouTube category IDs
CAT_EDUCATION   = "27"   # best for kids / story content

# Category-specific Telugu + English tags
CATEGORY_TAGS: dict[str, list[str]] = {
    "neethi_kathalu": ["నీతికథలు", "NeethaKathalu", "MoralStories", "TeluguMoralStories"],
    "panchatantram":  ["పంచతంత్రం", "Panchatantra", "PanchatantraStories"],
    "tenali_rama":    ["తెనాలిరామకృష్ణ", "TenaliRama", "TenaliRamakrishna", "TenaliRamaStories"],
    "ramayanam":      ["రామాయణం", "Ramayanam", "TeluguRamayanam"],
    "bhagavatam":     ["భాగవతం", "Bhagavatam", "TeluguBhagavatam"],
    "samethalu":      ["సామెతలు", "TeluguProverbs", "TeluguSamethalu"],
    "janapadam":      ["జానపదం", "Janapadam", "TeluguFolkStories"],
}

COMMON_TAGS: list[str] = [
    "తెలుగుకథలు", "TeluguKathalu", "TeluguStories", "TeluguKidsStories",
    "పిల్లలకథలు", "TeluguChildren", "AndhraStories", "Shorts", "TeluguShorts",
    "తెలుగు", "Telugu", "KidsStories", "బాలలకథలు",
]


# ── auth ──────────────────────────────────────────────────────────────────────
def get_youtube_client():
    """Return an authenticated YouTube API client.

    First run: opens the browser for OAuth consent.
    After that: silently refreshes the saved token.
    """
    creds: Credentials | None = None

    if TOKEN_FILE.exists():
        creds = Credentials.from_authorized_user_file(str(TOKEN_FILE), SCOPES)

    if not creds or not creds.valid:
        if creds and creds.expired and creds.refresh_token:
            print("🔄  Refreshing YouTube token …")
            creds.refresh(Request())
        else:
            if not CLIENT_SECRETS.exists():
                print(f"\n❌  client_secrets.json not found at: {CLIENT_SECRETS}")
                print("\nSetup steps:")
                print("  1. Go to console.cloud.google.com → APIs & Services → Credentials")
                print("  2. Click 'Create Credentials' → OAuth client ID → Desktop app")
                print("  3. Download JSON → rename to client_secrets.json")
                print(f"  4. Place it next to this script: {_HERE}")
                print("\n  Also make sure YouTube Data API v3 is enabled:")
                print("  console.cloud.google.com → APIs & Services → Library → search 'YouTube Data API v3'")
                sys.exit(1)

            print("\n🌐  Opening browser for YouTube authorisation …")
            print("    (Grant access to your TeluguKathaluIn channel)\n")
            flow = InstalledAppFlow.from_client_secrets_file(str(CLIENT_SECRETS), SCOPES)
            creds = flow.run_local_server(port=0)
            print("✅  Authorisation successful!\n")

        TOKEN_FILE.parent.mkdir(parents=True, exist_ok=True)
        TOKEN_FILE.write_text(creds.to_json(), encoding="utf-8")

    return build("youtube", "v3", credentials=creds)


# ── metadata ──────────────────────────────────────────────────────────────────
def _build_tags(story: dict) -> list[str]:
    tags = list(COMMON_TAGS)
    tags += CATEGORY_TAGS.get(story.get("category", ""), [])
    # YouTube allows up to 500 chars total for all tags combined
    result, total = [], 0
    for tag in tags:
        if total + len(tag) + 1 > 490:
            break
        result.append(tag)
        total += len(tag) + 1
    return result


def build_video_metadata(story: dict, privacy: str) -> dict:
    slug    = story.get("slug", "")
    title   = story.get("title", "")
    moral   = story.get("moral", "")
    url     = f"{WEBSITE_BASE}/story/{slug}/"

    # YouTube title limit: 100 chars
    yt_title = f"{title} | తెలుగు కథ #Shorts"
    if len(yt_title) > 100:
        yt_title = f"{title} #Shorts"

    description = (
        f"{title}\n\n"
        f"📖 మొత్తం కథ చదవండి / వినండి:\n"
        f"{url}\n\n"
        f"✨ {moral}\n\n"
        f"━━━━━━━━━━━━━━━━━━━━━━\n"
        f"🌐 telugukathalu.in — రోజూ కొత్త కథలు\n"
        f"🎧 Natural Telugu audio narration\n"
        f"📚 Panchatantra · Tenali Rama · Neethi Kathalu · Ramayanam\n"
        f"━━━━━━━━━━━━━━━━━━━━━━\n"
        f"#తెలుగుకథలు #TeluguKathalu #Shorts #TeluguStories #పిల్లలకథలు"
    )

    return {
        "snippet": {
            "title":                yt_title,
            "description":          description,
            "tags":                 _build_tags(story),
            "categoryId":           CAT_EDUCATION,
            "defaultLanguage":      "te",
            "defaultAudioLanguage": "te",
        },
        "status": {
            "privacyStatus":          privacy,
            "selfDeclaredMadeForKids": True,
            "madeForKids":             True,
        },
    }


# ── upload ────────────────────────────────────────────────────────────────────
def _progress_bar(pct: int, width: int = 24) -> str:
    filled = round(pct / 100 * width)
    return f"[{'█' * filled}{'░' * (width - filled)}] {pct:3d}%"


def upload_short(video_path: str, story_json_path: str, privacy: str = "private") -> dict:
    """Upload a Shorts video to YouTube and return the upload record."""
    video_path      = Path(video_path)
    story_json_path = Path(story_json_path)

    if not video_path.exists():
        raise FileNotFoundError(f"Video not found: {video_path}")
    if not story_json_path.exists():
        raise FileNotFoundError(f"Story JSON not found: {story_json_path}")

    story = json.loads(story_json_path.read_text(encoding="utf-8"))
    slug  = story.get("slug", video_path.stem)
    title = story.get("title", slug)
    size_mb = video_path.stat().st_size / 1_048_576

    # ── duplicate guard ───────────────────────────────────────────────────────
    log = _load_log()
    if slug in log:
        existing = log[slug]
        print(f"\n⚠️   Already uploaded: {slug}")
        print(f"    Title     : {existing.get('title')}")
        print(f"    Video ID  : {existing.get('video_id')}")
        print(f"    URL       : {existing.get('url')}")
        print(f"    Uploaded  : {existing.get('uploaded_at')}")
        ans = input("\n    Upload again anyway? [y/N]: ").strip().lower()
        if ans != "y":
            print("    Skipped.")
            return existing

    print(f"\n🎬  Uploading: {title}")
    print(f"    File     : {video_path.name}  ({size_mb:.1f} MB)")
    print(f"    Privacy  : {privacy}")
    print()

    youtube = get_youtube_client()
    body    = build_video_metadata(story, privacy)

    media = MediaFileUpload(
        str(video_path),
        mimetype="video/mp4",
        resumable=True,
        chunksize=4 * 1_048_576,  # 4 MB chunks
    )

    request  = youtube.videos().insert(part="snippet,status", body=body, media_body=media)
    response = None

    while response is None:
        status, response = request.next_chunk()
        if status:
            pct = int(status.progress() * 100)
            print(f"\r    {_progress_bar(pct)}", end="", flush=True)

    print(f"\r    {_progress_bar(100)}")

    video_id = response["id"]
    url      = f"https://youtube.com/shorts/{video_id}"

    print(f"\n✅  Upload complete!")
    print(f"    Video ID : {video_id}")
    print(f"    URL      : {url}")
    print(f"    Status   : {privacy}")

    record = {
        "slug":        slug,
        "title":       title,
        "video_id":    video_id,
        "url":         url,
        "privacy":     privacy,
        "category":    story.get("category"),
        "uploaded_at": datetime.now(timezone.utc).isoformat(),
    }
    _save_log(slug, record)
    return record


# ── upload log ────────────────────────────────────────────────────────────────
def _load_log() -> dict:
    if UPLOAD_LOG.exists():
        return json.loads(UPLOAD_LOG.read_text(encoding="utf-8"))
    return {}


def _save_log(slug: str, record: dict) -> None:
    log = _load_log()
    log[slug] = record
    UPLOAD_LOG.write_text(
        json.dumps(log, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    print(f"    Log saved: {UPLOAD_LOG.name}")


# ── CLI ───────────────────────────────────────────────────────────────────────
def main() -> None:
    parser = argparse.ArgumentParser(
        description="Upload Telugu Kathalu Shorts to YouTube",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
examples:
  python upload_youtube.py gantu_mooka_short.mp4 gantu_mooka.json
  python upload_youtube.py story_short.mp4 story.json --privacy unlisted
  python upload_youtube.py story_short.mp4 story.json --privacy public
        """,
    )
    parser.add_argument("video",      help="Path to the .mp4 file (1080×1920, ≤60 s for Shorts)")
    parser.add_argument("story_json", help="Path to the story .json file (schema v2)")
    parser.add_argument(
        "--privacy",
        default="private",
        choices=["private", "unlisted", "public"],
        help="Privacy status (default: private — review in Studio before going public)",
    )
    args = parser.parse_args()

    try:
        result = upload_short(args.video, args.story_json, args.privacy)
        print(f"\n📋  Record:\n{json.dumps(result, ensure_ascii=False, indent=2)}")
    except HttpError as exc:
        print(f"\n❌  YouTube API error ({exc.resp.status}): {exc.reason}")
        sys.exit(1)
    except KeyboardInterrupt:
        print("\n⚠️   Cancelled.")
        sys.exit(1)


if __name__ == "__main__":
    main()
