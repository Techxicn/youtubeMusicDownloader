# ytm-dl — historial

## 1.0.0 (2026-12-06)

Primera versión estable. Cierra las siete fases del proyecto.

### Fase 1 — Base
- Proyecto instalable (`src/`), configuración XDG en TOML, logging con rotación,
  SQLite con migraciones y CLI (`config`, `db`, `doctor`).

### Fase 2 — Resolución
- Enlaces de canción, álbum, playlist y radio con metadatos (ytmusicapi +
  respaldo yt-dlp), caché de álbumes y reintentos.

### Fase 3 — Descarga
- Audio sin recodificar (Opus/M4A), etiquetas con `mutagen` y portada incrustada
  (JPEG cuadrado). Errores clasificados y `doctor` con libopus/runtime JS.

### Fase 4 — Cola persistente
- Reclamo atómico en SQLite, concurrencia 1–3 con conexiones propias, reintentos
  con espera creciente, enfriamiento y cortacircuitos, reanudación tras cortes,
  instancia única y `queue verify`.

### Fase 5 — Suscripciones y novedades
- `sub add/list/remove`, `sync` con ruta rápida (1,4 s para 123 pistas),
  sugerencias fuera de la cola, contraparte ATV oficial y protecciones contra
  respuestas incompletas.

### Fase 6 — GUI PySide6
- Cuatro ventanas independientes (cola, vista previa, suscripciones, ajustes),
  trabajo en hilos, tema del sistema, diagnóstico integrado y extra opcional
  `gui` (la CLI funciona sin Qt).

### 6b — Correcciones del recorrido manual
- Destino elegido persistido por pista (migración v7), raíces registradas y
  borrado acotado a ellas, fecha de descarga ordenable, columnas configurables,
  ANSI eliminado, «Fuente» nunca vacía, carpetas `Playlists/` con enlaces
  físicos y `.m3u8`, y robustez ante álbumes con respuestas inesperadas.

### Fase 7 — Instalación y mantenimiento
- `scripts/install.sh` reproducible (venv en `~/.local/share/ytm-dl/venv`,
  enlaces, integración de escritorio, `doctor`), `update.sh` y `uninstall.sh`.
- Entrada `.desktop` e icono SVG propios; `StartupWMClass` y
  `setDesktopFileName` para Wayland.
- `ytm-dl notify-sync` + `ytm-dl timer install/status/uninstall`: revisión
  automática con notificación, sin descargar ni aceptar sugerencias.
- Copias de seguridad de la BD (`ytm-dl db backup`) y copia automática antes de
  migrar, conservando las 5 últimas.
- `doctor` avisa si `yt-dlp` tiene más de 30 días; los errores de extracción
  recomiendan `ytm-dl update`.
- Documentación: README completo, solución de problemas, arquitectura y
  checklist manual.

### Limitaciones conocidas
- Las pistas con restricción de edad siguen sin poder descargarse: no hay
  autenticación ni cookies por diseño.
- Solo se prueba en Fedora; no hay paquete RPM ni Flatpak.
