"""Build an allowlisted Cloudflare Pages output. Never deploy the checkout root."""
import json
import os
import shutil
import stat
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from lib.security import reject_links, timestamp_path, valid_slug, validate_content

ROOT_FILES = ("index.html", "story.html", "favorites.html", "404.html", "robots.txt", "sitemap.xml", "manifest.json", "sw.js", "favicon.ico", "_headers", "_redirects", "_routes.json", "apple-app-site-association", "googlef3e553b29f5ceebc.html", "categories.json")
CATEGORY_DIRS = ("neethi-kathalu", "podupu-kathalu", "tenali-rama", "panchatantram", "ramayanam", "samethalu", "janapadam", "bhagavatam")
ASSET_SUFFIXES = {".css", ".js", ".png", ".jpg", ".jpeg", ".webp", ".ico", ".woff", ".woff2", ".ttf"}
STORY_FIELDS = {"id", "slug", "title", "moral", "title_en", "title_te_en", "moral_en", "moral_te_en", "date", "category", "subcategory", "thumbnail", "defaultSpeed", "schema_version", "voice", "scenes", "focal_points"}
SCENE_FIELDS = {"id", "text", "text_en", "text_te_en", "focal_point", "audio_duration", "word_timings"}

def build_public(root=ROOT):
    root = Path(root).resolve()
    output = root / "public"
    if output.resolve() != root / "public" or output.is_symlink() or (hasattr(output, "is_junction") and output.is_junction()):
        raise ValueError("Public output must be the unlinked project/public directory")
    reject_links(output)
    if output.exists():
        def remove_readonly(function, path, error):
            target = Path(path).resolve()
            if target != output and output not in target.parents:
                raise ValueError("Cleanup target escapes public output") from error
            os.chmod(target, stat.S_IWRITE)
            function(target)
        shutil.rmtree(output, onexc=remove_readonly)
    output.mkdir()
    def copy(source):
        reject_links(source)
        target = output / source.relative_to(root)
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(source, target)
    for name in ROOT_FILES:
        if name == "categories.json":
            continue
        source = root / name
        if source.is_file():
            copy(source)
    for directory in ("static", "assets", "assests"):
        source = root / directory
        reject_links(source)
        for asset in source.rglob("*"):
            if asset.is_file() and asset.suffix.lower() in ASSET_SUFFIXES:
                copy(asset)
    for directory in CATEGORY_DIRS:
        copy(root / directory / "index.html")
    association = root / ".well-known/apple-app-site-association"
    if association.exists():
        copy(association)
    category_file = root / "categories.json"
    if category_file.exists():
        reject_links(category_file)
        categories = json.loads(category_file.read_text(encoding="utf-8"))
        public_categories = {}
        for key, category in categories.items():
            public_category = {name: value for name, value in category.items() if name in {"telugu_name", "english_name", "emoji"}}
            public_category["subcategories"] = {
                subkey: {name: value for name, value in subcategory.items() if name in {"telugu_name", "english_name"}}
                for subkey, subcategory in category.get("subcategories", {}).items()
            }
            public_categories[key] = public_category
        (output / "categories.json").write_text(json.dumps(public_categories, ensure_ascii=False), encoding="utf-8")
    index = json.loads((root / "stories/index.json").read_text(encoding="utf-8"))
    (output / "stories").mkdir(exist_ok=True)
    # Do not publish generation prompts, notes or validation records.
    public_index = {"stories": []}
    index_fields = (STORY_FIELDS - {"scenes", "focal_points"}) | {"topic"}
    for entry in index["stories"]:
        valid_slug(entry["slug"])
        directory = timestamp_path(root / "stories", entry["id"])
        reject_links(directory)
        story = json.loads((directory / "story.json").read_text(encoding="utf-8"))
        validate_content(story)
        public_story = {key: value for key, value in story.items() if key in STORY_FIELDS}
        public_story["scenes"] = [{key: value for key, value in scene.items() if key in SCENE_FIELDS} for scene in story["scenes"]]
        target = output / "stories" / entry["id"]
        target.mkdir()
        (target / "story.json").write_text(json.dumps(public_story, ensure_ascii=False), encoding="utf-8")
        public_index["stories"].append({key: value for key, value in entry.items() if key in index_fields})
        copy(root / "story" / entry["slug"] / "index.html")
    (output / "stories/index.json").write_text(json.dumps(public_index, ensure_ascii=False), encoding="utf-8")
    print(f"Public output built: {len(public_index['stories'])} stories; private files excluded")
    return output

if __name__ == "__main__":
    build_public()
