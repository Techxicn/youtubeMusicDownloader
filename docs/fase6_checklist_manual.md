# Fase 6 — Checklist manual de la GUI (Fedora, escritorio real)

Entorno esperado:

```bash
cd ~/code/youtubeMusicDownloader
source .venv/bin/activate
pip install -e ".[dev,gui]"      # instala PySide6 y pytest-qt
ytm-dl doctor                    # PySide6 debe salir ✔
```

Capturas de referencia en `docs/capturas/` (`01_principal`, `02_vista_previa`,
`03_suscripciones`, `04_ajustes`, `05_ajustes_diagnostico`).

Marca cada paso con ✅ o anota lo que falle.

## 1. Arranque

1. Ejecuta `ytm-dl gui` (o `ytm-dl-gui`).
   - **Esperado:** se abre «ytm-dl — Cola de descargas» con la tabla de la
     biblioteca (≈155 filas), la barra de estado con hechas/total y espacio libre.
2. Cierra y vuelve a abrir.
   - **Esperado:** la ventana recuerda tamaño y posición (QSettings).

## 2. Pegar un enlace de canción

1. Copia `https://music.youtube.com/watch?v=GaEG7K2xs6o` al portapapeles.
2. Pulsa **Pegar** y luego **Analizar** (o Enter).
   - **Esperado:** se abre «Vista previa», en 1–2 s aparece la fila con la
     canción y después se completan año/álbum/portada; el botón **Descargar
     seleccionadas** se habilita al terminar.
3. Pulsa **Cancelar**.
   - **Esperado:** la ventana se cierra sin encolar nada (la cola no cambia).

## 3. Álbum con pistas ya descargadas

1. Analiza `https://music.youtube.com/playlist?list=OLAK5uy_nlyLo7NWbsfom-CbEH4vpxghVIaoegeYc`.
   - **Esperado:** 16 pistas; las ya descargadas aparecen con la casilla
     desmarcada y «Ya descargada»; las 2 con muro de edad siguen visibles.

## 4. Playlist: deseleccionar y encolar solo lo marcado

1. Analiza `https://music.youtube.com/playlist?list=PLBMS2cQ-Q6hA`.
2. Desmarca 2 pistas (casilla de la primera columna).
3. Pulsa **Descargar seleccionadas**.
   - **Esperado:** mensaje «Encoladas N pistas…»; en la ventana principal esas
     pistas aparecen como **Pendientes** y las desmarcadas **no** aparecen
     (o aparecen solo si ya existían).
4. Comprueba `ytm-dl queue status` en otra terminal.
   - **Esperado:** el número de pendientes coincide con lo marcado.

## 5. Descargar, pausar, reanudar y detener

1. Con pistas pendientes, pulsa **Iniciar**.
   - **Esperado:** aparecen descargas **En curso** con barra y velocidad; la
     barra de estado muestra «En curso», pistas/min y ETA.
2. Pulsa **Pausar**: la barra muestra «En pausa» y el botón cambia a **Reanudar**.
3. Pulsa **Reanudar** y luego **Detener**.
   - **Esperado:** «Detenida»; termina la descarga en curso y no se toman más.
     Al final se muestra el panel **Resumen** (descargadas, errores, tiempo,
     fuentes no oficiales).
4. Revisa que no quede ninguna pista «Descargando» tras el resumen.

## 6. Cerrar con la cola activa

1. Inicia de nuevo la cola con varias pistas y, sin esperar, cierra la ventana.
   - **Esperado:** pregunta de confirmación; al aceptar, parada ordenada y la
     ventana se cierra. `ytm-dl queue status` no debe mostrar `downloading`.

## 7. Suscribirse desde la vista previa

1. Analiza `https://music.youtube.com/playlist?list=PLBMS2cQ-Q6hA`.
2. Marca **Suscribirme a esta lista** y pulsa **Descargar seleccionadas**.
   - **Esperado:** las marcadas se encolan; las desmarcadas quedan como
     «conocidas» sin descargarse.
3. Abre **Ver → Suscripciones…** (o el botón de la barra).
   - **Esperado:** la playlist aparece con sus contadores y la fecha de revisión.

## 8. Buscar novedades, aceptar y descartar

1. En YouTube Music, añade una canción a esa playlist (o usa una suscripción
   con cambios pendientes).
2. En **Suscripciones**, selecciona la lista y pulsa **Buscar novedades**.
   - **Esperado:** barra de progreso, mensaje «Revisión terminada…» y la nueva
     canción en la tabla de **Novedades pendientes** (con «posible duplicado»
     si procede).
3. Desmarca una sugerencia y pulsa **Descartar**.
   - **Esperado:** desaparece y no vuelve tras otra búsqueda.
4. Pulsa **Descargar seleccionadas**.
   - **Esperado:** las aceptadas pasan a pendientes; en la principal aparecen y
     puedes iniciar la cola.

## 9. Quitar una pista de la lista

1. Quita una canción en YouTube Music y vuelve a **Buscar novedades**.
   - **Esperado:** aparece en «Ya no están en la lista» y su archivo **sigue en
     disco** (`ls ~/Music/ytm-dl/...`).

## 10. Opciones por suscripción

1. **Opciones…** sobre una suscripción: cambia formato a `m4a` y guarda.
   - **Esperado:** mensaje «Opciones guardadas»; la próxima descarga de esa
     fuente usará `.m4a`.

## 11. Ajustes

1. **Archivo → Ajustes…**: cambia la plantilla a `{artist} - {title}`.
   - **Esperado:** la línea «Ejemplo:» se actualiza al instante.
2. Pon una plantilla sin `{title}` y pulsa **Guardar**.
   - **Esperado:** el mismo mensaje de validación del núcleo y **no** se guarda.
3. Corrige y guarda; revisa `~/.config/ytm-dl/config.toml`.
   - **Esperado:** el archivo contiene la plantilla nueva y el aviso de que la
     concurrencia aplica al siguiente arranque de la cola.

## 12. Diagnóstico

1. En Ajustes → **Diagnóstico**, pulsa **Ejecutar diagnóstico**.
   - **Esperado:** tabla con ✔/✘/○ (PySide6 ✔), comando sugerido para lo que
     falte y «Todo correcto» si no hay fallos.

## 13. Instancia única (GUI + CLI)

1. Inicia la cola desde la GUI.
2. En una terminal: `ytm-dl queue run`.
   - **Esperado (CLI):** «ya hay otro ytm-dl ejecutando la cola…», código 1.
3. Al revés: con `ytm-dl queue run` en marcha, abre la GUI.
   - **Esperado:** el estado muestra «Otra instancia…» y **Iniciar** está
     deshabilitado; no hay errores ni cierres.

## 14. Cierre limpio

1. Cierra todas las ventanas y comprueba `ytm-dl doctor`.
   - **Esperado:** sin pistas en `downloading` ni temporales en
     `~/Music/ytm-dl/.ytm-dl-tmp`.

# Fase 6b — comprobaciones nuevas

## 15. Carpeta elegida en la vista previa

1. Pega una playlist **pequeña**, pulsa **Analizar**.
2. En **Carpeta**, elige `~/Música/Prueba-ytm` con **Elegir…**.
3. Deja una o dos pistas marcadas y pulsa **Descargar seleccionadas**; inicia la
   cola.
   - **Esperado:** los `.opus` aparecen bajo `~/Música/Prueba-ytm/…` y **nada**
     nuevo en `~/Music/ytm-dl`.
4. A mitad de la cola, ciérrala con la ventana (o `kill -9` al proceso de la
   GUI) y vuelve a abrir la aplicación; pulsa **Iniciar**.
   - **Esperado:** continúa en `Prueba-ytm`, no en la carpeta predeterminada.

## 16. Guardar Ajustes surte efecto sin reiniciar

1. Abre una vista previa (sin descargar).
2. **Archivo → Ajustes…**: cambia `music_dir` a `~/Música/Otra` y guarda.
   - **Esperado:** la ventana principal avisa «Ajustes guardados: se aplican a
     las próximas descargas»; la vista previa abierta actualiza el marcador de
     la carpeta al nuevo valor.
3. Encola algo y comprueba que el archivo real va a `~/Música/Otra`.

## 17. Columna «Descargada» y columnas

1. Pulsa el encabezado **Descargada**: alterna ascendente/descendente.
   - **Esperado:** fechas locales `AAAA-MM-DD HH:MM`; las pistas sin descargar
     quedan **al final en ambos sentidos**.
2. Pulsa **Vel./Tamaño**.
   - **Esperado:** ordena por tamaño real (6,5 MiB antes que 5,6 MiB en
     descendente), no por texto.
3. Clic derecho en el encabezado → muestra **Carpeta** y **Formato**.
   - **Esperado:** aparecen con la ruta absoluta y la extensión; ocúltalas otra
     vez desde el mismo menú.
4. Redimensiona una columna y reinicia la GUI.
   - **Esperado:** ancho, columnas visibles y orden se conservan.

## 18. Carpeta de playlist

1. En Ajustes, deja **Carpeta de playlist** en «Enlace físico» y numeración
   desactivada.
2. Descarga una playlist (nueva o con `--force`) y revisa:
   - `ls ~/Music/ytm-dl/Playlists/<Nombre>/`
   - **Esperado:** un archivo por pista, sin prefijo numérico, y
     `<Nombre>.m3u8`; `stat -c '%h'` devuelve **2** (mismo inodo que el archivo
     real).
3. Activa la numeración y vuelve a descargar una pista.
   - **Esperado:** `001 - Artista - Título.opus` con el número de su posición.
4. Quita una canción de la playlist y ejecuta `ytm-dl sync` (acepta si toca).
   - **Esperado:** el archivo y su enlace **siguen**; deja de aparecer en el
     `.m3u8`.
5. `ytm-dl library playlists rebuild --all --dry-run` y luego sin `--dry-run`.
   - **Esperado:** «sin cambios» y `du` de la biblioteca sin variación en modo
     enlace.

## 19. Detalles visuales

1. Durante una descarga, mira **Vel./Tamaño**.
   - **Esperado:** `1.4 MiB/s` o el tamaño, sin `▯[0;32m` ni secuencias raras.
2. La columna **Fuente** nunca queda vacía (si la fuente no tiene título,
   aparece `tipo #id`).
3. La barra de herramientas muestra **Vista previa**, **Suscripciones** y
   **Ajustes** con texto junto al icono.
