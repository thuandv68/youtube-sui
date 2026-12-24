"""Cột tài khoản Muse ở tab Đăng nhập Muse (bên trái trình duyệt): thêm bằng cookie, tick để xoay vòng,
kéo thả đổi thứ tự ưu tiên, xem hạn mức.

Mỗi tài khoản là một dòng hai tầng do `_AccountDelegate` vẽ: ô tick · chấm trạng thái · tên, dưới là trạng thái gọn;
chi tiết (video hôm nay, hạn cookie, hạn mức) ở tooltip. Lệnh của từng tài khoản ở menu ⋯ / chuột phải.
"""

from __future__ import annotations

import re
import time
from typing import Callable

from PySide6.QtCore import QPoint, QRect, QRectF, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QFont, QFontMetrics, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import (
    QAbstractItemView,
    QCheckBox,
    QHBoxLayout,
    QInputDialog,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QMenu,
    QMessageBox,
    QStyle,
    QStyledItemDelegate,
    QStyleOptionViewItem,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from features.generation.application.muse_accounts import SESSION_COOKIE, MuseAccountManager, format_day
from features.generation.ui.video_page import _icon
from providers.muse.account_store import (
    STATUS_ALL_OUT,
    STATUS_INVALID,
    STATUS_READY,
    STATUS_WEEKLY_OUT,
    MuseAccount,
    tokens_left_label,
)
from features.generation.ui.muse_account_dialog import ask_muse_accounts
from ui.widgets.cookie_dialog import ask_account_cookies

ID_ROLE = Qt.ItemDataRole.UserRole
ROW_ROLE = Qt.ItemDataRole.UserRole + 1

_ACTIVE_COLOR = "#60a5fa"
_STATUS_COLOR = {STATUS_WEEKLY_OUT: "#facc15", STATUS_ALL_OUT: "#f97316", STATUS_INVALID: "#f87171"}
_READY_COLOR = "#4ade80"
# Tài khoản bỏ chọn xoay vòng: cả dòng mờ đi.
_OFF_COLOR = "#4b5668"
_TEXT_COLOR = "#d6deee"
_MUTED_COLOR = "#6f7c91"
_COOKIE_WARN_SECONDS = 7 * 24 * 3600

_ROW_HEIGHT = 46
_PAD = 10
_CHECK = 14
_DOT = 8
_MENU_W = 26
_MENU_H = 26


class _AccountDelegate(QStyledItemDelegate):
    """Vẽ một dòng tài khoản; bấm ô tick / ⋯ gọi lại panel (không chọn dòng, không kéo)."""

    def __init__(self, panel: "MuseAccountsPanel") -> None:
        super().__init__(panel)
        self.panel = panel
        self.menu_icon = _icon("dots-vertical.svg")

    def sizeHint(self, option: QStyleOptionViewItem, index) -> QSize:  # noqa: N802
        return QSize(option.rect.width(), _ROW_HEIGHT)

    @staticmethod
    def _check_rect(rect: QRect) -> QRect:
        return QRect(rect.left() + _PAD, rect.top() + (rect.height() - _CHECK) // 2, _CHECK, _CHECK)

    @staticmethod
    def _menu_rect(rect: QRect) -> QRect:
        return QRect(rect.right() - _MENU_W - 8, rect.top() + (rect.height() - _MENU_H) // 2, _MENU_W, _MENU_H)

    def paint(self, painter: QPainter, option: QStyleOptionViewItem, index) -> None:
        row = index.data(ROW_ROLE) or {}
        rect = option.rect
        hover = bool(option.state & QStyle.StateFlag.State_MouseOver)
        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        if option.state & QStyle.StateFlag.State_Selected:
            painter.fillRect(rect, QColor("#16233a"))
        elif hover:
            painter.fillRect(rect, QColor("#121d30"))
        if row.get("active"):
            painter.fillRect(QRect(rect.left(), rect.top(), 3, rect.height()), QColor(_ACTIVE_COLOR))
        painter.setPen(QColor("#172338"))
        painter.drawLine(rect.bottomLeft(), rect.bottomRight())

        enabled = row.get("enabled", True)
        x = rect.left() + _PAD + 2
        if self.panel.ROTATION_PICK:
            box = self._check_rect(rect)
            if enabled:
                painter.setPen(Qt.PenStyle.NoPen)
                painter.setBrush(QColor("#3b82f6"))
                painter.drawRoundedRect(box, 3, 3)
                path = QPainterPath()
                path.moveTo(box.left() + 3.5, box.top() + 7.5)
                path.lineTo(box.left() + 6, box.top() + 10)
                path.lineTo(box.left() + 10.5, box.top() + 4.5)
                painter.setPen(QPen(QColor("#f7f9ff"), 1.8, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
                painter.setBrush(Qt.BrushStyle.NoBrush)
                painter.drawPath(path)
            else:
                painter.setPen(QPen(QColor("#4b5668"), 1.2))
                painter.setBrush(Qt.BrushStyle.NoBrush)
                painter.drawRoundedRect(box.adjusted(0, 0, -1, -1), 3, 3)
            x = box.right() + 11

        status_color = QColor(row.get("color") or _MUTED_COLOR) if enabled else QColor(_OFF_COLOR)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(status_color)
        painter.drawEllipse(QRect(x, rect.top() + 12, _DOT, _DOT))
        x += _DOT + 8

        right = self._menu_rect(rect).left() - 2
        if row.get("cookie_warn"):
            warn_rect = QRect(right - 14, rect.top(), 14, rect.height())
            warn_font = QFont(option.font)
            warn_font.setBold(True)
            painter.setFont(warn_font)
            painter.setPen(QColor("#facc15"))
            painter.drawText(warn_rect, Qt.AlignmentFlag.AlignCenter, "!")
            right = warn_rect.left() - 2
        width = max(10, right - x)

        name_font = QFont(option.font)
        name_font.setBold(bool(row.get("active")))
        painter.setFont(name_font)
        painter.setPen(QColor(_TEXT_COLOR if enabled else _OFF_COLOR))
        name = QFontMetrics(name_font).elidedText(row.get("name", ""), Qt.TextElideMode.ElideMiddle, width)
        painter.drawText(QRect(x, rect.top() + 5, width, 20), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, name)

        small = QFont(option.font)
        if option.font.pointSizeF() > 0:
            small.setPointSizeF(max(7.0, option.font.pointSizeF() - 1.5))
        painter.setFont(small)
        painter.setPen(status_color)
        status = QFontMetrics(small).elidedText(row.get("status", ""), Qt.TextElideMode.ElideRight, width)
        painter.drawText(QRect(x, rect.top() + 24, width, 17), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, status)

        # Nút menu ⋮: chìm khi không rê; rê vào dòng thì rõ hơn; rê đúng nút thì có nền (con trỏ bàn tay).
        menu = self._menu_rect(rect)
        on_button = menu.contains(self.panel.list.hover_pos)
        if on_button:
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor("#26364e"))
            painter.drawRoundedRect(QRectF(menu), 6, 6)
        painter.setOpacity(1.0 if on_button else (0.75 if hover else 0.4))
        self.menu_icon.paint(painter, menu.adjusted(4, 2, -4, -2))
        painter.setOpacity(1.0)
        painter.restore()

    def hit(self, rect: QRect, pos: QPoint) -> str:
        """Phần bấm được dưới chuột trong một dòng: "check", "menu" hoặc ""."""
        if self._menu_rect(rect).adjusted(-4, -6, 4, 6).contains(pos):
            return "menu"
        if self.panel.ROTATION_PICK and self._check_rect(rect).adjusted(-8, -10, 8, 10).contains(pos):
            return "check"
        return ""


class _AccountList(QListWidget):
    """Kéo thả chỉ đổi thứ tự. Nhấn chuột trái vào ô tick / nút ⋮ phát `part_clicked` ngay (không chọn dòng, không kéo)."""

    reordered = Signal(list)
    # account_id, "check" | "menu", điểm neo menu (toạ độ màn hình)
    part_clicked = Signal(str, str, QPoint)

    def __init__(self) -> None:
        super().__init__()
        self.setMouseTracking(True)
        self.viewport().setMouseTracking(True)
        # Vị trí chuột trong viewport để delegate tô nút ⋮ / ô tick đang rê.
        self.hover_pos = QPoint(-1, -1)
        self.hit: Callable[[QRect, QPoint], str] = lambda rect, pos: ""

    def _part_at(self, pos: QPoint) -> tuple[QListWidgetItem | None, str]:
        item = self.itemAt(pos)
        return (item, self.hit(self.visualItemRect(item), pos)) if item is not None else (None, "")

    def mousePressEvent(self, event) -> None:  # noqa: N802
        if event.button() == Qt.MouseButton.LeftButton:
            pos = event.position().toPoint()
            item, part = self._part_at(pos)
            if part:
                rect = self.visualItemRect(item)
                # Góc dưới-phải nút ⋮ (nút cao _MENU_H, giữa dòng, cách mép phải 8px).
                anchor = self.viewport().mapToGlobal(QPoint(rect.right() - 8, rect.center().y() + _MENU_H // 2 + 2))
                event.accept()
                self.part_clicked.emit(item.data(ID_ROLE), part, anchor)
                return
        super().mousePressEvent(event)

    def mouseDoubleClickEvent(self, event) -> None:  # noqa: N802
        # Nhấp đúp vào ô tick / nút ⋮ không tính là "dùng tài khoản".
        if self._part_at(event.position().toPoint())[1]:
            event.accept()
            return
        super().mouseDoubleClickEvent(event)

    def mouseMoveEvent(self, event) -> None:  # noqa: N802
        self.hover_pos = event.position().toPoint()
        hot = bool(self._part_at(self.hover_pos)[1])
        self.viewport().setCursor(Qt.CursorShape.PointingHandCursor if hot else Qt.CursorShape.ArrowCursor)
        self.viewport().update()
        super().mouseMoveEvent(event)

    def leaveEvent(self, event) -> None:  # noqa: N802
        self.hover_pos = QPoint(-1, -1)
        self.viewport().update()
        super().leaveEvent(event)

    def dropEvent(self, event) -> None:  # noqa: N802
        super().dropEvent(event)
        self.reordered.emit([self.item(i).data(ID_ROLE) for i in range(self.count())])


class MuseAccountsPanel(QWidget):
    """Chỉ hiển thị và gửi lệnh cho MuseAccountManager; `is_generating` chặn đổi tài khoản khi đang tạo video.

    Lớp con (tài khoản Meta AI) đổi các thuộc tính lớp và `_status`/`_tooltip`/`_summary`.
    """

    PROVIDER = "Muse"
    COOKIE_DOMAIN = ".muse.ai"
    SESSION_COOKIE: str | tuple[str, ...] = SESSION_COOKIE
    REQUIRE_SESSION = True
    AUTO_LABEL = "Tự chuyển khi hết hạn mức"
    AUTO_TIP = "Trước mỗi tin, đọc hạn mức tuần; hết thì chuyển sang tài khoản kế tiếp còn hạn mức tuần."
    CHECK_LABEL = "Kiểm tra hạn mức"
    # Ô tick đầu dòng: chỉ xoay vòng qua các tài khoản được chọn (cần manager.set_enabled).
    ROTATION_PICK = True
    # Muse: thêm nút "Thêm nhanh" dán dòng `tên | email | link OTP | hatch_sess=...` (nhiều dòng = nhiều tài khoản).
    QUICK_ADD = True
    # Meta dùng chung panel nhưng hiện chỉ Muse cần thao tác xóa toàn bộ.
    BULK_REMOVE = True

    def __init__(self, manager: MuseAccountManager, is_generating: Callable[[], bool], parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.manager = manager
        self.is_generating = is_generating
        # (tài khoản luồng 1, luồng 2, luồng 3...) khi chạy nhiều luồng Muse; () = không đánh dấu luồng.
        self.lane_ids: Callable[[], tuple[str, ...]] = lambda: ()
        # Các luồng Muse phụ (tên, manager) cho menu "Dùng cho Muse 2/3"; rỗng = chỉ một luồng.
        self.extra_lanes: list[tuple[str, MuseAccountManager]] = []
        self._build()
        manager.accounts_changed.connect(self.refresh)
        # Hết giờ tạm nghỉ không phát tín hiệu nào: làm mới định kỳ để dòng "Tạm nghỉ tới" tự đổi lại.
        self._tick = QTimer(self)
        self._tick.timeout.connect(self.refresh)
        self._tick.start(30_000)
        self.refresh()

    def _build(self) -> None:
        self.setMinimumWidth(300)
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self.setStyleSheet("MuseAccountsPanel, MetaAccountsPanel { background:#0f1726; border:1px solid #27364d; border-radius:10px; }")
        layout = QVBoxLayout(self)
        layout.setContentsMargins(1, 1, 1, 1)
        layout.setSpacing(0)

        top = QWidget()
        top.setStyleSheet("background:transparent;")
        top_layout = QVBoxLayout(top)
        top_layout.setContentsMargins(12, 8, 6, 8)
        top_layout.setSpacing(3)
        head = QHBoxLayout()
        head.setSpacing(2)
        title = QLabel(f"Tài khoản {self.PROVIDER}")
        title.setStyleSheet("background:transparent; color:#f7f9ff; font-size:14px; font-weight:700;")
        head.addWidget(title, 1)
        self.check_btn = self._icon_button("refresh.svg", f"Kiểm tra tất cả ({self.CHECK_LABEL.lower()} từng tài khoản)")
        self.check_btn.clicked.connect(lambda: self._check_all())
        head.addWidget(self.check_btn)
        if self.QUICK_ADD:
            bulk_btn = self._icon_button("list-details.svg", "Thêm nhanh: dán dòng tài khoản (email | link OTP | hatch_sess), một hoặc nhiều dòng")
            bulk_btn.clicked.connect(self._quick_add)
            head.addWidget(bulk_btn)
        add_btn = self._icon_button("plus.svg", "Thêm tài khoản bằng cookie")
        add_btn.clicked.connect(self._add)
        head.addWidget(add_btn)
        if self.BULK_REMOVE:
            self.remove_all_btn = self._icon_button(
                "trash.svg",
                "Xóa toàn bộ tài khoản Muse (vẫn có thể xóa riêng từng tài khoản trong menu ⋯)",
            )
            self.remove_all_btn.setAccessibleName("Xóa toàn bộ tài khoản Muse")
            self.remove_all_btn.clicked.connect(self._remove_all)
            head.addWidget(self.remove_all_btn)
        top_layout.addLayout(head)
        self.summary_label = QLabel("")
        self.summary_label.setWordWrap(True)
        self.summary_label.setStyleSheet(f"background:transparent; color:{_MUTED_COLOR}; font-size:11px;")
        top_layout.addWidget(self.summary_label)
        self.auto_box = QCheckBox(self.AUTO_LABEL)
        self.auto_box.setChecked(self.manager.store.auto_rotate)
        self.auto_box.setStyleSheet("QCheckBox { background:transparent; color:#aab5c5; font-size:11px; }")
        self.auto_box.setToolTip(self.AUTO_TIP)
        self.auto_box.toggled.connect(self.manager.set_auto_rotate)
        top_layout.addWidget(self.auto_box)
        layout.addWidget(top)

        self.list = _AccountList()
        delegate = _AccountDelegate(self)
        self.list.setItemDelegate(delegate)
        self.list.hit = delegate.hit
        self.list.part_clicked.connect(self._on_part_clicked)
        self.list.setMouseTracking(True)
        self.list.setUniformItemSizes(True)
        self.list.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.list.setDragDropMode(QAbstractItemView.DragDropMode.InternalMove)
        self.list.setDefaultDropAction(Qt.DropAction.MoveAction)
        self.list.setVerticalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
        self.list.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.list.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.list.customContextMenuRequested.connect(self._context_menu)
        self.list.itemDoubleClicked.connect(lambda item: self._use(item.data(ID_ROLE)))
        self.list.reordered.connect(self.manager.reorder)
        self.list.setStyleSheet(
            "QListWidget { background:transparent; border:0; border-top:1px solid #27364d; color:#d6deee; outline:0; }"
            "QScrollBar:vertical { background:transparent; width:8px; margin:0; }"
            "QScrollBar::handle:vertical { background:#27364d; border-radius:4px; min-height:24px; }"
            "QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical { height:0; }"
            "QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical { background:transparent; }"
        )
        layout.addWidget(self.list, 1)

    @staticmethod
    def _icon_button(icon_name: str, tip: str) -> QToolButton:
        button = QToolButton()
        button.setIcon(_icon(icon_name))
        button.setIconSize(QSize(16, 16))
        button.setAutoRaise(True)
        button.setToolTip(tip)
        button.setStyleSheet(
            "QToolButton { background:transparent; border:0; border-radius:6px; padding:5px; }"
            "QToolButton:hover { background:#1d2a3d; }"
        )
        return button

    # ---------- hiển thị ----------

    def refresh(self) -> None:
        store = self.manager.store
        now = time.time()
        today = time.strftime("%Y-%m-%d")
        selected = self._selected_id()
        scroll = self.list.verticalScrollBar().value()
        # Cùng danh sách tài khoản (tick/bỏ tick, đổi trạng thái): sửa dữ liệu từng dòng tại chỗ, không clear(),
        # để danh sách không nhảy lên đầu. Chỉ dựng lại khi thêm/xoá/đổi thứ tự.
        same_rows = [self.list.item(i).data(ID_ROLE) for i in range(self.list.count())] == [a.id for a in store.accounts]
        if not same_rows:
            self.list.clear()
        lane_ids = self.lane_ids()
        for row, account in enumerate(store.accounts):
            lane = next((i for i, lane_id in enumerate(lane_ids, start=1) if lane_id and lane_id == account.id), 0)
            active = account.id == store.current_id or lane > 0
            status_text, color = self._status(account, active, now)
            if lane:
                status_text = f"Muse {lane} · {status_text}"
            enabled = getattr(account, "enabled", True) or not self.ROTATION_PICK
            cookie_warn = bool(account.cookie_expires) and account.cookie_expires - now < _COOKIE_WARN_SECONDS
            row_data = {
                "name": account.name, "status": status_text, "color": color,
                "active": active, "enabled": enabled, "cookie_warn": cookie_warn,
            }
            if same_rows:
                item = self.list.item(row)
                item.setData(ROW_ROLE, row_data)
                item.setToolTip(self._row_tooltip(account, today, now))
                continue
            item = QListWidgetItem()
            item.setData(ID_ROLE, account.id)
            item.setData(ROW_ROLE, row_data)
            item.setFlags((item.flags() | Qt.ItemFlag.ItemIsDragEnabled) & ~Qt.ItemFlag.ItemIsDropEnabled)
            item.setToolTip(self._row_tooltip(account, today, now))
            self.list.addItem(item)
            if account.id == selected:
                item.setSelected(True)
        if not same_rows:
            # QListWidget xếp dòng trễ: chưa xếp thì thanh cuộn còn range 0 và setValue bị kẹp về 0 (nhảy lên đầu).
            self.list.doItemsLayout()
            self.list.verticalScrollBar().setValue(scroll)
        self.summary_label.setText(self._summary(len(store.accounts)))
        busy = self._any_busy()
        self.check_btn.setEnabled(not busy)
        if hasattr(self, "remove_all_btn"):
            self.remove_all_btn.setEnabled(bool(store.accounts) and not busy)

    def _row_tooltip(self, account, today: str, now: float) -> str:
        lines = [account.name, self._tooltip(account), f"Hôm nay: {account.videos_on(today)} video"]
        if self.ROTATION_PICK and not getattr(account, "enabled", True):
            lines.insert(1, "Đang tắt: không xoay vòng, không dùng được (tick ô để bật)")
        if account.cookie_expires:
            expires = time.strftime("%d/%m/%y", time.localtime(account.cookie_expires))
            soon = " (sắp hết hạn, nên cập nhật)" if account.cookie_expires - now < _COOKIE_WARN_SECONDS else ""
            lines.append(f"Cookie đến: {expires}{soon}")
        if getattr(account, "email", "") and getattr(account, "otp_url", ""):
            lines.append(f"Email: {account.email} · cookie hết hạn thì tự đăng nhập lại bằng OTP")
        tick = "Ô tick: bật/tắt tài khoản · " if self.ROTATION_PICK else ""
        lines.append(f"{tick}nhấp đúp: dùng · kéo thả: đổi thứ tự · ⋯ hoặc chuột phải: sửa")
        return "\n".join(lines)

    def _summary(self, total: int) -> str:
        if not total:
            return "chưa có tài khoản"
        picked = self.manager.rotation_count()
        if not picked:
            return "chưa chọn tài khoản nào để xoay vòng"
        return f"{self.manager.available_count()}/{picked} còn hạn mức tuần" + (f" · bỏ {total - picked}" if picked < total else "")

    def _status(self, account: MuseAccount, active: bool, now: float) -> tuple[str, str]:
        """Một dòng gọn theo khuôn `trạng thái · tuần · token`, vd. "Dùng token · mở 21/10 · 18B token".

        Tuần: % đã dùng khi còn hạn mức, "mở dd/mm" khi đã hết; 100% mà đã qua ngày đặt lại thì là số cũ
        ("đã đặt lại", chờ đọc lại). Token: số còn lại theo lần đọc hạn mức gần nhất.
        """
        status = account.status(now)
        if status == STATUS_INVALID:
            if getattr(account, "login_checkpoint", False):
                return "Meta bắt xác minh · đăng nhập tay rồi Đặt lại trạng thái", _STATUS_COLOR[status]
            if getattr(account, "email", "") and getattr(account, "otp_url", ""):
                if self.manager.can_auto_login(account):
                    return "Hết phiên · tự đăng nhập lại khi tới lượt", _STATUS_COLOR[status]
                return "Hết phiên · tự đăng nhập lỗi, thử lại sau 30 phút", _STATUS_COLOR[status]
            return "Lỗi cookie · cần cập nhật", _STATUS_COLOR[status]
        if getattr(account, "region_blocked", False):
            return "Bị hạn chế khu vực · không tạo được video", _STATUS_COLOR[STATUS_ALL_OUT]
        limit_until = getattr(account, "video_limit_until", 0.0)
        if limit_until > now:
            until = time.strftime("%H:%M %d/%m", time.localtime(limit_until))
            return f"Hết lượt video · thử lại {until}", _STATUS_COLOR[STATUS_ALL_OUT]
        # Tạm nghỉ trong phiên (Muse không trả video cho cả batch): trước 18/12/2026 vẫn hiện "Sẵn sàng" nên người dùng
        # thấy còn tài khoản mà luồng báo HẾT TÀI KHOẢN.
        rest_until = self.manager.cool_until(account.id) if hasattr(self.manager, "cool_until") else 0.0
        if now < rest_until < float("inf"):
            return (
                f"Tạm nghỉ tới {time.strftime('%H:%M', time.localtime(rest_until))} · Muse không trả video",
                _STATUS_COLOR[STATUS_ALL_OUT],
            )
        if status == STATUS_READY:
            label, color = ("Đang dùng", _ACTIVE_COLOR) if active else ("Sẵn sàng", _READY_COLOR)
            if account.free_percent is None:
                week = "chưa kiểm tra"
            elif account.free_percent >= 100:
                week = "đã đặt lại"
            else:
                week = f"tuần {account.free_percent}%"
        else:
            if status == STATUS_ALL_OUT:
                label, color = "Hết token", _STATUS_COLOR[status]
            elif active:
                label, color = "Dùng token", _ACTIVE_COLOR
            else:
                label, color = "Hết tuần", _STATUS_COLOR[status]
            week = f"mở {format_day(account.free_reset_at)}"
        tokens = tokens_left_label(account)
        return " · ".join(part for part in (label, week, tokens) if part), color

    def _tooltip(self, account: MuseAccount) -> str:
        checked = time.strftime("%H:%M %d/%m", time.localtime(account.usage_checked_at)) if account.usage_checked_at else "chưa"
        return f"{self.manager.describe_usage(account)}\nKiểm tra lần cuối: {checked}"

    def _context_menu(self, pos: QPoint) -> None:
        item = self.list.itemAt(pos)
        if item is not None:
            self._build_menu(item.data(ID_ROLE)).exec(self.list.viewport().mapToGlobal(pos))

    def _on_part_clicked(self, account_id: str, part: str, anchor: QPoint) -> None:
        if part == "menu":
            menu = self._build_menu(account_id)
            # Xổ xuống dưới nút, mép phải thẳng nút.
            menu.exec(anchor - QPoint(menu.sizeHint().width(), 0))
            return
        account = self.manager.store.get(account_id)
        if account is not None:
            # set_enabled dựng lại danh sách: để sau khi sự kiện chuột xong.
            enabled = not account.enabled
            QTimer.singleShot(0, lambda: self.manager.set_enabled(account_id, enabled))

    def _rotation_off(self, account_id: str) -> bool:
        account = self.manager.store.get(account_id)
        return self.ROTATION_PICK and account is not None and not getattr(account, "enabled", True)

    def _build_menu(self, account_id: str) -> QMenu:
        menu = QMenu(self)
        # 3. mục đang rê có nền sáng; mục bị tắt mờ đi.
        menu.setStyleSheet(
            "QMenu { background:#111a2a; border:1px solid #27364d; border-radius:8px; padding:5px; color:#d6deee; }"
            "QMenu::item { padding:7px 22px 7px 14px; border-radius:6px; }"
            "QMenu::item:selected { background:#26364e; color:#f7f9ff; }"
            "QMenu::item:disabled { color:#4b5668; background:transparent; }"
            "QMenu::separator { height:1px; background:#27364d; margin:4px 6px; }"
        )
        use = menu.addAction("Dùng tài khoản này", lambda: self._use(account_id))
        if account_id == self.manager.store.current_id:
            use.setText("Đang dùng tài khoản này")
            use.setEnabled(False)
        elif self._rotation_off(account_id):
            use.setText("Dùng tài khoản này (tick ô để bật)")
            use.setEnabled(False)
        for name, lane in self.extra_lanes:
            action = menu.addAction(f"Dùng cho {name}", lambda lane=lane: self._use_lane(lane, account_id))
            owner = self._lane_owner(account_id)
            if account_id == lane.current_id:
                action.setText(f"Đang dùng cho {name}")
                action.setEnabled(False)
            elif owner:
                action.setText(f"Dùng cho {name} (đang là tài khoản {owner})")
                action.setEnabled(False)
            elif self._rotation_off(account_id):
                action.setEnabled(False)
        menu.addAction(self.CHECK_LABEL, lambda: self._check_one(account_id))
        menu.addAction("Cập nhật cookie", lambda: self._update_cookie(account_id))
        if self.QUICK_ADD:
            account = self.manager.store.get(account_id)
            relogin = menu.addAction("Đăng nhập lại (email + OTP)", lambda: self._relogin(account_id))
            if account is None or not (account.email and account.otp_url):
                relogin.setText("Đăng nhập lại (cần dán dòng có email + link OTP)")
                relogin.setEnabled(False)
            elif self.manager.logging_in:
                relogin.setText("Đang tự đăng nhập...")
                relogin.setEnabled(False)
        menu.addAction("Đổi tên", lambda: self._rename(account_id))
        menu.addAction("Đặt lại trạng thái", lambda: self.manager.reset_status(account_id))
        menu.addSeparator()
        menu.addAction("Xóa", lambda: self._remove(account_id))
        return menu

    def _selected_id(self) -> str:
        items = self.list.selectedItems()
        return items[0].data(ID_ROLE) if items else ""

    # ---------- lệnh ----------

    def _any_busy(self) -> bool:
        """Luồng nào cũng đang kiểm tra tài khoản (Kiểm tra tất cả chia nhiều luồng)."""
        return self.manager.busy or any(lane.busy for _, lane in self.extra_lanes)

    def _blocked(self) -> bool:
        if self.is_generating():
            QMessageBox.information(self, f"Tài khoản {self.PROVIDER}", f"Đang tạo video {self.PROVIDER}. Dừng hàng đợi trước khi đổi tài khoản.")
            return True
        if self._any_busy():
            QMessageBox.information(self, f"Tài khoản {self.PROVIDER}", "Đang kiểm tra các tài khoản, chờ xong rồi thử lại.")
            return True
        return False

    def _add(self) -> None:
        answer = ask_account_cookies(
            self, f"Thêm tài khoản {self.PROVIDER}", domain=self.COOKIE_DOMAIN, session_cookie=self.SESSION_COOKIE,
            name=f"Tài khoản {len(self.manager.store.accounts) + 1}", require_session=self.REQUIRE_SESSION,
        )
        if answer is None:
            return
        name, specs = answer
        account = self.manager.add_account(name, specs)
        if not self.is_generating() and not self.manager.busy:
            self._check_one(account.id)

    def _next_name(self) -> str:
        """Tên tự đặt cho tài khoản thêm nhanh: Muse-<số tiếp theo> (đếm cả tên cũ "Muse 14")."""
        numbers = [int(m.group(1)) for a in self.manager.store.accounts if (m := re.fullmatch(r"muse[-\s]*(\d+)", a.name.strip(), re.IGNORECASE))]
        return f"Muse-{max(numbers, default=0) + 1}"

    def _quick_add(self) -> None:
        items = ask_muse_accounts(self, f"Thêm nhanh tài khoản {self.PROVIDER}", session_cookie=SESSION_COOKIE)
        if not items:
            return
        added, updated = [], []
        for item in items:
            # Dán lại tài khoản đã có (cùng email): cập nhật cookie thay vì thêm trùng.
            existing = self.manager.find_by_email(item.email)
            if existing is not None:
                self.manager.update_cookies(existing.id, item.specs, email=item.email, otp_url=item.otp_url)
                updated.append(existing)
            else:
                added.append(self.manager.add_account(self._next_name(), item.specs, email=item.email, otp_url=item.otp_url))
        parts = [f"thêm {len(added)} ({', '.join(a.name for a in added)})"] if added else []
        if updated:
            parts.append(f"cập nhật cookie {len(updated)} tài khoản đã có ({', '.join(a.name for a in updated)})")
        self.manager.log_message.emit("INFO", f"Thêm nhanh tài khoản Muse: {'; '.join(parts)}.")
        ids = [a.id for a in added + updated]
        if self.is_generating() or self.manager.busy:
            return
        if len(ids) == 1:
            self._check_one(ids[0])
        elif ids:
            # Chỉ kiểm tra tài khoản vừa thêm/cập nhật, không đổi lần lượt qua mọi tài khoản cũ.
            self._check_all(ids)

    def _update_cookie(self, account_id: str) -> None:
        account = self.manager.store.get(account_id)
        if account is None:
            return
        answer = ask_account_cookies(
            self, f"Cập nhật cookie \"{account.name}\"", domain=self.COOKIE_DOMAIN, session_cookie=self.SESSION_COOKIE,
            require_session=self.REQUIRE_SESSION,
        )
        if answer is None:
            return
        self.manager.update_cookies(account_id, answer[1])
        if not self.is_generating() and not self.manager.busy:
            self._check_one(account_id)

    def _relogin(self, account_id: str) -> None:
        if self._blocked() or self.manager.logging_in:
            return
        self.manager.switch_to(account_id, "đăng nhập lại")
        self.manager.login_with_otp(
            lambda ok, _error: ok and self.manager.check_current(lambda account, error: self._report(account, error), auto_login=False),
            fresh=True,
        )

    def _use(self, account_id: str) -> None:
        if account_id == self.manager.store.current_id or self._rotation_off(account_id) or self._blocked():
            return
        self.manager.switch_to(account_id, "chọn tay")
        # Đọc lại hạn mức/token của tài khoản vừa chọn (Meta: kiểm tra đăng nhập).
        self.manager.check_current(lambda account, error: self._report(account, error))

    def _lane_owner(self, account_id: str) -> str:
        """Tên luồng đang dùng tài khoản này ("Muse 1", "Muse 2"...), "" nếu không luồng nào."""
        if account_id == self.manager.store.current_id:
            return "Muse 1"
        return next((name for name, lane in self.extra_lanes if lane.current_id == account_id), "")

    def _use_lane(self, lane: MuseAccountManager, account_id: str) -> None:
        if self._blocked():
            return
        lane.switch_to(account_id, "chọn tay")
        lane.check_current(lambda account, error: self._report(account, error))

    def _check_one(self, account_id: str) -> None:
        if self._blocked():
            return
        self.manager.switch_to(account_id)
        self.manager.check_current(lambda account, error: self._report(account, error))

    def _check_all(self, ids: list[str] | None = None) -> None:
        """`ids` None = nút Kiểm tra tất cả: chỉ các tài khoản đang tick (đang xoay vòng)."""
        if self._blocked() or not self.manager.store.accounts:
            return
        if ids is None:
            ids = [
                a.id for a in self.manager.store.accounts
                if getattr(a, "enabled", True) or not self.ROTATION_PICK
            ]
        if not ids:
            return
        self.check_btn.setEnabled(False)
        lanes = [self.manager, *(lane for _, lane in self.extra_lanes if not lane.busy)]
        if len(lanes) > 1 and len(ids) > 1 and hasattr(type(self.manager), "check_parallel"):
            # Không tạo video (đã chặn ở _blocked): chia cho các luồng Muse, mỗi luồng một trang riêng.
            self.manager.log_message.emit(
                "INFO", f"Kiểm tra {len(ids)} tài khoản {self.PROVIDER} bằng {min(len(lanes), len(ids))} luồng song song."
            )
            type(self.manager).check_parallel(lanes[: len(ids)], ids, self.refresh)
            return
        self.manager.check_all(self.refresh, ids=ids)

    def _report(self, account: MuseAccount | None, error: str) -> None:
        if error and account is not None:
            self.manager.log_message.emit("WARN", f"Không kiểm tra được \"{account.name}\": {error}")

    def _rename(self, account_id: str) -> None:
        account = self.manager.store.get(account_id)
        if account is None:
            return
        name, ok = QInputDialog.getText(self, "Đổi tên tài khoản", "Tên gợi nhớ", text=account.name)
        if ok:
            self.manager.rename(account_id, name)

    def _remove(self, account_id: str) -> None:
        account = self.manager.store.get(account_id)
        if account is None:
            return
        # Luồng nào đang dùng tài khoản này mà đang tạo video thì không cho xóa: xóa cookie làm hỏng batch đang chạy.
        in_use = account_id == self.manager.store.current_id or any(lane.current_id == account_id for _, lane in self.extra_lanes)
        if in_use and self._blocked():
            return
        answer = QMessageBox.question(
            self, f"Xóa tài khoản {self.PROVIDER}",
            f"Xóa \"{account.name}\" khỏi tool? Cookie đăng nhập của tài khoản này trong tool sẽ bị xóa ngay.",
        )
        if answer == QMessageBox.StandardButton.Yes:
            self.manager.remove(account_id)

    def _remove_all(self) -> None:
        accounts = self.manager.store.accounts
        if not accounts or self._blocked():
            return
        answer = QMessageBox.warning(
            self,
            "Xóa toàn bộ tài khoản Muse",
            f"Xóa toàn bộ {len(accounts)} tài khoản Muse khỏi tool?\n\n"
            "Không thể hoàn tác trong app. Các tab Muse sẽ thoát phiên đăng nhập ngay; "
            "dữ liệu profile còn lại sẽ được xóa khỏi máy ở lần mở app sau.",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.Cancel,
            QMessageBox.StandardButton.Cancel,
        )
        if answer == QMessageBox.StandardButton.Yes:
            self.manager.remove_all()

