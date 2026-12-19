"""One low-priority worker. A scheduling turn commits at most one sample batch."""
import ctypes
import functools
import os
import threading
import time
from pathlib import Path


def cpu_times():
    if os.name == "nt":
        values = [ctypes.c_ulonglong() for _ in range(3)]
        if ctypes.windll.kernel32.GetSystemTimes(*(ctypes.byref(v) for v in values)):
            idle, kernel, user = (v.value for v in values)
            return idle, kernel + user
    else:
        try:
            with Path("/proc/stat").open() as stream:
                ticks = list(map(int, stream.readline().split()[1:9]))
            return ticks[3] + ticks[4], sum(ticks)
        except (OSError, IndexError, ValueError):
            pass
    return None


class IdleWorker:
    def __init__(self):
        self.lock = threading.Lock()
        self.foreground_count = 0
        self.scopes = {}
        self.states = {}
        self.cursor = 0

    def foreground(self, method):
        @functools.wraps(method)
        def tracked(*args, **kwargs):
            with self.lock:
                self.foreground_count += 1
            try:
                return method(*args, **kwargs)
            finally:
                with self.lock:
                    self.foreground_count -= 1
        return tracked

    def register(self, scope, *, recovery=False):
        with self.lock:
            current = self.scopes.setdefault(scope, {"next": 0, "refresh": 0, "recovery": recovery})
            if not recovery:
                current["recovery"] = False

    def wake(self, scope):
        with self.lock:
            if scope in self.scopes:
                self.scopes[scope]["next"] = 0
                self.scopes[scope]["refresh"] = 0

    def status(self, scope):
        with self.lock:
            return self.states.get(scope, "等待空闲")

    def run(self, stop, busy, step):
        previous = cpu_times()
        delay = .5
        while not stop.wait(delay):
            delay = .5
            sample = cpu_times()
            cpu_idle = bool(sample and previous and sample[1] > previous[1] and
                            (sample[0] - previous[0]) / (sample[1] - previous[1]) >= .65)
            previous = sample
            now = time.monotonic()
            with self.lock:
                due = [s for s, task in self.scopes.items() if task["next"] <= now]
                foreground = self.foreground_count
            if not due:
                continue
            reason = "已让位给业务任务" if foreground or busy() else "" if cpu_idle else "等待 CPU 空闲"
            if reason:
                with self.lock:
                    self.states.update(dict.fromkeys(due, reason))
                continue
            scope = due[self.cursor % len(due)]
            self.cursor += 1
            with self.lock:
                task = self.scopes[scope]
                recovery, refresh = task["recovery"], task["refresh"] <= now
                self.states[scope] = "空闲分析中"
            try:
                status = step(scope, recovery, refresh)
            except Exception as error:
                status = "稍后重试 · " + str(error)[:160]
            with self.lock:
                # A dashboard may have admitted this scope while the recovery probe was running.
                if status == "未启用" and task["recovery"] == recovery:
                    del self.scopes[scope]
                    self.states.pop(scope, None)
                    continue
                task["refresh"] = now + 60 if refresh and status in ("空闲分析中", "已完成") else task["refresh"]
                task["next"] = now + (30 if status == "已完成" else 5 if status.startswith("稍后重试") else 0)
                self.states[scope] = status
                if status == "空闲分析中":
                    delay = .08
