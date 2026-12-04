"""Tests for Phase 4: rotating file logs, SQLite log sink, and global exception hooks."""

from __future__ import annotations

import logging
from pathlib import Path
import sys
import threading

from app.database.queries import BatteryQueryRepository
from app.database.writer import DatabaseWriter
from app.utils.logging_setup import configure_logging, install_global_exception_hooks


def test_rotating_file_logging_and_sqlite_mirror(tmp_path: Path) -> None:
    logs_dir = tmp_path / "logs"
    db_path = tmp_path / "bw.db"
    backups_dir = tmp_path / "backups"

    writer = DatabaseWriter(db_path, backups_dir=backups_dir)
    writer.start()
    logger = None
    try:
        logger, file_handler, _ = configure_logging(
            logs_dir,
            db_write_log_fn=writer.write_log,
            logger_name="batterywatch_test_mirror",
            max_bytes=256,
            backup_count=2,
        )
        for i in range(12):
            logger.info("Log line %d: monitoring active and healthy", i)
        try:
            1 / 0
        except ZeroDivisionError:
            logger.exception("Simulated exception for log test")
        writer.flush()
    finally:
        if logger is not None:
            for h in list(logger.handlers):
                logger.removeHandler(h)
                h.close()
        writer.stop()

    log_files = list(logs_dir.glob("batterywatch.log*"))
    assert len(log_files) >= 2  # rotation triggered

    repo = BatteryQueryRepository(db_path)
    db_logs = repo.get_logs(limit=50)
    assert len(db_logs) >= 13
    assert any("Simulated exception" in row["message"] and row["exc_text"] for row in db_logs)


def test_global_exception_hooks_capture_without_crashing(tmp_path: Path) -> None:
    logs_dir = tmp_path / "logs"
    logger, _, _ = configure_logging(logs_dir, logger_name="batterywatch_test_hooks")
    seen: list[BaseException] = []
    prev_sys, prev_thr = install_global_exception_hooks(logger, on_unhandled=seen.append)
    try:
        try:
            raise RuntimeError("boom main")
        except RuntimeError as exc:
            sys.excepthook(type(exc), exc, exc.__traceback__)

        def bad_worker() -> None:
            raise ValueError("boom thread")

        t = threading.Thread(target=bad_worker, name="TestBadWorker")
        t.start()
        t.join()

        assert any(isinstance(e, RuntimeError) for e in seen)
        assert any(isinstance(e, ValueError) for e in seen)
    finally:
        sys.excepthook = prev_sys
        threading.excepthook = prev_thr
        for h in list(logger.handlers):
            logger.removeHandler(h)
            h.close()

    content = (logs_dir / "batterywatch.log").read_text(encoding="utf-8")
    assert "Unhandled main-thread exception" in content
    assert "TestBadWorker" in content
