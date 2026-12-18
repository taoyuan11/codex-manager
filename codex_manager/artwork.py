"""Small vector illustrations drawn at the current display scale by Qt."""

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import (
    QColor,
    QLinearGradient,
    QPainter,
    QPainterPath,
    QPen,
    QRadialGradient,
    QTransform,
)
from PySide6.QtWidgets import QFrame, QWidget

from .style import DARK, colors, icon


def alpha(hex_color, opacity):
    color = QColor(hex_color)
    color.setAlphaF(opacity)
    return color


def shade(rect, start, end):
    grad = QLinearGradient(rect.topLeft(), rect.bottomRight())
    grad.setColorAt(0, QColor(start))
    grad.setColorAt(1, QColor(end))
    return grad


def _slab(p, y, top, front, depth, opacity=1.0):
    """A rounded square projected onto the same isometric plane as the node grid."""
    p.save()
    p.translate(0, y)
    p.setOpacity(opacity)
    square = QPainterPath()
    square.addRoundedRect(QRectF(-53, -53, 106, 106), 15, 15)
    path = QTransform(1, 0.52, -1, 0.52, 0, 0).map(square)
    bounds = path.boundingRect()
    p.setPen(Qt.NoPen)
    side = QLinearGradient(-98, 0, 98, 0)
    for stop, col in zip((0, 0.06, 0.48, 0.54, 0.94, 1), front):
        side.setColorAt(stop, QColor(col))
    wall = QPainterPath()
    wall.addRect(QRectF(bounds.left(), 0, bounds.width(), depth))
    p.fillPath(path.translated(0, depth).united(wall), side)
    p.setPen(QPen(alpha("#ffffff", 0.33), 1.1))
    p.setBrush(shade(bounds, *top))
    p.drawPath(path)
    p.restore()


def _stack(p, dark):
    # Soft shadow on the surface, with guides drawn beneath the translucent layers.
    p.save()
    p.translate(0, 68)
    p.scale(1, 0.42)
    shadow = QRadialGradient(0, 0, 132)
    shadow.setColorAt(0, alpha("#0f0926" if dark else "#5342e4", 0.44 if dark else 0.27))
    shadow.setColorAt(1, alpha("#5444cc", 0))
    p.setPen(Qt.NoPen)
    p.setBrush(shadow)
    p.drawEllipse(QPointF(), 132, 132)
    p.restore()
    glass = ("#514fa1", "#303572") if dark else ("#ffffff", "#c7caff")
    edge = (
        ("#554faa", "#625ead", "#54539a", "#423b8c", "#2c2b69", "#4c4ca0")
        if dark
        else ("#dedfff", "#f3f4ff", "#d1d3fc", "#adadfa", "#b6b8ff", "#dfdfff")
    )
    _slab(p, 24, glass, edge, 10, 0.74)
    _slab(
        p,
        -2,
        ("#8886ee", "#4747b1") if dark else ("#d4d6ff", "#979aff"),
        ("#9c9bff", "#b1b0ff", "#8584f9", "#6162dc", "#6f71e5", "#9494ff"),
        11,
        0.77,
    )
    _slab(
        p,
        -31,
        ("#a5a2ff", "#433ae5") if dark else ("#938bff", "#4335e5"),
        ("#625bec", "#7771ff", "#6256ee", "#4033bf", "#382eb6", "#5249df"),
        14,
    )
    # A recessed shield on the top face.
    p.save()
    p.translate(0, -30)
    p.scale(1.27, 0.78)
    shield = QPainterPath(QPointF(0, -31))
    shield.cubicTo(8, -25, 19, -22, 26, -21)
    shield.lineTo(26, -4)
    shield.cubicTo(26, 15, 11, 25, 0, 31)
    shield.cubicTo(-11, 25, -26, 15, -26, -4)
    shield.lineTo(-26, -21)
    shield.cubicTo(-19, -22, -8, -25, 0, -31)
    p.fillPath(shield.translated(0, 3), alpha("#29219e", 0.4))
    p.fillPath(shield, shade(shield.boundingRect(), "#ffffff", "#e3e1ff"))
    p.setPen(QPen(QColor("#594de5"), 5.5, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
    p.drawPolyline([QPointF(-11, -1), QPointF(-3, 8), QPointF(12, -10)])
    p.restore()


class SummarySurface(QFrame):
    def paintEvent(self, event):
        c = colors()
        dark = c == DARK
        box = QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        with QPainter(self) as p:
            p.setRenderHint(QPainter.Antialiasing)
            clip = QPainterPath()
            clip.addRoundedRect(box, 18, 18)
            p.setClipPath(clip)
            fill = QLinearGradient(0, 0, self.width(), self.height() / 3)
            for stop, col in (
                (0, "#21222d" if dark else "#f8f9ff"),
                (0.48, "#232438" if dark else "#f4f5ff"),
                (1, "#302e57" if dark else "#e7e7ff"),
            ):
                fill.setColorAt(stop, QColor(col))
            p.fillPath(clip, fill)
            p.save()
            scale = min(self.height() / 218, self.width() / 835, 1.4)
            p.translate(self.width() - max(150, self.width() * 0.207), self.height() * 0.49)
            p.scale(scale, scale)
            # Fine isometric traces and contact points, ending before the text.
            p.setPen(Qt.NoPen)
            for i in range(-14, 14):
                for j in range(-6, 7):
                    x, y = i * 20, j * 20
                    fade = min(1, max(0, (x + 245) / 150))
                    if fade:
                        p.setBrush(alpha(c.accent, 0.16 * fade))
                        p.drawEllipse(QPointF(x, y), 1.05, 1.05)
            for path in (
                [(-249, 37), (-182, 3), (-131, 3), (-79, -24)],
                [(-201, -111), (-145, -82), (-145, -65), (-68, -25)],
                [(-187, 126), (-187, 94), (-69, 33)],
                [(245, -68), (182, -35), (145, -35), (80, -1)],
                [(234, 68), (202, 51), (157, 51), (79, 10)],
                [(131, 123), (131, 84), (67, 51)],
            ):
                line = QLinearGradient(QPointF(*path[0]), QPointF(*path[-1]))
                line.setColorAt(0, alpha(c.accent, 0))
                line.setColorAt(0.55, alpha(c.accent, 0.29))
                line.setColorAt(1, alpha(c.accent, 0.17))
                p.setPen(QPen(line, 1.15))
                p.drawPolyline([QPointF(*pt) for pt in path])
                node = QPointF(*path[-2])
                p.setBrush(QColor("#a59bff" if dark else "#8d86fa"))
                p.setPen(QPen(QColor("#51497d" if dark else "#fcfbff"), 1.6))
                p.drawEllipse(node, 3.7, 3.7)
            _stack(p, dark)
            p.restore()
            p.setClipping(False)
            p.setPen(QPen(QColor("#383951" if dark else "#e3e5fa"), 1))
            p.setBrush(Qt.NoBrush)
            p.drawPath(clip)


class EmptyArt(QWidget):
    def __init__(self, symbol):
        super().__init__()
        self.symbol = symbol
        self.setFixedSize(150, 92)

    def paintEvent(self, event):
        c = colors()
        with QPainter(self) as p:
            p.setRenderHint(QPainter.Antialiasing)
            p.translate(75, 44)
            for sign in (-1, 1):
                p.save()
                p.translate(sign * 22, 0)
                p.rotate(sign * 16)
                p.setBrush(QColor(c.soft))
                p.setPen(QPen(QColor(c.line), 1.2))
                p.drawRoundedRect(QRectF(-25, -25, 50, 56), 9, 9)
                p.restore()
            p.setBrush(QColor(c.base))
            p.setPen(QPen(QColor(c.line), 1.2))
            p.drawRoundedRect(QRectF(-29, -34, 58, 66), 11, 11)
            p.setPen(Qt.NoPen)
            p.setBrush(QColor(c.tint))
            p.drawRoundedRect(QRectF(-16, -20, 32, 5), 2.5, 2.5)
            for y, width in ((-8, 25), (3, 18)):
                p.setBrush(QColor(c.line))
                p.drawRoundedRect(QRectF(-16, y, width, 4), 2, 2)
            p.setBrush(QColor(c.primary))
            p.setPen(QPen(QColor(c.base), 2.5))
            p.drawEllipse(QPointF(24, 21), 18, 18)
            icon(self.symbol, "#ffffff", 19).paint(p, 14, 11, 20, 20)
