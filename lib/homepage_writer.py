"""Pre-render homepage cards; JavaScript replaces them after loading."""
import html
import json
import re
from lib.security import valid_slug, safe_media_url
from pathlib import Path

def build_homepage(root):
    root = Path(root)
    stories = json.loads((root / "stories/index.json").read_text(encoding="utf-8"))["stories"]
    page = root / "index.html"
    content = page.read_text(encoding="utf-8")
    def card(story, recent=False):
        e = lambda value: html.escape(str(value), quote=True)
        prefix = "h" if recent else "v"
        url = "/story/" + valid_slug(story.get("slug") or story["id"]) + "/"
        title = e(story["title"])
        return (f'<a class="{prefix}-card" href="{e(url)}" aria-label="{title}">'
                f'<div class="{prefix}-card-img"><img loading="lazy" src="{e(safe_media_url(story.get("thumbnail", "")))}" alt="{title}"></div>'
                f'<div class="{prefix}-card-body"><div class="{prefix}-card-title">{title}</div>'
                f'<p class="{prefix}-card-moral">{e(story.get("moral", ""))}</p></div></a>')
    for identifier, selected, recent in [("recent-stories", stories[:10], True), ("all-stories", stories, False)]:
        pattern = rf'(<div[^>]*id="{identifier}"[^>]*>).*?(</div>\s*(?=</section>))'
        replacement = "\n" + "\n".join(card(story, recent) for story in selected) + "\n"
        content, count = re.subn(pattern, lambda m: m[1] + replacement + m[2], content, count=1, flags=re.S)
        if count != 1:
            raise ValueError(f"Missing homepage container: {identifier}")
    if stories:
        hero = stories[0]
        content = re.sub(r'(<h1 id="hero-title">).*?(</h1>)', lambda m: m[1] + html.escape(hero["title"]) + m[2], content)
        content = re.sub(r'(<p id="hero-moral">).*?(</p>)', lambda m: m[1] + html.escape(hero.get("moral", "")) + m[2], content)
        content = re.sub(r'(<a class="hero-btn" id="hero-btn" href=")[^"]*(")', lambda m: m[1] + '/story/' + html.escape(hero.get("slug") or hero["id"], quote=True) + '/' + m[2], content)
    page.write_text(content, encoding="utf-8")
    return len(stories)
