"""
Combines novelty + relevance + urgency into one importance score and
decides whether a local-reasoning flag deserves cloud escalation
(report 4.2, "Score importance").

This is intentionally simple heuristics for Phase-II v1 — the report
(Section 4.3) flags calibrating this against real usage as a key open
risk, so treat these functions as the place you'll swap in something
smarter (e.g. a learned scorer) once you have real logs to evaluate against.
"""
import time

from config import IMPORTANCE_THRESHOLD, IMPORTANCE_WEIGHTS, REVIEW_THRESHOLD

_recent_flag_texts: list[tuple[float, str]] = []  # (timestamp, text) for novelty check
_NOVELTY_WINDOW_SECONDS = 60 * 60 * 6  # 6 hours
_ACTION_NEEDED_URGENCY = 0.6


def classify_priority(importance: float, urgency: float) -> str:
    """Map a finding's scores to the dashboard's user-facing priority level."""
    if importance < REVIEW_THRESHOLD:
        return "fyi"
    if importance >= IMPORTANCE_THRESHOLD and urgency >= _ACTION_NEEDED_URGENCY:
        return "action"
    return "review"


def score_finding(flag_text: str, session_similarity_to_task: float) -> dict:
    novelty = _novelty_score(flag_text)
    relevance = session_similarity_to_task  # reuse task-unification similarity
    urgency = _urgency_score(flag_text)

    importance = (
        IMPORTANCE_WEIGHTS["novelty"] * novelty
        + IMPORTANCE_WEIGHTS["relevance"] * relevance
        + IMPORTANCE_WEIGHTS["urgency"] * urgency
    )

    return {
        "novelty": novelty,
        "relevance": relevance,
        "urgency": urgency,
        "importance": importance,
        "should_escalate": importance >= IMPORTANCE_THRESHOLD,
    }


def _novelty_score(flag_text: str) -> float:
    """1.0 if nothing similar was flagged recently, lower if it's a repeat."""
    now = time.time()
    _recent_flag_texts[:] = [
        (t, txt) for (t, txt) in _recent_flag_texts if now - t < _NOVELTY_WINDOW_SECONDS
    ]
    for _, txt in _recent_flag_texts:
        if txt.strip().lower() == flag_text.strip().lower():
            _recent_flag_texts.append((now, flag_text))
            return 0.2
    _recent_flag_texts.append((now, flag_text))
    return 1.0


def _urgency_score(flag_text: str) -> float:
    """Cheap keyword heuristic — replace with something smarter later."""
    urgent_keywords = ["deadline", "deprecated", "breaking", "urgent", "expired", "vulnerability"]
    text_lower = flag_text.lower()
    hits = sum(1 for kw in urgent_keywords if kw in text_lower)
    return min(1.0, 0.4 + 0.2 * hits)
