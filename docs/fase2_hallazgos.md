# Fase 2 — Hallazgos reales de la API

Fecha de la exploración: 2026-12-05. Versiones: `ytmusicapi 1.12.4`,
`yt-dlp 2026.11.23`, Python 3.14.10. Todo se comprobó con llamadas reales
(sin autenticación) antes de escribir el código de normalización.

## Enlaces de prueba usados

| Tipo | Enlace | Resultado |
|---|---|---|
| Canción | `watch?v=GaEG7K2xs6o` | «Mi Deseo» — Paco Amoroso |
| Álbum | `playlist?list=OLAK5uy_nlyLo7NWbsfom-CbEH4vpxghVIaoegeYc` | «HELLBOY» — Lil Peep, 16 pistas |
| Playlist | `playlist?list=PLnmGglTWI8qttk2Dsmftf7CW4dKvesiTq` | 123 pistas, 82 álbumes distintos |
| Radio | *(no la aportó el usuario)* → derivada de la playlist: `watch?v=D_QLxj8jCF0&list=RDAMVMD_QLxj8jCF0` | 148 pistas devueltas para `limit=100` |

## `ytmusicapi`: qué devuelve cada método

### `get_song(videoId)`

Devuelve la respuesta del *player* de YouTube (`videoDetails`,
`streamingData`, `microformat`), **no** metadatos musicales:

* `videoDetails.author` es el canal («Paco Amoroso - Topic»), no el artista.
* `album`, `year` y `trackNumber` **no existen**.
* `lengthSeconds` viene como texto.

Conclusión: no sirve para resolver metadatos. Se usa `get_watch_playlist`.

### `get_watch_playlist(videoId=…)`

Devuelve la cola que genera YouTube Music al pulsar play. Campos por pista:
`videoId`, `title`, `length` (`"2:56"`), `thumbnail` (lista de miniaturas),
`artists` (lista de `{name, id}`), `album` (**objeto** `{name, id}`), `year`
(texto), `videoType` (`MUSIC_VIDEO_TYPE_*`) y, si existe, `counterpart` (el
videoclip equivalente).

* `limit` es un **mínimo**, no un máximo: con `limit=1` devolvió 50 entradas.
  Para una canción se toma la entrada cuyo `videoId` coincide con el semilla.
* Para radios (`playlistId=RD…`) con `limit=100` devolvió **148** pistas: hay
  que recortar en cliente y contarlo en el resumen.
* `radio=True` y `radio=False` devolvieron el mismo número de pistas; el
  contenido sí cambia. Se usa `radio=False` con `playlistId` explícito para
  que la resolución sea reproducible.

### `get_playlist(playlistId, limit=None)`

* `limit=None` trae **todas** las pistas que declara `trackCount` (123 de 123,
  16 de 16). No hay que paginar a mano.
* Cada pista trae `duration_seconds` (entero), `album` como **objeto**
  `{name, id}`, `artists`, `videoType`, `isAvailable`, `duration` (`"3:53"`).
* **No trae `year` ni `trackNumber`.** El `year` del objeto playlist (p. ej.
  `"2026"`) es el de la playlist, no el de las canciones: no se usa.
* 2 de las 123 pistas no traían `album`; ninguna venía sin `videoId` ni
  marcada como no disponible en esta playlist.

### `get_album(browseId)`

* Devuelve `year`, `trackCount`, `artists` (artista del álbum), `thumbnails`,
  `type` («Album», «EP»…), `audioPlaylistId` y `tracks` con `trackNumber`.
* **`album` en cada pista es un string** (`"HELLBOY"`), no un objeto: el
  normalizador acepta ambas formas.
* El `audioPlaylistId` de un álbum es exactamente el `OLAK5uy_…` del enlace,
  pero la relación inversa no existe en la librería: para un enlace `OLAK5uy_…`
  hay que pedir la playlist y sacar el `album.id` (`MPREb_…`) de la primera
  pista; con ese id se consulta `get_album` y se obtiene año y `trackNumber`.

## Radios y prefijos

Listas que empiezan por `RD` son radios/mixes (`RDAMVM…` en radios de canción,
`RDEM…`, `RDCLAK…`, `RDAMPL…`). El enlace de radio sin `v=` (`playlist?list=RD…`)
también aparece; se acepta pero no se puede resolver sin semilla y se devuelve
un error claro.

## Portadas

Las miniaturas de `googleusercontent.com` terminan en `=w60-h60-l90-rj` o
`=w544-h544-l90-rj`. **Reescribir el sufijo a `=w1200-h1200-l90-rj` funciona**:

| Sufijo | Respuesta | Tamaño |
|---|---|---|
| `=w60-h60-l90-rj` | 200 `image/jpeg` | 2 569 B |
| `=w544-h544-l90-rj` | 200 `image/jpeg` | 60 440 B |
| `=w1200-h1200-l90-rj` | 200 `image/jpeg` | 140 013 B |

No hay que descargar nada para elegir: se ordena por área y se sube el sufijo.
Las miniaturas de `yt-dlp` (`i.ytimg.com/vi/<id>/…`) no traen `width/height`,
así que se toma la última de su lista (la de mayor preferencia).

## Respaldo con `yt-dlp`

`extract_info(url, download=False)` sobre una canción devuelve exactamente los
campos que faltan en otros sitios: `track`, `artist`, `artists`, `album`,
`album_artist`, `release_year` (entero), `duration` (entero), `thumbnails`
(lista sin tamaños) y `video_type` (null para audio). Se usa **solo para
huecos**: nunca sobrescribe un valor que ya venía de `ytmusicapi`.

## Tipos de vídeo encontrados

En la playlist de 123 pistas aparecen `MUSIC_VIDEO_TYPE_ATV` (audio oficial),
`MUSIC_VIDEO_TYPE_OMV` (videoclip oficial) y `MUSIC_VIDEO_TYPE_UGC` (contenido
de usuario). Se guardan abreviados (`ATV`, `OMV`, `UGC`) en `tracks.video_type`
y **no se filtra nada**: la fase 3 decidirá si un OMV/UGC se descarga igual.

## Caché de álbumes (por qué importa)

Playlist de prueba: 123 pistas, **82 álbumes distintos**, 121 pistas con
`album.id` (2 sin álbum → respaldo `yt-dlp`).

* Con caché: 82 consultas de álbum + 39 aciertos de caché + 2 de `yt-dlp`.
* Sin caché: 121 consultas de álbum (una por pista con álbum).

Medido en la ejecución real: 75 s con caché (incluye pausas de cortesía).

## Esquema: por qué la migración v2

Se añadieron tres columnas a `tracks`, todas justificadas por datos reales:

| Columna | Motivo |
|---|---|
| `album_artist` | `get_album` da el artista del álbum, distinto del artista de la pista (feat., compilaciones) |
| `album_id` | `MPREb_…`: agrupa y permite (fase 4+) reutilizar el enriquecimiento |
| `video_type` | `ATV/OMV/UGC` no cabía en ninguna columna existente y la fase 3 lo necesita |

`album_artist`/`album_id`/`video_type` son `TEXT` nullable: los huecos se
representan con `NULL` (nunca con cadenas vacías ni valores inventados).

## Rarezas y límites

* `title` de una pista puede venir vacío en contenido retirado; se omite.
* Entradas sin `videoId` (eliminadas/bloqueadas) no se pueden ni guardar; se
  omiten con `WARNING` y motivo en el resumen.
* Una misma canción puede aparecer dos veces en una playlist; la clave
  `(source_id, video_id)` no permite duplicados, así que se conserva la
  primera aparición y la segunda se cuenta como omitida («repetida»).
* `get_playlist` no devuelve las pistas de playlists privadas: error definitivo,
  sin reintentos.
* El servidor devuelve `trackCount` que puede no coincidir con lo recibido
  (playlist modificada durante la consulta); se registra en el log.
* `browse/MPREb_…` y `playlist?list=OLAK5uy_…` describen el mismo álbum con
  dos URLs canónicas distintas: se guardan como fuentes separadas (documentado,
  no se deduplica por título).
* Los fixtures de `tests/fixtures/` se recortaron a los campos que usa el
  normalizador y se anonimizaron (título y autor de la playlist; los metadatos
  de canciones son catálogo público). `playlist.json` conserva 40 de las 123
  pistas y el `trackCount` real.
