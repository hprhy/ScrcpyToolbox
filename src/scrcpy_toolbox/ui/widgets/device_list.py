"""轻提示与设备复选框列表。"""
from __future__ import annotations

import logging

from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QColor
from PySide6.QtWidgets import QLabel, QListWidget, QListWidgetItem, QWidget

from ...core.adb import Device

log = logging.getLogger("device_list")


class Toast(QLabel):
    """浮在父窗口右下角、1.8 秒自动消失的提示条。"""

    def __init__(self, parent: QWidget) -> None:
        super().__init__(parent)
        self.setAttribute(Qt.WA_TransparentForMouseEvents)
        self.setAlignment(Qt.AlignCenter)
        self.setWordWrap(True)
        self.setStyleSheet(
            "background: rgba(42,42,52,235); color:#FFFFFF; border-radius:8px;"
            "padding:8px 14px; font-size:12px;"
        )
        self.hide()
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.timeout.connect(self.hide)

    def show_text(self, text: str, msec: int = 1800) -> None:
        """在右下角弹出一条提示，msec 毫秒后自动消失。"""
        parent = self.parentWidget()
        if not parent:
            return
        self.setText(text)
        self.adjustSize()
        self.setFixedWidth(min(max(self.width(), 180), max(parent.width() - 40, 180)))
        self.adjustSize()
        x = parent.width() - self.width() - 18
        y = parent.height() - self.height() - 18
        self.move(max(8, x), max(8, y))
        self.raise_()
        self.show()
        self._timer.start(msec)


class DeviceList(QListWidget):
    """可勾选的设备列表：序列号 + 型号 + 连接方式。点整行任意位置都能勾选。"""

    # 勾选框命中区宽度（px）：落在这里由 Qt 自己切换，避免二次切换抵消
    INDICATOR_HIT = 26

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setSelectionMode(QListWidget.NoSelection)
        self.setUniformItemSizes(True)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.setTextElideMode(Qt.ElideRight)
        self.setMinimumHeight(86)
        self.setMaximumHeight(112)
        self._seen: set[str] = set()

    # ---------- 交互：点整行即可勾选 ----------
    def mousePressEvent(self, event) -> None:  # noqa: N802
        """整行可点选：点勾选框只切换勾选，点其它区域切换选中行。"""
        super().mousePressEvent(event)
        if event.button() != Qt.LeftButton:
            return
        pos = event.position().toPoint()
        item = self.itemAt(pos)
        if item is None or not (item.flags() & Qt.ItemIsEnabled):
            return
        rect = self.visualItemRect(item)
        if pos.x() - rect.x() <= self.INDICATOR_HIT:
            return   # 点在勾选框上，Qt 已切换
        item.setCheckState(
            Qt.Unchecked if item.checkState() == Qt.Checked else Qt.Checked)

    def set_devices(self, devices: list[Device], keep: set[str] | None = None,
                    fallback_checked: set[str] | None = None) -> None:
        """刷新设备列表，保留原有勾选，新设备默认勾选。"""
        if keep is not None:
            prev = set(keep)
        else:
            prev = set(self.checked_serials())
            if not prev and fallback_checked:
                prev = set(fallback_checked)
        online = {d.serial for d in devices if d.online}
        self.clear()
        for dev in devices:
            item = QListWidgetItem(dev.display)
            item.setData(Qt.UserRole, dev.serial)
            item.setFlags(item.flags() | Qt.ItemIsUserCheckable)
            # 已勾选的保持；首次出现的新设备默认勾选；用户手动取消的不会自动回来
            checked = (dev.serial in prev) or (dev.online and dev.serial not in self._seen)
            item.setCheckState(Qt.Checked if checked else Qt.Unchecked)
            if not dev.online:
                item.setForeground(QColor("#B4B4C0"))
                item.setFlags(item.flags() & ~Qt.ItemIsEnabled)
                item.setCheckState(Qt.Unchecked)
                item.setToolTip(f"设备状态：{dev.state}（请在手机上确认授权）")
            else:
                item.setToolTip(dev.serial)
            self.addItem(item)
        self._seen = online

    def checked_serials(self) -> set[str]:
        """返回被勾选的设备序列号。"""
        out: set[str] = set()
        for i in range(self.count()):
            it = self.item(i)
            if it.checkState() == Qt.Checked:
                out.add(str(it.data(Qt.UserRole)))
        return out

    def online_serials(self) -> set[str]:
        """返回所有在线设备的序列号。"""
        return {str(self.item(i).data(Qt.UserRole)) for i in range(self.count())}

    def count_online(self) -> int:
        """在线设备数量。"""
        return self.count()
