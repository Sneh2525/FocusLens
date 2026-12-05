"""
Orchestrates the full FocusLens loop (report Fig. 2 / Section 4.2):
  read context -> unify tasks -> local reasoning -> score importance
  -> [maybe] escalate to cloud -> notify + log

Run this alongside the dashboard (separate process):
    uvicorn dashboard.app:app --host 127.0.0.1 --port 8765
"""
import logging
import threading
import time

from anthropic import APIError

import context_reader
import database
import notifier
from cloud_escalation import escalate
from config import (
    ANTHROPIC_API_KEY,
    OLLAMA_RETRY_INTERVAL_SECONDS,
    POLL_INTERVAL_SECONDS,
)
from importance_scoring import classify_priority, score_finding
from local_reasoning import analyze_session
from task_unification import TaskUnifier
from tray_app import paused, run_tray

STOP_REQUESTED = threading.Event()
_logger = logging.getLogger(__name__)
_unifier: "TaskUnifier | None" = None


def request_stop():
    """Signal the monitoring worker to stop after its current call."""
    STOP_REQUESTED.set()


def reset_session():
    """Close the active session so the next capture starts a fresh one."""
    if _unifier is not None:
        _unifier.reset_session()
        _logger.info("Session reset by user")


def _process_capture(capture, unifier, session_id=None):
    if session_id is None:
        session_id = unifier.process_capture(capture)
    activity_log = f'{capture["app"]} — {capture["title"]}: {capture["text"]}'
    result = analyze_session(activity_log)
    if not result["flag"]:
        return session_id

    scores = score_finding(
        flag_text=result["flag"],
        session_similarity_to_task=1.0,
    )
    finding_text = result["flag"]
    source = "local"
    escalated = False

    if scores["should_escalate"]:
        if ANTHROPIC_API_KEY:
            try:
                finding_text = escalate(result["summary"], finding_text)
                source = "cloud"
                escalated = True
                database.set_runtime_status("cloud", "")
            except (APIError, RuntimeError, TypeError, ValueError) as error:
                _logger.exception("Cloud escalation failed; keeping the local finding")
                database.set_runtime_status("cloud", f"Cloud unavailable; using local result: {error}")
        else:
            database.set_runtime_status(
                "cloud", "Cloud unavailable: API key is not configured; using local results."
            )

    priority = classify_priority(scores["importance"], scores["urgency"])
    notified = notifier.notify("FocusLens", finding_text, priority=priority)
    database.add_finding(
        session_id=session_id,
        source=source,
        text=finding_text,
        novelty=scores["novelty"],
        relevance=scores["relevance"],
        urgency=scores["urgency"],
        importance=scores["importance"],
        escalated=escalated,
        notified=notified,
        app_name=capture.get("app", "Unknown app"),
    )
    return session_id


def main_loop(stop_event=None):
    """Capture and analyze active-window context until stopped."""
    global _unifier
    stop_event = stop_event or STOP_REQUESTED
    database.init_db()
    unifier = TaskUnifier()
    _unifier = unifier
    previous_capture = None
    previous_session_id = None
    last_ollama_attempt = 0.0

    _logger.info("FocusLens monitoring loop started")

    while not stop_event.is_set():
        if paused.is_set():
            stop_event.wait(POLL_INTERVAL_SECONDS)
            continue
        try:
            capture = context_reader.get_active_window_info()
        except (RuntimeError, OSError) as error:
            _logger.exception("Capture unavailable")
            database.set_runtime_status("capture", f"Capture unavailable: {error}")
            stop_event.wait(POLL_INTERVAL_SECONDS)
            continue

        database.set_runtime_status("capture", "")
        if capture:
            signature = (capture.get("app"), capture.get("title"), capture.get("text"))
            context_changed = signature != previous_capture
            ollama_unavailable = bool(database.get_runtime_status("ollama"))
            retry_due = (
                ollama_unavailable
                and time.monotonic() - last_ollama_attempt
                >= OLLAMA_RETRY_INTERVAL_SECONDS
            )
            if context_changed:
                try:
                    previous_session_id = unifier.process_capture(capture)
                except Exception:
                    _logger.exception("Unable to unify foreground activity")
                    database.set_runtime_status(
                        "monitoring", "An activity update failed; monitoring will retry."
                    )
                    stop_event.wait(POLL_INTERVAL_SECONDS)
                    continue
                previous_capture = signature

            if context_changed or retry_due:
                if ollama_unavailable:
                    last_ollama_attempt = time.monotonic()
                try:
                    _process_capture(capture, unifier, previous_session_id)
                except Exception:
                    _logger.exception("Unable to process foreground activity")
                    database.set_runtime_status(
                        "monitoring", "An activity update failed; monitoring will retry."
                    )
                else:
                    database.set_runtime_status("monitoring", "")
        stop_event.wait(POLL_INTERVAL_SECONDS)

    _logger.info("FocusLens monitoring loop stopped")


if __name__ == "__main__":
    from logging_setup import configure_logging

    configure_logging()
    tray_thread = threading.Thread(target=run_tray, daemon=True, name="focuslens-tray")
    tray_thread.start()
    main_loop()
