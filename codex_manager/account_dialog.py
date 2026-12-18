"""Read-only details for the selected account. The parent owns quota refresh jobs."""

import time
from math import ceil

from PySide6.QtCore import Qt
from PySide6.QtGui import QTextOption
from PySide6.QtWidgets import (
    QDialog,
    QGridLayout,
    QProgressBar,
    QScrollArea,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)

from .details import local_time
from .directory import STATUS, Account
from .style import button, card, colors, glyph_label, label, row, rule
from .tables import quota_color, state_colors


class WrappedValue(QTextEdit):
    """Selectable plain text that wraps even inside an unbroken name or email."""

    def __init__(self, text, heading=False):
        super().__init__()
        self.setReadOnly(True)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.setWordWrapMode(QTextOption.WrapAtWordBoundaryOrAnywhere)
        self.setMinimumWidth(1)
        font = "font-size:17px;font-weight:600;" if heading else ""
        self.setStyleSheet("QTextEdit {background:transparent;border:none;padding:0;" + font + "}")
        self.document().setDocumentMargin(0)
        self.document().documentLayout().documentSizeChanged.connect(self.fit)
        self.setPlainText(text)

    def fit(self, size):
        self.setFixedHeight(ceil(size.height()))


def value(text, role=""):
    field = label(text or "未提供", role if text else "muted")
    field.setTextInteractionFlags(Qt.TextSelectableByMouse)
    field.setWordWrap(True)
    field.setMinimumWidth(1)
    return field


def quota_section(account):
    details = account.details
    quota = details.quota
    panel, box = card(18, 13)
    indicators = []
    source = "主动查询" if quota.fetched else "远程记录"
    observed = f"{source}  {local_time(quota.observed_at)}" if quota.observed_at else ""
    box.addLayout(row(label("剩余额度", "strong"), None, label(observed, "small")))
    now = int(time.time())
    if details.quota_blocked or quota.reached:
        box.addWidget(label("当前额度受限，请留意重置时间。", "warning"))
    if not quota.available:
        text = (
            "暂无额度记录，可点击「刷新额度」查询。" if account.remote_id else "关联账号后可查询额度。"
        )
        box.addWidget(label(text, "muted"))
    for limit in quota.limits:
        amount = limit.display(now)
        stale = limit.stale(now)
        title = label(limit.title, "muted")
        title.setMinimumWidth(66)
        bar = QProgressBar()
        bar.setTextVisible(False)
        bar.setRange(0, 1000)
        bar.setValue(0 if stale else round((limit.remaining or 0) * 10))
        bar.setAccessibleName(f"{limit.title}剩余额度")
        percent = label(amount, "strong")
        percent.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        percent.setFixedWidth(59)
        indicators.append((bar, percent, None if stale else limit.remaining))
        reset = "重置时间未提供"
        if limit.reset_at:
            reset = ("重置时间已过  " if stale else "重置于  ") + local_time(limit.reset_at)
        date = label(reset, "small")
        date.setMinimumWidth(175)
        date.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        line = row(title, bar, percent, date, gap=10)
        line.setStretch(1, 1)
        box.addLayout(line)
    if quota.credits:
        box.addLayout(row(label("积分余额", "muted"), value(quota.credits, "strong"), None))
    return panel, indicators


class AccountDialog(QDialog):
    def __init__(self, parent, account: Account, configured: bool):
        super().__init__(parent)
        self.setWindowTitle("账号详情")
        self.setMinimumSize(550, 400)
        self.resize(630, min(680, self.screen().availableGeometry().height() - 60))
        layout = QVBoxLayout(self)
        layout.setContentsMargins(24, 22, 24, 20)
        layout.setSpacing(16)
        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        layout.addWidget(self.scroll, 1)
        layout.addWidget(rule())
        self.status = label("时间均为本地时间" if configured else "请先在系统设置中连接服务器", "muted")
        self.status.setWordWrap(True)
        self.query = button("刷新额度", glyph="sync")
        self.query.setEnabled(configured)
        footer = row(self.status, self.query, button("关闭", self.accept, kind="primary"))
        footer.setStretch(0, 1)
        layout.addLayout(footer)
        self.show_account(account)

    def update_theme(self):
        ink, fill = state_colors(self.chip.text())
        self.chip.setStyleSheet(
            f"background:{fill}; color:{ink}; font-size:12px; padding:4px 11px; border-radius:12px"
        )
        for bar, percent, remaining in self.indicators:
            ink = quota_color(remaining)
            bar.setStyleSheet(f"""
                QProgressBar {{ min-height:7px; max-height:7px; background:{colors().line}; border-radius:3px; }}
                QProgressBar::chunk {{ background:{ink}; border-radius:3px; }}
            """)
            percent.setStyleSheet(f"color:{ink}")

    def show_account(self, account):
        self.account = account
        details = account.details
        content = QWidget()
        body = QVBoxLayout(content)
        body.setSpacing(17)
        body.setContentsMargins(0, 1, 8, 2)
        self.chip = label(STATUS[account.state])
        heading = row(glyph_label("users", 22, "accent"), WrappedValue(account.email, True), self.chip)
        heading.setAlignment(self.chip, Qt.AlignVCenter)
        heading.setStretch(1, 1)
        body.addLayout(heading)
        quota, self.indicators = quota_section(account)
        body.addWidget(quota)
        self.update_theme()

        body.addWidget(label("订阅与授权", "strong"))
        times = QGridLayout()
        times.setHorizontalSpacing(16)
        times.setVerticalSpacing(12)

        def count(n):
            return f"{n:,}" if n is not None else ""

        fields = [
            ("账号套餐", account.plan.title()),
            ("订阅到期", local_time(details.subscription_until)),
            ("订阅开始", local_time(details.subscription_start)),
            ("令牌到期", local_time(details.token_expires_at)),
            ("最近授权", account.authorized_at),
            ("令牌刷新", local_time(details.last_refresh)),
            ("最近同步", account.synced_at),
            ("下次重试", local_time(details.next_retry)),
            ("成功请求", count(details.success)),
            ("失败请求", count(details.failed)),
        ]
        if not account.remote_id:
            fields = [("最近同步", account.synced_at or "尚未同步")]
        for i, (title, text) in enumerate(fields):
            column = (i % 2) * 2
            times.addWidget(label(title, "muted"), i // 2, column)
            times.addWidget(value(text), i // 2, column + 1)
        times.setColumnStretch(1, 1)
        times.setColumnStretch(3, 1)
        body.addLayout(times)
        body.addWidget(rule())
        body.addWidget(label("账号资料", "strong"))
        notes = QGridLayout()
        notes.setHorizontalSpacing(16)
        notes.setVerticalSpacing(12)
        for i, (title, text) in enumerate(
            (
                ("分组", account.group_name or "未分组"),
                ("标签", account.tags),
                ("备注", account.note),
                (
                    "登录凭据",
                    "已加密保存密码和 2FA 密钥" if account.has_credentials else "未保存",
                ),
            )
        ):
            caption = label(title, "muted")
            caption.setMinimumWidth(52)
            notes.addWidget(caption, i, 0, Qt.AlignTop)
            notes.addWidget(WrappedValue(text or "—"), i, 1)
        notes.setColumnStretch(1, 1)
        body.addLayout(notes)
        body.addStretch()
        self.scroll.setWidget(content)
        content.setAutoFillBackground(False)
