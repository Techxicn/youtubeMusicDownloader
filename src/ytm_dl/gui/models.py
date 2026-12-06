"""Modelos de tabla de la GUI (QAbstractTableModel, sin SQL ni reglas de negocio)."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any, Final

from PySide6.QtCore import QAbstractTableModel, QModelIndex, QObject, QSortFilterProxyModel, Qt
from PySide6.QtGui import QColor, QIcon, QPixmap
from PySide6.QtWidgets import QApplication, QStyle, QStyledItemDelegate, QStyleOptionProgressBar

from ytm_dl.gui import strings
from ytm_dl.models import Track, TrackStatus

PROGRESS_ROLE: Final = int(Qt.ItemDataRole.UserRole) + 1
VIDEO_ID_ROLE: Final = int(Qt.ItemDataRole.UserRole) + 2
STATUS_ROLE: Final = int(Qt.ItemDataRole.UserRole) + 3
#: Clave tipada para ordenar (nunca texto ya formateado).
SORT_ROLE: Final = int(Qt.ItemDataRole.UserRole) + 4

COLUMN_DOWNLOADED: Final = 7
COLUMN_SIZE: Final = 5
COLUMN_PROGRESS: Final = 4

_STATUS_ICONS: Final = {
    "pending": ("view-list-details", "document-open"),
    "downloading": ("go-down", "download"),
    "done": ("dialog-ok-apply", "object-select"),
    "error": ("dialog-error", "process-stop"),
}


_STANDARD_ICONS = {
    "pending": QStyle.StandardPixmap.SP_FileDialogDetailedView,
    "downloading": QStyle.StandardPixmap.SP_ArrowDown,
    "done": QStyle.StandardPixmap.SP_DialogApplyButton,
    "error": QStyle.StandardPixmap.SP_MessageBoxCritical,
}


def status_icon(status: str) -> QIcon:
    """Icono del tema y, si no hay tema (offscreen/entornos mínimos), uno estándar."""
    names = _STATUS_ICONS.get(status, ("audio-x-generic",))
    for name in names:
        icon = QIcon.fromTheme(name)
        if not icon.isNull():
            return icon
    standard = _STANDARD_ICONS.get(status, QStyle.StandardPixmap.SP_FileIcon)
    return QApplication.style().standardIcon(standard)


def format_seconds(value: int | None) -> str:
    if not value:
        return "—"
    minutes, seconds = divmod(int(value), 60)
    return f"{minutes}:{seconds:02d}"


def format_size(value: int | None) -> str:
    if not value:
        return "—"
    if value >= 1024 * 1024:
        return f"{value / (1024 * 1024):.1f} MiB"
    return f"{value / 1024:.0f} KiB"


# --------------------------------------------------------------------------- #
# Cola
# --------------------------------------------------------------------------- #
@dataclass
class QueueRow:
    video_id: str
    artist: str = ""
    title: str = ""
    album: str = ""
    status: str = "pending"
    percent: float = 0.0
    speed: str = ""
    size: str = "—"
    size_bytes: int = 0
    source: str = ""
    error: str = ""
    file_path: str = ""
    downloaded_at: datetime | None = None
    audio_format: str = ""

    def downloaded_text(self) -> str:
        if self.downloaded_at is None:
            return ""
        return self.downloaded_at.astimezone().strftime("%Y-%m-%d %H:%M")

    def downloaded_tooltip(self) -> str:
        if self.downloaded_at is None:
            return ""
        return self.downloaded_at.astimezone().strftime("%Y-%m-%d %H:%M:%S %Z")

    def sort_key(self, column: int) -> Any:
        """Clave tipada: números como números, fechas como epoch, texto en minúsculas."""
        if column == COLUMN_DOWNLOADED:
            return None if self.downloaded_at is None else self.downloaded_at.timestamp()
        if column == COLUMN_SIZE:
            return self.size_bytes
        if column == COLUMN_PROGRESS:
            return self.percent
        if column == 0:
            return self.status
        return (
            self.artist,
            self.title,
            self.album,
            "",
            "",
            self.source,
            "",
            self.file_path,
            self.audio_format,
        )[column].lower()

    @classmethod
    def from_track(cls, track: Track, source: str = "") -> QueueRow:
        return cls(
            video_id=track.video_id,
            artist=track.artist or "",
            title=track.title,
            album=track.album or "",
            status=track.status.value,
            percent=100.0 if track.status is TrackStatus.DONE else 0.0,
            size=format_size(track.size_bytes),
            size_bytes=int(track.size_bytes or 0),
            source=source,
            error=track.error_msg or "",
            file_path=track.file_path or "",
            downloaded_at=track.downloaded_at,
            audio_format=track.audio_format or _suffix(track.file_path),
        )

    def haystack(self) -> str:
        return " ".join(
            (self.artist, self.title, self.album, self.source, self.file_path, self.audio_format)
        ).lower()


def _suffix(path: str | None) -> str:
    if not path:
        return ""
    return Path(path).suffix.lstrip(".").lower()


class QueueTableModel(QAbstractTableModel):
    """Tabla de la cola; actualizaciones por lote sin reconstruir el modelo."""

    HEADERS: Final = strings.QUEUE_HEADERS

    def __init__(self, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._rows: list[QueueRow] = []
        self._index: dict[str, int] = {}

    # ------------------------------------------------------------ Qt API
    def rowCount(self, parent: QModelIndex = QModelIndex()) -> int:
        return 0 if parent.isValid() else len(self._rows)

    def columnCount(self, parent: QModelIndex = QModelIndex()) -> int:
        return 0 if parent.isValid() else len(self.HEADERS)

    def headerData(
        self, section: int, orientation: Qt.Orientation, role: int = Qt.ItemDataRole.DisplayRole
    ) -> Any:
        if role != Qt.ItemDataRole.DisplayRole:
            return None
        if orientation == Qt.Orientation.Horizontal:
            return self.HEADERS[section]
        return section + 1

    def data(self, index: QModelIndex, role: int = Qt.ItemDataRole.DisplayRole) -> Any:
        if not index.isValid() or not 0 <= index.row() < len(self._rows):
            return None
        row = self._rows[index.row()]
        column = index.column()
        if role == Qt.ItemDataRole.DisplayRole:
            return (
                None,
                row.artist,
                row.title,
                row.album,
                None,  # la barra la pinta el delegate
                row.speed or row.size,
                row.source,
                row.downloaded_text(),
                row.file_path,
                row.audio_format,
            )[column]
        if role == Qt.ItemDataRole.DecorationRole and column == 0:
            return status_icon(row.status)
        if role == Qt.ItemDataRole.ToolTipRole:
            if column == COLUMN_DOWNLOADED:
                return row.downloaded_tooltip() or None
            if column == 8:
                return row.file_path or None
            if column == 9:
                return row.audio_format or None
            return row.error or None
        if role == SORT_ROLE:
            return row.sort_key(column)
        if role == Qt.ItemDataRole.ForegroundRole and row.status == "error":
            return QColor("#c0392b")
        if role == PROGRESS_ROLE:
            return row.percent
        if role == VIDEO_ID_ROLE:
            return row.video_id
        if role == STATUS_ROLE:
            return row.status
        return None

    # ------------------------------------------------------------ público
    def load(self, rows: list[QueueRow]) -> None:
        self.beginResetModel()
        self._rows = list(rows)
        self._index = {row.video_id: position for position, row in enumerate(self._rows)}
        self.endResetModel()

    def rows(self) -> list[QueueRow]:
        return self._rows

    def row_data(self, position: int) -> QueueRow | None:
        if 0 <= position < len(self._rows):
            return self._rows[position]
        return None

    def update_track(self, track: Track, *, source: str | None = None) -> None:
        position = self._index.get(track.video_id)
        if position is None:
            self.beginInsertRows(QModelIndex(), len(self._rows), len(self._rows))
            self._index[track.video_id] = len(self._rows)
            self._rows.append(QueueRow.from_track(track, source or ""))
            self.endInsertRows()
            return
        row = self._rows[position]
        row.artist = track.artist or ""
        row.title = track.title
        row.album = track.album or ""
        row.status = track.status.value
        row.size = format_size(track.size_bytes)
        row.size_bytes = int(track.size_bytes or 0)
        row.error = track.error_msg or ""
        row.file_path = track.file_path or ""
        row.downloaded_at = track.downloaded_at
        row.audio_format = track.audio_format or _suffix(track.file_path)
        if source is not None:
            row.source = source
        if row.status in {"done", "error"}:
            row.percent = 100.0 if row.status == "done" else 0.0
        self._touch(position)

    def set_progress(self, video_id: str, percent: float, speed: str) -> None:
        position = self._index.get(video_id)
        if position is None:
            return
        row = self._rows[position]
        row.percent = max(0.0, min(100.0, float(percent)))
        row.speed = speed
        self._touch(position, columns=(4, 5))

    def mark_done(self, track: Track) -> None:
        self.update_track(track)

    def apply_updates(self, updates: list[Track]) -> None:
        """Actualiza varias pistas emitiendo un único `dataChanged` por tramo."""
        positions: list[int] = []
        for track in updates:
            position = self._index.get(track.video_id)
            if position is None:
                self.update_track(track)
                continue
            row = self._rows[position]
            row.status = track.status.value
            row.size = format_size(track.size_bytes)
            row.size_bytes = int(track.size_bytes or 0)
            row.downloaded_at = track.downloaded_at
            row.file_path = track.file_path or ""
            row.audio_format = track.audio_format or _suffix(track.file_path)
            row.error = track.error_msg or ""
            if row.status in {"done", "error"}:
                row.percent = 100.0 if row.status == "done" else 0.0
            positions.append(position)
        for start, end in _ranges(sorted(set(positions))):
            self.dataChanged.emit(self.index(start, 0), self.index(end, self.columnCount() - 1))

    def _touch(self, position: int, *, columns: tuple[int, ...] | None = None) -> None:
        row = self.index(position, 0)
        if columns is None:
            self.dataChanged.emit(row, self.index(position, self.columnCount() - 1))
            return
        for column in columns:
            index = self.index(position, column)
            self.dataChanged.emit(index, index)


def _ranges(positions: list[int]) -> list[tuple[int, int]]:
    ranges: list[tuple[int, int]] = []
    for position in positions:
        if ranges and position == ranges[-1][1] + 1:
            ranges[-1] = (ranges[-1][0], position)
        else:
            ranges.append((position, position))
    return ranges


class QueueFilterProxy(QSortFilterProxyModel):
    """Filtro por estado + búsqueda de texto + orden tipado y estable.

    `lessThan` usa claves numéricas (bytes, porcentaje, epoch) en vez del texto
    formateado, y agrupa las pistas sin fecha de descarga al final en **ambos**
    sentidos (Qt invierte los argumentos al ordenar descendente, así que basta
    con declarar «sin fecha» mayor que cualquier fecha).
    """

    def __init__(self, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._status = "all"
        self._text = ""
        self._order = Qt.SortOrder.AscendingOrder
        self.setSortRole(SORT_ROLE)
        self.setDynamicSortFilter(True)

    def sort(self, column: int, order: Qt.SortOrder = Qt.SortOrder.AscendingOrder) -> None:
        self._order = order
        super().sort(column, order)

    def set_status_filter(self, status: str) -> None:
        self._status = status
        self._invalidate_rows()

    def set_text(self, text: str) -> None:
        self._text = text.strip().lower()
        self._invalidate_rows()

    def _invalidate_rows(self) -> None:
        self.beginFilterChange()
        self.endFilterChange(QSortFilterProxyModel.Direction.Rows)

    def lessThan(self, left: QModelIndex, right: QModelIndex) -> bool:
        model = self.sourceModel()
        if not isinstance(model, QueueTableModel):
            return super().lessThan(left, right)
        a = model.row_data(left.row())
        b = model.row_data(right.row())
        if a is None or b is None:
            return False
        column = left.column()
        key_a = a.sort_key(column)
        key_b = b.sort_key(column)
        if key_a is None or key_b is None:
            # Sin fecha de descarga: siempre al final. Qt ordena ascendente con
            # `lessThan` y luego invierte para descendente, así que en
            # descendente hay que declararlas *menores* para que acaben al final.
            if key_a is None and key_b is None:
                return (a.title.lower(), a.video_id) < (b.title.lower(), b.video_id)
            if self._order == Qt.SortOrder.DescendingOrder:
                return key_a is None
            return key_b is None
        if key_a != key_b:
            return bool(key_a < key_b)
        # Secundario estable: título y, si empatan, video_id.
        if a.title.lower() != b.title.lower():
            return a.title.lower() < b.title.lower()
        return a.video_id < b.video_id

    def filterAcceptsRow(self, row: int, parent: QModelIndex) -> bool:
        model = self.sourceModel()
        if not isinstance(model, QueueTableModel):
            return True
        data = model.row_data(row)
        if data is None:
            return False
        if self._status == "active" and data.status != "downloading":
            return False
        if self._status in {"pending", "done", "error"} and data.status != self._status:
            return False
        return not self._text or self._text in data.haystack()


# --------------------------------------------------------------------------- #
# Vista previa
# --------------------------------------------------------------------------- #
class PreviewRow:
    __slots__ = ("already_done", "cover", "selected", "track")

    def __init__(self, track: Track, *, selected: bool, already_done: bool) -> None:
        self.track = track
        self.selected = selected
        self.already_done = already_done
        self.cover: QPixmap | None = None


class PreviewTableModel(QAbstractTableModel):
    """Pistas de la vista previa, con casilla, miniatura y estado."""

    HEADERS: Final = strings.PREVIEW_HEADERS

    def __init__(self, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._rows: list[PreviewRow] = []
        self._index: dict[str, int] = {}

    def rowCount(self, parent: QModelIndex = QModelIndex()) -> int:
        return 0 if parent.isValid() else len(self._rows)

    def columnCount(self, parent: QModelIndex = QModelIndex()) -> int:
        return 0 if parent.isValid() else len(self.HEADERS)

    def headerData(
        self, section: int, orientation: Qt.Orientation, role: int = Qt.ItemDataRole.DisplayRole
    ) -> Any:
        if role == Qt.ItemDataRole.DisplayRole and orientation == Qt.Orientation.Horizontal:
            return self.HEADERS[section]
        return None

    def data(self, index: QModelIndex, role: int = Qt.ItemDataRole.DisplayRole) -> Any:
        if not index.isValid():
            return None
        row = self._rows[index.row()]
        track = row.track
        column = index.column()
        if role == Qt.ItemDataRole.CheckStateRole and column == 0:
            return Qt.CheckState.Checked if row.selected else Qt.CheckState.Unchecked
        if role == Qt.ItemDataRole.DisplayRole:
            return (
                None,
                None,
                track.artist or "",
                track.title,
                track.album or "",
                str(track.year) if track.year else "",
                format_seconds(track.duration_s),
                track.video_type or "ATV",
                strings.PREVIEW_ALREADY_DOWNLOADED if row.already_done else strings.PREVIEW_NEW,
            )[column]
        if role == Qt.ItemDataRole.DecorationRole and column == 1 and row.cover is not None:
            return row.cover
        if role == VIDEO_ID_ROLE:
            return track.video_id
        if role == Qt.ItemDataRole.ToolTipRole and column == 8 and row.already_done:
            return track.file_path or ""
        return None

    def flags(self, index: QModelIndex) -> Qt.ItemFlags:
        base = super().flags(index)
        if index.column() == 0:
            return base | Qt.ItemFlag.ItemIsUserCheckable
        return base

    def setData(self, index: QModelIndex, value: Any, role: int = Qt.ItemDataRole.EditRole) -> bool:
        if role == Qt.ItemDataRole.CheckStateRole and index.column() == 0:
            self._rows[index.row()].selected = Qt.CheckState(value) == Qt.CheckState.Checked
            self.dataChanged.emit(index, index)
            return True
        return False

    # ------------------------------------------------------------ público
    def load(self, rows: list[PreviewRow]) -> None:
        self.beginResetModel()
        self._rows = rows
        self._index = {row.track.video_id: position for position, row in enumerate(rows)}
        self.endResetModel()

    def rows(self) -> list[PreviewRow]:
        return self._rows

    def row_data(self, position: int) -> PreviewRow | None:
        if 0 <= position < len(self._rows):
            return self._rows[position]
        return None

    def selected_ids(self) -> list[str]:
        return [row.track.video_id for row in self._rows if row.selected]

    def set_all_selected(self, selected: bool) -> None:
        for position, row in enumerate(self._rows):
            row.selected = selected
            index = self.index(position, 0)
            self.dataChanged.emit(index, index)

    def set_cover(self, video_id: str, pixmap: QPixmap) -> None:
        position = self._index.get(video_id)
        if position is None:
            return
        self._rows[position].cover = pixmap
        index = self.index(position, 1)
        self.dataChanged.emit(index, index)

    def update_track(self, track: Track) -> None:
        position = self._index.get(track.video_id)
        if position is None:
            return
        self._rows[position].track = track
        self.dataChanged.emit(self.index(position, 0), self.index(position, self.columnCount() - 1))


class PreviewFilterProxy(QSortFilterProxyModel):
    def __init__(self, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._text = ""

    def set_text(self, text: str) -> None:
        self._text = text.strip().lower()
        self._invalidate_rows()

    def _invalidate_rows(self) -> None:
        self.beginFilterChange()
        self.endFilterChange(QSortFilterProxyModel.Direction.Rows)

    def filterAcceptsRow(self, row: int, parent: QModelIndex) -> bool:
        model = self.sourceModel()
        if not isinstance(model, PreviewTableModel):
            return True
        data = model.row_data(row)
        if data is None:
            return False
        if not self._text:
            return True
        track = data.track
        haystack = " ".join((track.artist or "", track.title, track.album or "")).lower()
        return self._text in haystack


# --------------------------------------------------------------------------- #
# Suscripciones y sugerencias
# --------------------------------------------------------------------------- #
class SubscriptionsTableModel(QAbstractTableModel):
    HEADERS: Final = strings.SUB_HEADERS

    def __init__(self, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._rows: list[dict[str, Any]] = []

    def rowCount(self, parent: QModelIndex = QModelIndex()) -> int:
        return 0 if parent.isValid() else len(self._rows)

    def columnCount(self, parent: QModelIndex = QModelIndex()) -> int:
        return 0 if parent.isValid() else len(self.HEADERS)

    def headerData(
        self, section: int, orientation: Qt.Orientation, role: int = Qt.ItemDataRole.DisplayRole
    ) -> Any:
        if role == Qt.ItemDataRole.DisplayRole and orientation == Qt.Orientation.Horizontal:
            return self.HEADERS[section]
        return None

    def data(self, index: QModelIndex, role: int = Qt.ItemDataRole.DisplayRole) -> Any:
        if not index.isValid():
            return None
        row = self._rows[index.row()]
        column = index.column()
        checked = row.get("last_checked_local") or row.get("last_checked_at")
        if role == Qt.ItemDataRole.DisplayRole:
            return (
                row.get("title") or row.get("url", ""),
                row.get("type", ""),
                row.get("tracks", 0),
                row.get("done", 0),
                row.get("pending", 0),
                row.get("error", 0),
                row.get("suggestions", 0),
                (checked or "nunca").replace("T", " ")[:16],
                "anomalía" if row.get("last_check_error") else "ok",
            )[column]
        if role == Qt.ItemDataRole.DecorationRole and column == 8:
            return status_icon("error") if row.get("last_check_error") else status_icon("done")
        if role == Qt.ItemDataRole.ToolTipRole:
            return row.get("last_check_error") or row.get("url")
        return None

    def load(self, rows: list[dict[str, Any]]) -> None:
        self.beginResetModel()
        self._rows = list(rows)
        self.endResetModel()

    def row_data(self, position: int) -> dict[str, Any] | None:
        if 0 <= position < len(self._rows):
            return self._rows[position]
        return None


class SuggestionsTableModel(QAbstractTableModel):
    HEADERS: Final = strings.SUG_HEADERS

    def __init__(self, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._rows: list[dict[str, Any]] = []
        self._checked: set[str] = set()

    def rowCount(self, parent: QModelIndex = QModelIndex()) -> int:
        return 0 if parent.isValid() else len(self._rows)

    def columnCount(self, parent: QModelIndex = QModelIndex()) -> int:
        return 0 if parent.isValid() else len(self.HEADERS)

    def headerData(
        self, section: int, orientation: Qt.Orientation, role: int = Qt.ItemDataRole.DisplayRole
    ) -> Any:
        if role == Qt.ItemDataRole.DisplayRole and orientation == Qt.Orientation.Horizontal:
            return self.HEADERS[section]
        return None

    def data(self, index: QModelIndex, role: int = Qt.ItemDataRole.DisplayRole) -> Any:
        if not index.isValid():
            return None
        row = self._rows[index.row()]
        column = index.column()
        video_id = str(row.get("video_id", ""))
        if role == Qt.ItemDataRole.CheckStateRole and column == 0:
            state = Qt.CheckState.Checked if video_id in self._checked else Qt.CheckState.Unchecked
            return state
        if role == Qt.ItemDataRole.DisplayRole:
            return (
                None,
                row.get("source", ""),
                row.get("artist") or "",
                row.get("title", ""),
                row.get("album") or "",
                str(row["year"]) if row.get("year") else "",
                format_seconds(row.get("duration_s")),
                "posible duplicado" if row.get("note") else "",
            )[column]
        if role == Qt.ItemDataRole.ToolTipRole:
            return row.get("note")
        return None

    def flags(self, index: QModelIndex) -> Qt.ItemFlags:
        base = super().flags(index)
        if index.column() == 0:
            return base | Qt.ItemFlag.ItemIsUserCheckable
        return base

    def setData(self, index: QModelIndex, value: Any, role: int = Qt.ItemDataRole.EditRole) -> bool:
        if role == Qt.ItemDataRole.CheckStateRole and index.column() == 0:
            row = self._rows[index.row()]
            video_id = str(row.get("video_id", ""))
            if Qt.CheckState(value) == Qt.CheckState.Checked:
                self._checked.add(video_id)
            else:
                self._checked.discard(video_id)
            self.dataChanged.emit(index, index)
            return True
        return False

    def load(self, rows: list[dict[str, Any]]) -> None:
        self.beginResetModel()
        self._rows = list(rows)
        self._checked = {str(row.get("video_id", "")) for row in self._rows}
        self.endResetModel()

    def checked_ids(self) -> list[str]:
        return sorted(video_id for video_id in self._checked if video_id)


# --------------------------------------------------------------------------- #
# Delegado de progreso
# --------------------------------------------------------------------------- #
class ProgressDelegate(QStyledItemDelegate):
    """Pinta la barra de progreso del estado de cada pista."""

    def paint(self, painter: Any, option: Any, index: QModelIndex) -> None:
        percent = index.data(PROGRESS_ROLE)
        if percent is None:
            super().paint(painter, option, index)
            return
        status = index.data(STATUS_ROLE)
        bar = QStyleOptionProgressBar()
        bar.rect = option.rect.adjusted(2, 4, -2, -4)
        bar.minimum = 0
        bar.maximum = 100
        bar.progress = int(percent)
        bar.text = "" if status == "pending" else f"{int(percent)}%"
        bar.textVisible = True
        bar.textAlignment = Qt.AlignmentFlag.AlignCenter
        QApplication.style().drawControl(QStyle.ControlElement.CE_ProgressBar, bar, painter)


__all__ = [
    "COLUMN_DOWNLOADED",
    "PROGRESS_ROLE",
    "SORT_ROLE",
    "STATUS_ROLE",
    "VIDEO_ID_ROLE",
    "PreviewFilterProxy",
    "PreviewRow",
    "PreviewTableModel",
    "ProgressDelegate",
    "QueueFilterProxy",
    "QueueRow",
    "QueueTableModel",
    "SubscriptionsTableModel",
    "SuggestionsTableModel",
    "format_seconds",
    "format_size",
    "status_icon",
]
