"""Windows toast notifications for important findings.

Action-needed alerts are immediate; Review alerts are rate-limited. Other
findings remain available in the dashboard without interrupting the user.
"""
import logging
import threading
import time

import database

try:
    from winotify import Notification
except ImportError:
    Notification = None


_REVIEW_NOTIFICATION_INTERVAL_SECONDS = 5 * 60
_last_review_notification = 0.0
_mute_lock = threading.Lock()
_mute_nonurgent_until = 0.0
_logger = logging.getLogger(__name__)


def mute_nonurgent_for(seconds: int):
    global _mute_nonurgent_until
    with _mute_lock:
        _mute_nonurgent_until = max(
            _mute_nonurgent_until, time.monotonic() + max(0, seconds)
        )


def notify(title: str, message: str, priority: str = "action") -> bool:
    global _last_review_notification

    now = time.monotonic()
    sensitivity = database.get_alert_sensitivity()
    allowed_priorities = {
        "urgent": {"action"},
        "important": {"action", "review"},
        "everything": {"action", "review", "fyi"},
    }
    if priority not in allowed_priorities[sensitivity]:
        return False
    with _mute_lock:
        if priority != "action" and now < _mute_nonurgent_until:
            return False
    if (
        priority == "review"
        and now - _last_review_notification < _REVIEW_NOTIFICATION_INTERVAL_SECONDS
    ):
        return False
    if Notification is None:
        _logger.warning("Notification package unavailable; skipped alert: %s", title)
        return False
    try:
        Notification(
            app_id="FocusLens",
            title=title,
            msg=message,
            duration="short",
        ).show()
    except Exception:
        _logger.exception("Windows notification unavailable")
        return False

    if priority == "review":
        _last_review_notification = now
    return True
