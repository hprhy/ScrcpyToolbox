"""桌面右下角消息通知卡片。

为什么不只用系统托盘气泡：Windows 11 的「通知 / 专注助手」设置、静默安装包
缺少 AppUserModelID 时，QSystemTrayIcon.showMessage 调用成功但界面完全不显示。
自绘卡片始终置顶、不依赖任何系统通知设置，保证消息能看到。
"""
from __future__ import annotations

import time

from PySide6.QtCore import (
    QEasingCurve, QEvent, QPropertyAnimation, Qt, QTimer, Signal,
)
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (
    QFrame, QGraphicsDropShadowEffect, QHBoxLayout, QLabel, QPushButton,
    QVBoxLayout, QWidget,
)

_QSS = """
QFrame#noticeCard {
    background: #FFFFFF;
    border: 1px solid #DFE2E8;
    border-radius: 14px;
}
QLabel#noticeBadge {
    background: #DE5578;
    color: #FFFFFF;
    border-radius: 11px;
    font-size: 20px;
    font-weight: 700;
}
/* 主次：消息正文最大加粗；应用名 / 发送人 / 时间缩小、不加粗 */
QLabel#noticeAppText { color: #000000; font-size: 12px; font-weight: 500; }
QLabel#noticeTitle { color: #000000; font-size: 13px; font-weight: 500; }
QLabel#noticeText { color: #000000; font-size: 16px; font-weight: 700; }
QLabel#noticeTime { color: #000000; font-size: 12px; font-weight: 400; }
QPushButton#noticeClose {
    color: #000000;
    background: transparent;
    border: none;
    font-size: 15px;
    font-weight: 400;
    padding: 0;
}
QPushButton#noticeClose:hover { background: #F0F0F3; color: #000000; border-radius: 4px; }
"""


def _badge_text(app: str) -> str:
    """取应用徽标里的字：微信→微，QQ→Q，其它取首字。"""
    name = (app or "").strip()
    if not name:
        return "信"
    if name.upper() == "QQ":
        return "Q"
    return name[0]


class NoticeCard(QWidget):
    """一张右下角通知卡片：点击打开主窗口，悬停暂停倒计时，× 关闭。"""

    clicked = Signal()
    dismissed = Signal()

    INNER_WIDTH = 384      # 卡片主体宽度（320 × 1.2）
    SIDE = 14              # 阴影透明边距
    TOP = 10
    BOTTOM = 16
    POPUP_MS = 7000        # 悬停外自动消失时间

    def __init__(self, app: str, title: str, text: str) -> None:
        super().__init__(None, Qt.Tool | Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint)
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setAttribute(Qt.WA_ShowWithoutActivating)
        self.setFocusPolicy(Qt.StrongFocus)
        self.setStyleSheet(_QSS)
        self._closing = False
        self._fade: QPropertyAnimation | None = None
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.timeout.connect(self.close_animated)
        self._build(app, title, text)
        self.adjustSize()

    # ---------------- 构建 ----------------
    def _build(self, app: str, title: str, text: str) -> None:
        """搭卡片：应用徽标 + 应用/时间 + 标题 + 正文。"""
        outer = QVBoxLayout(self)
        outer.setContentsMargins(self.SIDE, self.TOP, self.SIDE, self.BOTTOM)
        outer.setSpacing(0)

        self.card = QFrame(self)
        self.card.setObjectName("noticeCard")
        self.card.setFixedWidth(self.INNER_WIDTH)
        self.card.setCursor(Qt.PointingHandCursor)
        shadow = QGraphicsDropShadowEffect(self.card)
        shadow.setBlurRadius(22)
        shadow.setOffset(0, 4)
        shadow.setColor(QColor(0, 0, 0, 110))
        self.card.setGraphicsEffect(shadow)
        self.card.installEventFilter(self)
        outer.addWidget(self.card)

        lay = QHBoxLayout(self.card)
        lay.setContentsMargins(14, 12, 11, 14)
        lay.setSpacing(12)

        badge = QLabel(_badge_text(app))
        badge.setObjectName("noticeBadge")
        badge.setFixedSize(48, 48)
        badge.setAlignment(Qt.AlignCenter)
        lay.addWidget(badge, 0, Qt.AlignTop)

        col = QVBoxLayout()
        col.setSpacing(3)

        head = QHBoxLayout()
        head.setSpacing(8)
        lbl_app = QLabel(app)
        lbl_app.setObjectName("noticeAppText")
        lbl_time = QLabel(time.strftime("%H:%M"))
        lbl_time.setObjectName("noticeTime")
        btn_close = QPushButton("×")
        btn_close.setObjectName("noticeClose")
        btn_close.setFixedSize(22, 22)
        btn_close.setCursor(Qt.PointingHandCursor)
        btn_close.setToolTip("关闭")
        btn_close.clicked.connect(self.close_animated)
        head.addWidget(lbl_app)
        head.addStretch(1)
        head.addWidget(lbl_time)
        head.addWidget(btn_close)
        col.addLayout(head)

        self.lbl_title = QLabel(title)
        self.lbl_title.setObjectName("noticeTitle")
        self.lbl_title.setWordWrap(True)
        col.addWidget(self.lbl_title)

        self.lbl_text = QLabel(text)
        self.lbl_text.setObjectName("noticeText")
        self.lbl_text.setWordWrap(True)
        col.addWidget(self.lbl_text)

        lay.addLayout(col, 1)

    # ---------------- 交互 ----------------
    def eventFilter(self, obj, event) -> bool:  # noqa: N802
        """点卡片空白/文字区域算点击（关闭按钮自己消费点击）。"""
        if (obj is self.card and event.type() == QEvent.MouseButtonRelease
                and event.button() == Qt.LeftButton):
            self._on_clicked()
            return True
        return super().eventFilter(obj, event)

    def mouseReleaseEvent(self, event) -> None:  # noqa: N802
        if event.button() == Qt.LeftButton:
            self._on_clicked()
            return
        super().mouseReleaseEvent(event)

    def keyPressEvent(self, event) -> None:  # noqa: N802
        if event.key() in (Qt.Key_Return, Qt.Key_Enter, Qt.Key_Space):
            self._on_clicked()
        elif event.key() == Qt.Key_Escape:
            self.close_animated()
        else:
            super().keyPressEvent(event)

    def enterEvent(self, event) -> None:  # noqa: N802
        """鼠标悬停时暂停倒计时。"""
        self._timer.stop()
        super().enterEvent(event)

    def leaveEvent(self, event) -> None:  # noqa: N802
        """移开鼠标后重新开始倒计时。"""
        if not self._closing:
            self._timer.start(self.POPUP_MS)
        super().leaveEvent(event)

    def _on_clicked(self) -> None:
        if self._closing:
            return
        self.clicked.emit()
        self.close_animated()

    # ---------------- 显示 / 关闭 ----------------
    def popup(self) -> None:
        """淡入显示并开始自动消失倒计时。"""
        self.setWindowOpacity(0.0)
        self.show()
        self.raise_()
        self._fade = QPropertyAnimation(self, b"windowOpacity", self)
        self._fade.setDuration(180)
        self._fade.setStartValue(0.0)
        self._fade.setEndValue(1.0)
        self._fade.setEasingCurve(QEasingCurve.OutCubic)
        self._fade.start()
        self._timer.start(self.POPUP_MS)

    def close_animated(self) -> None:
        """淡出后关闭，并通知主窗口重排其余卡片。"""
        if self._closing:
            return
        self._closing = True
        self._timer.stop()
        anim = QPropertyAnimation(self, b"windowOpacity", self)
        anim.setDuration(160)
        anim.setStartValue(self.windowOpacity())
        anim.setEndValue(0.0)
        anim.finished.connect(self._finish_close)
        self._fade = anim
        anim.start()

    def _finish_close(self) -> None:
        self.dismissed.emit()
        self.close()
        self.deleteLater()

    def close_now(self) -> None:
        """立刻移除（卡片太多时淘汰最旧的一条）。"""
        if self._closing:
            return
        self._closing = True
        self._timer.stop()
        self.dismissed.emit()
        self.close()
        self.deleteLater()
