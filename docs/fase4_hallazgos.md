# Fase 4 — Hallazgos: cola persistente, concurrencia y reanudación

Todo lo que sigue está medido en este equipo (Fedora 44, Python 3.14.9, SQLite
3.53.1, ffmpeg 9.0.1, yt-dlp 2026.11.23, ytmusicapi 1.11.x) contra contenido
público real. Las cifras salen de los logs guardados en
`~/.hermes/cache/scratch/fase4/` durante la verificación.

## 1. Migración v4: por qué cada columna

```sql
ALTER TABLE tracks ADD COLUMN next_attempt_at TEXT;
ALTER TABLE tracks ADD COLUMN last_error_kind TEXT
    CHECK (last_error_kind IN ('transient','permanent'));
ALTER TABLE tracks ADD COLUMN size_bytes INTEGER;
ALTER TABLE tracks ADD COLUMN bitrate_kbps REAL;
ALTER TABLE tracks ADD COLUMN measured_duration_s REAL;
CREATE INDEX idx_tracks_queue ON tracks(status, next_attempt_at);
```

| Columna | Para qué |
| --- | --- |
| `next_attempt_at` | Reclamo atómico con espera: una pista que falló no vuelve a estar disponible hasta que llega su hora. Sin ella el reintento sería inmediato y gastaría los intentos en segundos. |
| `last_error_kind` | Distinguir «esto se arregla solo» (transitorio) de «esto no va a funcionar» (permanente) al revisar `queue status` y en la GUI. |
| `size_bytes`, `bitrate_kbps` | Medidas reales del archivo: permiten estimar espacio por pista sin adivinar (se usó la media de 3,3 MiB frente a los 5,5 MiB teóricos) y mostrar tamaños en la CLI. |
| `measured_duration_s` | Hay pistas sin `duration_s` en la API y hay OMVs cuya duración de catálogo no coincide con el audio. Guardar lo medido da una referencia fiable. |
| índice `(status, next_attempt_at)` | La consulta de reclamo filtra exactamente por esas dos columnas; sin índice cada reclamo recorre la tabla. |

La migración es **aditiva** (v3 → v4) y se probó sobre una base con los datos de
las fases 2 y 3; `initialize_database()` devuelve `(conn, versión_antes,
versión_después)` y aplicar dos veces no hace nada (`user_version` ya es 4).

## 2. Concurrencia: reclamo atómico y conexiones

- **Una conexión SQLite por hilo** (`connect()` dentro del trabajador), `WAL` y
  `busy_timeout=5000`. Compartir una conexión entre hilos con `check_same_thread`
  desactivado provoca `database is locked` en cuanto hay dos escrituras.
- **Reclamo en una sola sentencia** (`UPDATE … RETURNING`):

```sql
UPDATE tracks SET status='downloading', updated_at=?
WHERE video_id = (
    SELECT video_id FROM tracks
    WHERE status='pending' AND (next_attempt_at IS NULL OR next_attempt_at <= ?)
      AND (? IS NULL OR video_id IN (SELECT video_id FROM source_tracks WHERE source_id = ?))
    ORDER BY next_attempt_at IS NOT NULL, next_attempt_at, rowid
    LIMIT 1
)
RETURNING *;
```

  `UPDATE … RETURNING` es atómico: dos hilos que ejecutan esto a la vez obtienen
  filas distintas o `None`. Es la garantía de que **ninguna pista se descarga dos
  veces**, sin `SELECT` + `UPDATE` separados. Lo comprueban
  `test_no_track_is_processed_twice_with_four_workers` (4 hilos sobre 40 pistas) y
  `test_all_tracks_are_downloaded_once`.
- **Fallo aislado**: cualquier excepción de una pista se registra y el trabajador
  sigue con la siguiente. La cola solo termina cuando no quedan pistas
  reclamables.
- **Red de seguridad**: tras el `join`, si no quedan hilos vivos, ninguna pista
  puede seguir en `downloading`; las que queden se devuelven a `pending`.

## 3. Ritmo, enfriamiento y cortacircuitos

- **Limitador global** (`RateLimiter`, cerrojo + `next_slot`): garantiza que entre
  dos inicios de descarga pasan `pause_min_s…pause_max_s` (por defecto 1–4 s),
  independientemente del número de hilos. Medido: con 2 hilos, **23–25
  descargas/min** (~4,4 s por pista, sin recodificar).
- **Enfriamiento** (`CooldownGate`): 30 s → 60 → 120 → 240 → 480 → 600 s máximo.
  Mientras dura, la concurrencia efectiva es **1** (se reclama un solo permiso por
  ciclo) y se recupera tras **3 descargas buenas seguidas**.
- **Cortacircuitos**: 5 fallos **transitorios consecutivos** (sin ningún éxito en
  medio) detienen la cola con `CIRCUIT_BREAKER_MESSAGE`; las pendientes
  conservan sus `attempts` intactos porque no se tocaron. Probado con reloj falso
  (`test_circuit_breaker_stops_queue_without_burning_pending`) y el mensaje, en
  `test_circuit_breaker_message_is_clear`.
- Marcas de límite: `429`, `too many requests`, `rate limit`, `confirm you're not
  a bot` (con y sin apóstrofo tipográfico), `unusual traffic`, `try again later`,
  `quota`.
  **Corrección tras la prueba real**: «Sign in to confirm your age» contiene
  «sign in to confirm» y activaba enfriamientos inútiles. El muro por edad es
  **permanente** (no hay cookies por diseño), así que la marca genérica se
  sustituyó por la frase completa del muro anti-bot. Probado en
  `test_is_rate_limit_error`.

## 4. Estados, reintentos y clasificación

```
pending ──reclamo──▶ downloading ──éxito──▶ done
   ▲                     │
   └──transitorio────────┤ (attempts+1, next_attempt_at = ahora + 2^n s ±20 %)
                         └──permanente──▶ error
```

- Espera: `min(600 s, 2^(n-1) s)` con ±20 % de aleatoriedad (`n` = intento). Por
  defecto `max_retries = 3`; al superarlo, `error`.
- Un fallo **permanente** va a `error` sin reintento, aunque queden intentos.
- En la verificación real hubo 2 pistas con `last_error_kind = 'permanent'`:
  `79D2CMNz140` y `cpSH_SzOfM0`, ambas «Sign in to confirm your age». No hay
  forma de descargarlas sin sesión y la autenticación está fuera de alcance.

## 5. Duración: la BD no siempre es la referencia

La regla de la Fase 3 (±3 s contra `duration_s` de la BD) falló en **3 de 16**
pistas del álbum HELLBOY, todas `MUSIC_VIDEO_TYPE_OMV`:

| video_id | título | BD | medido |
| --- | --- | --- | --- |
| `s9t1ZfMZfH4` | hellboy | 178 s | 187 s |
| `HX3CtTLcwJk` | cobain (feat. Lil Tracy) | 151 s | 133 s |
| `3hlSgENWCcU` | girls (feat. Horse Head) | 241 s | 234 s |

No eran descargas truncadas: el videoclip dura lo que dura. Decisión (documentada
también en el código):

1. **Integridad** = la duración medida coincide (±3 s) con la del **stream
   descargado** (`info["duration"]` de yt-dlp). Una descarga cortada sigue
   detectándose igual.
2. Si la duración de la BD difiere más de 3 s, se acepta, se emite un **aviso**
   («la duración de la BD no coincide… se guarda la medida real») y
   `measured_duration_s` queda con el valor real.

Esto es una desviación consciente de la letra de la Fase 3 y se debe a datos
reales: usar la BD como referencia habría marcado como error permanente 3 de 16
pistas de un álbum íntegro.

## 6. Verificación con datos reales

### 6.1 Álbum completo (HELLBOY, 16 pistas)

| Ejecución | Resultado |
| --- | --- |
| 1ª (`download <álbum> --concurrency 2`) | 47 s · 11 descargadas · 5 errores: 3 por duración (falso positivo), 2 por edad (reales) |
| `queue retry --all-errors` + `queue run` | 15 s · 3 descargadas con aviso de duración · 2 errores permanentes |
| Final | 14 `done` (35,5 MiB) · 2 `error` (bloqueo por edad) |

La primera ejecución tardó más de lo que tocaba porque cada error por edad
disparaba un enfriamiento de 30 s; de ahí la corrección del punto 3.

### 6.2 Playlist «ana & diana» (123 pistas): interrupción + reanudación

1. `download <playlist>` (resolución: ~85 s para 123 pistas y sus álbumes) y, a
   mitad de la descarga, `kill -9` al proceso:

   ```
   Pistas: 139
     pending      111
     downloading  2      ← quedaron a medias
     done         24
     error        2
   temporales: 2 subdirectorios en music_dir/.ytm-dl-tmp/
   ```

2. `queue run` → «Recuperadas 2 pistas que quedaron a medias», temporales
   borrados, y a los 48 s se interrumpe con **Ctrl+C**:

   ```
   Parando: no se toman más pistas; termina la descarga en curso…
   Resumen
     descargadas:      20
     ya existentes:    24
     errores:          0
     recuperación:     2 pistas a medias · 2 temporales limpiados
     tiempo:           0m48s · 24.8 descargas/min · 74.0 MiB escritos
     pendientes:       91 (siguen en la BD)
     detenida:         interrumpido con Ctrl+C
   ```

   Código de salida comprobado con un `SIGINT` real: **130**
   (`descargadas: 4 · pendientes: 89` en la comprobación corta).

3. `queue run` final:

   ```
   descargadas:      89
   ya existentes:    48
   errores:          0
   tiempo:           3m50s · 23.1 descargas/min · 331.6 MiB escritos
   ```

**Resultado**: 123/123 pistas de la playlist `done`, 409,3 MiB. En la BD hay
145 `done` en total (playlist + álbum + 5 sencillos sueltos + 8 de la radio) y
**145 archivos de audio** en `~/Music/ytm-dl`, sin duplicados (`find` + rutas
únicas en la BD): el total de archivos coincide exactamente con el de pistas
`done`. `.ytm-dl-tmp` quedó vacío y desapareció.

### 6.3 Caída brusca y recuperación

Cubierta en el punto 6.2.1: tras `kill -9` quedaron 2 pistas en `downloading` y 2
temporales; la siguiente ejecución informó de ambas cosas y las reencoló.

### 6.4 `queue verify` con un archivo borrado a mano

```
$ rm "…/Deftones/Sencillos/Lovers.opus"
$ ytm-dl queue verify
Revisadas 137 pistas descargadas.
1 sin archivo → devueltas a pendiente:
  - 84eZbbhIpQw · Lovers (…/Deftones/Sencillos/Lovers.opus)
$ ytm-dl queue run
✔ Deftones — Lovers      (6 s, 3,8 MiB)
$ ytm-dl queue verify
Todas tienen su archivo.
```

### 6.5 Instancia única

```
$ ytm-dl queue run          # en marcha, 4 pendientes
$ ytm-dl queue run          # segundo proceso
error: ya hay otro ytm-dl ejecutando la cola; espera a que termine
       (bloqueo en ~/.local/state/ytm-dl/queue.lock)
código de salida: 1
```

### 6.6 `--dry-run`

```
$ ytm-dl download "<álbum HELLBOY>" --dry-run
Simulación (--dry-run): no se descarga nada
  fuente:    HELLBOY [album]
  resueltas: 16 pistas (omitidas: 0)
  ya hechas: 14 · por descargar: 0
  destino:   /home/techxicn_/Music/ytm-dl
  espacio:   ~0 B necesarios · 183.2 GiB libres
  formato:   opus · concurrencia 2
```

### 6.7 Radio completa

```
$ ytm-dl download "…watch?v=GaEG7K2xs6o&list=RDAMVMD_QLxj8jCF0" --limit 8
INFO La radio devolvió 50 pistas; se recortan a --limit 8
Fuente: (sin título) [radio] · 8 pistas
✔ … 8 descargadas · errores 0 · 0m24s · 19.6 descargas/min · 26.6 MiB
```

Las radios siguen siendo infinitas: `--limit` recorta y su `source_tracks` es una
foto, no una suscripción (eso es la Fase 5).

## 7. Control de espacio

- Antes: media de `size_bytes` de las pistas `done` (si hay al menos 5), si no
  5,5 MiB por pista; se compara con `shutil.disk_usage(music_dir)` (o su
  ancestro existente, por si el directorio aún no existe).
- Durante: si quedan menos de **500 MB**, parada ordenada (`SPACE_MESSAGE`) sin
  tocar las pendientes.
- Medido: 3,3 MiB de media real por pista (mín. 1,06 MiB, máx. 6,5 MiB);
  183 GiB libres antes de la playlist.

## 8. Paso 0: correcciones de la Fase 3

- **`Sencillos` sin `cover.jpg`**: `save_album_cover()` recibe `is_album`; en
  carpetas `Sencillos` no se escribe portada compartida. Verificado en la
  biblioteca real: **82 `cover.jpg` (una por álbum) y 0 en `Sencillos`**
  (pruebas `test_singles_folder_gets_no_album_cover` y `test_writes_once_and_never_overwrites`).
- **Temporales**: cada tarea usa `music_dir/.ytm-dl-tmp/<video_id>-<pid>-<thread>`;
  al arrancar se limpian restos huérfanos **solo** dentro de ese directorio y, al
  terminar, se borra si queda vacío. Comprobado tras `kill -9`.

## 9. Observaciones para las fases siguientes

### Lo que necesita la Fase 5 (novedades en playlists)

- `sources` + `source_tracks` guardan la **foto** de cada resolución;
  `SourceRepository.upsert()` no toca `subscribed` (la columna ya existe para la
  Fase 5). Para detectar novedades: resolver de nuevo, comparar `video_id`
  contra `source_tracks` y encolar solo los ausentes; `save_resolution()` ya es
  idempotente y **no toca las pistas `done`**.
- `TrackRepository.count_done(source_id=…)` y `pending_count(source_id=…)`
  permiten el resumen por fuente que pedirá la GUI.
- La duración fiable de una pista ya descargada es `measured_duration_s`; sirve
  para estimar espacio de una sincronización.
- Las radios no son comparables entre ejecuciones (su orden y contenido cambian);
  conviene tratarlas como «descarga puntual», no como suscripción.

### Lo que necesita la GUI (Fase 6)

- `QueueObserver` (en `core/queue.py`) define: `on_queue_state(state)`,
  `on_track_started(track)`, `on_track_progress(video_id, percent, speed)`,
  `on_track_done(track, outcome)`, `on_track_error(track, message, kind)` y
  `on_cooldown(seconds_left, reason)`. Se invoca desde los hilos de trabajo: la
  GUI debe reenviar a señales Qt con `QueuedConnection` (`Track` y `outcome` son
  objetos inmutables/dataclasses, seguros de pasar).
- `QueueController` expone `pause()`, `resume()`, `stop(immediate=…)` y
  `stop_requested`/`user_interrupt`; es thread-safe y no depende de Qt.
- `QueueRunner.run()` devuelve un `QueueSummary` (descargadas, errores,
  reintentos, recuperadas, bytes, tiempo, detalle de errores, fuentes no
  oficiales) que la GUI puede mostrar tal cual.
- El aviso de «fuentes no oficiales» es ruidoso en álbumes cuyos tracks son todos
  OMV (HELLBOY: 13 avisos). Para la GUI conviene mostrarlo solo como columna
  informativa (`video_type`), no como alarma.

## 10. Límites conocidos

- Pistas con muro de edad o de país: no se pueden descargar sin sesión; quedan en
  `error` con el motivo literal de yt-dlp.
- No se ha provocado un 429 real; los umbrales de enfriamiento y cortacircuitos
  son diseño prudente, validados con reloj falso.
- `kill -9` durante el `os.replace` final puede dejar el archivo movido y la fila
  en `downloading`; la recuperación la devuelve a `pending` y la descarga otra vez
  (sobrescribe con la ruta única o la misma si no hay dueño). No se observó en la
  práctica.
- El log de consola en TTY usa `\r` para la línea de estado; sin TTY (logs,
  cron) salen líneas sueltas, como en las pruebas anteriores.
