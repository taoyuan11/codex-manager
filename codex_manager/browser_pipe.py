"""A private, non-blocking Chromium DevTools channel for one child browser."""

import _winapi
import json
import subprocess
from contextlib import ExitStack

import pywintypes
import win32api
import win32con
import win32file
import win32pipe


class BrowserPipe:
    def __init__(self):
        self.reader = self.writer = None
        self.sequence = 0
        self.buffer = bytearray()

    def launch(self, args):
        # Hand only these two pipe ends to the new process. No debugging port
        # or connection to a running browser is needed.
        with ExitStack() as child:
            incoming, self.writer = win32pipe.CreatePipe(None, 65536)
            child.callback(incoming.Close)
            self.reader, outgoing = win32pipe.CreatePipe(None, 65536)
            child.callback(outgoing.Close)
            for handle in (incoming, outgoing):
                win32api.SetHandleInformation(handle, win32con.HANDLE_FLAG_INHERIT, 1)
            handles = [int(incoming), int(outgoing)]
            flags = [
                "--remote-debugging-pipe",
                f"--remote-debugging-io-pipes={handles[0]},{handles[1]}",
            ]
            startup = subprocess.STARTUPINFO(lpAttributeList={"handle_list": handles})
            command = subprocess.list2cmdline([args[0], *flags, *args[1:]])
            process, thread, pid, _ = _winapi.CreateProcess(
                args[0], command, None, None, True, win32con.CREATE_SUSPENDED, None, None, startup
            )
            return pywintypes.HANDLE(process), pywintypes.HANDLE(thread), pid

    def send(self, method, params, session=None):
        # Only one request can be outstanding. Keep it smaller than the pipe
        # so a stalled browser cannot block the callback and cancellation loop.
        self.sequence += 1
        message = {"id": self.sequence, "method": method, "params": params}
        if session:
            message["sessionId"] = session
        packet = json.dumps(message).encode() + b"\0"
        if len(packet) > 65536:
            raise ValueError("Browser command too large")
        win32file.WriteFile(self.writer, packet)

    def receive(self):
        available = win32pipe.PeekNamedPipe(self.reader, 0)[1]
        if available:
            self.buffer.extend(win32file.ReadFile(self.reader, min(65536, available))[1])
        if len(self.buffer) > 1024 * 1024:
            raise ValueError("Browser response too large")
        while (end := self.buffer.find(b"\0")) >= 0:
            message = json.loads(self.buffer[:end])
            del self.buffer[: end + 1]
            if message.get("id") == self.sequence:
                return message
        return None

    def close(self):
        for handle in (self.reader, self.writer):
            if handle is not None:
                handle.Close()
        self.reader = self.writer = None
        self.buffer.clear()
