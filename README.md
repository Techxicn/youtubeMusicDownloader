# ytm-dl

Herramienta personal de escritorio para Linux (objetivo: **Fedora**) que descarga
música de **YouTube Music** a una biblioteca local, sin recodificar el audio y
conservando etiquetas y portada.

Estado actual: **fase 1** — esqueleto del proyecto, configuración, logging, base
de datos SQLite con migraciones y CLI base (`config`, `db init`, `doctor`).
Todavía **no** resuelve enlaces ni descarga nada; eso llega en las fases 2–4.

Todo el contenido que procesa es público: no hay autenticación, ni cookies, ni
soporte para playlists privadas.

## Requisitos en Fedora

* Python **3.11 o superior** (`sudo dnf install python3`).
* `ffmpeg` y `ffprobe` completos. El paquete `ffmpeg-free` de Fedora puede venir
  sin el *encoder* `libopus`, así que se instala el de **RPM Fusion**:

```bash
# 1. Habilitar RPM Fusion (una sola vez)
sudo dnf install \
  https://download1.rpmfusion.org/free/fedora/rpmfusion-free-release-$(rpm -E %fedora).noarch.rpm

# 2. Instalar ffmpeg completo (con libopus)
sudo dnf install ffmpeg

# 3. Si ya tenías ffmpeg-free, cámbialo por el de RPM Fusion
sudo dnf swap ffmpeg-free ffmpeg --allowerasing
```

Comprueba que el encoder existe:

```bash
ffmpeg -hide_banner -codecs | grep libopus
```

`ytm-dl doctor` verifica todo esto automáticamente y sugiere el comando exacto
cuando algo falta (sin ejecutarlo).

## Instalación (entorno virtual)

```bash
git clone <este-repo> ytm-dl && cd ytm-dl
python -m venv .venv
source .venv/bin/activate
pip install -e ".[dev]"
```

El comando `ytm-dl` queda disponible dentro del entorno virtual.

## Uso (fase 1)

```bash
ytm-dl --version                  # versión instalada
ytm-dl config init                # crea ~/.config/ytm-dl/config.toml
ytm-dl config init --force        # sobrescribe uno existente
ytm-dl config show                # configuración efectiva y origen de cada valor
ytm-dl db init                    # crea/migra la base de datos
ytm-dl doctor                     # diagnóstico del entorno (sale != 0 si algo falla)
ytm-dl doctor -v                  # diagnóstico con log DEBUG
```

`-v` / `-q` (antes o después del comando) ajustan el nivel de la consola. El log
con rotación se escribe en `~/.local/state/ytm-dl/logs/ytm-dl.log`.

### Rutas (estándar XDG)

| Qué | Ruta | Variable |
|---|---|---|
| Configuración | `~/.config/ytm-dl/config.toml` | `XDG_CONFIG_HOME` |
| Base de datos | `~/.local/share/ytm-dl/ytm-dl.db` | `XDG_DATA_HOME` |
| Logs | `~/.local/state/ytm-dl/logs/` | `XDG_STATE_HOME` |
| Música | `~/Music/ytm-dl/` | `music_dir` en el TOML |

Si las variables XDG están definidas, las rutas se recalculan sobre ellas.

### `config.toml`

```toml
music_dir = "/home/tu-usuario/Music/ytm-dl"
filename_template = "{artist}/{album} ({year})/{track:02d} - {title}"
concurrency = 2          # 1–3
pause_min_s = 1.0        # pausa aleatoria entre descargas
pause_max_s = 4.0
audio_format = "opus"    # "opus" (preferido) o "m4a"; nunca recodifica
max_retries = 3
```

Campos admitidos en la plantilla: `artist`, `album`, `year`, `track`, `title`,
`video_id`. Sin archivo se usan los valores por defecto y **no se crea nada**;
eso solo ocurre con `config init`.

### Base de datos

SQLite con `foreign_keys=ON` y `journal_mode=WAL`. Tablas: `tracks` (clave
`video_id`), `sources` y `source_tracks`. Las versiones se controlan con
`PRAGMA user_version`; `ytm-dl db init` aplica las migraciones pendientes y es
idempotente.

## Pruebas

```bash
pytest                    # suite completa, sin red
ruff check                # lint
ruff format --check       # formato
```

Las pruebas usan `tmp_path`/`monkeypatch` para los directorios XDG y binarios
falsos para `ffmpeg`: no tocan el HOME real ni necesitan internet.

## Estructura

```
src/ytm_dl/
├── config.py          # rutas XDG, lectura/escritura y validación del TOML
├── logging_setup.py   # log a archivo con rotación + consola
├── models.py          # Track, Source, SourceTrack y enumeraciones
├── db/                # conexión, esquema/migraciones y repositorios
├── core/              # fases 2–5 (resolver, downloader, tagger, queue, sync)
├── cli/               # argparse: config, db, doctor
└── gui/               # fase 6 (PySide6), vacío por ahora
```

`core/` y `db/` nunca importan `cli/` ni `gui/`; la CLI y la futura GUI son capas
delgadas sobre el núcleo (hay una prueba que lo verifica).

## Licencia

Uso personal y privado. No incluye funciones para redistribuir contenido.
