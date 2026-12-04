"""SQLite connection helpers, integrity checks, corruption quarantine, and backups."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
import shutil
import sqlite3

from app.database.migrations import apply_migrations


@dataclass(slots=True)
class DatabaseStartupResult:
    """Outcome of database startup initialization, integrity check, and recovery."""

    db_path: Path
    schema_version: int
    integrity_ok: bool
    quarantined_path: Path | None = None
    restored_from_backup: Path | None = None
    backup_created: Path | None = None
    user_notice: str | None = None


def configure_connection(conn: sqlite3.Connection, readonly: bool = False) -> sqlite3.Connection:
    """Apply standard PRAGMAs and row factory to a SQLite connection."""
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON;")
    conn.execute("PRAGMA busy_timeout = 5000;")
    if not readonly:
        conn.execute("PRAGMA journal_mode = WAL;")
        conn.execute("PRAGMA synchronous = NORMAL;")
    else:
        conn.execute("PRAGMA query_only = ON;")
    return conn


def open_write_connection(db_path: Path) -> sqlite3.Connection:
    """Open the dedicated read-write SQLite connection for the writer thread."""
    db_path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(db_path), check_same_thread=False, timeout=10.0)
    return configure_connection(conn, readonly=False)


def open_readonly_connection(db_path: Path) -> sqlite3.Connection:
    """Open a separate read-only connection for UI, analytics, and export threads."""
    uri = f"file:{db_path.resolve().as_posix()}?mode=ro"
    conn = sqlite3.connect(uri, uri=True, check_same_thread=False, timeout=10.0)
    return configure_connection(conn, readonly=True)


def check_integrity(db_path: Path) -> tuple[bool, str]:
    """Run PRAGMA integrity_check on a SQLite file without modifying it."""
    if not db_path.exists():
        return True, "missing"
    try:
        conn = sqlite3.connect(str(db_path), timeout=5.0)
        try:
            rows = conn.execute("PRAGMA integrity_check;").fetchall()
            messages = [str(r[0]) for r in rows]
            if messages == ["ok"]:
                return True, "ok"
            return False, "; ".join(messages)
        finally:
            conn.close()
    except sqlite3.Error as exc:
        return False, str(exc)


def _quarantine_corrupt_db(db_path: Path) -> Path:
    """Move a corrupt DB (and its WAL/SHM sidecars) aside with a timestamped name."""
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    quarantined = db_path.with_name(f"{db_path.stem}.corrupt_{stamp}{db_path.suffix}")
    shutil.move(str(db_path), str(quarantined))
    for suffix in ("-wal", "-shm", "-journal"):
        sidecar = Path(f"{db_path}{suffix}")
        if sidecar.exists():
            shutil.move(str(sidecar), f"{quarantined}{suffix}")
    return quarantined


def list_backups(backups_dir: Path, db_stem: str = "batterywatch") -> list[Path]:
    """Return existing backup files sorted newest-first."""
    if not backups_dir.exists():
        return []
    candidates = sorted(
        backups_dir.glob(f"{db_stem}_backup_*.db"),
        key=lambda p: p.stat().st_mtime,
        reverse=True,
    )
    return candidates


def create_backup(db_path: Path, backups_dir: Path, max_backups: int = 10) -> Path | None:
    """Create a consistent SQLite online backup and prune oldest backups beyond max_backups."""
    if not db_path.exists():
        return None
    backups_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S_%fZ")
    backup_path = backups_dir / f"{db_path.stem}_backup_{stamp}.db"

    src = sqlite3.connect(str(db_path), timeout=10.0)
    dst = sqlite3.connect(str(backup_path), timeout=10.0)
    try:
        src.backup(dst)
        dst.commit()
    finally:
        dst.close()
        src.close()

    if max_backups > 0:
        existing = list_backups(backups_dir, db_stem=db_path.stem)
        for old in existing[max_backups:]:
            try:
                old.unlink()
            except OSError:
                pass
    return backup_path


def initialize_database_with_recovery(
    db_path: Path,
    backups_dir: Path,
    max_backups: int = 10,
) -> DatabaseStartupResult:
    """Verify integrity, recover from backup if corrupt, migrate, and create a startup backup."""
    db_path.parent.mkdir(parents=True, exist_ok=True)
    backups_dir.mkdir(parents=True, exist_ok=True)

    quarantined_path: Path | None = None
    restored_from: Path | None = None
    notice: str | None = None
    integrity_ok = True

    if db_path.exists():
        ok, detail = check_integrity(db_path)
        if not ok:
            integrity_ok = False
            quarantined_path = _quarantine_corrupt_db(db_path)
            for candidate in list_backups(backups_dir, db_stem=db_path.stem):
                b_ok, _ = check_integrity(candidate)
                if b_ok:
                    shutil.copy2(str(candidate), str(db_path))
                    restored_from = candidate
                    break
            if restored_from is not None:
                notice = (
                    f"Database integrity check failed ({detail}). Corrupt database was preserved at "
                    f"{quarantined_path.name} and restored from backup {restored_from.name}."
                )
            else:
                notice = (
                    f"Database integrity check failed ({detail}). Corrupt database was preserved at "
                    f"{quarantined_path.name} and a fresh database was created because no valid backup was found."
                )

    conn = open_write_connection(db_path)
    try:
        version = apply_migrations(conn)
    finally:
        conn.close()

    backup_created = create_backup(db_path, backups_dir, max_backups=max_backups)
    return DatabaseStartupResult(
        db_path=db_path,
        schema_version=version,
        integrity_ok=integrity_ok,
        quarantined_path=quarantined_path,
        restored_from_backup=restored_from,
        backup_created=backup_created,
        user_notice=notice,
    )
