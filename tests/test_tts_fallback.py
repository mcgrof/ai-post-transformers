"""Regressions for provider outages and the local speech fallback chain."""

import shlex
import subprocess
from unittest.mock import Mock

import pytest
import requests

import elevenlabs_client as tts


@pytest.fixture(autouse=True)
def isolate_tts(monkeypatch):
    monkeypatch.setattr(tts, "_tts_config", None)
    monkeypatch.setattr(tts, "_PIPER_COMMAND", None)
    monkeypatch.delenv("PODCAST_TTS_BACKEND", raising=False)
    monkeypatch.setattr(tts, "get_api_key", lambda: "test-key")
    monkeypatch.setattr(tts.time, "sleep", lambda seconds: None)


def response(status=200, text="", chunks=(b"audio",)):
    result = Mock(status_code=status, text=text)
    result.iter_content.return_value = iter(chunks)
    return result


def test_dns_failure_retries_then_uses_local_fallback(monkeypatch, tmp_path):
    post = Mock(side_effect=requests.ConnectionError("DNS lookup failed"))
    monkeypatch.setattr(tts.requests, "post", post)
    kokoro = Mock(side_effect=RuntimeError("Kokoro failed"))
    piper = Mock(return_value="local.mp3")
    monkeypatch.setattr(tts, "_tts_kokoro", kokoro)
    monkeypatch.setattr(tts, "_tts_piper", piper)

    assert tts.tts_segment("hello", "voice", str(tmp_path / "a.mp3")) == "local.mp3"
    assert post.call_count == 3
    kokoro.assert_called_once()
    piper.assert_called_once()


def test_timeout_recovers_without_switching_voice(monkeypatch, tmp_path):
    recovered = response()
    post = Mock(side_effect=[requests.Timeout("read timed out"), recovered])
    monkeypatch.setattr(tts.requests, "post", post)
    fallback = Mock(side_effect=AssertionError("must keep the provider voice"))
    monkeypatch.setattr(tts, "_tts_kokoro", fallback)
    output = tmp_path / "a.mp3"

    tts.tts_segment("hello", "voice", str(output))

    assert output.read_bytes() == b"audio"
    assert post.call_count == 2
    assert post.call_args.kwargs["timeout"] == (10, 90)
    recovered.close.assert_called_once()
    fallback.assert_not_called()


def test_quota_exhaustion_falls_back_without_repeating_request(monkeypatch, tmp_path):
    post = Mock(return_value=response(401, "quota_exceeded"))
    monkeypatch.setattr(tts.requests, "post", post)
    monkeypatch.setattr(tts, "_tts_kokoro", Mock(return_value="kokoro.mp3"))

    assert tts.tts_segment("hello", "voice", str(tmp_path / "a.mp3")) == "kokoro.mp3"
    assert post.call_count == 1


def test_service_outage_falls_back_after_bounded_retries(monkeypatch, tmp_path):
    post = Mock(side_effect=lambda *args, **kwargs: response(503, "unavailable"))
    monkeypatch.setattr(tts.requests, "post", post)
    monkeypatch.setattr(tts, "_tts_kokoro", Mock(return_value="kokoro.mp3"))

    assert tts.tts_segment("hello", "voice", str(tmp_path / "a.mp3")) == "kokoro.mp3"
    assert post.call_count == 3


def test_invalid_voice_is_not_retried_or_hidden(monkeypatch, tmp_path):
    post = Mock(return_value=response(404, "voice_not_found"))
    monkeypatch.setattr(tts.requests, "post", post)
    fallback = Mock()
    monkeypatch.setattr(tts, "_tts_kokoro", fallback)

    with pytest.raises(RuntimeError, match="voice_not_found"):
        tts.tts_segment("hello", "voice", str(tmp_path / "a.mp3"))

    assert post.call_count == 1
    fallback.assert_not_called()


def test_explicit_provider_does_not_change_backend(monkeypatch, tmp_path):
    post = Mock(side_effect=requests.ConnectionError("DNS lookup failed"))
    monkeypatch.setattr(tts.requests, "post", post)
    fallback = Mock()
    monkeypatch.setattr(tts, "_tts_kokoro", fallback)

    with pytest.raises(requests.ConnectionError):
        tts.tts_segment("hello", "voice", str(tmp_path / "a.mp3"),
                        {"podcast": {"tts_backend": "elevenlabs"}})

    fallback.assert_not_called()


def test_interrupted_stream_does_not_leave_partial_audio(monkeypatch, tmp_path):
    def broken_stream():
        yield b"truncated"
        raise requests.exceptions.ChunkedEncodingError("lost connection")

    broken = response()
    broken.iter_content.return_value = broken_stream()
    output = tmp_path / "a.mp3"

    def after_interruption(*args, **kwargs):
        assert not output.exists()
        return response(chunks=(b"complete",))

    calls = iter([broken, None])

    def send(*args, **kwargs):
        item = next(calls)
        return item if item is not None else after_interruption()

    monkeypatch.setattr(tts.requests, "post", send)
    tts._tts_elevenlabs("hello", "voice", str(output))

    assert output.read_bytes() == b"complete"
    broken.close.assert_called_once()


def test_kokoro_timeout_removes_only_its_container(monkeypatch, tmp_path):
    monkeypatch.setattr(tts, "podcast_work_dir", lambda: str(tmp_path))
    monkeypatch.setattr(tts, "_require_free_space", lambda *args: None)
    commands = []

    def run(cmd, **kwargs):
        docker = shlex.split(cmd[-1])
        commands.append(docker)
        if docker[:2] == ["docker", "run"]:
            raise subprocess.TimeoutExpired(cmd, 300)
        return subprocess.CompletedProcess(cmd, 0)

    monkeypatch.setattr(subprocess, "run", run)
    with pytest.raises(subprocess.TimeoutExpired):
        tts._tts_kokoro("hello", "voice", str(tmp_path / "a.mp3"))

    name = commands[0][commands[0].index("--name") + 1]
    assert name.startswith("podcast-kokoro-")
    assert commands[1] == ["docker", "rm", "-f", name]
    assert not list(tmp_path.glob("kokoro_*"))


def test_piper_does_not_return_success_when_conversion_fails(monkeypatch, tmp_path):
    monkeypatch.setattr(tts, "_piper_command", lambda: ["python", "-m", "piper"])
    output = tmp_path / "a.mp3"
    wav = tmp_path / "a.mp3.wav"

    def run(cmd, **kwargs):
        if cmd[0] == "ffmpeg":
            return subprocess.CompletedProcess(cmd, 1, stderr=b"conversion failed")
        wav.write_bytes(b"wav")
        return subprocess.CompletedProcess(cmd, 0)

    monkeypatch.setattr(subprocess, "run", run)
    with pytest.raises(RuntimeError, match="Piper conversion failed"):
        tts._tts_piper("hello", "voice", str(output))
    assert not wav.exists()


def test_piper_rejects_broken_wrapper(monkeypatch):
    import shutil

    monkeypatch.delenv("PIPER_PYTHON", raising=False)
    monkeypatch.setattr(shutil, "which", lambda name: "/usr/local/bin/" + name)
    monkeypatch.setattr(tts.os.path, "exists", lambda path: True)
    monkeypatch.setattr(subprocess, "run", lambda *args, **kwargs:
                        subprocess.CompletedProcess(args[0], 1))

    with pytest.raises(RuntimeError, match="no interpreter can import piper"):
        tts._piper_command()
