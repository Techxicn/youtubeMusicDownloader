# Fase 3 — Hallazgos reales de descarga, remux y etiquetado

Fecha: 2026-12-05. Versiones: `yt-dlp 2026.11.23`, `mutagen 1.48.1`,
`Pillow 13.0.0`, `ffmpeg 9.0.1` (static build, con `libopus`), Python 3.14.10.

## 1. `yt-dlp` 2026 exige un runtime de JavaScript (EJS)

Al pedir los formatos de una canción sin runtime aparece:

```
WARNING: [youtube] No supported JavaScript runtime could be found. Only deno is enabled
by default; to use another runtime add --js-runtimes RUNTIME[:PATH] to your command/config.
YouTube extraction without a JS runtime has been deprecated, and some formats may be missing.
```

* `--js-runtimes` por defecto es `['deno']` (no instalado aquí).
* `node` funciona, pero hay que habilitarlo explícitamente.
* En la API de Python el parámetro es un **dict** `{"deno": {}, "node": {}}`; pasar
  `{"node": None}` revienta con `AttributeError: 'NoneType' object has no attribute 'get'`
  (bug de esta versión). Con `{}` va bien.
* `ytm-dl` pasa ambos runtimes y `doctor` comprueba `deno` (preferido) o `node`:

```
✔ runtime JavaScript (yt-dlp): node v24.12.0 (/home/…/node)
```

Instalación en Fedora (no se ejecuta, solo se sugiere):
`sudo dnf install deno` (Fedora 39+) o `sudo dnf install nodejs`.

## 2. Formatos de audio reales de una canción (ATV)

`yt-dlp -F` sobre `GaEG7K2xs6o` (43 formatos, los de audio):

| format_id | ext | códec | abr | muestreo | tamaño |
|---|---|---|---|---|---|
| 251 | webm | opus | 137.55 kbps | 48 kHz | 3.0 MB |
| 250 | webm | opus | 69.4 kbps | 48 kHz | 1.5 MB |
| 249 | webm | opus | 52.5 kbps | 48 kHz | 1.1 MB |
| 140 | m4a | mp4a.40.2 (AAC) | 129.6 kbps | 44.1 kHz | 2.8 MB |
| 139 | m4a | mp4a.40.5 (HE-AAC) | 48.9 kbps | 22.05 kHz | 1.1 MB |

**Opus siempre viene dentro de WebM** (no hay contenedor Ogg en YouTube), y `mutagen`
no etiqueta WebM: de ahí el remux.

## 3. Remux WebM → Ogg: cero recodificación (comprobado)

`ffmpeg -i in.webm -map 0:a:0 -c:a copy -vn out.opus` tarda 0,08 s por canción.

Prueba de que **no se recodifica** (misma canción: *Exit Music (For A Film)*):

```
webm original      : 13253 paquetes · 4523910 bytes de payload · sha256=a60b0432…a47a79
remux manual       : 13253 paquetes · 4523910 bytes de payload · sha256=a60b0432…a47a79
.opus final (ytm-dl): 13253 paquetes · 4523910 bytes de payload · sha256=a60b0432…a47a79
```

Los 13 253 paquetes Opus son idénticos byte a byte. El MD5 del PCM decodificado
completo **sí** difiere (8 muestras de 12 722 560): es el *pre-skip*/recorte de
Ogg, no una recodificación. La tasa que muestra `ffprobe` en el `.opus` incluye la
portada incrustada (≈+7 kbps), por eso sale algo mayor que el `abr` del stream.

## 4. Etiquetado con `mutagen`

* **Opus** (`OggOpus`): `TITLE`, `ARTIST`, `ALBUM`, `ALBUMARTIST`, `DATE`,
  `TRACKNUMBER` y `METADATA_BLOCK_PICTURE` con un `mutagen.flac.Picture`
  (`type=3`, `mime=image/jpeg`, base64 de `Picture.write()`).
* **M4A** (`MP4`): `©nam`, `©ART`, `©alb`, `aART`, `©day`, `trkn` (tupla `(n, 0)`)
  y `covr` con `MP4Cover(..., FORMAT_JPEG)`.
* Los campos vacíos no se escriben: una pista sin álbum no lleva `ALBUM` ni `None`.
* Tras escribir se relee y se comparan campo a campo; si algo no cuadra, se lanza
  `TaggerError` y la pista queda en `error`.
* `ffprobe` del `.opus` etiquetado muestra un segundo stream `video: mjpeg` con
  `disposition.attached_pic=1`: **es la portada**, no vídeo. `probe_media` lo
  ignora (`has_video` sólo cuenta streams sin `attached_pic`).

## 5. Portadas

* `=w1200-h1200-l90-rj` devuelve 140 KB–290 KB en JPEG; el recorte cuadrado +
  calidad 90 deja 250–292 KB, dentro del objetivo de 300 KB sin bajar resolución.
* Las canciones que solo tienen vídeo (OMV/UGC) traen miniaturas de **479×479**:
  no se amplían (regla de la fase) y quedan en ~13–35 KB.
* `cover.jpg` se escribe una vez por carpeta de álbum y no se sobrescribe.

## 6. ATV / OMV / UGC observados en la playlist real (123 pistas)

* **ATV** (121 pistas): descarga directa, con álbum/año/nº de pista.
* **OMV sin contraparte** (1): `Deftones — Lovers` (`84eZbbhIpQw`), sin álbum, año
  2021. Se descarga el audio del videoclip y queda anotado en `source_note`.
  En esta playlist **ningún OMV traía `counterpart`**, así que la regla
  «OMV → audio ATV» solo está cubierta por pruebas unitarias y por datos de la
  fase 2 (el campo existe y se guarda en `counterpart_video_id`).
* **UGC** (1): `Argty Subs — MX - Deftones | Lyrics & Sub Español`
  (`4PqmVUilqRo`), sin álbum ni año. Se descarga y se marca como no oficial.
* El UGC no tenía `duration_s` en la BD (la API no lo dio), así que la
  verificación de duración se salta para esa pista (no hay contra qué comparar).

## 7. Rutas: lo que la ejecución real destapó

La primera descarga de `Lovers` (sin álbum, año 2021) fue a
`Deftones/(2021)/Lovers.opus`. Corregido: si falta el álbum, el segmento entero
pasa a `Sencillos` y el año no se usa como carpeta (`Deftones/Sencillos/…`).
Prueba añadida.

Ejemplos reales ya descargados:

```
Radiohead/OK Computer OKNOTOK 1997 2017 (2017)/04 - Exit Music (For A Film).opus
Deftones/Sencillos/Lovers.opus
Argty Subs/Sencillos/MX - Deftones | Lyrics & Sub Español.opus
Deftones/Saturday Night Wrist (2006)/12 - Rivière.opus
ScHoolboy Q/Oxymoron (2014)/Collard Greens (feat. Kendrick Lamar).opus
```

La pista con invitado cae en `ScHoolboy Q/…` gracias a `{album_artist}` (con
`{artist}` habría caído en una carpeta propia distinta del resto del álbum).

## 8. Tiempos y pesos reales (para dimensionar la cola de la fase 4)

| Paso | Medido |
|---|---|
| Resolver una canción (watch + álbum) | 1,5–2,5 s |
| Descargar 3–5 MB (format 251) | 2–4 s |
| Remux a Ogg | 0,08 s |
| Portada (descarga + recorte) | 0,3–0,8 s |
| Etiquetado + relectura | < 0,1 s |
| **Total por canción (CLI)** | **6–9 s** |
| Peso final | 3,8–5,3 MB por canción |

Con concurrencia 2 y pausas de 1–4 s, una playlist de 123 pistas estaría en el
orden de 8–12 minutos solo de descarga: la fase 4 debe reutilizar la portada por
álbum (ya memoizada) y no repetir el enriquecimiento.

## 9. Límites y rarezas

* No se ha visto ningún `HTTP 429` ni bloqueo por volumen con ~30 peticiones
  seguidas (resolución + 5 descargas). Aun así, `yt-dlp` va con `retries: 0`:
  el reintento pertenece a la fase 4.
* `yt-dlp` deja el archivo en el directorio que se le indica (`paths.temp`) y
  devuelve la ruta en `requested_downloads[0].filepath`; esa ruta es la que se
  remuxea. Nada se escribe directamente en el destino final.
* Un fallo a mitad deja el temporal en `music_dir/.ytm-dl-tmp/<video_id>-<pid>/`
  y el servicio lo borra siempre (`shutil.rmtree(ignore_errors=True)`), también
  en el camino de error.
* El nombre definitivo se decide **después** de conocer el formato real: si se
  pidió Opus y YouTube solo dio AAC, el archivo acaba en `.m4a` y se avisa.
* Colisión de nombres: se añade ` [video_id]` antes de la extensión; nunca se
  pisa un archivo que pertenezca a otra pista.
