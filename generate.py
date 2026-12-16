#!/usr/bin/env python3
"""
Telugu Katalu — Story Generation Pipeline

Usage:
  python generate.py                              # balancer picks next slot
  python generate.py --dry-run                   # print selected slot, no API calls
  python generate.py --category bhagavatam \
                     --subcategory bhakta_stories \
                     --topic "ప్రహ్లాద భక్తి - నరసింహ అవతారం కథ"   # force a specific story
"""
import argparse
import json
import logging
import os
import sys

from datetime import datetime
sys.stdout.reconfigure(encoding="utf-8")

from lib.config import load_categories, load_index, ai_enabled, DRAFTS_DIR, LOGS_DIR
from lib.balancer import pick_next_slot
from lib.story_gen import generate_story
from lib.tts import synthesize_story
from lib.image_gen import generate_images_for_story
from lib.validator import validate_story

LOGS_DIR.mkdir(exist_ok=True)
DRAFTS_DIR.mkdir(exist_ok=True)

_log_file = LOGS_DIR / f"generation_{datetime.now().strftime('%Y%m%d')}.log"
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s — %(message)s",
    handlers=[
        logging.FileHandler(_log_file, encoding="utf-8"),
        logging.StreamHandler(sys.stdout),
    ],
)
logger = logging.getLogger("generate")


def main():
    parser = argparse.ArgumentParser(description="Generate one Telugu story")
    parser.add_argument("--dry-run", action="store_true",
                        help="Print selected slot without calling any APIs")
    parser.add_argument("--category",    metavar="CAT",
                        help="Force a specific category key (e.g. bhagavatam)")
    parser.add_argument("--subcategory", metavar="SUB",
                        help="Force a specific subcategory key (e.g. bhakta_stories)")
    parser.add_argument("--topic",       metavar="TOPIC",
                        help="Force a specific topic string (Telugu or English)")
    args = parser.parse_args()

    categories = load_categories()
    index      = load_index()
    stories    = index.get("stories", [])

    # Include already-generated drafts in the dedup pool so the balancer
    # doesn't re-pick the same topic between promotion runs.
    for draft_json in DRAFTS_DIR.glob("*/story.json"):
        try:
            draft = json.loads(draft_json.read_text(encoding="utf-8"))
            if draft.get("topic"):
                stories = stories + [draft]
        except Exception:
            pass

    # ── Slot selection ────────────────────────────────────────────────────────
    forced = args.category or args.subcategory or args.topic
    if forced:
        if not (args.category and args.subcategory and args.topic):
            parser.error("--category, --subcategory, and --topic must all be provided together.")

        cat_key = args.category
        sub_key = args.subcategory
        topic   = args.topic

        if cat_key not in categories:
            parser.error(f"Unknown category '{cat_key}'. "
                         f"Valid: {', '.join(categories)}")
        if sub_key not in categories[cat_key]["subcategories"]:
            parser.error(f"Unknown subcategory '{sub_key}' in '{cat_key}'. "
                         f"Valid: {', '.join(categories[cat_key]['subcategories'])}")

        logger.info(f"Forced slot: {cat_key}/{sub_key} — {topic}")
    else:
        cat_key, sub_key, topic = pick_next_slot(
            categories, stories, allow_expansion=(not args.dry_run and ai_enabled())
        )

    cat = categories[cat_key]
    sub = cat["subcategories"][sub_key]

    print(f"\n📂 Category   : {cat['emoji']} {cat['telugu_name']}")
    print(f"📁 Subcategory : {sub['telugu_name']}")
    print(f"📖 Topic       : {topic}")
    print(f"🎙️  Voice       : (assigned during generation)")
    if forced:
        print(f"⚠️  Forced slot  : balancer bypassed")

    if args.dry_run:
        print("\n✅ Dry-run complete — no API calls made.")
        return

    if not ai_enabled():
        print("\n⛔ AI_ENABLED is not 'true' — no story generated and no money spent.")
        print("   Set AI_ENABLED=true in .env (or the GitHub repository variable) to generate.")
        return

    # ── Story generation with validation loop ────────────────────────────────
    story  = None
    scores = None

    # generate_story() already retries narration up to 3 times internally, so
    # keep this outer safety-validation loop at 2 to cap paid calls per run.
    for attempt in range(1, 3):
        logger.info(f"Generation attempt {attempt}/2")
        candidate = generate_story(cat_key, sub_key, topic, categories, stories)
        scores    = validate_story(candidate)

        if scores["passed"]:
            story = candidate
            break
        logger.warning(
            f"Rejected (avg={scores['average']}, safety={scores['content_safety']}) "
            f"— retrying ({attempt}/2)"
        )

    if story is None:
        logger.error("Both attempts failed validation — aborting")
        sys.exit(1)

    # ── Create draft folder ───────────────────────────────────────────────────
    timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    draft_dir = DRAFTS_DIR / timestamp
    audio_dir = draft_dir / "audio"
    image_dir = draft_dir / "images"
    audio_dir.mkdir(parents=True)
    image_dir.mkdir(parents=True)

    story.update({
        "id":             timestamp,
        "date":           datetime.now().strftime("%Y-%m-%d"),
        "category":       cat_key,
        "subcategory":    sub_key,
        "topic":          topic,
        "voice":          story.get("voice", ""),
        "thumbnail":      f"{os.environ.get('R2_BASE_URL', 'https://pub-558b12062e854257a35815cd84959ad0.r2.dev')}/stories/{timestamp}/images/scene1.jpg",
        "schema_version": 2,
        "defaultSpeed":   1.1,
    })

    # ── Audio ─────────────────────────────────────────────────────────────────
    logger.info("Generating audio...")
    synthesize_story(story["scenes"], story["voice"], audio_dir)

    # ── Images ────────────────────────────────────────────────────────────────
    logger.info("Generating images...")
    generate_images_for_story(story, draft_dir, LOGS_DIR)

    from lib.security import record_validation
    record_validation(story, scores)

    # ── Save story.json ───────────────────────────────────────────────────────
    (draft_dir / "story.json").write_text(
        json.dumps(story, ensure_ascii=False, indent=2), encoding="utf-8"
    )

    print(f"\n🎉 Draft saved  : drafts/{timestamp}/")
    print(f"📖 Title        : {story['title']}")
    print(f"📊 Quality score: {scores['average']}/10")
    print(f"\n   Preview : python preview_draft.py {timestamp}")
    print(f"   Promote : python promote.py {timestamp}")
    print(f"   Reject  : python reject.py {timestamp}")


if __name__ == "__main__":
    from lib.config import AIGuardError
    try:
        main()
    except AIGuardError as exc:
        logger.error(str(exc))
        print(f"\n⛔ Stopped by spend guard: {exc}")
        sys.exit(2)
