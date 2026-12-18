"""主程序和独立助手之间只传安装标识和版本信息，不共享业务进程状态。"""

import os
import re
import subprocess
import tempfile
from contextlib import contextmanager
from pathlib import Path
from uuid import uuid4

import win32api
import win32event

from .installation import copy_helper, preflight
from .package import APP, cache_for, digest, extract


@contextmanager
def installation_lock(root, timeout=0):
    mutex = win32event.CreateMutex(None, False, "Local\\CodexManager.Install." + cache_for(root).name)
    try:
        result = win32event.WaitForSingleObject(mutex, timeout)
        if result not in (win32event.WAIT_OBJECT_0, win32event.WAIT_ABANDONED):
            raise RuntimeError("当前安装正在运行或更新中，请稍后重试。")
        try:
            yield
        finally:
            win32event.ReleaseMutex(mutex)
    finally:
        mutex.Close()


def signal_ready(token):
    if not re.fullmatch("[0-9a-f]{32}", token):
        raise ValueError("更新标识无效。")
    event = win32event.OpenEvent(win32event.EVENT_MODIFY_STATE, False, "Local\\CM.Ready." + token)
    try:
        win32event.SetEvent(event)
    finally:
        event.Close()


def launch(args, cwd):
    return subprocess.Popen(
        args,
        cwd=cwd,
        creationflags=subprocess.CREATE_NO_WINDOW,
        env={**os.environ, "PYINSTALLER_RESET_ENVIRONMENT": "1"},
    )


def start_and_wait(command, cwd, timeout, smoke=False):
    """以本次启动的进程句柄和一次性事件确认交接，不按进程名查找。"""
    token = uuid4().hex
    event = win32event.CreateEvent(None, True, False, "Local\\CM.Ready." + token)
    try:
        process = launch([*command, "--update-ready", token], cwd)
        handle = win32api.OpenProcess(win32event.SYNCHRONIZE, False, process.pid)
        try:
            result = win32event.WaitForMultipleObjects([event, handle], False, timeout)
            if result != win32event.WAIT_OBJECT_0:
                if process.poll() is None:
                    process.terminate()
                process.wait(timeout=10)
                raise RuntimeError("更新进程未能成功启动。")
            if smoke and process.wait(timeout=20) != 0:
                raise RuntimeError("新版启动自检失败。")
        finally:
            handle.Close()
    finally:
        event.Close()


def handoff(root, archive, release):
    if digest(archive) != release.sha256:
        archive.unlink(missing_ok=True)
        raise ValueError("安装包已变化，请重新下载。")
    with tempfile.TemporaryDirectory(dir=archive.parent) as tmp:
        files = extract(archive, Path(tmp) / "verified", release.value)
    preflight(root, release.value, files)
    helper = copy_helper(root)
    start_and_wait(
        [
            helper,
            "--root",
            root,
            "--parent",
            str(os.getpid()),
            "--version",
            release.value,
            "--sha256",
            release.sha256,
        ],
        helper.parent,
        30000,
    )


def wait_parent(pid, token):
    # 在通知主程序退出之前持有原进程句柄，防止等待时 PID 被复用。
    parent = win32api.OpenProcess(win32event.SYNCHRONIZE, False, pid)
    try:
        signal_ready(token)
        if win32event.WaitForSingleObject(parent, 45000) != win32event.WAIT_OBJECT_0:
            raise RuntimeError("等待 CM 关闭超时，原安装未变更。")
    finally:
        parent.Close()


def restart(root, smoke=False):
    command = [root / APP]
    if smoke:
        command.append("--self-test")
    start_and_wait(command, root, 60000, smoke)
