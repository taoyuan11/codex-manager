"""Shared row rendering. The account table has a real Qt row selection model."""

import time
from datetime import datetime
from html import escape

from PySide6.QtCore import QEvent, QItemSelectionModel, QRect, QRectF, Qt, Signal
from PySide6.QtGui import QColor, QFont, QFontMetrics, QPainter
from PySide6.QtWidgets import (
    QAbstractItemView,
    QHeaderView,
    QStyle,
    QStyledItemDelegate,
    QTableWidget,
    QTableWidgetItem,
)

from .details import local_time
from .style import DARK, WRAP, colors, draw_box, icon, typeface, wrapped_height

DATA = Qt.UserRole
ALIGN = Qt.AlignVCenter | Qt.AlignLeft
AVATARS = (
    ("#e8ebff", "#5046ce"),
    ("#dff4f3", "#18796c"),
    ("#fcebd9", "#a45827"),
    ("#f3e9fc", "#8751be"),
    ("#fbe5ec", "#ae416a"),
    ("#e2eefc", "#2f68ab"),
)


def item(text, extra="", tip=""):
    result = QTableWidgetItem(text or "—")
    if extra:
        result.setData(DATA, extra)
    if tip or text:
        result.setToolTip("<span>" + escape(tip or text).replace("\n", "<br>") + "</span>")
    return result


def quota_item(account):
    quota = account.details.quota
    now = int(time.time())
    lines, tips = [], []
    if account.details.quota_blocked or quota.reached:
        tips.append("额度受限")
    for limit in quota.limits:
        text = f"{limit.title}  {limit.display(now)}"
        lines.append(text)
        if limit.reset_at:
            text += f"  ·  重置时间 {local_time(limit.reset_at)}"
        tips.append(text)
    if quota.credits:
        tips.append(f"积分余额  {quota.credits}")
    if quota.observed_at:
        tips.append(f"额度记录于 {local_time(quota.observed_at)}")
    if not tips and account.remote_id:
        tips.append("暂无额度数据，可选中账号后刷新额度")
    if not lines:
        if account.details.quota_blocked or quota.reached:
            lines.append("额度受限")
        elif quota.credits:
            lines.append(f"积分 {quota.credits}")
        elif account.remote_id:
            lines.append("未获取")
    return item("\n".join(lines), quota.limits, "\n".join(tips))


def quota_color(remaining):
    c = colors()
    if remaining is None:
        return c.faint
    if remaining <= 10:
        return c.danger
    return c.warning if remaining <= 25 else c.good


def draw_quota(p, rect, limits):
    now = int(time.time())
    c = colors()
    visible = limits[:2]
    for i, limit in enumerate(visible):
        y = rect.center().y() + (2 * i + 1 - len(visible)) * 11
        value = limit.display(now)
        remaining = None if limit.stale(now) else limit.remaining
        ink = quota_color(remaining)
        font = QFontMetrics(typeface(12))
        title_width = max(font.horizontalAdvance(limit.title) + 4, 42)
        number_width = max(font.horizontalAdvance(value) + 3, 39)
        width = rect.width() - title_width - number_width - 8
        text_line(p, QRect(rect.x(), y - 10, rect.width() - number_width, 20), limit.title, c.muted, 12)
        if width >= 16:
            x = rect.x() + title_width
            p.setPen(Qt.NoPen)
            p.setBrush(QColor(c.line))
            p.drawRoundedRect(QRectF(x, y - 2, width, 5), 2.5, 2.5)
            if remaining:
                p.setBrush(QColor(ink))
                p.drawRoundedRect(QRectF(x, y - 2, width * remaining / 100, 5), 2.5, 2.5)
        p.setPen(QColor(ink))
        p.setFont(typeface(12, QFont.Medium))
        p.drawText(
            QRect(rect.x(), y - 10, rect.width() - 3, 20), Qt.AlignVCenter | Qt.AlignRight, value
        )


def expiry_item(account):
    stamp = account.details.subscription_until
    if stamp:
        return item(local_time(stamp)[:10], stamp, "订阅到期  " + local_time(stamp))
    if account.remote_id:
        return item("未提供", tip="服务器未提供订阅到期时间")
    return item("")


def draw_expiry(p, rect, date, stamp):
    c = colors()
    mid = rect.center().y()
    now = datetime.now()
    end = datetime.fromtimestamp(stamp)
    days = (end.date() - now.date()).days
    if end <= now:
        hint, ink = "已到期", c.danger
    elif days == 0:
        hint, ink = "今天到期", c.warning
    else:
        hint, ink = f"剩余 {days} 天", c.warning if days <= 3 else c.muted
    text_line(p, QRect(rect.x(), mid - 21, rect.width(), 21), date, c.text)
    text_line(p, QRect(rect.x(), mid + 1, rect.width(), 19), hint, ink, 12)


def state_colors(value):
    c = colors()
    if value in {"已授权", "完成"}:
        return c.good, c.good_bg
    if value in {"需重登", "异常", "失败"}:
        return c.danger, c.danger_bg
    if value in {"已停用", "取消"}:
        return c.muted, c.hover
    if value in {"待授权", "待生效", "待核对", "待选择"}:
        return c.warning, c.warning_bg
    return c.accent, c.tint


def text_line(p, rect, text, ink, size=13, bold=False, elide=Qt.ElideRight):
    if rect.width() < 1:
        return
    p.setFont(typeface(size, QFont.Medium if bold else QFont.Normal))
    p.setPen(QColor(ink))
    p.drawText(rect, ALIGN, p.fontMetrics().elidedText(text, elide, rect.width()))


def draw_avatar(p, x, y, email):
    idx = sum((i + 1) * ord(s) for i, s in enumerate(email.partition("@")[0].lower()))
    bg, fg = AVATARS[idx % len(AVATARS)]
    if colors() == DARK:
        bg, fg = QColor(fg).darker(180), bg
    p.setPen(Qt.NoPen)
    p.setBrush(QColor(bg))
    circle = QRect(x, y - 16, 32, 32)
    p.drawEllipse(circle)
    p.setFont(typeface(14, QFont.DemiBold))
    p.setPen(QColor(fg))
    p.drawText(circle, Qt.AlignCenter, email[:1].upper())


def centered_square(cell, size):
    x = cell.x() + (cell.width() - size) // 2
    y = cell.y() + (cell.height() - size) // 2
    return QRect(x, y, size, size)


class Rows(QStyledItemDelegate):
    def paint(self, p, option, index):
        table = self.parent()
        role = table.roles[index.column()]
        c = colors()
        box = option.rect
        selected = bool(option.state & QStyle.State_Selected)
        hover = index.row() == table.hover_row
        p.save()
        p.setClipRect(box)
        p.setRenderHint(QPainter.Antialiasing)
        if selected or hover:
            p.fillRect(box, QColor(c.tint if selected else c.soft))
        if index.row() < table.rowCount() - 1:
            p.fillRect(box.x(), box.bottom(), box.width(), 1, QColor(c.line))
        text = index.data() or "—"
        extra = index.data(DATA)
        mid = box.y() + box.height() // 2
        rect = box.adjusted(12, 0, -6, 0)
        x = rect.x()
        if role == "pick":
            check = centered_square(box, 16)
            draw_box(p, check.x(), check.y(), selected)
        elif role == "more":
            opened = index.row() == table.menu_row
            if opened or option.state & QStyle.State_MouseOver:
                p.setPen(Qt.NoPen)
                p.setBrush(QColor(c.primary if opened else c.tint))
                p.drawRoundedRect(centered_square(box, 30), 8, 8)
            ink = "#ffffff" if opened else c.accent if hover else c.muted
            icon("more", ink, 18).paint(p, centered_square(box, 18))
        elif role == "email":
            if box.width() >= 220:
                draw_avatar(p, x, mid, text)
                rect.adjust(43, 0, 0, 0)
            if extra:
                text_line(
                    p,
                    QRect(rect.x(), mid - 21, rect.width(), 21),
                    text,
                    c.ink,
                    14,
                    True,
                    Qt.ElideMiddle,
                )
                text_line(p, QRect(rect.x(), mid + 1, rect.width(), 18), extra, c.muted, 12)
            else:
                text_line(p, rect, text, c.ink, 14, True, Qt.ElideMiddle)
        elif role == "status":
            ink, bg = state_colors(text)
            p.setPen(Qt.NoPen)
            p.setBrush(QColor(bg))
            width = QFontMetrics(typeface(12, QFont.Medium)).horizontalAdvance(text) + 32
            p.drawRoundedRect(QRectF(x, mid - 12, width, 24), 12, 12)
            p.setBrush(QColor(ink))
            p.drawEllipse(QRectF(x + 9, mid - 3, 6, 6))
            text_line(p, rect.adjusted(21, 0, 0, 0), text, ink, 12, True)
        elif role == "group":
            icon("folder", c.faint, 15).paint(p, x, mid - 7, 15, 15)
            p.setFont(typeface(13))
            p.setPen(QColor(c.text))
            p.drawText(rect.adjusted(21, 0, 0, 0), WRAP, text)
        elif role == "quota" and extra:
            draw_quota(p, rect, extra)
        elif role == "expiry" and extra:
            draw_expiry(p, rect, text, extra)
        elif role == "plan" and text != "—":
            text_line(p, rect, text, c.text, 13, True)
        else:
            text_line(p, rect, text, c.faint if text == "—" else c.muted)
        p.restore()


class SelectionHeader(QHeaderView):
    def __init__(self, parent):
        super().__init__(Qt.Horizontal, parent)
        self.table = parent
        self.setSectionsClickable(True)

    def paintSection(self, painter, rect, index):
        if index != 0:
            super().paintSection(painter, rect, index)
            return
        count = len(self.table.selectionModel().selectedRows())
        total = self.table.rowCount()
        painter.fillRect(rect, QColor(colors().soft))
        painter.fillRect(rect.x(), rect.bottom(), rect.width(), 1, QColor(colors().line))
        check = centered_square(rect, 16)
        draw_box(painter, check.x(), check.y(), count > 0 and count == total, 0 < count < total)

    def mousePressEvent(self, event):
        section = QRect(self.sectionViewportPosition(0), 0, self.sectionSize(0), self.height())
        point = event.position().toPoint()
        if event.button() == Qt.LeftButton and centered_square(section, 16).contains(point):
            if len(self.table.selectionModel().selectedRows()) == self.table.rowCount():
                self.table.clearSelection()
            else:
                self.table.selectAll()
            return
        super().mousePressEvent(event)


class RecordsTable(QTableWidget):
    def __init__(self, columns, stretch, row_height=54, headers=True):
        super().__init__(0, len(columns))
        self.roles = [r for r, _, _ in columns]
        self.hover_row = -1
        self.setMouseTracking(True)
        self.setItemDelegate(Rows(self))
        if self.roles[0] == "pick":
            self.setHorizontalHeader(SelectionHeader(self))
            self.itemSelectionChanged.connect(self.horizontalHeader().viewport().update)
        self.setHorizontalHeaderLabels([title for _, title, _ in columns])
        self.verticalHeader().hide()
        self.verticalHeader().setDefaultSectionSize(row_height)
        h = self.horizontalHeader()
        h.setDefaultAlignment(ALIGN)
        h.setMinimumSectionSize(34)
        h.setHighlightSections(False)
        h.setVisible(headers)
        for i, (role, _, width) in enumerate(columns):
            self.setColumnWidth(i, width)
            if role in {"pick", "more", "status"}:
                h.setSectionResizeMode(i, QHeaderView.Fixed)
        h.setSectionResizeMode(stretch, QHeaderView.Stretch)
        self.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.setSelectionMode(QAbstractItemView.ExtendedSelection)
        self.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.setHorizontalScrollMode(QAbstractItemView.ScrollPerPixel)
        self.setVerticalScrollMode(QAbstractItemView.ScrollPerPixel)
        self.setShowGrid(False)
        self.setWordWrap(False)
        self.setTextElideMode(Qt.ElideMiddle)
        self.setMinimumHeight(74)

    def mouseMoveEvent(self, event):
        point = event.position().toPoint()
        index = self.indexAt(point)
        if self.hover_row != index.row():
            self.hover_row = index.row()
            self.viewport().update()
        role = self.roles[index.column()] if index.isValid() else None
        pointer = role == "more" or (
            role == "pick" and centered_square(self.visualRect(index), 16).contains(point)
        )
        self.viewport().setCursor(Qt.PointingHandCursor if pointer else Qt.ArrowCursor)
        super().mouseMoveEvent(event)

    def leaveEvent(self, event):
        self.hover_row = -1
        self.viewport().update()
        super().leaveEvent(event)


class AccountTable(RecordsTable):
    menu_requested = Signal(int, QRect)

    def __init__(self):
        super().__init__(
            [
                ("pick", "", 40),
                ("email", "账号", 240),
                ("status", "授权状态", 98),
                ("plan", "套餐", 72),
                ("group", "分组", 154),
                ("quota", "剩余额度", 156),
                ("expiry", "订阅到期", 114),
                ("authorized", "最近授权", 108),
                ("synced", "最近同步", 108),
                ("more", "", 42),
            ],
            1,
            66,
        )
        self.menu_row = -1
        self.group_column = self.roles.index("group")
        self.narrow = None
        self.horizontalHeader().sectionResized.connect(self._column_resized)
        self.horizontalHeaderItem(5).setToolTip("上次记录的剩余百分比，双击查看重置时间")
        self.horizontalHeaderItem(6).setToolTip("订阅有效期，双击查看精确时间和令牌到期时间")
        self.fit_columns(940)

    def selectionCommand(self, index, event=None):
        # Keep Qt's focus, double-click and programmatic selection behavior independent of checks.
        if event is None:
            return super().selectionCommand(index, event)
        checkbox_click = (
            event.type() == QEvent.MouseButtonPress
            and event.button() == Qt.LeftButton
            and index.column() == 0
            and centered_square(self.visualRect(index), 16).contains(event.position().toPoint())
        )
        if checkbox_click and event.modifiers() & Qt.ShiftModifier:
            return super().selectionCommand(index, event)
        if checkbox_click or (event.type() == QEvent.KeyPress and event.key() == Qt.Key_Space):
            return QItemSelectionModel.Toggle | QItemSelectionModel.Rows
        return QItemSelectionModel.NoUpdate

    def mousePressEvent(self, event):
        index = self.indexAt(event.position().toPoint())
        if index.isValid() and event.button() == Qt.RightButton:
            pos = event.globalPosition().toPoint()
            self.menu_requested.emit(index.row(), QRect(pos.x(), pos.y(), 0, 0))
            return
        if index.isValid() and event.button() == Qt.LeftButton and self.roles[index.column()] == "more":
            box = centered_square(self.visualRect(index), 30)
            box.moveTopLeft(self.viewport().mapToGlobal(box.topLeft()))
            self.menu_requested.emit(index.row(), box)
            return
        super().mousePressEvent(event)

    def fit_columns(self, available):
        # Keep the account, group and usage readable at the minimum window size.
        narrow = available < 880
        if self.narrow != narrow:
            self.narrow = narrow
            widths = (90, 63, 124, 140, 101) if narrow else (98, 72, 154, 156, 114)
            for i, width in enumerate(widths, 2):
                self.setColumnWidth(i, width)
        for role in ("authorized", "synced"):
            self.setColumnHidden(self.roles.index(role), available < 1160)

    def _column_resized(self, index, old, width):
        if index == self.group_column:
            if width < 80:
                self.setColumnWidth(index, 80)
            else:
                self.fit_groups()

    def fit_groups(self):
        column = self.group_column
        width = self.columnWidth(column) - 39
        font = typeface(13)
        heights = {}
        for r in range(self.rowCount()):
            cell = self.item(r, column)
            if cell is None:
                continue
            name = cell.text()
            if name not in heights:
                heights[name] = max(66, wrapped_height(font, width, name) + 18)
            if heights[name] != self.rowHeight(r):
                self.setRowHeight(r, heights[name])


def event_table(compact=False):
    columns = [
        ("email", "账号", 285),
        ("status", "结果", 98),
        ("time", "时间", 125 if compact else 166),
    ]
    if not compact:
        columns.insert(2, ("detail", "说明", 265))
    return RecordsTable(columns, 0 if compact else 2, 56, not compact)


def fill_events(t, history):
    compact = len(t.roles) == 3
    t.setUpdatesEnabled(False)
    try:
        t.setRowCount(len(history))
        for i, (stamp, email, outcome, detail) in enumerate(history):
            t.setItem(i, 0, item(email, tip=f"{email}\n{detail}"))
            t.setItem(i, 1, item(outcome, tip=detail))
            if not compact:
                t.setItem(i, 2, item(detail))
            t.setItem(i, t.columnCount() - 1, item(stamp[5:16] if compact else stamp, tip=stamp))
    finally:
        t.setUpdatesEnabled(True)
