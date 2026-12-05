"""Pruebas de configuración: valores por defecto, TOML, validación y rutas XDG."""

from __future__ import annotations

import tomllib
from pathlib import Path

import pytest

from ytm_dl.config import (
    DEFAULT_FILENAME_TEMPLATE,
    MAX_CONCURRENCY,
    Config,
    ConfigError,
    ConfigExistsError,
    config_path,
    data_dir,
    db_path,
    load_config,
    logs_dir,
    parse_config_data,
    render_toml,
    state_dir,
    write_config,
)


class TestDefaults:
    def test_defaults_without_file(self, sandbox: Path) -> None:
        loaded = load_config()

        assert loaded.exists is False
        assert loaded.path == config_path()
        assert loaded.config.concurrency == 2
        assert loaded.config.audio_format == "opus"
        assert loaded.config.filename_template == DEFAULT_FILENAME_TEMPLATE
        assert (loaded.config.pause_min_s, loaded.config.pause_max_s) == (1.0, 4.0)
        assert loaded.config.max_retries == 3
        assert loaded.config.music_dir == sandbox / "home" / "Music" / "ytm-dl"

    def test_loading_does_not_create_the_file(self, sandbox: Path) -> None:
        load_config()
        assert not config_path().exists()
        assert not config_path().parent.exists()

    def test_every_value_comes_from_defaults(self, sandbox: Path) -> None:
        loaded = load_config()
        assert loaded.origins == {}
        assert loaded.origin("concurrency") == "defecto"


class TestXdgPaths:
    def test_paths_follow_xdg_variables(self, sandbox: Path) -> None:
        assert config_path() == sandbox / "config" / "ytm-dl" / "config.toml"
        assert db_path() == sandbox / "data" / "ytm-dl" / "ytm-dl.db"
        assert logs_dir() == sandbox / "state" / "ytm-dl" / "logs"
        assert data_dir() == sandbox / "data" / "ytm-dl"
        assert state_dir() == sandbox / "state" / "ytm-dl"

    def test_paths_fall_back_to_home(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        home = tmp_path / "solo-home"
        home.mkdir()
        monkeypatch.setenv("HOME", str(home))
        for variable in ("XDG_CONFIG_HOME", "XDG_DATA_HOME", "XDG_STATE_HOME"):
            monkeypatch.delenv(variable, raising=False)

        assert config_path() == home / ".config" / "ytm-dl" / "config.toml"
        assert db_path() == home / ".local" / "share" / "ytm-dl" / "ytm-dl.db"
        assert logs_dir() == home / ".local" / "state" / "ytm-dl" / "logs"

    def test_empty_xdg_variable_is_ignored(
        self, sandbox: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setenv("XDG_CONFIG_HOME", "")
        assert config_path() == sandbox / "home" / ".config" / "ytm-dl" / "config.toml"


class TestTomlReading:
    def test_reads_overrides_and_marks_origin(self, sandbox: Path) -> None:
        target = config_path()
        target.parent.mkdir(parents=True)
        target.write_text(
            "\n".join(
                [
                    'music_dir = "~/Música/prueba"',
                    'filename_template = "{artist}/{title}"',
                    "concurrency = 1",
                    "pause_min_s = 0.5",
                    "pause_max_s = 2",
                    'audio_format = "m4a"',
                    "max_retries = 5",
                ]
            )
            + "\n",
            encoding="utf-8",
        )

        loaded = load_config()

        assert loaded.exists is True
        assert loaded.config.filename_template == "{artist}/{title}"
        assert loaded.config.concurrency == 1
        assert loaded.config.pause_min_s == 0.5
        assert loaded.config.pause_max_s == 2.0
        assert loaded.config.audio_format == "m4a"
        assert loaded.config.max_retries == 5
        assert loaded.config.music_dir == Path("~/Música/prueba").expanduser()
        assert set(loaded.origins) == {
            "music_dir",
            "filename_template",
            "concurrency",
            "pause_min_s",
            "pause_max_s",
            "audio_format",
            "max_retries",
        }

    def test_partial_file_keeps_defaults_for_the_rest(self, sandbox: Path) -> None:
        target = config_path()
        target.parent.mkdir(parents=True)
        target.write_text("concurrency = 3\n", encoding="utf-8")

        loaded = load_config()

        assert loaded.config.concurrency == 3
        assert loaded.origin("concurrency") == "archivo"
        assert loaded.origin("audio_format") == "defecto"
        assert loaded.config.audio_format == "opus"

    def test_unknown_key_is_rejected(self, sandbox: Path) -> None:
        target = config_path()
        target.parent.mkdir(parents=True)
        target.write_text("concurrency = 2\notra_cosa = true\n", encoding="utf-8")

        with pytest.raises(ConfigError, match="claves desconocidas"):
            load_config()

    def test_invalid_toml_reports_the_file(self, sandbox: Path) -> None:
        target = config_path()
        target.parent.mkdir(parents=True)
        target.write_text("concurrency = \n", encoding="utf-8")

        with pytest.raises(ConfigError, match="TOML"):
            load_config()

    def test_wrong_type_is_reported(self) -> None:
        with pytest.raises(ConfigError, match="concurrency debe ser un entero"):
            parse_config_data({"concurrency": "dos"})
        with pytest.raises(ConfigError, match="pause_min_s debe ser un número"):
            parse_config_data({"pause_min_s": "uno"})
        with pytest.raises(ConfigError, match="music_dir debe ser texto"):
            parse_config_data({"music_dir": 3})


class TestValidation:
    @pytest.mark.parametrize("value", [0, -1, MAX_CONCURRENCY + 1, 10])
    def test_concurrency_out_of_range(self, value: int) -> None:
        with pytest.raises(ConfigError, match="concurrency debe estar entre 1 y 3"):
            Config(concurrency=value)

    def test_concurrency_must_be_int(self) -> None:
        with pytest.raises(ConfigError, match="concurrency debe ser un entero"):
            Config(concurrency=True)

    def test_audio_format_whitelist(self) -> None:
        Config(audio_format="m4a")
        with pytest.raises(ConfigError, match="audio_format debe ser uno de"):
            Config(audio_format="mp3")

    def test_pause_range(self) -> None:
        with pytest.raises(ConfigError, match="pause_max_s debe ser mayor o igual"):
            Config(pause_min_s=5.0, pause_max_s=1.0)
        with pytest.raises(ConfigError, match="pause_min_s no puede ser negativo"):
            Config(pause_min_s=-1.0, pause_max_s=2.0)

    def test_max_retries_range(self) -> None:
        with pytest.raises(ConfigError, match="max_retries debe estar entre 0 y 10"):
            Config(max_retries=-1)

    def test_template_requires_title(self) -> None:
        with pytest.raises(ConfigError, match=r"debe incluir el campo \{title\}"):
            Config(filename_template="{artist}/{album}")

    def test_template_rejects_unknown_fields(self) -> None:
        with pytest.raises(ConfigError, match="campos desconocidos"):
            Config(filename_template="{artist}/{genero}/{title}")

    def test_template_rejects_broken_braces(self) -> None:
        with pytest.raises(ConfigError, match="no es válido"):
            Config(filename_template="{title")

    def test_music_dir_must_be_absolute(self) -> None:
        with pytest.raises(ConfigError, match="ruta absoluta"):
            Config(music_dir=Path("relative/music"))

    def test_music_dir_accepts_strings_and_tilde(self) -> None:
        config = Config(music_dir="~/Music/otra")  # type: ignore[arg-type]
        assert config.music_dir == Path("~/Music/otra").expanduser()
        assert config.music_dir.is_absolute()


class TestWriting:
    def test_render_toml_roundtrips(self, tmp_path: Path) -> None:
        original = Config(
            music_dir=tmp_path / "Música",
            filename_template="{artist}/{album} ({year})/{track:02d} - {title}",
            concurrency=3,
            pause_min_s=2.5,
            pause_max_s=7.0,
            audio_format="m4a",
            max_retries=4,
        )

        parsed, origins = parse_config_data(tomllib.loads(render_toml(original)))

        assert parsed == original
        assert len(origins) == 7

    def test_render_toml_escapes_quotes(self, tmp_path: Path) -> None:
        original = Config(music_dir=tmp_path, filename_template='{artist}/"raro" {title}')
        parsed, _ = parse_config_data(tomllib.loads(render_toml(original)))
        assert parsed.filename_template == '{artist}/"raro" {title}'

    def test_write_creates_directories_and_file(self, sandbox: Path) -> None:
        written = write_config(Config())
        assert written == config_path()
        assert written.exists()
        assert load_config().exists is True

    def test_write_refuses_to_overwrite(self, sandbox: Path) -> None:
        write_config(Config())
        before = config_path().read_text(encoding="utf-8")
        with pytest.raises(ConfigExistsError, match="--force"):
            write_config(Config(concurrency=3))
        assert config_path().read_text(encoding="utf-8") == before

    def test_write_force_overwrites(self, sandbox: Path) -> None:
        write_config(Config())
        write_config(Config(concurrency=1), force=True)
        assert load_config().config.concurrency == 1
