"""Ventana de ajustes: configuración validada y diagnóstico del entorno."""

from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDoubleSpinBox,
    QFileDialog,
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QSpinBox,
    QTableWidget,
    QTableWidgetItem,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from ytm_dl.config import (
    MAX_CONCURRENCY,
    MAX_RETRIES_LIMIT,
    MIN_CONCURRENCY,
    Config,
    ConfigError,
    load_config,
    save_config,
)
from ytm_dl.core.paths import render_relative
from ytm_dl.gui import strings
from ytm_dl.gui.adapters import restore_geometry, save_geometry, theme_icon
from ytm_dl.gui.workers import doctor_task, submit
from ytm_dl.models import Track

SAMPLE_TRACK = Track(
    video_id="GaEG7K2xs6o",
    title="Exit Music (For A Film)",
    artist="Radiohead",
    album="OK Computer OKNOTOK 1997 2017",
    album_artist="Radiohead",
    year=1997,
    track_number=4,
)


class SettingsWindow(QWidget):
    """Formulario de configuración con validación en línea y pestaña de diagnóstico."""

    config_saved = Signal(object)

    def __init__(self) -> None:
        super().__init__(None, Qt.WindowType.Window)
        self.setWindowTitle(strings.SETTINGS_TITLE)
        self.resize(760, 560)
        loaded = load_config()
        self._config = loaded.config
        self._build_ui()
        self._load(self._config)
        restore_geometry(self, "settings")

    # ------------------------------------------------------------------ UI
    def _build_ui(self) -> None:
        layout = QVBoxLayout(self)
        self.tabs = QTabWidget(self)
        self.tabs.addTab(self._build_general(), strings.SETTINGS_TAB_GENERAL)
        self.tabs.addTab(self._build_doctor(), strings.SETTINGS_TAB_DOCTOR)
        layout.addWidget(self.tabs)

    def _build_general(self) -> QWidget:
        page = QWidget(self)
        layout = QVBoxLayout(page)
        form = QFormLayout()

        self.music_dir_edit = QLineEdit(page)
        browse = QPushButton(strings.BUTTON_BROWSE, page)
        browse.clicked.connect(self._browse_music_dir)
        row = QHBoxLayout()
        row.addWidget(self.music_dir_edit, 1)
        row.addWidget(browse)
        form.addRow(strings.SETTINGS_MUSIC_DIR, row)

        self.template_edit = QLineEdit(page)
        self.template_edit.textChanged.connect(self._update_template_preview)
        form.addRow(strings.SETTINGS_TEMPLATE, self.template_edit)
        self.template_preview = QLabel("", page)
        self.template_preview.setWordWrap(True)
        form.addRow("", self.template_preview)

        self.concurrency_spin = QSpinBox(page)
        self.concurrency_spin.setRange(MIN_CONCURRENCY, MAX_CONCURRENCY)
        form.addRow(strings.SETTINGS_CONCURRENCY, self.concurrency_spin)

        self.pause_min_spin = QDoubleSpinBox(page)
        self.pause_min_spin.setRange(0.0, 60.0)
        self.pause_min_spin.setSingleStep(0.5)
        form.addRow(strings.SETTINGS_PAUSE_MIN, self.pause_min_spin)

        self.pause_max_spin = QDoubleSpinBox(page)
        self.pause_max_spin.setRange(0.0, 120.0)
        self.pause_max_spin.setSingleStep(0.5)
        form.addRow(strings.SETTINGS_PAUSE_MAX, self.pause_max_spin)

        self.format_combo = QComboBox(page)
        self.format_combo.addItems(("opus", "m4a"))
        form.addRow(strings.SETTINGS_FORMAT, self.format_combo)

        self.playlist_combo = QComboBox(page)
        for label, value in strings.PLAYLIST_MODE_LABELS:
            self.playlist_combo.addItem(label, value)
        form.addRow(strings.SETTINGS_PLAYLIST_FOLDER, self.playlist_combo)

        self.playlist_numbering_check = QCheckBox(strings.SETTINGS_PLAYLIST_NUMBERING, page)
        form.addRow("", self.playlist_numbering_check)

        self.retries_spin = QSpinBox(page)
        self.retries_spin.setRange(0, MAX_RETRIES_LIMIT)
        form.addRow(strings.SETTINGS_RETRIES, self.retries_spin)

        layout.addLayout(form)

        # ------------------------------------------------- revisión automática
        self.auto_group = QGroupBox(strings.SETTINGS_AUTO_REVIEW, page)
        auto_layout = QVBoxLayout(self.auto_group)
        self.auto_check = QCheckBox(strings.SETTINGS_AUTO_REVIEW_ENABLE, self.auto_group)
        self.auto_check.toggled.connect(self._apply_auto_review)
        auto_layout.addWidget(self.auto_check)
        row = QHBoxLayout()
        row.addWidget(QLabel(strings.SETTINGS_AUTO_REVIEW_EVERY, self.auto_group))
        self.auto_combo = QComboBox(self.auto_group)
        self.auto_combo.addItem("Diaria", "daily")
        self.auto_combo.addItem("Semanal", "weekly")
        self.auto_combo.addItem("Personalizada", "custom")
        self.auto_combo.currentIndexChanged.connect(self._apply_auto_review)
        row.addWidget(self.auto_combo)
        row.addWidget(QLabel(strings.SETTINGS_AUTO_REVIEW_CUSTOM, self.auto_group))
        self.auto_time_edit = QLineEdit("09:00", self.auto_group)
        self.auto_time_edit.setMaximumWidth(70)
        self.auto_time_edit.editingFinished.connect(self._apply_auto_review)
        row.addWidget(self.auto_time_edit)
        row.addStretch(1)
        auto_layout.addLayout(row)
        self.auto_status_label = QLabel(strings.SETTINGS_AUTO_REVIEW_OFF, self.auto_group)
        self.auto_status_label.setWordWrap(True)
        auto_layout.addWidget(self.auto_status_label)
        layout.addWidget(self.auto_group)

        self.message_label = QLabel("", page)
        self.message_label.setWordWrap(True)
        layout.addWidget(self.message_label)

        buttons = QHBoxLayout()
        buttons.addStretch(1)
        save = QPushButton(theme_icon("document-save"), strings.SETTINGS_SAVE, page)
        save.clicked.connect(self.save)
        buttons.addWidget(save)
        layout.addLayout(buttons)
        layout.addStretch(1)
        return page

    def _build_doctor(self) -> QWidget:
        page = QWidget(self)
        layout = QVBoxLayout(page)
        buttons = QHBoxLayout()
        self.doctor_button = QPushButton(theme_icon("system-run"), strings.BUTTON_RUN_DOCTOR, page)
        self.doctor_button.clicked.connect(self.run_doctor)
        buttons.addWidget(self.doctor_button)
        buttons.addStretch(1)
        layout.addLayout(buttons)

        self.doctor_status = QLabel("", page)
        layout.addWidget(self.doctor_status)

        self.doctor_table = QTableWidget(0, 3, page)
        self.doctor_table.setHorizontalHeaderLabels(("Estado", "Comprobación", "Detalle"))
        self.doctor_table.verticalHeader().setVisible(False)
        self.doctor_table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.doctor_table.setColumnWidth(0, 70)
        self.doctor_table.setColumnWidth(1, 200)
        header = self.doctor_table.horizontalHeader()
        header.setStretchLastSection(True)
        layout.addWidget(self.doctor_table, 1)
        return page

    # --------------------------------------------------- revisión automática
    def _current_every(self) -> str:
        value = str(self.auto_combo.currentData())
        return self.auto_time_edit.text().strip() or "09:00" if value == "custom" else value

    def _apply_auto_review(self, *_args: object) -> None:
        """Activa o desactiva el timer del núcleo (sin lógica en la GUI)."""
        from ytm_dl.cli.system_helpers import ytm_exec_path
        from ytm_dl.core.timers import install_timer, uninstall_timer

        try:
            if self.auto_check.isChecked():
                install_timer(ytm_exec_path(), self._current_every())
            else:
                uninstall_timer()
        except (OSError, ValueError, RuntimeError) as exc:
            self.message_label.setText(strings.SETTINGS_AUTO_REVIEW_ERROR.format(error=exc))
        self._refresh_auto_status()

    def _refresh_auto_status(self) -> None:
        from ytm_dl.core.timers import timer_status

        status = timer_status()
        if not status["installed"]:
            self.auto_status_label.setText(strings.SETTINGS_AUTO_REVIEW_OFF)
            return
        parts = [strings.SETTINGS_AUTO_REVIEW_ON]
        if status["next"]:
            parts.append(f"{strings.SETTINGS_AUTO_REVIEW_NEXT}: {status['next']}")
        if status["last"]:
            parts.append(f"{strings.SETTINGS_AUTO_REVIEW_LAST}: {status['last']}")
        self.auto_status_label.setText(" · ".join(parts))

    # ------------------------------------------------------------------ datos
    def _load(self, config: Config) -> None:
        self.music_dir_edit.setText(str(config.music_dir))
        self.template_edit.setText(config.filename_template)
        self.concurrency_spin.setValue(config.concurrency)
        self.pause_min_spin.setValue(config.pause_min_s)
        self.pause_max_spin.setValue(config.pause_max_s)
        self.format_combo.setCurrentText(config.audio_format)
        self.retries_spin.setValue(config.max_retries)
        index = self.playlist_combo.findData(config.playlist_folder)
        self.playlist_combo.setCurrentIndex(max(0, index))
        self.playlist_numbering_check.setChecked(config.playlist_numbering)
        self._update_template_preview()
        self._load_auto_review()

    def _load_auto_review(self) -> None:
        from ytm_dl.core.timers import timer_status

        status = timer_status()
        self.auto_check.blockSignals(True)
        self.auto_check.setChecked(bool(status["installed"]))
        self.auto_check.blockSignals(False)
        self._refresh_auto_status()

    def collect(self) -> Config:
        """Construye una `Config` validada con los valores del formulario."""
        return Config(
            music_dir=Path(self.music_dir_edit.text().strip() or ".").expanduser(),
            filename_template=self.template_edit.text().strip(),
            concurrency=self.concurrency_spin.value(),
            pause_min_s=self.pause_min_spin.value(),
            pause_max_s=self.pause_max_spin.value(),
            audio_format=self.format_combo.currentText(),
            max_retries=self.retries_spin.value(),
            playlist_folder=str(self.playlist_combo.currentData()),
            playlist_numbering=self.playlist_numbering_check.isChecked(),
        )

    def _update_template_preview(self) -> None:
        template = self.template_edit.text().strip()
        try:
            relative = render_relative(SAMPLE_TRACK, template) if template else None
        except (ValueError, KeyError, IndexError):
            relative = None
        rendered = str(relative) if relative is not None else ""
        if rendered in {"", "."}:
            rendered = "—"
        self.template_preview.setText(strings.SETTINGS_TEMPLATE_PREVIEW.format(path=rendered))

    def _browse_music_dir(self) -> None:
        folder = QFileDialog.getExistingDirectory(
            self, strings.SETTINGS_MUSIC_DIR, self.music_dir_edit.text()
        )
        if folder:
            self.music_dir_edit.setText(folder)

    def save(self) -> bool:
        try:
            config = self.collect()
        except ConfigError as exc:
            self.message_label.setText(str(exc))
            self.message_label.setStyleSheet("color: #c0392b;")
            return False
        target = save_config(config)
        self._config = config
        self.message_label.setText(
            strings.SETTINGS_SAVED.format(path=target) + "\n" + strings.SETTINGS_SAVED_HINT
        )
        self.message_label.setStyleSheet("")
        self.config_saved.emit(config)
        return True

    def run_doctor(self) -> None:
        if not self.doctor_button.isEnabled():  # doble clic rápido
            return
        self.doctor_button.setEnabled(False)
        self.doctor_status.setText(strings.DOCTOR_RUNNING)
        task = submit(doctor_task())
        task.signals.finished.connect(self._on_doctor)
        task.signals.failed.connect(self._on_doctor_failed)

    def _on_doctor(self, checks: list) -> None:
        self.doctor_button.setEnabled(True)
        self.doctor_table.setRowCount(0)
        failures = 0
        optional = 0
        for check in checks:
            if check.optional and not check.ok:
                symbol = "○"
                optional += 1
            else:
                symbol = "✔" if check.ok else "✘"
                failures += 0 if check.ok else 1
            row = self.doctor_table.rowCount()
            self.doctor_table.insertRow(row)
            self.doctor_table.setItem(row, 0, QTableWidgetItem(symbol))
            self.doctor_table.setItem(row, 1, QTableWidgetItem(check.name))
            detail = check.detail
            if check.hint and not check.ok and not check.optional:
                detail += f" — {check.hint.splitlines()[0]}"
            item = QTableWidgetItem(detail)
            if check.hint:
                item.setToolTip(check.hint)
            self.doctor_table.setItem(row, 2, item)
        if failures:
            self.doctor_status.setText(strings.DOCTOR_FAILURES.format(count=failures))
        else:
            self.doctor_status.setText(strings.DOCTOR_OK)
            if optional:
                self.doctor_status.setText(
                    strings.DOCTOR_OK + f" ({optional} {strings.DOCTOR_OPTIONAL})"
                )

    def _on_doctor_failed(self, message: str) -> None:
        self.doctor_button.setEnabled(True)
        self.doctor_status.setText(message)
        QMessageBox.warning(self, strings.ERROR_TITLE, message)

    def show_tab(self, index: int) -> None:
        self.tabs.setCurrentIndex(index)

    def closeEvent(self, event) -> None:
        save_geometry(self, "settings")
        event.accept()


__all__ = ["SettingsWindow"]
