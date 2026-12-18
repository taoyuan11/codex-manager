"""Account overview, with shortcuts using the same filters as account management."""

from collections import Counter

from PySide6.QtCore import QRectF, Qt, Signal
from PySide6.QtGui import QColor, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import (
    QHBoxLayout,
    QPushButton,
    QSizePolicy,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from .artwork import EmptyArt, SummarySurface
from .directory import totals
from .style import DARK, button, card, colors, glyph_label, label, refresh_glyph, row, rule
from .tables import event_table, fill_events

STATUS_COLORS = ("#1cb18a", "#f1a43e", "#e9697e")
PLANS = ("#7163f3", "#38bda8", "#f3b25e", "#809bfa", "#b7bacc")


def empty_box(symbol, title, detail, cta=None):
    panel = QWidget()
    layout = QVBoxLayout(panel)
    layout.setContentsMargins(12, 8, 12, 8)
    layout.setSpacing(7)
    layout.addStretch()
    image = EmptyArt(symbol)
    layout.addWidget(image, 0, Qt.AlignCenter)
    layout.addWidget(label(title, "section"), 0, Qt.AlignCenter)
    tip = label(detail, "muted")
    tip.setWordWrap(True)
    tip.setAlignment(Qt.AlignCenter)
    layout.addWidget(tip)
    if cta:
        layout.addSpacing(7)
        layout.addWidget(cta, 0, Qt.AlignCenter)
    layout.addStretch()
    return panel


class Metric(QPushButton):
    def __init__(self, title, dot=None):
        super().__init__()
        self.setObjectName("metric")
        self.setCursor(Qt.PointingHandCursor)
        self.title = title
        self.setAccessibleName(title)
        self.setToolTip("查看" + title)
        body = QVBoxLayout(self)
        body.setContentsMargins(5, 0, 5, 0)
        body.setSpacing(0)
        name = label(title, "muted" if dot else "strong")
        arrow = glyph_label("arrow", 13, "faint")
        if dot:
            marker = label()
            marker.setFixedSize(8, 8)
            marker.setStyleSheet(f"background:{dot};border-radius:4px")
            body.addLayout(row(marker, name, None, gap=7))
        else:
            body.addLayout(row(name, arrow, None, gap=5))
        self.number = label("0", "metric" if dot else "num")
        body.addWidget(self.number)
        for i in self.findChildren(QWidget):
            i.setAttribute(Qt.WA_TransparentForMouseEvents)
        self.setMinimumWidth(95)
        self.setFixedHeight(60 if dot else 85)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)

    def set_number(self, value):
        self.number.setText(f"{value:,}")
        self.setAccessibleName(f"{self.title} {value}")

    def sizeHint(self):
        return self.layout().sizeHint()


class Distribution(QWidget):
    def __init__(self):
        super().__init__()
        self.setFixedHeight(7)
        self.values = ()

    def paintEvent(self, event):
        total = sum(self.values)
        with QPainter(self) as p:
            p.setRenderHint(QPainter.Antialiasing)
            clip = QPainterPath()
            clip.addRoundedRect(QRectF(self.rect()), 3.5, 3.5)
            p.setClipPath(clip)
            p.fillRect(self.rect(), QColor("#393a54" if colors() == DARK else "#e4e5f7"))
            if not total:
                return
            x = 0
            for value, tone in zip(self.values, STATUS_COLORS):
                if not value:
                    continue
                width = self.width() * value / total
                gap = min(2, width / 3) if x else 0
                p.fillRect(QRectF(x + gap, 0, width - gap, self.height()), QColor(tone))
                x += width


class Summary(SummarySurface):
    filter_requested = Signal(str)

    def __init__(self):
        super().__init__()
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self.setFixedHeight(228)
        layout = QHBoxLayout(self)
        layout.setContentsMargins(26, 16, 14, 16)
        content = QVBoxLayout()
        layout.addLayout(content, 56)
        layout.addStretch(44)
        content.setSpacing(10)
        self.metrics = [Metric("全部账号")]
        self.rate = label("", "muted")
        content.addLayout(row(self.metrics[0], None, self.rate))
        self.track = Distribution()
        line = row(self.track)
        line.setContentsMargins(5, 0, 0, 0)
        content.addLayout(line)
        items = row(gap=0)
        for title, tone in zip(("已授权", "待授权", "需要关注"), STATUS_COLORS):
            metric = Metric(title, tone)
            self.metrics.append(metric)
            items.addWidget(metric, 1)
        content.addLayout(items)
        for metric, key in zip(self.metrics, ("", "linked", "new", "warning")):
            metric.clicked.connect(lambda checked=False, state=key: self.filter_requested.emit(state))

    def update_counts(self, accounts):
        counts = totals(accounts)
        for metric, value in zip(self.metrics, counts):
            metric.set_number(value)
        self.track.values = counts[1:]
        self.track.update()
        self.rate.setText(f"授权率  {counts[1] / counts[0]:.0%}" if counts[0] else "")


class PlanRing(QWidget):
    def __init__(self):
        super().__init__()
        self.values = []
        self.setMinimumSize(112, 103)
        self.setMaximumHeight(178)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        layout = QVBoxLayout(self)
        layout.setSpacing(0)
        layout.setContentsMargins(0, 0, 0, 0)
        self.total = label("", "metric")
        layout.addStretch()
        layout.addWidget(self.total, 0, Qt.AlignCenter)
        layout.addWidget(label("已识别", "small"), 0, Qt.AlignCenter)
        layout.addStretch()

    def paintEvent(self, event):
        total = sum(self.values)
        if not total:
            return
        with QPainter(self) as p:
            p.setRenderHint(QPainter.Antialiasing)
            size = min(self.height(), self.width()) - 18
            rect = QRectF((self.width() - size) / 2, (self.height() - size) / 2, size, size)
            start = 90
            for value, tone in zip(self.values, PLANS):
                span = 360 * value / total
                gap = min(2.4, span * 0.25) if len(self.values) > 1 else 0
                p.setPen(QPen(QColor(tone), size * 0.105, Qt.SolidLine, Qt.FlatCap))
                p.drawArc(rect, round(16 * (start - gap / 2)), round(-16 * (span - gap)))
                start -= span


class PlanPanel(QWidget):
    def __init__(self):
        super().__init__()
        self.setMinimumWidth(245)
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        panel, layout = card(21, 10)
        outer.addWidget(panel)
        layout.addWidget(label("套餐分布", "section"))
        self.ring = PlanRing()
        layout.addWidget(self.ring, 1)
        self.legend = []
        for color in PLANS:
            dot = label()
            dot.setFixedSize(8, 8)
            dot.setStyleSheet(f"background:{color};border-radius:4px")
            title = label("", "muted")
            value = label("", "strong")
            pct = label("", "muted")
            pct.setFixedWidth(45)
            pct.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
            line = QWidget()
            line.setLayout(row(dot, title, None, value, pct))
            layout.addWidget(line)
            self.legend.append((line, title, value, pct))

    def refresh(self, accounts):
        plans = Counter(a.plan.title() for a in accounts if a.plan)
        items = plans.most_common()
        if len(items) > len(PLANS):
            items = items[:4] + [("其他", sum(v for _, v in items[4:]))]
        total = sum(plans.values())
        self.ring.values = [n for _, n in items]
        self.ring.total.setText(str(total))
        self.ring.update()
        for i, (line, title, value, pct) in enumerate(self.legend):
            line.setVisible(i < len(items))
            if i < len(items):
                name, n = items[i]
                title.setText(title.fontMetrics().elidedText(name, Qt.ElideRight, 95))
                title.setToolTip(name)
                value.setText(f"{n:,}")
                pct.setText(f"{n / total:.0%}")


class Overview(QWidget):
    filter_requested = Signal(str)
    import_requested = Signal()

    def __init__(self, navigate):
        super().__init__()
        body = QVBoxLayout(self)
        body.setContentsMargins(0, 0, 0, 0)
        body.setSpacing(24)
        self.summary = Summary()
        self.summary.filter_requested.connect(self.filter_requested)
        body.addWidget(self.summary)
        self.lower = QStackedWidget()
        body.addWidget(self.lower, 1)
        first = QWidget()
        steps = QVBoxLayout(first)
        steps.setContentsMargins(0, 0, 0, 0)
        steps.setSpacing(13)
        self.progress = label("", "muted")
        steps.addLayout(row(label("快速开始", "section"), None, self.progress))
        group, rows = card(0, 0)
        steps.addWidget(group)
        steps.addStretch()
        self.steps = []
        for idx, (name, info, glyph, action, slot) in enumerate(
            [
                (
                    "连接 CPAMP 或 CPA",
                    "填写管理地址和密钥，测试远程连接。",
                    "plug",
                    "设置连接",
                    lambda: navigate(3),
                ),
                (
                    "添加账号",
                    "从 TXT 文件、剪贴板或手动输入导入邮箱和登录凭据。",
                    "users",
                    "导入账号",
                    self.import_requested.emit,
                ),
                (
                    "在浏览器中授权",
                    "点击「浏览器授权」，已导入的密码和 2FA 会自动填写。",
                    "shield",
                    "前往账号管理",
                    lambda: navigate(1),
                ),
            ]
        ):
            if idx:
                rows.addWidget(rule())
            mark = glyph_label(glyph, 20, "accent", "stepIcon")
            mark.setFixedSize(40, 40)
            text = QVBoxLayout()
            text.setSpacing(5)
            text.addWidget(label(name, "strong"))
            text.addWidget(label(info, "muted"))
            link = button(action, slot, "chevron", "flat")
            if idx == 1:
                self.import_button = link
            link.setLayoutDirection(Qt.RightToLeft)
            link.setProperty("glyphSize", 14)
            line = row(mark, text, None, link, gap=8)
            text.setContentsMargins(7, 0, 0, 0)
            line.setContentsMargins(22, 18, 22, 18)
            rows.addLayout(line)
            self.steps.append((mark, link, glyph, action, line))
        self.lower.addWidget(first)
        main = QWidget()
        panels = row(gap=20)
        main.setLayout(panels)
        recent, layout = card(0, 0)
        top = row(
            label("最近授权", "section"),
            None,
            button("全部记录", lambda: navigate(2), "history", "flat"),
        )
        top.setContentsMargins(21, 12, 13, 12)
        layout.addLayout(top)
        layout.addWidget(rule())
        self.activity = QStackedWidget()
        self.activity.addWidget(
            empty_box(
                "clock",
                "暂无授权记录",
                "完成浏览器授权后，结果会显示在这里。",
                button("前往账号管理", lambda: navigate(1), "open"),
            )
        )
        self.recent = event_table(compact=True)
        self.activity.addWidget(self.recent)
        layout.addWidget(self.activity, 1)
        layout.setContentsMargins(6, 0, 6, 7)
        self.plans = PlanPanel()
        panels.addWidget(recent, 2)
        panels.addWidget(self.plans, 1)
        self.lower.addWidget(main)
        self.has_plans = False

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.update_layout()

    def update_layout(self):
        short = self.height() < 600
        self.summary.setFixedHeight(199 if short else 228)
        self.plans.setVisible(self.has_plans and self.width() >= 773 and self.height() >= 590)
        for *_, line in self.steps:
            pad = 11 if short else 18
            line.setContentsMargins(22, pad, 22, pad)

    def refresh(self, accounts, history, connected, configured):
        self.summary.update_counts(accounts)
        self.has_plans = any(a.plan for a in accounts)
        self.plans.refresh(accounts)
        self.update_layout()
        onboarding = not history and not any(a.remote_id for a in accounts)
        self.lower.setCurrentIndex(0 if onboarding else 1)
        self.activity.setCurrentIndex(1 if history else 0)
        fill_events(self.recent, history[:6])
        flags = (connected, bool(accounts), False)
        self.progress.setText(f"已完成 {sum(flags)} / 3 步")
        for index, (mark, link, glyph, action, _) in enumerate(self.steps):
            done = flags[index]
            mark.setProperty("glyph", "tick" if done else glyph)
            mark.setProperty("tone", "good" if done else "accent")
            mark.setObjectName("doneIcon" if done else "stepIcon")
            mark.style().unpolish(mark)
            mark.style().polish(mark)
            refresh_glyph(mark)
            link.setText("已完成" if done else ("检查连接" if index == 0 and configured else action))
            link.setVisible(not done)
