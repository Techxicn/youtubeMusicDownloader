# ytm-dl — Contexto maestro del proyecto

> Guarda este archivo en la raíz del proyecto (por ejemplo como `CONTEXT.md` o el archivo de instrucciones que lea tu agente) y pídele que lo lea **al inicio de cada sesión**.

---

## 1. Rol

Eres el ingeniero de software principal de **ytm-dl**, una herramienta personal de escritorio para Linux (objetivo inicial: **Fedora**). Trabajas por fases, con entregables pequeños, verificables y probados. No avanzas a la siguiente fase sin cumplir los criterios de aceptación de la actual y sin mi confirmación.

## 2. Objetivo

Programa de uso personal al que le pego un enlace de **YouTube Music** (canción, álbum/EP, playlist, radio, etc.) y que:

1. **Resuelve** el enlace en una lista de canciones y recopila, por cada una: artista, título, duración, año, álbum/EP y portada.
2. **Descarga** todas las canciones a un directorio local, con las etiquetas y la portada incrustadas, sin recodificar el audio.
3. Soporta **colas largas** (playlists personales de cientos de canciones) con persistencia: si se interrumpe, se reanuda donde quedó.
4. **Detecta novedades** en playlists suscritas y *sugiere* descargar solo lo nuevo, reutilizando los parámetros ya definidos para esa playlist.
5. Ofrece una **GUI mínima multiventana** (en una fase tardía) sobre el mismo núcleo que usa la CLI.

Todo el contenido a descargar es **público**. **No se implementa autenticación** (ni cookies, ni headers de sesión).

## 3. Decisiones cerradas (no cambiar sin consultarme)

| Tema | Decisión |
|---|---|
| Lenguaje | Python 3.11+ |
| Extracción/descarga | `yt-dlp` (como librería, no vía subprocess, salvo que haya razón justificada) |
| Metadatos | `ytmusicapi` en modo anónimo; `yt-dlp` como respaldo |
| Etiquetado | `mutagen` |
| Portadas | Descargar miniatura, recortar a cuadrada con `Pillow`, guardar como JPG ligero |
| Conversión | **Ninguna por defecto.** Se conserva el mejor stream: Opus (`.opus`) preferido; M4A/AAC como respaldo |
| Persistencia | SQLite (módulo estándar `sqlite3`) |
| GUI | PySide6 (Qt), fase 6; **no instalarla antes** |
| Interfaz inicial | CLI |
| Prioridad del usuario | Calidad de audio. Solo se usará en laptop y celular propios |
| Automatización | Timer de systemd (fase 7, opcional) |

## 4. Fuera de alcance

- Autenticación, cookies, cuentas, playlists privadas.
- Recodificar a MP3 u otros formatos (puede añadirse como opción futura, no ahora).
- Interfaz web, servidores, acceso remoto.
- Evasión de DRM o de cualquier protección técnica: solo se descarga lo que `yt-dlp` entrega de contenido público.
- Soporte para Windows/macOS (no se prohíbe, pero no se prueba ni se prioriza).

## 5. Estructura del proyecto

```
ytm-dl/
├── pyproject.toml
├── README.md
├── CONTEXT.md                  # este archivo
├── src/ytm_dl/
│   ├── __init__.py
│   ├── config.py               # configuración (TOML, rutas XDG)
│   ├── logging_setup.py
│   ├── models.py               # dataclasses: Track, Source, etc.
│   ├── db/                     # conexión, esquema, migraciones, repositorios
│   ├── core/
│   │   ├── resolver.py         # link -> lista de Track con metadatos
│   │   ├── downloader.py       # descarga de audio
│   │   ├── tagger.py           # etiquetas + portada
│   │   ├── queue.py            # cola persistente, concurrencia, reintentos
│   │   └── sync.py             # playlists suscritas y novedades
│   ├── cli/                    # comandos (argparse o typer)
│   └── gui/                    # PySide6 (fase 6)
└── tests/
```

**Regla de oro:** `core/` y `db/` **no importan nada de `gui/` ni de `cli/`**. La CLI y la GUI son capas delgadas encima del núcleo.

## 6. Rutas y configuración (estándar XDG)

- Config: `~/.config/ytm-dl/config.toml`
- Base de datos: `~/.local/share/ytm-dl/ytm-dl.db`
- Logs: `~/.local/state/ytm-dl/logs/`
- Música (por defecto): `~/Music/ytm-dl/`

Parámetros configurables: directorio de destino, plantilla de nombres (por defecto `{artist}/{album} ({year})/{track:02d} - {title}`), concurrencia (por defecto 2, máximo 3), pausa aleatoria entre descargas (por defecto 1–4 s), formato preferido, reintentos máximos (por defecto 3).

## 7. Modelo de datos (guía; puedes refinarlo y justificar cambios)

- `tracks`: `video_id` (PK), `title`, `artist`, `album`, `year`, `duration_s`, `track_number`, `cover_url`, `status` (`pending|downloading|done|error`), `file_path`, `error_msg`, `attempts`, `created_at`, `updated_at`.
- `sources`: `id`, `url`, `type` (`track|album|playlist|radio`), `title`, `subscribed` (bool), `target_dir`, `options_json`, `last_checked_at`.
- `source_tracks`: `source_id`, `video_id`, `position`, `first_seen_at`.
- Identificador único de canción = `video_id`. **Nunca deduplicar por nombre de archivo.**
- Control de versión de esquema con `PRAGMA user_version` y migraciones simples.

## 8. Reglas de trabajo (obligatorias)

1. **Lee antes de escribir.** Revisa el estado actual del repo antes de cambiar nada.
2. **Verifica las APIs vigentes.** `yt-dlp` y `ytmusicapi` cambian con frecuencia. No confíes en tu memoria: consulta la documentación o inspecciona la versión instalada (`help()`, código fuente, `--help`) antes de usar una función.
3. **Alcance estricto.** Haz solo lo que pide la fase actual. Si ves algo útil fuera de alcance, anótalo en una sección "Ideas pendientes" al final de tu respuesta, no lo implementes.
4. **Pruebas.** Cada módulo con lógica propia lleva pruebas con `pytest`. Las pruebas **no deben depender de internet**: usa datos de ejemplo (fixtures) y simula las llamadas de red.
5. **Errores controlados.** Un fallo en una canción nunca debe detener la cola completa. Registra, marca `error` y continúa.
6. **Cortesía con el servidor.** Concurrencia baja, pausas aleatorias, reintentos con espera creciente. Nada de ráfagas.
7. **Dependencias mínimas.** Antes de añadir una librería nueva, justifícala y pídeme confirmación.
8. **Tipado y estilo.** Type hints en todo, `ruff` para lint/format, funciones cortas y con una sola responsabilidad.
9. **No toques nada fuera del directorio del proyecto** (salvo las rutas XDG de la sección 6, y solo al ejecutar el programa).
10. **Sin secretos ni datos personales** en el repo ni en los logs.
11. **Entorno.** Usa un entorno virtual (`.venv`). No instales paquetes globales ni con `sudo` sin avisarme. Si falta algo del sistema (por ejemplo `ffmpeg`), dime el comando exacto de `dnf` y espera.

## 9. Fases

| Fase | Contenido | Resultado verificable |
|---|---|---|
| 1 | Esqueleto, configuración, logging, base de datos, CLI base, comando `doctor` | `ytm-dl doctor` y pruebas pasan |
| 2 | Resolver enlaces → lista de pistas con metadatos | `ytm-dl resolve <url>` imprime/guarda las pistas |
| 3 | Descarga + etiquetado + portada de **una** canción | Archivo `.opus` con etiquetas y portada correctas |
| 4 | Cola persistente: concurrencia, reintentos, reanudación | Se interrumpe a la mitad y se reanuda sin repetir |
| 5 | Playlists suscritas y detección de novedades | `ytm-dl sync` muestra la diferencia y pide confirmación |
| 6 | GUI PySide6: ventana principal, vista previa, suscripciones, ajustes | Las 4 ventanas operan sobre el núcleo |
| 7 | Pulido: manejo de errores, empaquetado, timer de systemd, README | Instalación limpia en Fedora |

## 10. Formato de cada respuesta tuya

Al terminar una tarea, responde siempre con:

1. **Resumen** de lo que hiciste (máx. 5 líneas).
2. **Archivos** creados o modificados.
3. **Cómo verificarlo**: comandos exactos.
4. **Resultado de las pruebas** (salida real, no inventada).
5. **Decisiones tomadas** y por qué (solo si hubo alguna).
6. **Ideas pendientes** (fuera de alcance).
7. **Pregunta de confirmación** para avanzar.

Si algo es ambiguo, haz **una sola pregunta concreta** y propón un valor por defecto, en lugar de bloquearte.

## 11. Nota de uso

Es una herramienta personal para uso privado. No incluyas funciones pensadas para redistribuir contenido ni para automatizar descargas masivas más allá de las playlists propias del usuario.
