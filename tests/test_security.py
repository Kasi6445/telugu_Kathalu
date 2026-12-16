"""Offline regression tests for publication and output trust boundaries."""
import copy
import html
import importlib.util
import json
from pathlib import Path

import pytest
from lib.security import (content_digest, record_validation, require_validation,
                          safe_media_url, timestamp_path, valid_slug, validate_scores)

ROOT = Path(__file__).resolve().parent.parent

def load_script(name):
    spec = importlib.util.spec_from_file_location(name, ROOT / "scripts" / (name + ".py"))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module

def story():
    return {"id": "20261002_120000", "title": "Example", "moral": "Be kind",
            "scenes": [{"id": 1, "text": "A story"}], "thumbnail": "/static/icon-512.png"}

def scores():
    return {"telugu_grammar": 8, "emotional_depth": 8, "moral_clarity": 8,
            "narrative_flow": 8, "content_safety": "ok", "passed": True}

@pytest.mark.parametrize("value", ["..", "../stories", "C:\\Windows", "/tmp", "20261002_120000/..", "20261002_120000\\.."])
def test_timestamp_rejects_escape(tmp_path, value):
    with pytest.raises(ValueError):
        timestamp_path(tmp_path, value)

def test_timestamp_accepts_child(tmp_path):
    assert timestamp_path(tmp_path, "20261002_120000").parent == tmp_path.resolve()

@pytest.mark.parametrize("url", ["javascript:alert(1)", "https://evil.example/a.jpg", "//evil.example/a.jpg", "https://www.telugukathalu.in@evil.example/a.jpg", "../secret", "data:text/html,test"])
def test_media_rejects_untrusted_origins(url):
    with pytest.raises(ValueError):
        safe_media_url(url)

def test_media_accepts_site_and_r2():
    assert safe_media_url("/static/icon-512.png")
    assert safe_media_url("https://pub-558b12062e854257a35815cd84959ad0.r2.dev/stories/example.jpg")

def test_changed_draft_requires_new_validation():
    data = story()
    record_validation(data, scores())
    require_validation(data)
    data["scenes"][0]["text"] = "Changed content"
    with pytest.raises(ValueError):
        require_validation(data)

def test_unvalidated_draft_rejected():
    with pytest.raises(ValueError):
        require_validation(story())

@pytest.mark.parametrize("field,value", [("content_safety", None), ("content_safety", "flagged"), ("telugu_grammar", True), ("emotional_depth", float("nan")), ("moral_clarity", 100)])
def test_bad_scores_rejected(field, value):
    result = scores()
    result[field] = value
    with pytest.raises(ValueError):
        validate_scores(result)

def test_category_markup_and_script_termination_escaped():
    module = load_script("build_category_pages")
    payload = '</script><img src=x onerror="alert(1)">'
    rendered = module.build_page("neeti", "neethi-kathalu", "Category", "Category", "#000",
        [{"slug": "example", "title": payload, "moral": payload, "thumbnail": "/static/icon-512.png"}])
    assert payload not in rendered
    assert html.escape(payload, quote=True) in rendered
    assert rendered.count("</script>") == 1

def test_public_output_excludes_private_files(tmp_path):
    module = load_script("build_public")
    for directory in module.CATEGORY_DIRS:
        (tmp_path / directory).mkdir()
        (tmp_path / directory / "index.html").write_text("Category")
    data = story()
    data["main_character"] = "private generation prompt"
    data["scenes"][0]["image_prompt"] = "private image prompt"
    record_validation(data, scores())
    directory = tmp_path / "stories" / data["id"]
    directory.mkdir(parents=True)
    (directory / "story.json").write_text(json.dumps(data))
    (tmp_path / "stories/index.json").write_text(json.dumps({"stories": [{"id": data["id"], "slug": "example", "title": "Example"}]}))
    (tmp_path / "story/example").mkdir(parents=True)
    (tmp_path / "story/example/index.html").write_text("Story")
    for private in (".env", "client_secrets.json", "youtube_token.json", "README.md"):
        (tmp_path / private).write_text("private sentinel")
    (tmp_path / "drafts").mkdir()
    (tmp_path / "drafts/private.json").write_text("private sentinel")
    (tmp_path / "categories.json").write_text(json.dumps({"neeti": {"telugu_name": "Category", "tone": "private prompt", "subcategories": {"example": {"telugu_name": "Example", "topics": ["private topic"]}}}}))
    output = module.build_public(tmp_path)
    for private in (".env", "client_secrets.json", "youtube_token.json", "README.md", "drafts"):
        assert not (output / private).exists()
    published = json.loads((output / "stories" / data["id"] / "story.json").read_text())
    assert "_validation" not in published and "main_character" not in published
    assert "image_prompt" not in published["scenes"][0]
    assert published["scenes"][0]["text"] == "A story"
    categories = json.loads((output / "categories.json").read_text())
    assert "tone" not in categories["neeti"]
    assert "topics" not in categories["neeti"]["subcategories"]["example"]
    assert categories["neeti"]["subcategories"]["example"]["telugu_name"] == "Example"

def test_validator_outage_and_missing_safety_block(monkeypatch):
    from lib import validator
    class Models:
        def generate_content(self, **kwargs):
            raise RuntimeError("simulated outage")
    class Client:
        models = Models()
    monkeypatch.setattr(validator, "make_client", lambda: Client())
    result = validator.validate_story(story())
    assert result["passed"] is False and result["content_safety"] != "ok"
    class Response:
        text = json.dumps({key: 8 for key in ("telugu_grammar", "emotional_depth", "moral_clarity", "narrative_flow")})
    monkeypatch.setattr(Client.models, "generate_content", lambda **kwargs: Response())
    assert validator.validate_story(story())["passed"] is False

def test_dry_run_cannot_expand_topics_or_call_api(monkeypatch):
    from lib import balancer
    categories = {"neeti": {"subcategories": {"example": {"topics": ["Used topic"]}}}}
    original = copy.deepcopy(categories)
    def forbidden(*args, **kwargs):
        raise AssertionError("Dry run attempted an API call or category write")
    monkeypatch.setattr(balancer, "_generate_new_topics", forbidden)
    monkeypatch.setattr(balancer, "save_categories", forbidden)
    result = balancer.pick_next_slot(categories, [{"category": "neeti", "subcategory": "example", "topic": "Used topic"}], allow_expansion=False)
    assert result[:2] == ("neeti", "example")
    assert categories == original
