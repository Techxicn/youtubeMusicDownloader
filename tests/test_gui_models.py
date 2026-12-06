"""Modelos de la GUI: filtros, selección y actualizaciones por lote (offscreen)."""

from __future__ import annotations

import os
import time

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest

pytest.importorskip("PySide6")

from PySide6.QtCore import Qt
from PySide6.QtGui import QPixmap

from ytm_dl.gui.models import (
    PROGRESS_ROLE,
    PreviewRow,
    PreviewTableModel,
    QueueFilterProxy,
    QueueRow,
    QueueTableModel,
    SuggestionsTableModel,
)
from ytm_dl.models import Track, TrackStatus

pytestmark = pytest.mark.gui


def queue_row(index: int, *, status: str = "done", artist: str = "Artista") -> QueueRow:
    return QueueRow(
        video_id=f"vid{index:08d}",
        artist=f"{artist} {index}",
        title=f"Canción {index}",
        album="Álbum",
        status=status,
        percent=100.0 if status == "done" else 0.0,
        size="3.5 MiB",
        source="Lista",
    )


class TestQueueTableModel:
    def test_two_thousand_rows_load_and_filter(self, qtbot) -> None:
        model = QueueTableModel()
        proxy = QueueFilterProxy()
        proxy.setSourceModel(model)

        started = time.perf_counter()
        model.load(
            [queue_row(index, status="done" if index % 2 else "pending") for index in range(2000)]
        )
        elapsed = time.perf_counter() - started

        assert model.rowCount() == 2000
        assert proxy.rowCount() == 2000
        assert elapsed < 1.0

        proxy.set_status_filter("pending")
        assert proxy.rowCount() == 1000
        proxy.set_text("Canción 10")
        assert 0 < proxy.rowCount() <= 60  # 10, 100-109, 1000-1099…
        proxy.set_status_filter("all")
        proxy.set_text("fuente inexistente")
        assert proxy.rowCount() == 0

    def test_two_thousand_row_batch_update_is_fast(self, qtbot) -> None:
        model = QueueTableModel()
        model.load([queue_row(index) for index in range(2000)])
        tracks = [
            Track(video_id=f"vid{index:08d}", title=f"Canción {index}", status=TrackStatus.PENDING)
            for index in range(2000)
        ]

        started = time.perf_counter()
        model.apply_updates(tracks)
        elapsed = time.perf_counter() - started

        assert elapsed < 0.5
        assert model.row_data(0).status == "pending"

    def test_progress_updates_emit_data_changed(self, qtbot) -> None:
        model = QueueTableModel()
        model.load([queue_row(1, status="downloading")])
        received: list[object] = []
        model.dataChanged.connect(
            lambda first, last, roles: received.append((first.row(), last.row()))
        )

        model.set_progress("vid00000001", 42.0, "1.2 MiB/s")

        assert received
        assert model.row_data(0).percent == 42.0
        assert (
            model.data(  # type: ignore[union-attr]
                model.index(0, 4), PROGRESS_ROLE
            )
            == 42.0
        )

    def test_batch_update_is_grouped(self, qtbot) -> None:
        model = QueueTableModel()
        model.load([queue_row(index, status="pending") for index in range(50)])
        batches: list[tuple[int, int]] = []
        model.dataChanged.connect(
            lambda first, last, roles: batches.append((first.row(), last.row()))
        )

        tracks = [
            Track(video_id="vid00000001", title="Uno", status=TrackStatus.DONE, size_bytes=1024),
            Track(video_id="vid00000002", title="Dos", status=TrackStatus.ERROR),
        ]
        model.apply_updates(tracks)

        assert len(batches) == 1  # contiguas → un solo dataChanged
        assert model.row_data(1).status == "done"
        assert model.row_data(2).status == "error"


def preview_track(index: int, **kwargs) -> Track:
    data = {
        "video_id": f"trk{index:08d}",
        "title": f"Tema {index}",
        "artist": "Radiohead",
        "album": "OK Computer",
        "year": 1997,
        "duration_s": 250,
        "video_type": "ATV",
    }
    data.update(kwargs)
    return Track(**data)


class TestPreviewTableModel:
    def test_checks_and_selection(self, qtbot) -> None:
        model = PreviewTableModel()
        model.load(
            [
                PreviewRow(preview_track(1), selected=True, already_done=False),
                PreviewRow(preview_track(2), selected=True, already_done=True),
                PreviewRow(preview_track(3), selected=False, already_done=False),
            ]
        )

        assert model.selected_ids() == ["trk00000001", "trk00000002"]

        index = model.index(0, 0)
        model.setData(index, Qt.CheckState.Unchecked.value, Qt.ItemDataRole.CheckStateRole)
        assert model.selected_ids() == ["trk00000002"]

        model.set_all_selected(False)
        assert model.selected_ids() == []
        model.set_all_selected(True)
        assert len(model.selected_ids()) == 3

    def test_cover_and_enrichment_update(self, qtbot) -> None:
        model = PreviewTableModel()
        model.load([PreviewRow(preview_track(1), selected=True, already_done=False)])
        pixmap = QPixmap(10, 10)
        pixmap.fill(Qt.GlobalColor.red)

        model.set_cover("trk00000001", pixmap)
        assert model.row_data(0).cover is not None

        updated = preview_track(1, year=1998)
        model.update_track(updated)
        assert model.data(model.index(0, 5), Qt.ItemDataRole.DisplayRole) == "1998"


class TestSuggestionsModel:
    def test_checkboxes_and_notes(self, qtbot) -> None:
        model = SuggestionsTableModel()
        model.load(
            [
                {"video_id": "aaa", "title": "Uno", "artist": "A", "note": None},
                {"video_id": "bbb", "title": "Dos", "artist": "B", "note": "posible duplicado"},
            ]
        )

        assert model.checked_ids() == ["aaa", "bbb"]
        model.setData(
            model.index(0, 0), Qt.CheckState.Unchecked.value, Qt.ItemDataRole.CheckStateRole
        )
        assert model.checked_ids() == ["bbb"]
        assert model.data(model.index(1, 7), Qt.ItemDataRole.DisplayRole) == "posible duplicado"


class TestSorting:
    def build(self, qapp, rows):
        model = QueueTableModel()
        model.load(rows)
        proxy = QueueFilterProxy()
        proxy.setSourceModel(model)
        return model, proxy

    def test_size_and_downloaded_sort_numerically(self, qapp) -> None:
        from datetime import UTC, datetime

        big = QueueRow(video_id="big00000001", title="B", size_bytes=6_800_000, size="6.5 MiB")
        small = QueueRow(video_id="sml00000001", title="A", size_bytes=5_900_000, size="5.6 MiB")
        model, proxy = self.build(qapp, [big, small])
        proxy.sort(5, Qt.SortOrder.AscendingOrder)
        assert [proxy.index(r, 2).data() for r in range(2)] == ["A", "B"]
        proxy.sort(5, Qt.SortOrder.DescendingOrder)
        assert [proxy.index(r, 2).data() for r in range(2)] == ["B", "A"]

        old = QueueRow(
            video_id="old00000001",
            title="Vieja",
            downloaded_at=datetime(2026, 1, 1, tzinfo=UTC),
        )
        new = QueueRow(
            video_id="new00000001",
            title="Nueva",
            downloaded_at=datetime(2026, 12, 1, tzinfo=UTC),
        )
        model.load([old, new, QueueRow(video_id="no000000001", title="Sin fecha")])
        proxy.sort(7, Qt.SortOrder.DescendingOrder)
        assert [proxy.index(r, 2).data() for r in range(3)] == ["Nueva", "Vieja", "Sin fecha"]
        proxy.sort(7, Qt.SortOrder.AscendingOrder)
        assert [proxy.index(r, 2).data() for r in range(3)] == ["Vieja", "Nueva", "Sin fecha"]

    def test_two_thousand_rows_sort_quickly(self, qapp) -> None:
        from datetime import UTC, datetime, timedelta

        base = datetime(2025, 1, 1, tzinfo=UTC)
        rows = [
            QueueRow(
                video_id=f"vid{index:08d}",
                title=f"Tema {index:04d}",
                size_bytes=(index * 7919) % 9_000_000,
                downloaded_at=base + timedelta(hours=index) if index % 3 else None,
            )
            for index in range(2000)
        ]
        _model, proxy = self.build(qapp, rows)
        started = time.perf_counter()
        proxy.sort(7, Qt.SortOrder.DescendingOrder)
        assert proxy.rowCount() == 2000
        elapsed = time.perf_counter() - started
        assert elapsed < 1.0
