# Arquitectura — ytm-dl 1.0.0

Documento para quien retome el proyecto. Resume capas, flujos, estados,
migraciones y las decisiones que no son obvias en el código.

## Capas y regla de oro

```
cli/  gui/            capas delgadas (argparse / PySide6)
   │      │
   └──────┴──► core/  lógica de negocio (sin Qt, sin argparse)
                │
                └──► db/  SQLite, migraciones, repositorios
```

* `core/` y `db/` **no importan** `cli/` ni `gui/` (hay una prueba que lo exige:
  `tests/test_layers.py`).
* La GUI no contiene SQL ni reglas: usa los mismos servicios que la CLI
  (`QueueRunner`, `SyncEngine`, `enqueue_selection`, `SubscriptionOptions`…).
* Todo lo que se añade al producto entra por `core/` **con pruebas**; la GUI solo
  pinta y traduce eventos a señales Qt.

## Flujo principal

1. **Resolver** (`core/urls.py`, `core/resolver.py`): clasifica el enlace,
   consulta ytmusicapi (con caché de álbumes y reintentos) y devuelve
   `ResolveResult` con `Track`s. Un álbum defectuoso se reintenta una vez; si
   persiste, la pista queda «sin enriquecer» y la resolución sigue.
2. **Persistir/encolar** (`core/persist.py`, `core/enqueue.py`): guarda fuentes,
   pistas y sugerencias. Al encolar resuelve las **opciones efectivas**
   (`core/jobs.py`: explícitas > suscripción > configuración) y las persiste en
   la pista (incluida la raíz de destino).
3. **Descargar** (`core/downloader.py`, `core/cover.py`, `core/tagger.py`,
   `core/download.py`): yt-dlp baja el mejor stream a un temporal dentro de la
   raíz efectiva; ffmpeg remuxea `-c:a copy`; ffprobe verifica duración;
   mutagen escribe etiquetas y portada; `os.replace` mueve al destino.
4. **Cola** (`core/queue.py`): reclamo atómico, conexiones por hilo, limitador
   global, enfriamiento, cortacircuitos, recuperación al arrancar, instancia
   única (`core/locks.py`). Eventos vía `QueueObserver` (la GUI los convierte en
   señales).
5. **Sincronizar** (`core/sync.py`): lista sin enriquecer (ruta rápida), compara
   con `source_tracks`, clasifica (`new|library|queued|duplicate|removed|returned`),
   aplica protecciones y crea **sugerencias** (nunca descarga).
6. **Mantenimiento** (`core/library.py`, `core/playlists.py`): mejora OMV→ATV y
   reconstruye carpetas de playlist con enlaces y `.m3u8`.
7. **Automatización** (`core/notify.py`, `core/timers.py`, `core/desktop.py`):
   revisión no interactiva, notificación deduplicada, unidades systemd e
   integración de escritorio.

## Estados de la cola

```
pending ──claim──► downloading ──ok──► done
   ▲                    │
   │                    └─error transitorio─► pending (next_attempt_at)
   │                    └─error permanente──► error
   └── queue retry / verify / --force
```

* Reclamo: `UPDATE tracks … RETURNING *` con `status='pending'`,
  `next_attempt_at <= ahora`, `wanted=1` y sin sugerencia pendiente.
* Al arrancar, toda pista en `downloading` vuelve a `pending` y se limpian los
  temporales de todas las raíces registradas.
* `attempts` cuenta fallos; `max_retries` decide cuándo dejar de reintentar.
* `wanted=0` = conocida (vinculada a una suscripción) pero no pedida: la cola la
  ignora. Así se descarga un subconjunto de una playlist sin duplicar filas.

## Modelo y migraciones

SQLite con `foreign_keys=ON`, WAL y `busy_timeout`. `PRAGMA user_version`
controla migraciones aditivas en `db/schema.py`:

| v | Contenido |
|---|---|
| 1 | `tracks`, `sources`, `source_tracks` |
| 2 | metadatos de resolución y caché |
| 3 | descarga (target, nota, tamaño…) |
| 4 | estados de cola (`next_attempt_at`, `last_error_kind`, medidas) |
| 5 | suscripciones/novedades (`external_id`, `last_seen_at`, `removed_at`, `suggestions`) |
| 6 | `tracks.wanted` (selección en la GUI) |
| 7 | opciones por descarga, `dest_roots`, `downloaded_at` |

Antes de aplicar migraciones se copia la BD con la API de SQLite
(`db/backup.py`), conservando 5 copias. Cada migración corre en su propia
transacción: si una sentencia falla, no se aplica ninguna.

`initialize_database()` devuelve `(conn, versión_inicial, versión_final)`; el
llamador cierra la conexión.

## Raíces de destino y borrados

Una pista puede vivir en la carpeta de configuración, en la de una suscripción o
en la de una descarga puntual. `tracks.target_dir` guarda la raíz **efectiva** y
`dest_roots` registra las usadas. Cualquier borrado controlado (`--force`,
`library upgrade`) comprueba `inside_roots()`: si el archivo está fuera, no se
toca y se avisa. El espacio y los temporales se gestionan por raíz.

## Carpetas de playlist

El archivo real no se mueve: se crea un **enlace físico** (o copia) en
`<raíz>/Playlists/<Nombre>/` y un `.m3u8` con rutas relativas y el orden de
`source_tracks.position` (1-based). Tras cada descarga, `refresh_track()`
comprueba que el enlace apunta al inodo actual: así `--force` y
`library upgrade` no dejan audio viejo. Nada se borra al desaparecer una pista.

## Decisiones clave (y por qué)

* **Sugerencias fuera de la cola**: `queue run` nunca descarga algo no
  confirmado. Evita sorpresas y mantiene el control del usuario.
* **Ruta rápida de sync**: listar sin enriquecer y enriquecer solo lo nuevo
  (1,4 s frente a 85 s en 123 pistas).
* **Protecciones de integridad**: lista vacía/incompleta, error de red o caída
  >50 % en listas ≥10 abortan esa fuente sin tocar estado.
* **Opciones persistidas al encolar**: sobreviven a interrupciones; el servicio
  no depende de la configuración global del momento.
* **PySide6 como extra**: la CLI funciona sin Qt; `doctor` lo informa como
  opcional.
* **Timer que solo avisa**: `SuccessExitStatus=10` y ninguna ruta de código que
  acepte o descargue desde systemd.
* **Copia antes de migrar**: 7 migraciones sobre una biblioteca real hacen que
  el respaldo automático sea obligatorio, no un extra.

## Dónde mirar

* Hallazgos con datos reales: `docs/fase2…fase6b_hallazgos.md`.
* Problemas frecuentes: `docs/SOLUCION_DE_PROBLEMAS.md`.
* Prueba manual de escritorio: `docs/fase7_checklist_manual.md`.
* Pruebas: `tests/` (657 sin red; `-m network` para descargas reales).
