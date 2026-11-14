"""Image model migration and failures visible in generation worker logs."""

import base64
import subprocess
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

import image_gen
from scripts.run_generation_worker import _parse_generation_result


@pytest.fixture
def image_client(monkeypatch):
    import openai

    client = Mock()
    client.images.generate.return_value = SimpleNamespace(data=[
        SimpleNamespace(b64_json=base64.b64encode(b"image bytes").decode()),
    ])
    monkeypatch.setattr(image_gen, "_get_openai_api_key", lambda: "test-key")
    monkeypatch.setattr(openai, "OpenAI", lambda **kwargs: client)
    return client


@pytest.mark.parametrize("model", [None, "explicit-image-model"])
def test_image_request_uses_supported_default_or_explicit_model(
        image_client, tmp_path, model):
    output = tmp_path / "cover.png"
    assert image_gen.generate_episode_image(
        "Cover prompt", str(output), model=model) == str(output)
    assert output.read_bytes() == b"image bytes"
    image_client.images.generate.assert_called_once_with(
        model=model or "gpt-image-2.5-sunburst", prompt="Cover prompt",
        n=1, size="1024x1024", quality="medium")


def test_configured_podcast_cover_uses_supported_model(
        image_client, tmp_path, config):
    from podcast import _generate_episode_image

    audio = tmp_path / "episode.mp3"
    output = audio.with_suffix(".png")
    assert _generate_episode_image(
        config, "Episode title", "Published paper summary", str(audio)
    ) == str(output)
    assert image_client.images.generate.call_args.kwargs["model"] == (
        "gpt-image-2.5-sunburst")


def test_failed_image_request_remains_visible_in_worker_log(
        image_client, tmp_path, capsys):
    image_client.images.generate.side_effect = RuntimeError(
        "The model 'retired-model' does not exist.")
    output = tmp_path / "cover.png"
    assert image_gen.generate_episode_image("Cover", str(output)) is None
    assert not output.exists()
    error_log = capsys.readouterr().err

    result = subprocess.CompletedProcess(
        [], 0, stdout="Draft: drafts/2026/11/example.mp3", stderr=error_log)
    success, stem = _parse_generation_result(result)
    assert success and stem == "drafts/2026/11/example"
    assert "retired-model" in capsys.readouterr().out
