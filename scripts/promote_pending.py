"""Promote validated drafts only; retain older/unverified drafts for review."""
import argparse
import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from lib.security import timestamp_path, reject_links, require_validation

def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--check-only", action="store_true")
    args = parser.parse_args()
    approved = 0
    quarantined = 0
    for directory in sorted((ROOT / "drafts").glob("*/")):
        try:
            timestamp_path(ROOT / "drafts", directory.name)
            reject_links(directory)
            story = json.loads((directory / "story.json").read_text(encoding="utf-8"))
            require_validation(story)
            if story.get("id") != directory.name:
                raise ValueError("Draft ID does not match directory")
        except (ValueError, OSError):
            quarantined += 1
            continue
        approved += 1
        if not args.check_only:
            subprocess.run([sys.executable, str(ROOT / "promote.py"), directory.name], check=True)
    print(f"Validated drafts: {approved}; retained for review: {quarantined}")

if __name__ == "__main__":
    main()
