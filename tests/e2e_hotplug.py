"""热插拔验证：断开/连接无线设备时，watcher 是否实时推送（需泵事件循环）。"""
from __future__ import annotations

import os
import subprocess
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from PySide6.QtCore import QCoreApplication             # noqa: E402

from scrcpy_toolbox.core.adb import AdbClient           # noqa: E402
from scrcpy_toolbox.core.devices import DeviceWatcher   # noqa: E402

KERNEL = Path(r"D:\Program Files\scrcpy-win64-v5.0.1")
ADB = KERNEL / "adb.exe"
SERIAL = "192.168.1.50:5555"

app = QCoreApplication([])
adb = AdbClient(ADB)
events: list[tuple[float, list]] = []
t0 = time.time()


def pump(seconds: float) -> None:
    end = time.time() + seconds
    while time.time() < end:
        app.processEvents()
        time.sleep(0.05)


def on_devices(devs):
    events.append((time.time() - t0, [(d.serial, d.state) for d in devs]))
    print(f"  [{time.time() - t0:5.1f}s] {[(d.serial, d.state) for d in devs]}", flush=True)


def run(*args):
    return subprocess.run([str(ADB), *args], capture_output=True, text=True,
                          creationflags=0x08000000, timeout=60).stdout.strip()


print("初始 adb devices:", run("devices"), flush=True)
w = DeviceWatcher(adb, poll_interval=2.0)
w.devicesChanged.connect(on_devices)
w.start()
pump(3)

print("→ 断开无线", flush=True)
print(" ", run("disconnect", SERIAL), flush=True)
pump(5)

print("→ 重新连接无线", flush=True)
print(" ", run("connect", SERIAL), flush=True)
pump(7)

w.stop()
w.wait(3000)
print(f"\n共收到 {len(events)} 次推送：", flush=True)
for t, devs in events:
    print(f"  {t:5.1f}s  {devs}", flush=True)
offline = any(len(d) == 0 for _t, d in events)
online = any(len(d) > 0 for _t, d in events)
ok = offline and online
print("热插拔", "通过" if ok else "失败（断开/上线事件不全）", flush=True)
os._exit(0 if ok else 1)
