"""Copias consistentes de la base de datos (API de respaldo de SQLite)."""

from __future__ import annotations

import sqlite3
from datetime import UTC, datetime
from pathlib import Path

from ytm_dl.logging_setup import get_logger

log = get_logger("db.backup")

BACKUP_KEEP: int = 5


def backup_dir_for(db_path: Path | str) -> Path:
    """`<data>/backups` junto a la base de datos."""
    return Path(db_path).expanduser().parent / "backups"


def backup_database(
    db_path: Path | str,
    *,
    backup_dir: Path | None = None,
    version: int | None = None,
    keep: int = BACKUP_KEEP,
    now: datetime | None = None,
) -> Path | None:
    """Copia la BD con `sqlite3.Connection.backup` (nunca `cp`) y rota.

    Devuelve la ruta creada o `None` si la base aún no existe / está vacía.
    """
    source_path = Path(db_path).expanduser()
    if not source_path.exists() or source_path.stat().st_size == 0:
        return None
    moment = now or datetime.now(UTC)
    stamp = moment.strftime("%Y%m%d-%H%M%S")
    label = f"v{version}" if version is not None else "actual"
    target_dir = Path(backup_dir) if backup_dir is not None else backup_dir_for(source_path)
    target_dir.mkdir(parents=True, exist_ok=True)
    target = target_dir / f"ytm-dl-{label}-{stamp}.db"

    source = sqlite3.connect(str(source_path))
    try:
        destination = sqlite3.connect(str(target))
        try:
            with destination:
                source.backup(destination)
        finally:
            destination.close()
    finally:
        source.close()
    log.info("Copia de la base de datos: %s", target)
    prune_backups(target_dir, keep=keep)
    return target


def prune_backups(directory: Path, *, keep: int = BACKUP_KEEP) -> list[Path]:
    """Conserva las `keep` copias más recientes; devuelve las eliminadas."""
    if keep < 1:
        keep = 1
    backups = sorted(
        (path for path in Path(directory).glob("ytm-dl-v*-*.db") if path.is_file()),
        key=lambda path: path.stat().st_mtime,
    )
    removed: list[Path] = []
    for path in backups[:-keep] if len(backups) > keep else []:
        try:
            path.unlink()
            removed.append(path)
        except OSError as exc:  # pragma: no cover - permisos
            log.warning("No se pudo borrar la copia %s: %s", path, exc)
    return removed


def list_backups(directory: Path) -> list[Path]:
    return sorted(
        (path for path in Path(directory).glob("ytm-dl-v*-*.db") if path.is_file()),
        key=lambda path: path.stat().st_mtime,
        reverse=True,
    )


__all__ = [
    "BACKUP_KEEP",
    "backup_database",
    "backup_dir_for",
    "list_backups",
    "prune_backups",
]
