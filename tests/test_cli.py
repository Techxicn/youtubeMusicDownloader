"""Pruebas de la CLI: --version, config init/show, db init y códigos de salida."""

from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest

from ytm_dl import __version__
from ytm_dl.cli.main import main
from ytm_dl.config import config_path, db_path, load_config
from ytm_dl.db import SCHEMA_VERSION

EXPECTED_TABLES = {"tracks", "sources", "source_tracks", "suggestions", "dest_roots"}


def user_version(path: Path) -> int:
    conn = sqlite3.connect(path)
    try:
        return int(conn.execute("PRAGMA user_version").fetchone()[0])
    finally:
        conn.close()


class TestVersion:
    def test_version_flag(self, sandbox: Path, capsys: pytest.CaptureFixture[str]) -> None:
        with pytest.raises(SystemExit) as excinfo:
            main(["--version"])

        assert excinfo.value.code == 0
        assert capsys.readouterr().out.strip() == f"ytm-dl {__version__}"

    def test_version_matches_metadata(self) -> None:
        import importlib.metadata

        assert importlib.metadata.version("ytm-dl") == __version__


class TestConfigInit:
    def test_creates_file_under_xdg_config_home(
        self, sandbox: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        assert main(["config", "init"]) == 0

        output = capsys.readouterr().out
        target = sandbox / "config" / "ytm-dl" / "config.toml"
        assert target.exists()
        assert target == config_path()
        assert str(target) in output
        assert not (sandbox / "home" / ".config" / "ytm-dl").exists()

    def test_does_not_overwrite_without_force(
        self, sandbox: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        assert main(["config", "init"]) == 0
        original = config_path().read_text(encoding="utf-8")
        capsys.readouterr()

        assert main(["config", "init"]) == 1
        assert "--force" in capsys.readouterr().err
        assert config_path().read_text(encoding="utf-8") == original

    def test_force_overwrites(self, sandbox: Path, capsys: pytest.CaptureFixture[str]) -> None:
        config_path().parent.mkdir(parents=True)
        config_path().write_text("concurrency = 3\n", encoding="utf-8")

        assert main(["config", "init", "--force"]) == 0

        capsys.readouterr()
        assert load_config().config.concurrency == 2


class TestConfigShow:
    def test_without_file_uses_defaults(
        self, sandbox: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        assert main(["config", "show"]) == 0

        output = capsys.readouterr().out
        assert "no existe" in output
        assert "concurrency" in output
        assert "[defecto]" in output
        assert str(sandbox / "home" / "Music" / "ytm-dl") in output

    def test_marks_values_from_file(
        self, sandbox: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        config_path().parent.mkdir(parents=True)
        config_path().write_text("concurrency = 1\n", encoding="utf-8")

        assert main(["config", "show"]) == 0

        output = capsys.readouterr().out
        concurrency_line = next(line for line in output.splitlines() if "concurrency" in line)
        assert "1" in concurrency_line
        assert "[archivo]" in concurrency_line
        assert output.count("[archivo]") == 1

    def test_invalid_config_returns_error(
        self, sandbox: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        config_path().parent.mkdir(parents=True)
        config_path().write_text("concurrency = 9\n", encoding="utf-8")

        assert main(["config", "show"]) == 1
        assert "concurrency debe estar entre 1 y 3" in capsys.readouterr().err


class TestDbInit:
    def test_creates_schema_and_is_idempotent(
        self, sandbox: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        assert main(["db", "init"]) == 0
        first = capsys.readouterr().out
        path = sandbox / "data" / "ytm-dl" / "ytm-dl.db"

        assert path == db_path()
        assert path.exists()
        assert f"Esquema migrado de v0 a v{SCHEMA_VERSION}" in first
        assert user_version(path) == SCHEMA_VERSION

        conn = sqlite3.connect(path)
        try:
            tables = {
                row[0]
                for row in conn.execute(
                    "SELECT name FROM sqlite_master "
                    "WHERE type = 'table' AND name NOT LIKE 'sqlite_%'"
                )
            }
        finally:
            conn.close()
        assert tables == EXPECTED_TABLES

        assert main(["db", "init"]) == 0
        second = capsys.readouterr().out
        assert f"Esquema ya al día (v{SCHEMA_VERSION})" in second

        conn = sqlite3.connect(path)
        try:
            count = conn.execute("SELECT COUNT(*) FROM tracks").fetchone()[0]
        finally:
            conn.close()
        assert count == 0

    def test_db_init_creates_missing_directories(self, sandbox: Path) -> None:
        assert main(["db", "init"]) == 0
        assert db_path().parent.is_dir()

    def test_db_init_writes_to_the_log_file(self, sandbox: Path) -> None:
        assert main(["db", "init", "-v"]) == 0

        log_file = sandbox / "state" / "ytm-dl" / "logs" / "ytm-dl.log"
        content = log_file.read_text(encoding="utf-8")
        assert f"Esquema migrado de v0 a v{SCHEMA_VERSION}" in content
        assert "DEBUG" in content


class TestParser:
    def test_no_arguments_prints_help(
        self, sandbox: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        assert main([]) == 0
        assert "COMANDO" in capsys.readouterr().out

    def test_config_requires_an_action(self, sandbox: Path) -> None:
        with pytest.raises(SystemExit) as excinfo:
            main(["config"])
        assert excinfo.value.code == 2

    def test_unknown_command_fails(self, sandbox: Path) -> None:
        with pytest.raises(SystemExit) as excinfo:
            main(["inexistente"])
        assert excinfo.value.code == 2

    def test_verbosity_flags_accepted_before_and_after_command(self, sandbox: Path) -> None:
        assert main(["-v", "config", "show"]) == 0
        assert main(["config", "show", "-q"]) == 0
