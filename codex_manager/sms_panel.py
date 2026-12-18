"""Independent channel credentials and on-demand balance checks in settings."""

from PySide6.QtCore import QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtNetwork import QNetworkAccessManager, QNetworkReply, QNetworkRequest
from PySide6.QtWidgets import QFrame, QLineEdit, QVBoxLayout, QWidget

from .api import Problem
from .dialogs import confirm
from .sms import MAX_RESPONSE, Channel
from .style import button, label, row, rule
from .windows import read_key, store_key


class ChannelRow(QWidget):
    def __init__(self, channel: Channel, network: QNetworkAccessManager):
        super().__init__()
        self.channel = channel
        self.network = network
        self.reply = None
        self.saved = False
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(7)
        title = label(channel.value, "strong")
        title.setFixedWidth(98)
        self.state = label("", "small")
        heading = QVBoxLayout()
        heading.setSpacing(2)
        heading.addWidget(title)
        heading.addWidget(self.state)
        self.key = QLineEdit()
        self.key.setEchoMode(QLineEdit.Password)
        self.key.setAccessibleName(f"{channel.value} {channel.credential}")
        title.setBuddy(self.key)
        self.check = button("查询余额", self.query, "sync")
        self.check.setToolTip("使用当前输入测试连接，留空时使用已存密钥")
        self.save = button("保存密钥", self.save_key)
        self.clear = button("清除", self.clear_key, kind="flat")
        docs = button("文档", self.open_docs, "arrow", "flat")
        for control in (self.check, self.save, self.clear, docs):
            control.setAccessibleName(f"{channel.value} {control.text()}")
        fields = row(heading, self.key, self.check, self.save, self.clear, docs)
        fields.setStretch(1, 1)
        layout.addLayout(fields)
        self.result = label()
        self.result.setWordWrap(True)
        layout.addWidget(self.result)
        self.key.textChanged.connect(self.edited)
        self.key.returnPressed.connect(self.query)
        self.edited()

    def load(self):
        try:
            self.saved = bool(read_key(self.channel.value, namespace="SMS"))
        except Problem as exc:
            self.state.setText("读取失败")
            self.show_result(str(exc), error=True)
            return
        self.edited()

    def edited(self):
        self.abort()
        self.result.hide()
        draft = bool(self.key.text())
        if draft:
            self.state.setText("待替换" if self.saved else "未保存")
        else:
            self.state.setText("已保存" if self.saved else "未配置")
        name = self.channel.credential
        self.key.setPlaceholderText(f"输入新 {name} 可替换" if self.saved else f"输入 {name}")
        self.clear.setText("撤销" if draft else "清除")
        self.clear.setAccessibleName(f"{self.channel.value} {self.clear.text()}")
        self.save.setEnabled(draft)
        self.check.setEnabled(draft or self.saved)
        self.clear.setEnabled(draft or self.saved)

    def show_result(self, text, *, error=False):
        self.result.setObjectName("danger" if error else "success")
        self.result.style().unpolish(self.result)
        self.result.style().polish(self.result)
        self.result.setText(text)
        self.result.show()

    def open_docs(self):
        if not QDesktopServices.openUrl(QUrl(self.channel.docs)):
            self.show_result("无法打开渠道文档，请检查默认浏览器。", error=True)

    def save_key(self):
        try:
            key = self.channel.validate(self.key.text())
            store_key(self.channel.value, key, namespace="SMS")
        except Problem as exc:
            self.show_result(str(exc), error=True)
            return
        self.saved = True
        self.key.setText("")

    def clear_key(self):
        if self.key.text():
            self.key.setText("")
            return
        if not confirm(
            self, "清除渠道密钥", f"从 Windows 凭据管理器移除 {self.channel.value} 的密钥？"
        ):
            return
        try:
            store_key(self.channel.value, "", namespace="SMS")
        except Problem as exc:
            self.show_result(str(exc), error=True)
            return
        self.saved = False
        self.edited()

    def query(self):
        if not self.check.isEnabled():
            return
        try:
            key = self.key.text() or read_key(self.channel.value, namespace="SMS")
            request = self.channel.balance_request(key)
        except Problem as exc:
            self.show_result(str(exc), error=True)
            return
        self.result.hide()
        self.check.setEnabled(False)
        self.check.setText("查询中…")
        self.reply = reply = self.network.get(request)
        reply.setReadBufferSize(MAX_RESPONSE + 1)
        reply.readyRead.connect(self.check_size)
        reply.finished.connect(self.finish)

    def check_size(self):
        if self.reply and self.reply.bytesAvailable() > MAX_RESPONSE:
            self.abort()
            self.show_result("渠道响应过大，请稍后重试。", error=True)

    def finish(self):
        reply = self.reply
        if reply is None or reply is not self.sender():
            return
        self.reply = None
        reply.deleteLater()
        self.check.setText("查询余额")
        self.check.setEnabled(True)
        status = reply.attribute(QNetworkRequest.Attribute.HttpStatusCodeAttribute)
        try:
            if reply.error() == QNetworkReply.NetworkError.TimeoutError:
                raise Problem("查询超时，请稍后重试。")
            if not status or (status == 200 and reply.error() != QNetworkReply.NetworkError.NoError):
                raise Problem("连接失败，请检查网络或稍后重试。")
            amount = self.channel.balance(status, bytes(reply.readAll()))
        except Problem as exc:
            self.show_result(str(exc), error=True)
            return
        self.show_result(f"连接成功  ·  可用余额 {amount}")

    def abort(self):
        if self.reply is not None:
            reply, self.reply = self.reply, None
            reply.abort()
            reply.deleteLater()
            self.check.setText("查询余额")
            self.check.setEnabled(True)


class SmsPanel(QFrame):
    def __init__(self):
        super().__init__()
        self.setObjectName("card")
        layout = QVBoxLayout(self)
        layout.setContentsMargins(23, 17, 23, 17)
        layout.setSpacing(15)
        layout.addLayout(
            row(label("接码渠道", "section"), None, label("短信验证请在原浏览器窗口完成", "small"))
        )
        hint = label("各渠道的密钥单独保存到 Windows 凭据管理器。可先查询余额测试连接。", "muted")
        hint.setWordWrap(True)
        layout.addWidget(hint)
        network = QNetworkAccessManager(self)
        self.channels = {channel: ChannelRow(channel, network) for channel in Channel}
        for entry in self.channels.values():
            layout.addWidget(rule())
            layout.addWidget(entry)

    def load(self):
        for entry in self.channels.values():
            entry.load()

    def shutdown(self):
        for entry in self.channels.values():
            entry.abort()
            entry.key.setText("")
