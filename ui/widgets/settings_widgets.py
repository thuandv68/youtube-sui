"""Widget UI tự vẽ dùng riêng cho dialog Settings (badge model, checkbox lớn, nút sidebar)."""

from __future__ import annotations

from PySide6.QtCore import QRect, QRectF, QSize, Qt
from PySide6.QtGui import QColor, QIcon, QPainter, QPen, QPixmap
from PySide6.QtWidgets import (
    QCheckBox,
    QPushButton,
    QStyle,
    QStyledItemDelegate,
    QStyleOptionViewItem,
)


MODEL_BADGE_ROLE = int(Qt.ItemDataRole.UserRole) + 1
MODEL_BADGE_NOTE_ROLE = int(Qt.ItemDataRole.UserRole) + 2


class ModelOptionDelegate(QStyledItemDelegate):
    """Vẽ badge nhỏ trong popup chọn model."""

    def paint(self, painter, option, index) -> None:  # noqa: N802
        badge_text = str(index.data(MODEL_BADGE_ROLE) or "")
        if not badge_text:
            super().paint(painter, option, index)
            return

        painter.save()
        item_option = QStyleOptionViewItem(option)
        self.initStyleOption(item_option, index)
        item_option.text = ""
        widget = item_option.widget
        style = widget.style() if widget else None
        if style:
            style.drawControl(QStyle.ControlElement.CE_ItemViewItem, item_option, painter, widget)

        selected = bool(item_option.state & QStyle.StateFlag.State_Selected)
        text_color = item_option.palette.highlightedText().color() if selected else item_option.palette.text().color()
        base_rect = item_option.rect.adjusted(8, 0, -8, 0)

        font = painter.font()
        badge_font = painter.font()
        badge_font.setPointSize(max(8, font.pointSize() - 1))
        painter.setFont(badge_font)
        badge_metrics = painter.fontMetrics()
        badge_width = badge_metrics.horizontalAdvance(badge_text) + 14
        badge_height = max(18, badge_metrics.height() + 4)
        badge_rect = item_option.rect.adjusted(8, 0, -8, 0)
        badge_rect.setLeft(max(base_rect.left() + 112, base_rect.right() - badge_width))
        badge_rect.setHeight(badge_height)
        badge_rect.moveCenter(base_rect.center())
        badge_rect.moveRight(base_rect.right())

        painter.setFont(font)
        painter.setPen(text_color)
        text_rect = base_rect.adjusted(0, 0, -badge_width - 8, 0)
        painter.drawText(
            text_rect,
            Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft,
            str(index.data(Qt.ItemDataRole.DisplayRole) or ""),
        )

        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor("#31446f") if selected else QColor("#20304a"))
        painter.drawRoundedRect(badge_rect, 6, 6)
        painter.setFont(badge_font)
        painter.setPen(QColor("#c4b5fd"))
        painter.drawText(badge_rect, Qt.AlignmentFlag.AlignCenter, badge_text)
        painter.restore()


class LargeCheckBox(QCheckBox):
    """Checkbox lớn, dễ nhìn trạng thái bật/tắt trong Settings."""

    BOX_SIZE = 22
    TEXT_GAP = 9

    def sizeHint(self) -> QSize:  # noqa: N802
        metrics = self.fontMetrics()
        width = self.BOX_SIZE + self.TEXT_GAP + metrics.horizontalAdvance(self.text()) + 12
        height = max(32, metrics.height() + 10, self.BOX_SIZE + 6)
        return QSize(width, height)

    def paintEvent(self, event) -> None:  # noqa: N802
        del event
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)

        box_top = (self.height() - self.BOX_SIZE) // 2
        box_rect = QRect(0, box_top, self.BOX_SIZE, self.BOX_SIZE)
        if self.isChecked():
            painter.setBrush(QColor("#15803d"))
            painter.setPen(QPen(QColor("#22c55e"), 1.2))
        else:
            painter.setBrush(QColor("#0f1726"))
            painter.setPen(QPen(QColor("#3b4f70"), 1.2))
        painter.drawRoundedRect(box_rect, 7, 7)

        if self.isChecked():
            painter.setPen(
                QPen(
                    QColor("#f7f9ff"),
                    2.6,
                    Qt.PenStyle.SolidLine,
                    Qt.PenCapStyle.RoundCap,
                    Qt.PenJoinStyle.RoundJoin,
                )
            )
            painter.drawLine(6, box_top + 12, 10, box_top + 16)
            painter.drawLine(10, box_top + 16, 17, box_top + 7)

        painter.setFont(self.font())
        painter.setPen(QColor("#f7f9ff") if self.isEnabled() else QColor("#7d8aa0"))
        text_rect = QRect(
            self.BOX_SIZE + self.TEXT_GAP,
            0,
            max(0, self.width() - self.BOX_SIZE - self.TEXT_GAP),
            self.height(),
        )
        painter.drawText(text_rect, Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, self.text())


class SettingsNavButton(QPushButton):
    """Button sidebar dùng QIcon tự vẽ để text do Qt render ổn định."""

    ICON_SIZE = 18
    ICON_CANVAS_WIDTH = 32

    def __init__(self, text: str, icon_kind: str, icon_color: str, parent=None) -> None:
        super().__init__(text, parent)
        self.icon_kind = icon_kind
        self.icon_color = QColor(icon_color)
        self.setCheckable(True)
        self.setMinimumHeight(42)
        self.setMinimumWidth(160)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setIcon(self._make_icon())
        self.setIconSize(QSize(self.ICON_CANVAS_WIDTH, self.ICON_SIZE))

    def paintEvent(self, event) -> None:  # noqa: N802
        super().paintEvent(event)

    def _make_icon(self) -> QIcon:
        pixmap = QPixmap(self.ICON_CANVAS_WIDTH, self.ICON_SIZE)
        pixmap.fill(Qt.GlobalColor.transparent)
        painter = QPainter(pixmap)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        self._draw_icon(painter, QRectF(0, 0, self.ICON_SIZE, self.ICON_SIZE))
        painter.end()
        return QIcon(pixmap)

    def _draw_icon(self, painter: QPainter, rect: QRectF) -> None:
        pen = QPen(self.icon_color, 1.7, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin)
        painter.setPen(pen)
        painter.setBrush(Qt.BrushStyle.NoBrush)

        if self.icon_kind == "envato":
            painter.drawEllipse(rect.adjusted(1.5, 1.5, -1.5, -1.5))
            painter.drawLine(rect.center().x(), rect.top() + 2, rect.center().x(), rect.bottom() - 2)
            painter.drawArc(rect.adjusted(4, 1.5, -4, -1.5), 90 * 16, 180 * 16)
            painter.drawArc(rect.adjusted(4, 1.5, -4, -1.5), -90 * 16, 180 * 16)
            painter.drawLine(rect.left() + 2, rect.center().y(), rect.right() - 2, rect.center().y())
        elif self.icon_kind == "proxy":
            for top in (rect.top() + 2, rect.top() + 10):
                box = QRectF(rect.left() + 2, top, rect.width() - 4, 5)
                painter.drawRoundedRect(box, 1.5, 1.5)
                painter.drawPoint(int(box.left() + 3), int(box.center().y()))
                painter.drawLine(box.left() + 7, box.center().y(), box.right() - 3, box.center().y())
        elif self.icon_kind == "ai":
            painter.drawRoundedRect(rect.adjusted(3, 3, -3, -3), 3, 3)
            for x in (rect.left() + 1, rect.right() - 1):
                painter.drawLine(x, rect.top() + 6, x, rect.top() + 8)
                painter.drawLine(x, rect.bottom() - 8, x, rect.bottom() - 6)
            for y in (rect.top() + 1, rect.bottom() - 1):
                painter.drawLine(rect.left() + 6, y, rect.left() + 8, y)
                painter.drawLine(rect.right() - 8, y, rect.right() - 6, y)
            font = painter.font()
            font.setPointSize(6)
            font.setBold(True)
            painter.setFont(font)
            painter.drawText(rect, Qt.AlignmentFlag.AlignCenter, "AI")
        elif self.icon_kind == "download":
            painter.drawLine(rect.center().x(), rect.top() + 2, rect.center().x(), rect.bottom() - 6)
            painter.drawLine(rect.center().x(), rect.bottom() - 6, rect.left() + 5, rect.center().y() + 2)
            painter.drawLine(rect.center().x(), rect.bottom() - 6, rect.right() - 5, rect.center().y() + 2)
            painter.drawLine(rect.left() + 4, rect.bottom() - 2, rect.right() - 4, rect.bottom() - 2)
