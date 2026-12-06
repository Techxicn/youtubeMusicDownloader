"""Ventana principal: enlace, cola, controles, resumen y estado."""

from __future__ import annotations

import time
from pathlib import Path

from PySide6.QtCore import Qt, QTimer, QUrl
from PySide6.QtGui import QAction, QDesktopServices, QGuiApplication
from PySide6.QtWidgets import (
    QAbstractItemView,
    QComboBox,
    QGroupBox,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QMainWindow,
    QMenu,
    QMessageBox,
    QPushButton,
    QTableView,
    QVBoxLayout,
    QWidget,
)

from ytm_dl.config import Config, db_path, state_dir
from ytm_dl.core.locks import queue_lock_available
from ytm_dl.core.queue import QueueController, QueueSummary
from ytm_dl.core.space import free_bytes
from ytm_dl.db import connect
from ytm_dl.db.repositories import SourceRepository, TrackRepository
from ytm_dl.gui import strings
from ytm_dl.gui.adapters import (
    CooldownLabelState,
    ObserverBridge,
    app_settings,
    restore_geometry,
    save_geometry,
    theme_icon,
)
from ytm_dl.gui.models import (
    COLUMN_DOWNLOADED,
    VIDEO_ID_ROLE,
    ProgressDelegate,
    QueueFilterProxy,
    QueueRow,
    QueueTableModel,
    format_size,
)
from ytm_dl.gui.workers import QueueWorker, submit
from ytm_dl.logging_setup import get_logger
from ytm_dl.models import Track, TrackStatus, utcnow

log = get_logger("gui.main")

MAX_ROWS = 2000
RECONCILE_MS = 10_000
STATUS_TICK_MS = 1_000
SPACE_MS = 15_000

FILTERS = (
    (strings.FILTER_ALL, "all"),
    (strings.FILTER_ACTIVE, "active"),
    (strings.FILTER_PENDING, "pending"),
    (strings.FILTER_DONE, "done"),
    (strings.FILTER_ERROR, "error"),
)


class MainWindow(QMainWindow):
    """Ventana principal de ytm-dl."""

    def __init__(self, config: Config) -> None:
        super().__init__()
        self.config = config
        self.setWindowTitle(strings.MAIN_TITLE)
        self.resize(1180, 700)

        self.model = QueueTableModel(self)
        self.proxy = QueueFilterProxy(self)
        self.proxy.setSourceModel(self.model)

        self._bridge: ObserverBridge | None = None
        self._controller: QueueController | None = None
        self._worker: QueueWorker | None = None
        self._queue_state = "idle"
        self._cooldown = CooldownLabelState()
        self._last_summary: QueueSummary | None = None
        self._started_at: float | None = None
        self._preview_windows: list[object] = []
        self._subscriptions_window: object | None = None
        self._settings_window: object | None = None
        self._lock_available = True

        self._build_actions()
        self._build_ui()
        self._build_status_bar()
        self._refresh_queue()
        self._refresh_lock_state()
        self._start_timers()
        restore_geometry(self, "main")

    # ------------------------------------------------------------- construcción
    def _build_actions(self) -> None:
        self.action_preview = QAction(theme_icon("document-open"), strings.ACTION_PREVIEW, self)
        self.action_preview.setShortcut("Ctrl+P")
        self.action_preview.triggered.connect(self.open_preview_for_url)

        self.action_subscriptions = QAction(
            theme_icon("view-list-details"), strings.ACTION_SUBSCRIPTIONS, self
        )
        self.action_subscriptions.triggered.connect(self.open_subscriptions)

        self.action_settings = QAction(
            theme_icon("preferences-system"), strings.ACTION_SETTINGS, self
        )
        self.action_settings.setShortcut("Ctrl+,")
        self.action_settings.triggered.connect(self.open_settings)

        self.action_quit = QAction(strings.ACTION_QUIT, self)
        self.action_quit.setShortcut("Ctrl+Q")
        self.action_quit.triggered.connect(self.close)

        self.action_doctor = QAction(theme_icon("dialog-information"), strings.ACTION_DOCTOR, self)
        self.action_doctor.triggered.connect(self.open_settings)

    def _build_ui(self) -> None:
        menu_file = self.menuBar().addMenu(strings.MENU_FILE)
        menu_file.addAction(self.action_settings)
        menu_file.addSeparator()
        menu_file.addAction(self.action_quit)
        menu_view = self.menuBar().addMenu(strings.MENU_VIEW)
        menu_view.addAction(self.action_preview)
        menu_view.addAction(self.action_subscriptions)
        menu_help = self.menuBar().addMenu(strings.MENU_HELP)
        menu_help.addAction(self.action_doctor)

        toolbar = self.addToolBar("principal")
        toolbar.setMovable(False)
        # Iconos con etiqueta: sin texto no se entiende qué hace cada uno.
        toolbar.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        toolbar.addAction(self.action_preview)
        toolbar.addAction(self.action_subscriptions)
        toolbar.addAction(self.action_settings)

        central = QWidget(self)
        layout = QVBoxLayout(central)

        url_row = QHBoxLayout()
        self.url_edit = QLineEdit(self)
        self.url_edit.setPlaceholderText(strings.URL_PLACEHOLDER)
        self.url_edit.setClearButtonEnabled(True)
        self.url_edit.returnPressed.connect(self.open_preview_for_url)
        self.button_paste = QPushButton(strings.BUTTON_PASTE, self)
        self.button_paste.clicked.connect(self.paste_url)
        self.button_analyze = QPushButton(theme_icon("system-search"), strings.BUTTON_ANALYZE, self)
        self.button_analyze.clicked.connect(self.open_preview_for_url)
        url_row.addWidget(self.url_edit, 1)
        url_row.addWidget(self.button_paste)
        url_row.addWidget(self.button_analyze)
        layout.addLayout(url_row)

        filters = QHBoxLayout()
        self.filter_combo = QComboBox(self)
        for label, value in FILTERS:
            self.filter_combo.addItem(label, value)
        self.filter_combo.currentIndexChanged.connect(self._apply_filters)
        self.search_edit = QLineEdit(self)
        self.search_edit.setPlaceholderText(strings.SEARCH_PLACEHOLDER)
        self.search_edit.setClearButtonEnabled(True)
        self.search_edit.textChanged.connect(self._apply_filters)
        filters.addWidget(self.filter_combo)
        filters.addWidget(self.search_edit, 1)
        layout.addLayout(filters)

        self.table = QTableView(self)
        self.table.setModel(self.proxy)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.table.setAlternatingRowColors(True)
        self.table.setSortingEnabled(True)
        self.table.verticalHeader().setVisible(False)
        self.table.setItemDelegateForColumn(4, ProgressDelegate(self.table))
        header = self.table.horizontalHeader()
        header.setStretchLastSection(True)
        header.setSectionResizeMode(QHeaderView.ResizeMode.Interactive)
        self.table.setColumnWidth(0, 28)
        for column, width in (
            (1, 160),
            (2, 300),
            (3, 190),
            (4, 110),
            (5, 100),
            (6, 150),
            (7, 140),
            (8, 320),
            (9, 80),
        ):
            self.table.setColumnWidth(column, width)
        header.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        header.customContextMenuRequested.connect(self._header_context_menu)
        header.sortIndicatorChanged.connect(lambda *_: self._save_header_state())
        self._restore_header_state()
        self.table.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.table.customContextMenuRequested.connect(self._context_menu)
        layout.addWidget(self.table, 1)

        controls = QHBoxLayout()
        self.button_start = QPushButton(
            theme_icon("media-playback-start"), strings.BUTTON_START, self
        )
        self.button_start.clicked.connect(self.start_queue)
        self.button_pause = QPushButton(
            theme_icon("media-playback-pause"), strings.BUTTON_PAUSE, self
        )
        self.button_pause.clicked.connect(self.toggle_pause)
        self.button_pause.setEnabled(False)
        self.button_stop = QPushButton(theme_icon("media-playback-stop"), strings.BUTTON_STOP, self)
        self.button_stop.clicked.connect(self.stop_queue)
        self.button_stop.setEnabled(False)
        self.button_retry = QPushButton(
            theme_icon("view-refresh"), strings.BUTTON_RETRY_ERRORS, self
        )
        self.button_retry.clicked.connect(self.retry_errors)
        self.button_verify = QPushButton(theme_icon("dialog-ok-apply"), strings.BUTTON_VERIFY, self)
        self.button_verify.clicked.connect(self.verify_files)
        for button in (
            self.button_start,
            self.button_pause,
            self.button_stop,
            self.button_retry,
            self.button_verify,
        ):
            controls.addWidget(button)
        controls.addStretch(1)
        layout.addLayout(controls)

        self.summary_box = QGroupBox(strings.SUMMARY_TITLE, self)
        summary_layout = QVBoxLayout(self.summary_box)
        self.summary_label = QLabel("", self.summary_box)
        self.summary_label.setWordWrap(True)
        self.summary_label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        summary_layout.addWidget(self.summary_label)
        self.summary_box.setVisible(False)
        layout.addWidget(self.summary_box)

        self.setCentralWidget(central)

    def _build_status_bar(self) -> None:
        bar = self.statusBar()
        self.totals_label = QLabel(strings.TOTALS_TEXT.format(done=0, total=0, errors=0), self)
        self.state_label = QLabel(strings.STATUS_TEXT_NO_QUEUE, self)
        self.cooldown_label = QLabel("", self)
        self.speed_label = QLabel("", self)
        self.space_label = QLabel("", self)
        self.news_button = QPushButton("", self)
        self.news_button.setFlat(True)
        self.news_button.setVisible(False)
        self.news_button.setToolTip(strings.NEWS_TOOLTIP)
        self.news_button.clicked.connect(self.open_subscriptions)
        bar.addPermanentWidget(self.news_button)
        bar.addPermanentWidget(self.totals_label)
        bar.addPermanentWidget(self.state_label)
        bar.addPermanentWidget(self.cooldown_label)
        bar.addPermanentWidget(self.speed_label)
        bar.addPermanentWidget(self.space_label)
        self._update_space()

    def _update_news(self) -> None:
        """Indicador discreto de sugerencias sin confirmar."""
        try:
            from ytm_dl.db.repositories import SuggestionRepository

            conn = connect(db_path())
            try:
                count = SuggestionRepository(conn).count_pending()
            finally:
                conn.close()
        except Exception:  # base aún sin crear: sin indicador
            count = 0
        if count:
            template = strings.NEWS_COUNT_ONE if count == 1 else strings.NEWS_BUTTON
            self.news_button.setText(template.format(count=count))
            self.news_button.setVisible(True)
        else:
            self.news_button.setVisible(False)

    def _start_timers(self) -> None:
        self._reconcile_timer = QTimer(self)
        self._reconcile_timer.timeout.connect(self.reconcile)
        self._reconcile_timer.start(RECONCILE_MS)

        self._tick_timer = QTimer(self)
        self._tick_timer.timeout.connect(self._tick)
        self._tick_timer.start(STATUS_TICK_MS)

        self._space_timer = QTimer(self)
        self._space_timer.timeout.connect(self._update_space)
        self._space_timer.start(SPACE_MS)

    # ----------------------------------------------------------------- datos
    def _source_titles(self) -> dict[str, str]:
        conn = connect(db_path())
        try:
            return SourceRepository(conn).titles_by_track()
        finally:
            conn.close()

    def _refresh_queue(self) -> None:
        conn = connect(db_path())
        try:
            tracks = TrackRepository(conn).list_all(limit=MAX_ROWS)
        finally:
            conn.close()
        titles = self._source_titles()
        rows = [QueueRow.from_track(track, titles.get(track.video_id, "")) for track in tracks]
        self.model.load(rows)
        self._update_totals()

    def reconcile(self) -> None:
        """Reconciliación periódica con la BD (evita derivas del progreso)."""
        try:
            conn = connect(db_path())
        except Exception:  # base aún no creada o ventana cerrándose
            return
        try:
            tracks = TrackRepository(conn).list_all(limit=MAX_ROWS)
        except Exception:
            return
        finally:
            conn.close()
        self.model.apply_updates(tracks)
        self._update_totals()
        self._update_news()

    def _update_totals(self) -> None:
        rows = self.model.rows()
        done = sum(1 for row in rows if row.status == "done")
        errors = sum(1 for row in rows if row.status == "error")
        self.totals_label.setText(
            strings.TOTALS_TEXT.format(done=done, total=len(rows), errors=errors)
        )

    def _update_space(self) -> None:
        try:
            free = free_bytes(self.config.music_dir)
        except OSError:
            free = 0
        self.space_label.setText(strings.FREE_SPACE_TEXT.format(size=format_size(free)))

    def _apply_filters(self) -> None:
        self.proxy.set_status_filter(self.filter_combo.currentData())
        self.proxy.set_text(self.search_edit.text())

    # ----------------------------------------------------------------- lock
    def _refresh_lock_state(self) -> None:
        self._lock_available = queue_lock_available(state_dir())
        self.button_start.setEnabled(self._lock_available and not self._running())
        if not self._lock_available:
            self.state_label.setText(strings.STATUS_TEXT_ANOTHER_INSTANCE)
            self.state_label.setToolTip(strings.STATUS_TEXT_ANOTHER_INSTANCE)

    def _running(self) -> bool:
        return bool(self._worker is not None and self._worker.isRunning())

    # ----------------------------------------------------------------- cola
    def start_queue(self, children: list | None = None, *, source_id: int | None = None) -> None:
        if children is not None:
            return self.start_queue(children[0] if children else None)
        if self._running():
            return
        if not queue_lock_available(state_dir()):
            self._refresh_lock_state()
            QMessageBox.warning(
                self,
                strings.ERROR_TITLE,
                strings.ERROR_QUEUE_BUSY.format(error=strings.STATUS_TEXT_ANOTHER_INSTANCE),
            )
            return
        self._bridge = ObserverBridge(self)
        self._bridge.queue_state.connect(self._on_queue_state)
        self._bridge.track_started.connect(self._on_track_started)
        self._bridge.track_progress.connect(self._on_track_progress)
        self._bridge.track_done.connect(self._on_track_done)
        self._bridge.track_error.connect(self._on_track_error)
        self._bridge.cooldown.connect(self._on_cooldown)

        self._controller = QueueController()
        self._worker = QueueWorker(
            self.config,
            observer=self._bridge,
            controller=self._controller,
            source_id=source_id,
            video_ids=tuple(children or ()) or None,
        )
        self._worker.summary_ready.connect(self._on_summary)
        self._worker.failed.connect(self._on_queue_failed)
        self._worker.started_running.connect(self._on_started)
        self._worker.finished.connect(self._on_worker_finished)
        self._started_at = time.monotonic()
        self._last_summary = None
        self.button_start.setEnabled(False)
        self.button_stop.setEnabled(True)
        self.button_pause.setEnabled(True)
        self.button_pause.setText(strings.BUTTON_PAUSE)
        self._set_state("running")
        self._worker.start()

    def toggle_pause(self) -> None:
        controller = self._controller
        if controller is None:
            return
        if controller.paused:
            controller.resume()
            self.button_pause.setText(strings.BUTTON_PAUSE)
            self._set_state("running")
        else:
            controller.pause()
            self.button_pause.setText(strings.BUTTON_RESUME)
            self._set_state("paused")

    def stop_queue(self) -> None:
        if self._controller is not None:
            self._controller.request_stop(reason=strings.QUEUE_STATE_LABELS["stopped"])
            self._set_state("stopped")

    def _on_started(self) -> None:
        self._set_state("running")

    def _on_queue_state(self, state: str) -> None:
        self._set_state(state)

    def _set_state(self, state: str) -> None:
        self._queue_state = state
        label = strings.QUEUE_STATE_LABELS.get(state, state)
        self.state_label.setText(label)
        if state in {"running", "paused", "cooldown", "stopped"}:
            self.button_stop.setEnabled(True)
        if state == "cooldown":
            self.button_pause.setEnabled(False)
        elif state in {"running", "paused"}:
            self.button_pause.setEnabled(True)

    def _on_track_started(self, track: Track) -> None:
        self.model.update_track(track)

    def _on_track_progress(self, video_id: str, percent: float, speed: str) -> None:
        self.model.set_progress(video_id, percent, speed)

    def _on_track_done(self, track: Track, outcome: object) -> None:
        conn = connect(db_path())
        try:
            stored = TrackRepository(conn).get(track.video_id)
        finally:
            conn.close()
        self.model.update_track(stored or track)

    def _on_track_error(self, track: Track, message: str, kind: str) -> None:
        conn = connect(db_path())
        try:
            stored = TrackRepository(conn).get(track.video_id)
        finally:
            conn.close()
        self.model.update_track(stored or track)

    def _on_cooldown(self, seconds_left: float, reason: str) -> None:
        self._cooldown.start(seconds_left, reason)
        self._set_state("cooldown")
        self._render_cooldown()

    def _render_cooldown(self) -> None:
        if self._cooldown.seconds_left > 0:
            self.cooldown_label.setText(
                strings.COOLDOWN_TEXT.format(
                    seconds=self._cooldown.seconds_left, reason=self._cooldown.reason[:40]
                )
            )
        else:
            self.cooldown_label.setText("")

    def _on_summary(self, summary: QueueSummary) -> None:
        self._last_summary = summary
        self._render_summary(summary)
        self.reconcile()

    def _on_queue_failed(self, message: str) -> None:
        self._set_state("idle")
        self.button_start.setEnabled(True)
        QMessageBox.warning(
            self, strings.ERROR_TITLE, strings.ERROR_QUEUE_BUSY.format(error=message)
        )

    def _on_worker_finished(self) -> None:
        self._worker = None
        self._controller = None
        self._started_at = None
        self.button_start.setEnabled(self._lock_available)
        self.button_pause.setEnabled(False)
        self.button_stop.setEnabled(False)
        if self._queue_state != "idle":
            self._set_state("idle")
        self._refresh_lock_state()

    def _render_summary(self, summary: QueueSummary) -> None:
        lines = [
            strings.SUMMARY_LINES.format(
                done=summary.done, existing=self._existing_count(), errors=summary.errors
            ),
            strings.SUMMARY_TIME.format(
                elapsed=_format_duration(summary.elapsed_s),
                rate=summary.downloads_per_minute,
                size=format_size(summary.bytes_written),
            ),
        ]
        if summary.recovered or summary.cleaned_temp:
            lines.append(
                strings.SUMMARY_RECOVERY.format(
                    recovered=summary.recovered, cleaned=summary.cleaned_temp
                )
            )
        if summary.stopped_reason:
            lines.append(strings.SUMMARY_STOPPED.format(reason=summary.stopped_reason))
        if summary.error_details:
            lines.append(strings.SUMMARY_ERRORS)
            for _video_id, title, message in summary.error_details[:10]:
                lines.append(f"  · {title}: {message[:140]}")
        if summary.unofficial:
            lines.append(strings.SUMMARY_UNOFFICIAL)
            for video_id, title in summary.unofficial[:10]:
                lines.append(f"  · {title} ({video_id})")
        self.summary_label.setText("\n".join(lines))
        self.summary_box.setVisible(True)

    def _existing_count(self) -> int:
        return sum(1 for row in self.model.rows() if row.status == "done")

    def _tick(self) -> None:
        if self._cooldown.seconds_left > 0:
            self._cooldown.tick(STATUS_TICK_MS / 1000)
            self._render_cooldown()
        if self._started_at and self._last_summary is None:
            elapsed = max(1.0, time.monotonic() - self._started_at)
            rows = self.model.rows()
            active = [row for row in rows if row.status == "downloading"]
            done = sum(1 for row in rows if row.status == "done")
            pending = sum(1 for row in rows if row.status == "pending")
            rate = done / elapsed * 60
            eta_s = (pending / (rate / 60)) if rate > 0 and pending else 0
            detail = f"{active[0].title[:28]} · " if active else ""
            self.speed_label.setText(
                detail + strings.SPEED_TEXT.format(rate=rate, eta=_format_duration(eta_s))
            )

    # ------------------------------------------------------------------ acciones
    def paste_url(self) -> None:
        text = QGuiApplication.clipboard().text().strip()
        if text:
            self.url_edit.setText(text)

    def open_preview_for_url(self) -> None:
        url = self.url_edit.text().strip()
        if not url:
            return
        from ytm_dl.gui.preview_window import PreviewWindow

        window = PreviewWindow(url, self.config)
        window.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        window.enqueued.connect(self._on_preview_enqueued)
        window.show()
        self._preview_windows = [w for w in self._preview_windows if _alive(w)]
        self._preview_windows.append(window)

    def _on_preview_enqueued(self, summary: object) -> None:
        self.reconcile()
        queued = getattr(summary, "queued", 0)
        if queued:
            self.statusBar().showMessage(
                strings.PREVIEW_ENQUEUED.format(
                    queued=queued, skipped=getattr(summary, "skipped_done", 0)
                ),
                8000,
            )

    def open_subscriptions(self) -> None:
        from ytm_dl.gui.subscriptions_window import SubscriptionsWindow

        if self._subscriptions_window is None or not _alive(self._subscriptions_window):
            self._subscriptions_window = SubscriptionsWindow(self.config)
        self._subscriptions_window.show()
        self._subscriptions_window.raise_()
        if hasattr(self._subscriptions_window, "reload"):
            self._subscriptions_window.reload()

    def open_settings(self) -> None:
        from ytm_dl.gui.settings_window import SettingsWindow

        if self._settings_window is None or not _alive(self._settings_window):
            self._settings_window = SettingsWindow()
            self._settings_window.config_saved.connect(self._on_config_saved)
        self._settings_window.show()
        self._settings_window.raise_()

    def _on_config_saved(self, config: object) -> None:
        """Ajustes guardados: recargar sin reiniciar (la causa del bug de carpeta)."""
        if not isinstance(config, Config):
            return
        self.config = config
        for window in self._preview_windows:
            if _alive(window) and hasattr(window, "update_config"):
                window.update_config(config)
        if self._subscriptions_window is not None and _alive(self._subscriptions_window):
            self._subscriptions_window.config = config
        self.reconcile()
        self.statusBar().showMessage(strings.CONFIG_RELOADED, 6000)

    def retry_errors(self) -> None:
        conn = connect(db_path())
        try:
            repo = TrackRepository(conn)
            selected = self._selected_video_ids()
            if selected:
                targets = [
                    video_id
                    for video_id in selected
                    if (track := repo.get(video_id)) is not None
                    and track.status is TrackStatus.ERROR
                ]
            else:
                targets = [track.video_id for track in repo.list_by_status(TrackStatus.ERROR)]
            if not targets:
                self.statusBar().showMessage("No hay pistas en error.", 5000)
                return
            for video_id in targets:
                repo.requeue(video_id, reset_attempts=True, when=utcnow())
        finally:
            conn.close()
        self.reconcile()
        self.statusBar().showMessage(f"{len(targets)} pistas devueltas a pendiente.", 6000)

    def verify_files(self) -> None:
        def task(progress, cancel):
            conn = connect(db_path())
            try:
                repo = TrackRepository(conn)
                done = repo.list_by_status(TrackStatus.DONE)
                missing: list[str] = []
                for track in done:
                    if not track.file_path or not Path(track.file_path).exists():
                        repo.requeue(track.video_id, reset_attempts=True, when=utcnow())
                        missing.append(track.title)
                return missing
            finally:
                conn.close()

        def done(missing: list[str]) -> None:
            self.reconcile()
            if missing:
                QMessageBox.information(
                    self,
                    strings.ERROR_TITLE,
                    f"{len(missing)} pistas sin archivo vuelven a pendiente:\n"
                    + "\n".join(f"· {title}" for title in missing[:10]),
                )
            else:
                self.statusBar().showMessage("Todas las pistas tienen su archivo.", 6000)

        worker = submit(task)
        worker.signals.finished.connect(done)

    # ----------------------------------------------------------------- menú contextual
    def _selected_video_ids(self) -> list[str]:
        rows = {index.row() for index in self.table.selectionModel().selectedRows(0)}
        result: list[str] = []
        for proxy_row in sorted(rows):
            source_index = self.proxy.mapToSource(self.proxy.index(proxy_row, 0))
            video_id = self.proxy.sourceModel().data(source_index, VIDEO_ID_ROLE)
            if video_id:
                result.append(str(video_id))
        return result

    # ------------------------------------------------------- columnas y orden
    def _header_context_menu(self, position: object) -> None:
        header = self.table.horizontalHeader()
        menu = QMenu(self)
        for column, title in enumerate(self.model.HEADERS):
            if column == 0:
                continue
            action = menu.addAction(title or strings.COLUMNS_UNTITLED)
            action.setCheckable(True)
            action.setChecked(not header.isSectionHidden(column))
            action.toggled.connect(
                lambda visible, current=column: self._toggle_column(current, visible)
            )
        menu.addSeparator()
        reset = menu.addAction(strings.COLUMNS_RESET)
        reset.triggered.connect(self._reset_columns)
        menu.exec(header.mapToGlobal(position))

    def _toggle_column(self, column: int, visible: bool) -> None:
        self.table.setColumnHidden(column, not visible)
        self._save_header_state()

    def _reset_columns(self) -> None:
        header = self.table.horizontalHeader()
        for column in range(len(self.model.HEADERS)):
            header.setSectionHidden(column, column in strings.QUEUE_HIDDEN_COLUMNS)
        for column, width in self._default_widths().items():
            self.table.setColumnWidth(column, width)
        self._save_header_state()

    @staticmethod
    def _default_widths() -> dict[int, int]:
        return {
            0: 28,
            1: 160,
            2: 300,
            3: 190,
            4: 110,
            5: 100,
            6: 150,
            7: 140,
            8: 320,
            9: 80,
        }

    def _save_header_state(self) -> None:
        header = self.table.horizontalHeader()
        settings = app_settings()
        settings.setValue("queue/header_state", header.saveState())
        settings.setValue("queue/sort_column", int(header.sortIndicatorSection()))
        settings.setValue("queue/sort_order", header.sortIndicatorOrder().value)

    def _restore_header_state(self) -> None:
        header = self.table.horizontalHeader()
        settings = app_settings()
        state = settings.value("queue/header_state")
        if state is not None:
            header.restoreState(state)
        else:
            for column in strings.QUEUE_HIDDEN_COLUMNS:
                self.table.setColumnHidden(column, True)
            for column, width in self._default_widths().items():
                self.table.setColumnWidth(column, width)
        column = settings.value("queue/sort_column")
        order = settings.value("queue/sort_order")
        if column is not None:
            self.table.sortByColumn(int(column), Qt.SortOrder(int(order)))
        else:
            self.table.sortByColumn(COLUMN_DOWNLOADED, Qt.SortOrder.DescendingOrder)

    def _context_menu(self, position) -> None:
        index = self.table.indexAt(position)
        if not index.isValid():
            return
        source_index = self.proxy.mapToSource(index)
        row = self.model.row_data(source_index.row())
        if row is None:
            return
        menu = QMenu(self)
        action_retry = menu.addAction(theme_icon("view-refresh"), strings.MENU_RETRY)
        action_open = menu.addAction(theme_icon("folder-open"), strings.MENU_OPEN_FOLDER)
        action_copy = menu.addAction(theme_icon("edit-copy"), strings.MENU_COPY_URL)
        action_detail = menu.addAction(theme_icon("dialog-information"), strings.MENU_DETAILS)
        action_retry.setEnabled(row.status == "error")
        action_open.setEnabled(bool(row.file_path))
        action_detail.setEnabled(bool(row.error))
        chosen = menu.exec(self.table.viewport().mapToGlobal(position))
        if chosen is action_retry:
            self.retry_track(row.video_id)
        elif chosen is action_open:
            self.open_folder(row.file_path)
        elif chosen is action_copy:
            QGuiApplication.clipboard().setText(f"https://music.youtube.com/watch?v={row.video_id}")
            self.statusBar().showMessage(strings.COPIED, 4000)
        elif chosen is action_detail:
            QMessageBox.information(
                self,
                strings.DETAIL_TITLE,
                strings.DETAIL_LINES.format(
                    artist=row.artist,
                    title=row.title,
                    album=row.album,
                    status=strings.STATUS_LABELS.get(row.status, row.status),
                    path=row.file_path or "—",
                    error=row.error or "—",
                ),
            )

    def retry_track(self, video_id: str) -> None:
        conn = connect(db_path())
        try:
            TrackRepository(conn).requeue(video_id, reset_attempts=True, when=utcnow())
        finally:
            conn.close()
        self.reconcile()

    def open_folder(self, file_path: str) -> None:
        if not file_path:
            self.statusBar().showMessage(strings.NO_FOLDER, 5000)
            return
        folder = Path(file_path).parent
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(folder)))

    # ----------------------------------------------------------------- cierre
    def closeEvent(self, event) -> None:
        if self._running():
            answer = QMessageBox.question(
                self,
                strings.ERROR_TITLE,
                strings.CONFIRM_CLOSE_QUEUE,
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No,
            )
            if answer != QMessageBox.StandardButton.Yes:
                event.ignore()
                return
            if self._controller is not None:
                self._controller.request_stop(reason="cerrando la ventana")
            if self._worker is not None:
                self._worker.wait(15_000)
            self._worker = None
            self._controller = None
        save_geometry(self, "main")
        event.accept()


def _format_duration(seconds: float) -> str:
    if not seconds or seconds < 0:
        return "—"
    total = int(seconds)
    hours, rest = divmod(total, 3600)
    minutes, secs = divmod(rest, 60)
    if hours:
        return f"{hours}h{minutes:02d}m"
    return f"{minutes}m{secs:02d}s"


def _alive(obj: object) -> bool:
    try:
        from shiboken6 import isValid

        return bool(isValid(obj))
    except Exception:  # pragma: no cover - shiboken siempre está con PySide6
        return True


__all__ = ["FILTERS", "MainWindow"]
