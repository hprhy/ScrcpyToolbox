"""离屏冒烟测试：验证界面可构建、控件联动、参数拼装。"""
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


def main() -> int:
    paths.ensure_dirs()
    setup_logging(paths.logs_dir())
    app = QApplication([])
    win = MainWindow(ConfigStore())
    win.show()
    app.processEvents()

    print("内核:", win.kernel_dir)
    print("页数:", win.stack.count(), "| 导航项:", win.nav.count())

    win._on_devices([Device("ABC123", "device", "冒烟机型")])
    app.processEvents()
    print("标题:", win.pages_mirror.lbl_title.text())
    print("勾选:", win.pages_mirror.checked_serials())

    mp = win.pages_mirror
    mp.cb_vd.setChecked(True)
    mp.cb_rotate.setChecked(True)
    mp.cb_float.setChecked(True)
    mp.cb_record.setChecked(True)
    app.processEvents()
    o = win.mirror_options()
    print("第二桌面尺寸可编辑:", mp.cmb_vd_size.isEnabled(),
          "| 旋转可编辑:", mp.cmb_orient.isEnabled())
    print("选项:", o.new_display, o.orientation, o.float_toolbar, o.record_on_start)
    print("命令行:", win.pages_tools.txt_cmd.toPlainText()[:160])

    # 输入法守卫接线检查：没有运行中的会话时应为空操作，不报错
    print("IME 守卫:", hasattr(win, "ime"), "| 定时器:", win._ime_timer.interval())
    win._sync_ime()

    for i in range(win.stack.count()):
        win.nav.setCurrentRow(i)
        app.processEvents()
    print("所有页面切换正常")

    print("SMOKE OK")
    sys.stdout.flush()
    os._exit(0)


if __name__ == "__main__":
    raise SystemExit(main())
