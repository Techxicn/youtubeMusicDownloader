"""Descarga del audio de una canción sin recodificar.

Flujo: `yt-dlp` baja el mejor stream de audio a un directorio temporal dentro
de `music_dir`; si viene en WebM/Opus se remuxea a Ogg con `ffmpeg -c:a copy`
(cero recodificación); se verifica con `ffprobe` que el códec no cambió y que
la duración cuadra con la base de datos.

Este módulo clasifica errores pero **no reintenta**: los reintentos son de la
fase 4.
"""

from __future__ import annotations

import contextlib
import importlib
import json
import os
import shutil
import subprocess
import threading
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Final

from ytm_dl.core.errors import (
    DownloadCancelled,
    PermanentDownloadError,
    TransientDownloadError,
)
from ytm_dl.core.runtime import js_runtimes as detect_js_runtimes
from ytm_dl.core.text import format_speed, strip_ansi
from ytm_dl.logging_setup import get_logger

log = get_logger("core.downloader")

DURATION_TOLERANCE_S: Final = 3.0
OPUS_FORMAT_SELECTOR: Final = "bestaudio[acodec=opus][ext=webm]/bestaudio[acodec=opus]/bestaudio"
M4A_FORMAT_SELECTOR: Final = "bestaudio[ext=m4a]/bestaudio[acodec^=mp4a]/bestaudio"
TMP_DIR_NAME: Final = ".ytm-dl-tmp"

_TRANSIENT_MARKERS: Final = (
    "timed out",
    "timeout",
    "temporary failure",
    "connection reset",
    "connection aborted",
    "connection refused",
    "network is unreachable",
    "name or service not known",
    "http error 5",
    "http error 429",
    " 500",
    " 502",
    " 503",
    " 504",
    "too many requests",
    "unable to download webpage",
)
_PERMANENT_MARKERS: Final = (
    "private video",
    "video unavailable",
    "this video is unavailable",
    "available in your country",
    "not made this video available",
    "blocked it in your country",
    "removed by the uploader",
    "members-only",
    "sign in to confirm your age",
    "age-restricted",
    "copyright",
    "no video formats",
    "requested format is not available",
    "does not exist",
)


ProgressFn = Callable[[float, str | None], None]


def classify_download_error(message: str) -> type[Exception]:
    """Traduce el mensaje de `yt-dlp` a error transitorio o permanente.

    Se miran primero las señales transitorias (un 503 también contiene
    «unavailable» y debe reintentarse); sin coincidencia, se asume transitorio.
    """
    text = message.lower()
    if "descarga cancelada" in text:
        return DownloadCancelled
    if any(marker in text for marker in _TRANSIENT_MARKERS):
        return TransientDownloadError
    if any(marker in text for marker in _PERMANENT_MARKERS):
        return PermanentDownloadError
    return TransientDownloadError


@dataclass(frozen=True)
class MediaInfo:
    """Lo que `ffprobe` dice del archivo final."""

    container: str
    codec: str
    duration_s: float | None
    bitrate_kbps: float | None
    sample_rate: int | None
    has_video: bool


@dataclass(frozen=True)
class RawDownload:
    """Resultado crudo de `yt-dlp` (antes de remuxear)."""

    path: Path
    video_id: str
    format_id: str
    ext: str
    acodec: str
    abr: float | None
    asr: int | None
    duration_s: float | None
    filesize: int | None

    @property
    def audio_format(self) -> str:
        """`opus` o `m4a` según el códec real entregado por YouTube."""
        codec = (self.acodec or "").lower()
        if codec.startswith("opus"):
            return "opus"
        if codec.startswith("mp4a") or codec in {"aac", "m4a"}:
            return "m4a"
        return codec or "desconocido"


@dataclass(frozen=True)
class AudioDownload:
    """Audio ya en su contenedor definitivo, dentro del directorio de trabajo."""

    path: Path
    audio_format: str
    container: str
    codec: str
    bitrate_kbps: float | None
    duration_s: int
    size_bytes: int
    source: RawDownload
    remuxed: bool
    format_fallback: bool
    duration_mismatch_db: bool = False

    @property
    def extension(self) -> str:
        return self.path.suffix.lstrip(".")


def _run_command(
    command: list[str],
    *,
    run: Callable[..., subprocess.CompletedProcess[str]],
    timeout: int,
) -> subprocess.CompletedProcess[str]:
    try:
        return run(command, capture_output=True, text=True, timeout=timeout, check=False)
    except FileNotFoundError as exc:
        raise PermanentDownloadError(f"no se encontró el ejecutable «{command[0]}»") from exc
    except (OSError, subprocess.SubprocessError) as exc:
        raise TransientDownloadError(f"fallo al ejecutar {command[0]}: {exc}") from exc


def probe_media(
    path: Path,
    *,
    ffprobe: str = "ffprobe",
    run: Callable[..., subprocess.CompletedProcess[str]] = subprocess.run,
    timeout: int = 60,
) -> MediaInfo:
    """Lee códec, contenedor, duración y tasa de bits con `ffprobe`."""
    command = [
        ffprobe,
        "-v",
        "error",
        "-print_format",
        "json",
        "-show_format",
        "-show_streams",
        str(path),
    ]
    proc = _run_command(command, run=run, timeout=timeout)
    if proc.returncode != 0:
        raise PermanentDownloadError(
            f"ffprobe no pudo leer {path.name}: {(proc.stderr or '').strip()[:200]}"
        )
    try:
        data = json.loads(proc.stdout or "{}")
    except json.JSONDecodeError as exc:
        raise PermanentDownloadError(f"ffprobe devolvió algo ilegible: {exc}") from exc

    streams = data.get("streams") or []
    audio = next((s for s in streams if s.get("codec_type") == "audio"), None)
    if audio is None:
        raise PermanentDownloadError(f"{path.name} no tiene ninguna pista de audio")

    container = str((data.get("format") or {}).get("format_name") or "")
    duration = (data.get("format") or {}).get("duration") or audio.get("duration")
    bitrate = (data.get("format") or {}).get("bit_rate")
    try:
        duration_s = float(duration) if duration is not None else None
    except (TypeError, ValueError):
        duration_s = None
    try:
        bitrate_kbps = round(int(bitrate) / 1000, 2) if bitrate else None
    except (TypeError, ValueError):
        bitrate_kbps = None
    try:
        sample_rate = int(audio["sample_rate"]) if audio.get("sample_rate") else None
    except (TypeError, ValueError):
        sample_rate = None

    return MediaInfo(
        container=container,
        codec=str(audio.get("codec_name") or ""),
        duration_s=duration_s,
        bitrate_kbps=bitrate_kbps,
        sample_rate=sample_rate,
        # La portada incrustada aparece como stream de vídeo con attached_pic.
        has_video=any(
            stream.get("codec_type") == "video"
            and (stream.get("disposition") or {}).get("attached_pic") != 1
            for stream in streams
        ),
    )


def remux_to_ogg(
    source: Path,
    target: Path,
    *,
    ffmpeg: str = "ffmpeg",
    run: Callable[..., subprocess.CompletedProcess[str]] = subprocess.run,
    timeout: int = 300,
) -> None:
    """Pasa Opus de WebM a Ogg copiando el stream (`-c:a copy`, sin recodificar)."""
    command = [
        ffmpeg,
        "-hide_banner",
        "-nostdin",
        "-y",
        "-i",
        str(source),
        "-map",
        "0:a:0",
        "-c:a",
        "copy",
        "-vn",
        str(target),
    ]
    proc = _run_command(command, run=run, timeout=timeout)
    if proc.returncode != 0 or not target.exists():
        detail = (proc.stderr or "").strip().splitlines()[-1:]
        raise PermanentDownloadError(
            f"ffmpeg no pudo remuxear a Ogg: {(detail[0] if detail else '')[:200]}"
        )


class _SilentLogger:
    """Silencia la salida de `yt-dlp`: los errores los informa ytm-dl."""

    def debug(self, message: str) -> None:
        return

    def info(self, message: str) -> None:
        return

    def warning(self, message: str) -> None:
        return

    def error(self, message: str) -> None:
        log.debug("yt-dlp: %s", message)


class YtDlpClient:
    """Envoltorio de `yt-dlp` (librería) para bajar solo el audio elegido."""

    def __init__(self, *, js_runtimes: Mapping[str, Any] | None = None) -> None:
        # yt-dlp 2026 necesita un runtime de JavaScript (EJS). Se pasa la ruta
        # **absoluta** del detectado para no depender del PATH de la sesión.
        if js_runtimes is not None:
            self.js_runtimes: dict[str, Any] = dict(js_runtimes)
        else:
            self.js_runtimes = detect_js_runtimes()

    def fetch(
        self,
        video_id: str,
        *,
        audio_format: str,
        out_dir: Path,
        progress: ProgressFn | None = None,
        cancel_event: Any | None = None,
    ) -> RawDownload:
        yt_dlp = importlib.import_module("yt_dlp")
        if cancel_event is not None and cancel_event.is_set():
            raise DownloadCancelled("descarga cancelada antes de empezar")

        def hook(status: dict[str, Any]) -> None:
            if cancel_event is not None and cancel_event.is_set():
                raise DownloadCancelled("descarga cancelada")
            if progress is None or status.get("status") != "downloading":
                return
            total = status.get("total_bytes") or status.get("total_bytes_estimate")
            downloaded = status.get("downloaded_bytes") or 0
            percent = (downloaded / total * 100) if total else 0.0
            # Solo campos numéricos: `_speed_str` trae ANSI de la consola y
            # acababa pintado en la interfaz.
            progress(percent, format_speed(status.get("speed")) or None)

        out_dir.mkdir(parents=True, exist_ok=True)
        selector = OPUS_FORMAT_SELECTOR if audio_format == "opus" else M4A_FORMAT_SELECTOR
        options = {
            "quiet": True,
            "no_warnings": True,
            "noprogress": True,
            "format": selector,
            "outtmpl": str(out_dir / "%(id)s.%(ext)s"),
            "paths": {"temp": str(out_dir)},
            "js_runtimes": self.js_runtimes,
            "noplaylist": True,
            "overwrites": True,
            "retries": 0,  # el reintento es de la fase 4
            "logger": _SilentLogger(),
            "progress_hooks": [hook],
        }
        try:
            with yt_dlp.YoutubeDL(options) as ydl:
                info = ydl.extract_info(
                    f"https://music.youtube.com/watch?v={video_id}", download=True
                )
        except DownloadCancelled:
            raise
        except Exception as exc:  # yt-dlp lanza DownloadError y otras genéricas
            error_type = classify_download_error(str(exc))
            raise error_type(f"yt-dlp: {_shorten(str(exc))}{update_hint(str(exc))}") from exc

        requested = (info.get("requested_downloads") or [{}])[0]
        raw_path = requested.get("filepath") or info.get("_filename")
        if not raw_path or not Path(raw_path).exists():
            raise PermanentDownloadError("yt-dlp terminó sin dejar ningún archivo")
        path = Path(raw_path)
        if path.stat().st_size == 0:
            raise PermanentDownloadError(f"el archivo descargado está vacío: {path.name}")

        return RawDownload(
            path=path,
            video_id=str(info.get("id") or video_id),
            format_id=str(info.get("format_id") or ""),
            ext=str(info.get("ext") or path.suffix.lstrip(".")),
            acodec=str(info.get("acodec") or ""),
            abr=info.get("abr"),
            asr=info.get("asr"),
            duration_s=info.get("duration"),
            filesize=requested.get("filesize") or info.get("filesize") or path.stat().st_size,
        )


_EXTRACTION_MARKERS: Final = (
    "nsig",
    "sig extraction",
    "unable to extract",
    "failed to extract",
    "player response",
    "signature",
)


def update_hint(message: str) -> str:
    """Sugerencia cuando yt-dlp falla extrayendo (YouTube cambió)."""
    lowered = message.lower()
    if any(marker in lowered for marker in _EXTRACTION_MARKERS):
        return " Actualiza yt-dlp: ytm-dl update"
    return ""


def _shorten(message: str, limit: int = 300) -> str:
    one_line = " ".join(strip_ansi(message).split())
    return one_line if len(one_line) <= limit else one_line[: limit - 1] + "…"


def tmp_root(music_dir: Path) -> Path:
    """Carpeta de trabajo de las descargas (mismo sistema de archivos que destino)."""
    return Path(music_dir) / TMP_DIR_NAME


def cleanup_tmp(music_dir: Path) -> int:
    """Borra restos huérfanos **solo dentro** de `.ytm-dl-tmp` y la carpeta si queda vacía.

    Devuelve cuántas entradas se eliminaron. La cola lo llama al arrancar (con el
    bloqueo de instancia única tomado, así que nada de esto está en uso).
    """
    root = tmp_root(music_dir)
    if not root.exists():
        return 0
    removed = 0
    with contextlib.suppress(OSError):
        for entry in root.iterdir():
            try:
                if entry.is_dir() and not entry.is_symlink():
                    shutil.rmtree(entry)
                else:
                    entry.unlink()
                removed += 1
            except OSError as exc:  # pragma: no cover - permisos raros
                log.warning("No se pudo limpiar %s: %s", entry, exc)
    with contextlib.suppress(OSError):
        if not any(root.iterdir()):
            root.rmdir()
    return removed


def remove_empty_tmp_root(music_dir: Path) -> None:
    """Elimina `.ytm-dl-tmp` si ya no queda nada dentro."""
    root = tmp_root(music_dir)
    with contextlib.suppress(OSError):
        if root.exists() and not any(root.iterdir()):
            root.rmdir()


class Downloader:
    """Baja, remuxea y verifica el audio de una pista en su directorio temporal."""

    def __init__(
        self,
        *,
        music_dir: Path,
        audio_format: str = "opus",
        client: Any | None = None,
        probe: Callable[..., MediaInfo] = probe_media,
        remux: Callable[..., None] = remux_to_ogg,
        ffprobe: str = "ffprobe",
        ffmpeg: str = "ffmpeg",
        run: Callable[..., subprocess.CompletedProcess[str]] = subprocess.run,
    ) -> None:
        self.music_dir = Path(music_dir)
        self.audio_format = audio_format
        self.client = client if client is not None else YtDlpClient()
        self._probe = probe
        self._remux = remux
        self._ffprobe = ffprobe
        self._ffmpeg = ffmpeg
        self._run = run

    def workdir_for(self, video_id: str) -> Path:
        """Directorio temporal propio de esta tarea (hilo y proceso incluidos)."""
        return tmp_root(self.music_dir) / f"{video_id}-{os.getpid()}-{threading.get_ident()}"

    def download(
        self,
        video_id: str,
        *,
        audio_format: str | None = None,
        expected_duration_s: int | None = None,
        workdir: Path | None = None,
        progress: ProgressFn | None = None,
        cancel_event: Any | None = None,
    ) -> AudioDownload:
        """Descarga y deja el audio listo en `workdir` (sin moverlo al destino)."""
        requested_format = audio_format or self.audio_format
        if requested_format not in {"opus", "m4a"}:
            raise PermanentDownloadError(f"formato de audio no soportado: {requested_format}")

        target_dir = Path(workdir) if workdir is not None else self.workdir_for(video_id)
        target_dir.mkdir(parents=True, exist_ok=True)

        raw = self.client.fetch(
            video_id,
            audio_format=requested_format,
            out_dir=target_dir,
            progress=progress,
            cancel_event=cancel_event,
        )
        actual_format = raw.audio_format
        if actual_format not in {"opus", "m4a"}:
            raise PermanentDownloadError(
                f"YouTube entregó un códec sin soporte ({raw.acodec or 'desconocido'}) "
                f"para {video_id}"
            )
        format_fallback = actual_format != requested_format
        if format_fallback:
            log.warning(
                "El formato %s no estaba disponible para %s; se usa %s",
                requested_format,
                video_id,
                actual_format,
            )

        if actual_format == "opus":
            final = target_dir / "audio.opus"
            remuxed = False
            if raw.ext.lower() in {"webm", "matroska", "mka"}:
                self._remux(raw.path, final, ffmpeg=self._ffmpeg, run=self._run)
                remuxed = True
            else:
                os.replace(raw.path, final)
            expected_codec = "opus"
        else:
            final = target_dir / "audio.m4a"
            if raw.ext.lower() not in {"m4a", "mp4"}:
                raise PermanentDownloadError(
                    f"contenedor inesperado para AAC ({raw.ext}); no se recodifica"
                )
            os.replace(raw.path, final)
            remuxed = False
            expected_codec = "aac"

        info = self._probe(final, ffprobe=self._ffprobe, run=self._run)
        if info.codec != expected_codec:
            raise PermanentDownloadError(
                f"el códec cambió al remuxear ({info.codec} en vez de {expected_codec}); "
                "se descarta el archivo"
            )
        duration_mismatch_db = False
        measured = info.duration_s or raw.duration_s
        if expected_duration_s or raw.duration_s:
            if measured is None:
                raise PermanentDownloadError("no se pudo medir la duración del audio")
            # Integridad: el archivo debe durar lo mismo que el stream pedido.
            if raw.duration_s and abs(measured - raw.duration_s) > DURATION_TOLERANCE_S:
                raise PermanentDownloadError(
                    f"descarga incompleta: {measured:.1f} s frente a {raw.duration_s:.1f} s "
                    f"del stream (tolerancia ±{DURATION_TOLERANCE_S:.0f} s)"
                )
            # La duración de la BD es metadato del catálogo y puede no coincidir
            # con un videoclip (OMV/UGC): se avisa y se guarda la medida real.
            if expected_duration_s and abs(measured - expected_duration_s) > DURATION_TOLERANCE_S:
                duration_mismatch_db = True
                log.warning(
                    "Duración de la BD desfasada para %s: %.1f s medidos frente a %d s",
                    video_id,
                    measured,
                    expected_duration_s,
                )

        duration = round(info.duration_s or raw.duration_s or 0)
        log.debug(
            "Audio listo: %s (%s, %s kbps, %d s, remux=%s)",
            final.name,
            info.codec,
            info.bitrate_kbps,
            duration,
            remuxed,
        )
        return AudioDownload(
            path=final,
            audio_format=actual_format,
            container=info.container,
            codec=info.codec,
            bitrate_kbps=info.bitrate_kbps or raw.abr,
            duration_s=duration,
            size_bytes=final.stat().st_size,
            source=raw,
            remuxed=remuxed,
            format_fallback=format_fallback,
            duration_mismatch_db=duration_mismatch_db,
        )


__all__ = [
    "DURATION_TOLERANCE_S",
    "TMP_DIR_NAME",
    "AudioDownload",
    "Downloader",
    "MediaInfo",
    "RawDownload",
    "YtDlpClient",
    "classify_download_error",
    "cleanup_tmp",
    "probe_media",
    "remove_empty_tmp_root",
    "remux_to_ogg",
    "tmp_root",
]
