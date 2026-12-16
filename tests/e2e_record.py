"""端到端：素材页「开始录屏 / 停止录屏」真实跑一遍。"""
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
        print("没有在线设备，跳过")
        return 0
    win._on_devices(devices)
    pump(app, 0.5)

    page = win.pages_capture
    before = set(p.name for p in page.win.records_dir.rglob("*.mp4"))
    page._start_record()
    pump(app, 3.0)
    print("录制中:", page.is_recording, "| 按钮:", page.btn_record.text())
    pump(app, 4.0)
    page._stop_record()
    pump(app, 4.0)
    print("停止后:", page.is_recording, "| 按钮:", page.btn_record.text())

    after = set(p.name for p in page.win.records_dir.rglob("*.mp4"))
    new = after - before
    sizes = [p.stat().st_size for p in page.win.records_dir.rglob("*.mp4") if p.name in new]
    ok = bool(new) and all(s > 1024 for s in sizes)
    print("新增录像:", new, sizes)
    print("E2E 录屏", "通过" if ok else "失败")
    sys.stdout.flush()
    os._exit(0 if ok else 1)


if __name__ == "__main__":
    raise SystemExit(main())
