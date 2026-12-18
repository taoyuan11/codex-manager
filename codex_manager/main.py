"""Desktop controller. Local changes and remote state synchronization are separate."""

import os
import sqlite3
import sys
import tempfile
from pathlib import Path

from PySide6.QtCore import QLockFile, Qt, QTimer
from PySide6.QtWidgets import (
    QApplication,
    QHBoxLayout,
    QMainWindow,
    QMessageBox,
    QProgressBar,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from .account_dialog import AccountDialog
from .api import CPAMP, CPAMP_BRIDGE, Problem, cpamp_address, server_address, service_name, validate_key
from .credentials import CredentialError
from .dialogs import EditDialog, ImportDialog, LinkDialog, confirm
from .directory import STATUS, Directory, email_key, group_remote
from .navigation import PAGES, Sidebar
from .overview import Overview
from .package import app_version, cache_for
from .pages import Accounts, Events, Settings
from .style import apply_theme, button, icon, label, row
from .tasks import AuthorizationBatch, Task
from .update_process import installation_lock, signal_ready
from .windows import read_key, store_key


class Window(QMainWindow):
    def __init__(self, directory: Directory):
        super().__init__()
        self.db = directory
        options = directory.preferences()
        self.server = options.get("server", "")
        self.browser = options.get("browser", "Edge")
        self.http_confirmed = options.get("http_confirmed", "")
        self.version = ""
        self.tested_version = ""
        self.key = ""
        self.job = None
        self.authorization: AuthorizationBatch | None = None
        self.account_dialog = None
        self.closing = False
        self.setWindowTitle("Codex Manager")
        self.setWindowIcon(icon("logo", "#fff", 48))
        desktop = self.screen().availableGeometry()
        self.resize(min(1230, desktop.width() - 28), min(810, desktop.height() - 48))
        self.setMinimumSize(910, 610)
        shell = QWidget()
        shell.setObjectName("body")
        self.setCentralWidget(shell)
        layout = QHBoxLayout(shell)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        self.sidebar = Sidebar()
        self.sidebar.navigate.connect(self.open_page)
        self.sidebar.pick_group.connect(lambda group: self.view_accounts(group=group))
        self.sidebar.theme_requested.connect(
            lambda: self.settings.theme.set_mode("light" if self.dark else "dark")
        )
        self.connection = self.sidebar.connection
        layout.addWidget(self.sidebar)
        self.body = body = QVBoxLayout()
        body.setContentsMargins(34, 28, 34, 27)
        body.setSpacing(24)
        layout.addLayout(body, 1)
        self.title = label("", "title")
        self.amount = label("", "counter")
        self.amount.setFixedHeight(25)
        self.subtitle = label("", "muted")
        self.sync_button = button("同步状态", lambda: self.start_job("sync"), "sync")
        self.import_button = button("导入账号", self.import_accounts, "plus", "primary")
        body.addLayout(
            row(
                self.title,
                self.amount,
                None,
                self.subtitle,
                self.sync_button,
                self.import_button,
                gap=12,
            )
        )
        self.stack = QStackedWidget()
        self.overview = Overview(self.navigate)
        self.accounts = Accounts()
        self.events = Events()
        self.settings = Settings()
        for page in (self.overview, self.accounts, self.events, self.settings):
            self.stack.addWidget(page)
        body.addWidget(self.stack, 1)
        self.message = label("", "notice")
        self.message.setWordWrap(True)
        self.cancel_button = button("取消授权", self.cancel_job)
        self.cancel_button.hide()
        self.message.hide()
        feedback = row(self.message, self.cancel_button)
        feedback.setStretch(0, 1)
        body.addLayout(feedback)
        self.bar = QProgressBar()
        self.bar.setRange(0, 0)
        self.bar.setTextVisible(False)
        self.bar.hide()
        body.addWidget(self.bar)
        self.timer = QTimer(self)
        self.timer.setSingleShot(True)
        self.timer.timeout.connect(self.message.hide)
        self.accounts.action.connect(self.on_account_action)
        self.accounts.row_action.connect(self.on_account_action)
        self.overview.filter_requested.connect(self.view_accounts)
        self.overview.import_requested.connect(self.import_accounts)
        self.accounts.group_changed.connect(self.update_navigation)
        self.last_sync = ""
        s = self.settings
        s.updates.bind(directory)
        s.updates.available.connect(self.sidebar.update_dot.setVisible)
        s.updates.notify.connect(lambda text: self.notice(text) if not self.job else None)
        s.updates.ready_to_quit.connect(self.close)
        if self.server.endswith(CPAMP_BRIDGE):
            s.mode.setCurrentText(CPAMP)
        s.server.setText(self.server.removesuffix(CPAMP_BRIDGE))
        s.browser.setCurrentText(self.browser)
        s.theme.set_mode(options.get("theme", "system"))
        s.save.clicked.connect(self.save_settings)
        s.test.clicked.connect(lambda: self.start_job("test"))
        s.forget.clicked.connect(self.forget)
        s.theme.currentIndexChanged.connect(self.set_theme)
        s.server.textEdited.connect(self.server_edited)
        s.mode.currentIndexChanged.connect(self.mode_changed)
        s.server.textChanged.connect(self.clear_test)
        s.key.textChanged.connect(self.clear_test)
        s.server.editingFinished.connect(self.fill_key)
        QApplication.styleHints().colorSchemeChanged.connect(self.system_theme_changed)
        self.update_theme()
        self.refresh()
        self.fill_key()
        self.key = s.key.text()
        self.navigate(0)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        compact = self.width() < 1080
        self.sidebar.set_compact(compact)
        h = 21 if compact else 32
        v = 17 if self.height() < 715 else 27
        self.body.setContentsMargins(h, v, h, v)
        self.body.setSpacing(16 if self.height() < 715 else 24)
        self.update_navigation()

    def update_navigation(self):
        index = self.stack.currentIndex()
        self.sidebar.set_active(index, self.accounts.groups.currentData())
        self.amount.setVisible(index == 1 and bool(self.accounts.data))
        self.amount.setText(str(len(self.accounts.data)))
        if index in (0, 1):
            self.subtitle.setText(
                "最近同步  " + self.last_sync[5:16] if self.last_sync and self.width() >= 1020 else ""
            )
        else:
            self.subtitle.setText("仅保留最近 1,000 条本地记录" if index == 2 else "")
        self.subtitle.setVisible(bool(self.subtitle.text()))

    def navigate(self, index):
        self.stack.setCurrentIndex(index)
        self.title.setText(PAGES[index][0])
        self.sync_button.setVisible(index in (0, 1))
        self.import_button.setVisible(index in (0, 1))
        self.update_navigation()

    def open_page(self, index):
        if index == 1 and self.accounts.groups.currentData() is not None:
            self.view_accounts()
        else:
            self.navigate(index)

    def view_accounts(self, state="", group=None):
        self.accounts.show_filter(state, group)
        self.navigate(1)

    def refresh(self):
        records = self.db.accounts(self.server)
        events = self.db.history(self.server)
        self.last_sync = max((record.synced_at for record in records), default="")
        self.accounts.refresh(records)
        self.overview.refresh(records, events, bool(self.version), bool(self.server))
        self.events.refresh(events)
        self.sidebar.update_groups(records)
        self.sidebar.update_status(self.server, self.version, self.dark)
        self.update_navigation()

    def set_theme(self, index):
        if self.settings.theme.choices.checkedId() != index:
            self.settings.theme.setCurrentIndex(index)
            return
        self.db.configure(theme=self.settings.theme.mode)
        self.update_theme()

    def system_theme_changed(self, scheme):
        if self.settings.theme.mode == "system":
            self.update_theme(scheme)

    def update_theme(self, scheme=None):
        mode = self.settings.theme.mode
        if scheme is None:
            scheme = QApplication.styleHints().colorScheme()
        self.dark = scheme == Qt.ColorScheme.Dark if mode == "system" else mode == "dark"
        apply_theme(self.dark)
        self.sidebar.update_status(self.server, self.version, self.dark)
        if self.account_dialog:
            self.account_dialog.update_theme()

    def notice(self, text, error=False):
        if self.account_dialog:
            self.account_dialog.status.setText(text)
        self.timer.stop()
        self.message.setText(text)
        self.message.setProperty("error", error)
        self.message.style().unpolish(self.message)
        self.message.style().polish(self.message)
        self.message.show()
        if not self.job:
            self.timer.start(12000 if error else 6000)

    def clear_test(self):
        self.tested_version = ""

    def server_edited(self):
        self.settings.key.clear()
        self.settings.remember.setChecked(False)

    def mode_changed(self):
        self.clear_test()
        self.server_edited()
        self.settings.server.clear()
        self.settings.server.setFocus()

    def settings_address(self):
        raw = self.settings.server.text()
        if self.settings.mode.currentText() == CPAMP:
            return cpamp_address(raw)
        address = server_address(raw)
        if address.endswith(("/api/v2", CPAMP_BRIDGE)):
            raise Problem("请切换到 CPAMP v2 模式并填写控制台地址。")
        return address

    def fill_key(self):
        s = self.settings
        if s.key.text():
            return
        try:
            address = self.settings_address()
        except Problem:
            return
        try:
            saved = read_key(address)
        except Problem as exc:
            self.notice(str(exc), True)
            return
        s.key.setText(saved or (self.key if address == self.server else ""))
        s.remember.setChecked(bool(saved))

    def forget(self):
        try:
            server = self.settings_address()
            store_key(server, "")
        except Problem as exc:
            self.notice(str(exc), True)
            return
        if server == self.server:
            self.key = self.version = ""
        self.settings.key.clear()
        self.settings.remember.setChecked(False)
        self.refresh()
        self.notice("已清除此地址的管理密钥。")

    def connect_settings(self):
        addr = self.settings_address()
        key = self.settings.key.text().strip()
        if not key:
            raise Problem("请先输入管理密钥。")
        validate_key(key)
        return addr, key

    def check_transport(self, server):
        if not server.startswith("http://") or self.http_confirmed == server:
            return True
        if not confirm(
            self,
            "确认局域网 HTTP 连接",
            f"{server.removesuffix(CPAMP_BRIDGE)}\n\nHTTP 会明文传输管理密钥和授权回调。"
            "请确认这是你信任的局域网地址。建议优先使用 HTTPS。",
        ):
            return False
        self.http_confirmed = server
        self.db.configure(http_confirmed=server)
        return True

    def save_settings(self):
        s = self.settings
        try:
            server, key = self.connect_settings()
            if not self.check_transport(server):
                return
            store_key(server, key if s.remember.isChecked() else "")
        except Problem as exc:
            self.notice(str(exc), True)
            return
        if (server, key) != (self.server, self.key):
            self.version = self.tested_version
        self.server, self.key, self.browser = server, key, s.browser.currentText()
        self.db.configure(server=server, browser=self.browser)
        s.server.setText(server.removesuffix(CPAMP_BRIDGE))
        self.refresh()
        self.notice(
            "已保存连接与偏好。"
            + (
                "密钥已存入 Windows 凭据管理器。"
                if s.remember.isChecked()
                else "密钥仅供本次运行使用。"
            )
        )

    def import_accounts(self):
        if self.job:
            return
        dialog = ImportDialog(self, self.db.accounts(self.server))
        if dialog.exec():
            try:
                result = self.db.import_accounts(dialog.result_set, dialog.group.text())
            except CredentialError as exc:
                dialog.deleteLater()
                self.notice(str(exc), True)
                return
            self.accounts.reset_filter()
            self.refresh()
            self.navigate(1)
            parts = []
            if result.added:
                parts.append(f"已添加 {result.added} 个账号")
            if result.updated:
                parts.append(f"更新了 {result.updated} 个已有账号的登录凭据")
            if result.credentials:
                parts.append(f"已加密保存 {result.credentials} 个账号的密码和 2FA 密钥")
            self.notice(("；".join(parts) + "。") if parts else "没有新的账号或凭据需要导入。")
        dialog.deleteLater()

    def on_account_action(self, action, target=None):
        if self.job:
            return
        if action == "import":
            self.import_accounts()
            return
        if action in {"authorize", "quota"}:
            self.start_job(action, target)
            return
        selection = [target] if target is not None else self.accounts.selected()
        if not selection:
            return
        if action == "remove":
            scope = f"账号 {target.email} " if target is not None else f"选中的 {len(selection)} 个账号"
            if confirm(
                self,
                "移除本地账号",
                f"将从本地移除{scope}及其授权记录。\n远程授权不受影响。",
            ):
                self.db.remove([a.id for a in selection])
                self.refresh()
                self.notice(f"已移除 {len(selection)} 个本地账号。")
            return
        if len(selection) != 1:
            return
        account = selection[0]
        if action == "details":
            detail = AccountDialog(self, account, bool(self.server and self.key))
            self.account_dialog = detail
            detail.query.clicked.connect(lambda: self.start_job("quota", detail.account))
            detail.exec()
            self.account_dialog = None
            detail.deleteLater()
        elif action == "edit":
            editor = EditDialog(self, account)
            if editor.exec():
                self.db.edit(
                    account.id, editor.group.text(), editor.tags.text(), editor.note.toPlainText()
                )
                self.refresh()
                self.notice("已保存账号资料。")
            editor.deleteLater()
        else:
            self.start_job(action, account)

    def set_busy(self, busy):
        if self.account_dialog:
            self.account_dialog.query.setEnabled(not busy)
        self.accounts.busy = busy
        self.overview.import_button.setEnabled(not busy)
        self.accounts.selection_changed()
        self.settings.setEnabled(not busy)
        self.sidebar.theme.setEnabled(not busy)
        self.sync_button.setEnabled(not busy)
        self.import_button.setEnabled(not busy)
        self.bar.setVisible(busy)
        self.cancel_button.setVisible(busy and self.job.action in {"authorize", "quota"})
        if busy:
            if self.authorization and self.authorization.multiple:
                self.cancel_button.setText("取消批量授权")
            else:
                self.cancel_button.setText("取消刷新" if self.job.action == "quota" else "取消授权")
        self.cancel_button.setEnabled(True)

    def start_job(self, action, account=None):
        if self.job:
            return
        if action == "test":
            try:
                server, key = self.connect_settings()
            except Problem as exc:
                self.notice(str(exc), True)
                return
        else:
            server, key = self.server, self.key
            if not server or not key:
                self.navigate(3)
                self.notice("请先填写服务地址和管理密钥，然后保存设置。", True)
                return
        if not self.check_transport(server):
            return
        if action == "authorize":
            batch = AuthorizationBatch([account] if account else self.accounts.selected())
            if not batch.pending:
                return
            self.authorization = batch
            self.advance_authorization()
            return
        job = Task(action, server, key, self.browser, account)
        if action == "quota":
            job.targets = (
                [account] if account else (self.accounts.selected() or self.accounts.visible.copy())
            )
            if not job.targets:
                return
        self.launch_job(job)

    def launch_job(self, job):
        self.job = job
        job.finished.connect(self.finish_job)
        job.progress.connect(self.update_progress)
        self.set_busy(True)
        self.update_progress("正在连接 " + (CPAMP if job.server.endswith(CPAMP_BRIDGE) else "CPA"))
        job.start()

    def advance_authorization(self, previous: Task | None = None):
        # Only the GUI thread touches SQLite. Each worker has released its browser and
        # loopback listener before its finished signal advances the queue.
        batch = self.authorization
        cancelled = blocked = False
        detail = ""
        if previous:
            cancelled = self.closing or previous.cancelled.is_set() or previous.was_cancelled
            blocked = previous.blocked
            if previous.error:
                detail = previous.error
                result = "取消" if previous.was_cancelled else "失败"
            else:
                self.db.link(previous.server, previous.account, previous.result, authorized=True)
                state = STATUS[previous.result.state]
                detail = f"{service_name(previous.version)} 已保存，当前状态为{state}。"
                result = "完成"
            self.db.event(previous.server, previous.account, result, detail)
            batch.results[result] += 1

        while batch.pending and not cancelled and not blocked:
            account = batch.pending.popleft()
            try:
                credentials = self.db.login_credentials(account.id)
            except CredentialError as exc:
                detail = str(exc)
                self.db.event(self.server, account, "失败", detail)
                batch.results["失败"] += 1
                continue
            if batch.position > 1:
                self.refresh()
            self.launch_job(
                Task("authorize", self.server, self.key, self.browser, account, credentials)
            )
            return

        self.job = self.authorization = None
        self.set_busy(False)
        summary = batch.summary(detail, cancelled=cancelled, blocked=blocked)
        self.notice(summary, bool(batch.results["失败"]))
        self.refresh()
        if self.closing:
            self.close()

    def update_progress(self, text):
        if self.job and not self.job.cancelled.is_set():
            batch = self.authorization
            progress = (
                f"批量授权 {batch.position} / {batch.total}  ·  " if batch and batch.multiple else ""
            )
            email = self.job.account.email + "  ·  " if self.job.account else ""
            self.notice(progress + email + text + "…")

    def cancel_job(self):
        if self.job:
            self.job.cancelled.set()
            self.cancel_button.setEnabled(False)
            self.notice("正在结束本次操作并释放资源…")

    def finish_job(self):
        job = self.job
        job.deleteLater()
        if job.action == "test":
            self.tested_version = job.version
        if job.server == self.server and not job.was_cancelled:
            self.version = job.version
        if job.action == "authorize":
            self.advance_authorization(job)
            return
        self.job = None
        self.set_busy(False)
        if job.error:
            self.notice(job.error, not job.was_cancelled)
        elif job.action == "link":
            rows = group_remote(job.result).get(email_key(job.account.email), [])
            if not rows:
                self.notice("未找到该邮箱的远程 Codex 记录。", True)
            elif not self.closing:
                pick = LinkDialog(self, job.account, rows)
                if pick.exec():
                    self.db.link(job.server, job.account, pick.selected())
                    self.notice("已更新本地关联。")
                else:
                    self.message.hide()
                pick.deleteLater()
        elif job.action == "quota":
            self.db.save_quotas(job.server, job.result)
            if self.account_dialog and job.result:
                account = next(a for a in self.db.accounts(job.server) if a.id == job.account.id)
                self.account_dialog.show_account(account)
            done = len(job.result)
            total = len(job.targets)
            if job.was_cancelled:
                self.notice(f"已取消刷新，已保存 {done} 个账号的额度。")
            elif job.quota_issue:
                self.notice(f"已刷新 {done} / {total} 个账号的额度。{job.quota_issue}", True)
            else:
                self.notice(f"已刷新 {done} 个账号的额度。")
        elif job.action == "sync":
            self.db.sync(job.server, job.result)
            self.notice(f"同步完成。{service_name(job.version)} 返回 {len(job.result)} 条 Codex 记录。")
        else:
            self.notice(f"已连接 {service_name(job.version)}，共 {len(job.result)} 条 Codex 记录。")
        self.refresh()
        if self.closing:
            self.close()

    def closeEvent(self, event):
        self.settings.sms.shutdown()
        ready = self.settings.updates.shutdown()
        if self.job:
            self.closing = True
            self.cancel_job()
        if not ready or self.job:
            event.ignore()
            return
        self.settings.key.clear()
        self.key = ""
        super().closeEvent(event)


def main():
    app = QApplication(sys.argv)
    app.setApplicationName("Codex Manager")
    app.setApplicationVersion(app_version())
    app.setStyle("Fusion")
    args = sys.argv[1:]
    token = None
    if len(args) >= 2 and args[-2] == "--update-ready":
        token = args[-1]
        args = args[:-2]
    if args == ["--self-test"]:
        with tempfile.TemporaryDirectory(prefix="CodexManager-check-") as temp:
            db = Directory(Path(temp) / "check.sqlite3")
            try:
                db.add(["desktop@example.test"])
                window = Window(db)
                window.setAttribute(Qt.WA_DontShowOnScreen)
                window.show()
                for index in range(len(PAGES)):
                    window.navigate(index)
                    app.processEvents()
                ok = window.accounts.table.rowCount() == 1 and not window.windowIcon().isNull()
                window.close()
                if ok and token:
                    signal_ready(token)
                return 0 if ok else 1
            finally:
                db.close()
    root = Path(sys.executable).resolve().parent
    if token:
        return run_window(app, root, token)
    try:
        with installation_lock(root):
            cache = cache_for(root)
            if (cache / "transaction.json").exists():
                QMessageBox.critical(None, "Codex Manager", f"上次更新未完成，请从以下目录运行恢复助手：\n{cache}")
                return 1
            return run_window(app, root)
    except RuntimeError as exc:
        QMessageBox.information(None, "Codex Manager", str(exc))
        return 1


def run_window(app, root, token=None):
    base = Path(os.environ["LOCALAPPDATA"]) / "CodexManager"
    try:
        base.mkdir(parents=True, exist_ok=True)
        lock = QLockFile(str(base / "app.lock"))
        lock.setStaleLockTime(0)
        if not lock.tryLock(0):
            QMessageBox.information(None, "Codex Manager", "程序正在运行，请切换到已有窗口。")
            return 1
        db = Directory(base / "accounts.sqlite3")
    except (sqlite3.Error, OSError):
        QMessageBox.critical(None, "Codex Manager", "无法打开本地数据库，请检查目录权限和可用空间。")
        return 1
    try:
        window = Window(db)
        window.settings.sms.load()
        window.show()
        window.settings.updates.timer.start(1800)
        if token:
            app.processEvents()
            signal_ready(token)
            with installation_lock(root, 15000):
                window.notice(f"已更新至 v{app.applicationVersion()}。")
                return app.exec()
        return app.exec()
    finally:
        db.close()
        lock.unlock()
