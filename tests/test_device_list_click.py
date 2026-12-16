"""多设备列表勾选行为测试：整行点击 / 勾选框点击 / 取消后不自动还原。"""
from __future__ import annotations

import os
import sys
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from PySide6.QtCore import QPoint, Qt              # noqa: E402
from PySide6.QtTest import QTest                   # noqa: E402
from PySide6.QtWidgets import QApplication         # noqa: E402

from scrcpy_toolbox.core.adb import Device         # noqa: E402
from scrcpy_toolbox.ui.widgets.device_list import DeviceList  # noqa: E402

DEVS = [Device("AAA111", "device", "M1"), Device("BBB222", "device", "M2")]


def click(lst: DeviceList, item_index: int, x_offset: int) -> None:
    item = lst.item(item_index)
    rect = lst.visualItemRect(item)
    QTest.mouseClick(lst.viewport(), Qt.LeftButton,
                     pos=QPoint(rect.x() + x_offset, rect.center().y()))


def main() -> int:
    app = QApplication([])
    lst = DeviceList()
    lst.resize(460, 120)
    lst.show()
    lst.set_devices(DEVS)
    app.processEvents()

    fails: list[str] = []

    def check(name: str, cond: bool) -> None:
        print(("PASS " if cond else "FAIL ") + name)
        if not cond:
            fails.append(name)

    check("首次出现自动勾选全部", lst.checked_serials() == {"AAA111", "BBB222"})

    # 点文字区（x 偏移 140，远超勾选框）→ 取消第一台
    click(lst, 0, 140)
    app.processEvents()
    check("点文字区可取消勾选", "AAA111" not in lst.checked_serials())

    # 再点一次 → 重新勾上
    click(lst, 0, 140)
    app.processEvents()
    check("点文字区可重新勾选", "AAA111" in lst.checked_serials())

    # 点勾选框（x 偏移 10）→ 只切换一次，不应被行点击抵消
    before = lst.checked_serials()
    click(lst, 1, 10)
    app.processEvents()
    after = lst.checked_serials()
    check("点勾选框只切换一次", before != after and len(before ^ after) == 1)

    # 全部取消后刷新列表：不能被自动还原
    for i in range(lst.count()):
        lst.item(i).setCheckState(Qt.Unchecked)
    lst.set_devices(DEVS, keep=lst.checked_serials())
    app.processEvents()
    check("取消后刷新不回弹", lst.checked_serials() == set())

    # 新插入一台设备 → 只勾选新设备
    devs2 = DEVS + [Device("CCC333", "device", "M3")]
    lst.set_devices(devs2, keep=lst.checked_serials())
    app.processEvents()
    check("新设备自动勾选且不影响旧选择", lst.checked_serials() == {"CCC333"})

    print("全部通过" if not fails else f"{len(fails)} 个失败")
    sys.stdout.flush()
    os._exit(0 if not fails else 1)


if __name__ == "__main__":
    raise SystemExit(main())
