"""带悬停说明的复选框（悬停 3 秒后才弹出帮助气泡）。"""
from __future__ import annotations

from PySide6.QtCore import QPoint, QRect, Qt, QTimer
from PySide6.QtWidgets import QCheckBox, QToolTip, QWidget

from ...constants import HINT_HOVER_DELAY_MS, HINT_SHOW_MS


class HintCheckBox(QCheckBox):
    def __init__(self, text: str, hint: str = "", parent: QWidget | None = None) -> None:
        super().__init__(text, parent)
        self.hint = hint
        # 自管气泡：不再 setToolTip，避免 Qt 原生 ~700ms 提示抢先弹出、两套并存
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.setInterval(HINT_HOVER_DELAY_MS)
        self._timer.timeout.connect(self._show_hint)
        if hint:
            self.setCursor(Qt.WhatsThisCursor)

    # ---------- 悬停 ----------
    def enterEvent(self, event) -> None:  # noqa: N802
        """鼠标进入后开始计时，悬停足够久才弹出帮助气泡。"""
        if self.hint:
            self._timer.start()
        super().enterEvent(event)

    def leaveEvent(self, event) -> None:  # noqa: N802
        """鼠标离开时取消计时并收起气泡。"""
        self._cancel()
        super().leaveEvent(event)

    def hideEvent(self, event) -> None:  # noqa: N802
        """控件被隐藏时清理定时器与气泡，避免残留。"""
        self._cancel()
        super().hideEvent(event)

    def _cancel(self) -> None:
        if self._timer.isActive():
            self._timer.stop()
        QToolTip.hideText()

    def _show_hint(self) -> None:
        if not self.hint or not self.isVisible():
            return
        # 气泡放在控件右侧，不遮挡文字，也不会被移向气泡的动作打断
        pos = self.mapToGlobal(QPoint(self.width() + 10, 0))
        QToolTip.showText(pos, self.hint, self, QRect(), HINT_SHOW_MS)
