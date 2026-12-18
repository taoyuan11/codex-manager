"""Per-account actions with native QMenu hit testing, focus and keyboard navigation."""

from PySide6.QtCore import QPoint, QRect, QRectF, Qt
from PySide6.QtGui import QColor, QFont, QFontMetrics, QGuiApplication, QPainter, QPen
from PySide6.QtWidgets import QMenu

from .directory import STATUS, Account
from .style import DARK, colors, icon, typeface
from .tables import draw_avatar, state_colors, text_line


def authorization_label(account):
    return "重新授权" if account.remote_id else "浏览器授权"


class AccountMenu(QMenu):
    SHADOW = 18
    HEADER = 64

    def __init__(self, parent, account: Account):
        super().__init__(parent)
        self.account = account
        self.setAccessibleName(f"{account.email} 的操作")
        self.setWindowFlags(self.windowFlags() | Qt.FramelessWindowHint | Qt.NoDropShadowWindowHint)
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setAttribute(Qt.WA_NoMouseReplay)
        # Reserve space outside the action rectangles for the account identity and shadow.
        s = self.SHADOW
        self.setContentsMargins(s, s + self.HEADER, s, s)
        self.setStyleSheet("""
            QMenu { background:transparent; border:none; padding:7px; }
            QMenu::item { padding:9px 12px; }
            QMenu::separator { height:1px; margin:6px 0; }
        """)
        email_width = QFontMetrics(typeface(14, QFont.Medium)).horizontalAdvance(account.email)
        self.setFixedWidth(max(248, min(312, email_width + 76)) + 2 * s)

        self.add_entry("details", "查看详情", "panel")
        self.add_entry("edit", "编辑资料", "edit")
        self.add_entry("quota", "刷新额度", "sync")
        self.addSeparator()
        authorize = self.add_entry("authorize", authorization_label(account), "open")
        authorize.setEnabled(account.can_authorize)
        self.add_entry("link", "关联记录", "link")
        self.addSeparator()
        self.add_entry("remove", "移除本地账号", "trash")

    def add_entry(self, code, title, glyph):
        action = self.addAction(title)
        action.setData(code)
        action.setProperty("glyph", glyph)
        return action

    def position_for(self, anchor):
        screen = QGuiApplication.screenAt(anchor.center()) or self.screen()
        bounds = screen.availableGeometry()
        width, height = self.sizeHint().toTuple()
        x = anchor.right() + 1 - width + self.SHADOW
        if anchor.isNull():  # A context click opens beside the pointer.
            x = anchor.left() - self.SHADOW
        y = anchor.bottom() + 7 - self.SHADOW
        if y + height > bounds.bottom() + 1:
            y = anchor.top() - 6 - height + self.SHADOW
        return QPoint(
            max(bounds.left(), min(x, bounds.right() + 1 - width)),
            max(bounds.top(), min(y, bounds.bottom() + 1 - height)),
        )

    def paintEvent(self, event):
        c = colors()
        s = self.SHADOW
        panel = self.rect().adjusted(s, s, -s, -s)
        with QPainter(self) as p:
            p.setRenderHint(QPainter.Antialiasing)
            p.setPen(Qt.NoPen)
            for spread in range(13, 0, -1):
                alpha = (14 - spread) if c == DARK else (14 - spread) // 2
                p.setBrush(QColor(9, 12, 32, alpha))
                shadow = panel.adjusted(-spread, 5 - spread, spread, 5 + spread)
                p.drawRoundedRect(shadow, 14 + spread, 14 + spread)
            p.setPen(QPen(QColor(c.line), 1))
            p.setBrush(QColor(c.base))
            p.drawRoundedRect(QRectF(panel).adjusted(0.5, 0.5, -0.5, -0.5), 14, 14)
            self.draw_header(p, panel)
            for action in self.actions():
                rect = self.actionGeometry(action)
                if action.isSeparator():
                    p.fillRect(rect.x() + 8, rect.center().y(), rect.width() - 16, 1, QColor(c.line))
                else:
                    self.draw_entry(p, rect, action)

    def draw_header(self, p, panel):
        c = colors()
        account = self.account
        x, mid = panel.x() + 16, panel.y() + self.HEADER // 2
        draw_avatar(p, x, mid, account.email)
        line = QRect(x + 43, mid - 21, panel.width() - 75, 22)
        text_line(p, line, account.email, c.ink, 14, True, Qt.ElideMiddle)
        status = STATUS[account.state]
        ink, _ = state_colors(status)
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(ink))
        p.drawEllipse(line.x(), mid + 8, 6, 6)
        line.translate(11, 21)
        text_line(p, line, status, ink, 12)
        if account.plan:
            offset = p.fontMetrics().horizontalAdvance(status) + 8
            text_line(p, line.adjusted(offset, 0, -11, 0), "·  " + account.plan.title(), c.muted, 12)
        p.fillRect(x, panel.y() + self.HEADER, panel.width() - 32, 1, QColor(c.line))

    def draw_entry(self, p, rect, action):
        c = colors()
        remove = action.data() == "remove"
        ink, glyph = c.text, c.muted
        if not action.isEnabled():
            ink = glyph = c.faint
        elif action == self.activeAction():
            p.setPen(Qt.NoPen)
            p.setBrush(QColor(c.danger_bg if remove else c.tint))
            p.drawRoundedRect(rect, 8, 8)
            ink = glyph = c.danger if remove else c.accent
        elif remove:
            ink = glyph = c.danger
        mid = rect.center().y()
        icon(action.property("glyph"), glyph, 18).paint(p, rect.x() + 11, mid - 9, 18, 18)
        text_line(p, rect.adjusted(41, 0, -8, 0), action.text(), ink, 14)
        if action.data() == "authorize":
            if action.isEnabled():
                icon("arrow", glyph, 15).paint(p, rect.right() - 25, mid - 7, 15, 15)
            else:
                text_line(p, rect.adjusted(rect.width() - 62, 0, 0, 0), "需先关联", c.muted, 12)
