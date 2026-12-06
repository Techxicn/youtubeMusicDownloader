# ytm-dl

Herramienta personal de escritorio para Linux (Fedora) que descarga música de
**YouTube Music** a una biblioteca local **sin recodificar el audio**, con
etiquetas y portada incrustadas, cola persistente, suscripciones con detección
de novedades y una GUI nativa opcional.

Versión **1.0.2**. Todo el contenido es público: no hay autenticación, cookies
ni soporte para listas privadas.

## Qué hace

* Resuelve enlaces de **canción, álbum, playlist y radio** y rellena artista,
  título, álbum, año, duración y portada (ytmusicapi, con yt-dlp de respaldo).
* Descarga el mejor stream disponible (Opus preferido; M4A como respaldo) y
  escribe las etiquetas y la portada en el propio archivo. **Nunca recodifica**:
  Opus viaja en Ogg con `ffmpeg -c:a copy`.
* Cola persistente: concurrencia 1–3, reintentos con espera creciente,
  reanudación tras `Ctrl+C`, `kill -9` o reinicio, y bloqueo de instancia única.
* Suscripciones a playlists y álbumes: `sync` detecta novedades en ~1,5 s por
  lista y las deja como **sugerencias** que tú aceptas antes de descargar.
* Cada playlist obtiene además su carpeta `Playlists/<Nombre>/` con enlaces
  físicos (cero espacio extra) y su `.m3u8` en el orden original.
* GUI PySide6 con cuatro ventanas (cola, vista previa, suscripciones y ajustes),
  tema del sistema y trabajo en hilos.
* Revisión automática opcional por timer de systemd con **notificación de
  escritorio**, sin descargar nada.

## Instalación en un comando (Fedora)

```bash
git clone <este-repo> ytm-dl && cd ytm-dl
bash scripts/install.sh
```

El script:

1. comprueba Fedora, Python 3 con `venv`, un runtime de JavaScript (`node` o
   `deno`), `ffmpeg` con `libopus` y `libnotify`; si falta algo muestra los
   comandos exactos de `dnf` (incluida RPM Fusion) y **pregunta antes de usar
   `sudo`**;
2. crea el entorno en `~/.local/share/ytm-dl/venv` e instala el proyecto con la
   GUI **sin `-e`**: la aplicación instalada no depende de la carpeta del
   repositorio (usa `bash scripts/install.sh --dev` para desarrollo editable);
3. deja `~/.local/bin/ytm-dl` y `~/.local/bin/ytm-dl-gui`; si ese directorio no
   estaba en `PATH`, añade un bloque marcado `# >>> ytm-dl >>>` al arranque de
   bash/zsh/fish y crea `~/.config/environment.d/ytm-dl.conf` para la sesión
   gráfica. Es idempotente y `uninstall.sh` quita solo ese bloque. Al final
   verifica el comando en una shell nueva; abre una terminal nueva (o
   `exec $SHELL`) para usarlo;
4. ejecuta `config init` (sin sobrescribir), `db init` (con **copia de
   seguridad automática** si hay migraciones pendientes) y `doctor`;
5. instala la entrada de menú y el icono. El **timer no se activa**.

Es idempotente: puedes repetirlo sin miedo. Variables para instalaciones
alternativas o pruebas:

```bash
YTM_DL_PREFIX=~/pruebas/ytm-dl YTM_DL_BIN_DIR=~/pruebas/bin \
XDG_CONFIG_HOME=~/pruebas/config XDG_DATA_HOME=~/pruebas/data \
bash scripts/install.sh
```

Comprobación de la GUI sin abrir ventana:

```bash
ytm-dl gui --check      # Qt en offscreen; 0 o el error real
ytm-dl doctor           # ejecutable/Python/editable, duplicados y runtime JS
                        # con PATH mínimo (avisa si solo existe vía nvm/volta/asdf)
```

### Actualizar

```bash
bash scripts/update.sh      # o: ytm-dl update
```

Actualiza `yt-dlp` y `ytmusicapi` (y el proyecto si está instalado desde el
repositorio), muestra versiones antes/después y ejecuta `doctor`.

### Desinstalar

```bash
bash scripts/uninstall.sh                # conserva música, BD y configuración
bash scripts/uninstall.sh --purge-data   # borra también BD, copias y config (pide BORRAR)
```

La música **nunca** se borra por el desinstalador.

## Primeros pasos

```bash
ytm-dl doctor                  # diagnóstico del entorno
ytm-dl config show             # configuración efectiva y de dónde viene
ytm-dl gui                     # o: ytm-dl-gui
```

Desde el menú de aplicaciones verás «ytm-dl» con su icono; en Wayland la ventana
se asocia a su entrada (`StartupWMClass=ytm-dl`).

### Configuración (`~/.config/ytm-dl/config.toml`)

| Clave | Por defecto | Notas |
|---|---|---|
| `music_dir` | `~/Music/ytm-dl` | Raíz de la biblioteca |
| `filename_template` | `{album_artist}/{album} ({year})/{track:02d} - {title}` | Debe incluir `{title}` |
| `concurrency` | `2` | Entre 1 y 3 |
| `pause_min_s` / `pause_max_s` | `1` / `4` | Pausa aleatoria entre descargas |
| `audio_format` | `opus` | `opus` o `m4a` |
| `max_retries` | `3` | Reintentos por fallo transitorio |
| `playlist_folder` | `hardlink` | `hardlink`, `copy` u `off` |
| `playlist_numbering` | `false` | Prefijo `001 - ` en la carpeta de playlist |

Los ajustes de la GUI escriben este mismo archivo y **se aplican sin reiniciar**.

### Rutas

| Qué | Dónde |
|---|---|
| Configuración | `~/.config/ytm-dl/config.toml` |
| Base de datos | `~/.local/share/ytm-dl/ytm-dl.db` |
| Copias de la BD | `~/.local/share/ytm-dl/backups/` (últimas 5) |
| Registros | `~/.local/state/ytm-dl/logs/ytm-dl.log` |
| Música | `~/Music/ytm-dl/` |
| Timer | `~/.config/systemd/user/ytm-dl-sync.{service,timer}` |

## GUI

Ventanas independientes:

* **Cola de descargas**: progreso real, filtros, orden por cualquier columna
  (fecha de descarga, tamaño, progreso) y menú del encabezado para
  mostrar/ocultar «Carpeta» y «Formato». Recuerda anchos, columnas y orden.
* **Vista previa**: pega un enlace, analiza (lista rápida + metadatos, portadas
  y selección), elige carpeta/formato/plantilla y descarga solo lo marcado.
  Avisa cuando todas las pistas ya están en la biblioteca.
* **Suscripciones**: contadores, buscar novedades, aceptar/descartar
  sugerencias y opciones por suscripción.
* **Ajustes**: todos los campos de `config.toml`, diagnóstico y **revisión
  automática**.

Un indicador discreto «N novedades» en la barra de estado abre Suscripciones
cuando hay sugerencias sin confirmar.

Capturas en `docs/capturas/`; guion manual en
`docs/fase7_checklist_manual.md`.

## CLI

```bash
ytm-dl resolve "<url>" [--no-enrich] [--json] [--save] [--limit N]
ytm-dl download "<url>" [--dest DIR] [--format opus|m4a] [--template T]
                       [--limit N] [--concurrency N] [--force] [--dry-run]
                       [--playlist-folder off|hardlink|copy]
                       [--playlist-numbering|--no-playlist-numbering] [--subscribe]
ytm-dl download <video_id> [--force]
ytm-dl queue run|status|retry|verify
ytm-dl sub add "<url>" [--dest DIR] [--format] [--template] [--download-now]
ytm-dl sub list [--json] ; ytm-dl sub remove <id|url>
ytm-dl sync [<id|url>|--json] ; ytm-dl sync suggestions|accept|dismiss
ytm-dl library upgrade [--dry-run]
ytm-dl library playlists rebuild [--source ID|--all] [--mode hardlink|copy] [--dry-run]
ytm-dl db init|backup
ytm-dl notify-sync
ytm-dl timer install [--every daily|weekly|HH:MM]|status|uninstall
ytm-dl desktop install|uninstall
ytm-dl update
ytm-dl gui
```

Ejemplos reales:

```bash
# Una canción a una carpeta concreta
ytm-dl download "https://music.youtube.com/watch?v=GaEG7K2xs6o" --dest ~/Música/Prueba

# Un álbum completo (con su ATV oficial si existe)
ytm-dl download "https://music.youtube.com/playlist?list=OLAK5uy_nlyLo7NWbsfom-CbEH4vpxghVIaoegeYc"

# Una radio, solo 8 pistas
ytm-dl download "https://music.youtube.com/watch?v=GaEG7K2xs6o&list=RDAMVMGaEG7K2xs6o" --limit 8

# Suscribirse y detectar novedades
ytm-dl sub add "https://music.youtube.com/playlist?list=PLBMS2cQ-Q6hA" --format opus
ytm-dl sync                # 0 sin novedades · 10 con sugerencias · 1 anomalía
ytm-dl sync accept --all   # descarga lo confirmado

# Mantenimiento
ytm-dl library upgrade --dry-run
ytm-dl library playlists rebuild --all
ytm-dl db backup
ytm-dl doctor
```

### Cola: qué garantiza

* Estados `pending → downloading → done | error`; un fallo transitorio vuelve a
  `pending` con `next_attempt_at` creciente y uno permanente va a `error`.
* Reclamo atómico en SQLite, una conexión por trabajador y limitador global de
  ritmo. Ante 429 o «sign in» la cola se enfría (30→600 s) y baja la
  concurrencia; tras varios fallos seguidos se detiene sin gastar reintentos.
* `Ctrl+C` termina la pista en curso (código 130); `kill -9` se recupera al
  arrancar («N pistas a medias») limpiando temporales.
* `queue verify` devuelve a `pending` las pistas `done` cuyo archivo desapareció;
  `--force` reencola y solo borra el archivo viejo dentro de raíces registradas.
* Resumen final: descargadas, ya existentes, errores con motivo, tiempo,
  descargas/minuto, bytes y fuentes no oficiales.

### Estructura de la biblioteca

```
~/Music/ytm-dl/
├── Lil Peep/HELLBOY (2016)/
│   ├── 01 - hellboy.opus            # archivo real, etiquetas y portada dentro
│   └── cover.jpg
└── Playlists/
    └── TikTok Songs/
        ├── José José - Si Te Parece Poco.opus   # enlace físico (mismo inodo)
        ├── José José - Condenado.opus
        └── TikTok Songs.m3u8                    # orden original, rutas relativas
```

El modo `hardlink` no ocupa espacio extra; si el enlace no es posible se copia
con un aviso. Una canción retirada de la lista conserva su archivo y su enlace,
pero sale del `.m3u8`. `library playlists rebuild` repara enlaces y listas de
forma idempotente.

### Códigos de salida

| Comando | Códigos |
|---|---|
| `resolve`, `download` | 0 ok · 1 error de red/descarga · 2 uso/URL no soportada |
| `sync` | 0 sin novedades · 10 sugerencias pendientes · 1 anomalía · 2 uso · 130 interrumpido |
| `queue run` | 0 ok · 1 fallo de espacio/instancia/errores · 130 interrumpido |
| `notify-sync` | 0 sin novedades · 10 notificables · 1 anomalía |

## Revisión automática con notificación

```bash
ytm-dl timer install --every daily     # o weekly / 09:30
ytm-dl timer status
ytm-dl notify-sync                     # lo que ejecuta el timer
ytm-dl timer uninstall
```

* El timer ejecuta `notify-sync`: `sync` no interactivo que **nunca descarga ni
  acepta sugerencias**.
* Si hay novedades envía **una** notificación resumen (máx. 3 listas nombradas) y
  no la repite hasta que cambien. Las anomalías tienen su propia notificación.
* `Persistent=true` recupera la ejecución si el equipo estaba apagado;
  `RandomizedDelaySec=15m` evita ráfagas; no depende de `network-online.target`.
* `SuccessExitStatus=10`: «hay sugerencias» no es un fallo del servicio.
* Sin `notify-send` o sin sesión gráfica se registra y sale sin error.

## Copias de seguridad

Antes de aplicar cualquier migración se crea una copia consistente con la API de
SQLite en `~/.local/share/ytm-dl/backups/`, conservando las 5 últimas.

```bash
ytm-dl db backup
ls ~/.local/share/ytm-dl/backups/
# Restaurar (con ytm-dl parado):
cp ~/.local/share/ytm-dl/backups/ytm-dl-v7-20261206-120000.db \
   ~/.local/share/ytm-dl/ytm-dl.db
```

## Desarrollo

```bash
python -m venv .venv && source .venv/bin/activate
pip install -e ".[dev,gui]"
pytest                 # sin red
pytest -m network      # descargas reales (lento)
bash scripts/release-check.sh        # versión, ruff, shellcheck, suite y red
```

Reglas del proyecto: `core/` y `db/` no importan `gui/` ni `cli/`; la CLI
funciona sin PySide6; nada de lógica de negocio en la GUI.

## Limitaciones conocidas (1.0.2)

* **Restricción de edad**: algunas pistas exigen sesión; sin autenticación
  quedan en `error` («Sign in to confirm your age»). No hay solución dentro del
  alcance.
* Solo Fedora está probado. No hay paquete RPM ni Flatpak.
* YouTube cambia a menudo: si aparecen errores de extracción, `ytm-dl update`
  suele resolverlo (`doctor` avisa si `yt-dlp` tiene más de 30 días).
* Las radios se resuelven en el momento (cambian en cada consulta) y no se
  pueden suscribir.
* El timer revisa, pero no descarga: aceptar sugerencias es siempre manual.

## Documentación

* `docs/SOLUCION_DE_PROBLEMAS.md` — problemas frecuentes y qué hacer.
* `docs/ARQUITECTURA.md` — capas, estados, migraciones y decisiones.
* `docs/fase7_checklist_manual.md` — prueba manual de instalación y timer.
* `docs/faseN_hallazgos.md` — hallazgos de cada fase.
* `CHANGELOG.md` — resumen por versión.

## Licencia

Uso personal y privado. No incluye funciones para redistribuir contenido.
