"""
Deeper reasoning for findings that clear the importance threshold
(report 4.2, "Escalate to cloud"). This is the only module that ever
sends data off the device, and it only runs for the small fraction of
findings judged important enough.
"""
import logging

from anthropic import Anthropic

from config import ANTHROPIC_API_KEY, CLOUD_MODEL

_client = None
_logger = logging.getLogger(__name__)


def _get_client():
    global _client
    if _client is None:
        if not ANTHROPIC_API_KEY:
            raise RuntimeError("ANTHROPIC_API_KEY is not set — see .env.example")
        _client = Anthropic(api_key=ANTHROPIC_API_KEY, timeout=10.0, max_retries=0)
    return _client


PROMPT_TEMPLATE = """A background work-monitoring assistant flagged something
potentially important during a user's work session.

Session summary: {session_summary}
Flagged issue: {flag_text}

Write ONE short, specific, actionable suggestion (2-3 sentences max) telling
the user exactly what to do about this. Be concrete, not generic."""


def escalate(session_summary: str, flag_text: str) -> str:
    client = _get_client()
    message = client.messages.create(
        model=CLOUD_MODEL,
        max_tokens=200,
        messages=[{
            "role": "user",
            "content": PROMPT_TEMPLATE.format(
                session_summary=session_summary, flag_text=flag_text
            ),
        }],
    )
    if not message.content or not getattr(message.content[0], "text", "").strip():
        raise ValueError("Cloud model returned an empty response")
    return message.content[0].text.strip()
