"""Balancer dict-topic crash, 429 backoff and Pass 4 parsing. All mocked: no
network, no AI spend."""
import pytest

import lib.ai_retry as ai_retry
import lib.balancer as balancer
import lib.cost_tracker as ct
import lib.story_gen as sg


# ── balancer ────────────────────────────────────────────────────────────────
def _cats(topics):
    return {"neeti": {"subcategories": {"animals": {"topics": topics}}}}


def test_balancer_survives_dict_topics_in_stories_and_categories():
    cats = _cats([{"topic": "A"}, "B", None])
    stories = [{"category": "neeti", "subcategory": "animals", "topic": {"title": "A"}}]
    cat, sub, topic = balancer.pick_next_slot(cats, stories, allow_expansion=False)
    assert (cat, sub, topic) == ("neeti", "animals", "B")


def test_balancer_no_expansion_when_disabled():
    cats = _cats(["A"])
    stories = [{"category": "neeti", "subcategory": "animals", "topic": "A"}]
    _, _, topic = balancer.pick_next_slot(cats, stories, allow_expansion=False)
    assert topic.startswith("[No unused topics")


# ── retry ───────────────────────────────────────────────────────────────────
class _Flaky:
    def __init__(self, fails, exc):
        self.fails, self.exc, self.calls = fails, exc, 0
        self.models = self

    def generate_content(self, model, contents, config=None):
        self.calls += 1
        if self.calls <= self.fails:
            raise self.exc
        return "ok"


def test_retry_recovers_from_429_with_long_backoff():
    waits = []
    c = _Flaky(5, RuntimeError("429 RESOURCE_EXHAUSTED"))
    assert ai_retry.generate_with_retry(c, "m", "x", sleep=waits.append) == "ok"
    assert c.calls == 6
    assert sum(waits) >= 2 + 4 + 8 + 16 + 32   # far more than the old 31 s


def test_retry_does_not_retry_real_errors():
    c = _Flaky(1, ValueError("400 INVALID_ARGUMENT"))
    with pytest.raises(ValueError):
        ai_retry.generate_with_retry(c, "m", "x", sleep=lambda s: None)
    assert c.calls == 1


def test_backoff_is_capped():
    assert ai_retry.backoff_seconds(20) <= ai_retry.MAX_WAIT_S * 1.25


# ── Pass 4 ──────────────────────────────────────────────────────────────────
class _Resp:
    def __init__(self, text):
        self.text = text


def _story():
    return {"title": "కథ", "moral": "నీతి",
            "scenes": [{"id": 1, "text": "ఒకటి"}, {"id": 2, "text": "రెండు"}]}


def _patch_responses(monkeypatch, texts):
    it = iter(texts)
    monkeypatch.setattr(sg, "make_client", lambda: object())
    monkeypatch.setattr(sg, "_generate_content_with_retry",
                        lambda *a, **k: _Resp(next(it)))
    monkeypatch.setattr(sg, "_log_timing", lambda *a: None)


def test_pass4_repairs_truncated_json(monkeypatch):
    _patch_responses(monkeypatch, [
        '```json\n{"title_en": "Story", "moral_en": "Moral", "scenes": '
        '[{"id": 1, "text_en": "One"}, {"id": 2, "text_en": "Two"'
    ])
    out = sg._pass4_translations(_story())
    assert out["title_en"] == "Story"
    assert out["scenes"][1]["text_en"] == "Two"


def test_pass4_keeps_story_when_translation_fails(monkeypatch):
    _patch_responses(monkeypatch, ["", "not json at all {{{"])
    out = sg._pass4_translations(_story())
    assert out.get("translation_missing") is True
    assert "title_en" not in out
    assert out["title_te_en"]           # local transliteration still added
