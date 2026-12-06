"""Flujos de la GUI: vista previa → cola, instancia única, cierre y ajustes (offscreen)."""

from __future__ import annotations

import os
import threading
from pathlib import Path
from typing import Any, ClassVar

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest

pytest.importorskip("PySide6")

from PySide6.QtCore import Qt, QThread, Signal
from PySide6.QtWidgets import QMessageBox

from ytm_dl.cli.doctor import CheckResult
from ytm_dl.config import Config, config_path, db_path, load_config, state_dir
from ytm_dl.core.locks import single_instance
from ytm_dl.core.queue import QueueSummary
from ytm_dl.core.resolver import ResolveResult
from ytm_dl.core.urls import parse_url
from ytm_dl.db import connect, initialize_database
from ytm_dl.db.repositories import TrackRepository
from ytm_dl.gui import main_window as main_window_module
from ytm_dl.gui import preview_window as preview_module
from ytm_dl.gui import settings_window as settings_module
from ytm_dl.gui.main_window import MainWindow
from ytm_dl.gui.preview_window import PreviewWindow
from ytm_dl.gui.settings_window import SettingsWindow
from ytm_dl.models import Track, TrackStatus, utcnow

pytestmark = pytest.mark.gui

URL = "https://music.youtube.com/playlist?list=PLgui1234567890"


def sample_result() -> ResolveResult:
    tracks = [
        Track(video_id="aaa11111111", title="Uno", artist="Artista", album="Álbum", duration_s=180),
        Track(video_id="bbb22222222", title="Dos", artist="Artista", album="Álbum", duration_s=181),
        Track(
            video_id="ccc33333333", title="Tres", artist="Artista", album="Álbum", duration_s=182
        ),
    ]
    return ResolveResult(
        source_url=URL, source_type=parse_url(URL).type, title="Lista", tracks=tracks
    )


@pytest.fixture
def gui_db(sandbox: Path):
    initialize_database(db_path())[0].close()
    return load_config().config


class TestPreviewFlow:
    def test_paste_select_and_enqueue(self, qtbot, gui_db: Config, monkeypatch) -> None:
        parsed = parse_url(URL)
        result = sample_result()

        monkeypatch.setattr(
            preview_module,
            "resolve_listing",
            lambda url: lambda progress, cancel: (parsed, result),
        )

        def fake_enrich(tracks):
            def run(progress, cancel):
                for index in range(1, len(tracks) + 1):
                    progress(index, len(tracks))
                return tracks

            return run

        monkeypatch.setattr(preview_module, "enrich_listing", fake_enrich)
        monkeypatch.setattr(
            preview_module, "fetch_cover", lambda url: lambda progress, cancel: None
        )

        window = PreviewWindow(URL, gui_db)
        qtbot.addWidget(window)
        window.show()

        qtbot.waitUntil(lambda: window.enqueue_button.isEnabled(), timeout=5000)
        assert window.model.rowCount() == 3
        # desmarcar la segunda
        from PySide6.QtCore import Qt

        window.model.setData(
            window.model.index(1, 0),
            Qt.CheckState.Unchecked.value,
            Qt.ItemDataRole.CheckStateRole,
        )

        with qtbot.waitSignal(window.enqueued, timeout=5000) as blocker:
            window.enqueue_button.click()

        summary = blocker.args[0]
        assert summary.queued == 2
        conn = initialize_database(db_path())[0]
        try:
            repo = TrackRepository(conn)
            assert repo.pending_count() == 2
            assert repo.get("bbb22222222") is None  # desmarcada: no se guarda
        finally:
            conn.close()


class FakeQueueWorker(QThread):
    summary_ready = Signal(object)
    failed = Signal(str)
    started_running = Signal()

    instances: ClassVar[list[FakeQueueWorker]] = []

    def __init__(
        self,
        config: Config,
        *,
        observer: Any,
        controller: Any,
        source_id: int | None = None,
        video_ids: tuple[str, ...] | None = None,
    ) -> None:
        super().__init__()
        self.controller = controller
        self._alive = True
        self.finish_event = threading.Event()
        FakeQueueWorker.instances.append(self)

    def run(self) -> None:  # pragma: no cover - se controla desde la prueba
        self.started_running.emit()
        self.finish_event.wait(5.0)
        self.summary_ready.emit(QueueSummary(done=1, elapsed_s=1.0, bytes_written=1024))

    def isRunning(self) -> bool:
        return self._alive and super().isRunning()

    def stop_marker(self) -> None:
        self._alive = False


class TestMainWindow:
    def test_start_and_finish_queue(self, qtbot, gui_db: Config, monkeypatch) -> None:
        FakeQueueWorker.instances.clear()
        monkeypatch.setattr(main_window_module, "QueueWorker", FakeQueueWorker)
        window = MainWindow(gui_db)
        qtbot.addWidget(window)
        window.show()

        window.start_queue()
        FakeQueueWorker.instances[-1].finish_event.set()

        assert not window.button_start.isEnabled()
        assert window.button_stop.isEnabled()
        worker = FakeQueueWorker.instances[-1]
        qtbot.waitUntil(lambda: window.summary_box.isVisible(), timeout=5000)
        assert "descargadas: 1" in window.summary_label.text()
        qtbot.waitUntil(lambda: window.button_start.isEnabled(), timeout=5000)
        assert worker.controller is not None
        window.close()

    def test_pause_resume_and_stop(self, qtbot, gui_db: Config, monkeypatch) -> None:
        FakeQueueWorker.instances.clear()
        monkeypatch.setattr(main_window_module, "QueueWorker", FakeQueueWorker)
        window = MainWindow(gui_db)
        qtbot.addWidget(window)
        window.start_queue()
        worker = FakeQueueWorker.instances[-1]
        controller = worker.controller

        window.toggle_pause()
        assert controller.paused
        window.toggle_pause()
        assert not controller.paused
        window.stop_queue()
        assert controller.stop_requested
        worker = FakeQueueWorker.instances[-1]
        worker.finish_event.set()
        qtbot.waitUntil(lambda: window._worker is None, timeout=5000)
        window.close()

    def test_another_instance_disables_start(self, qtbot, gui_db: Config, monkeypatch) -> None:
        warnings: list[str] = []
        monkeypatch.setattr(
            QMessageBox,
            "warning",
            lambda *args, **kwargs: warnings.append(str(args[2]) if len(args) > 2 else ""),
        )
        FakeQueueWorker.instances.clear()
        monkeypatch.setattr(main_window_module, "QueueWorker", FakeQueueWorker)
        window = MainWindow(gui_db)
        qtbot.addWidget(window)

        with single_instance(state_dir()):
            window.start_queue()

        assert warnings and "otra instancia" in warnings[0].lower()
        assert not FakeQueueWorker.instances
        window.close()

    def test_close_with_active_queue_stops_it(self, qtbot, gui_db: Config, monkeypatch) -> None:
        FakeQueueWorker.instances.clear()
        monkeypatch.setattr(main_window_module, "QueueWorker", FakeQueueWorker)
        monkeypatch.setattr(
            QMessageBox, "question", lambda *args, **kwargs: QMessageBox.StandardButton.Yes
        )
        window = MainWindow(gui_db)
        qtbot.addWidget(window)
        window.start_queue()
        worker = FakeQueueWorker.instances[-1]
        controller = worker.controller
        worker._alive = True
        monkeypatch.setattr(worker, "isRunning", lambda: True)
        window.close()

        assert controller.stop_requested
        assert window._worker is None


class TestSettingsWindow:
    def test_validation_and_save(self, qtbot, sandbox: Path) -> None:
        window = SettingsWindow()
        qtbot.addWidget(window)

        window.template_edit.setText("{artist}/{title}")
        assert window.save() is True
        saved = config_path()
        assert saved.exists()
        assert "{artist}/{title}" in saved.read_text(encoding="utf-8")

        window.template_edit.setText("{artist}")  # falta {title}
        assert window.save() is False
        assert "title" in window.message_label.text()

        window.concurrency_spin.setValue(3)
        window.template_edit.setText("{artist}/{title}")
        assert window.save() is True
        assert load_config().config.concurrency == 3

    def test_template_preview_uses_a_sample_track(self, qtbot) -> None:
        window = SettingsWindow()
        qtbot.addWidget(window)
        window.template_edit.setText("{artist}/{album} ({year})/{track:02d} - {title}")
        assert "Radiohead" in window.template_preview.text()
        window.template_edit.setText("{desconocido}")
        assert window.template_preview.text().endswith("—")

    def test_doctor_tab_runs_checks(self, qtbot, sandbox: Path, monkeypatch) -> None:
        checks = [
            CheckResult("Python", True, "3.14"),
            CheckResult("ffmpeg", False, "no está", "sudo dnf install ffmpeg"),
            CheckResult("PySide6 (GUI)", False, "no instalado (opcional)", optional=True),
        ]
        monkeypatch.setattr(settings_module, "doctor_task", lambda: lambda progress, cancel: checks)
        window = SettingsWindow()
        qtbot.addWidget(window)

        window.show_tab(1)
        window.doctor_button.click()

        qtbot.waitUntil(lambda: window.doctor_table.rowCount() == 3, timeout=5000)
        symbols = [window.doctor_table.item(row, 0).text() for row in range(3)]
        assert symbols == ["✔", "✘", "○"]
        assert "1 verificación" in window.doctor_status.text()


class TestConfigReload:
    def test_saving_settings_reloads_the_effective_config(self, qtbot, gui_db: Config) -> None:
        window = MainWindow(gui_db)
        qtbot.addWidget(window)
        window.show()

        window.open_settings()
        nueva = gui_db.__class__(music_dir=gui_db.music_dir / "Otra", audio_format="m4a")
        window._settings_window.config_saved.emit(nueva)

        assert window.config is nueva
        assert window.config.audio_format == "m4a"


class TestColumnsPersistence:
    def test_downloaded_is_visible_and_extra_columns_hidden(self, qtbot, gui_db: Config) -> None:
        window = MainWindow(gui_db)
        qtbot.addWidget(window)
        window.show()

        headers = [window.model.headerData(c, Qt.Orientation.Horizontal) for c in range(10)]
        assert headers[7] == "Descargada"
        assert window.table.isColumnHidden(8) is True  # Carpeta
        assert window.table.isColumnHidden(9) is True  # Formato
        assert window.table.isColumnHidden(7) is False

    def test_visible_columns_and_sort_survive_a_restart(self, qtbot, gui_db: Config) -> None:
        window = MainWindow(gui_db)
        qtbot.addWidget(window)
        window.show()
        window.table.setColumnHidden(1, True)  # oculta Artista
        window.table.sortByColumn(5, Qt.SortOrder.DescendingOrder)
        window._save_header_state()
        window.close()

        second = MainWindow(gui_db)
        qtbot.addWidget(second)
        second.show()
        assert second.table.isColumnHidden(1) is True
        header = second.table.horizontalHeader()
        assert header.sortIndicatorSection() == 5
        assert header.sortIndicatorOrder() == Qt.SortOrder.DescendingOrder


class TestPreviewAllDone:
    def test_all_tracks_done_skips_enrichment_and_says_so(
        self, qtbot, gui_db: Config, monkeypatch
    ) -> None:
        from ytm_dl.gui import strings

        parsed = parse_url(URL)
        result = sample_result()
        monkeypatch.setattr(
            preview_module,
            "resolve_listing",
            lambda url: lambda progress, cancel: (parsed, result),
        )
        conn = connect(db_path())
        try:
            for track in result.tracks:
                TrackRepository(conn).insert(
                    Track(
                        video_id=track.video_id,
                        title=track.title,
                        status=TrackStatus.DONE,
                        file_path=str(gui_db.music_dir / f"{track.video_id}.opus"),
                    )
                )
        finally:
            conn.close()

        window = PreviewWindow(URL, gui_db)
        qtbot.addWidget(window)
        window.show()
        window._on_listing((parsed, result))

        assert window._enriched is True
        assert window._enrich_task is None
        assert window.status_label.text() == strings.PREVIEW_ALL_DONE
        assert window.enqueue_button.isEnabled() is True


class TestNewsIndicator:
    def test_suggestions_show_a_discreet_counter(self, qtbot, gui_db: Config) -> None:
        from ytm_dl.db.repositories import SourceRepository, SuggestionRepository
        from ytm_dl.models import Source, SourceType, Track

        conn = connect(db_path())
        try:
            source = SourceRepository(conn).insert(
                Source(
                    url="https://music.youtube.com/playlist?list=PLnews",
                    type=SourceType.PLAYLIST,
                    title="Novedades",
                    subscribed=True,
                )
            )
            TrackRepository(conn).insert(
                Track(
                    video_id="nnn11111111", title="Nueva", status=TrackStatus.PENDING, wanted=False
                )
            )
            SuggestionRepository(conn).add(int(source.id), "nnn11111111", when=utcnow())
        finally:
            conn.close()

        window = MainWindow(gui_db)
        qtbot.addWidget(window)
        window.show()
        window._update_news()

        assert window.news_button.isVisible()
        assert "1 novedad" in window.news_button.text()
