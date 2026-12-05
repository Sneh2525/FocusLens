import asyncio
import sqlite3
import threading
import tkinter as tk

import httpx
import numpy as np
import pytest
import requests
from anthropic import APIError

import database
import importance_scoring
import local_reasoning
import main
import notifier
import task_unification
from desktop_ui import FocusLensWindow, sort_today_suggestions
from tray_app import _exit_app, exit_requested, paused


@pytest.fixture
def isolated_database(tmp_path, monkeypatch):
    monkeypatch.setattr(database, "DB_PATH", str(tmp_path / "focuslens.db"))
    database.init_db()
    return database


def test_session_grouping_merges_related_and_splits_unrelated(isolated_database, monkeypatch):
    vectors = iter(
        (
            np.array([1.0, 0.0], dtype=np.float32),
            np.array([1.0, 0.0], dtype=np.float32),
            np.array([0.0, 1.0], dtype=np.float32),
        )
    )
    monkeypatch.setattr(task_unification, "embed", lambda _text: next(vectors))
    unifier = task_unification.TaskUnifier()
    capture = {"app": "Code.exe", "title": "Editor", "text": "same task"}

    first_session = unifier.process_capture(capture)
    assert unifier.process_capture(capture) == first_session
    capture["text"] = "unrelated task"
    second_session = unifier.process_capture(capture)

    sessions = {session["id"]: session for session in isolated_database.get_dashboard_data()}
    assert second_session != first_session
    assert sessions[first_session]["ended_at"] is not None
    assert sessions[second_session]["ended_at"] is None


def test_importance_scores_and_priority_are_deterministic(monkeypatch):
    monkeypatch.setattr(importance_scoring, "_recent_flag_texts", [])
    first = importance_scoring.score_finding("Deadline is approaching", 1.0)
    repeat = importance_scoring.score_finding("Deadline is approaching", 1.0)

    assert first["urgency"] == pytest.approx(0.6)
    assert first["importance"] == pytest.approx(0.8)
    assert importance_scoring.classify_priority(first["importance"], first["urgency"]) == "action"
    assert repeat["novelty"] == 0.2


def test_today_ordering_uses_importance_then_urgency_and_defers():
    findings = [
        {"id": 1, "importance": 0.8, "urgency": 0.6, "created_at": 1},
        {"id": 2, "importance": 0.8, "urgency": 0.9, "created_at": 2},
        {"id": 3, "importance": 0.99, "urgency": 1.0, "deferred": 1},
        {"id": 4, "importance": None, "urgency": None},
    ]

    assert [item["id"] for item in sort_today_suggestions(findings)] == [2, 1, 4, 3]


def test_not_now_moves_only_suggestion_to_later(isolated_database):
    session_id = isolated_database.create_session(b"centroid")
    finding_id = isolated_database.add_finding(
        session_id, "local", "One suggestion to defer.", 0.7, 0.7, 0.6, 0.8,
        app_name="Code.exe",
    )
    try:
        root = tk.Tk()
    except tk.TclError as error:
        pytest.skip(f"Tk display unavailable: {error}")

    try:
        window = FocusLensWindow(root)
        root.update()
        assert window.hero_finding["id"] == finding_id
        window._defer_hero()
        root.update()
        assert window.hero_finding is None
        assert window.hero_empty_label.cget("text").startswith("No new suggestions")
        assert any(
            isinstance(child, tk.Frame)
            for child in window.later_rows_frame.winfo_children()
        )
        with isolated_database.get_conn() as connection:
            assert connection.execute(
                "SELECT deferred FROM findings WHERE id = ?", (finding_id,)
            ).fetchone()[0] == 1
    finally:
        root.destroy()


def test_finding_defaults_and_state_persist(isolated_database):
    session_id = isolated_database.create_session(b"centroid")
    finding_id = isolated_database.add_finding(
        session_id, "local", "Review this", 0.5, 0.5, 0.4, None,
        app_name="Code.exe", estimated_duration_minutes=0,
    )
    isolated_database.update_finding_state(finding_id, deferred=True)

    with isolated_database.get_conn() as connection:
        finding = dict(connection.execute(
            "SELECT * FROM findings WHERE id = ?", (finding_id,)
        ).fetchone())
    assert finding["importance"] == 0.0
    assert finding["estimated_duration_minutes"] == 1
    assert finding["source_apps"] == '["Code.exe"]'
    assert finding["deferred"] == 1
    assert finding["dismissed"] == finding["completed"] == 0


def test_legacy_database_migration_defaults_missing_columns(tmp_path, monkeypatch):
    path = tmp_path / "legacy.db"
    connection = sqlite3.connect(path)
    connection.executescript(
        """
        CREATE TABLE sessions (
            id INTEGER PRIMARY KEY, started_at REAL, ended_at REAL,
            summary TEXT, centroid_embedding BLOB
        );
        CREATE TABLE findings (
            id INTEGER PRIMARY KEY, session_id INTEGER, created_at REAL,
            source TEXT, text TEXT, novelty REAL, relevance REAL,
            urgency REAL, importance REAL, escalated INTEGER, notified INTEGER
        );
        INSERT INTO sessions VALUES (1, 1, NULL, NULL, NULL);
        INSERT INTO findings VALUES (1, 1, 1, 'local', 'old', NULL, NULL, NULL, NULL, 0, 0);
        """
    )
    connection.close()
    monkeypatch.setattr(database, "DB_PATH", str(path))

    database.init_db()
    with database.get_conn() as connection:
        finding = dict(connection.execute("SELECT * FROM findings WHERE id = 1").fetchone())
    assert finding["importance"] == 0.0
    assert finding["estimated_duration_minutes"] == 25
    assert finding["source_apps"] == "[]"
    assert finding["deferred"] == finding["dismissed"] == finding["completed"] == 0


def test_corrupt_database_is_preserved_and_recreated(tmp_path, monkeypatch):
    path = tmp_path / "focuslens.db"
    original_bytes = b"not a SQLite database"
    path.write_bytes(original_bytes)
    monkeypatch.setattr(database, "DB_PATH", str(path))

    database.init_db()

    backup = next((tmp_path / "_review").glob("*.corrupt"))
    assert backup.read_bytes() == original_bytes
    assert database.get_dashboard_data() == []


def test_dashboard_startup_creates_missing_database(tmp_path, monkeypatch):
    import database
    from dashboard.app import app, lifespan

    path = tmp_path / "new-user" / "focuslens.db"
    monkeypatch.setattr(database, "DB_PATH", str(path))
    async def exercise_lifespan():
        async with lifespan(app):
            assert path.is_file()
            assert database.get_dashboard_data() == []

    asyncio.run(exercise_lifespan())


def test_sensitivity_persists_and_mutes_nonurgent(isolated_database, monkeypatch):
    shown = []

    class FakeNotification:
        def __init__(self, **_kwargs):
            pass

        def show(self):
            shown.append(True)

    monkeypatch.setattr(notifier, "Notification", FakeNotification)
    monkeypatch.setattr(notifier, "_last_review_notification", 0.0)
    monkeypatch.setattr(notifier, "_mute_nonurgent_until", 0.0)
    isolated_database.set_alert_sensitivity("urgent")
    assert not notifier.notify("FocusLens", "FYI", priority="fyi")
    assert notifier.notify("FocusLens", "Urgent", priority="action")
    isolated_database.set_alert_sensitivity("everything")
    notifier.mute_nonurgent_for(60)
    assert not notifier.notify("FocusLens", "Review", priority="review")
    assert notifier.notify("FocusLens", "Urgent", priority="action")
    assert isolated_database.get_alert_sensitivity() == "everything"
    assert len(shown) == 2


def test_ollama_failure_and_malformed_response_set_runtime_status(isolated_database, monkeypatch):
    monkeypatch.setattr(
        local_reasoning.requests, "post",
        lambda *_args, **_kwargs: (_ for _ in ()).throw(
            requests.ConnectionError("offline")
        ),
    )
    result = local_reasoning.analyze_session("synthetic context")
    assert result["flag"] is None
    assert "Local model unavailable" in isolated_database.get_runtime_status("ollama")

    class EmptyResponse:
        def raise_for_status(self):
            return None

        def json(self):
            return {"response": ""}

    monkeypatch.setattr(local_reasoning.requests, "post", lambda *_args, **_kwargs: EmptyResponse())
    result = local_reasoning.analyze_session("synthetic context")
    assert result["flag"] is None
    assert "Local model unavailable" in result["summary"]
    assert "Local model unavailable" in isolated_database.get_runtime_status("ollama")


def test_ollama_structured_suggestion_is_returned_and_clears_status(
    isolated_database, monkeypatch
):
    request = {}

    class JsonResponse:
        def raise_for_status(self):
            return None

        def json(self):
            return {
                "response": (
                    '{"summary":"Editing the login form.",'
                    '"suggestion":"Add a test for invalid password handling."}'
                )
            }

    def post(url, **kwargs):
        request["url"] = url
        request.update(kwargs)
        return JsonResponse()

    isolated_database.set_runtime_status("ollama", "previous failure")
    monkeypatch.setattr(local_reasoning.requests, "post", post)
    monkeypatch.setattr(local_reasoning, "OLLAMA_TIMEOUT_SECONDS", 17)

    result = local_reasoning.analyze_session("Code.exe — login.py")

    assert result == {
        "summary": "Editing the login form.",
        "flag": "Add a test for invalid password handling.",
    }
    assert request["json"]["format"] == "json"
    assert request["timeout"] == 17
    assert isolated_database.get_runtime_status("ollama") == ""


def test_local_reasoning_accepts_legacy_flag_response():
    assert local_reasoning._parse_response(
        "Summary: Reviewing a deployment.\nFLAG: Check the migration before release."
    ) == {
        "summary": "Reviewing a deployment.",
        "flag": "Check the migration before release.",
    }


def test_cloud_failure_keeps_local_finding(isolated_database, monkeypatch):
    session_id = isolated_database.create_session(b"centroid")
    scores = {
        "novelty": 0.8, "relevance": 0.8, "urgency": 0.9,
        "importance": 0.95, "should_escalate": True,
    }

    class Unifier:
        def process_capture(self, _capture):
            return session_id

    api_error = APIError(
        "offline", httpx.Request("POST", "https://api.anthropic.com"), body=None
    )
    monkeypatch.setattr(main, "ANTHROPIC_API_KEY", "test-key")
    monkeypatch.setattr(main, "analyze_session", lambda _activity: {"summary": "summary", "flag": "local risk"})
    monkeypatch.setattr(main, "score_finding", lambda **_kwargs: scores)
    monkeypatch.setattr(main, "classify_priority", lambda *_args: "action")
    monkeypatch.setattr(main, "escalate", lambda *_args: (_ for _ in ()).throw(api_error))
    monkeypatch.setattr(main.notifier, "notify", lambda *_args, **_kwargs: False)

    main._process_capture(
        {"app": "Code.exe", "title": "test", "text": "synthetic"}, Unifier()
    )

    finding = isolated_database.get_dashboard_data()[0]["findings"][0]
    assert finding["text"] == "local risk"
    assert finding["source"] == "local" and finding["escalated"] == 0
    assert "Cloud unavailable" in isolated_database.get_runtime_status("cloud")


def test_missing_cloud_key_keeps_local_finding(isolated_database, monkeypatch):
    session_id = isolated_database.create_session(b"centroid")
    monkeypatch.setattr(main, "ANTHROPIC_API_KEY", "")
    monkeypatch.setattr(main, "analyze_session", lambda _activity: {"summary": "summary", "flag": "local risk"})
    monkeypatch.setattr(main, "score_finding", lambda **_kwargs: {
        "novelty": 0.8, "relevance": 0.8, "urgency": 0.9,
        "importance": 0.95, "should_escalate": True,
    })
    monkeypatch.setattr(main, "classify_priority", lambda *_args: "action")
    monkeypatch.setattr(main.notifier, "notify", lambda *_args, **_kwargs: False)

    class Unifier:
        def process_capture(self, _capture):
            return session_id

    main._process_capture(
        {"app": "Code.exe", "title": "test", "text": "synthetic"}, Unifier()
    )

    finding = isolated_database.get_dashboard_data()[0]["findings"][0]
    assert finding["text"] == "local risk" and finding["source"] == "local"
    assert "API key is not configured" in isolated_database.get_runtime_status("cloud")


def test_monitor_pauses_resumes_and_stops_without_new_worker(isolated_database, monkeypatch):
    stop_event = threading.Event()
    first_capture = threading.Event()
    calls = {"count": 0}
    was_paused = paused.is_set()

    class EmptyUnifier:
        def __init__(self):
            pass

    def capture():
        calls["count"] += 1
        first_capture.set()

    monkeypatch.setattr(main, "TaskUnifier", EmptyUnifier)
    monkeypatch.setattr(main.context_reader, "get_active_window_info", capture)
    monkeypatch.setattr(main, "POLL_INTERVAL_SECONDS", 0.01)
    paused.clear()
    try:
        worker = threading.Thread(target=main.main_loop, args=(stop_event,), daemon=True)
        worker.start()
        assert first_capture.wait(1)
        worker_id = worker.ident
        paused.set()
        count_while_paused = calls["count"]
        threading.Event().wait(0.05)
        assert calls["count"] == count_while_paused
        paused.clear()
        first_capture.clear()
        assert first_capture.wait(1)
        assert worker.ident == worker_id
        stop_event.set()
        worker.join(1)
        assert not worker.is_alive()
    finally:
        paused.clear()
        if was_paused:
            paused.set()


def test_tray_exit_requests_application_shutdown(monkeypatch):
    class FakeIcon:
        stopped = False

        def stop(self):
            self.stopped = True

    was_stopped = main.STOP_REQUESTED.is_set()
    was_exiting = exit_requested.is_set()
    icon = FakeIcon()
    main.STOP_REQUESTED.clear()
    exit_requested.clear()
    _exit_app(icon, None)
    try:
        assert icon.stopped
        assert main.STOP_REQUESTED.is_set()
        assert exit_requested.is_set()
    finally:
        if was_stopped:
            main.STOP_REQUESTED.set()
        else:
            main.STOP_REQUESTED.clear()
        if was_exiting:
            exit_requested.set()
        else:
            exit_requested.clear()


def test_unchanged_capture_retries_without_reembedding(isolated_database, monkeypatch):
    stop_event = threading.Event()
    capture_count = {"count": 0}
    unify_count = {"count": 0}
    analysis_count = {"count": 0}

    class Unifier:
        def process_capture(self, _capture):
            unify_count["count"] += 1
            return 7

    def capture():
        capture_count["count"] += 1
        return {"app": "Code.exe", "title": "Stable", "text": "Same content"}

    def analyze(_capture, _unifier, session_id):
        assert session_id == 7
        analysis_count["count"] += 1
        if analysis_count["count"] == 1:
            isolated_database.set_runtime_status("ollama", "offline")
        else:
            isolated_database.set_runtime_status("ollama", "")
            stop_event.set()

    was_paused = paused.is_set()
    paused.clear()
    monkeypatch.setattr(main, "TaskUnifier", Unifier)
    monkeypatch.setattr(main.context_reader, "get_active_window_info", capture)
    monkeypatch.setattr(main, "_process_capture", analyze)
    monkeypatch.setattr(main, "POLL_INTERVAL_SECONDS", 0.005)
    monkeypatch.setattr(main, "OLLAMA_RETRY_INTERVAL_SECONDS", 0.02)
    monkeypatch.setattr(main.time, "monotonic", __import__("time").monotonic)
    try:
        main.main_loop(stop_event)
    finally:
        if was_paused:
            paused.set()

    assert unify_count["count"] == 1
    assert analysis_count["count"] == 2
    assert capture_count["count"] > 1


def test_gui_builds_when_display_is_available(isolated_database):
    try:
        root = tk.Tk()
    except tk.TclError as error:
        pytest.skip(f"Tk display unavailable: {error}")

    try:
        window = FocusLensWindow(root)
        root.update()
        assert window.hero_empty_label.cget("text").startswith("Nothing to suggest yet.")
        for page_name in ("Sessions", "All findings", "Settings", "Today"):
            window.show_page(page_name)
            root.update()
            assert window.pages[page_name].winfo_ismapped()
    finally:
        root.destroy()