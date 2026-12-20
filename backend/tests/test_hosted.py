"""Hosted-deployment features: connecting Canvas from the app, background course loading,
account deletion, rate limits, free-tier switches and AI model fallback."""

from __future__ import annotations

import time

import httpx
import pytest

from app.core import ratelimit
from app.core.config import get_settings
from app.database.academic_repository import get_academic_repo
from app.database.resource_repository import ResourceRepository
from app.services.course_load_service import CourseLoadRepository, CourseLoadService
from tests.conftest import (
    COURSE,
    LECTURE_2,
    LECTURE_3,
    PASSWORD,
    STUDENT_A,
    STUDENT_B,
    auth_header,
    create_student,
    make_fake_mp4,
    make_pdf,
)


@pytest.fixture(autouse=True)
def _fresh_limits():
    ratelimit.reset()
    yield
    ratelimit.reset()


@pytest.fixture
def settings_env(monkeypatch):
    """Change settings for one test: settings_env(TRANSCRIBE_RECORDINGS="false")."""
    def apply(**env):
        for k, v in env.items():
            monkeypatch.setenv(k, v)
        get_settings.cache_clear()
    yield apply
    monkeypatch.undo()
    get_settings.cache_clear()


class FakeCanvas:
    """Stands in for CanvasClient: a valid token, one profile, two courses, one assignment."""

    def __init__(self, token, *a, **kw):
        self.token = token

    def profile(self):
        from app.services.canvas_service import CanvasAuthError

        if self.token != "good-canvas-token-123":
            raise CanvasAuthError("Invalid access token")
        return {"short_name": "Riya Sharma", "name": "Riya Sharma"}

    def courses(self):
        course_id = int(COURSE) if COURSE.isdigit() else COURSE
        return [{"id": course_id, "name": "Machine Learning", "course_code": "COSC2673",
                 "start_at": "2026-07-14T00:00:00Z", "end_at": "2026-11-20T00:00:00Z"},
                {"id": 999, "name": "Old Course", "course_code": "OLD100", "start_at": "2024-02-01T00:00:00Z"}]

    def assignments(self, course_id):
        return [{"id": 1, "name": "Assignment 2", "due_at": "2026-10-10T12:59:00Z"}] if course_id == COURSE else []


@pytest.fixture
def fake_canvas(monkeypatch):
    from app.api import courses as courses_api
    from app.services import canvas_service

    monkeypatch.setattr(courses_api, "CanvasClient", FakeCanvas)
    monkeypatch.setattr(canvas_service, "CanvasClient", FakeCanvas)
    return FakeCanvas


def _wait(user_id: str, course_id: str, timeout: float = 30) -> dict:
    end = time.time() + timeout
    while time.time() < end:
        st = CourseLoadService().status(user_id, course_id)
        if st["status"] not in ("queued", "running"):
            return st
        time.sleep(0.05)
    raise AssertionError(f"course load did not finish: {st}")


# ---------------------------------------------------------------------- connecting Canvas

def test_connect_canvas_stores_encrypted_token_and_syncs_courses(client, fake_canvas):
    create_student(STUDENT_A, f"s{STUDENT_A}@student.rmit.edu.au")
    r = client.post("/api/canvas/connect", json={"api_token": "good-canvas-token-123"}, headers=auth_header(STUDENT_A))
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["connected"] is True and body["canvas_name"] == "Riya Sharma"
    assert [c["code"] for c in body["courses"]] == ["COSC2673", "OLD100"]  # most recent first
    assert body["courses"][0]["load"]["status"] == "not_loaded"
    stored = get_academic_repo().get_user(STUDENT_A)["api_token"]
    assert stored.startswith("enc:v1:") and "good-canvas-token-123" not in stored
    assert "good-canvas-token-123" not in r.text


def test_connect_canvas_rejects_a_bad_token_without_saving_it(client, fake_canvas):
    create_student(STUDENT_A, f"s{STUDENT_A}@student.rmit.edu.au")
    r = client.post("/api/canvas/connect", json={"api_token": "wrong-token-000000"}, headers=auth_header(STUDENT_A))
    assert r.status_code == 400 and "didn't accept" in r.json()["detail"]
    assert get_academic_repo().get_user(STUDENT_A)["api_token"] is None
    assert client.get("/api/canvas/status", headers=auth_header(STUDENT_A)).json()["connected"] is False


def test_disconnect_forgets_the_token(client, fake_canvas):
    create_student(STUDENT_A, f"s{STUDENT_A}@student.rmit.edu.au")
    client.post("/api/canvas/connect", json={"api_token": "good-canvas-token-123"}, headers=auth_header(STUDENT_A))
    assert client.delete("/api/canvas", headers=auth_header(STUDENT_A)).json() == {"connected": False}
    assert get_academic_repo().get_user(STUDENT_A)["api_token"] is None


# ---------------------------------------------------------------------- loading a course

def _connected_student(client):
    create_student(STUDENT_A, f"s{STUDENT_A}@student.rmit.edu.au")
    r = client.post("/api/canvas/connect", json={"api_token": "good-canvas-token-123"}, headers=auth_header(STUDENT_A))
    assert r.status_code == 200, r.text


def test_load_course_runs_the_real_pipeline_on_downloaded_files(client, fake_canvas, monkeypatch, tmp_path):
    """sync_course_content is faked (no network); everything after the download is real."""
    from app.services import canvas_content

    folder = tmp_path / "canvas" / COURSE
    (folder / "lectures").mkdir(parents=True)
    make_pdf(folder / "lectures" / "Lecture 02 Regression.pdf", LECTURE_2)
    make_pdf(folder / "lectures" / "Lecture 03 Classification.pdf", LECTURE_3)

    def fake_sync(user_id, course_id, progress=None, **kw):
        progress("Downloaded lectures/Lecture 02 Regression.pdf")
        return {"folder": str(folder), "files_by_status": {"downloaded": 2, "skipped_video": 1}, "locked": 0,
                "external_tools": ["Echo360"]}

    monkeypatch.setattr(canvas_content, "sync_course_content", fake_sync)
    _connected_student(client)

    r = client.post(f"/api/courses/{COURSE}/load", headers=auth_header(STUDENT_A))
    assert r.status_code == 202 and r.json()["status"] in ("queued", "running", "completed")
    st = _wait(STUDENT_A, COURSE)
    assert st["status"] == "completed", st
    assert st["files_total"] == 2 and st["files_done"] == 2
    assert st["summary"]["processed"] == 2 and st["summary"]["recordings_skipped"] == 1
    assert st["summary"]["concepts"] and st["summary"]["concepts"] > 0

    # the course now appears with its materials, and the teaching flow can use it
    status = client.get("/api/canvas/status", headers=auth_header(STUDENT_A)).json()
    course = next(c for c in status["courses"] if c["course_id"] == COURSE)
    assert course["materials"] == 2 and course["load"]["status"] == "completed"
    subjects = client.get("/api/subjects", headers=auth_header(STUDENT_A)).json()["subjects"]
    assert any(str(s["id"]) == COURSE for s in subjects), subjects

    # loading again only re-reads changed files
    client.post(f"/api/courses/{COURSE}/load", headers=auth_header(STUDENT_A))
    again = _wait(STUDENT_A, COURSE)
    assert again["status"] == "completed" and again["summary"]["processed"] == 0 and again["summary"]["unchanged"] == 2


def test_load_course_reports_an_expired_canvas_token_clearly(client, fake_canvas, monkeypatch):
    from app.services import canvas_content
    from app.services.canvas_service import CanvasAuthError

    def expired(*a, **kw):
        raise CanvasAuthError("Invalid access token")

    monkeypatch.setattr(canvas_content, "sync_course_content", expired)
    _connected_student(client)
    client.post(f"/api/courses/{COURSE}/load", headers=auth_header(STUDENT_A))
    st = _wait(STUDENT_A, COURSE)
    assert st["status"] == "failed" and "access token" in st["error"]


def test_load_course_needs_enrolment_and_a_canvas_token(client, fake_canvas):
    _connected_student(client)
    assert client.post("/api/courses/555/load", headers=auth_header(STUDENT_A)).status_code == 403
    create_student(STUDENT_B, f"s{STUDENT_B}@student.rmit.edu.au")
    get_academic_repo().upsert_courses([{"course_id": COURSE, "user_id": STUDENT_B, "course_name": "ML"}])
    assert client.post(f"/api/courses/{COURSE}/load", headers=auth_header(STUDENT_B)).status_code == 409
    assert client.get(f"/api/courses/{COURSE}/load").status_code == 401


def test_a_restart_marks_unfinished_loads_as_interrupted():
    repo = CourseLoadRepository()
    repo.put(STUDENT_A, COURSE, status="running", stage="Reading your files")
    repo.put(STUDENT_B, COURSE, status="completed")
    assert repo.mark_interrupted() == 1
    assert repo.get(STUDENT_A, COURSE)["status"] == "interrupted"
    assert repo.get(STUDENT_B, COURSE)["status"] == "completed"


def test_remove_course_content(client, course):
    get_academic_repo().upsert_courses([{"course_id": COURSE, "user_id": STUDENT_A, "course_name": "ML"}])
    assert ResourceRepository().list(STUDENT_A, COURSE)
    r = client.delete(f"/api/courses/{COURSE}/content", headers=auth_header(STUDENT_A))
    assert r.status_code == 200 and r.json()["removed_files"] >= 2
    assert ResourceRepository().list(STUDENT_A, COURSE) == []
    assert ResourceRepository().list(STUDENT_B, COURSE)  # the other student's copy is untouched


# ---------------------------------------------------------------------- free-tier switches

def test_recordings_are_skipped_not_failed_when_transcription_is_off(settings_env, tmp_path):
    from app.services.embedding_service import HashEmbedder
    from app.services.ingestion_service import IngestionService
    from app.services.providers import LocalFolderProvider

    settings_env(TRANSCRIBE_RECORDINGS="false")
    create_student(STUDENT_A, f"s{STUDENT_A}@student.rmit.edu.au")
    make_pdf(tmp_path / "Lecture_2.pdf", LECTURE_2)
    make_fake_mp4(tmp_path / "Lecture_2.mp4")  # no captions next to it
    resources = LocalFolderProvider(tmp_path).discover(STUDENT_A, COURSE)
    report = IngestionService(embedder=HashEmbedder()).ingest(resources, build_graph=False)
    assert report.failed == {}
    assert any("Lecture" in t for t in report.skipped) and len(report.processed) == 1
    video = next(r for r in ResourceRepository().list(STUDENT_A, COURSE) if r.resource_type.value == "video")
    assert video.status.value == "skipped"


def test_signups_can_be_closed(client, settings_env):
    settings_env(ALLOW_SIGNUP="false")
    r = client.post("/signup", json={"name": "New Student", "email": "s3000001@student.rmit.edu.au",
                                     "password": "a-long-password"})
    assert r.status_code == 403


def test_login_is_rate_limited_per_ip(client, settings_env):
    settings_env(AUTH_RATE_PER_MINUTE="3")
    create_student(STUDENT_A, f"s{STUDENT_A}@student.rmit.edu.au")
    codes = [client.post("/login", json={"email": f"s{STUDENT_A}@student.rmit.edu.au", "password": "nope"}).status_code
             for _ in range(4)]
    assert codes == [401, 401, 401, 429]


# ---------------------------------------------------------------------- deleting an account

def test_delete_account_removes_everything_for_that_student_only(client, course):
    from app.database.db import get_db

    get_academic_repo().upsert_courses([{"course_id": COURSE, "user_id": STUDENT_A, "course_name": "ML"}])
    CourseLoadRepository().put(STUDENT_A, COURSE, status="completed")
    wrong = client.request("DELETE", "/me", json={"password": "wrong"}, headers=auth_header(STUDENT_A))
    assert wrong.status_code == 401

    r = client.request("DELETE", "/me", json={"password": PASSWORD}, headers=auth_header(STUDENT_A))
    assert r.status_code == 200, r.text
    db = get_db()
    for table in ("content_chunks", "lecture_resources", "kg_nodes", "kg_edges", "course_loads", '"Courses"', '"User"'):
        assert db.fetchone(f"SELECT COUNT(*) AS n FROM {table} WHERE user_id = ?", (STUDENT_A,))["n"] == 0, table
    assert get_academic_repo().get_user(STUDENT_B) is not None
    assert ResourceRepository().list(STUDENT_B, COURSE)


# ---------------------------------------------------------------------- AI model fallback

def _status_error(cls, code: int):
    req = httpx.Request("POST", "https://llm.example/v1/chat/completions")
    return cls("error", response=httpx.Response(code, request=req), body=None)


class _Msg:
    def __init__(self, content):
        self.message = type("M", (), {"content": content})


class _Resp:
    def __init__(self, content):
        self.choices = [_Msg(content)]


class FakeCompletions:
    def __init__(self, script):
        self.script = script  # model -> list of results/exceptions, consumed in order
        self.calls = []

    def create(self, model, **kw):
        self.calls.append((model, (kw.get("response_format") or {}).get("type")))
        outcome = self.script[model].pop(0)
        if isinstance(outcome, Exception):
            raise outcome
        return _Resp(outcome)


def _llm_with(script, settings_env, models):
    import openai

    from app.services.llm_service import OpenAICompatibleLLM

    settings_env(OPENAI_API_KEY="test", LLM_MODEL=models)
    llm = OpenAICompatibleLLM()
    fake = FakeCompletions(script)
    llm.client = type("C", (), {"chat": type("Ch", (), {"completions": fake})})()
    return llm, fake, openai


def test_llm_moves_to_the_next_model_when_one_is_rate_limited(settings_env):
    import openai

    llm, fake, _ = _llm_with({"big": [_status_error(openai.RateLimitError, 429)], "small": ["hello"]},
                             settings_env, "big, small")
    assert llm.complete("sys", "hi") == "hello"
    assert [m for m, _ in fake.calls] == ["big", "small"]
    # the rate-limited model rests for a while instead of failing every request
    fake.script["small"].append("again")
    assert llm.complete("sys", "hi") == "again" and fake.calls[-1][0] == "small"


def test_llm_json_falls_back_to_json_mode_when_strict_schema_is_unsupported(settings_env):
    import openai

    schema = {"type": "object", "properties": {"reply": {"type": "string"}}, "required": ["reply"]}
    llm, fake, _ = _llm_with({"m": [_status_error(openai.BadRequestError, 400), '```json\n{"reply": "ok"}\n```',
                                    '{"no_reply": 1}']}, settings_env, "m")
    assert llm.complete_json("sys", "u", schema, "turn") == {"reply": "ok"}
    assert [t for _, t in fake.calls] == ["json_schema", "json_object"]
    assert llm.complete_json("sys", "u", schema, "turn") is None  # missing required field -> discarded
    assert fake.calls[-1][1] == "json_object"  # remembers the model can't do strict schemas


def test_llm_json_returns_none_when_every_model_is_exhausted(settings_env):
    import openai

    llm, _, _ = _llm_with({"a": [_status_error(openai.RateLimitError, 429)],
                           "b": [_status_error(openai.RateLimitError, 429)]}, settings_env, "a,b")
    assert llm.complete_json("s", "u", {"type": "object", "required": []}, "x") is None


def test_any_random_fernet_secret_works(settings_env):
    from app.core.security import decrypt_secret, encrypt_secret

    settings_env(FERNET_KEY="kQ3+/render-generated-secret-not-in-fernet-format==")
    token = encrypt_secret("canvas-token-abc-123")
    assert token.startswith("enc:v1:") and decrypt_secret(token) == "canvas-token-abc-123"


def test_reasoning_effort_is_only_sent_to_reasoning_models(settings_env):
    seen = []

    class Recorder(FakeCompletions):
        def create(self, model, **kw):
            seen.append((model, kw.get("extra_body")))
            return _Resp("ok")

    from app.services.llm_service import OpenAICompatibleLLM

    settings_env(OPENAI_API_KEY="k", LLM_MODEL="openai/gpt-oss-120b", LLM_REASONING_EFFORT="low")
    llm = OpenAICompatibleLLM()
    llm.client = type("C", (), {"chat": type("Ch", (), {"completions": Recorder({})})})()
    llm.complete("s", "u")
    llm.models = ["qwen/qwen3.6-27b"]
    llm.complete("s", "u")
    assert seen == [("openai/gpt-oss-120b", {"reasoning_effort": "low"}), ("qwen/qwen3.6-27b", None)]
