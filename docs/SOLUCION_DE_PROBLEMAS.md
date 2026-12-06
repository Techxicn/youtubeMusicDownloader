# Solución de problemas — ytm-dl 1.0.0

Empieza siempre por:

```bash
ytm-dl doctor
ytm-dl doctor -v      # más detalle en el log
```

El log con rotación está en `~/.local/state/ytm-dl/logs/ytm-dl.log`.

## «Sign in to confirm your age» / contenido restringido

Algunas pistas exigen una cuenta verificada. La descarga termina en `error` con
ese mensaje y **no se reintenta** (es permanente). No hay solución dentro del
alcance del proyecto: no se implementan cookies ni sesión. Puedes:

* descargar el resto de la lista (se hace sola: un error no detiene la cola);
* buscar otra versión pública de la canción y descargarla por su enlace;
* dejarla en `error` y revisarla con `ytm-dl queue status`.

## «Runtime JavaScript» / faltan formatos

yt-dlp 2026 usa un runtime JS (EJS). Si `doctor` marca este punto:

```bash
sudo dnf install deno      # recomendado
# o
sudo dnf install nodejs
```

Vuelve a ejecutar `doctor`. Sin runtime, algunos formatos no aparecen y la
descarga puede fallar o bajar una calidad inferior.

## ffmpeg sin libopus

Síntoma: «ffmpeg libopus: no disponible» o avisos al remuxear Opus.

```bash
sudo dnf install https://download1.rpmfusion.org/free/fedora/rpmfusion-free-release-$(rpm -E %fedora).noarch.rpm
sudo dnf install ffmpeg
sudo dnf swap ffmpeg-free ffmpeg --allowerasing   # si venías del paquete de Fedora
```

## yt-dlp deja de funcionar (errores de extracción)

Mensajes como `nsig`, `unable to extract`, `signature` o «HTTP Error 403» suelen
significar que YouTube cambió algo. La propia herramienta lo sugiere:

```bash
ytm-dl update          # o bash scripts/update.sh
ytm-dl doctor
```

`doctor` también avisa cuando `yt-dlp` tiene más de 30 días.

## Bloqueos temporales de YouTube (429, «too many requests»)

La cola ya lo gestiona: enfriamiento exponencial (30 s → 10 min), menos
trabajadores y cortacircuitos tras varios fallos seguidos. Recomendaciones:

* no subas `concurrency` por encima de 2–3;
* deja las pausas `pause_min_s`/`pause_max_s` en sus valores por defecto;
* si se detuvo, espera unos minutos y ejecuta `ytm-dl queue run`: las pistas
  siguen en `pending`, no se han perdido.

## «Ya hay otro ytm-dl ejecutando la cola»

Solo puede haber una instancia descargando (`~/.local/state/ytm-dl/queue.lock`).
Cierra la otra terminal o la GUI, o espera a que termine. Si quedó un bloqueo
tras un cierre anormal, comprueba que no hay procesos `ytm-dl` vivos:

```bash
pgrep -af ytm-dl
```

## Una pista `done` ya no tiene archivo

```bash
ytm-dl queue verify
```

Devuelve a `pending` solo las que faltan y las re-descarga en el siguiente
`queue run`. No borres ni muevas carpetas a mano: la BD guarda rutas absolutas y
las raíces de destino registradas.

## Quiero cambiar la carpeta de la biblioteca

1. **Ajustes** de la GUI o edita `music_dir` en `~/.config/ytm-dl/config.toml`.
2. Las descargas nuevas irán allí. Lo ya descargado **no se mueve**.
3. Si mueves archivos a mano, `queue verify` los dará por perdidos y los
   re-descargará; es más limpio dejarlos donde están o re-descargar con
   `--force`.

La carpeta elegida en una descarga concreta se guarda por pista; cambiar la
configuración no altera lo que ya está en cola.

## Restaurar una copia de la base de datos

```bash
ls ~/.local/share/ytm-dl/backups/
# con ytm-dl parado:
cp ~/.local/share/ytm-dl/backups/ytm-dl-v7-20261206-120000.db \
   ~/.local/share/ytm-dl/ytm-dl.db
ytm-dl db init       # verifica el esquema (no migra si ya está al día)
```

Cada migración crea una copia automática antes de tocar el esquema; si una
migración falla, la base original queda intacta (transacción + respaldo).

## La notificación del timer no aparece

* Comprueba que hay sesión gráfica y `notify-send`:
  `command -v notify-send` y `echo $WAYLAND_DISPLAY$DISPLAY`.
* El timer no repite la misma notificación: si ya avisó de esas novedades, no
  volverá a hacerlo hasta que cambien.
* Revisa el estado del servicio:
  `systemctl --user status ytm-dl-sync.service` y
  `journalctl --user -u ytm-dl-sync.service -n 50`.
* El timer **no descarga**: solo avisa. Acepta las sugerencias en la GUI o con
  `ytm-dl sync accept --all`.

## El icono o la entrada del menú no aparecen

```bash
ytm-dl desktop install
update-desktop-database ~/.local/share/applications 2>/dev/null || true
gtk-update-icon-cache -f -t ~/.local/share/icons/hicolor 2>/dev/null || true
```

En Wayland, `StartupWMClass` y `setDesktopFileName("ytm-dl")` asocian la ventana
con su icono. Si usas una instalación con prefijo distinto, asegúrate de que el
`Exec=` apunta al lanzador correcto (`~/.local/bin/ytm-dl-gui`).

## Errores de espacio

La cola comprueba el espacio libre de **cada raíz de destino** antes y durante
la descarga. En modo `copy` de playlists cuenta el doble. Libera espacio o usa
`--ignore-space` si sabes lo que haces.

## No quiero la carpeta `Playlists/`

* Global: `playlist_folder = "off"` en `config.toml` (o Ajustes).
* Por descarga: `--playlist-folder off`.
* Por suscripción: opciones de la suscripción en la GUI.

Los enlaces existentes no se borran automáticamente; elimínalos tú si quieres.
