"""Current approved character guidance reaches the real dialogue prompt path."""
import hashlib
from pathlib import Path

import pytest

import db
import elevenlabs_client as client
import fun_facts


def test_real_profiles_include_current_rules_not_historical_quotas():
    profiles = client._load_host_soul_profiles()
    hal = profiles["Hal"]
    ada = profiles["Ada"]
    assert "Curiosity before prosecution" in hal["guidance"]
    assert "Do not use" in hal["guidance"]
    assert "Lead with consequence before context" in ada["guidance"]
    assert "keeping the steps the listener needs" in ada["guidance"]
    assert "## Evolution Log" not in hal["guidance"]
    assert "One genuine curious moment per episode" not in hal["guidance"]
    assert "Version History" not in ada["guidance"]
    assert "Notes for Luis" not in ada["guidance"]
    assert hal["sha256"] == hashlib.sha256(Path(hal["soul_file"]).read_bytes()).hexdigest()


def test_profiles_bind_to_speakers_not_hardcoded_roles():
    profiles = client._load_host_soul_profiles()
    context = client._soul_context_for_hosts(profiles, ("Dr. Ada Shannon", "Hal Turing"))
    assert "HAL SOUL" in context and "ADA SOUL" in context
    assert "VERA SOUL" not in context
    assert client._soul_context_for_hosts(profiles, ("Shalini", "Someone")) == ""


def test_guidance_bound_is_not_silent_truncation():
    with pytest.raises(ValueError, match="8192"):
        client._current_soul_guidance("## Forbidden Behavior\n" + "x" * 8193)
    assert client._current_soul_guidance("") == ""


@pytest.mark.parametrize("enabled", [True, False])
def test_generation_editor_and_closing_receive_approved_body(monkeypatch, tmp_path, enabled):
    monkeypatch.chdir(tmp_path)
    stages = []
    generated = []

    def fake_llm(backend, model, prompt, **kwargs):
        if prompt.startswith("You are planning a podcast episode"):
            return {"core_research_question": "What was measured?"}
        if prompt.startswith("Generate PART "):
            stages.append("part")
            output = [{"speaker": s, "text": "A measured mechanism has a limited scope."}
                      for s in "ABAB"]
            generated.extend(output)
        elif prompt.startswith("You are a podcast script editor"):
            stages.append("editor")
            output = list(generated)
        elif prompt.startswith("The following podcast conversation was cut off"):
            stages.append("closing")
            output = [{"speaker": "B", "text": "The claim remains limited to that evidence."},
                      {"speaker": "A", "text": "Thanks for listening."}]
        else:
            raise AssertionError(prompt[:80])
        assert ("Curiosity before prosecution" in prompt) is enabled
        assert ("Lead with consequence before context" in prompt) is enabled
        assert ("source SHA-256" in prompt) is enabled
        assert "One genuine curious moment per episode" not in prompt
        assert "VERA SOUL" not in prompt
        return output

    def forbidden(*args, **kwargs):
        raise AssertionError("offline integration test attempted external work")

    monkeypatch.setattr(client, "get_llm_backend", lambda config: {"type": "mock"})
    monkeypatch.setattr(client, "llm_call", fake_llm)
    monkeypatch.setattr(client, "_topic_classification_pass", lambda *args: {
        "topics": [{"name": "fixture", "is_new": False}], "authors": [],
        "title": "Public fixture", "institutions": [],
    })
    monkeypatch.setattr(client, "_concept_analysis_pass", lambda *args: {
        "critical_questions": [], "additional_references": [],
    })
    monkeypatch.setattr(fun_facts, "get_podcast_context", lambda: {})
    for name in ("get_connection", "init_db", "mark_facts_used"):
        monkeypatch.setattr(db, name, forbidden)
    monkeypatch.setattr("socket.create_connection", forbidden)
    monkeypatch.setattr("subprocess.run", forbidden)
    monkeypatch.setattr("requests.sessions.Session.request", forbidden)
    script, _, _, _ = client.generate_podcast_script(
        "Public synthetic fixture.", {"podcast": {
            "max_words": 1000, "min_script_words": 0,
            "soul_guidance_enabled": enabled,
            "hosts": {"a": {"name": "Dr. Ada Shannon"},
                      "b": {"name": "Hal Turing"}},
        }}, covered_topics=set(),
    )
    assert stages == ["part", "part", "editor", "closing"]
    assert client._ends_properly(script)
