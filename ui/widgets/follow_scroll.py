"""Cuộn theo dõi kiểu "lật trang": chỉ cuộn khi mục đang xử lý chạm dòng cuối đang nhìn thấy,
lúc đó đưa dòng đó lên đầu khung nhìn. Các mục ở giữa khung nhìn không gây cuộn nên không nháy."""

from __future__ import annotations

from PySide6.QtCore import QCoreApplication, QEvent, QPoint
from PySide6.QtWidgets import QAbstractItemView, QScrollArea, QTableWidget, QWidget


def follow_table_row(table: QTableWidget, row: int) -> None:
    """Đưa `row` lên đầu bảng nếu nó là dòng cuối nhìn thấy (hoặc nằm dưới khung nhìn)."""
    if row < 0 or row >= table.rowCount():
        return
    index = table.model().index(row, 0)
    rect = table.visualRect(index)
    viewport_height = table.viewport().height()
    if rect.top() < 0:
        return  # Dòng ở phía trên khung nhìn (người dùng đã cuộn xuống xem): không giật lại.
    if rect.bottom() + rect.height() <= viewport_height:
        return  # Bên dưới vẫn còn chỗ cho ít nhất 1 dòng nữa.
    table.scrollTo(index, QAbstractItemView.ScrollHint.PositionAtTop)


def follow_scroll_widget(scroll: QScrollArea, widget: QWidget, spacing: int = 12, extend: bool = False) -> None:
    """Đưa hàng chứa `widget` lên đầu `scroll` nếu đó là hàng cuối nhìn thấy (hoặc nằm dưới khung nhìn).

    `extend=True`: khi bên dưới chưa đủ nội dung để đưa hàng lên đầu (card mới luôn là hàng cuối),
    nới chiều cao tối thiểu của nội dung để chừa chỗ trống cho các card sắp tạo.
    """
    content = scroll.widget()
    if content is None or not widget.isVisible() or not content.isAncestorOf(widget):
        return
    # Card vừa thêm: chốt layout và cập nhật biên thanh cuộn trước khi đo.
    QCoreApplication.sendPostedEvents(None, QEvent.Type.LayoutRequest)
    bar = scroll.verticalScrollBar()
    top = widget.mapTo(content, QPoint(0, 0)).y()
    view_top = bar.value()
    view_bottom = view_top + scroll.viewport().height()
    if top < view_top:
        return
    if top + 2 * widget.height() + spacing <= view_bottom:
        return  # Hàng kế tiếp vẫn hiện trọn trong khung nhìn.
    target = max(0, top - spacing // 2)
    if extend and target > bar.maximum():
        # Chiều cao tối thiểu đặt tay được ưu tiên hơn chiều cao layout cần: không bao giờ đặt thấp hơn,
        # nếu không các card (cao cố định) sẽ bị dồn đè lên nhau.
        content.setMinimumHeight(max(target + scroll.viewport().height(), content.minimumSizeHint().height()))
        QCoreApplication.sendPostedEvents(None, QEvent.Type.LayoutRequest)
    bar.setValue(target)
