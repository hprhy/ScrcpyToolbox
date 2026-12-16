"""附加设置帮助气泡：3 秒悬停延时 + 不注册原生 tooltip。"""
from __future__ import annotations

import os
import sys
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from PySide6.QtCore import QEvent, QPointF, Qt          # noqa: E402
from PySide6.QtGui import QEnterEvent                   # noqa: E402
from PySide6.QtTest import QTest                        # noqa: E402
from PySide6.QtWidgets import QApplication, QToolTip    # noqa: E402

from scrcpy_toolbox import constants as C               # noqa: E402
from scrcpy_toolbox.ui.widgets.hint_checkbox import HintCheckBox  # noqa: E402


def main() -> int:
    app = QApplication([])
    calls: list[tuple] = []
    orig_show, orig_hide = QToolTip.showText, QToolTip.hideText
    QToolTip.showText = staticmethod(lambda *a, **k: calls.append(a))
    QToolTip.hideText = staticmethod(lambda: calls.append(("hide",)))

    fails: list[str] = []

    def check(name: str, cond: bool) -> None:
        print(("PASS " if cond else "FAIL ") + name)
        if not cond:
            fails.append(name)

    try:
        cb = HintCheckBox("主界面置顶", "测试帮助文本")
        cb.show()

        check("不再注册原生 tooltip", cb.toolTip() == "")
        check("延时常量为 3000ms", C.HINT_HOVER_DELAY_MS == 3000)
        check("计时器间隔为 3000ms", cb._timer.interval() == 3000)

        # 悬停：启动计时器，但 3 秒内不弹
        cb.enterEvent(QEnterEvent(QPointF(5, 5), QPointF(5, 5), QPointF(5, 5)))
        check("悬停后计时器启动", cb._timer.isActive())
        QTest.qWait(80)
        app.processEvents()
        check("3 秒内不弹出气泡", not calls)

        # 到点弹出（直接触发槽，等价于计时器超时）
        cb._show_hint()
        check("到点弹出且只弹一次", len(calls) == 1)
        if calls:
            args = calls[0]
            check("气泡文本正确", args[1] == "测试帮助文本")
            check("显示时长 8000ms", args[4] == C.HINT_SHOW_MS)

        # 移开：计时器停止 + 隐藏气泡
        calls.clear()
        cb.leaveEvent(QEvent(QEvent.Leave))
        check("移开后计时器停止", not cb._timer.isActive())
        check("移开后隐藏气泡", ("hide",) in calls)
    finally:
        QToolTip.showText, QToolTip.hideText = orig_show, orig_hide

    print("全部通过" if not fails else f"{len(fails)} 个失败")
    sys.stdout.flush()
    os._exit(0 if not fails else 1)


if __name__ == "__main__":
    raise SystemExit(main())
