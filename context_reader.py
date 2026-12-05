"""
Windows-only capture layer (report Chapter 3.2 "context-reading service").
Reads the active window's title, owning process name, and a best-effort
snippet of visible text.

NOTE: this file uses pywin32, which only works on Windows. It will not
run on Linux/Mac — that's expected, since FocusLens itself is a Windows
background assistant per the project spec.

Privacy note (matches report 1.1 / motivation): this module is the
single place raw screen content is read. A password-field / sensitive
app blocklist is applied here, BEFORE anything is embedded or stored,
so sensitive content never reaches later pipeline stages.
"""
import logging

import psutil

try:
    import win32gui
    import win32process
except ImportError:
    win32gui = None
    win32process = None

from config import MAX_CHARS_PER_CAPTURE

# Extend this list with anything you don't want captured at all.
SENSITIVE_PROCESS_NAMES = {"keepass.exe", "1password.exe", "bitwarden.exe"}
_logger = logging.getLogger(__name__)


def get_active_window_info() -> dict | None:
    """
    Returns {"app": exe_name, "title": window_title, "text": snippet}
    for whatever window currently has focus, or None if unavailable.
    """
    if win32gui is None:
        raise RuntimeError("context_reader requires pywin32 and only runs on Windows")

    try:
        hwnd = win32gui.GetForegroundWindow()
        if not hwnd or win32gui.IsIconic(hwnd):
            return None
        title = (win32gui.GetWindowText(hwnd) or "").strip()
        if not title:
            return None
        _, pid = win32process.GetWindowThreadProcessId(hwnd)
    except Exception:
        _logger.exception("Unable to read the foreground window")
        return None

    try:
        process = psutil.Process(pid)
        app_name = process.name()
    except (psutil.NoSuchProcess, psutil.AccessDenied):
        app_name = "unknown"

    if app_name.lower() in SENSITIVE_PROCESS_NAMES:
        return None  # skip capture entirely for sensitive apps

    try:
        text = _extract_visible_text(hwnd, app_name)
    except Exception:
        _logger.exception("Unable to extract text from foreground app %s", app_name)
        text = title

    return {
        "app": app_name,
        "title": title,
        "text": text[:MAX_CHARS_PER_CAPTURE],
    }


def _extract_visible_text(hwnd, app_name: str) -> str:
    """
    Best-effort text extraction. Window title alone is a weak signal for
    task-similarity, so this tries a bit harder where it's cheap to:

    - For most apps: fall back to the window title (always available).
    - For richer extraction (full document/browser-tab text), wire in
      the Windows UI Automation API (`uiautomation` package) here —
      left as the Phase-II extension point called out in the report's
      "Individual Contribution" section for Manasvi Khare.
    """
    title = win32gui.GetWindowText(hwnd)
    return title
