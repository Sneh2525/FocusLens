"""
Windows system tray icon (report 3.1): pause, resume, adjust sensitivity,
exit — without opening a full window.
"""
import logging
import threading

import pystray
from PIL import Image, ImageDraw

# Shared, thread-safe flag main.py's loop checks every iteration.
paused = threading.Event()
_stop_requested = threading.Event()
exit_requested = threading.Event()
_icon = None
_logger = logging.getLogger(__name__)


def _make_icon_image():
    img = Image.new("RGB", (64, 64), "white")
    draw = ImageDraw.Draw(img)
    draw.ellipse((8, 8, 56, 56), fill="#2563eb")
    return img


def _toggle_pause(icon, item):
    if paused.is_set():
        paused.clear()
    else:
        paused.set()


def _exit_app(icon, item):
    _stop_requested.set()
    exit_requested.set()
    try:
        import main

        main.request_stop()
    except ImportError:
        _logger.exception("Unable to request monitoring shutdown from tray")
    icon.stop()


def stop_tray():
    _stop_requested.set()
    if _icon is not None:
        _icon.stop()


def run_tray():
    """Call this from a background thread in main.py."""
    global _icon
    icon = pystray.Icon(
        "focuslens",
        _make_icon_image(),
        "FocusLens",
        menu=pystray.Menu(
            pystray.MenuItem(
                lambda item: "Resume" if paused.is_set() else "Pause",
                _toggle_pause,
            ),
            pystray.MenuItem("Open Dashboard", lambda icon, item: __import__("webbrowser").open(
                "http://127.0.0.1:8765"
            )),
            pystray.MenuItem("Exit", _exit_app),
        ),
    )
    _icon = icon
    try:
        if not _stop_requested.is_set():
            icon.run()
    except Exception:
        _logger.exception("System tray failed")
    finally:
        _icon = None
