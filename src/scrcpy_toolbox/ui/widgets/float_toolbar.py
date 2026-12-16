"""悬浮工具栏：跟随 scrcpy 投屏窗口，一键执行手机操作。"""
from __future__ import annotations

import logging
import threading

from PySide6.QtCore import QPoint, Qt, QTimer, Signal
from PySide6.QtGui import QGuiApplication
from PySide6.QtWidgets import QFrame, QHBoxLayout, QPushButton, QWidget

from ...core import win_follow as wf
from ...core.adb import AdbClient

log = logging.getLogger("float")

BUTTONS = [
    ("◀", "返回键", "4"),
    ("●", "回到桌面", "3"),
    ("■", "多任务", "187"),
    ("−", "音量减", "25"),
    ("＋", "音量加", "24"),
    ("⏻", "电源键（开关屏幕）", "26"),
]


class FloatToolbar(QWidget):
    closeRequested = Signal(str)
    screenshotRequested = Signal(str)

    def __init__(self, serial: str, adb: AdbClient, pid: int = 0,
                 parent: QWidget | None = None) -> None:
        super().__init__(None, Qt.Tool | Qt.FramelessWindowHint
                         | Qt.WindowStaysOnTopHint | Qt.NoDropShadowWindowHint)
        self.serial = serial
        self.adb = adb
        self.pid = pid
        self._hwnd = 0
        self._attached = False
        self._fullscreen = False
        from ...core.naming import safe_serial
        self.setWindowTitle(f"SCB-Float-{safe_serial(serial)}")
        self.setAttribute(Qt.WA_TranslucentBackground)

        body = QFrame(self)
        body.setObjectName("floatBar")
        lay = QHBoxLayout(body)
        lay.setContentsMargins(6, 4, 6, 4)
        lay.setSpacing(2)
        for text, tip, _key in BUTTONS:
            btn = QPushButton(text, body)
            btn.setObjectName("floatBtn")
            btn.setToolTip(tip)
            btn.clicked.connect(lambda _c=False, k=_key, t=tip: self._key(k, t))
            lay.addWidget(btn)

        shot = QPushButton("⤓", body)
        shot.setObjectName("floatBtn")
        shot.setToolTip("截屏保存到电脑")
        shot.clicked.connect(lambda: self.screenshotRequested.emit(self.serial))
        lay.addWidget(shot)

        close = QPushButton("✕", body)
        close.setObjectName("floatBtnClose")
        close.setToolTip("关闭投屏")
        close.clicked.connect(lambda: self.closeRequested.emit(self.serial))
        lay.addWidget(close)

        outer = QHBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.addWidget(body)
        body.adjustSize()
        self.adjustSize()

        self._timer = QTimer(self)
        self._timer.setInterval(250)
        self._timer.timeout.connect(self._follow)

    # ---------- 生命周期 ----------
    def start(self) -> None:
        """开始跟随目标窗口（定时刷新位置与状态）。"""
        self.show()
        self._timer.start()

    def stop(self) -> None:
        """停止跟随并关闭浮动工具条。"""
        self._timer.stop()
        self.hide()
        self.deleteLater()

    # ---------- 跟随 ----------
    def _resolve_host(self) -> int:
        """找到工具条要跟随的那个窗口。"""
        from ...core.naming import safe_serial
        tag = safe_serial(self.serial)
        hwnd = wf.find_window_by_title(f"SCB|{tag}")
        if not hwnd:
            hwnd = wf.find_window_by_title(f"SCB|{tag}(F)")
        if not hwnd and self.pid:
            hwnd = wf.find_window_by_pid(self.pid)
        return hwnd

    def _follow(self) -> None:
        """跟随目标窗口的位置与可见性，窗口消失则自动收起。"""
        if not self._hwnd or not wf.is_window(self._hwnd):
            self._hwnd = self._resolve_host()
            self._attached = False
            if not self._hwnd:
                if self.isVisible():
                    self.hide()
                return
            if not self.isVisible():
                self.show()
        if not self._attached:
            wf.set_owner(int(self.winId()), self._hwnd)
            wf.bring_to_front(int(self.winId()))
            self._attached = True

        if wf.is_minimized(self._hwnd):
            if self.isVisible():
                self.hide()
            return

        left, top, right, bottom = wf.get_window_rect(self._hwnd)
        if right <= left or bottom <= top:
            return

        screen = QGuiApplication.screenAt(QPoint(left + 40, top + 40)) or self.screen()
        dpr = screen.devicePixelRatio() if screen else 1.0
        screen_rect = screen.geometry() if screen else None

        full = bool(screen_rect) and (right - left) >= screen_rect.width() - 8 and \
            (bottom - top) >= screen_rect.height() - 8
        self._fullscreen = full

        if full:
            # 全屏时收为顶部热区：鼠标接近屏幕上沿才弹出
            cursor = QGuiApplication.primaryScreen().geometry()
            from PySide6.QtGui import QCursor
            pos = QCursor.pos()
            if pos.y() - cursor.y() > 6:
                if self.isVisible():
                    self.hide()
                return
            if not self.isVisible():
                self.show()
                wf.bring_to_front(int(self.winId()))
            x = int(left / dpr) + 80
            y = int(top / dpr) + 4
            self.move(max(0, x), max(0, y))
            return

        if not self.isVisible():
            self.show()
        x = int(left / dpr) + 8
        y = int((top - self.height() * dpr - 4) / dpr)
        if y < 0:
            y = int(top / dpr) + 4
        self.move(max(0, x), max(0, y))

    # ---------- 操作 ----------
    def _key(self, code: str, tip: str) -> None:
        """生成跟随目标的唯一键（序列号哈希，避免暴露 IP）。"""
        def run() -> None:
            """跟随循环：窗口动了就跟着动，窗口没了就自动收起。"""
            try:
                self.adb.keyevent(self.serial, code)
            except Exception as exc:
                log.warning("悬浮栏 %s 执行失败：%s", tip, exc)

        threading.Thread(target=run, daemon=True).start()
