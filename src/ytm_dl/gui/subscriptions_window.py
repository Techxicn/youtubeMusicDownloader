"""Ventana de suscripciones: listas, novedades y acciones."""

from __future__ import annotations

from typing import Any

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QAbstractItemView,
    QCheckBox,
    QComboBox,
    QDialog,
    QFileDialog,
    QFormLayout,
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
from ytm_dl.core.subscriptions import SubscriptionError, SubscriptionOptions
from ytm_dl.core.sync import SyncResult
from ytm_dl.db import connect
from ytm_dl.db.repositories import SourceRepository
from ytm_dl.gui import strings
from ytm_dl.gui.adapters import restore_geometry, save_geometry, theme_icon
from ytm_dl.gui.models import SubscriptionsTableModel, SuggestionsTableModel
from ytm_dl.gui.workers import (
    accept_suggestions_task,
    dismiss_suggestions_task,
    remove_source_task,
    save_source_options_task,
    submit,
    suggestions_task,
    sync_task,
)


class SourceOptionsDialog(QDialog):
    """Formato, carpeta y plantilla de una suscripción."""

    def __init__(self, title: str, options: SubscriptionOptions, parent: QWidget | None = None):
        super().__init__(parent)
        self.setWindowTitle(strings.SUB_OPTIONS_TITLE.format(title=title))
        self.setModal(True)
        layout = QFormLayout(self)

        self.format_combo = QComboBox(self)
        self.format_combo.addItems(("opus", "m4a"))
        self.format_combo.setCurrentText(options.format)
        self.dest_edit = QLineEdit(self)
        self.dest_edit.setText(options.target_dir or "")
        browse = QPushButton(strings.BUTTON_BROWSE, self)
        browse.clicked.connect(self._browse)
        dest_row = QHBoxLayout()
        dest_row.addWidget(self.dest_edit, 1)
        dest_row.addWidget(browse)
        self.template_edit = QLineEdit(self)
        self.template_edit.setText(options.template or "")

        self.playlist_combo = QComboBox(self)
        for label, value in strings.PLAYLIST_MODE_LABELS:
            self.playlist_combo.addItem(label, value)
        index = self.playlist_combo.findData(options.playlist_folder)
        self.playlist_combo.setCurrentIndex(max(0, index))
        self.playlist_numbering_check = QCheckBox(strings.SETTINGS_PLAYLIST_NUMBERING, self)
        self.playlist_numbering_check.setChecked(options.playlist_numbering)

        layout.addRow(strings.LABEL_FORMAT, self.format_combo)
        layout.addRow(strings.LABEL_DEST, dest_row)
        layout.addRow(strings.LABEL_TEMPLATE, self.template_edit)
        layout.addRow(strings.SETTINGS_PLAYLIST_FOLDER, self.playlist_combo)
        layout.addRow("", self.playlist_numbering_check)

        buttons = QHBoxLayout()
        cancel = QPushButton(strings.BUTTON_CANCEL, self)
        cancel.clicked.connect(self.reject)
        save = QPushButton(theme_icon("document-save"), strings.SETTINGS_SAVE, self)
        save.clicked.connect(self.accept)
        buttons.addStretch(1)
        buttons.addWidget(cancel)
        buttons.addWidget(save)
        layout.addRow(buttons)

    def _browse(self) -> None:
        folder = QFileDialog.getExistingDirectory(self, strings.LABEL_DEST, self.dest_edit.text())
        if folder:
            self.dest_edit.setText(folder)

    def options(self) -> SubscriptionOptions:
        return SubscriptionOptions(
            format=self.format_combo.currentText(),
            template=self.template_edit.text().strip() or None,
            target_dir=self.dest_edit.text().strip() or None,
            playlist_folder=str(self.playlist_combo.currentData()),
            playlist_numbering=self.playlist_numbering_check.isChecked(),
        )


class SubscriptionsWindow(QWidget):
    """Tabla de suscripciones con su panel de novedades."""

    def __init__(self, config: Config) -> None:
        super().__init__(None, Qt.WindowType.Window)
        self.setWindowTitle(strings.SUBSCRIPTIONS_TITLE)
        self.resize(1100, 720)
        self.config = config
        self._sync_tasks: list[Any] = []
        self._busy = False

        self.model = SubscriptionsTableModel(self)
        self.suggestions_model = SuggestionsTableModel(self)

        self._build_ui()
        restore_geometry(self, "subscriptions")
        self.reload()

    # ------------------------------------------------------------------ UI
    def _build_ui(self) -> None:
        layout = QVBoxLayout(self)

        self.table = QTableView(self)
        self.table.setModel(self.model)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.table.verticalHeader().setVisible(False)
        self.table.setAlternatingRowColors(True)
        self.table.horizontalHeader().setStretchLastSection(True)
        for column, width in ((0, 260), (1, 70), (2, 60), (3, 60), (4, 80), (5, 50), (6, 80)):
            self.table.setColumnWidth(column, width)
        layout.addWidget(self.table, 2)

        buttons = QHBoxLayout()
        self.sync_selected_button = QPushButton(
            theme_icon("view-refresh"), strings.BUTTON_SYNC_SELECTED, self
        )
        self.sync_selected_button.clicked.connect(self.sync_selected)
        self.sync_all_button = QPushButton(
            theme_icon("view-refresh"), strings.BUTTON_SYNC_ALL, self
        )
        self.sync_all_button.clicked.connect(self.sync_all)
        self.options_button = QPushButton(
            theme_icon("preferences-system"), strings.BUTTON_SUB_OPTIONS, self
        )
        self.options_button.clicked.connect(self.edit_options)
        self.remove_button = QPushButton(theme_icon("edit-delete"), strings.BUTTON_SUB_REMOVE, self)
        self.remove_button.clicked.connect(self.remove_subscription)
        for button in (
            self.sync_selected_button,
            self.sync_all_button,
            self.options_button,
            self.remove_button,
        ):
            buttons.addWidget(button)
        buttons.addStretch(1)
        layout.addLayout(buttons)

        self.progress = QProgressBar(self)
        self.progress.setVisible(False)
        self.status_label = QLabel("", self)
        layout.addWidget(self.progress)
        layout.addWidget(self.status_label)

        layout.addWidget(QLabel(strings.SUGGESTIONS_TITLE, self))
        self.suggestions_table = QTableView(self)
        self.suggestions_table.setModel(self.suggestions_model)
        self.suggestions_table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.suggestions_table.verticalHeader().setVisible(False)
        self.suggestions_table.horizontalHeader().setStretchLastSection(True)
        self.suggestions_table.setColumnWidth(0, 28)
        for column, width in ((1, 200), (2, 160), (3, 300), (4, 180), (5, 60), (6, 80)):
            self.suggestions_table.setColumnWidth(column, width)
        layout.addWidget(self.suggestions_table, 2)

        suggestion_buttons = QHBoxLayout()
        self.accept_button = QPushButton(
            theme_icon("go-down"), strings.BUTTON_ACCEPT_SUGGESTIONS, self
        )
        self.accept_button.clicked.connect(self.accept_suggestions)
        self.dismiss_button = QPushButton(
            theme_icon("edit-delete"), strings.BUTTON_DISMISS_SUGGESTIONS, self
        )
        self.dismiss_button.clicked.connect(self.dismiss_suggestions)
        suggestion_buttons.addWidget(self.accept_button)
        suggestion_buttons.addWidget(self.dismiss_button)
        suggestion_buttons.addStretch(1)
        layout.addLayout(suggestion_buttons)

        self.info_label = QLabel("", self)
        self.info_label.setWordWrap(True)
        self.info_label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        layout.addWidget(self.info_label)

    # ------------------------------------------------------------------ datos
    def reload(self) -> None:
        conn = connect(db_path())
        try:
            from ytm_dl.cli.sub_cmd import source_payload

            sources = SourceRepository(conn).list_subscribed()
            payload = [source_payload(conn, source) for source in sources]
        finally:
            conn.close()
        self.model.load(payload)
        task = submit(suggestions_task())
        task.signals.finished.connect(self.suggestions_model.load)

    def _selected_source(self) -> dict[str, Any] | None:
        indexes = self.table.selectionModel().selectedRows(0)
        if not indexes:
            return None
        return self.model.row_data(indexes[0].row())

    def _set_busy(self, busy: bool) -> None:
        self._busy = busy
        for button in (
            self.sync_selected_button,
            self.sync_all_button,
            self.options_button,
            self.remove_button,
            self.accept_button,
            self.dismiss_button,
        ):
            button.setEnabled(not busy)
        self.progress.setVisible(busy)

    # ------------------------------------------------------------------ acciones
    def sync_selected(self) -> None:
        source = self._selected_source()
        if source is None:
            self.status_label.setText("Selecciona una suscripción.")
            return
        message = strings.SUB_SYNC_RUNNING.format(title=source.get("title"))
        self._run_sync([int(source["id"])], message)

    def sync_all(self) -> None:
        self._run_sync(None, strings.BUTTON_SYNC_ALL)

    def _run_sync(self, source_ids: list[int] | None, message: str) -> None:
        if self._busy:
            return
        self._set_busy(True)
        self.status_label.setText(message)
        self.info_label.setText("")
        task = submit(sync_task(source_ids))
        self._sync_tasks.append(task)
        task.signals.progress.connect(self._on_sync_progress)
        task.signals.finished.connect(self._on_sync_done)
        task.signals.failed.connect(self._on_task_failed)

    def _on_sync_progress(self, done: int, total: int) -> None:
        self.progress.setRange(0, max(1, total))
        self.progress.setValue(done)

    def _on_sync_done(self, results: list[SyncResult]) -> None:
        self._set_busy(False)
        suggestions = sum(len(result.suggested) for result in results)
        failed = [result for result in results if result.aborted]
        message = strings.SUB_SYNC_DONE.format(suggested=suggestions, count=len(results))
        if failed:
            message += " " + strings.SUB_SYNC_FAILED.format(count=len(failed))
        self.status_label.setText(message)
        self._render_info(results)
        self.reload()

    def _render_info(self, results: list[SyncResult]) -> None:
        lines: list[str] = []
        removed = [(result, track) for result in results for track in result.removed]
        if removed:
            lines.append(strings.REMOVED_TITLE)
            for _result, track in removed[:12]:
                lines.append(f"  · {track.artist or '—'} — {track.title}")
        anomalies = [result for result in results if result.aborted]
        if anomalies:
            lines.append(strings.ANOMALIES_TITLE)
            for result in anomalies[:12]:
                lines.append(f"  · {result.title}: {result.error}")
        self.info_label.setText("\n".join(lines))

    def _on_task_failed(self, message: str) -> None:
        self._set_busy(False)
        self.status_label.setText(message)

    def accept_suggestions(self) -> None:
        ids = self.suggestions_model.checked_ids()
        if not ids:
            return
        self._set_busy(True)
        task = submit(accept_suggestions_task(ids))
        task.signals.finished.connect(self._on_accept_done)
        task.signals.failed.connect(self._on_task_failed)

    def _on_accept_done(self, count: int) -> None:
        self._set_busy(False)
        self.status_label.setText(strings.ACCEPTED_SUGGESTIONS.format(count=count))
        self.reload()

    def dismiss_suggestions(self) -> None:
        ids = self.suggestions_model.checked_ids()
        if not ids:
            return
        self._set_busy(True)
        task = submit(dismiss_suggestions_task(ids))
        task.signals.finished.connect(self._on_dismiss_done)
        task.signals.failed.connect(self._on_task_failed)

    def _on_dismiss_done(self, count: int) -> None:
        self._set_busy(False)
        self.status_label.setText(strings.DISMISSED_SUGGESTIONS.format(count=count))
        self.reload()

    def edit_options(self) -> None:
        source = self._selected_source()
        if source is None:
            self.status_label.setText("Selecciona una suscripción.")
            return
        try:
            options = source.get("options", {}) or {}
            current = SubscriptionOptions(
                format=options.get("format", "opus"),
                template=options.get("template"),
                target_dir=source.get("target_dir"),
                playlist_folder=options.get("playlist_folder", "hardlink"),
                playlist_numbering=bool(options.get("playlist_numbering", False)),
            )
        except SubscriptionError:
            current = SubscriptionOptions()
        dialog = SourceOptionsDialog(source.get("title") or "", current, self)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        try:
            options = dialog.options()
        except SubscriptionError as exc:
            QMessageBox.warning(self, strings.ERROR_TITLE, strings.ERROR_SETTINGS.format(error=exc))
            return
        task = submit(save_source_options_task(int(source["id"]), options))
        task.signals.finished.connect(lambda _r: self._after_options(source.get("title") or ""))
        task.signals.failed.connect(self._on_task_failed)

    def _after_options(self, title: str) -> None:
        self.status_label.setText(strings.SUB_OPTIONS_SAVED.format(title=title))
        self.reload()

    def remove_subscription(self) -> None:
        source = self._selected_source()
        if source is None:
            self.status_label.setText("Selecciona una suscripción.")
            return
        answer = QMessageBox.question(
            self,
            strings.ERROR_TITLE,
            strings.SUB_REMOVE_CONFIRM.format(title=source.get("title") or source.get("url")),
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if answer != QMessageBox.StandardButton.Yes:
            return
        task = submit(remove_source_task(int(source["id"])))
        task.signals.finished.connect(lambda _r: self.reload())
        task.signals.failed.connect(self._on_task_failed)

    def closeEvent(self, event) -> None:
        save_geometry(self, "subscriptions")
        event.accept()


__all__ = ["SourceOptionsDialog", "SubscriptionsWindow"]
