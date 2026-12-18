from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtGui import QKeySequence, QShortcut
from PySide6.QtWidgets import (
    QApplication,
    QDialog,
    QFileDialog,
    QLineEdit,
    QListWidget,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QStackedWidget,
    QVBoxLayout,
)

from .directory import STATUS, Account, Credential, Preview, email_key, preview
from .style import Combo, button, glyph_label, label, refresh_glyph, row, rule


def confirm(parent, title, text):
    box = QDialog(parent)
    box.setWindowTitle("Codex Manager")
    box.setFixedWidth(446)
    layout = QVBoxLayout(box)
    layout.setSpacing(17)
    layout.setContentsMargins(25, 24, 25, 22)
    destructive = title == "移除本地账号"
    symbol = glyph_label(
        "trash" if destructive else "alert", 21, "danger" if destructive else "warning"
    )
    layout.addLayout(row(symbol, label(title, "section"), None))
    message = label(text, "muted")
    message.setWordWrap(True)
    message.setTextInteractionFlags(Qt.TextSelectableByMouse)
    layout.addWidget(message)
    layout.addSpacing(3)
    no = button("取消", box.reject)
    no.setDefault(True)
    yes = button(
        "确认移除" if destructive else "继续", box.accept, kind="delete" if destructive else "primary"
    )
    layout.addLayout(row(None, no, yes))
    accepted = box.exec() == QDialog.Accepted
    box.deleteLater()
    return accepted


def read_source(path: Path, existing):
    for encoding in ("utf-8-sig", "utf-16", "gb18030"):
        try:
            with path.open(encoding=encoding) as stream:
                return preview(stream, existing)
        except UnicodeError:
            continue
    raise ValueError("文件编码无法识别，请另存为 UTF-8。")


class _EmailInput(QLineEdit):
    def keyPressEvent(self, event):
        if event.matches(QKeySequence.Paste):
            self.parent().paste()
            return
        super().keyPressEvent(event)


class _FileDrop(QPushButton):
    def __init__(self, owner):
        super().__init__("  拖入 TXT 文件或点击选择", owner)
        self.setObjectName("drop")
        self.setAcceptDrops(True)
        self.setCursor(Qt.PointingHandCursor)
        self.setAutoDefault(False)
        self.setProperty("glyph", "file")
        self.setProperty("tone", "accent")
        refresh_glyph(self)
        self.clicked.connect(owner.load_file)
        self.accept_file = owner.import_file

    def highlight(self, active):
        self.setProperty("dragging", active)
        self.style().unpolish(self)
        self.style().polish(self)
        self.update()

    def dragEnterEvent(self, event):
        urls = event.mimeData().urls()
        if len(urls) == 1 and urls[0].isLocalFile() and urls[0].toLocalFile().lower().endswith(".txt"):
            self.highlight(True)
            event.acceptProposedAction()

    def dragLeaveEvent(self, event):
        self.highlight(False)
        event.accept()

    def dropEvent(self, event):
        self.highlight(False)
        source = Path(event.mimeData().urls()[0].toLocalFile())
        if source.suffix.lower() == ".txt" and source.is_file():
            self.accept_file(source)
            event.setDropAction(Qt.CopyAction)
            event.accept()


class ImportDialog(QDialog):
    def __init__(self, parent, accounts):
        super().__init__(parent)
        self.setWindowTitle("导入账号")
        self.setMinimumSize(540, 514)
        self.resize(580, min(611, self.screen().availableGeometry().height() - 62))
        self.existing = [a.email for a in accounts]
        self.result_set = Preview()
        body = QVBoxLayout(self)
        body.setContentsMargins(25, 23, 25, 22)
        body.setSpacing(14)
        body.addWidget(label("添加账号", "section"))
        desc = label(
            "每行一个邮箱，或「邮箱----密码----2FA密钥」。"
            "密码和 2FA 密钥仅用于 auth.openai.com 登录，并加密保存在本机。",
            "muted",
        )
        desc.setWordWrap(True)
        body.addWidget(desc)
        self.drop = _FileDrop(self)
        paste = button("从剪贴板粘贴", self.paste, "paste", "paste")
        paste.setToolTip("Ctrl+V  粘贴并重新生成预览")
        body.addLayout(row(self.drop, paste))
        self.manual = _EmailInput(self)
        self.manual.setContextMenuPolicy(Qt.NoContextMenu)
        self.manual.setAcceptDrops(False)
        self.manual.setMaxLength(4096)
        self.manual.setPlaceholderText("输入邮箱，或 邮箱----密码----2FA密钥（按 Enter 添加）")
        self.manual.returnPressed.connect(self.manual_add)
        body.addLayout(row(self.manual, button("添加", self.manual_add, "plus")))
        body.addWidget(rule())
        self.summary = label("", "muted")
        self.summary.setWordWrap(True)
        self.summary.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        summary_row = row(label("导入预览", "strong"), self.summary)
        summary_row.setStretch(1, 1)
        body.addLayout(summary_row)
        self.listing = QListWidget()
        self.listing.setAccessibleName("待导入账号")
        self.preview_area = QStackedWidget()
        self.blank = label("选择文件、粘贴清单或手动添加账号", "importPreview")
        self.blank.setAlignment(Qt.AlignCenter)
        self.preview_area.addWidget(self.blank)
        self.preview_area.addWidget(self.listing)
        body.addWidget(self.preview_area, 1)
        self.group = QLineEdit()
        self.group.setMaxLength(40)
        self.group.setPlaceholderText("分组名称（选填）")
        body.addLayout(row(label("导入到", "muted"), self.group))
        self.commit = button("确认导入", self.accept, "import", "primary")
        self.commit.setEnabled(False)
        body.addLayout(row(None, button("取消", self.reject), self.commit))
        shortcut = QShortcut(QKeySequence.Paste, self)
        shortcut.activated.connect(self.paste)

    def display(self, result):
        self.result_set = result
        self.listing.clear()
        items = list(result.emails[:500])
        items.extend(f"{email}    （更新登录凭据）" for email in result.updates)
        self.listing.addItems(items[:500])
        self.preview_area.setCurrentIndex(int(bool(items)))
        if not result.emails and not result.updates:
            self.blank.setText("未找到可新增的邮箱或可更新的登录凭据，请检查清单。")
        info = f"新增 {len(result.emails)}"
        if result.logins:
            info += f"（含凭据 {len(result.logins)}）"
        if result.updates:
            info += f"    更新凭据 {len(result.updates)}"
        info += f"    重复 {result.duplicates}    格式错误 {len(result.invalid)}"
        if result.invalid:
            info += (
                "    错误行 "
                + "、".join(map(str, result.invalid[:8]))
                + ("…" if len(result.invalid) > 8 else "")
            )
        if len(result.emails) > 500:
            info += "    仅预览前 500 条"
        self.summary.setText(info)
        self.commit.setEnabled(bool(result.emails or result.updates))
        if result.emails and result.updates:
            text = f"导入 {len(result.emails)} 个账号并更新 {len(result.updates)} 个凭据"
        elif result.emails:
            text = f"导入 {len(result.emails)} 个账号"
        else:
            text = f"更新 {len(result.updates)} 个账号的凭据"
        self.commit.setText(text)

    def load_file(self):
        path, _ = QFileDialog.getOpenFileName(
            self, "选择账号清单", "", "文本文件 (*.txt);;所有文件 (*)"
        )
        if path:
            self.import_file(Path(path))

    def import_file(self, path):
        try:
            result = read_source(path, self.existing)
        except (OSError, ValueError):
            QMessageBox.warning(self, "读取失败", "无法读取此文件，请检查访问权限或另存为 UTF-8。")
            return
        self.display(result)

    def paste(self):
        self.display(preview(QApplication.clipboard().text().splitlines(), self.existing))

    def manual_add(self):
        text = self.manual.text()
        self.manual.clear()
        if not text.strip():
            return
        r = self.result_set
        added = preview([text], self.existing + r.emails)
        if added.invalid or not (added.emails or added.updates):
            self.summary.setText("请检查邮箱格式。" if added.invalid else "此邮箱已存在或已在预览中。")
            return
        r.emails.extend(added.emails)
        r.logins.update(added.logins)
        pending = {email_key(email) for email in r.emails}
        for email, secret in added.updates.items():
            if email in pending:
                r.logins[email] = secret
            else:
                r.updates[email] = secret
        self.display(r)


class EditDialog(QDialog):
    def __init__(self, parent, account: Account):
        super().__init__(parent)
        self.setWindowTitle("编辑账号")
        self.setMinimumWidth(460)
        body = QVBoxLayout(self)
        body.setContentsMargins(24, 24, 24, 24)
        body.setSpacing(12)
        handle = label("", "section")
        handle.setText(handle.fontMetrics().elidedText(account.email, Qt.ElideMiddle, 382))
        handle.setToolTip(account.email)
        body.addLayout(row(glyph_label("users", 20, "accent"), handle, None))
        body.addWidget(rule())
        self.group = QLineEdit(account.group_name)
        self.group.setMaxLength(40)
        self.tags = QLineEdit(account.tags)
        self.tags.setMaxLength(150)
        self.tags.setPlaceholderText("多个标签可用逗号分隔")
        self.note = QPlainTextEdit(account.note)
        self.note.setPlaceholderText("仅用于说明，不要填写密码、密钥或验证码")
        self.note.setMaximumHeight(110)
        for name, field in (("分组", self.group), ("标签", self.tags), ("备注", self.note)):
            body.addWidget(label(name, "muted"))
            body.addWidget(field)
        body.addLayout(
            row(None, button("取消", self.reject), button("保存", self.accept, kind="primary"))
        )


class LinkDialog(QDialog):
    def __init__(self, parent, account: Account, records: list[Credential]):
        super().__init__(parent)
        self.setWindowTitle("选择远程记录")
        self.setMinimumWidth(520)
        self.records = records
        body = QVBoxLayout(self)
        body.setContentsMargins(24, 24, 24, 24)
        body.setSpacing(14)
        handle = label("", "section")
        handle.setText(handle.fontMetrics().elidedText(account.email, Qt.ElideMiddle, 382))
        handle.setToolTip(account.email)
        body.addLayout(row(glyph_label("users", 20, "accent"), handle, None))
        body.addWidget(rule())
        body.addWidget(label("选择要关联的远程记录。此次操作只更新本地关联。", "muted"))
        self.items = Combo()
        self.items.setAccessibleName("远程授权记录")
        self.items.addItems(
            [f"{r.plan or '未知套餐'} · {STATUS[r.state]} · {r.name} · {r.id}" for r in records]
        )
        self.items.setCurrentIndex(-1)
        self.items.setPlaceholderText("请选择一条记录")
        body.addWidget(self.items)
        save = button("确认关联", self.accept, "link", "primary")
        save.setEnabled(False)
        self.items.currentIndexChanged.connect(lambda i: save.setEnabled(i >= 0))
        body.addLayout(row(None, button("取消", self.reject), save))

    def selected(self):
        return self.records[self.items.currentIndex()]
