import json
import shutil
import subprocess

import pytest
from bs4 import BeautifulSoup

import quiz as qz


def _ladder():
    return [{"level": lvl, "question": f"{lvl}?", "reference_answer": "Because.",
             "key_points": ["a", "b"], "misconceptions": ["x"], "hint": "h"}
            for lvl in qz.LEVELS]


def _quiz():
    return {
        "title": "T",
        "ideas": [{"idea": f"idea {i}", "ladder": _ladder()} for i in range(3)],
        "spoken_questions": [{"idea": i, "level": "core"} for i in range(3)],
        "outro": [{"speaker": "A", "text": "Wrap."},
                  {"speaker": "A", "text": "Questions."},
                  {"speaker": "B", "text": "Q1?", "pause_after": 5},
                  {"speaker": "A", "text": "Q2?", "pause_after": 5},
                  {"speaker": "B", "text": "Q3?", "pause_after": 5},
                  {"speaker": "A", "text": "Quiz page."},
                  {"speaker": "B", "text": "Thanks for listening."}],
    }


SCRIPT = [{"speaker": "AB"[i % 2], "text": f"Line {i}."} for i in range(10)]


def test_valid_quiz_accepts_good_shape():
    assert qz._valid_quiz(_quiz()) is None


def test_valid_quiz_rejects_bad_ladder_and_missing_pauses():
    q = _quiz()
    q["ideas"][1]["ladder"] = q["ideas"][1]["ladder"][::-1]
    assert "ladder" in qz._valid_quiz(q)
    q = _quiz()
    for s in q["outro"]:
        s.pop("pause_after", None)
    assert "pause" in qz._valid_quiz(q)


def test_generate_quiz_splices_outro_over_final_lines(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(qz, "llm_call", lambda *a, **k: _quiz())
    quiz, script = qz.generate_quiz(None, "m", SCRIPT, "source", final_count=3)
    assert "outro" not in quiz
    assert script[:7] == SCRIPT[:7]
    assert [s["text"] for s in script[7:]][-1] == "Thanks for listening."
    assert sum(1 for s in script if s.get("pause_after")) == 3


def test_generate_quiz_failure_keeps_script(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(qz, "llm_call", lambda *a, **k: {"ideas": []})
    quiz, script = qz.generate_quiz(None, "m", SCRIPT, "source")
    assert quiz is None and script is SCRIPT


@pytest.mark.parametrize("path,value", [
    (("ideas", 0, "ladder", 0), None),
    (("ideas", 0, "idea"), None),
    (("ideas", 0, "ladder", 0, "key_points"), [None]),
    (("ideas", 0, "ladder", 0, "misconceptions"), "A mistake."),
    (("ideas", 0, "ladder", 0, "hint"), ["A hint."]),
    (("spoken_questions", 0, "idea"), -1),
    (("spoken_questions", 0, "idea"), True),
    (("outro", 2, "pause_after"), "five"),
    (("outro", 2, "pause_after"), float("inf")),
    (("outro", 2, "pause_after"), -5),
])
def test_malformed_quiz_keeps_original_script(
        monkeypatch, tmp_path, path, value):
    monkeypatch.chdir(tmp_path)
    reply = _quiz()
    target = reply
    for key in path[:-1]:
        target = target[key]
    target[path[-1]] = value
    monkeypatch.setattr(qz, "llm_call", lambda *a, **k: reply)

    quiz, script = qz.generate_quiz(None, "m", SCRIPT, "source")

    assert quiz is None and script is SCRIPT


def test_quiz_without_idea_label_keeps_original_script(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    reply = _quiz()
    del reply["ideas"][0]["idea"]
    monkeypatch.setattr(qz, "llm_call", lambda *a, **k: reply)

    quiz, script = qz.generate_quiz(None, "m", SCRIPT, "source")

    assert quiz is None and script is SCRIPT


@pytest.mark.parametrize("items", [None, {}, "not a list"])
def test_bad_choice_response_leaves_quiz_open_ended(
        monkeypatch, tmp_path, items):
    monkeypatch.chdir(tmp_path)
    replies = iter([_quiz()] + [{"items": items}] * 3)
    monkeypatch.setattr(qz, "llm_call", lambda *a, **k: next(replies))

    quiz, script = qz.generate_quiz(None, "m", SCRIPT, "source")

    assert quiz is not None and script[:7] == SCRIPT[:7]
    assert all("choices" not in idea["ladder"][0] for idea in quiz["ideas"])
    assert len(qz.quiz_payload(quiz)["prompts"]) == 3


@pytest.mark.parametrize("stage", ["source_file", "choices"])
def test_quiz_setup_and_processing_errors_keep_script(
        monkeypatch, tmp_path, stage):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(qz, "llm_call", lambda *a, **k: _quiz())

    def fail(*a, **k):
        raise OSError("Quiz processing failed")

    if stage == "source_file":
        monkeypatch.setattr(qz.Path, "write_text", fail)
    else:
        monkeypatch.setattr(qz, "add_choices", fail)

    quiz, script = qz.generate_quiz(None, "m", SCRIPT, "source")

    assert quiz is None and script is SCRIPT


def test_grading_prompt_has_slot_and_cheat_sheet():
    p = qz.grading_prompt(_quiz(), 1, "stretch")
    assert qz.ANSWER_SLOT in p and "idea 1" in p and "key_points" in p
    assert "simpler" in p and "harder" in p


def _mc(**kw):
    q = {"question": "What is X?", "choices": ["right one", "wrong one a",
         "wrong b", "wrong c"], "answer": 0,
         "choice_feedback": ["yes", "no a", "no b", "no c"]}
    q.update(kw)
    return q


def test_choices_validation_rejects_giveaways():
    assert qz._choices_error(_mc()) is None
    assert "longest" in qz._choices_error(_mc(choices=[
        "a longer and carefully qualified answer", "no", "nah", "nope"]))
    assert "index" in qz._choices_error(_mc(answer=4))
    assert "duplicate" in qz._choices_error(_mc(choices=["a", "A", "b", "c"]))


def test_choices_reject_non_text_feedback():
    assert qz._choices_error(_mc(choice_feedback=[None, "no", "no", "no"]))


def test_accept_shuffles_stably_and_strips_bad_choices():
    good, bad = dict(_mc(), level="foundation"), _mc(answer=9)
    assert qz._accept_choices(good) is None
    assert good["choices"][good["answer"]] == "right one"
    assert good["choice_feedback"][good["answer"]] == "yes"
    assert qz._accept_choices(bad) and "choices" not in bad and "answer" not in bad
    again = _mc()
    qz._accept_choices(again)
    assert again["choices"] == good["choices"]


def test_add_choices_retries_then_fills_foundation_only(monkeypatch):
    quiz = _quiz(); quiz.pop("outro")
    good = {k: _mc()[k] for k in ("choices", "answer", "choice_feedback")}
    giveaway = dict(good, choices=["the long right answer", "a", "b", "c"])
    prompts = []

    def fake(_b, _m, prompt, **k):
        prompts.append(prompt)
        return {"items": [giveaway if len(prompts) == 1 else good] * 3}
    monkeypatch.setattr(qz, "llm_call", fake)
    qz.add_choices(None, "m", quiz)
    assert len(prompts) == 2 and "rejected" in prompts[1]
    for idea in quiz["ideas"]:
        f, c, s = idea["ladder"]
        assert f["choices"][f["answer"]] == "right one"
        assert "choices" not in c and "choices" not in s


def test_pointer_is_spoken_in_outro_instructions(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    seen = []
    monkeypatch.setattr(qz, "llm_call",
                        lambda _b, _m, prompt, **k: seen.append(prompt) or _quiz())
    qz.generate_quiz(None, "m", SCRIPT, "source", pointer="the page at example dot com")
    assert "the page at example dot com" in seen[0]


def test_quiz_payload_carries_prompts_per_level():
    q = _quiz(); q.pop("outro")
    p = qz.quiz_payload(q, "Ep")
    assert p["slot"] == qz.ANSWER_SLOT and len(p["prompts"]) == 3
    assert set(p["prompts"][0]) == set(qz.LEVELS)
    assert qz.ANSWER_SLOT in p["prompts"][2]["stretch"]
    assert "Ep" in p["prompts"][0]["core"]
    json.dumps(p)


def test_quiz_section_loads_url_and_starts_hidden():
    html = qz.quiz_section_html("https://x/episodes/a.quiz.json")
    assert 'fetch("https://x/episodes/a.quiz.json")' in html
    assert BeautifulSoup(html, "html.parser").select_one("#quiz").has_attr("hidden")
    assert "\x08" not in html
    assert qz.quiz_section_html("</script>").count("</script>") == 1


def test_episode_page_has_quiz_only_for_mp3(tmp_path):
    import rss
    base = {"title": "T", "date": "2026-12-01", "description": "<p>d</p>",
            "image_url": "", "srt_url": ""}
    eps = [dict(base, slug="new", audio_url="https://h/episodes/new-abc.mp3"),
           dict(base, slug="old", audio_url="https://h/episodes/old.m4a")]
    rss._generate_episode_pages(eps, "Show", tmp_path)
    new = (tmp_path / "episodes" / "new" / "index.html").read_text()
    old = (tmp_path / "episodes" / "old" / "index.html").read_text()
    assert 'fetch("https://h/episodes/new-abc.quiz.json")' in new
    assert "renderQuiz" not in old


@pytest.mark.parametrize("has_quiz", [False, True])
def test_episode_quiz_visibility_in_browser(tmp_path, has_quiz):
    import rss

    browser = next((path for name in (
        "google-chrome", "chromium", "chromium-browser")
        if (path := shutil.which(name))), None)
    if not browser:
        pytest.skip("Chrome or Chromium is required for the browser check")

    episode = {"title": "T", "date": "2026-12-01", "description": "<p>d</p>",
               "image_url": "", "srt_url": "", "slug": "fixture",
               "audio_url": "https://example.invalid/fixture.mp3"}
    rss._generate_episode_pages([episode], "Show", tmp_path)
    page = tmp_path / "episodes" / "fixture" / "index.html"
    quiz = _quiz()
    quiz.pop("outro")
    body = json.dumps(json.dumps(qz.quiz_payload(quiz))) if has_quiz else "null"
    fetch_stub = (
        "<script>window.fetch=()=>Promise.resolve(new Response("
        f"{body},{{status:{200 if has_quiz else 404}}}));</script>")
    probe = """<script>setTimeout(() => {
      const quiz = document.querySelector('#quiz');
      const probe = document.createElement('pre'); probe.id = 'quiz-probe';
      probe.textContent = JSON.stringify({display:getComputedStyle(quiz).display,
        cards:quiz.querySelectorAll('.qz-card').length});
      document.body.appendChild(probe);
    }, 100);</script>"""
    page.write_text(page.read_text().replace("<head>", "<head>" + fetch_stub)
                    .replace("</body>", probe + "</body>"))
    result = subprocess.run(
        [browser, "--headless=new", "--no-sandbox", "--disable-gpu",
         "--no-first-run", "--disable-background-networking",
         f"--user-data-dir={tmp_path / 'browser-profile'}",
         "--virtual-time-budget=1000", "--dump-dom", page.as_uri()],
        capture_output=True, text=True, check=True, timeout=30)
    dom = BeautifulSoup(result.stdout, "html.parser")
    state = json.loads(dom.select_one("#quiz-probe").text)

    assert (state["display"] != "none") is has_quiz
    assert state["cards"] == (3 if has_quiz else 0)


def test_publish_episode_uploads_quiz_sidecar(monkeypatch, tmp_path):
    import r2_upload
    audio = tmp_path / "2026-12-01-ep-abc123.mp3"
    audio.write_bytes(b"\0")
    (tmp_path / "2026-12-01-ep-abc123.quiz.json").write_text("{}")
    keys = []
    monkeypatch.setattr(r2_upload, "get_r2_client", lambda: None)
    monkeypatch.setattr(r2_upload, "upload_file",
                        lambda _c, path, key, **k: keys.append(key) or key)
    urls = r2_upload.publish_episode(str(audio))
    assert urls["quiz"].endswith("2026-12-01-ep-abc123.quiz.json")
    assert len(keys) == 2

