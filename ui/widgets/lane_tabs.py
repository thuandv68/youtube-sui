"""Thanh chọn trình duyệt dạng nút gạt (segmented) cho tab Đăng nhập Muse: mỗi nút một luồng, có chấm trạng thái.

Chỉ là thanh nút; trang hiển thị nằm trong QStackedWidget mà `LaneTabs.stack` giữ.
"""

from __future__ import annotations

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import QButtonGroup, QFrame, QHBoxLayout, QLabel, QPushButton, QStackedWidget, QWidget

_BAR_STYLE = "QFrame#LaneTabBar { background:#0b1220; border:1px solid #233047; border-radius:10px; }"
_TAB_STYLE = (
    "QPushButton { background:transparent; border:1px solid transparent; border-radius:7px;"
    " padding:0; text-align:left; }"
    "QPushButton:hover { background:#152033; }"
    "QPushButton:checked { background:#1d2a3d; border:1px solid #3b82f6; }"
)


class _LaneTab(QPushButton):
    def __init__(self, title: str) -> None:
        super().__init__()
        self.setCheckable(True)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setMinimumHeight(30)
        self.setStyleSheet(_TAB_STYLE)
        layout = QHBoxLayout(self)
        layout.setContentsMargins(10, 0, 12, 0)
        layout.setSpacing(7)
        self.dot = QLabel("●")
        self.dot.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        layout.addWidget(self.dot)
        self.title = QLabel(title)
        self.title.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        layout.addWidget(self.title)
        self.detail = QLabel("")
        self.detail.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        layout.addWidget(self.detail)
        self.set_dot("#6f7c91")
        self.toggled.connect(lambda checked: self._restyle())
        self._restyle()

    def set_dot(self, color: str) -> None:
        self.dot.setStyleSheet(f"background:transparent; color:{color}; font-size:10px;")

    def set_detail(self, text: str) -> None:
        self.detail.setText(text)
        self.setToolTip(text)
        self.adjustSize()

    def _restyle(self) -> None:
        on = self.isChecked()
        self.title.setStyleSheet(f"background:transparent; color:{'#f7f9ff' if on else '#aab5c5'}; font-weight:700; font-size:12px;")
        self.detail.setStyleSheet(f"background:transparent; color:{'#93c5fd' if on else '#6f7c91'}; font-size:12px;")

    def sizeHint(self):  # noqa: N802
        return self.layout().sizeHint()


class LaneTabs(QFrame):
    """Thanh nút gạt + QStackedWidget; giao diện giống QTabWidget ở những chỗ cần (currentIndex, currentChanged)."""

    currentChanged = Signal(int)  # noqa: N815

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("LaneTabBar")
        self.setStyleSheet(_BAR_STYLE)
        self._layout = QHBoxLayout(self)
        self._layout.setContentsMargins(3, 3, 3, 3)
        self._layout.setSpacing(3)
        self._group = QButtonGroup(self)
        self._group.setExclusive(True)
        self._tabs: list[_LaneTab] = []
        self.stack = QStackedWidget()
        self._group.idClicked.connect(self._select)

    def add_tab(self, page: QWidget, title: str) -> int:
        index = len(self._tabs)
        tab = _LaneTab(title)
        self._tabs.append(tab)
        self._group.addButton(tab, index)
        self._layout.addWidget(tab)
        self.stack.addWidget(page)
        if index == 0:
            tab.setChecked(True)
        return index

    def set_detail(self, index: int, text: str) -> None:
        self._tabs[index].set_detail(text)

    def set_dot(self, index: int, color: str) -> None:
        self._tabs[index].set_dot(color)

    def currentIndex(self) -> int:  # noqa: N802
        return self.stack.currentIndex()

    def _select(self, index: int) -> None:
        if index != self.stack.currentIndex():
            self.stack.setCurrentIndex(index)
            self.currentChanged.emit(index)
