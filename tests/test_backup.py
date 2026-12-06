"""Copias de la base de datos: manuales, automáticas y migración fallida."""

from __future__ import annotations

import sqlite3
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from ytm_dl.cli.main import main
from ytm_dl.db import SchemaError, apply_migrations, connect, initialize_database
from ytm_dl.db.backup import backup_database, list_backups
from ytm_dl.db.schema import MIGRATIONS, Migration


def make_v6(path: Path) -> None:
    conn = connect(path)
    try:
        apply_migrations(conn, MIGRATIONS[:6])
        conn.execute(
            "INSERT INTO tracks (video_id, title, status, created_at, updated_at) "
            "VALUES ('aaa11111111', 'Uno', 'done', '2026-01-01T00:00:00Z', '2026-01-01T00:00:00Z')"
        )
    finally:
        conn.close()


def test_backup_copies_rows_and_schema_version(tmp_path: Path) -> None:
    db = tmp_path / "ytm-dl.db"
    make_v6(db)

    target = backup_database(db, version=6, now=datetime(2026, 12, 6, 12, 0, tzinfo=UTC))

    assert target is not None and target.exists()
    assert target.parent.name == "backups"
    assert target.name.startswith("ytm-dl-v6-")
    copy = sqlite3.connect(target)
    try:
        assert copy.execute("PRAGMA user_version").fetchone()[0] == 6
        assert copy.execute("SELECT title FROM tracks").fetchone()[0] == "Uno"
    finally:
        copy.close()


def test_only_the_last_five_backups_are_kept(tmp_path: Path) -> None:
    db = tmp_path / "ytm-dl.db"
    make_v6(db)
    base = datetime(2026, 12, 6, 10, 0, tzinfo=UTC)

    created = [
        backup_database(db, version=6, now=base + timedelta(minutes=index)) for index in range(7)
    ]

    assert all(path is not None for path in created)
    kept = list_backups(tmp_path / "backups")
    assert len(kept) == 5
    assert created[0] not in kept and created[1] not in kept


def test_migrating_creates_a_backup_before_touching_the_schema(tmp_path: Path) -> None:
    db = tmp_path / "ytm-dl.db"
    make_v6(db)

    conn, before, after = initialize_database(db)
    try:
        assert (before, after) == (6, 7)
    finally:
        conn.close()

    backups = list_backups(tmp_path / "backups")
    assert len(backups) == 1
    assert backups[0].name.startswith("ytm-dl-v6-")


def test_failed_migration_keeps_the_original_database(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    db = tmp_path / "ytm-dl.db"
    make_v6(db)
    import ytm_dl.db as db_module

    def explode(_conn: sqlite3.Connection) -> None:
        raise SchemaError("migración rota a propósito")

    monkeypatch.setattr(db_module, "apply_migrations", explode)
    with pytest.raises(SchemaError, match="rota a propósito"):
        initialize_database(db)

    # La BD original sigue con datos y en v6; la copia previa existe.
    raw = sqlite3.connect(db)
    try:
        assert raw.execute("PRAGMA user_version").fetchone()[0] == 6
        assert raw.execute("SELECT title FROM tracks").fetchone()[0] == "Uno"
    finally:
        raw.close()
    assert len(list_backups(tmp_path / "backups")) == 1


def test_migration_rolls_back_when_a_statement_fails(tmp_path: Path) -> None:
    db = tmp_path / "ytm-dl.db"
    conn = connect(db)
    try:
        apply_migrations(conn, MIGRATIONS[:6])
        bad = Migration(
            version=99,
            description="falla a mitad",
            statements=(
                "ALTER TABLE tracks ADD COLUMN temporal TEXT",
                "ESTO NO ES SQL",
            ),
        )
        with pytest.raises(SchemaError, match="migración 99"):
            apply_migrations(conn, (*MIGRATIONS[:6], bad))
        version = conn.execute("PRAGMA user_version").fetchone()[0]
        assert version == 6
        columns = {row[1] for row in conn.execute("PRAGMA table_info(tracks)")}
        assert "temporal" not in columns
    finally:
        conn.close()


def test_db_backup_command(sandbox: Path, capsys: pytest.CaptureFixture[str]) -> None:
    from ytm_dl.config import db_path

    db_path().parent.mkdir(parents=True, exist_ok=True)
    make_v6(db_path())

    assert main(["db", "backup"]) == 0
    out = capsys.readouterr().out
    assert "Copia creada:" in out
    assert len(list_backups(db_path().parent / "backups")) == 1
