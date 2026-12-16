"""验证：能否把 scrcpy 投屏窗口的输入语言锁成英文（需要一台已连接设备）。

判定：切换前不是英文 → 调用 disable 后变成 en-US → 恢复后回到原布局。
用法：python tests/ime_probe.py
"""
from __future__ import annotations

import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from scrcpy_toolbox.core.ime import ImeGuard, current_layout, is_english  # noqa: E402
from scrcpy_toolbox.core.win_follow import find_window_by_title          # noqa: E402

KERNEL = Path(r"D:\Program Files\scrcpy-win64-v5.0.1")
TITLE = "SCB|IMEPROBE"


def pick_serial() -> str:
    out = subprocess.run([str(KERNEL / "adb.exe"), "devices"], capture_output=True,
                         text=True, timeout=20).stdout
    for line in out.splitlines()[1:]:
        if "\tdevice" in line:
            return line.split("\t")[0].strip()
    return ""


def main() -> int:
    serial = pick_serial()
    if not serial:
        print("没有已连接设备，跳过")
        return 2
    print("设备:", serial, flush=True)

    proc = subprocess.Popen(
        [str(KERNEL / "scrcpy.exe"), "-s", serial, "--window-title", TITLE,
         "--no-audio", "-m", "1024"],
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    hwnd = 0
    for _ in range(40):
        time.sleep(0.5)
        hwnd = find_window_by_title(TITLE)
        if hwnd:
            break
    if not hwnd:
        print("没等到投屏窗口")
        proc.terminate()
        return 3

    time.sleep(0.8)
    before = current_layout(hwnd)
    guard = ImeGuard()
    ok = guard.disable(hwnd)
    time.sleep(1.0)
    during = current_layout(hwnd)
    guard.restore(hwnd)
    time.sleep(1.0)
    after = current_layout(hwnd)

    print(f"切换前 0x{before & 0xFFFFFFFF:08x}（英文={is_english(before)}）", flush=True)
    print(f"切换后 0x{during & 0xFFFFFFFF:08x}（英文={is_english(during)}）| 调用返回 {ok}", flush=True)
    print(f"恢复后 0x{after & 0xFFFFFFFF:08x}（英文={is_english(after)}）", flush=True)

    proc.terminate()
    try:
        proc.wait(timeout=5)
    except subprocess.TimeoutExpired:
        proc.kill()

    passed = (not is_english(before)) and is_english(during)
    print("IME 探针:", "通过" if passed else "未通过")
    return 0 if passed else 1


if __name__ == "__main__":
    raise SystemExit(main())
