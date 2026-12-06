"""Genera las capturas de la GUI en modo `offscreen` con datos de la BD real.

Uso:
    QT_QPA_PLATFORM=offscreen python tools/capturas_gui.py

Las capturas se guardan en `docs/capturas/`. Se trabaja sobre una **copia** de
la base de datos (en el directorio de caché) para poder mostrar sugerencias
pendientes sin tocar la biblioteca real; pistas, fuentes y estados son reales.
La fila «descargando» y la «pendiente» de la cola son ilustrativas (la cola real
está en reposo) y el script no toca la red.
"""

from __future__ import annotations

import os
import shutil
import sqlite3
import sys
from datetime import UTC, datetime
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

ROOT = Path(__file__).resolve().parents[1]
SCRATCH = Path.home() / ".hermes" / "cache" / "scratch" / "fase6"
CAPTURES = ROOT / "docs" / "capturas"

REAL_DB = Path.home() / ".local" / "share" / "ytm-dl" / "ytm-dl.db"
WORK_XDG = SCRATCH / "xdg-data"
WORK_DB = WORK_XDG / "ytm-dl" / "ytm-dl.db"


def prepare_database() -> None:
    SCRATCH.mkdir(parents=True, exist_ok=True)
    WORK_DB.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy(REAL_DB, WORK_DB)
    conn = sqlite3.connect(WORK_DB)
    now = datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
    rows = conn.execute(
        "SELECT st.video_id FROM source_tracks AS st "
        "JOIN tracks AS t ON t.video_id = st.video_id "
        "WHERE st.source_id = (SELECT id FROM sources WHERE subscribed = 1 ORDER BY id LIMIT 1) "
        "AND t.status = 'done' ORDER BY st.position LIMIT 4"
    ).fetchall()
    source_id = conn.execute(
        "SELECT id FROM sources WHERE subscribed = 1 ORDER BY id LIMIT 1"
    ).fetchone()[0]
    conn.execute("DELETE FROM suggestions")
    for index, (video_id,) in enumerate(rows):
        note = "posible duplicado de una pista ya descargada" if index == 2 else None
        conn.execute(
            "INSERT OR IGNORE INTO suggestions (source_id, video_id, kind, note, found_at) "
            "VALUES (?, ?, ?, ?, ?)",
            (source_id, video_id, "duplicate" if note else "new", note, now),
        )
    conn.commit()
    conn.close()


def main() -> int:
    prepare_database()
    os.environ["XDG_DATA_HOME"] = str(WORK_XDG)
    # Ajustes (QSettings) en la caché: no se toca la configuración del usuario.
    (SCRATCH / "cfg").mkdir(parents=True, exist_ok=True)
    os.environ["XDG_CONFIG_HOME"] = str(SCRATCH / "cfg")
    sys.path.insert(0, str(ROOT / "src"))

    from PySide6.QtCore import QObject, Signal
    from PySide6.QtWidgets import QApplication

    from ytm_dl.cli.sub_cmd import source_payload
    from ytm_dl.config import load_config
    from ytm_dl.core.resolver import ResolveResult
    from ytm_dl.core.urls import parse_url
    from ytm_dl.db import connect
    from ytm_dl.db.repositories import SourceRepository, SuggestionRepository, TrackRepository
    from ytm_dl.gui import preview_window as preview_module
    from ytm_dl.gui import subscriptions_window as subs_module
    from ytm_dl.gui.main_window import MainWindow
    from ytm_dl.gui.models import PreviewRow, QueueRow
    from ytm_dl.gui.preview_window import PreviewWindow
    from ytm_dl.gui.settings_window import SettingsWindow
    from ytm_dl.gui.subscriptions_window import SubscriptionsWindow

    class _DummySignals(QObject):
        finished = Signal(object)
        failed = Signal(str)
        progress = Signal(int, int)
        cancelled = Signal()

    class _DummyTask:
        def __init__(self) -> None:
            self.signals = _DummySignals()

        def cancel(self) -> None:
            return None

    # Ni la vista previa ni las suscripciones deben lanzar tareas reales.
    preview_module.submit = lambda _fn: _DummyTask()
    subs_module.submit = lambda _fn: _DummyTask()

    CAPTURES.mkdir(parents=True, exist_ok=True)
    app = QApplication([])
    config = load_config().config

    conn = connect(str(WORK_DB))
    try:
        tracks = TrackRepository(conn).list_all(limit=2000)
        titles = SourceRepository(conn).titles_by_track()
    finally:
        conn.close()

    # ---------------------------------------------------------------- principal
    main_window = MainWindow(config)
    main_window.resize(1180, 720)
    rows = [QueueRow.from_track(track, titles.get(track.video_id, "")) for track in tracks]
    rows.insert(
        0,
        QueueRow(
            video_id="dQw4w9WgXcQ",
            artist="Deftones",
            title="Change (In the House of Flies)",
            album="White Pony",
            status="downloading",
            percent=42.0,
            speed="1.4 MiB/s",
            source="Vista previa",
        ),
    )
    rows.insert(
        1,
        QueueRow(
            video_id="kXYiU_JCYtU",
            artist="Nirvana",
            title="Numb",
            album="In Utero",
            status="pending",
            source="Vista previa",
        ),
    )
    main_window.model.load(rows)
    main_window._update_totals()
    main_window._set_state("running")
    main_window.speed_label.setText("3.1 pistas/min · ETA 12m40s")
    main_window.show()
    app.processEvents()
    main_window.grab().save(str(CAPTURES / "01_principal.png"))

    # Orden por «Descargada» (descendente y ascendente) y columna «Carpeta».
    from PySide6.QtCore import Qt

    main_window.table.sortByColumn(7, Qt.SortOrder.DescendingOrder)
    app.processEvents()
    main_window.grab().save(str(CAPTURES / "06_descargada_desc.png"))
    main_window.table.sortByColumn(7, Qt.SortOrder.AscendingOrder)
    app.processEvents()
    main_window.grab().save(str(CAPTURES / "07_descargada_asc.png"))
    main_window.resize(1520, 820)
    main_window.table.setColumnHidden(8, False)
    main_window.table.setColumnWidth(6, 150)
    main_window.table.setColumnWidth(8, 480)
    main_window.table.sortByColumn(7, Qt.SortOrder.DescendingOrder)
    app.processEvents()
    main_window.grab().save(str(CAPTURES / "08_carpeta.png"))
    main_window.resize(1180, 720)

    # ---------------------------------------------------------------- vista previa
    url = "https://music.youtube.com/playlist?list=PLnmGglTWI8qttk2Dsmftf7CW4dKvesiTq"
    preview = PreviewWindow(url, config)
    preview.resize(1050, 640)
    parsed = parse_url(url)
    conn = connect(str(WORK_DB))
    try:
        sample = TrackRepository(conn).list_all(limit=12)
    finally:
        conn.close()
    result = ResolveResult(
        source_url=url, source_type=parsed.type, title="ana & diana", tracks=sample
    )
    preview._parsed = parsed
    preview._result = result
    preview._enriched = True
    preview.model.load(
        [
            PreviewRow(track, selected=index % 5 != 0, already_done=index % 5 == 0)
            for index, track in enumerate(sample)
        ]
    )
    preview.title_label.setText(f"ana & diana · {len(sample)} pistas")
    preview.progress.setRange(0, 100)
    preview.progress.setValue(100)
    preview.status_label.setText(
        f"Lista preparada: {len(sample)} pistas ({len(preview.model.selected_ids())} seleccionadas)"
    )
    preview.enqueue_button.setEnabled(True)
    preview.subscribe_check.setEnabled(True)
    preview.show()
    app.processEvents()
    preview.grab().save(str(CAPTURES / "02_vista_previa.png"))

    # ---------------------------------------------------------------- suscripciones
    subscriptions = SubscriptionsWindow(config)
    subscriptions.resize(1100, 760)
    conn = connect(str(WORK_DB))
    try:
        sources = SourceRepository(conn).list_subscribed()
        payload = [source_payload(conn, source) for source in sources]
        suggestion_rows = []
        repo = SuggestionRepository(conn)
        for source in sources:
            for suggestion in repo.list_pending(source_id=source.id):
                track = TrackRepository(conn).get(suggestion.video_id)
                if track is None:
                    continue
                suggestion_rows.append(
                    {
                        "video_id": track.video_id,
                        "artist": track.artist,
                        "title": track.title,
                        "album": track.album,
                        "year": track.year,
                        "duration_s": track.duration_s,
                        "note": suggestion.note,
                        "source": source.title or "",
                    }
                )
    finally:
        conn.close()
    subscriptions.model.load(payload)
    subscriptions.suggestions_model.load(suggestion_rows)
    subscriptions.status_label.setText(
        f"Revisión terminada: {len(suggestion_rows)} sugerencias nuevas en {len(payload)} listas."
    )
    subscriptions.show()
    app.processEvents()
    subscriptions.grab().save(str(CAPTURES / "03_suscripciones.png"))

    # ---------------------------------------------------------------- ajustes
    settings = SettingsWindow()
    settings.resize(760, 620)
    settings.show()
    settings.show_tab(0)
    app.processEvents()
    settings.grab().save(str(CAPTURES / "04_ajustes.png"))

    # diagnóstico con las comprobaciones reales de este equipo
    from ytm_dl.cli.doctor import collect_checks
    from ytm_dl.config import db_path as current_db_path

    checks = collect_checks(config=config, database=current_db_path())
    settings.show_tab(1)
    settings._on_doctor(checks)
    app.processEvents()
    settings.grab().save(str(CAPTURES / "05_ajustes_diagnostico.png"))

    print("Capturas en", CAPTURES)
    for path in sorted(CAPTURES.glob("*.png")):
        print(" ", path.name, path.stat().st_size, "bytes")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
