"""离屏渲染各页面为 PNG，用于视觉检查。"""
from __future__ import annotations

import os
import sys
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from PySide6.QtWidgets import QApplication  # noqa: E402

from scrcpy_toolbox import paths  # noqa: E402
from scrcpy_toolbox.config import ConfigStore  # noqa: E402
from scrcpy_toolbox.core.adb import Device  # noqa: E402
from scrcpy_toolbox.logging_setup import setup_logging  # noqa: E402
from scrcpy_toolbox.ui.main_window import MainWindow  # noqa: E402

OUT = Path(__file__).resolve().parents[1] / "_build"
NAMES = ["01-投屏", "02-无线", "03-素材", "04-工具", "05-日志", "06-安全"]


def main() -> int:
    paths.ensure_dirs()
    setup_logging(paths.logs_dir())
    app = QApplication([])
    qss = (Path(__file__).resolve().parents[1]
           / "src/scrcpy_toolbox/ui/theme/pink.qss").read_text(encoding="utf-8")
    app.setStyleSheet(qss)
    win = MainWindow(ConfigStore())
    win.resize(760, 820)
    win.show()
    win._on_devices([Device("5347e505", "device", "23127PN0CC"),
                     Device("192.168.1.23:5555", "device", "Redmi Pad")])
    app.processEvents()
    OUT.mkdir(parents=True, exist_ok=True)
    for i, name in enumerate(NAMES):
        win.nav.setCurrentRow(i)
        app.processEvents()
        win.stack.currentWidget().grab().save(str(OUT / f"{name}.png"))
        print("saved", name)
    sys.stdout.flush()
    os._exit(0)


if __name__ == "__main__":
    raise SystemExit(main())
