"""Configure FocusLens console and rotating file logging."""
import logging
from logging.handlers import RotatingFileHandler
from pathlib import Path

_configured = False


def configure_logging() -> None:
    global _configured
    root_logger = logging.getLogger()
    if _configured:
        return

    formatter = logging.Formatter(
        "%(asctime)s %(levelname)s %(name)s: %(message)s"
    )
    console_handler = logging.StreamHandler()
    console_handler.setFormatter(formatter)
    root_logger.addHandler(console_handler)
    root_logger.setLevel(logging.INFO)

    try:
        log_directory = Path(__file__).resolve().parent / "logs"
        log_directory.mkdir(parents=True, exist_ok=True)
        file_handler = RotatingFileHandler(
            log_directory / "focuslens.log",
            maxBytes=1_000_000,
            backupCount=3,
            encoding="utf-8",
        )
        file_handler.setFormatter(formatter)
        root_logger.addHandler(file_handler)
    except OSError:
        root_logger.exception("Unable to configure the rotating FocusLens log file")

    _configured = True