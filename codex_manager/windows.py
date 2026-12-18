"""Windows credential storage and lifetime management for an isolated browser."""

import os
import shutil
import subprocess
import tempfile
import time
import winreg
from hashlib import sha256
from pathlib import Path

import pywintypes
import win32api
import win32con
import win32cred
import win32event
import win32gui
import win32job
import win32process

from .api import BlockingProblem, Problem
from .browser_pipe import BrowserPipe


def _target(server: str, namespace: str) -> str:
    return f"CodexManager/{namespace}/" + sha256(server.encode("utf-8")).hexdigest()


def read_key(server: str, *, namespace: str = "CPA") -> str:
    if not server:
        return ""
    try:
        credential = win32cred.CredRead(_target(server, namespace), win32cred.CRED_TYPE_GENERIC)
        blob = credential["CredentialBlob"]
        return blob if isinstance(blob, str) else blob.decode("utf-16-le")
    except pywintypes.error as exc:
        if exc.winerror == 1168:
            return ""
        raise Problem("无法读取 Windows 凭据，请手动输入密钥。") from None
    except UnicodeError:
        raise Problem("已保存的凭据无效，请重新输入。") from None


def store_key(server: str, key: str, *, namespace: str = "CPA"):
    try:
        if key:
            win32cred.CredWrite(
                {
                    "Type": win32cred.CRED_TYPE_GENERIC,
                    "TargetName": _target(server, namespace),
                    "UserName": "CodexManager",
                    "Comment": server,
                    "CredentialBlob": key,
                    "Persist": win32cred.CRED_PERSIST_LOCAL_MACHINE,
                },
                0,
            )
        else:
            win32cred.CredDelete(_target(server, namespace), win32cred.CRED_TYPE_GENERIC)
    except pywintypes.error as exc:
        if not key and exc.winerror == 1168:
            return
        raise Problem("Windows 凭据管理器操作失败，请检查系统设置。") from None


def find_browser(choice: str) -> Path:
    if choice not in ("Edge", "Chrome"):
        raise BlockingProblem("请选择 Edge 或 Chrome。")
    vendor, product, exe = (
        ("Microsoft", "Edge", "msedge.exe") if choice == "Edge" else ("Google", "Chrome", "chrome.exe")
    )
    for env in ("ProgramFiles", "ProgramFiles(x86)", "LOCALAPPDATA"):
        if value := os.getenv(env):
            path = Path(value) / vendor / product / "Application" / exe
            if path.is_file():
                return path
    for hive in (winreg.HKEY_CURRENT_USER, winreg.HKEY_LOCAL_MACHINE):
        try:
            with winreg.OpenKey(
                hive, r"SOFTWARE\Microsoft\Windows\CurrentVersion\App Paths" + "\\" + exe
            ) as k:
                path = Path(winreg.QueryValueEx(k, None)[0].strip('"'))
                if path.name.lower() == exe and path.is_absolute() and path.is_file():
                    return path
        except OSError:
            continue
    raise BlockingProblem(f"未找到 {choice}，请安装浏览器或在设置中切换。")


class Browser:
    """One temporary profile, one job object. Never enumerate or kill by image name."""

    def __init__(self, choice: str, url: str, *, automate=False):
        self.exe = find_browser(choice)
        self.url = url
        self.pipe = BrowserPipe() if automate else None
        self.process = self.job = self.profile = None
        self.pid = None

    def _launch(self, args):
        if self.pipe:
            try:
                return self.pipe.launch(args)
            except (OSError, pywintypes.error, TypeError, ValueError):
                # If the pipe couldn't be created, still open the private window.
                self.pipe.close()
                self.pipe = None
        process, thread, pid, _ = win32process.CreateProcess(
            str(self.exe),
            subprocess.list2cmdline(args),
            None,
            None,
            False,
            win32con.CREATE_SUSPENDED,
            None,
            None,
            win32process.STARTUPINFO(),
        )
        return process, thread, pid

    def __enter__(self):
        try:
            self.profile = Path(tempfile.mkdtemp(prefix="CodexManager-"))
            self.job = win32job.CreateJobObject(None, "")
            info = win32job.QueryInformationJobObject(
                self.job, win32job.JobObjectExtendedLimitInformation
            )
            info["BasicLimitInformation"]["LimitFlags"] |= win32job.JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
            win32job.SetInformationJobObject(self.job, win32job.JobObjectExtendedLimitInformation, info)
            args = [
                str(self.exe),
                f"--user-data-dir={self.profile}",
                "--no-first-run",
                "--no-default-browser-check",
                "--disable-background-mode",
                "--disable-sync",
                "--inprivate" if self.exe.name.lower() == "msedge.exe" else "--incognito",
                "--new-window",
                self.url,
            ]
            # Attach before resuming so every child belongs to this operation.
            self.process, thread, self.pid = self._launch(args)
            try:
                self.created = win32process.GetProcessTimes(self.process)["CreationTime"]
                win32job.AssignProcessToJobObject(self.job, self.process)
                win32process.ResumeThread(thread)
            except Exception:
                win32api.TerminateProcess(self.process, 1)
                raise
            finally:
                thread.Close()
            return self
        except (OSError, pywintypes.error, ValueError, TypeError):
            self.close()
            raise BlockingProblem("独立浏览器启动失败，请检查安装和系统权限。") from None

    def running(self) -> bool:
        return bool(
            self.process and win32event.WaitForSingleObject(self.process, 0) == win32event.WAIT_TIMEOUT
        )

    def close(self):
        def close_window(hwnd, _):
            try:
                if win32process.GetWindowThreadProcessId(hwnd)[1] == self.pid and self.running():
                    win32gui.PostMessage(hwnd, win32con.WM_CLOSE, 0, 0)
            except pywintypes.error:
                pass
            return True

        if self.running():
            try:
                win32gui.EnumWindows(close_window, None)
                win32event.WaitForSingleObject(self.process, 1800)
            except pywintypes.error:
                pass
        if self.job:
            self.job.Close()
            self.job = None
        if self.process:
            win32event.WaitForSingleObject(self.process, 1500)
            self.process.Close()
            self.process = None
        if self.pipe:
            self.pipe.close()
            self.pipe = None
        if self.profile:
            for attempt in range(12):
                try:
                    shutil.rmtree(self.profile)
                    break
                except FileNotFoundError:
                    break
                except OSError:
                    if attempt == 11:
                        raise BlockingProblem(
                            "未能清理本次浏览器临时目录，请检查系统文件占用。"
                        ) from None
                    time.sleep(0.15)
            self.profile = None

    def __exit__(self, *_):
        self.close()
