"""Revisión automática de suscripciones con notificación de escritorio.

Nunca acepta sugerencias ni descarga nada: solo ejecuta el `sync` de lectura,
resume las novedades pendientes y avisa **una sola vez** por conjunto nuevo.
"""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import sqlite3
import subprocess
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Final

from ytm_dl.config import Config, state_dir
from ytm_dl.core.clients import YTMusicClient
from ytm_dl.core.sync import SyncEngine, SyncResult
from ytm_dl.db.repositories import SourceRepository, SuggestionRepository
from ytm_dl.logging_setup import get_logger
from ytm_dl.models import Source, utcnow

log = get_logger("core.notify")

MAX_NAMED_SOURCES: Final = 3
NOTIFY_STATE_FILENAME: Final = "notify.json"
EXIT_OK: Final = 0
EXIT_ANOMALY: Final = 1
EXIT_SUGGESTIONS: Final = 10


@dataclass
class NotifyOutcome:
    code: int
    pending: int = 0
    anomalies: list[str] = field(default_factory=list)
    notified: bool = False
    kind: str | None = None
    title: str = ""
    body: str = ""
    skipped: str | None = None


def default_state_path() -> Path:
    return state_dir() / NOTIFY_STATE_FILENAME


def _read_state(path: Path) -> dict[str, str]:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def _write_state(path: Path, data: dict[str, str]) -> None:
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    except OSError as exc:  # pragma: no cover - permisos
        log.warning("No se pudo guardar el estado de notificaciones: %s", exc)


def _signature(parts: list[str]) -> str:
    digest = hashlib.sha256("\n".join(sorted(parts)).encode("utf-8")).hexdigest()
    return digest[:16]


def pending_by_source(conn: sqlite3.Connection) -> list[tuple[Source, int]]:
    """Sugerencias pendientes agrupadas por suscripción, en orden de fuente."""
    suggestions = SuggestionRepository(conn).list_pending()
    counts: dict[int, int] = {}
    for suggestion in suggestions:
        counts[suggestion.source_id] = counts.get(suggestion.source_id, 0) + 1
    repo = SourceRepository(conn)
    result: list[tuple[Source, int]] = []
    for source_id, count in sorted(counts.items()):
        source = repo.get(source_id)
        if source is not None:
            result.append((source, count))
    return result


def build_suggestion_message(groups: list[tuple[Source, int]]) -> tuple[str, str, int]:
    """(título, cuerpo, total) con un máximo de 3 listas nombradas."""
    total = sum(count for _, count in groups)
    pieces: list[str] = []
    for source, count in groups[:MAX_NAMED_SOURCES]:
        title = source.title or f"{(source.type.value if source.type else 'lista')} #{source.id}"
        pieces.append(f"«{title}» ({count})")
    named = ", ".join(pieces)
    remaining = len(groups) - MAX_NAMED_SOURCES
    if remaining > 0:
        named = f"{named} y {remaining} lista{'s' if remaining != 1 else ''} más"
    if total == 1:
        body = f"1 canción nueva en {named}. Abre ytm-dl para revisarla; no se ha descargado nada."
    else:
        body = (
            f"{total} canciones nuevas en {named}. "
            "Abre ytm-dl para revisarlas; no se ha descargado nada."
        )
    return "ytm-dl: novedades en tus playlists", body, total


def notify_send(title: str, body: str, *, env: dict[str, str] | None = None) -> bool:
    """`notify-send` si hay sesión gráfica; nunca lanza."""
    environment = env if env is not None else dict(os.environ)
    if shutil.which("notify-send") is None:
        log.info("notify-send no está instalado; se omite la notificación")
        return False
    if not (environment.get("DISPLAY") or environment.get("WAYLAND_DISPLAY")):
        log.info("Sin sesión gráfica (DISPLAY/WAYLAND_DISPLAY); se omite la notificación")
        return False
    try:
        proc = subprocess.run(
            ["notify-send", "--app-name=ytm-dl", "--icon=ytm-dl", title, body],
            capture_output=True,
            text=True,
            timeout=15,
            check=False,
            env=environment,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        log.warning("No se pudo enviar la notificación: %s", exc)
        return False
    if proc.returncode != 0:
        log.warning("notify-send devolvió %s: %s", proc.returncode, proc.stderr.strip())
        return False
    return True


def run_notify_sync(
    conn: sqlite3.Connection,
    config: Config,
    *,
    engine: SyncEngine | None = None,
    notifier: Callable[[str, str], bool] | None = None,
    state_path: Path | None = None,
    now: datetime | None = None,
) -> NotifyOutcome:
    """Revisa las suscripciones sin descargar y notifica si toca."""
    moment = now or utcnow()
    synchronizer = engine or SyncEngine(conn, YTMusicClient(), config=config)
    results: list[SyncResult] = synchronizer.check_all()

    anomalies = [result for result in results if result.aborted]
    groups = pending_by_source(conn)
    total = sum(count for _, count in groups)
    outcome = NotifyOutcome(
        code=EXIT_ANOMALY if anomalies else (EXIT_SUGGESTIONS if total else EXIT_OK),
        pending=total,
        anomalies=[result.error or "anomalía desconocida" for result in anomalies],
    )

    state_file = Path(state_path) if state_path is not None else default_state_path()
    state = _read_state(state_file)
    send = notifier or (lambda title, body: notify_send(title, body))
    changed = False

    if anomalies:
        signature = _signature(
            [f"{result.source.id}:{result.error or 'error'}" for result in anomalies]
        )
        if state.get("anomaly_signature") != signature:
            title = "ytm-dl: no se pudo revisar alguna lista"
            body = (
                "Falló la revisión de "
                + ", ".join(
                    f"«{result.source.title or result.source.url}»" for result in anomalies[:3]
                )
                + ". Se reintentará en la próxima ejecución."
            )
            outcome.title, outcome.body, outcome.kind = title, body, "anomaly"
            outcome.notified = bool(send(title, body))
            state["anomaly_signature"] = signature
            changed = True
    elif total:
        signature = _signature(
            [f"{source.id}:{count}" for source, count in groups]
            + sorted(
                suggestion.video_id for suggestion in SuggestionRepository(conn).list_pending()
            )
        )
        if state.get("suggestions_signature") != signature:
            title, body, _ = build_suggestion_message(groups)
            outcome.title, outcome.body, outcome.kind = title, body, "suggestions"
            outcome.notified = bool(send(title, body))
            state["suggestions_signature"] = signature
            changed = True
    else:
        state.pop("suggestions_signature", None)

    if outcome.notified:
        state["last_notified_at"] = moment.isoformat()
        state["last_kind"] = outcome.kind or ""
    if changed:
        _write_state(state_file, state)
    return outcome


__all__ = [
    "EXIT_ANOMALY",
    "EXIT_OK",
    "EXIT_SUGGESTIONS",
    "MAX_NAMED_SOURCES",
    "NotifyOutcome",
    "build_suggestion_message",
    "default_state_path",
    "notify_send",
    "pending_by_source",
    "run_notify_sync",
]
