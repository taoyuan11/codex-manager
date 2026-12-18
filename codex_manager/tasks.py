"""Network jobs never touch the GUI or SQLite connection."""

from collections import Counter, deque
from threading import Event

from PySide6.QtCore import QThread, Signal

from .api import CPA, BlockingProblem, Problem, QuotaProblem
from .directory import Account, email_key, group_remote, match
from .oauth import Cancelled, authorize


class AuthorizationBatch:
    """Snapshot the selection in display order without loading any login secrets."""

    def __init__(self, selection: list[Account]):
        self.pending = deque(a for a in selection if a.can_authorize)
        self.total = len(self.pending)
        self.skipped = len(selection) - self.total
        self.multiple = len(selection) > 1
        self.results: Counter[str] = Counter()

    @property
    def position(self):
        return self.total - len(self.pending)

    def summary(self, detail: str, *, cancelled: bool, blocked: bool):
        if not self.multiple:
            return detail
        title = "批量授权结束"
        if cancelled:
            title = "批量授权已取消"
        elif blocked:
            title = "批量授权已中止"
        parts = [title, f"完成 {self.results['完成']} 个", f"失败 {self.results['失败']} 个"]
        if self.results["取消"]:
            parts.append(f"取消 {self.results['取消']} 个")
        if self.skipped:
            parts.append(f"跳过 {self.skipped} 个待选择账号")
        if self.pending:
            parts.append(f"未开始 {len(self.pending)} 个")
        text = "，".join(parts) + "。"
        if cancelled or blocked:
            return text + detail
        if self.results["失败"]:
            text += "请在「授权记录」查看详情。"
        return text


class Task(QThread):
    progress = Signal(str)

    def __init__(
        self,
        action: str,
        server: str,
        key: str,
        browser: str,
        account: Account | None = None,
        credentials: tuple[str, str] | None = None,
    ):
        super().__init__()
        self.action, self.server, self.account = action, server, account
        self.key, self.browser = key, browser
        self.credentials = credentials
        self.cancelled = Event()
        self.result = None
        self.version = ""
        self.error = ""
        self.was_cancelled = False
        self.blocked = False
        self.targets: list[Account] = []
        self.quota_issue = ""

    def query_quotas(self, api):
        groups = group_remote(api.detect())
        self.version = api.version
        self.result = []
        for i, account in enumerate(self.targets, start=1):
            if self.cancelled.is_set():
                self.was_cancelled = True
                break
            matches = groups.get(email_key(account.email), [])
            record, state = match(matches, account.remote_id)
            if not record or state in {"disabled", "expired", "saved"}:
                self.quota_issue = "请先确认账号已关联且授权有效。"
                continue
            self.progress.emit(f"正在刷新额度  {i} / {len(self.targets)}")
            try:
                self.result.append((account, api.fetch_quota(record)))
            except QuotaProblem as exc:
                self.quota_issue = str(exc)
            except Problem as exc:
                # Stop on a management/transport failure, keeping completed results.
                self.quota_issue = str(exc)
                break

    def run(self):
        try:
            with CPA(self.server, self.key) as api:
                if self.action == "authorize":
                    password, totp = self.credentials or ("", "")
                    self.result = authorize(
                        api,
                        self.account,
                        self.browser,
                        self.cancelled,
                        self.progress.emit,
                        password,
                        totp,
                    )
                elif self.action == "quota":
                    self.query_quotas(api)
                else:
                    self.result = api.detect()
                self.version = api.version
        except Cancelled as exc:
            self.error, self.was_cancelled = str(exc), True
        except Problem as exc:
            self.error = str(exc)
            self.blocked = isinstance(exc, BlockingProblem)
        except Exception:  # noqa: BLE001 - never forward a library exception containing request data
            self.blocked = True
            self.error = "操作未完成，请检查本机浏览器、网络与服务连接设置后重试。"
        finally:
            self.key = ""
            self.credentials = None
