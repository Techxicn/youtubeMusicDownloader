"""Textos de la interfaz en español, centralizados.

Nada de cadenas de interfaz en el resto de `gui/`: así se revisan y cambian en
un solo sitio.
"""

from __future__ import annotations

from typing import Final

APP_NAME: Final = "ytm-dl"

# ---------------------------------------------------------------- ventanas
MAIN_TITLE: Final = "Cola de descargas"
PREVIEW_TITLE: Final = "Vista previa"
SUBSCRIPTIONS_TITLE: Final = "Suscripciones"
SETTINGS_TITLE: Final = "Ajustes"

MENU_FILE: Final = "&Archivo"
MENU_VIEW: Final = "&Ver"
MENU_HELP: Final = "A&yuda"
ACTION_SETTINGS: Final = "Ajustes…"
ACTION_QUIT: Final = "Salir"
ACTION_PREVIEW: Final = "Vista previa…"
ACTION_SUBSCRIPTIONS: Final = "Suscripciones…"
ACTION_DOCTOR: Final = "Diagnóstico…"

URL_PLACEHOLDER: Final = "Pega un enlace de YouTube Music (canción, álbum, playlist o radio)"
BUTTON_PASTE: Final = "Pegar"
BUTTON_ANALYZE: Final = "Analizar"
BUTTON_PREVIEW: Final = "Vista previa"
BUTTON_SUBSCRIPTIONS: Final = "Suscripciones"
BUTTON_SETTINGS: Final = "Ajustes"

# ---------------------------------------------------------------- cola
QUEUE_HEADERS: Final = (
    "",
    "Artista",
    "Título",
    "Álbum",
    "Progreso",
    "Vel./Tamaño",
    "Fuente",
    "Descargada",
    "Carpeta",
    "Formato",
)
#: Columnas ocultas de inicio (se pueden mostrar desde el menú del encabezado).
QUEUE_HIDDEN_COLUMNS: Final = (8, 9)
NEWS_BUTTON: Final = "{count} novedades"
NEWS_TOOLTIP: Final = (
    "Canciones nuevas detectadas en tus suscripciones; abre Suscripciones para revisarlas"
)
NEWS_COUNT_ONE: Final = "1 novedad"
COLUMNS_UNTITLED: Final = "Columna"
COLUMNS_RESET: Final = "Restablecer columnas"
BUTTON_START: Final = "Iniciar"
BUTTON_PAUSE: Final = "Pausar"
BUTTON_RESUME: Final = "Reanudar"
BUTTON_STOP: Final = "Detener"
BUTTON_RETRY_ERRORS: Final = "Reintentar con error"
BUTTON_VERIFY: Final = "Verificar archivos"
FILTER_ALL: Final = "Todas"
FILTER_ACTIVE: Final = "En curso"
FILTER_PENDING: Final = "Pendientes"
FILTER_DONE: Final = "Hechas"
FILTER_ERROR: Final = "Con error"
SEARCH_PLACEHOLDER: Final = "Buscar por artista, título, álbum o fuente…"

STATUS_LABELS: Final = {
    "pending": "Pendiente",
    "downloading": "Descargando",
    "done": "Hecha",
    "error": "Error",
}

QUEUE_STATE_LABELS: Final = {
    "running": "En curso",
    "paused": "En pausa",
    "cooldown": "Enfriando",
    "stopped": "Detenida",
    "idle": "Inactiva",
}

STATUS_TEXT_NO_QUEUE: Final = "Inactiva"
STATUS_TEXT_ANOTHER_INSTANCE: Final = "Otra instancia de ytm-dl está usando la cola"

SUMMARY_TITLE: Final = "Resumen de la última ejecución"
SUMMARY_LINES: Final = "descargadas: {done} · ya existentes: {existing} · errores: {errors}"
SUMMARY_TIME: Final = "tiempo: {elapsed} · {rate:.1f} descargas/min · {size} escritos"
SUMMARY_UNOFFICIAL: Final = "Fuentes no oficiales (revísalas):"
SUMMARY_ERRORS: Final = "Errores:"
SUMMARY_RECOVERY: Final = "recuperación: {recovered} pistas a medias · {cleaned} temporales"
SUMMARY_STOPPED: Final = "detenida: {reason}"

COOLDOWN_TEXT: Final = "Enfriando {seconds:.0f} s · {reason}"
FREE_SPACE_TEXT: Final = "Libre: {size}"
TOTALS_TEXT: Final = "Hechas {done}/{total} · errores {errors}"
SPEED_TEXT: Final = "{rate:.1f} pistas/min · ETA {eta}"

# ---------------------------------------------------------------- vista previa
PREVIEW_HEADERS: Final = (
    "",
    "Portada",
    "Artista",
    "Título",
    "Álbum",
    "Año",
    "Duración",
    "Tipo",
    "Estado",
)
PREVIEW_PHASE_LISTING: Final = "Leyendo la lista…"
PREVIEW_ALL_DONE: Final = (
    "Todas las pistas ya están en la biblioteca; se muestran las portadas guardadas."
)
PREVIEW_PHASE_ENRICHING: Final = "Completando metadatos… {done}/{total}"
PREVIEW_PHASE_READY: Final = "Lista preparada: {count} pistas ({selected} seleccionadas)"
PREVIEW_ALREADY_DOWNLOADED: Final = "Ya descargada"
PREVIEW_NEW: Final = "No descargada"
BUTTON_SELECT_ALL: Final = "Seleccionar todo"
BUTTON_SELECT_NONE: Final = "Seleccionar ninguna"
BUTTON_CANCEL: Final = "Cancelar"
BUTTON_ENQUEUE: Final = "Descargar seleccionadas"
LABEL_FORMAT: Final = "Formato"
LABEL_DEST: Final = "Carpeta"
LABEL_TEMPLATE: Final = "Plantilla"
LABEL_PLAYLIST_FOLDER: Final = "Crear también carpeta de la playlist"
LABEL_PLAYLIST_NUMBERING: Final = "Numerar los archivos (001 - …)"
SETTINGS_AUTO_REVIEW: Final = "Revisión automática"
SETTINGS_AUTO_REVIEW_ENABLE: Final = "Revisar playlists suscritas y avisar de novedades"
SETTINGS_AUTO_REVIEW_EVERY: Final = "Frecuencia"
SETTINGS_AUTO_REVIEW_CUSTOM: Final = "Hora (HH:MM)"
SETTINGS_AUTO_REVIEW_STATUS: Final = "Estado"
SETTINGS_AUTO_REVIEW_NEXT: Final = "Próxima ejecución"
SETTINGS_AUTO_REVIEW_LAST: Final = "Última ejecución"
SETTINGS_AUTO_REVIEW_OFF: Final = "desactivada"
SETTINGS_AUTO_REVIEW_ON: Final = "activada"
SETTINGS_AUTO_REVIEW_ERROR: Final = "No se pudo cambiar el timer: {error}"
SETTINGS_PLAYLIST_FOLDER: Final = "Carpeta de playlist"
SETTINGS_PLAYLIST_NUMBERING: Final = "Numerar archivos de la playlist"
PLAYLIST_MODE_LABELS: Final = (
    ("Enlace físico (sin espacio extra)", "hardlink"),
    ("Copia independiente (ocupa el doble)", "copy"),
    ("Desactivada", "off"),
)
LABEL_SUBSCRIBE: Final = "Suscribirme a esta lista"
BUTTON_BROWSE: Final = "Elegir…"
PREVIEW_WARNING: Final = "Los metadatos aún se están completando; puedes encolar igualmente."
PREVIEW_ENQUEUED: Final = "Encoladas {queued} pistas (omitidas por estar descargadas: {skipped})."
PREVIEW_NOTHING_SELECTED: Final = "Marca al menos una canción."
PREVIEW_CANCELLED: Final = "Vista previa cancelada."

# ---------------------------------------------------------------- suscripciones
SUB_HEADERS: Final = (
    "Título",
    "Tipo",
    "Pistas",
    "Hechas",
    "Pendientes",
    "Error",
    "Novedades",
    "Última revisión",
    "Resultado",
)
BUTTON_SYNC_SELECTED: Final = "Buscar novedades"
BUTTON_SYNC_ALL: Final = "Buscar en todas"
BUTTON_SUB_OPTIONS: Final = "Opciones…"
BUTTON_SUB_REMOVE: Final = "Eliminar"
BUTTON_ACCEPT_SUGGESTIONS: Final = "Descargar seleccionadas"
BUTTON_DISMISS_SUGGESTIONS: Final = "Descartar"
SUG_HEADERS: Final = ("", "Fuente", "Artista", "Título", "Álbum", "Año", "Duración", "Aviso")
SUB_EMPTY: Final = "No hay suscripciones. Añade una desde la vista previa de una playlist o álbum."
SUGGESTIONS_TITLE: Final = "Novedades pendientes de confirmar"
REMOVED_TITLE: Final = "Ya no están en la lista (no se ha borrado ningún archivo)"
ANOMALIES_TITLE: Final = "Anomalías de la última revisión"
SUB_REMOVE_CONFIRM: Final = (
    "¿Eliminar la suscripción «{title}»?\n\nNo se borra ninguna pista ni archivo: "
    "solo deja de vigilarse la lista."
)
SUB_OPTIONS_TITLE: Final = "Opciones de «{title}»"
SUB_OPTIONS_SAVED: Final = "Opciones guardadas para «{title}»."
SUB_SYNC_RUNNING: Final = "Revisando «{title}»…"
SUB_SYNC_PROGRESS: Final = "Revisando {index}/{total}: {title}"
SUB_SYNC_DONE: Final = "Revisión terminada: {suggested} sugerencias nuevas en {count} listas."
SUB_SYNC_FAILED: Final = "No se pudo revisar {count} lista(s); mira las anomalías."
ACCEPTED_SUGGESTIONS: Final = "Aceptadas {count} sugerencias; quedan en cola."
DISMISSED_SUGGESTIONS: Final = "Descartadas {count} sugerencias (no volverán a proponerse)."

# ---------------------------------------------------------------- ajustes
SETTINGS_MUSIC_DIR: Final = "Carpeta de música"
SETTINGS_TEMPLATE: Final = "Plantilla de nombres"
SETTINGS_TEMPLATE_PREVIEW: Final = "Ejemplo: {path}"
SETTINGS_CONCURRENCY: Final = "Descargas simultáneas (1–3)"
SETTINGS_PAUSE_MIN: Final = "Pausa mínima (s)"
SETTINGS_PAUSE_MAX: Final = "Pausa máxima (s)"
SETTINGS_FORMAT: Final = "Formato de audio"
SETTINGS_RETRIES: Final = "Reintentos por canción"
SETTINGS_SAVE: Final = "Guardar"
CONFIG_RELOADED: Final = "Ajustes guardados: se aplican a las próximas descargas."
SETTINGS_SAVED: Final = "Ajustes guardados en {path}"
SETTINGS_SAVED_HINT: Final = (
    "La concurrencia y las pausas se aplican la próxima vez que inicies la cola."
)
SETTINGS_TAB_GENERAL: Final = "General"
SETTINGS_TAB_DOCTOR: Final = "Diagnóstico"
BUTTON_RUN_DOCTOR: Final = "Ejecutar diagnóstico"
DOCTOR_RUNNING: Final = "Comprobando el entorno…"
DOCTOR_OK: Final = "Todo correcto."
DOCTOR_FAILURES: Final = "{count} verificación(es) con problemas."
DOCTOR_OPTIONAL: Final = "opcional"

# ---------------------------------------------------------------- errores
ERROR_TITLE: Final = "ytm-dl"
ERROR_URL: Final = "No se pudo analizar el enlace:\n{error}"
ERROR_QUEUE_BUSY: Final = (
    "No se puede iniciar la cola:\n{error}\n\nEspera a que termine la otra instancia."
)
ERROR_SETTINGS: Final = "Revisa los ajustes:\n{error}"
CONFIRM_CLOSE_QUEUE: Final = (
    "Hay descargas en curso.\n\n¿Detener la cola de forma ordenada y salir?"
)
CONFIRM_REMOVE_FILE_TITLE: Final = "Abrir carpeta"
DETAIL_TITLE: Final = "Detalle de la pista"
DETAIL_LINES: Final = (
    "Artista: {artist}\nTítulo: {title}\nÁlbum: {album}\nEstado: {status}\n"
    "Ruta: {path}\nError: {error}"
)
MENU_RETRY: Final = "Reintentar"
MENU_OPEN_FOLDER: Final = "Abrir carpeta"
MENU_COPY_URL: Final = "Copiar enlace"
MENU_DETAILS: Final = "Ver detalle del error"
COPIED: Final = "Enlace copiado al portapapeles."
NO_FOLDER: Final = "Esta pista todavía no tiene archivo en disco."
