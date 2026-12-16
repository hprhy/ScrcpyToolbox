"""内存稳定性探针：模拟长时间使用，观察工作集与对象数是否持续增长。

做法（不需要真机、不弹窗口，离屏运行）：
1. 建主窗口，反复往日志页灌日志（这是最容易无限增长的地方）；
2. 反复制造"投屏会话开始/结束"（往 sessions 里塞和删，模拟开关投屏）；
3. 反复调用输入法守卫（模拟投屏窗口出现/消失）；
4. 每 5 秒记录一次工作集（RSS）与 gc 对象数，最后给出斜率判断。

用法：python tests/memory_probe.py [秒数，默认 90]
判定：后 2/3 时段的 RSS 增长 < 15MB 且对象数不持续上升 → 通过。
"""
from __future__ import annotations

import ctypes
import gc
import os
import sys
import time
from ctypes import wintypes
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from PySide6.QtWidgets import QApplication          # noqa: E402

from scrcpy_toolbox.config import ConfigStore        # noqa: E402
from scrcpy_toolbox.ui.main_window import MainWindow  # noqa: E402


class PROCESS_MEMORY_COUNTERS(ctypes.Structure):
    _fields_ = [("cb", wintypes.DWORD), ("PageFaultCount", wintypes.DWORD),
                ("PeakWorkingSetSize", ctypes.c_size_t), ("WorkingSetSize", ctypes.c_size_t),
                ("QuotaPeakPagedPoolUsage", ctypes.c_size_t),
                ("QuotaPagedPoolUsage", ctypes.c_size_t),
                ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t),
                ("QuotaNonPagedPoolUsage", ctypes.c_size_t),
                ("PagefileUsage", ctypes.c_size_t), ("PeakPagefileUsage", ctypes.c_size_t)]


_kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
_psapi = ctypes.WinDLL("psapi", use_last_error=True)
_kernel32.GetCurrentProcess.restype = wintypes.HANDLE
_psapi.GetProcessMemoryInfo.argtypes = [wintypes.HANDLE,
                                        ctypes.POINTER(PROCESS_MEMORY_COUNTERS),
                                        wintypes.DWORD]
_psapi.GetProcessMemoryInfo.restype = wintypes.BOOL


def rss_mb() -> float:
    """当前进程工作集（Windows 任务管理器里的"内存"）。"""
    counters = PROCESS_MEMORY_COUNTERS()
    counters.cb = ctypes.sizeof(counters)
    if _psapi.GetProcessMemoryInfo(_kernel32.GetCurrentProcess(),
                                   ctypes.byref(counters), counters.cb):
        return counters.WorkingSetSize / 1024 / 1024
    return -1.0


def main() -> int:
    seconds = int(sys.argv[1]) if len(sys.argv) > 1 else 90
    app = QApplication([])
    win = MainWindow(ConfigStore())
    page = win.pages_log
    ime = win.ime

    print(f"开始测量（{seconds} 秒）：初始 RSS {rss_mb():.1f} MB", flush=True)
    samples: list[tuple[float, float, int]] = []
    t0 = time.time()
    last = 0.0

    while time.time() - t0 < seconds:
        # 1) 灌日志：每轮 200 行，远超正常使用强度
        for i in range(200):
            page.append("INFO", f"压力测试 第{i}行 事件=DUMMY seq={i}")
        # 2) 模拟投屏开关：会话表反复增删
        for _ in range(20):
            win.sessions.sessions["192.168.1.99:5555"] = object()
            win.sessions.sessions.pop("192.168.1.99:5555", None)
        # 3) 输入法守卫：塞一个假句柄再清理
        ime._saved[0xDEADBEEF] = 0
        ime.prune()
        app.processEvents()
        time.sleep(0.05)

        now = time.time() - t0
        if now - last >= 5:
            last = now
            gc.collect()
            samples.append((now, rss_mb(), len(gc.get_objects())))
            print(f"  t={now:5.1f}s  RSS={samples[-1][1]:6.1f} MB  对象数={samples[-1][2]}", flush=True)

    ok = True
    if len(samples) >= 3:
        tail = samples[len(samples) // 3:]
        growth = tail[-1][1] - tail[0][1]
        obj_growth = tail[-1][2] - tail[0][2]
        print(f"后段（{tail[0][0]:.0f}s 起）RSS 增长 {growth:+.1f} MB，对象数变化 {obj_growth:+d}", flush=True)
        ok = growth < 15 and obj_growth < 20000
    print("内存探针:", "通过" if ok else "疑似泄漏")
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
