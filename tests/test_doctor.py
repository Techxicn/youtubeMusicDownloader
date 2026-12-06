"""Pruebas de `ytm-dl doctor` con ffmpeg simulado (sin red ni binarios reales)."""

from __future__ import annotations

import importlib.metadata
import sqlite3
from collections.abc import Callable
from pathlib import Path

import pytest

from ytm_dl.cli.doctor import CheckResult, collect_checks, has_libopus
from ytm_dl.cli.main import main
from ytm_dl.config import Config, db_path
from ytm_dl.db import SCHEMA_VERSION, initialize_database

FFMPEG_OK = (
    "#!/bin/sh\n"
    'case "$*" in\n'
    '  *-version*) echo "ffmpeg version 6.1.1 Copyright (c) 2000-2024 FFmpeg" ;;\n'
    "  *-codecs*)\n"
    "    printf 'Codecs:\\n'\n"
    "    printf ' DEAIL. opus  Opus (decoders: opus libopus) '\n"
    "    printf '(encoders: opus libopus)\\n'\n"
    "    ;;\n"
    '  *) echo "argumentos inesperados: $*"; exit 2 ;;\n'
    "esac\n"
)

FFMPEG_WITHOUT_LIBOPUS = (
    "#!/bin/sh\n"
    'case "$*" in\n'
    '  *-version*) echo "ffmpeg version 5.1.4 Copyright (c) 2000-2023 FFmpeg" ;;\n'
    "  *-codecs*)\n"
    "    printf 'Codecs:\\n'\n"
    "    printf ' D.AIL. opus  Opus (decoders: opus ) '\n"
    "    printf '(encoders: opus )\\n'\n"
    "    ;;\n"
    "  *) exit 2 ;;\n"
    "esac\n"
)

FFPROBE_OK = (
    "#!/bin/sh\n"
    'case "$*" in\n'
    '  *-version*) echo "ffprobe version 6.1.1 Copyright (c) 2007-2024 FFmpeg" ;;\n'
    "  *) exit 2 ;;\n"
    "esac\n"
)

FFMPEG_BROKEN = """#!/bin/sh
echo "ffmpeg: error de biblioteca compartida" >&2
exit 127
"""

DENO_OK = """#!/bin/sh
echo "deno 2.5.0 (stable, release, x86_64-unknown-linux-gnu)"
"""

NODE_OK = """#!/bin/sh
echo "v24.12.0"
"""


@pytest.fixture
def fake_bin(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Callable[[str, str], Path]:
    """PATH con solo binarios falsos; ninguna prueba ejecuta el ffmpeg real."""
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    monkeypatch.setenv("PATH", str(bin_dir))

    def install(name: str, script: str) -> Path:
        target = bin_dir / name
        target.write_text(script, encoding="utf-8")
        target.chmod(0o755)
        return target

    return install


def fake_package_version(name: str) -> str:
    versions = {
        "yt-dlp": "2025.11.01",
        "ytmusicapi": "1.11.0",
        "mutagen": "1.47.0",
        "Pillow": "11.3.0",
    }
    if name not in versions:
        raise importlib.metadata.PackageNotFoundError(name)
    return versions[name]


def by_name(checks: list[CheckResult]) -> dict[str, CheckResult]:
    return {check.name: check for check in checks}


class TestLibopusParsing:
    def test_modern_inline_encoder_list(self) -> None:
        output = "Codecs:\n D.AIL. opus  Opus (decoders: opus libopus ) (encoders: libopus )\n"
        assert has_libopus(output) is True

    def test_legacy_standalone_line(self) -> None:
        # Formato antiguo: el códec aparece como línea propia con banderas DEAIL.
        assert has_libopus("Codecs:\n DEAIL. libopus   libopus Opus (codec libopus)\n") is True

    def test_encoder_flag_required(self) -> None:
        # Solo decodificación: el segundo carácter de las banderas no es 'E'.
        assert has_libopus("Codecs:\n D....D libopus   libopus Opus\n") is False

    def test_missing_libopus(self) -> None:
        assert has_libopus("Codecs:\n A....D opus  Opus (encoders: opus )\n") is False

    def test_decoder_only_mention(self) -> None:
        assert has_libopus("Codecs:\n D.AIL. opus  Opus (decoders: opus libopus )\n") is False


class TestFfmpegChecks:
    def test_all_good(
        self, fake_bin: Callable[[str, str], Path], music_dir: Path, tmp_path: Path
    ) -> None:
        fake_bin("ffmpeg", FFMPEG_OK)
        fake_bin("ffprobe", FFPROBE_OK)
        fake_bin("deno", DENO_OK)
        database = tmp_path / "data" / "ytm-dl" / "ytm-dl.db"
        initialize_database(database)[0].close()

        checks = by_name(
            collect_checks(
                config=Config(music_dir=music_dir),
                database=database,
                package_version=fake_package_version,
            )
        )

        assert checks["ffmpeg"].ok is True
        assert "6.1.1" in checks["ffmpeg"].detail
        assert str(tmp_path / "bin" / "ffmpeg") in checks["ffmpeg"].detail
        assert checks["ffprobe"].ok is True
        assert checks["ffmpeg libopus"].ok is True
        assert checks["Python"].ok is True
        assert checks["directorio de música"].ok is True
        assert checks["base de datos"].ok is True
        assert all(check.ok or check.optional for check in checks.values()), checks

    def test_ffmpeg_missing(self, fake_bin: Callable[[str, str], Path], music_dir: Path) -> None:
        fake_bin("ffprobe", FFPROBE_OK)

        checks = by_name(
            collect_checks(
                config=Config(music_dir=music_dir),
                package_version=fake_package_version,
            )
        )

        assert checks["ffmpeg"].ok is False
        assert "no se encontró en PATH" in checks["ffmpeg"].detail
        assert "rpmfusion" in (checks["ffmpeg"].hint or "")
        assert checks["ffmpeg libopus"].ok is False
        assert "falta ffmpeg" in checks["ffmpeg libopus"].detail

    def test_ffmpeg_without_libopus(
        self, fake_bin: Callable[[str, str], Path], music_dir: Path
    ) -> None:
        fake_bin("ffmpeg", FFMPEG_WITHOUT_LIBOPUS)
        fake_bin("ffprobe", FFPROBE_OK)

        checks = by_name(
            collect_checks(
                config=Config(music_dir=music_dir),
                package_version=fake_package_version,
            )
        )

        assert checks["ffmpeg"].ok is True
        assert checks["ffmpeg libopus"].ok is False
        assert "swap ffmpeg-free ffmpeg" in (checks["ffmpeg libopus"].hint or "")

    def test_ffmpeg_that_cannot_run(
        self, fake_bin: Callable[[str, str], Path], music_dir: Path
    ) -> None:
        fake_bin("ffmpeg", FFMPEG_BROKEN)

        checks = by_name(
            collect_checks(
                config=Config(music_dir=music_dir),
                package_version=fake_package_version,
            )
        )

        assert checks["ffmpeg"].ok is False
        assert "código 127" in checks["ffmpeg"].detail


class TestJsRuntime:
    def test_deno_is_preferred(self, fake_bin: Callable[[str, str], Path], music_dir: Path) -> None:
        fake_bin("deno", DENO_OK)
        fake_bin("node", NODE_OK)

        checks = by_name(
            collect_checks(config=Config(music_dir=music_dir), package_version=fake_package_version)
        )

        runtime = checks["runtime JavaScript (yt-dlp)"]
        assert runtime.ok is True
        assert runtime.detail.startswith("deno 2.5.0")

    def test_node_is_accepted_as_alternative(
        self, fake_bin: Callable[[str, str], Path], music_dir: Path
    ) -> None:
        fake_bin("node", NODE_OK)

        checks = by_name(
            collect_checks(config=Config(music_dir=music_dir), package_version=fake_package_version)
        )

        runtime = checks["runtime JavaScript (yt-dlp)"]
        assert runtime.ok is True
        assert runtime.detail.startswith("node v24.12.0")

    def test_missing_runtime_fails_with_fedora_hint(
        self, fake_bin: Callable[[str, str], Path], music_dir: Path
    ) -> None:
        checks = by_name(
            collect_checks(config=Config(music_dir=music_dir), package_version=fake_package_version)
        )

        runtime = checks["runtime JavaScript (yt-dlp)"]
        assert runtime.ok is False
        assert "no se encontró deno ni node" in runtime.detail
        assert "sudo dnf install deno" in (runtime.hint or "")


class TestOtherChecks:
    def test_old_python_fails(self, fake_bin: Callable[[str, str], Path], music_dir: Path) -> None:
        fake_bin("ffmpeg", FFMPEG_OK)
        fake_bin("ffprobe", FFPROBE_OK)

        checks = by_name(
            collect_checks(
                config=Config(music_dir=music_dir),
                python_version=(3, 10, 12),
                package_version=fake_package_version,
            )
        )

        assert checks["Python"].ok is False
        assert "3.10.12" in checks["Python"].detail
        assert checks["Python"].hint is not None

    def test_missing_packages(self, fake_bin: Callable[[str, str], Path], music_dir: Path) -> None:
        def missing(name: str) -> str:
            raise importlib.metadata.PackageNotFoundError(name)

        checks = by_name(
            collect_checks(
                config=Config(music_dir=music_dir),
                package_version=missing,
            )
        )

        for package in ("yt-dlp", "ytmusicapi", "mutagen", "Pillow"):
            assert checks[package].ok is False
            assert checks[package].detail == "no instalado"
            assert "pip install" in (checks[package].hint or "")

    def test_music_dir_missing(self, sandbox: Path) -> None:
        target = sandbox / "home" / "Music" / "ytm-dl"
        checks = by_name(
            collect_checks(
                config=Config(music_dir=target),
                package_version=fake_package_version,
            )
        )

        assert checks["directorio de música"].ok is False
        assert "no existe" in checks["directorio de música"].detail
        assert "mkdir -p" in (checks["directorio de música"].hint or "")

    def test_music_dir_not_writable(self, tmp_path: Path) -> None:
        target = tmp_path / "solo-lectura"
        target.mkdir()
        target.chmod(0o500)
        try:
            checks = by_name(
                collect_checks(
                    config=Config(music_dir=target),
                    package_version=fake_package_version,
                )
            )
            assert checks["directorio de música"].ok is False
            assert "no es escribible" in checks["directorio de música"].detail
        finally:
            target.chmod(0o700)

    def test_database_missing(self, music_dir: Path) -> None:
        checks = by_name(
            collect_checks(
                config=Config(music_dir=music_dir),
                database=music_dir / "no-existe.db",
                package_version=fake_package_version,
            )
        )

        assert checks["base de datos"].ok is False
        assert "db init" in (checks["base de datos"].hint or "")

    def test_database_with_old_schema(self, tmp_path: Path, music_dir: Path) -> None:
        database = tmp_path / "vieja.db"
        conn = sqlite3.connect(database)
        conn.execute("PRAGMA user_version = 0")
        conn.close()

        checks = by_name(
            collect_checks(
                config=Config(music_dir=music_dir),
                database=database,
                package_version=fake_package_version,
            )
        )

        assert checks["base de datos"].ok is False
        assert f"v{SCHEMA_VERSION}" in checks["base de datos"].detail

    def test_database_with_future_schema(self, tmp_path: Path, music_dir: Path) -> None:
        database = tmp_path / "futura.db"
        conn = sqlite3.connect(database)
        conn.execute("PRAGMA user_version = 99")
        conn.close()

        checks = by_name(
            collect_checks(
                config=Config(music_dir=music_dir),
                database=database,
                package_version=fake_package_version,
            )
        )

        assert checks["base de datos"].ok is False
        assert "más reciente" in checks["base de datos"].detail


class TestDoctorCommand:
    def test_exit_code_is_non_zero_when_ffmpeg_is_missing(
        self,
        fake_bin: Callable[[str, str], Path],
        music_dir: Path,
        capsys: pytest.CaptureFixture[str],
    ) -> None:
        code = main(["doctor"])
        output = capsys.readouterr().out

        assert code == 1
        assert "✘ ffmpeg:" in output
        assert "sudo dnf install" in output

    def test_exit_code_is_zero_when_everything_is_installed(
        self,
        fake_bin: Callable[[str, str], Path],
        music_dir: Path,
        capsys: pytest.CaptureFixture[str],
    ) -> None:
        fake_bin("ffmpeg", FFMPEG_OK)
        fake_bin("ffprobe", FFPROBE_OK)
        fake_bin("deno", DENO_OK)
        database = db_path()
        initialize_database(database)[0].close()

        code = main(["doctor"])
        output = capsys.readouterr().out

        failures = [line for line in output.splitlines() if line.startswith("✘")]
        assert code == 0, failures
        assert "✔ ffmpeg:" in output
        assert "✔ ffmpeg libopus:" in output
        assert "✔ base de datos:" in output
        assert "Todo correcto." in output


class TestOptionalChecks:
    def test_missing_pyside6_is_informative_not_a_failure(
        self, music_dir: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        from ytm_dl.cli import doctor as doctor_module

        initialize_database(db_path())[0].close()

        def no_pyside(name: str) -> str:
            if name == "PySide6":
                raise doctor_module.importlib.metadata.PackageNotFoundError(name)
            return doctor_module.importlib.metadata.version(name)

        checks = doctor_module.collect_checks(
            config=Config(music_dir=music_dir), package_version=no_pyside
        )
        pyside = [check for check in checks if check.name.startswith("PySide6")]
        assert pyside and pyside[0].ok is False and pyside[0].optional is True

        from ytm_dl.cli.main import _print_report

        assert _print_report(checks) == 0
        output = capsys.readouterr().out
        assert "○ PySide6 (GUI): no instalado (opcional)" in output


class TestYtdlpAge:
    def test_old_version_warns_without_failing(self) -> None:
        from datetime import date

        from ytm_dl.cli.doctor import _check_ytdlp_age, ytdlp_age_days
        from ytm_dl.cli.main import _print_report

        assert ytdlp_age_days("2026.10.01", today=date(2026, 12, 6)) == 66
        result = _check_ytdlp_age(lambda name: "2026.10.01", today=date(2026, 12, 6))
        assert result is not None and result.warning and result.ok
        assert "ytm-dl update" in (result.hint or "")
        assert _print_report([result]) == 0

    def test_fresh_version_has_no_warning(self) -> None:
        from datetime import date

        from ytm_dl.cli.doctor import _check_ytdlp_age

        assert _check_ytdlp_age(lambda name: "2026.11.23", today=date(2026, 12, 6)) is None


class TestUpdateHint:
    def test_extraction_errors_suggest_updating_ytdlp(self) -> None:
        from ytm_dl.core.downloader import update_hint

        assert "ytm-dl update" in update_hint("ERROR: unable to extract nsig")
        assert "ytm-dl update" in update_hint("Signature extraction failed")
        assert update_hint("HTTP Error 404") == ""


class TestInstallationChecks:
    def test_reports_executable_python_editable_and_duplicates(self) -> None:
        from pathlib import Path

        from ytm_dl.cli.doctor import _check_installation

        checks = _check_installation(
            executable=Path("/repo/.venv/bin/ytm-dl"),
            python_version=(3, 14, 10),
            candidates=[
                Path("/home/ana/.local/bin/ytm-dl"),
                Path("/repo/.venv/bin/ytm-dl"),
            ],
            editable=(True, Path("/home/ana/code/ytm-dl")),
        )

        assert checks[0].name == "ejecutable en uso"
        assert "Python 3.14.10" in checks[0].detail
        assert "editable desde /home/ana/code/ytm-dl" in checks[0].detail
        duplicates = [check for check in checks if check.name == "copias de ytm-dl en PATH"]
        assert duplicates and duplicates[0].warning
        assert "2:" in duplicates[0].detail

    def test_single_non_editable_copy_has_no_warning(self) -> None:
        from pathlib import Path

        from ytm_dl.cli.doctor import _check_installation

        checks = _check_installation(
            executable=Path("/home/ana/.local/bin/ytm-dl"),
            candidates=[Path("/home/ana/.local/bin/ytm-dl")],
            editable=(False, None),
        )
        assert len(checks) == 1
        assert "editable" not in checks[0].detail


class TestMinimalJsRuntime:
    def test_visible_with_minimal_path(self, tmp_path) -> None:

        from ytm_dl.cli.doctor import _check_js_runtime_minimal

        node = tmp_path / "bin" / "node"
        node.parent.mkdir()
        node.write_text("#!/bin/sh\n")
        node.chmod(0o755)

        result = _check_js_runtime_minimal(minimal_path=str(node.parent), current_path="")

        assert result.ok and not result.warning
        assert "visible con PATH mínimo" in result.detail

    def test_only_in_interactive_shell_warns(self, tmp_path) -> None:
        from ytm_dl.cli.doctor import _check_js_runtime_minimal

        empty = tmp_path / "vacio"
        empty.mkdir()
        nvm = tmp_path / "nvm" / "bin"
        nvm.mkdir(parents=True)
        node = nvm / "node"
        node.write_text("#!/bin/sh\n")
        node.chmod(0o755)

        result = _check_js_runtime_minimal(minimal_path=str(empty), current_path=str(nvm))

        assert result.warning and result.ok
        assert "solo visible en tu shell" in result.detail
        assert "sudo dnf install nodejs" in (result.hint or "")
        assert "systemd" in (result.hint or "")

    def test_missing_everywhere_warns(self, tmp_path) -> None:
        from ytm_dl.cli.doctor import _check_js_runtime_minimal

        empty = tmp_path / "vacio"
        empty.mkdir()
        result = _check_js_runtime_minimal(minimal_path=str(empty), current_path=str(empty))
        assert result.warning and "no se encontró" in result.detail
