"""系统设置中的更新卡片与可取消的独立网络任务。"""

import sys
import time
from datetime import datetime
from pathlib import Path
from threading import Event

import httpx
from PySide6.QtCore import QThread, QTimer, QUrl, Signal
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import QFrame, QPlainTextEdit, QProgressBar, QVBoxLayout

from .dialogs import confirm
from .package import FILES, app_version, cache_for, version
from .style import CheckBox, button, label, row, rule
from .update_process import handoff
from .updates import PAGE, Cancelled, Source, check_due, describe_error


class UpdateTask(QThread):
    progress = Signal(int, int)

    def __init__(self, action, root, release=None, archive=None):
        super().__init__()
        self.action, self.root, self.release, self.archive = action, root, release, archive
        self.cancelled = Event()
        self.error = ""

    def run(self):
        try:
            if self.action == "install":
                handoff(self.root, self.archive, self.release)
                return
            with httpx.Client(timeout=10, headers={"User-Agent": "CodexManager-Updater"}) as client:
                source = Source(client, self.cancelled)
                if self.action == "check":
                    self.release = source.check()
                else:
                    self.archive = source.download(
                        self.release, cache_for(self.root), self.progress.emit
                    )
        except Cancelled:
            self.cancelled.set()
        except Exception as exc:  # noqa: BLE001 - 异常须回传到界面，不能使 Qt 线程静默退出
            self.error = describe_error(exc)


class UpdatePanel(QFrame):
    available = Signal(bool)
    ready_to_quit = Signal()
    notify = Signal(str)

    def __init__(self):
        super().__init__()
        self.setObjectName("card")
        self.current = app_version()
        self.root = Path(sys.executable).resolve().parent
        self.portable = getattr(sys, "frozen", False) and (self.root / FILES).is_file()
        self.release = self.archive = self.worker = None
        self.closing = False
        layout = QVBoxLayout(self)
        layout.setContentsMargins(23, 17, 23, 17)
        layout.setSpacing(13)
        self.check = button("检查更新", self.check_now, "sync")
        layout.addLayout(
            row(
                label("程序更新", "section"),
                label(f"当前版本  v{self.current}", "counter"),
                None,
                self.check,
            )
        )
        layout.addWidget(rule())
        self.automatic = CheckBox("启动时自动检查更新（每天最多一次）")
        self.last = label("", "small")
        layout.addLayout(row(self.automatic, None, self.last))
        self.status = label("从 GitHub 获取最新正式版。", "muted")
        self.status.setWordWrap(True)
        layout.addWidget(self.status)
        self.notes = QPlainTextEdit()
        self.notes.setReadOnly(True)
        self.notes.setAccessibleName("更新说明")
        self.notes.setFixedHeight(110)
        self.notes.hide()
        layout.addWidget(self.notes)
        self.bar = QProgressBar()
        self.bar.setRange(0, 100)
        self.bar.setTextVisible(False)
        self.bar.hide()
        layout.addWidget(self.bar)
        self.link = button("查看发布页面", self.open_page, "open", "flat")
        self.action = button("下载更新", self.act, kind="primary")
        self.action.hide()
        self.cancel = button("取消", self.abort)
        self.cancel.hide()
        layout.addLayout(row(self.link, None, self.cancel, self.action))
        self.timer = QTimer(self)
        self.timer.setSingleShot(True)
        self.timer.timeout.connect(self.auto_check)

    def bind(self, db):
        self.db = db
        options = db.preferences()
        self.automatic.setChecked(options.get("check_updates", "1") == "1")
        self.automatic.toggled.connect(lambda on: db.configure(check_updates="1" if on else "0"))
        self.show_last(options.get("update_checked", "0"))

    def show_last(self, value):
        try:
            stamp = int(value)
            date = datetime.fromtimestamp(stamp).strftime("%m-%d %H:%M") if stamp else "尚未检查"
        except (OSError, OverflowError, ValueError):
            date = "尚未检查"
        self.last.setText("上次检查  " + date)

    def open_page(self):
        suffix = f"/tag/v{self.release.value}" if self.release else ""
        QDesktopServices.openUrl(QUrl(PAGE + suffix))

    def auto_check(self):
        if not self.closing and check_due(self.db.preferences()):
            self.check_now()

    def check_now(self):
        if self.worker or self.closing:
            return
        stamp = str(int(time.time()))
        self.db.configure(update_checked=stamp)
        self.show_last(stamp)
        self.start("check", "正在检查 GitHub 正式版…")

    def act(self):
        if not self.release or self.worker or self.closing or not self.portable:
            return
        if self.archive is None:
            self.start("download", "正在下载并校验更新包…")
        elif self.window().job:
            self.status.setText("请先完成或取消正在进行的操作。")
        elif confirm(
            self, "重启并安装", f"即将安装 v{self.release.value} 并重启 CM。请先保存未提交的设置。"
        ):
            self.window().setEnabled(False)
            self.start("install", "正在检查文件和磁盘空间，准备重启…")

    def start(self, action, message):
        self.status.setText(message)
        self.action.hide()
        self.check.setEnabled(False)
        self.cancel.setVisible(action != "install")
        self.cancel.setEnabled(True)
        self.worker = task = UpdateTask(action, self.root, self.release, self.archive)
        task.progress.connect(self.progress)
        task.finished.connect(self.finish)
        task.start()

    def progress(self, received, total):
        if self.worker and not self.worker.cancelled.is_set():
            self.bar.show()
            self.bar.setValue(int(100 * received / total))
            self.status.setText(
                f"下载更新  {received / 2**20:.1f} / {total / 2**20:.1f} MB"
                if received < total
                else "正在校验并解压更新包…"
            )

    def abort(self):
        if self.worker and self.worker.action != "install":
            self.worker.cancelled.set()
            self.cancel.setEnabled(False)
            self.status.setText("正在取消…")

    def finish(self):
        task, self.worker = self.worker, None
        task.deleteLater()
        self.check.setEnabled(True)
        self.cancel.hide()
        self.bar.hide()
        if task.action == "install":
            self.window().setEnabled(True)
            if not task.error:
                self.closing = True
        if self.closing:
            self.ready_to_quit.emit()
            return
        if task.cancelled.is_set():
            self.status.setText("已取消更新操作。")
        elif task.error:
            self.status.setText(task.error)
            if task.action == "install" and not self.archive.is_file():
                self.archive = None
        elif task.action == "check":
            self.release, self.archive = task.release, None
            newer = version(self.release.value) > version(self.current)
            self.available.emit(newer)
            self.notes.setPlainText(self.release.notes)
            self.notes.setVisible(bool(self.release.notes) and newer)
            detail = f"发现新版本 v{self.release.value}" if newer else "当前已是最新版本。"
            if newer:
                self.notify.emit(detail + "，可在系统设置中查看。")
                if not self.portable:
                    detail += "。请从发布页面下载完整便携包。"
            if self.release.limited:
                detail += "  GitHub API 已限流，已通过官方更新清单核对版本。"
            self.status.setText(detail)
        else:
            self.archive = task.archive
            self.status.setText(f"v{self.release.value} 已下载并通过校验。")
        newer = self.release is not None and version(self.release.value) > version(self.current)
        self.action.setVisible(self.portable and newer)
        self.action.setText("重启并安装" if self.archive else "下载更新")

    def shutdown(self):
        self.timer.stop()
        self.closing = True
        self.abort()
        return self.worker is None
