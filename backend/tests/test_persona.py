"""Tests for J.A.R.V.I.S. persona prompt builder."""

from jarvis.persona import build_system_prompt


def test_persona_defaults_to_sir_and_auditory() -> None:
    prompt = build_system_prompt()
    assert "J.A.R.V.I.S." in prompt
    assert "Sir" in prompt
    assert "AUDITORY + TEXT" in prompt
    assert "contractions" in prompt
    assert "ellipses" in prompt


def test_persona_custom_honorific_and_silent_mode() -> None:
    prompt = build_system_prompt(honorific="Madam", user_name="Pepper", auditory_mode=False)
    assert "Madam (Pepper)" in prompt
    assert "TEXT ONLY (Silent)" in prompt
