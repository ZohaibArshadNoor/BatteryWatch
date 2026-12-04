"""Application logging setup: rotating file logs, SQLite mirror, and global exception hooks."""

from __future__ import annotations

import logging
from logging.handlers import RotatingFileHandler
from pathlib import Path
import sys
import threading
import traceback
from typing import Callable


class SQLiteLogHandler(logging.Handler):
    """Forwards important log records to DatabaseWriter.write_log without recursion."""

    def __init__(
        self,
        write_log_fn: Callable[[str, str, str, str | None], None],
        level: int = logging.INFO,
    ) -> None:
        super().__init__(level=level)
        self._write_log_fn = write_log_fn
        self._local = threading.local()

    def emit(self, record: logging.LogRecord) -> None:
        if getattr(self._local, "in_emit", False):
            return
        self._local.in_emit = True
        try:
            exc_text = None
            if record.exc_info:
                exc_text = "".join(traceback.format_exception(*record.exc_info))
            self._write_log_fn(
                record.levelname,
                record.name,
                record.getMessage(),
                exc_text,
            )
        except Exception:
            # Never allow DB log mirroring to crash logging or monitoring.
            pass
        finally:
            self._local.in_emit = False


def configure_logging(
    logs_dir: Path,
    db_write_log_fn: Callable[[str, str, str, str | None], None] | None = None,
    logger_name: str = "batterywatch",
    max_bytes: int = 2 * 1024 * 1024,
    backup_count: int = 5,
    level: int = logging.INFO,
) -> tuple[logging.Logger, RotatingFileHandler, SQLiteLogHandler | None]:
    """Configure rotating file logging and optional SQLite mirroring on a logger."""
    logs_dir.mkdir(parents=True, exist_ok=True)
    logger = logging.getLogger(logger_name)
    logger.setLevel(level)
    logger.propagate = False

    # Close and clear existing handlers so repeated setup in tests/restarts stays clean.
    for existing in list(logger.handlers):
        logger.removeHandler(existing)
        try:
            existing.close()
        except Exception:
            pass

    fmt = logging.Formatter(
        fmt="%(asctime)s [%(levelname)s] %(name)s (%(threadName)s): %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
    )

    log_file = logs_dir / "batterywatch.log"
    file_handler = RotatingFileHandler(
        log_file,
        maxBytes=max_bytes,
        backupCount=backup_count,
        encoding="utf-8",
    )
    file_handler.setLevel(level)
    file_handler.setFormatter(fmt)
    logger.addHandler(file_handler)

    db_handler: SQLiteLogHandler | None = None
    if db_write_log_fn is not None:
        db_handler = SQLiteLogHandler(db_write_log_fn, level=logging.INFO)
        logger.addHandler(db_handler)

    return logger, file_handler, db_handler


def install_global_exception_hooks(
    logger: logging.Logger,
    on_unhandled: Callable[[BaseException], None] | None = None,
) -> tuple[Callable, Callable]:
    """Install sys.excepthook and threading.excepthook to log unhandled errors without crashing."""
    prev_sys_hook = sys.excepthook
    prev_thread_hook = threading.excepthook

    def _sys_hook(exc_type, exc_value, exc_tb) -> None:
        if issubclass(exc_type, KeyboardInterrupt):
            prev_sys_hook(exc_type, exc_value, exc_tb)
            return
        logger.critical("Unhandled main-thread exception", exc_info=(exc_type, exc_value, exc_tb))
        if on_unhandled is not None:
            try:
                on_unhandled(exc_value)
            except Exception:
                pass

    def _thread_hook(args: threading.ExceptHookArgs) -> None:
        thread_name = args.thread.name if args.thread else "unknown"
        logger.critical(
            "Unhandled exception in thread %s",
            thread_name,
            exc_info=(args.exc_type, args.exc_value, args.exc_traceback),
        )
        if on_unhandled is not None and args.exc_value is not None:
            try:
                on_unhandled(args.exc_value)
            except Exception:
                pass

    sys.excepthook = _sys_hook
    threading.excepthook = _thread_hook
    return prev_sys_hook, prev_thread_hook
