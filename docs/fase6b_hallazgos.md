# Fase 6b — Hallazgos

Recorrido manual de la GUI en Fedora + correcciones de destino, fecha, carpetas
de playlist y defectos visuales.

## 1. Causa raíz del error de carpeta

Había **dos** fallos independientes y los dos se veían en el mismo flujo:

1. **La carpeta elegida no se guardaba.** `PreviewWindow.enqueue()` construía
   `SubscriptionOptions(target_dir=...)` y se las pasaba a `enqueue_selection`.
   Esa función solo las usaba para `subscribe()`; en el camino normal llamaba a
   `SourceRepository.upsert()` sin `target_dir` y a `TrackRepository` sin
   guardar carpeta, formato ni plantilla. Después, `MainWindow.start_queue()`
   creaba `QueueRunner(config)` con la configuración **global**, y
   `DownloadService` resolvía siempre `Config.music_dir`. Resultado: la elección
   se perdía en el tramo encolado → cola.
2. **Guardar Ajustes no recargaba nada.** `SettingsWindow.save()` escribía
   `config.toml` y emitía `config_saved`, pero nadie estaba conectado a esa
   señal. La ventana principal (y las vistas previas abiertas) seguían con el
   objeto `Config` viejo hasta reiniciar, de ahí la discrepancia entre
   `/home/techxicn_/Música` en Ajustes y `/home/techxicn_/Music/ytm-dl` en la
   vista previa.

En CLI el mismo defecto existía de forma parcial: las listas pasaban `--dest`,
pero una **canción suelta** lo ignoraba, y `--template` no existía.

## 2. Solución: opciones resueltas al encolar y persistidas

Migración **v7** (aditiva):

* `tracks.downloaded_at` (fecha de descarga), `target_dir`, `audio_format`,
  `filename_template`, `playlist_folder`, `playlist_numbering`.
* tabla `dest_roots(path, created_at)`.
* relleno `downloaded_at = updated_at` para las 179 pistas `done` existentes.

`core/jobs.py` define `JobOptions` y la precedencia única:

```
opción explícita de la descarga > opciones de la suscripción > configuración
```

Se resuelve **al encolar** (`enqueue_selection`, `download`) y se persiste por
pista, incluida la raíz en `dest_roots`. De ahí:

* `Ctrl+C`, `kill -9` o reinicio no cambian de carpeta: `queue run` usa lo
  persistido.
* `queue verify` y `library upgrade` funcionan con archivos en cualquier raíz
  registrada (`file_path` sigue siendo absoluta).
* el borrado controlado (`--force`, `library upgrade`) solo actúa dentro de
  `known_roots()` = configuración + raíces usadas; probado que una ruta ajena no
  se toca.
* `.ytm-dl-tmp` se crea dentro de la raíz efectiva de cada pista y la
  recuperación limpia temporales en **todas** las raíces.
* el espacio se evalúa por raíz efectiva: el preflight agrupa las pendientes
  (`pending_roots`) y la cola comprueba la raíz de cada pista reclamada. En modo
  `copy` el preflight suma el doble.

La GUI recarga la configuración al guardar Ajustes (`config_saved` →
`MainWindow._on_config_saved`) y propaga el objeto nuevo a las vistas previas
abiertas.

## 3. Columna «Descargada» y orden

* `mark_done` fija `downloaded_at`; la vista muestra hora **local**
  (`2026-12-05 21:58`) y el tooltip con segundos y zona.
* Las pistas sin descargar quedan vacías y **siempre al final** en ambos
  sentidos. Qt ordena ascendente con `lessThan` y luego invierte para
  descendente; por eso, en descendente las vacías se declaran *menores*
  (`if order == Descending: return key_a is None`). Sin ese detalle aparecían
  primeras.
* El orden usa claves tipadas (`bytes`, `%`, `epoch`), con secundario estable
  por título y `video_id`: «Tamaño» ya no ordena alfabéticamente (6,5 MiB >
  5,6 MiB).
* Menú del encabezado para mostrar/ocultar columnas; «Carpeta» y «Formato»
  ocultas por defecto. Estado, anchos y orden persisten en `QSettings`
  (`queue/header_state`, `queue/sort_column`, `queue/sort_order`).
* Con 2 000 filas, ordenar tarda < 1 s (prueba `test_two_thousand_rows_sort_quickly`).

## 4. ANSI en «Vel./Tamaño»

El hook de `yt-dlp` recibía `status["_speed_str"]`, una cadena ya formateada con
códigos de color de la consola; se reenviaba tal cual hasta la tabla. Ahora solo
se usan campos numéricos (`downloaded_bytes`, `total_bytes`, `speed`) y el texto
se construye con `format_speed()` (`1.4 MiB/s`).

Además `core/text.strip_ansi()` limpia los mensajes de error de `yt-dlp` y un
filtro de `logging` impide que cualquier registro (consola o archivo) conserve
secuencias de escape. Probado con entradas que contienen `\x1b[…m`.

## 5. «Fuente» vacía

`SourceRepository.titles_by_track()` devolvía `""` cuando `sources.title` era
NULL (álbumes creados desde la vista previa sin título). Ahora devuelve
`title` o, si no existe, `«tipo #id»` (`radio #12`, `album #7`). Se ve en las
capturas: las pistas del álbum «We Are Your Friends» muestran su título y las de
la radio, `radio #12`.

## 6. Carpeta extra por playlist

Diseño implementado en `core/playlists.py`:

```
<raíz de destino>/Playlists/<Nombre>/
    <Artista> - <Título>.opus     # hardlink por defecto
    <Nombre>.m3u8                 # rutas relativas, orden de position
```

* modos `hardlink` (defecto), `copy`, `off`; configuración global, por descarga
  (`--playlist-folder`) y por suscripción (`options_json`).
* si el enlace físico falla (`EXDEV`, operación no soportada) se copia y se
  avisa; la descarga nunca falla por esto. En `copy` el espacio se cuenta doble.
* nombres saneados con `paths.sanitize_segment` (255 bytes UTF-8); dos playlists
  con el mismo título se separan con `[id]`; colisión dentro de la carpeta usa
  `[video_id]` sin sobrescribir nunca.
* idempotente: si el enlace ya apunta al archivo real no hace nada.
* `.m3u8` UTF-8 con `#EXTM3U` y `#EXTINF:<s>,<artista> - <título>`; se regenera
  al terminar cada descarga y en `sync accept`/`queue run` por pista.
* una pista retirada (`removed_at`) conserva archivo y enlace y sale del
  `.m3u8`; nada se borra automáticamente.
* `refresh_track()` reenlaza tras `--force` o `library upgrade`: el enlace
  apunta al inodo nuevo (probado sustituyendo el archivo real).
* `library playlists rebuild [--source|--all] [--mode] [--dry-run]`.
* `source_tracks.position` es **1-based**; la numeración usa ese valor (001,
  002…). Las pruebas que llaman con 0-based también empiezan en 001.

## 7. Vista previa

* La barra se quedaba en «0 %» porque las señales de la tarea se conectaban
  **después** de `submit()`, que arranca el hilo: las primeras emisiones se
  perdían. Ahora se construye `Task`, se conectan las señales y luego
  `start()`.
* Si todas las pistas ya están descargadas no se enriquece nada: se avisa
  («Todas las pistas ya están en la biblioteca…») y las portadas se leen de las
  etiquetas incrustadas (`tagger.read_cover`), sin red.

## 8. Resultados reales

### Biblioteca real (rebuild)

```
du antes:  675M
du después: 675M
#10 ana & diana  · 123 enlaces nuevos · 123 entradas en .m3u8
#15 TikTok Songs ·   8 enlaces nuevos ·    1 entrada en .m3u8
stat: 2 12186890 .../Playlists/TikTok Songs/Alejandro Sanz - Amiga mía.opus
```

Los 8 enlaces de TikTok incluyen 7 pistas con `removed_at` (la lista cambió):
conservan archivo y enlace, y solo la vigente aparece en el `.m3u8`.

### Destino alternativo + interrupción (red real, XDG temporal)

* `download <álbum> --limit 6 --dest ~/Música/Prueba-ytm`, `kill -9` a los 22 s:
  4 `done`, 2 `downloading`, 1 `.webm.part`.
* `queue run`: «recuperación: 2 pistas a medias · 2 temporales limpiados»,
  15 `.opus` en `Prueba-ytm`, **0** en la carpeta predeterminada del sandbox.
* 1 error permanente por muro de edad (`fuck up`), esperado sin cookies.

### Flujo GUI simulado (workers + cola, XDG temporal)

`enqueue_task` con `target_dir=~/Música/Prueba-ytm-gui` y playlist TikTok:

```
001 - José José - Si Te Parece Poco.opus  nlink=2
002 - José José - Condenado.opus          nlink=2
TikTok Songs.m3u8
#EXTINF:216,José José - Si Te Parece Poco
../../José José/Soy Asi/Si Te Parece Poco.opus
```

Nada en la carpeta predeterminada.

## 9. Pruebas

* `tests/test_jobs.py` — precedencia, persistencia tras reconexión, raíces y
  rechazo de borrado fuera de ellas.
* `tests/test_playlists.py` — inodo compartido, copia, fallback, idempotencia,
  colisiones, `.m3u8`, retiradas, dry-run, reenlace tras reemplazo.
* `tests/test_text.py` — ANSI y velocidades numéricas.
* `tests/test_gui_models.py` — orden tipado, vacías al final en ambos sentidos,
  2 000 filas.
* `tests/test_gui_flow.py` — columnas ocultas/persistentes y recarga de Ajustes.

## 10. Robustez del enriquecimiento (post-cierre)

Una respuesta inesperada de `ytmusicapi` al leer un álbum (visto en vivo:
`KeyError: 'contents'`, página sin `musicResponsiveHeaderRenderer`) abortaba la
resolución entera. Ahora `Resolver._album_request()`:

1. reintenta **una vez** ante cualquier excepción que no sea de red;
2. si vuelve a fallar, registra `WARNING`, marca el álbum como fallido, cuenta
   la pista en `stats.enrich_failures` («sin enriquecer») y **sigue**: se
   conservan los metadatos de la lista y el respaldo `yt-dlp` puede completar
   lo que falte;
3. nunca propaga el error, salvo la cancelación del usuario.

La salida de `resolve` añade «Sin enriquecer: N pistas…» cuando aplica. Pruebas
en `tests/test_resolver.py::TestAlbumRobustness` con un `get_album` que lanza
`KeyError` (persistente y recuperable en el reintento).
