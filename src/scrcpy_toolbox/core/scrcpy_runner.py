"""scrcpy 进程编排：启动、日志、退出回调、看门狗、多设备串行。"""
from __future__ import annotations

import logging
import os
import time
import subprocess
import threading
from collections import deque
from pathlib import Path

from PySide6.QtCore import QObject, QTimer, Signal

from ..config import MirrorOptions
from ..logging_setup import explain, log_event, log_external
from .adb import AdbClient, CREATE_NO_WINDOW, AdbError

log = logging.getLogger("scrcpy")

WATCHDOG_MS = 15000
START_GAP_MS = 800


def to_signed(code: int | None) -> int:
    """Windows 退出码是无符号 32 位（如 4294967295），而 Qt 的 Signal(int) 是
    32 位有符号，直接 emit 会抛 OverflowError 把程序带崩，这里统一转成有符号。"""
    if code is None:
        return -1
    if code > 0x7FFFFFFF:
        return code - 0x100000000
    return code


class ScrcpyRunner(QObject):
    started = Signal(str, int)          # serial, pid
    logLine = Signal(str, str)          # serial, line
    exited = Signal(str, int, str)      # serial, code, reason
    failed = Signal(str, str)           # serial, message

    def __init__(self, serial: str, args: list[str], kernel_dir: Path,
                 work_dir: Path, extra_env: dict[str, str] | None = None,
                 parent: QObject | None = None) -> None:
        super().__init__(parent)
        self.serial = serial
        self.args = args
        self.kernel_dir = Path(kernel_dir)
        self.work_dir = Path(work_dir)
        self.extra_env = extra_env or {}
        self._proc: subprocess.Popen | None = None
        self._stopping = False
        self._got_log = False
        self._tail: deque[str] = deque(maxlen=300)
        self._started_at: float = 0.0   # 用于统计本次投屏持续时长

    # ---------- 状态 ----------
    @property
    def is_running(self) -> bool:
        """该会话当前是否在运行。"""
        return self._proc is not None and self._proc.poll() is None

    @property
    def pid(self) -> int:
        """子进程 PID；未运行时返回 0。"""
        return self._proc.pid if self._proc else 0

    @property
    def tail(self) -> list[str]:
        """取最近若干行输出，用于错误提示与排错。"""
        return list(self._tail)

    # ---------- 启动 ----------
    def start(self) -> bool:
        """启动 scrcpy 子进程；失败返回 False 并记录原因。"""
        exe = self.kernel_dir / "scrcpy.exe"
        if not exe.exists():
            self.failed.emit(self.serial, f"未找到内核：{exe}")
            return False
        env = os.environ.copy()
        env.update(self.extra_env)
        try:
            self.work_dir.mkdir(parents=True, exist_ok=True)
            self._proc = subprocess.Popen(
                [str(exe), *self.args],
                cwd=str(self.work_dir) if self.work_dir.exists() else None,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                stdin=subprocess.DEVNULL,
                creationflags=CREATE_NO_WINDOW,
                env=env,
                bufsize=0,
            )
        except Exception as exc:
            self.failed.emit(self.serial, f"启动失败：{exc}")
            return False

        self._started_at = time.time()
        log_event(log, "MIRROR_START", important=True,
                  serial=self.serial, pid=self._proc.pid,
                  args=" ".join(self.args[:8]))
        self.started.emit(self.serial, self._proc.pid)
        threading.Thread(target=self._reader, name=f"scrcpy-out-{self.serial}", daemon=True).start()
        threading.Thread(target=self._waiter, name=f"scrcpy-wait-{self.serial}", daemon=True).start()
        QTimer.singleShot(WATCHDOG_MS, self._watchdog)
        return True

    def _reader(self) -> None:
        """持续读取子进程输出，按行转发成信号（供日志页与排错使用）。"""
        assert self._proc and self._proc.stdout
        for raw in iter(self._proc.stdout.readline, b""):
            line = raw.decode("utf-8", "replace").rstrip()
            if not line:
                continue
            self._got_log = True
            self._tail.append(line)
            self.logLine.emit(self.serial, line)
            # scrcpy 的报错是英文：给一句中文解释，并把原文附在下一行
            zh = explain(line)
            if zh and ("error" in line.lower() or "failed" in line.lower()
                       or "refused" in line.lower() or "unauthorized" in line.lower()):
                log_external(log, logging.WARNING, f"[{self.serial}] {zh}", line,
                             important=True)

    def _waiter(self) -> None:
        assert self._proc
        code = to_signed(self._proc.wait())
        reason = "killed" if self._stopping else ("normal" if code == 0 else "crashed")
        log_event(log, "MIRROR_STOP", important=True, serial=self.serial, code=code,
                  reason=reason,
                  duration_sec=round(time.time() - self._started_at, 1) if self._started_at else None)
        if reason == "crashed":
            # 崩溃时把最后几行输出留在日志里，便于判断是掉线还是参数问题
            for ln in [x for x in list(self._tail)[-5:] if x.strip()]:
                zh = explain(ln)
                if zh:
                    log_external(log, logging.WARNING, f"[{self.serial}] {zh}", ln, important=True)
                else:
                    log.warning("[%s] scrcpy 输出：%s", self.serial, ln)
        self.exited.emit(self.serial, code, reason)

    def _watchdog(self) -> None:
        if self._stopping or not self._proc:
            return
        if self._proc.poll() is None and not self._got_log:
            self.logLine.emit(self.serial, "[看门狗] 15 秒无任何输出，判定启动卡死，正在强制结束…")
            self.stop(graceful=False)

    # ---------- 停止 ----------
    def stop(self, graceful: bool = True) -> None:
        """停止会话；graceful=True 时先发关闭请求，超时再强杀。"""
        if not self._proc or self._proc.poll() is not None:
            return
        self._stopping = True
        try:
            self._proc.terminate()
        except Exception:
            pass
        try:
            self._proc.wait(timeout=3 if graceful else 1)
        except subprocess.TimeoutExpired:
            self._kill_tree()
        except Exception:
            pass

    def _kill_tree(self) -> None:
        """强杀子进程及其子进程树，避免残留 adb / scrcpy 进程。"""
        if not self._proc:
            return
        pid = self._proc.pid
        try:
            subprocess.run(["taskkill", "/F", "/T", "/PID", str(pid)],
                           capture_output=True, creationflags=CREATE_NO_WINDOW, timeout=10)
        except Exception:
            try:
                self._proc.kill()
            except Exception:
                pass


class SessionManager(QObject):
    """管理所有投屏会话，负责串行启动与退出后的收尾。"""

    started = Signal(str, int)
    exited = Signal(str, int, str)
    logLine = Signal(str, str)
    failed = Signal(str, str)
    changed = Signal(dict)              # serial -> running(bool)

    def __init__(self, adb: AdbClient, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self.adb = adb
        self.sessions: dict[str, ScrcpyRunner] = {}
        self._options: MirrorOptions | None = None
        self._kernel: Path | None = None
        self._env: dict[str, str] = {}

    # ---------- 启动 ----------
    def start_many(self, tasks: list[tuple[str, list[str]]], kernel_dir: Path,
                   work_dir: Path, options: MirrorOptions,
                   env: dict[str, str] | None = None) -> int:
        """批量启动多台设备：串行拉起，避免同时推 server 互相覆盖。"""
        if not tasks:
            return 0
        self._options = options
        self._kernel = Path(kernel_dir)
        self._env = env or {}
        # 预热 server（仅第一台，避免并发 push 互相覆盖）
        first = tasks[0][0]
        threading.Thread(target=self.adb.push_server, args=(first, kernel_dir), daemon=True).start()
        for i, (serial, args) in enumerate(tasks):
            QTimer.singleShot(i * START_GAP_MS, lambda s=serial, a=args, w=work_dir: self._start_one(s, a, w))
        return len(tasks)

    def _start_one(self, serial: str, args: list[str], work_dir: Path) -> None:
        """启动单台设备（批量启动内部实际调用的就是它）。"""
        if serial in self.sessions and self.sessions[serial].is_running:
            return
        runner = ScrcpyRunner(serial, args, self._kernel or Path("."), work_dir, self._env, self)
        runner.started.connect(self.started)
        runner.logLine.connect(self.logLine)
        runner.failed.connect(self.failed)
        runner.exited.connect(self._on_exited)
        self.sessions[serial] = runner
        if not runner.start():
            self.sessions.pop(serial, None)
            return
        self.changed.emit(self.running_map())

    def _on_exited(self, serial: str, code: int, reason: str) -> None:
        """子进程退出后的收尾：记时长、移出会话表、按需锁屏、撤销端口转发。"""
        self.sessions.pop(serial, None)
        self.changed.emit(self.running_map())
        opts = self._options
        if opts and opts.lock_on_close and reason in ("normal", "crashed"):
            try:
                self.adb.keyevent(serial, "223")   # KEYCODE_SLEEP：只熄屏，不会反点亮
                log.info("[%s] 已锁屏", serial)
            except AdbError as exc:
                log.warning("[%s] 锁屏失败（可能需开启「USB调试(安全设置)」）：%s", serial, exc)
            except Exception as exc:
                log.warning("[%s] 锁屏失败：%s", serial, exc)
        try:
            self.adb.remove_forwards(serial)
        except Exception:
            pass
        self.exited.emit(serial, code, reason)

    # ---------- 查询/停止 ----------
    def running_map(self) -> dict:
        """返回 {序列号: 是否在运行} 的快照。"""
        return {s: r.is_running for s, r in self.sessions.items()}

    def is_running(self, serial: str | None = None) -> bool:
        """该会话当前是否在运行。"""
        if serial is None:
            return any(r.is_running for r in self.sessions.values())
        r = self.sessions.get(serial)
        return bool(r and r.is_running)

    def stop(self, serial: str) -> None:
        """停止会话；graceful=True 时先发关闭请求，超时再强杀。"""
        r = self.sessions.get(serial)
        if r:
            r.stop()

    def stop_all(self, wait_ms: int = 3000) -> None:
        """停止全部会话并等待其退出。"""
        runners = list(self.sessions.values())
        for r in runners:
            r.stop()
        import time
        deadline = time.time() + wait_ms / 1000
        while time.time() < deadline and any(r.is_running for r in runners):
            time.sleep(0.05)
        for r in runners:
            if r.is_running:
                r._kill_tree()
