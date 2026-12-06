# Checklist manual — Fase 7 (instalación, escritorio y timer)

Para ejecutar en tu Fedora real, de escritorio. Marca cada bloque al completarlo.
Si algo falla, anota el mensaje exacto y el comando.

## 0. Antes de empezar

```bash
cd <repositorio>
git status            # árbol limpio y etiqueta v1.0.0
ytm-dl --version      # debe decir 1.0.0 (si usas el venv del repo)
```

## 1. Instalación limpia con el script

1. Haz una copia mental de tu instalación actual (no hace falta desinstalar
   todavía).
2. Ejecuta:

   ```bash
   bash scripts/install.sh
   ```

3. **Esperado**:
   * detecta Fedora y las dependencias (no usa `sudo` sin preguntar);
   * crea `~/.local/share/ytm-dl/venv`;
   * deja `~/.local/bin/ytm-dl` y `~/.local/bin/ytm-dl-gui`;
   * ejecuta `config init` sin sobrescribir tu `config.toml`;
   * `db init` no migra si ya estás en v7 (si migrara, crea copia antes);
   * `doctor` termina con «Todo correcto»;
   * instala entrada de menú e icono.
4. Repite `bash scripts/install.sh`.
   * **Esperado**: «Entorno virtual ya existente», termina igual, sin errores.

## 1b. Comando en una shell nueva y comprobación de la GUI

1. Abre una **terminal nueva** (o `exec $SHELL`).
2. `command -v ytm-dl` → debe apuntar a `~/.local/bin/ytm-dl`.
3. `cd /tmp && ytm-dl --version && ytm-dl gui --check`.
   * **Esperado**: 1.0.1 y «GUI OK · Qt … · offscreen · ventana … · icono sí».
4. `ytm-dl doctor` → línea «ejecutable en uso» con la ruta instalada, su Python,
   si es editable y ⚠ si hay copias en PATH (no se borra ninguna).

## 2. Menú de aplicaciones, icono y Wayland

1. Abre la vista de actividades y busca **ytm-dl**.
   * **Esperado**: nombre correcto, icono propio (nota + flecha, fondo azul),
     comentario en español.
2. Ábrela desde el menú.
   * **Esperado**: se abre «Cola de descargas». En Wayland, la ventana usa el
     icono de la entrada (no el genérico de Qt) y el nombre «ytm-dl».
3. Comprueba que no aparece repetido «ytm-dl — Cola de descargas — ytm-dl».

## 3. Revisión automática (timer)

1. En **Ajustes → Revisión automática**, activa la casilla con frecuencia
   «Diaria».
   * **Esperado**: el estado pasa a «activada» y aparece la próxima ejecución.
2. En una terminal:

   ```bash
   systemctl --user list-timers ytm-dl-sync.timer
   systemctl --user cat ytm-dl-sync.service
   ```

   * **Esperado**: timer activo, `Persistent=true`, `RandomizedDelaySec=15m`,
     `SuccessExitStatus=10`, sin `network-online.target`.
3. Fuerza una ejecución:

   ```bash
   systemctl --user start ytm-dl-sync.service
   journalctl --user -u ytm-dl-sync.service -n 30
   ```

   * **Esperado**: si hay sugerencias pendientes, **una** notificación de
     escritorio («N canciones nuevas en …»). Si no hay, ninguna notificación y
     el servicio termina bien.
4. Vuelve a forzarlo sin cambiar nada.
   * **Esperado**: no repite la misma notificación.
5. Acepta o descarta las sugerencias, añade una nueva (o espera a que cambie la
   lista) y vuelve a forzar.
   * **Esperado**: notificación nueva con el resumen actualizado.
6. Desactiva la casilla en Ajustes.
   * **Esperado**: `systemctl --user list-timers` ya no lo muestra como activo.

## 4. Copias y mantenimiento

1. `ytm-dl db backup` → muestra la copia creada y cuántas conserva (máx. 5).
2. `ytm-dl doctor` → sin fallos; si `yt-dlp` tiene >30 días, aparece ⚠ con
   «ytm-dl update».
3. `ytm-dl update` → muestra versiones antes/después y el diagnóstico final.
4. Opcional: `bash scripts/update.sh` (misma operación desde el entorno
   instalado).

## 5. Desinstalación

1. `bash scripts/uninstall.sh` (sin banderas).
   * **Esperado**: quita venv, enlaces, entrada e icono, y **conserva** música,
     BD, copias, configuración y logs. Lo dice explícitamente.
2. Comprueba que tu música sigue en `~/Music/ytm-dl` y la BD en
   `~/.local/share/ytm-dl/ytm-dl.db`.
3. Reinstala con `bash scripts/install.sh` para dejar el sistema como estaba.
4. **No ejecutes** `--purge-data` salvo que quieras borrar la biblioteca de
   datos; pide escribir `BORRAR` y nunca toca la música.

## 6. Cierre

- [ ] Instalación limpia e idempotente.
- [ ] Menú, icono y asociación en Wayland correctos.
- [ ] Timer activo, no descarga, notifica una sola vez y no repite.
- [ ] `db backup` y `doctor`/`update` funcionan.
- [ ] Desinstalar conserva los datos.

Cuando termines, dime el resultado y etiquetamos/cerramos la fase.
