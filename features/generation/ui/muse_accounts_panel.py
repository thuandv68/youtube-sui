"""Danh sách tài khoản Muse ở tab Đăng nhập Muse: thêm bằng cookie, kéo thả đổi thứ tự ưu tiên, xem hạn mức."""

from __future__ import annotations

import time
from typing import Callable

from PySide6.QtCore import QPoint, Qt, Signal
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (
    QAbstractItemView,
    QCheckBox,
    QHBoxLayout,
    QHeaderView,
    QInputDialog,
    QLabel,
    QMenu,
    QMessageBox,
    QPushButton,
    QToolButton,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
    QWidget,
)

from features.generation.application.muse_accounts import SESSION_COOKIE, MuseAccountManager, format_day
from features.generation.ui.video_page import BUTTON_STYLE
from providers.muse.account_store import (
    STATUS_ALL_OUT,
    STATUS_INVALID,
    STATUS_READY,
    STATUS_WEEKLY_OUT,
    MuseAccount,
    tokens_left_label,
)
from ui.widgets.cookie_dialog import ask_account_cookies

COL_ORDER, COL_NAME, COL_STATUS, COL_TODAY, COL_COOKIE, COL_MENU = range(6)
ID_ROLE = Qt.ItemDataRole.UserRole

_ACTIVE_COLOR = "#60a5fa"
_STATUS_COLOR = {STATUS_WEEKLY_OUT: "#facc15", STATUS_ALL_OUT: "#f97316", STATUS_INVALID: "#f87171"}
_READY_COLOR = "#4ade80"


class _AccountTree(QTreeWidget):
    """Kéo thả chỉ đổi thứ tự (không lồng tài khoản vào nhau)."""

    reordered = Signal(list)

    def dropEvent(self, event) -> None:  # noqa: N802
        super().dropEvent(event)
        self.reordered.emit([self.topLevelItem(i).data(COL_ORDER, ID_ROLE) for i in range(self.topLevelItemCount())])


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

    def __init__(self, manager: MuseAccountManager, is_generating: Callable[[], bool], parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.manager = manager
        self.is_generating = is_generating
        self._build()
        manager.accounts_changed.connect(self.refresh)
        self.refresh()

    def _build(self) -> None:
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(6)

        head = QHBoxLayout()
        head.setSpacing(8)
        title = QLabel(f"Tài khoản {self.PROVIDER}")
        title.setStyleSheet("background:transparent; color:#f7f9ff; font-size:15px; font-weight:700;")
        head.addWidget(title)
        self.summary_label = QLabel("")
        self.summary_label.setStyleSheet("background:transparent; color:#6f7c91;")
        head.addWidget(self.summary_label)
        head.addStretch(1)
        self.auto_box = QCheckBox(self.AUTO_LABEL)
        self.auto_box.setChecked(self.manager.store.auto_rotate)
        self.auto_box.setStyleSheet("QCheckBox { background:transparent; color:#aab5c5; }")
        self.auto_box.setToolTip(self.AUTO_TIP)
        self.auto_box.toggled.connect(self.manager.set_auto_rotate)
        head.addWidget(self.auto_box)
        self.check_btn = QPushButton("Kiểm tra tất cả")
        self.check_btn.setStyleSheet(BUTTON_STYLE)
        self.check_btn.clicked.connect(self._check_all)
        head.addWidget(self.check_btn)
        add_btn = QPushButton("Thêm tài khoản")
        add_btn.setStyleSheet(BUTTON_STYLE)
        add_btn.clicked.connect(self._add)
        head.addWidget(add_btn)
        layout.addLayout(head)

        self.tree = _AccountTree()
        self.tree.setColumnCount(6)
        self.tree.setHeaderLabels(["#", "TÊN", "TRẠNG THÁI", "HÔM NAY", "COOKIE ĐẾN", ""])
        self.tree.setRootIsDecorated(False)
        self.tree.setUniformRowHeights(True)
        self.tree.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.tree.setDragDropMode(QAbstractItemView.DragDropMode.InternalMove)
        self.tree.setDefaultDropAction(Qt.DropAction.MoveAction)
        self.tree.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.tree.customContextMenuRequested.connect(self._context_menu)
        self.tree.itemDoubleClicked.connect(lambda item, _col: self._use(item.data(COL_ORDER, ID_ROLE)))
        self.tree.reordered.connect(self.manager.reorder)
        header = self.tree.header()
        header.setStretchLastSection(False)
        header.setSectionResizeMode(COL_NAME, QHeaderView.ResizeMode.Stretch)
        header.setSectionResizeMode(COL_STATUS, QHeaderView.ResizeMode.Stretch)
        for col, width in ((COL_ORDER, 36), (COL_TODAY, 80), (COL_COOKIE, 96), (COL_MENU, 36)):
            header.setSectionResizeMode(col, QHeaderView.ResizeMode.Fixed)
            self.tree.setColumnWidth(col, width)
        self.tree.setStyleSheet(
            "QTreeWidget { background:#0f1726; border:1px solid #27364d; border-radius:10px; color:#d6deee; }"
            "QTreeWidget::item { border-bottom:1px solid #172338; padding:5px 2px; }"
            "QTreeWidget::item:selected { background:#16233a; color:#f7f9ff; }"
            "QHeaderView::section { background:#111a2a; color:#6f7c91; border:0; border-bottom:1px solid #27364d;"
            " padding:7px 6px; font-size:11px; font-weight:700; }"
        )
        layout.addWidget(self.tree)
        hint = QLabel("Kéo thả để đổi thứ tự ưu tiên · nhấp đúp để dùng tài khoản · chuột phải hoặc ⋯ để sửa")
        hint.setStyleSheet("background:transparent; color:#6f7c91; font-size:11px;")
        layout.addWidget(hint)

    # ---------- hiển thị ----------

    def refresh(self) -> None:
        store = self.manager.store
        now = time.time()
        today = time.strftime("%Y-%m-%d")
        selected = self._selected_id()
        self.tree.clear()
        for index, account in enumerate(store.accounts, start=1):
            item = QTreeWidgetItem(["", account.name, "", "", "", ""])
            item.setData(COL_ORDER, ID_ROLE, account.id)
            item.setText(COL_ORDER, str(index))
            item.setFlags((item.flags() | Qt.ItemFlag.ItemIsDragEnabled) & ~Qt.ItemFlag.ItemIsDropEnabled)
            status_text, color = self._status(account, account.id == store.current_id, now)
            item.setText(COL_STATUS, status_text)
            item.setForeground(COL_STATUS, QColor(color))
            item.setToolTip(COL_STATUS, self._tooltip(account))
            item.setText(COL_TODAY, f"{account.videos_on(today)} video")
            item.setText(COL_COOKIE, time.strftime("%d/%m/%y", time.localtime(account.cookie_expires)) if account.cookie_expires else "–")
            if account.cookie_expires and account.cookie_expires - now < 7 * 24 * 3600:
                item.setForeground(COL_COOKIE, QColor("#facc15"))
            if account.id == store.current_id:
                font = item.font(COL_NAME)
                font.setBold(True)
                item.setFont(COL_NAME, font)
            self.tree.addTopLevelItem(item)
            self.tree.setItemWidget(item, COL_MENU, self._menu_button(account.id))
            if account.id == selected:
                item.setSelected(True)
        rows = max(1, len(store.accounts))
        row_height = self.tree.sizeHintForRow(0) if store.accounts else 30
        self.tree.setFixedHeight(min(320, self.tree.header().sizeHint().height() + row_height * rows + 6))
        self.summary_label.setText(self._summary(len(store.accounts)))
        self.check_btn.setEnabled(not self.manager.busy)

    def _summary(self, total: int) -> str:
        return f"{self.manager.available_count()}/{total} còn hạn mức tuần" if total else "chưa có tài khoản"

    def _status(self, account: MuseAccount, active: bool, now: float) -> tuple[str, str]:
        """Một dòng gọn theo khuôn `trạng thái · tuần · token`, vd. "Dùng token · mở 21/10 · 18B token".

        Tuần: % đã dùng khi còn hạn mức, "mở dd/mm" khi đã hết; 100% mà đã qua ngày đặt lại thì là số cũ
        ("đã đặt lại", chờ đọc lại). Token: số còn lại theo lần đọc hạn mức gần nhất.
        """
        status = account.status(now)
        if status == STATUS_INVALID:
            return "Lỗi cookie · cần cập nhật", _STATUS_COLOR[status]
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

    def _menu_button(self, account_id: str) -> QToolButton:
        button = QToolButton()
        button.setText("⋯")
        button.setAutoRaise(True)
        button.setStyleSheet("QToolButton { color:#aab5c5; border:0; font-size:16px; } QToolButton:hover { color:#f7f9ff; }")
        button.clicked.connect(lambda: self._build_menu(account_id).exec(button.mapToGlobal(QPoint(0, button.height()))))
        return button

    def _context_menu(self, pos: QPoint) -> None:
        item = self.tree.itemAt(pos)
        if item is not None:
            self._build_menu(item.data(COL_ORDER, ID_ROLE)).exec(self.tree.viewport().mapToGlobal(pos))

    def _build_menu(self, account_id: str) -> QMenu:
        menu = QMenu(self)
        menu.addAction("Dùng tài khoản này", lambda: self._use(account_id))
        menu.addAction(self.CHECK_LABEL, lambda: self._check_one(account_id))
        menu.addAction("Cập nhật cookie", lambda: self._update_cookie(account_id))
        menu.addAction("Đổi tên", lambda: self._rename(account_id))
        menu.addAction("Đặt lại trạng thái", lambda: self.manager.reset_status(account_id))
        menu.addSeparator()
        menu.addAction("Xóa", lambda: self._remove(account_id))
        return menu

    def _selected_id(self) -> str:
        items = self.tree.selectedItems()
        return items[0].data(COL_ORDER, ID_ROLE) if items else ""

    # ---------- lệnh ----------

    def _blocked(self) -> bool:
        if self.is_generating():
            QMessageBox.information(self, f"Tài khoản {self.PROVIDER}", f"Đang tạo video {self.PROVIDER}. Dừng hàng đợi trước khi đổi tài khoản.")
            return True
        if self.manager.busy:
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

    def _use(self, account_id: str) -> None:
        if account_id == self.manager.store.current_id or self._blocked():
            return
        self.manager.switch_to(account_id, "chọn tay")
        # Đọc lại hạn mức/token của tài khoản vừa chọn (Meta: kiểm tra đăng nhập).
        self.manager.check_current(lambda account, error: self._report(account, error))

    def _check_one(self, account_id: str) -> None:
        if self._blocked():
            return
        self.manager.switch_to(account_id)
        self.manager.check_current(lambda account, error: self._report(account, error))

    def _check_all(self) -> None:
        if self._blocked() or not self.manager.store.accounts:
            return
        self.check_btn.setEnabled(False)
        self.manager.check_all(self.refresh)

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
        if account_id == self.manager.store.current_id and self._blocked():
            return
        answer = QMessageBox.question(
            self, f"Xóa tài khoản {self.PROVIDER}",
            f"Xóa \"{account.name}\" khỏi tool? Cookie đăng nhập của tài khoản này trong tool sẽ bị xóa ở lần mở app sau.",
        )
        if answer == QMessageBox.StandardButton.Yes:
            self.manager.remove(account_id)

