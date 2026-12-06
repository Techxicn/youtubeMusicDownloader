# ytm-dl

Herramienta personal de escritorio para Linux (objetivo: **Fedora**) que descarga
música de **YouTube Music** a una biblioteca local, sin recodificar el audio y
conservando etiquetas y portada.

Estado actual: **fase 6b** — a la CLI (resolver, descargar listas, cola
persistente, suscripciones, `sync`, `library upgrade` y carpetas de playlist) se
suma una **GUI opcional en PySide6** con cuatro ventanas: cola, vista previa,
suscripciones y ajustes. La GUI es una capa fina sobre el mismo núcleo y la CLI sigue
funcionando sin PySide6 instalado.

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

`yt-dlp` 2026 necesita además un **runtime de JavaScript** (EJS) para extraer
todos los formatos. Instala `deno` (el que usa por defecto) o `nodejs`:

```bash
sudo dnf install deno      # Fedora 39+
# o bien
sudo dnf install nodejs    # ytm-dl habilita node automáticamente
```

`ytm-dl doctor` comprueba cuál está disponible.

Comprueba que el encoder existe:

```bash
ffmpeg -hide_banner -codecs | grep libopus
```

`ytm-dl doctor` verifica todo esto automáticamente y sugiere el comando exacto
cuando algo falta (sin ejecutarlo).

## GUI (opcional)

PySide6 es un **extra opcional**; la CLI no lo necesita:

```bash
pip install -e ".[gui]"     # instala PySide6 (Qt 6)
ytm-dl gui                  # o: ytm-dl-gui
```

* Ventanas independientes: **cola** (tabla con progreso, filtros, controles y
  resumen), **vista previa** (dos fases: lista rápida y enriquecimiento con
  portadas; selección por casilla), **suscripciones** (contadores, buscar
  novedades, aceptar/descartar sugerencias) y **ajustes** (todos los campos de
  `config.toml` con validación y pestaña de diagnóstico).
* Nada largo corre en el hilo de la interfaz: resolución, sincronización,
  diagnóstico y cola van en hilos; los eventos del núcleo llegan a Qt como
  señales.
* La GUI comparte el bloqueo de instancia única de la CLI: si otra instancia
  tiene la cola, lo indica y deshabilita **Iniciar**.
* La carpeta elegida en la vista previa o con `--dest` se guarda **en cada
  pista** al encolar: sobrevive a interrupciones y reinicios. Guardar Ajustes
  se aplica sin reiniciar la aplicación.
* Cada playlist tiene además su carpeta `Playlists/<Nombre>/` con enlaces
  físicos (modo `hardlink` por defecto, `copy` u `off`) y su `.m3u8` en el orden
  original. Se repara con `ytm-dl library playlists rebuild`.
* La tabla ordena por claves reales (fecha de descarga, bytes, progreso) y las
  columnas visibles, anchos y orden se recuerdan entre sesiones.
* Capturas: `docs/capturas/`. Guion de prueba manual:
  `docs/fase6_checklist_manual.md`. Detalles de la fase:
  `docs/fase6b_hallazgos.md`.

## Instalación (entorno virtual)

```bash
git clone <este-repo> ytm-dl && cd ytm-dl
python -m venv .venv
source .venv/bin/activate
pip install -e ".[dev]"
```

El comando `ytm-dl` queda disponible dentro del entorno virtual.

## Uso

```bash
ytm-dl --version                  # versión instalada
ytm-dl config init                # crea ~/.config/ytm-dl/config.toml
ytm-dl config init --force        # sobrescribe uno existente
ytm-dl config show                # configuración efectiva y origen de cada valor
ytm-dl db init                    # crea/migra la base de datos
ytm-dl doctor                     # diagnóstico del entorno (sale != 0 si algo falla)
ytm-dl doctor -v                  # diagnóstico con log DEBUG
```

### `resolve`

```bash
ytm-dl resolve "https://music.youtube.com/watch?v=GaEG7K2xs6o"
ytm-dl resolve "https://music.youtube.com/playlist?list=OLAK5uy_..."   # álbum
ytm-dl resolve "https://music.youtube.com/playlist?list=PL..."          # playlist
ytm-dl resolve "https://music.youtube.com/watch?v=...&list=RDAMVM..."   # radio
ytm-dl resolve <url> --save            # guarda fuente y pistas como pendientes
ytm-dl resolve <url> --json            # solo JSON por stdout (para la GUI)
ytm-dl resolve <url> --no-enrich       # sin consultas de año/álbum (rápido)
ytm-dl resolve <radio> --limit 50      # tope de pistas para radios (por defecto 100)
```

* Formatos aceptados: canción, álbum (`playlist?list=OLAK5uy_…` o
  `browse/MPREb_…`), playlist y radio, en `music.youtube.com`, `youtube.com`,
  `m.youtube.com` o `youtu.be`. Una URL de canal o de otro sitio devuelve
  **código 2** con la lista de formatos válidos.
* El álbum trae año y número de pista; en las playlists el año se completa
  consultando el álbum de cada pista, **una sola vez por álbum** (caché en
  memoria). `--no-enrich` desactiva esas consultas.
* Las pistas sin `videoId`, bloqueadas o repetidas se omiten con `WARNING` y
  se cuentan en el resumen; nunca detienen la resolución.
* `--save` es idempotente: repetirlo no duplica nada y **no toca**
  `status`/`file_path` de pistas ya descargadas.
* Códigos de salida: `0` correcto, `1` error de red/resolución/guardado,
  `2` URL no soportada o uso incorrecto.
* El detalle real de la API está en [`docs/fase2_hallazgos.md`](docs/fase2_hallazgos.md).

### `download`

```bash
ytm-dl download "https://music.youtube.com/watch?v=GaEG7K2xs6o"
ytm-dl download GaEG7K2xs6o          # si ya está en la base de datos
ytm-dl download <url> --format m4a   # fuerza AAC/MP4 en vez de Opus/Ogg
ytm-dl download <url> --dest ~/Música/otra
ytm-dl download <url> --dry-run      # muestra formato, fuente, ruta y etiquetas
ytm-dl download <url> --force        # vuelve a bajar aunque ya esté hecha
```

* Descarga el mejor stream de audio **sin recodificar**: Opus dentro de WebM se
  remuxea a Ogg con `ffmpeg -c:a copy`; si no hay Opus se usa AAC en MP4. Nada
  se reescribe: los paquetes Opus del archivo final son idénticos a los de
  YouTube (verificado por SHA-256). Si se pidió Opus y solo hay AAC, se avisa.
* Todo ocurre en `music_dir/.ytm-dl-tmp/` y solo al final, ya verificado y
  etiquetado, el archivo se mueve a su sitio con `os.replace`.
* La duración real se comprueba con `ffprobe` contra la de la base de datos
  (±3 s); si no cuadra, se descarta.
* Etiquetas: `TITLE`, `ARTIST`, `ALBUM`, `ALBUMARTIST`, `DATE`, `TRACKNUMBER` y
  portada (JPEG ≤1200 px) incrustada; además `cover.jpg` en la carpeta del
  álbum si aún no existe.
* `ATV` se descarga tal cual; un `OMV` con `counterpart` baja el audio oficial
  de la contraparte; `OMV` suelto y `UGC` se bajan con aviso y nota en la BD.
* Un enlace de álbum, playlist o radio descarga **la lista completa** por la
  cola (ver abajo). En una canción suelta los códigos son `0` ok, `1` fallo de
  descarga/etiquetado, `2` uso.
* Detalles de la API, del remux y de los tiempos: [`docs/fase3_hallazgos.md`](docs/fase3_hallazgos.md).

### `queue`

```bash
ytm-dl download "<playlist o álbum>" --concurrency 2   # descarga la lista
ytm-dl download "<playlist>" --dry-run                 # cuántas faltan, espacio, destino
ytm-dl queue run                                       # todas las pendientes de la BD
ytm-dl queue status                                    # conteos, reintentos y errores
ytm-dl queue retry --all-errors                        # reencolar errores
ytm-dl queue retry <video_id>                          # una pista concreta
ytm-dl queue verify                                    # done sin archivo → pendiente
```

* La cola es persistente: cada pista pasa por `pending → downloading → done |
  error`. Un fallo **transitorio** (red, 5xx, 429) vuelve a `pending` con
  `next_attempt_at` creciente; uno **permanente** (no disponible, región, edad)
  va a `error` sin más intentos. Al agotar `max_retries`, error.
* Cada trabajador tiene su propia conexión SQLite y reclama pistas con una
  sentencia atómica: dos hilos nunca descargan la misma.
* Un **limitador global** espacia los inicios de descarga (`pause_min_s` /
  `pause_max_s`). Ante señales de límite (429, «sign in to confirm»…) toda la
  cola se enfría 30→60→…→600 s y baja a un trabajador hasta encadenar 3
  descargas buenas; tras 5 fallos transitorios seguidos la cola se detiene sin
  consumir los reintentos de las pendientes.
* **Ctrl+C** una vez: no se toman pistas nuevas y termina la que está en curso
  (código 130). Dos veces: cancela y devuelve a `pending` lo que estaba en
  vuelo. Si el proceso muere de golpe (`kill -9`), la siguiente ejecución
  recupera esas pistas y limpia los temporales (`music_dir/.ytm-dl-tmp`).
* Solo una instancia a la vez (`flock` en `~/.local/state/ytm-dl/queue.lock`).
* Antes de empezar se comprueba el espacio libre (media real de la BD o 5,5 MB
  por pista; `--ignore-space` lo omite) y se vigila durante la ejecución.
* El resumen final lista descargadas, ya existentes, errores con motivo, tiempo,
  descargas por minuto, bytes escritos y las pistas bajadas de **fuentes no
  oficiales** (OMV sin contraparte / UGC) para revisarlas a mano.

### `sub` y `sync` (suscripciones y novedades)

```bash
ytm-dl sub add "<playlist o álbum>" --format m4a --dest ~/Música/rap
ytm-dl sub add "<playlist>" --download-now     # suscribe y descarga lo que falte
ytm-dl sub list [--json]                       # contadores, novedades y última revisión
ytm-dl sub remove <id|url>                     # sin borrar pistas ni archivos

ytm-dl sync                    # revisa todas las suscripciones
ytm-dl sync <id|url> --json    # una fuente, solo datos
ytm-dl sync suggestions        # sugerencias pendientes
ytm-dl sync accept --all       # confirma y descarga (o <video_id>…)
ytm-dl sync dismiss <video_id> # descarta para siempre
```

* La **línea base** se fija al suscribirse: lo que ya está en la lista no es
  novedad. `sync` consulta la lista sin enriquecer (≈1,5 s para 123 pistas
  frente a ≈85 s de una resolución completa) y solo enriquece lo nuevo.
* Clasifica cada cambio: nueva, ya en tu biblioteca (solo se vincula), ya en la
  cola, posible duplicado (mismo título/artista y duración ±2 s) y desaparecida.
  Una pista que sale de la lista queda marcada (`removed_at`); **nunca se borra
  un archivo ni una pista**.
* **Protecciones**: respuesta incompleta, vacía, error de red o caída de más del
  50 % de las pistas conocidas (listas de 10+) ⇒ no se toca nada y se informa.
* Nada se descarga hasta que aceptes: la cola ignora las sugerencias sin
  confirmar (`queue run` global incluido).
* Códigos de salida de `sync`: **0** sin novedades, **10** con sugerencias
  pendientes (modo no interactivo), **1** anomalía, **2** uso, **130**
  interrumpido.
* Un álbum o playlist OMV se descarga con su **ATV oficial** si la búsqueda
  encuentra una coincidencia única (título normalizado + duración ±3 s + álbum);
  si hay ambigüedad se deja el videoclip y se anota el motivo.

### `library` (mantenimiento de la biblioteca)

```bash
ytm-dl library upgrade [--dry-run]          # re-descarga en audio oficial (ATV)
ytm-dl library playlists rebuild --all      # crea o repara Playlists/<Nombre>/
ytm-dl library playlists rebuild --source 15 --mode copy --dry-run
```

* `upgrade` solo reemplaza pistas con un ATV único y borra el archivo viejo
  únicamente dentro de las raíces registradas; las playlists se reenlazan solas.
* `rebuild` es idempotente, no borra nada y admite `hardlink` (defecto, sin
  espacio extra), `copy` (ocupa el doble) u `off` por suscripción.
* `--dest`, `--format`, `--template`, `--playlist-folder` y
  `--playlist-numbering` se pueden usar en `download` y `sub add`.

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
filename_template = "{album_artist}/{album} ({year})/{track:02d} - {title}"
concurrency = 2          # 1–3
pause_min_s = 1.0        # pausa aleatoria entre descargas
pause_max_s = 4.0
audio_format = "opus"    # "opus" (preferido) o "m4a"; nunca recodifica
max_retries = 3
```

Campos admitidos en la plantilla: `album_artist`, `artist`, `album`, `year`,
`track`, `title`, `video_id`. Sin archivo se usan los valores por defecto y **no
se crea nada**; eso solo ocurre con `config init`. Si falta el álbum, la carpeta
es `Sencillos`; sin año desaparece `(año)`; sin nº de pista, el prefijo `NN - `;
sin `album_artist` se usa `artist`.

### Base de datos

SQLite con `foreign_keys=ON` y `journal_mode=WAL`. Tablas: `tracks` (clave
`video_id`), `sources` y `source_tracks`. Las versiones se controlan con
`PRAGMA user_version`; `ytm-dl db init` aplica las migraciones pendientes y es
idempotente.

## Pruebas

```bash
pytest                    # suite completa, sin red (las de red se omiten)
pytest -m network         # integración real contra YouTube Music
ruff check                # lint
ruff format --check       # formato
```

Las pruebas unitarias usan `tmp_path`/`monkeypatch` para los directorios XDG,
`tests/fixtures/*.json` (respuestas reales anonimizadas y recortadas) y binarios
falsos para `ffmpeg`: no tocan el HOME real ni necesitan internet. Las de la cola
añaden un cliente de descarga simulado con latencia y fallos programables, reloj
falso y un caso de estrés de 500 pistas con 3 hilos. Las de
`@pytest.mark.network` cubren un enlace de cada tipo y una **descarga completa de
un álbum por la cola**; solo corren a petición.

## Estructura

```
src/ytm_dl/
├── config.py          # rutas XDG, lectura/escritura y validación del TOML
├── logging_setup.py   # log a archivo con rotación + consola
├── models.py          # Track, Source, SourceTrack y enumeraciones
├── db/                # conexión, esquema/migraciones y repositorios
├── core/              # urls, resolver, clients, persist, downloader, paths,
│                      # cover, tagger, download (servicio), queue, space, locks,
│                      # matching (OMV→ATV), subscriptions, sync, enqueue, library
├── gui/               # PySide6 opcional: app, ventanas, modelos, workers
└── cli/               # argparse: config, db, doctor, resolve, download, queue,
                       # sub, sync, library, gui
docs/fase2_hallazgos.md # lo que devuelve de verdad la API (fase 2)
docs/fase3_hallazgos.md # formatos, remux, etiquetas y tiempos reales (fase 3)
docs/fase4_hallazgos.md # cola: tiempos, límites, interrupciones y recuperación
docs/fase5_hallazgos.md # OMV→ATV, ruta rápida de sync y protecciones
docs/fase6_checklist_manual.md  # guion de prueba manual de la GUI
docs/capturas/       # capturas de las ventanas (offscreen, datos reales)
tests/fixtures/         # respuestas reales anonimizadas
```

`core/` y `db/` nunca importan `cli/` ni `gui/`; la CLI y la futura GUI son capas
delgadas sobre el núcleo (hay una prueba que lo verifica).

## Licencia

Uso personal y privado. No incluye funciones para redistribuir contenido.
