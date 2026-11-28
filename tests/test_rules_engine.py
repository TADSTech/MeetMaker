"""Tests for the declarative YAML rules engine."""

from pathlib import Path
from app.intelligence.rules_engine import RulesEngine


def test_rules_engine_matches_variations_and_context():
    engine = RulesEngine(Path("config"))
    text = (
        "Good morning everyone. Please remember that our continuous assessment "
        "will hold next Tuesday, and we also have a pop quiz later."
    )
    matches = engine.evaluate_text(text, "online-class")
    phrases = {m.phrase for m in matches}
    assert "continuous assessment" in phrases
    assert "test" in phrases  # matched via variation "pop quiz"

    test_match = next(m for m in matches if m.phrase == "test")
    assert test_match.severity == "critical"
    assert test_match.notification is True
    assert "pop quiz" in test_match.context.lower()


def test_rules_engine_lists_default_profiles():
    engine = RulesEngine(Path("config"))
    names = {p.profile for p in engine.list_profiles()}
    assert {"general-meeting", "online-class", "seminar"}.issubset(names)
