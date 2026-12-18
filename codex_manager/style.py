"""Visual system for the Windows desktop. All sizes are device-independent pixels."""

from dataclasses import dataclass
from functools import lru_cache

from PySide6.QtCore import QRect, QRectF, QSize, Qt
from PySide6.QtGui import (
    QColor,
    QFont,
    QFontDatabase,
    QFontMetrics,
    QIcon,
    QPainter,
    QPalette,
    QPen,
    QPixmap,
)
from PySide6.QtSvg import QSvgRenderer
from PySide6.QtWidgets import (
    QApplication,
    QCheckBox,
    QComboBox,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListView,
    QPushButton,
    QStyle,
    QStyleOptionComboBox,
    QVBoxLayout,
)

ICONS = {
    "home": '<rect x="3" y="3" width="7" height="9" rx="1.5"/><rect x="14" y="3" width="7" height="5" rx="1.5"/><rect x="3" y="16" width="7" height="5" rx="1.5"/><rect x="14" y="12" width="7" height="9" rx="1.5"/>',
    "users": '<circle cx="9" cy="8" r="3.7"/><path d="M2 20v-1.5C2 13 16 13 16 18.5V20 M16 4.5a3.7 3.7 0 0 1 0 7 M18 15q4 1 4 5"/>',
    "clock": '<circle cx="12" cy="12" r="9"/><path d="M12 7v5l3 2"/>',
    "history": '<path d="M3 4v5h5 M3 9a9 9 0 1 1 .8 8 M12 7v5l4 2"/>',
    "settings": '<path d="M3 7h4m4 0h10M3 17h10m4 0h4"/><circle cx="9" cy="7" r="2.5"/><circle cx="15" cy="17" r="2.5"/>',
    "check": '<circle cx="12" cy="12" r="9"/><path d="m8 12 3 3 5-6"/>',
    "alert": '<path d="M12 8v5m0 3v.4"/><path d="M10.2 4.3Q12 1 13.8 4.3L22 18q1.4 3-2 3H4q-3.4 0-2-3z"/>',
    "import": '<path d="M12 3v12m-5-5 5 5 5-5M3 16v3q0 2 2 2h14q2 0 2-2v-3"/>',
    "sync": '<path d="M20 3v6h-6M4 21v-6h6M4 9a8.5 8.5 0 0 1 16 0M20 15a8.5 8.5 0 0 1-16 0"/>',
    "link": '<path d="m8 10-3 3a4.4 4.4 0 0 0 6 6l3-3m2-2 3-3a4.4 4.4 0 0 0-6-6l-3 3m-2 8 8-8"/>',
    "open": '<rect x="2.5" y="4" width="19" height="16" rx="2"/><path d="M3 9h18M6 6.5h.2m3 0h.2"/>',
    "plus": '<path d="M12 4v16M4 12h16"/>',
    "edit": '<path d="m4 15-1 6 6-1L21 8l-5-5Z M13 6l5 5"/>',
    "trash": '<path d="M3 6h18M9 3h6M5 6l1 15h12l1-15M10 10v7m4-7v7"/>',
    "folder": '<path d="M3 19V5q0-1 1-1h6l2 3h8q1 0 1 1v11q0 1-1 1H4q-1 0-1-1ZM3 11h18"/>',
    "paste": '<rect x="5" y="5" width="14" height="16" rx="2"/><rect x="9" y="3" width="6" height="4" rx="1"/><path d="M9 12h6m-6 4h4"/>',
    "server": '<rect x="3" y="4" width="18" height="6" rx="2"/><rect x="3" y="14" width="18" height="6" rx="2"/><path d="M7 7h1m-1 10h1"/>',
    "logo": '<path fill="#807CFF" stroke="none" d="M1 7.8q0-.9 1-1.5L10.9 1a2.3 2.3 0 0 1 2.2 0L22 6.3q2 1.5 0 2.7l-8.9 5.2a2.3 2.3 0 0 1-2.2 0L2 9q-1-.5-1-1.2Z"/><path fill="#5249EB" stroke="none" d="m1.8 10.7 9.1 5.2a2.2 2.2 0 0 0 2.2 0l9.1-5.2q1.6 1.3 0 2.5l-9.1 5.4a2.3 2.3 0 0 1-2.2 0l-9.1-5.4q-1.6-1.2 0-2.5Z"/><path fill="#4139C9" stroke="none" d="m1.8 15.2 9.1 5.2a2.2 2.2 0 0 0 2.2 0l9.1-5.2q1.6 1.3 0 2.5l-9.1 5.4a2.3 2.3 0 0 1-2.2 0l-9.1-5.4q-1.6-1.2 0-2.5Z"/><path stroke="#fff" stroke-width="1.5" d="m7.5 7.5 2.4-1.4 2.4 1.4m.7 2 3.5-2"/>',
    "tick": '<path d="m5 12 4.5 4.5L19 7" stroke-width="2.8"/>',
    "chevron": '<path d="m9 5 7 7-7 7"/>',
    "down": '<path d="m6 9 6 6 6-6" stroke-width="2.1"/>',
    "right": '<path d="M4 12h16m-6-6 6 6-6 6"/>',
    "arrow": '<path d="M6 18 18 6M7 6h11v11" stroke-width="2"/>',
    "sun": '<circle cx="12" cy="12" r="4.25"/><path d="M12 2v2m0 16v2M2 12h2m16 0h2M5 5l1.4 1.4m11.2 11.2L19 19M5 19l1.4-1.4M17.6 6.4 19 5"/>',
    "moon": '<path d="M20.8 13.8A9 9 0 0 1 10.2 3.2 9 9 0 1 0 20.8 13.8Z"/>',
    "monitor": '<rect x="2" y="3.5" width="20" height="13.5" rx="2.25"/><path d="M12 17v3.5M8 20.5h8"/>',
    "search": '<circle cx="10.5" cy="10.5" r="7.1"/><path d="m16 16 5 5"/>',
    "close": '<path d="m6 6 12 12M18 6 6 18"/>',
    "more": '<path d="M5 12h.01 M12 12h.01 M19 12h.01" stroke-width="3.3"/>',
    "key": '<circle cx="8" cy="15.5" r="5"/><path d="M11.6 12 21 2.6m-4 4 3 3-2 2m-12 5h.1"/>',
    "inbox": '<path d="M3 12 6 5h12l3 7v7H3ZM3 12h5l2 3h4l2-3h5"/>',
    "filter": '<path d="M3 6h18M6 12h12M9 18h6"/>',
    "panel": '<rect x="3" y="4" width="18" height="16" rx="3"/><path d="M10 4v16"/>',
    "shield": '<path d="m12 2 8 3v6q0 6-8 11-8-5-8-11V5Z"/><path d="m9 12 2 2 4-4"/>',
    "file": '<path d="M14 2H6q-2 0-2 2v16q0 2 2 2h12q2 0 2-2V8Zm0 0v6h6M8 12h8m-8 4h5"/>',
    "plug": '<path d="M8 7v-5m8 5v-5M5 7h14v3a7 7 0 0 1-14 0ZM12 17v5"/>',
    "gear": '<path d="M9.5 4.5 10 2h4l.5 2.5 2.6 1.4 2.3-.6 2 3.4-1.8 1.8v3l1.8 1.8-2 3.4-2.3-.6-2.6 1.4L14 22h-4l-.5-2.5-2.6-1.4-2.3.6-2-3.4 1.8-1.8v-3L2.6 8.7l2-3.4 2.3.6Z"/><circle cx="12" cy="12" r="3.1"/>',
}


@dataclass(frozen=True)
class Colors:
    base: str
    side: str
    ink: str
    text: str
    muted: str
    faint: str
    line: str
    soft: str
    hover: str
    tint: str
    accent: str
    primary: str
    active: str
    good: str
    good_bg: str
    warning: str
    warning_bg: str
    danger: str
    danger_bg: str


LIGHT = Colors(
    "#ffffff",
    "#f7f8fb",
    "#171a29",
    "#393e50",
    "#656b80",
    "#81889b",
    "#e4e6ee",
    "#f7f8fb",
    "#f2f3f8",
    "#ececff",
    "#5048dc",
    "#584dea",
    "#493ed8",
    "#087859",
    "#e3f7ef",
    "#9d5a06",
    "#fff4dc",
    "#be404c",
    "#ffebee",
)
DARK = Colors(
    "#17181e",
    "#121318",
    "#f1f2fa",
    "#d7daea",
    "#a1a6ba",
    "#898fa5",
    "#30323d",
    "#20222b",
    "#292b36",
    "#302e52",
    "#afa9ff",
    "#6458ef",
    "#736afa",
    "#68ddba",
    "#193932",
    "#ffd081",
    "#41331e",
    "#ff909d",
    "#442630",
)


def colors() -> Colors:
    return DARK if QApplication.instance().property("dark") else LIGHT


@lru_cache(maxsize=1)
def families():
    available = set(QFontDatabase.families())
    return [
        face
        for face in ("Segoe UI Variable Text", "Segoe UI", "Noto Sans SC", "Microsoft YaHei UI")
        if face in available
    ]


def typeface(px, weight=QFont.Weight.Normal):
    f = QFont(families())
    f.setPixelSize(px)
    f.setWeight(weight)
    f.setHintingPreference(QFont.PreferNoHinting)
    return f


WRAP = Qt.AlignLeft | Qt.AlignVCenter | Qt.TextWrapAnywhere


def wrapped_height(font, width, text):
    return QFontMetrics(font).boundingRect(QRect(0, 0, max(1, width), 10000), WRAP, text).height()


@lru_cache(maxsize=180)
def icon(name, color="#656b80", size=18):
    svg = (
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" fill="none" '
        f'stroke="{color}" stroke-width="1.75" stroke-linecap="round" stroke-linejoin="round">'
        f"{ICONS[name]}</svg>"
    )
    pix = QPixmap(size * 2, size * 2)
    pix.fill(Qt.transparent)
    with QPainter(pix) as painter:
        QSvgRenderer(svg.encode()).render(painter)
    pix.setDevicePixelRatio(2)
    return QIcon(pix)


def label(text="", role=""):
    item = QLabel(text)
    item.setTextFormat(Qt.PlainText)
    item.setObjectName(role)
    return item


def refresh_glyph(widget):
    c = colors()
    name = widget.property("glyph")
    role = widget.objectName()
    size = widget.property("glyphSize") or 17
    tone = widget.property("tone")
    if not name:
        return
    if not tone:
        tone = {"primary": "white", "delete": "danger", "flat": "accent"}.get(role, "muted")
        if role in {"nav", "segment"} and widget.isChecked():
            tone = "accent"
    ink = "#ffffff" if tone == "white" else getattr(c, tone)
    image = icon(name, ink, size)
    if isinstance(widget, QLabel):
        widget.setPixmap(image.pixmap(QSize(size, size), widget.devicePixelRatioF()))
    else:
        widget.setIconSize(QSize(size, size))
        widget.setIcon(image)


def glyph_label(name, size=18, tone="muted", role=""):
    widget = label("", role)
    widget.setAlignment(Qt.AlignCenter)
    widget.setProperty("glyph", name)
    widget.setProperty("glyphSize", size)
    widget.setProperty("tone", tone)
    refresh_glyph(widget)
    return widget


def button(text, slot=None, glyph=None, kind=""):
    b = QPushButton(text)
    b.setObjectName(kind)
    b.setCursor(Qt.PointingHandCursor)
    b.setAutoDefault(False)
    if glyph:
        b.setProperty("glyph", glyph)
        refresh_glyph(b)
    if slot:
        b.clicked.connect(slot)
    return b


def tool(name, tip, slot, size=32):
    b = button("", slot, name, "tool")
    b.setAccessibleName(tip)
    b.setToolTip(tip)
    b.setFixedSize(size, size)
    return b


def row(*items, gap=10):
    layout = QHBoxLayout()
    layout.setSpacing(gap)
    layout.setContentsMargins(0, 0, 0, 0)
    for item in items:
        if item is None:
            layout.addStretch()
        elif isinstance(item, (QHBoxLayout, QVBoxLayout)):
            layout.addLayout(item)
        else:
            layout.addWidget(item)
    return layout


def card(padding=20, gap=12, role="card"):
    panel = QFrame()
    panel.setObjectName(role)
    layout = QVBoxLayout(panel)
    layout.setContentsMargins(padding, padding, padding, padding)
    layout.setSpacing(gap)
    return panel, layout


def rule():
    line = QFrame()
    line.setObjectName("rule")
    line.setFixedHeight(1)
    return line


class Combo(QComboBox):
    def __init__(self, values=()):
        super().__init__()
        self.setView(QListView())
        self.setCursor(Qt.PointingHandCursor)
        self.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
        self.setMinimumContentsLength(4)
        self.addItems(values)
        self.currentTextChanged.connect(self.setToolTip)

    def paintEvent(self, event):
        super().paintEvent(event)
        with QPainter(self) as p:
            icon("down", colors().muted, 15).paint(
                p, self.width() - 26, (self.height() - 15) // 2, 15, 15
            )


class GroupCombo(Combo):
    """Fit the active name and size the popup independently of the filter bar."""

    def fit(self, available):
        text = self.currentText()
        width = min(max(143, self.fontMetrics().horizontalAdvance(text) + 46), max(143, available))
        self.setFixedSize(width, max(38, wrapped_height(self.font(), width - 44, text) + 16))
        self.setToolTip(text)

    def showPopup(self):
        fm = self.view().fontMetrics()
        longest = max((fm.horizontalAdvance(self.itemText(i)) for i in range(self.count())), default=0)
        self.view().setMinimumWidth(max(self.width(), longest + 54))
        super().showPopup()

    def paintEvent(self, event):
        opt = QStyleOptionComboBox()
        self.initStyleOption(opt)
        opt.currentText = ""
        with QPainter(self) as p:
            self.style().drawComplexControl(QStyle.CC_ComboBox, opt, p, self)
            p.setPen(QColor(colors().ink))
            p.drawText(self.rect().adjusted(12, 0, -32, 0), WRAP, self.currentText())
            icon("down", colors().muted, 15).paint(
                p, self.width() - 26, (self.height() - 15) // 2, 15, 15
            )


class Search(QLineEdit):
    def __init__(self, placeholder):
        super().__init__()
        self.setTextMargins(23, 0, 0, 0)
        self.setPlaceholderText(placeholder)
        self.setAccessibleName(placeholder)
        self.setClearButtonEnabled(True)
        self.setMaxLength(150)
        self.setMinimumWidth(150)
        self.setToolTip("搜索  Ctrl+F")

    def paintEvent(self, event):
        super().paintEvent(event)
        with QPainter(self) as p:
            icon("search", colors().muted, 17).paint(p, 11, (self.height() - 17) // 2, 17, 17)


class CheckBox(QCheckBox):
    def __init__(self, text):
        super().__init__(text)
        self.setCursor(Qt.PointingHandCursor)

    def paintEvent(self, event):
        super().paintEvent(event)
        with QPainter(self) as p:
            draw_box(p, 1, (self.height() - 16) // 2, self.isChecked())


def draw_box(p, x, y, checked, partial=False):
    c = colors()
    p.save()
    p.setRenderHint(QPainter.Antialiasing)
    p.setPen(QPen(QColor(c.primary if checked or partial else c.faint), 1))
    p.setBrush(QColor(c.primary if checked or partial else c.base))
    p.drawRoundedRect(QRectF(x + 0.5, y + 0.5, 15, 15), 4, 4)
    if partial:
        p.setPen(QPen(Qt.white, 1.8))
        p.drawLine(x + 4, y + 8, x + 12, y + 8)
    elif checked:
        icon("tick", "#ffffff", 14).paint(p, x + 1, y + 1, 14, 14)
    p.restore()


def apply_theme(dark: bool):
    app = QApplication.instance()
    app.setProperty("dark", dark)
    c = colors()
    palette = app.style().standardPalette()
    for key, val in (
        (QPalette.Window, c.base),
        (QPalette.Base, c.base),
        (QPalette.Text, c.ink),
        (QPalette.WindowText, c.ink),
        (QPalette.Button, c.base),
        (QPalette.ButtonText, c.ink),
        (QPalette.Highlight, c.primary),
        (QPalette.HighlightedText, "#ffffff"),
        (QPalette.PlaceholderText, c.faint),
        (QPalette.ToolTipBase, c.ink),
        (QPalette.ToolTipText, c.base),
    ):
        palette.setColor(key, QColor(val))
    app.setPalette(palette)
    app.setFont(typeface(14))
    app.setStyleSheet(f"""
    QWidget {{color:{c.ink};font-size:14px;}}
    QMainWindow, QDialog, QMessageBox, QWidget#body {{background:{c.base};}}
    QFrame#card {{background:{c.base}; border:1px solid {c.line}; border-radius:15px;}}
    QFrame#rule {{background:{c.line};border:none;}}
    QFrame#side {{background:{c.side};border-right:1px solid {c.line};}}
    QFrame#tray {{background:{c.soft};border:none;border-radius:9px;}}
    QLabel {{background:transparent;border:none;}}
    QLabel#title {{font-size:26px;font-weight:700;}}
    QLabel#section {{font-size:17px;font-weight:600;}}
    QLabel#strong {{font-weight:600;}}
    QLabel#brand {{font-size:17px;font-weight:700;}}
    QLabel#muted, QCheckBox {{color:{c.muted};font-size:13px;}}
    QLabel#importPreview {{color:{c.muted};font-size:13px;background:{c.soft};border-radius:10px;}}
    QLabel#small {{color:{c.muted};font-size:12px;}}
    QLabel#eyebrow {{color:{c.muted};font-weight:500;font-size:12px;}}
    QLabel#sideValue {{color:{c.text};font-weight:600;font-size:13px;}}
    QLabel#num {{font-size:47px;font-weight:600;}}
    QLabel#metric {{font-size:26px;font-weight:600;}}
    QLabel#counter {{background:{c.soft};color:{c.muted};border-radius:7px;padding:3px 9px;font-weight:600;font-size:13px;}}
    QLabel#stepIcon {{background:{c.tint};border-radius:11px;}}
    QLabel#doneIcon {{background:{c.good_bg};border-radius:11px;}}
    QLabel#success {{color:{c.good};font-size:13px;font-weight:600;}}
    QLabel#danger {{color:{c.danger};font-size:13px;}}
    QLabel#warning {{color:{c.warning};background:{c.warning_bg};padding:9px 12px;border-radius:8px;font-size:13px;}}
    QLabel#notice {{color:{c.accent};background:{c.tint};padding:9px 14px;border-radius:9px;font-size:13px;}}
    QLabel#notice[error="true"] {{color:{c.danger};background:{c.danger_bg};}}
    QPushButton {{background:{c.base};color:{c.text};border:1px solid {c.line};padding:8px 14px;
      min-height:20px;border-radius:9px;font-size:13px;font-weight:500;}}
    QPushButton:hover {{background:{c.soft};border-color:{c.faint};}}
    QPushButton#drop,QPushButton#paste {{min-height:36px;}}
    QPushButton#drop {{border:1px dashed {c.faint};background:{c.soft};color:{c.accent};}}
    QPushButton#drop:hover,QPushButton#drop[dragging="true"] {{border-color:{c.accent};background:{c.tint};}}
    QPushButton:pressed {{background:{c.tint};}}
    QPushButton#primary {{background:{c.primary};color:white;border:1px solid {c.primary};font-weight:600;}}
    QPushButton#primary:hover {{background:{c.active};border-color:{c.active};}}
    QPushButton#primary:pressed {{background:#3f36c3;}}
    QPushButton#delete {{color:{c.danger};}}
    QPushButton#flat,QPushButton#tool,QPushButton#subtle {{background:transparent;border:1px solid transparent;color:{c.muted};padding:5px 8px;min-height:18px;}}
    QPushButton#flat {{color:{c.accent};}}
    QPushButton#subtle {{color:{c.text};}}
    QPushButton#tool {{padding:0;}}
    QPushButton#tool:hover,QPushButton#subtle:hover {{background:{c.hover};}}
    QPushButton#flat:hover {{background:{c.tint};}}
    QPushButton#nav, QPushButton#group {{background:transparent;border:none;border-radius:9px;color:{c.muted};
      text-align:left;font-size:14px;font-weight:500;padding:10px 12px;}}
    QPushButton#group {{font-size:13px;padding:7px 12px;}}
    QPushButton#nav:hover,QPushButton#group:hover {{background:{c.hover};color:{c.ink};}}
    QPushButton#nav:checked,QPushButton#group:checked {{background:{c.tint};color:{c.accent};font-weight:600;}}
    QPushButton#segment {{border:none;background:transparent;color:{c.muted};padding:6px 13px;border-radius:7px;}}
    QPushButton#segment:checked {{background:{c.base};color:{c.accent};}}
    QPushButton#metric {{padding:0;border:none;background:transparent;text-align:left;}}
    QPushButton#metric:hover,QPushButton#metric:focus {{background:rgba(110,104,235,0.085);}}
    QPushButton:disabled,QPushButton#primary:disabled,QPushButton#delete:disabled {{
        background:{c.soft}; color:{c.faint};border-color:{c.line};font-weight:400;}}
    QPushButton#flat:disabled {{background:transparent;color:{c.faint};border-color:transparent;}}
    QPushButton:focus {{border-color:{c.accent};}}
    QLineEdit,QComboBox,QPlainTextEdit {{border:1px solid {c.line};border-radius:9px;
        background:{c.base};padding:8px 11px;min-height:20px;font-size:13px;
        selection-background-color:{c.primary};selection-color:white;}}
    QComboBox {{padding-right:28px;}}
    QComboBox::drop-down {{border:none;width:0;}}
    QLineEdit:hover,QComboBox:hover,QPlainTextEdit:hover {{border-color:{c.faint};}}
    QLineEdit:focus,QComboBox:focus,QPlainTextEdit:focus {{border-color:{c.accent};}}
    QCheckBox {{spacing:8px;}}
    QCheckBox::indicator {{width:17px;height:17px;border:none;background:transparent;}}
    QComboBox QAbstractItemView,QMenu {{border:1px solid {c.line};padding:5px;background:{c.base};color:{c.ink};
        outline:none;selection-color:{c.accent};selection-background-color:{c.tint};}}
    QComboBox QAbstractItemView::item,QMenu::item {{padding:7px 11px;min-height:19px;border-radius:6px;}}
    QMenu::item {{padding:7px 22px 7px 10px;}}
    QMenu::item:selected,QComboBox QAbstractItemView::item:selected {{background:{c.tint};color:{c.accent};}}
    QMenu::item:disabled {{color:{c.faint};}}
    QMenu::separator {{height:1px;margin:4px 6px;background:{c.line};}}
    QTableWidget {{background:{c.base};border:none;outline:none;selection-color:{c.ink};selection-background-color:{c.tint};}}
    QHeaderView {{background:{c.soft};border:none;}}
    QHeaderView::section {{border:none;border-bottom:1px solid {c.line};background:{c.soft};color:{c.muted};
        height:39px;padding-left:12px;font-size:12px;font-weight:500;}}
    QListWidget {{background:{c.base};border:1px solid {c.line};border-radius:9px;padding:6px;outline:none;}}
    QListWidget::item {{padding:5px 9px;min-height:23px;border-radius:6px;}}
    QListWidget::item:selected {{background:{c.tint};color:{c.accent};}}
    QScrollArea {{background:transparent;border:none;}}
    QScrollBar:vertical {{width:8px;background:transparent;}}
    QScrollBar:horizontal {{height:8px;background:transparent;}}
    QScrollBar::handle {{background:{c.line};border-radius:4px;min-height:26px;min-width:26px;}}
    QScrollBar::handle:hover {{background:{c.faint};}}
    QScrollBar::add-line,QScrollBar::sub-line {{width:0;height:0;}}
    QScrollBar::add-page,QScrollBar::sub-page {{background:transparent;}}
    QProgressBar {{max-height:3px;background:{c.line};border:none;}}
    QProgressBar::chunk {{background:{c.primary};}}
    QToolTip {{background:{c.ink};color:{c.base};border:0;padding:5px 8px;font-size:12px;}}
    """)
    for widget in app.allWidgets():
        if widget.property("glyph"):
            refresh_glyph(widget)
