"""
Cheap, continuous, on-device reasoning pass over a session (report 4.2,
"Local reasoning"). Talks to a local Ollama server — nothing here ever
leaves the machine.

Run `ollama pull llama3.2:3b` once before this will work.
"""
import json
import re

import requests

import database
from config import OLLAMA_URL, OLLAMA_MODEL, OLLAMA_TIMEOUT_SECONDS

PROMPT_TEMPLATE = """You are a background work-monitoring assistant.
Below is the activity captured from the user's current work session. It may
contain only an application name and window title, so do not assume you can
see document contents, code, or actions that are not explicitly shown.

Activity log:
{activity_log}

Return a JSON object with exactly these fields:
- "summary": a concise summary of the work, or an empty string if the
  activity does not reveal what the user is doing.
- "suggestion": one specific, practical next step supported by the activity,
  or null if there is no clearly useful action.

Make the suggestion actionable and refer to details actually present in the
activity. Do not invent risks, deadlines, errors, or unseen work, and do not
give generic productivity advice or repeat routine steps.
"""


def analyze_session(activity_log: str) -> dict:
    """
    Returns {"summary": str, "flag": str or None}
    Reports local model failures in runtime status and safely omits a
    suggestion rather than silently treating a bad response as valid.
    """
    prompt = PROMPT_TEMPLATE.format(activity_log=activity_log)
    try:
        response = requests.post(
            OLLAMA_URL,
            json={
                "model": OLLAMA_MODEL,
                "prompt": prompt,
                "stream": False,
                "format": "json",
            },
            timeout=OLLAMA_TIMEOUT_SECONDS,
        )
        response.raise_for_status()
        payload = response.json()
        if not isinstance(payload, dict):
            raise ValueError("Ollama returned an invalid response")
        raw_text = payload.get("response")
        if not isinstance(raw_text, str) or not raw_text.strip():
            raise ValueError("Ollama returned an empty response")
        result = _parse_response(raw_text)
    except (requests.RequestException, ValueError, TypeError) as error:
        message = f"Local model unavailable: {error}"
        database.set_runtime_status("ollama", message)
        return {"summary": message, "flag": None}

    database.set_runtime_status("ollama", "")
    return result


def _parse_response(raw_text: str) -> dict:
    try:
        payload = json.loads(raw_text)
    except json.JSONDecodeError:
        payload = None

    if payload is not None:
        if not isinstance(payload, dict):
            raise ValueError("Ollama response must be a JSON object")
        summary = payload.get("summary")
        suggestion = payload.get("suggestion")
        if not isinstance(summary, str):
            raise ValueError("Ollama response is missing a valid summary")
        if suggestion is not None and not isinstance(suggestion, str):
            raise ValueError("Ollama response contains an invalid suggestion")
        summary = summary.strip()
        flag = suggestion.strip() if suggestion else None
        if not summary:
            raise ValueError("Ollama response contains no summary")
        return {"summary": summary, "flag": flag or None}

    marker = re.search(
        r"\*{0,2}\s*(?:FLAG|SUGGESTION)\s*\*{0,2}\s*:",
        raw_text,
        re.IGNORECASE,
    )
    if marker:
        summary = raw_text[:marker.start()]
        value = raw_text[marker.end():].strip().strip("*_` ")
        value = re.sub(r"\s+", " ", value)
        flag = None if value.rstrip(".! ").lower() in {"none", "null"} else value
    else:
        raise ValueError("Ollama response did not contain a suggestion field")

    summary = re.sub(
        r"^\s*Here is the summary and suggestion:\s*", "", summary, flags=re.IGNORECASE
    )
    summary = re.sub(r"^\s*\*{0,2}Summary\*{0,2}\s*:\s*", "", summary, flags=re.IGNORECASE)
    summary = re.sub(r"\s+", " ", summary).strip()
    if not summary:
        raise ValueError("Ollama response contains no summary")
    return {"summary": summary, "flag": flag}
                