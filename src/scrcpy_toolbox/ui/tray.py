"""系统托盘控制器。

职责单一：管理托盘图标与右键菜单，把「点 X 收进托盘」这件事从主窗口里拆出来。
主窗口只关心两件事：把窗口藏起来、真正退出；托盘只负责发出这两个信号。

行为约定（与 1.2.4 变更说明一致）：
- 托盘可用时：点 X → 隐藏窗口，程序继续在后台跑（投屏/录屏不中断）
- 托盘不可用（极少见，如精简系统）：点 X 直接退出，避免窗口消失却关不掉
- 是否启用该行为由配置项 `minimize_to_tray` 控制，用户可在「安全与隐私」页切换
"""
from __future__ import annotations

import logging

from PySide6.QtCore import QObject, Signal
from PySide6.QtGui import QIcon
from PySide6.QtWidgets import QMenu, QSystemTrayIcon, QWidget

from .. import paths

log = logging.getLogger("ui.tray")


class TrayController(QObject):
    """托盘图标 + 菜单。懒创建：只有真的要隐藏窗口时才建，避免白占托盘位。"""

    showRequested = Signal()   # 双击图标 / 菜单「显示主窗口」
    quitRequested = Signal()   # 菜单「退出」

    def __init__(self, parent: QWidget, title: str, fallback_icon: QIcon | None = None) -> None:
        super().__init__(parent)
        self._parent = parent
        self._title = title
        self._fallback = fallback_icon
        self._tray: QSystemTrayIcon | None = None
        self._tip_shown = False

    # ---------------- 能力判断 ----------------
    @staticmethod
    def available() -> bool:
        """系统是否支持托盘图标。"""
        try:
            return QSystemTrayIcon.isSystemTrayAvailable()
        except Exception:
            return False

    def is_visible(self) -> bool:
        """托盘图标当前是否可见。"""
        return bool(self._tray and self._tray.isVisible())

    # ---------------- 创建 / 销毁 ----------------
    def ensure(self) -> bool:
        """确保托盘图标已创建。返回 False 表示当前环境用不了托盘。"""
        if self._tray is not None:
            self._tray.show()
            return True
        if not self.available():
            log.warning("系统托盘不可用，无法最小化到托盘")
            return False

        icon_path = paths.resource("app.ico")
        icon = QIcon(str(icon_path)) if icon_path.exists() else (self._fallback or QIcon())
        tray = QSystemTrayIcon(icon, self._parent)
        tray.setToolTip(self._title)

        menu = QMenu(self._parent)
        act_show = menu.addAction("显示主窗口")
        act_show.triggered.connect(self.showRequested.emit)
        menu.addSeparator()
        act_quit = menu.addAction("退出")
        act_quit.triggered.connect(self.quitRequested.emit)
        tray.setContextMenu(menu)

        # 左键单击与双击都算「我要看窗口」；右键由菜单接管
        tray.activated.connect(self._on_activated)
        # 点系统通知气泡也恢复主窗口（手机消息推送用）
        tray.messageClicked.connect(self.showRequested.emit)
        tray.show()
        self._tray = tray
        log.info("托盘图标已创建")
        return True

    def hide(self) -> None:
        """真正退出时调用，避免任务栏右侧留下幽灵图标。"""
        if self._tray is not None:
            self._tray.hide()

    def _on_activated(self, reason) -> None:
        if reason in (QSystemTrayIcon.Trigger, QSystemTrayIcon.DoubleClick):
            self.showRequested.emit()

    # ---------------- 首次提示 ----------------
    def tip_once(self, title: str, text: str, msec: int = 4000) -> None:
        """只在第一次隐藏时提醒一次，避免每次都弹。"""
        if self._tray is None or self._tip_shown:
            return
        try:
            self._tray.showMessage(title, text, QSystemTrayIcon.Information, msec)
            self._tip_shown = True
        except Exception as exc:
            log.debug("托盘提示失败：%s", exc)

    def notify(self, title: str, text: str, msec: int = 7000) -> bool:
        """弹一条系统通知气泡（托盘图标未创建会先创建）；返回是否成功。"""
        if not self.ensure():
            return False
        try:
            self._tray.showMessage(title, text, QSystemTrayIcon.Information, msec)
            return True
        except Exception as exc:
            log.debug("系统通知失败：%s", exc)
            return False
