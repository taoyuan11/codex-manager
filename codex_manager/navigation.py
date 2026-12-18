"""Persistent navigation and one-click account groups."""

from collections import Counter
from html import escape

from PySide6.QtCore import QRect, Qt, Signal
from PySide6.QtGui import QColor, QFont, QFontMetrics, QPainter
from PySide6.QtWidgets import QFrame, QPushButton, QScrollArea, QVBoxLayout, QWidget

from .api import CPAMP, CPAMP_BRIDGE, service_name
from .style import (
    WRAP,
    button,
    colors,
    glyph_label,
    icon,
    label,
    refresh_glyph,
    row,
    rule,
    tool,
    typeface,
    wrapped_height,
)

PAGES = (("账号概览", "home"), ("账号管理", "users"), ("授权记录", "history"), ("系统设置", "gear"))


class GroupButton(QPushButton):
    def __init__(self, title, count):
        super().__init__()
        self.setObjectName("group")
        self.setAccessibleName(title)
        self.setToolTip(f"<span>{escape(title)}  ·  {count} 个账号</span>")
        self.setCursor(Qt.PointingHandCursor)
        self.setCheckable(True)
        self.count = str(count)
        self.name_font = typeface(13, QFont.Medium)
        self.count_width = QFontMetrics(typeface(12)).horizontalAdvance(self.count)
        self.setFixedHeight(37)

    def name_box(self):
        return self.rect().adjusted(39, 0, -22 - self.count_width, 0)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        height = wrapped_height(self.name_font, self.name_box().width(), self.accessibleName())
        self.setFixedHeight(max(37, height + 15))

    def paintEvent(self, event):
        super().paintEvent(event)
        c = colors()
        ink = c.accent if self.isChecked() else c.muted
        with QPainter(self) as p:
            icon("folder", ink, 17).paint(p, 12, (self.height() - 17) // 2, 17, 17)
            p.setPen(QColor(ink))
            p.setFont(self.name_font)
            p.drawText(self.name_box(), WRAP, self.accessibleName())
            p.setFont(typeface(12))
            box = QRect(self.width() - 13 - self.count_width, 0, self.count_width + 1, self.height())
            p.drawText(box, Qt.AlignCenter, self.count)


class Sidebar(QFrame):
    navigate = Signal(int)
    pick_group = Signal(str)
    theme_requested = Signal()

    def __init__(self):
        super().__init__()
        self.setObjectName("side")
        self.layout_root = nav = QVBoxLayout(self)
        nav.setSpacing(5)
        self.logo = glyph_label("logo", 30)
        self.logo.setFixedWidth(30)
        self.wordmark = label("Codex Manager", "brand")
        self.brand = row(self.logo, self.wordmark, gap=9)
        nav.addLayout(self.brand)
        nav.addSpacing(29)
        self.nav = []
        for i, (name, glyph) in enumerate(PAGES):
            b = button("", lambda checked=False, index=i: self.navigate.emit(index), glyph, "nav")
            b.setCheckable(True)
            b.setProperty("glyphSize", 19)
            b.setAccessibleName(name)
            b.setFixedHeight(42)
            self.nav.append(b)
            if i < 3:
                nav.addWidget(b)
        nav.addSpacing(21)
        self.group_label = label("账号分组", "eyebrow")
        self.group_label.setContentsMargins(12, 0, 0, 6)
        nav.addWidget(self.group_label)
        self.groups = QScrollArea()
        self.groups.setWidgetResizable(True)
        self.groups.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.groups.setMinimumHeight(0)
        self.groups.viewport().setAutoFillBackground(False)
        nav.addWidget(self.groups, 1)
        self.group_list = {}
        self.counts = None
        self.compact = None
        self.theme = tool("moon", "切换到深色", self.theme_requested.emit)
        self.settings_row = row(self.nav[3], self.theme, gap=4)
        self.update_dot = label("●", "success")
        self.update_dot.setParent(self.nav[3])
        self.update_dot.setGeometry(29, 0, 13, 16)
        self.update_dot.setAttribute(Qt.WA_TransparentForMouseEvents)
        self.update_dot.hide()
        nav.addLayout(self.settings_row)
        nav.addSpacing(10)
        nav.addWidget(rule())
        nav.addSpacing(12)
        self.connection = label("", "sideValue")
        self.address = label("", "small")
        self.transport = label("", "small")
        self.transport.setVisible(False)
        self.status = label()
        self.status.setFixedSize(8, 8)
        self.service = tool("server", "服务连接", lambda: self.navigate.emit(3), 34)
        self.service.setProperty("glyphSize", 20)
        self.endpoint = QVBoxLayout()
        self.endpoint.setSpacing(3)
        self.status_row = row(self.status, self.connection, gap=6)
        self.endpoint.addLayout(self.status_row)
        self.endpoint.addWidget(self.address)
        self.endpoint.addWidget(self.transport)
        self.footer = row(self.service, self.endpoint, gap=5)
        nav.addLayout(self.footer)
        self.set_compact(False)

    def set_compact(self, compact):
        if self.compact == compact:
            return
        self.compact = compact
        self.setFixedWidth(76 if compact else 222)
        self.layout_root.setContentsMargins(15, 27, 15, 23)
        self.wordmark.setVisible(not compact)
        self.brand.setContentsMargins(7 if compact else 11, 0, 0, 0)
        for b, (name, _) in zip(self.nav, PAGES):
            b.setText("" if compact else "   " + name)
            b.setToolTip(name if compact else "")
        self.group_label.setVisible(not compact and bool(self.group_list))
        self.theme.setVisible(not compact)
        self.service.setVisible(not compact)
        self.address.setVisible(not compact)
        self.connection.setVisible(not compact)
        self._transport()
        if self.groups.widget():
            self.groups.widget().setVisible(not compact)
        self.footer.setContentsMargins(0 if compact else 1, 0, 0, 0)
        self.endpoint.setAlignment(self.status_row, Qt.AlignHCenter if compact else Qt.AlignLeft)
        self.groups.setVerticalScrollBarPolicy(
            Qt.ScrollBarAlwaysOff if compact else Qt.ScrollBarAsNeeded
        )

    def set_active(self, index, group):
        show_group = not self.compact and index == 1 and group in self.group_list
        for i, b in enumerate(self.nav):
            b.setChecked(index == i and not show_group)
            refresh_glyph(b)
        for key, b in self.group_list.items():
            b.setChecked(index == 1 and key == group)

    def update_groups(self, accounts):
        counts = Counter(a.group_name for a in accounts)
        if counts == self.counts:
            return
        self.counts = counts
        self.group_list = {}
        column = QWidget()
        layout = QVBoxLayout(column)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(3)
        for name, count in sorted(counts.items(), key=lambda group: (not group[0], group[0].lower())):
            b = GroupButton(name or "未分组", count)
            b.clicked.connect(lambda checked=False, value=name: self.pick_group.emit(value))
            self.group_list[name] = b
            layout.addWidget(b)
        layout.addStretch()
        self.groups.setWidget(column)
        column.setAutoFillBackground(False)
        column.setVisible(not self.compact)
        self.group_label.setVisible(not self.compact and bool(self.group_list))

    def update_status(self, server, version, dark):
        c = colors()
        name = CPAMP if server.endswith(CPAMP_BRIDGE) else service_name(version)
        status = name + " 已连接" if version else (name + " 未连接" if server else "尚未配置连接")
        server = server.removesuffix(CPAMP_BRIDGE)
        self.connection.setText(status)
        addr = server.split("://", 1)[-1] if server else "前往系统设置"
        self.address.setText(self.address.fontMetrics().elidedText(addr, Qt.ElideMiddle, 145))
        self.address.setToolTip(server)
        http = server.startswith("http://")
        self.transport.setProperty("protocol", "HTTP" if http else "HTTPS" if server else "")
        self.transport.setStyleSheet(f"color:{c.warning}" if http else "")
        self._transport()
        self.status.setStyleSheet(f"background:{'#24b288' if version else c.faint};border-radius:4px")
        self.status.setToolTip(status)
        self.service.setToolTip("连接设置 · " + status)
        self.theme.setProperty("glyph", "sun" if dark else "moon")
        tip = "切换到浅色" if dark else "切换到深色"
        self.theme.setToolTip(tip)
        self.theme.setAccessibleName(tip)
        refresh_glyph(self.theme)

    def _transport(self):
        protocol = self.transport.property("protocol") or ""
        detail = "HTTP · 未加密" if protocol == "HTTP" else protocol
        self.transport.setText(protocol if self.compact else detail)
        self.transport.setToolTip(detail)
        self.transport.setAlignment(Qt.AlignCenter if self.compact else Qt.AlignLeft)
        self.transport.setVisible(bool(protocol))
