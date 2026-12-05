"""Launch the FocusLens desktop window, monitor, and system tray."""
import logging
import threading

import database
import main
from desktop_ui import run_desktop_ui
from logging_setup import configure_logging
from tray_app import run_tray, stop_tray

_logger = logging.getLogger(__name__)


if __name__ == "__main__":
    configure_logging()
    database.init_db()
    monitor_thread = threading.Thread(
        target=main.main_loop, daemon=True, name="focuslens-monitor"
    )
    tray_thread = threading.Thread(target=run_tray, daemon=True, name="focuslens-tray")
    monitor_thread.start()
    tray_thread.start()
    try:
        run_desktop_ui()
    finally:
        main.request_stop()
        stop_tray()
        monitor_thread.join(timeout=15)
        tray_thread.join(timeout=2)
        if monitor_thread.is_alive() or tray_thread.is_alive():
            _logger.warning("A FocusLens background thread did not stop before timeout")
