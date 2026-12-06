# Fase 5 — Hallazgos: suscripciones, novedades y audio oficial

Medido en este equipo (Fedora 44, Python 3.14.9, ytmusicapi 1.11.x, yt-dlp
2026.11.23). Los artefactos de exploración están en
`~/.hermes/cache/scratch/fase5/`.

## 1. Paso 0.1 — ¿Se puede sustituir un OMV por su audio oficial (ATV)?

### Lo que devuelve la API

Con el álbum HELLBOY (`MPREb_XJuqoI2ouSf`, 16 pistas):

| Consulta | Resultado |
| --- | --- |
| `get_album(browse_id)` | 16 pistas, **todas `MUSIC_VIDEO_TYPE_OMV`**, ninguna con `counterpart` |
| `get_watch_playlist(video_id)` de un OMV | la pista y la radio; `counterpart` ausente y `videoType` OMV |
| `get_song(videoId)` | solo `videoDetails`/`streamingData`: no hay versiones alternativas |
| `search(query, filter="songs")` | **sí** aparecen los ATV |

`get_album` no expone el ATV de esas canciones: el álbum de YouTube Music apunta
a los videoclips. La única vía práctica es la **búsqueda por canción**, y funciona
mejor de lo esperado: para las 16 pistas de HELLBOY hay exactamente un ATV con el
mismo título normalizado, la misma duración y el mismo álbum.

### Regla implementada (`core/matching.py` + `Resolver._lookup_counterpart`)

Solo se aplica a `OMV` **sin** contraparte conocida:

1. Búsqueda `"{título} {artista}"` con `filter="songs"`, límite 10.
2. Candidato válido = `videoType` ATV, otro `videoId`, título normalizado igual y
   duración ±3 s (si falta la duración en cualquiera de los dos lados, se
   descarta).
3. Si ambos conocen el álbum, deben coincidir (normalizado); si ambos listan
   artistas, al menos uno en común.
4. **Un único candidato** ⇒ se guarda como `counterpart_video_id`. Con dos o más
   se deja el OMV y se registra `ambiguo: N candidatos ATV`.
5. El resultado se cachea por `(título, artista, duración)` dentro de la
   resolución, así una misma canción no se busca dos veces.

Normalización: minúsculas, sin acentos (NFKD), sin `(feat. …)`, `(with …)`,
`(prod. …)`, sin corchetes y sin puntuación. Los paréntesis **no** de
colaboración (`(Remastered)`, `(Live)`) no se eliminan: si cambian el título
normalizado, no se sustituye.

### Coste

| Escenario | Antes | Después |
| --- | --- | --- |
| Resolver el álbum HELLBOY (16 OMV) | 1,9 s | **9,7 s** (16 búsquedas × ~0,5 s) |
| `sync` de una lista (sin enriquecer) | — | no busca contrapartes (enriquecer solo lo nuevo) |

Es un coste aceptable: solo se paga al resolver por primera vez o al enriquecer
pistas nuevas, nunca en `sync`.

### Resultado real sobre HELLBOY (`download <álbum> --force`)

* 16/16 OMVs obtuvieron contraparte ATV (`counterpart_video_id` guardado).
* Duración medida ahora **coincide con el catálogo** en las tres que antes
  diferían:

| Pista | Duración BD | OMV (fase 4) | ATV (fase 5) | Tamaño antes → después |
| --- | --- | --- | --- | --- |
| hellboy | 178 s | 187 s | **177 s** | 2,60 → 2,60 MiB (123,0 kbps) |
| cobain (feat. Lil Tracy) | 151 s | 133 s | **150 s** | 2,10 → 2,37 MiB |
| girls (feat. Horse Head) | 241 s | 234 s | **240 s** | 3,54 → 3,67 MiB |

* **Bonus**: `79D2CMNz140` («the last thing i wanna do»), que en la fase 4 era
  error permanente por muro de edad, se descargó desde su ATV `qEuZWnpsnt4`.
  Solo queda `cpSH_SzOfM0` («fucked up») en error: su ATV (`EJRIG7KFyjE`) también
  exige sesión («Sign in to confirm your age»).
* Biblioteca del álbum: 15 archivos de audio, **sin sufijos `[video_id]`**, sin
  duplicados y `.ytm-dl-tmp` vacío. El archivo viejo se reemplaza en su ruta
  (misma ruta) y, si la ruta cambia, `DownloadService` borra el anterior **solo
  si está dentro de `music_dir`**.
* La nota de fuente pasa a «OMV: se descarga el audio de la contraparte ATV» y
  esas pistas **ya no** se listan como fuente no oficial (se corrigió el resumen
  de la cola, que marcaba cualquier nota).

Conclusión: para álbumes cuyos tracks son videoclips **sí hay mejora real** de
calidad, y el mecanismo es barato y conservador (ante ambigüedad no toca nada).

## 2. Paso 0.2 — Resolución incompleta

* Si `trackCount` declarado > pistas recibidas, se repite `get_playlist` hasta
  **2 veces** con espera (1 s, 2 s) y se registra `stats.incomplete_retries`.
* Si sigue corta, `ResolveResult.incomplete = True` y la fuente lo trata como
  anomalía. El álbum compara además `trackCount` con sus pistas.
* En `sync` una resolución incompleta **aborta** la revisión sin tocar nada
  (probado con una respuesta truncada a 3 de 123: tres peticiones, aborto y
  `last_check_error`).

## 3. Migración v5

| Cambio | Para qué |
| --- | --- |
| `sources.external_id` | playlist id o browse id, para volver a consultar sin re-parsear la URL |
| `sources.last_changed_at` | cuándo se detectó la última novedad/desaparición |
| `sources.last_track_count` | tamaño de la última revisión correcta |
| `sources.last_check_error` | motivo del último fallo (NULL si fue bien) |
| `source_tracks.last_seen_at` | foto: cuándo se vio cada pista por última vez (backfill desde `first_seen_at`) |
| `source_tracks.removed_at` | dejó de estar en la lista (sin borrar nada; se limpia si vuelve) |
| `suggestions` | novedades pendientes por fuente+pista (`kind` new/duplicate, `note`, `found_at`, `dismissed_at`, `accepted_at`) |

`options_json` documentado: `{"format": "opus|m4a", "template": "…"}`, con la
carpeta en `sources.target_dir`. Se valida al guardar (formato permitido y
plantilla con `{title}` y campos conocidos) y al leer; si una suscripción vieja
tiene opciones corruptas, se avisa y se usan las globales.

## 4. Motor de `sync`

* **Ruta rápida**: se resuelve la lista con `enrich=False` (una petición para
  playlists, dos para álbumes con `OLAK…`). Solo las pistas nuevas se enriquecen
  (álbum, año, portada y contraparte ATV).
* **Clasificación**: nueva → sugerencia; `video_id` ya `done` por otra fuente →
  solo se vincula; ya en la BD pero no descargada → se vincula y queda en cola;
  misma canción con otro `video_id` y duración ±2 s → sugerencia con aviso;
  ausente → `removed_at`; devuelta → se limpia `removed_at` y no es novedad.
* **Sugerencias y cola**: `claim_next()` y `pending_count()` excluyen las pistas
  con sugerencia sin aceptar, así un `queue run` global **nunca** descarga algo
  que no se haya confirmado. Aceptar marca `accepted_at` y devuelve la pista a
  `pending`; descartar pone `dismissed_at` y no vuelve a proponerse.
* **Protecciones**: incompleta, vacía, error de red o caída >50 % (listas ≥10)
  ⇒ no se modifica nada, se guarda `last_check_error` y se sigue con la
  siguiente fuente. Entre fuentes hay pausa de cortesía (y +20 s si la anterior
  pareció un 429).

### Tiempos reales (playlist «ana & diana», 123 pistas)

| Operación | Tiempo |
| --- | --- |
| `sub add` (resolución completa con enriquecimiento) | **85,4 s** |
| `sync` (ruta rápida, sin novedades) | **1,4 s** (≈61× menos) |
| `sync` tras borrar 3 vínculos de `source_tracks` | 1,6 s · «3 ya estaban en tu biblioteca» |

## 5. Verificación con datos reales

1. Suscripción a la playlist de 123: línea base de 123 pistas, 123 `done`,
   0 sugerencias; `sync` → «sin novedades» en 1,4 s.
2. Borrado a mano de 3 filas de `source_tracks` (no de archivos):
   ```
   sync ana & diana: 123 pistas · 0 sugeridas · 3 biblioteca · 0 en cola ·
   0 desaparecidas · 0 devueltas (1.6 s)
   ```
   Se re-vinculan, no se sugiere nada, no se descarga nada.
3. Caída masiva simulada (copia de la BD + API que devuelve 3 de 123):
   ```
   La playlist declara 123 pistas y devolvió 3; reintento 1/2 … 2/2
   Resolución incompleta: se esperaban 123 pistas y llegaron 3
   abortado: True · error: resolución incompleta: 3 de 123 pistas
   vínculos iguales: True · sugerencias antes/después: 0 / 0
   last_check_error: resolución incompleta: 3 de 123 pistas
   ```
4. Extremo a extremo con playlist pequeña: **pendiente de la playlist del
   usuario** (sección 7).

## 6. Decisiones y límites

* Las radios no se pueden suscribir: su contenido cambia en cada consulta.
* `last_checked_at` se actualiza en cada intento; el resultado se lee en
  `last_check_error`. Así se ve «cuándo se intentó» y «qué pasó».
* Si un álbum oculta permanentemente una pista no disponible, el `sync` lo verá
  como incompleto y no aplicará cambios; es el lado seguro del diseño.
* Los muros por edad también afectan al ATV: sin cookies no hay descarga.
* Las opciones de la suscripción mandan sobre la configuración global al
  descargar desde esa fuente (`download <url>` de una fuente suscrita,
  `sub add --download-now`, `sync --yes`/`sync accept`); los flags explícitos de
  la CLI (`--format`, `--dest`) siguen ganando.

## 7. Extremo a extremo (playlist «TikTok Songs», del usuario)

1. `sub add` → línea base de **5 pistas** (fuente #15) en 5,1 s.
2. `download <url> --concurrency 2` → 5/5 descargadas, 21,2 MiB, 16 s,
   0 errores (rutas con álbum y número de pista correctos).
3. El usuario **quita** «Todo Y Nada» (Luis Miguel) y **añade 3**: dos nuevas y
   una que creía tener en la biblioteca («Ya Lo Sé Que Tú Te Vas», Juan Gabriel).
4. `sync` sin TTY (7,4 s) ⇒ **código 10**:
   ```
   «TikTok Songs» [playlist] · 7 pistas · 3.1 s
     + Alejandro Sanz — Amiga mía  [Más, 1997] 4:51 · nueva
     + Los Vaguens — Lo Que Soy  [Club De Oro, 2025] 2:42 · nueva
     + Juan Gabriel — Ya Lo Sé Que Tú Te Vas  [Cosas De Enamorados, 1982] 3:43 · nueva
     − 1 ya no están en la lista (se marcan, no se borra ningún archivo)
         Luis Miguel — Todo Y Nada
   ```
   La tercera canción **no estaba realmente en la biblioteca**: en `tracks` solo
   existe la fila recién sugerida (mismo título y artista, ningún otro
   `video_id`), así que se clasificó como nueva. El caso «ya en biblioteca» está
   cubierto por pruebas y por la simulación de la sección 5.2.
5. `sync accept --all` → descarga las **3** (9 s, 11,8 MiB), con las opciones de
   la suscripción; sugerencias a 0.
6. Comprobado después:
   * 7 pistas presentes, todas `done` y con su archivo.
   * «Todo Y Nada» sigue `done`, **marcada como retirada** y su `.opus` sigue en
     disco (3,73 MiB) junto a su `cover.jpg`.
   * `sync` de nuevo ⇒ código 0, sin novedades (idempotente).
   * `sub list`: 7 pistas · 7 hechas · 0 pendientes · 0 error.

## 8. Hallazgos para las fases siguientes

### GUI (fase 6)

* `cli.sub_cmd.source_payload(conn, source)` y `cli.queue_cmd.status_payload(conn)`
  ya devuelven dicts listos para JSON: id, título, tipo, contadores por estado,
  sugerencias pendientes, última revisión y su error. La GUI puede reutilizarlos
  tal cual.
* `core.sync.SyncResult` es la estructura por fuente: `suggested` (con `kind` y
  `note`), `library`, `queued`, `removed`, `returned`, `anomalies`, `aborted`,
  `error`, `elapsed_s`. Sin dependencias de CLI ni Qt.
* `SuggestionRepository.list_pending()` da las sugerencias con su motivo; la GUI
  puede aceptar/descartar llamando a `accept()`/`dismiss()` + `requeue()` (lo que
  hace `sync accept`).
* El motor no emite eventos: `sync` es síncrono. Para la GUI conviene ejecutarlo
  en un hilo y reportar por fuente conforme `check_all` devuelve cada resultado
  (o añadir un observador en fase 6).

### Timer de systemd (fase 7)

* `ytm-dl sync --json` (sin TTY) devuelve **0** sin novedades, **10** con
  sugerencias pendientes, **1** con anomalía. El timer puede usar 10 para
  notificar sin descargar nada por su cuenta.
* `sync --yes` requiere TTY o la bandera explícita; un `systemd` sin TTY debe
  usar `--yes` solo si el usuario acepta descargas automáticas.
* El log rotatorio ya está en `~/.local/state/ytm-dl/logs/ytm-dl.log`.
