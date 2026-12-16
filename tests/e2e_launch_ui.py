"""集成测试：真实设备下走一遍「界面 → 会话 → scrcpy」启动与停止。"""
from __future__ import annotations

import os
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from PySide6.QtWidgets import QApplication          # noqa: E402

from scrcpy_toolbox import paths                    # noqa: E402
from scrcpy_toolbox.config import ConfigStore       # noqa: E402
from scrcpy_toolbox.logging_setup import setup_logging  # noqa: E402
from scrcpy_toolbox.ui.main_window import MainWindow     # noqa: E402


def pump(app, seconds: float) -> None:
    end = time.time() + seconds
    while time.time() < end:
        app.processEvents()
        time.sleep(0.05)


def main() -> int:
    paths.ensure_dirs()
    setup_logging(paths.logs_dir())
    app = QApplication([])
    win = MainWindow(ConfigStore())
    win.show()
    pump(app, 2.0)

    devices = [d for d in win.adb.devices() if d.online]
    if not devices:
        print("没有在线设备，跳过集成测试")
        return 0
    serial = devices[0].serial
    win._on_devices(devices)
    pump(app, 0.5)
    print("设备:", serial, "| 勾选:", win.pages_mirror.checked_serials())

    o = win.mirror_options()
    o.bitrate_mbps = "8"
    o.always_on_top = True
    win._launch([serial], o)
    pump(app, 12.0)
    print("会话:", win.sessions.running_map())
    running = win.sessions.is_running(serial)
    print("投屏窗口进程:", [r.pid for r in win.sessions.sessions.values()])
    win._stop_all()
    pump(app, 4.0)
    print("停止后:", win.sessions.running_map())
    print("BUTTON:", win.pages_mirror.btn_launch.text())
    print("E2E UI", "通过" if running else "失败")
    sys.stdout.flush()
    os._exit(0 if running else 1)


if __name__ == "__main__":
    raise SystemExit(main())
