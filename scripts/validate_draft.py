"""Validate a pending draft with the configured model before promotion (API costs apply)."""
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from lib.security import timestamp_path, reject_links, validate_content, record_validation

def main():
    if len(sys.argv) != 2:
        raise SystemExit("Usage: python scripts/validate_draft.py YYYYMMDD_HHMMSS")
    directory = timestamp_path(ROOT / "drafts", sys.argv[1])
    reject_links(directory)
    file = directory / "story.json"
    story = json.loads(file.read_text(encoding="utf-8"))
    validate_content(story)
    if story.get("id") != sys.argv[1]:
        raise ValueError("Draft ID does not match directory")
    from lib.validator import validate_story
    result = validate_story(story)
    record_validation(story, result)
    file.write_text(json.dumps(story, ensure_ascii=False, indent=2), encoding="utf-8")
    print("Draft validated; publication will reject any later content changes.")

if __name__ == "__main__":
    main()
