"""Ventana de vista previa: lista rápida, enriquecimiento y selección."""

from __future__ import annotations

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QPixmap
from PySide6.QtWidgets import (
    QAbstractItemView,
    QCheckBox,
    QComboBox,
    QFileDialog,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QProgressBar,
    QPushButton,
    QTableView,
    QVBoxLayout,
    QWidget,
)

from ytm_dl.config import Config, db_path
from ytm_dl.core.subscriptions import SUBSCRIBABLE_TYPES, SubscriptionError, SubscriptionOptions
from ytm_dl.core.urls import ParsedUrl
from ytm_dl.db import connect
from ytm_dl.db.repositories import TrackRepository
from ytm_dl.gui import strings
from ytm_dl.gui.adapters import restore_geometry, save_geometry, theme_icon
from ytm_dl.gui.models import PreviewFilterProxy, PreviewRow, PreviewTableModel
from ytm_dl.gui.workers import (
    Task,
    enqueue_task,
    enrich_listing,
    fetch_cover,
    read_local_cover,
    resolve_listing,
    submit,
)
from ytm_dl.models import SourceType

MAX_COVERS = 120


class PreviewWindow(QWidget):
    """Vista previa de un enlace con dos fases y selección de pistas."""

    enqueued = Signal(object)

    def __init__(self, url: str, config: Config) -> None:
        super().__init__(None, Qt.WindowType.Window)
        self.setWindowTitle(strings.PREVIEW_TITLE)
        self.resize(1050, 640)
        self.url = url
        self.config = config
        self._parsed: ParsedUrl | None = None
        self._result = None
        self._enriched = False
        self._listing_task = None
        self._enrich_task = None
        self._cover_tasks: list = []
        self._covers_seen: set[str] = set()

        self.model = PreviewTableModel(self)
        self.proxy = PreviewFilterProxy(self)
        self.proxy.setSourceModel(self.model)

        self._build_ui()
        restore_geometry(self, "preview")
        self._start_listing()

    # ------------------------------------------------------------------ UI
    def _build_ui(self) -> None:
        layout = QVBoxLayout(self)

        self.title_label = QLabel(strings.PREVIEW_PHASE_LISTING, self)
        self.title_label.setWordWrap(True)
        layout.addWidget(self.title_label)

        self.progress = QProgressBar(self)
        self.progress.setRange(0, 0)
        self.progress.setVisible(True)
        layout.addWidget(self.progress)

        self.status_label = QLabel("", self)
        layout.addWidget(self.status_label)

        filter_row = QHBoxLayout()
        self.search_edit = QLineEdit(self)
        self.search_edit.setPlaceholderText(strings.SEARCH_PLACEHOLDER)
        self.search_edit.setClearButtonEnabled(True)
        self.search_edit.textChanged.connect(self._apply_filter)
        filter_row.addWidget(self.search_edit, 1)
        layout.addLayout(filter_row)

        self.table = QTableView(self)
        self.table.setModel(self.proxy)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.verticalHeader().setVisible(False)
        self.table.setAlternatingRowColors(True)
        self.table.horizontalHeader().setStretchLastSection(True)
        self.table.setColumnWidth(0, 28)
        self.table.setColumnWidth(1, 56)
        for column, width in ((2, 180), (3, 320), (4, 220), (5, 60), (6, 80), (7, 60), (8, 120)):
            self.table.setColumnWidth(column, width)
        layout.addWidget(self.table, 1)

        options = QHBoxLayout()
        self.format_combo = QComboBox(self)
        self.format_combo.addItems(("opus", "m4a"))
        self.format_combo.setCurrentText(self.config.audio_format)
        self.dest_edit = QLineEdit(self)
        self.dest_edit.setPlaceholderText(str(self.config.music_dir))
        browse_button = QPushButton(strings.BUTTON_BROWSE, self)
        browse_button.clicked.connect(self._browse_dest)
        self.template_edit = QLineEdit(self)
        self.template_edit.setPlaceholderText(self.config.filename_template)
        options.addWidget(QLabel(strings.LABEL_FORMAT, self))
        options.addWidget(self.format_combo)
        options.addWidget(QLabel(strings.LABEL_DEST, self))
        options.addWidget(self.dest_edit, 1)
        options.addWidget(browse_button)
        options.addWidget(QLabel(strings.LABEL_TEMPLATE, self))
        options.addWidget(self.template_edit, 1)
        layout.addLayout(options)

        self.subscribe_check = QCheckBox(strings.LABEL_SUBSCRIBE, self)
        self.subscribe_check.setEnabled(False)
        layout.addWidget(self.subscribe_check)

        self.playlist_check = QCheckBox(strings.LABEL_PLAYLIST_FOLDER, self)
        self.playlist_check.setChecked(self.config.playlist_folder != "off")
        self.playlist_check.setVisible(False)
        self.playlist_numbering_check = QCheckBox(strings.LABEL_PLAYLIST_NUMBERING, self)
        self.playlist_numbering_check.setChecked(self.config.playlist_numbering)
        self.playlist_numbering_check.setVisible(False)
        playlist_row = QHBoxLayout()
        playlist_row.addWidget(self.playlist_check)
        playlist_row.addWidget(self.playlist_numbering_check)
        playlist_row.addStretch(1)
        layout.addLayout(playlist_row)

        buttons = QHBoxLayout()
        self.select_all_button = QPushButton(strings.BUTTON_SELECT_ALL, self)
        self.select_all_button.clicked.connect(lambda: self.model.set_all_selected(True))
        self.select_none_button = QPushButton(strings.BUTTON_SELECT_NONE, self)
        self.select_none_button.clicked.connect(lambda: self.model.set_all_selected(False))
        self.cancel_button = QPushButton(strings.BUTTON_CANCEL, self)
        self.cancel_button.clicked.connect(self.cancel)
        self.enqueue_button = QPushButton(theme_icon("go-down"), strings.BUTTON_ENQUEUE, self)
        self.enqueue_button.setEnabled(False)
        self.enqueue_button.clicked.connect(self.enqueue)
        buttons.addWidget(self.select_all_button)
        buttons.addWidget(self.select_none_button)
        buttons.addStretch(1)
        buttons.addWidget(self.cancel_button)
        buttons.addWidget(self.enqueue_button)
        layout.addLayout(buttons)

    # ------------------------------------------------------------------ fases
    def _start_listing(self) -> None:
        task = submit(resolve_listing(self.url))
        self._listing_task = task
        task.signals.finished.connect(self._on_listing)
        task.signals.failed.connect(self._on_failed)
        task.signals.cancelled.connect(self._on_cancelled)

    def _on_listing(self, payload: object) -> None:
        parsed, result = payload  # type: ignore[misc]
        self._parsed = parsed
        self._result = result
        self.title_label.setText(f"{result.title or self.url} · {len(result.tracks)} pistas")
        done_ids = self._done_ids([track.video_id for track in result.tracks])
        rows = [
            PreviewRow(
                track,
                selected=track.video_id not in done_ids,
                already_done=track.video_id in done_ids,
            )
            for track in result.tracks
        ]
        self.model.load(rows)
        is_playlist = parsed.type is SourceType.PLAYLIST
        self.playlist_check.setVisible(is_playlist)
        self.playlist_numbering_check.setVisible(is_playlist)
        self.subscribe_check.setEnabled(parsed.type in SUBSCRIBABLE_TYPES)
        if parsed.type not in SUBSCRIBABLE_TYPES:
            self.subscribe_check.setChecked(False)
            self.subscribe_check.setToolTip(strings.LABEL_SUBSCRIBE + " (solo playlists y álbumes)")
        if done_ids and len(done_ids) == len(result.tracks):
            # Todo descargado: no hay nada que enriquecer; se avisa y se muestran
            # las portadas ya guardadas en los archivos.
            self._enriched = True
            self.progress.setRange(0, 100)
            self.progress.setValue(100)
            self.enqueue_button.setEnabled(True)
            self.status_label.setText(strings.PREVIEW_ALL_DONE)
            self._load_covers()
            return
        self._start_enrichment()

    def _start_enrichment(self) -> None:
        if self._result is None:
            return
        total = len(self._result.tracks)
        self.progress.setRange(0, total)
        self.progress.setValue(0)
        self.status_label.setText(strings.PREVIEW_PHASE_ENRICHING.format(done=0, total=total))
        task = Task(enrich_listing(self._result.tracks))
        self._enrich_task = task
        # Conectar ANTES de arrancar: si no, las primeras señales se pierden y la
        # barra se queda en 0 %.
        task.signals.progress.connect(self._on_enrich_progress)
        task.signals.finished.connect(self._on_enriched)
        task.signals.failed.connect(self._on_failed)
        task.signals.cancelled.connect(self._on_cancelled)
        task.start()

    def _on_enrich_progress(self, done: int, total: int) -> None:
        self.progress.setRange(0, total)
        self.progress.setValue(done)
        self.status_label.setText(strings.PREVIEW_PHASE_ENRICHING.format(done=done, total=total))
        if self._result is not None and 0 < done <= len(self._result.tracks):
            self.model.update_track(self._result.tracks[done - 1])

    def _on_enriched(self, _tracks: object) -> None:
        self._enriched = True
        self.progress.setRange(0, 100)
        self.progress.setValue(100)
        self.enqueue_button.setEnabled(True)
        self.status_label.setText(
            strings.PREVIEW_PHASE_READY.format(
                count=len(self.model.rows()), selected=len(self.model.selected_ids())
            )
        )
        self._load_covers()

    def _load_covers(self) -> None:
        # Las ya descargadas usan la portada incrustada: no hace falta red.
        for row in self.model.rows():
            if not row.already_done or not row.track.file_path:
                continue
            task = submit(read_local_cover(row.track.file_path))
            self._cover_tasks.append(task)
            task.signals.finished.connect(
                lambda data, video_id=row.track.video_id: self._on_cover((video_id,), data)
            )
        queued: dict[str, list[str]] = {}
        for row in self.model.rows():
            url = row.track.cover_url
            if not url or url in self._covers_seen:
                continue
            self._covers_seen.add(url)
            queued.setdefault(url, []).append(row.track.video_id)
        for index, (url, video_ids) in enumerate(queued.items()):
            if index >= MAX_COVERS:
                break
            task = submit(fetch_cover(url))
            self._cover_tasks.append(task)
            task.signals.finished.connect(
                lambda data, ids=tuple(video_ids): self._on_cover(ids, data)
            )
            if len(self._cover_tasks) > MAX_COVERS + 5:
                self._cover_tasks = self._cover_tasks[-MAX_COVERS:]

    def _on_cover(self, video_ids: tuple[str, ...], data: object) -> None:
        if not isinstance(data, (bytes, bytearray)) or not data:
            return
        pixmap = QPixmap()
        if not pixmap.loadFromData(bytes(data)):
            return
        thumb = pixmap.scaled(
            48,
            48,
            Qt.AspectRatioMode.KeepAspectRatio,
            Qt.TransformationMode.SmoothTransformation,
        )
        for video_id in video_ids:
            self.model.set_cover(video_id, thumb)

    # ------------------------------------------------------------------ acciones
    def enqueue(self) -> None:
        selected = self.model.selected_ids()
        if not selected:
            QMessageBox.information(self, strings.ERROR_TITLE, strings.PREVIEW_NOTHING_SELECTED)
            return
        if not self._enriched or self._result is None or self._parsed is None:
            answer = QMessageBox.question(
                self,
                strings.ERROR_TITLE,
                strings.PREVIEW_WARNING,
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No,
            )
            if answer != QMessageBox.StandardButton.Yes:
                return
            self._cancel_tasks()

        try:
            options = SubscriptionOptions(
                format=self.format_combo.currentText(),
                template=self.template_edit.text().strip() or None,
                target_dir=self.dest_edit.text().strip() or None,
                playlist_folder=(
                    self.config.playlist_folder if self.playlist_check.isChecked() else "off"
                ),
                playlist_numbering=(
                    self.playlist_numbering_check.isChecked()
                    if self.playlist_check.isChecked()
                    else False
                ),
            )
        except SubscriptionError as exc:
            QMessageBox.warning(self, strings.ERROR_TITLE, strings.ERROR_SETTINGS.format(error=exc))
            return

        task = submit(
            enqueue_task(
                self._parsed,
                self._result,
                selected,
                config=self.config,
                subscribe_to=self.subscribe_check.isChecked(),
                options=options,
            )
        )
        task.signals.finished.connect(self._on_enqueued)
        task.signals.failed.connect(self._on_failed)

    def _on_enqueued(self, summary: object) -> None:
        self.enqueued.emit(summary)
        save_geometry(self, "preview")
        self.close()

    def update_config(self, config: Config) -> None:
        """Recarga la configuración efectiva tras guardar Ajustes."""
        self.config = config
        self.format_combo.setCurrentText(config.audio_format)
        self.dest_edit.setPlaceholderText(str(config.music_dir))
        self.template_edit.setPlaceholderText(config.filename_template)
        if hasattr(self, "playlist_check"):
            self.playlist_check.setChecked(config.playlist_folder != "off")

    def _browse_dest(self) -> None:
        folder = QFileDialog.getExistingDirectory(
            self, strings.LABEL_DEST, str(self.config.music_dir)
        )
        if folder:
            self.dest_edit.setText(folder)

    def _apply_filter(self) -> None:
        self.proxy.set_text(self.search_edit.text())

    def _cancel_tasks(self) -> None:
        for task in (self._listing_task, self._enrich_task):
            if task is not None:
                task.cancel()

    def cancel(self) -> None:
        self._cancel_tasks()
        save_geometry(self, "preview")
        self.close()

    # ------------------------------------------------------------------ eventos
    def _on_failed(self, message: str) -> None:
        self.progress.setVisible(False)
        self.status_label.setText(message)
        QMessageBox.warning(self, strings.ERROR_TITLE, strings.ERROR_URL.format(error=message))

    def _on_cancelled(self) -> None:
        self.status_label.setText(strings.PREVIEW_CANCELLED)

    def _done_ids(self, video_ids: list[str]) -> set[str]:
        conn = connect(db_path())
        try:
            repo = TrackRepository(conn)
            result: set[str] = set()
            for video_id in video_ids:
                track = repo.get(video_id)
                if track is not None and track.status.value == "done":
                    result.add(video_id)
            return result
        finally:
            conn.close()

    def closeEvent(self, event) -> None:
        save_geometry(self, "preview")
        event.accept()


__all__ = ["PreviewWindow"]
