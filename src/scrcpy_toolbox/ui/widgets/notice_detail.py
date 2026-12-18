"""消息详情窗口：点击右下角通知卡片后，查看完整消息（可滚动、可复制）。"""
from __future__ import annotations

from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QIcon
from PySide6.QtWidgets import (
    QApplication, QDialog, QHBoxLayout, QLabel, QPlainTextEdit, QPushButton,
    QVBoxLayout,
)

from ... import paths
from .popup_notice import _badge_text

_QSS = """
QDialog#noticeDetail { background: #FFFFFF; }
QLabel#detailBadge {
    background: #DE5578;
    color: #FFFFFF;
    border-radius: 11px;
    font-size: 20px;
    font-weight: 700;
}
QLabel#detailApp { color: #000000; font-size: 14px; font-weight: 700; }
QLabel#detailTime { color: #444444; font-size: 12px; }
QLabel#detailTitle { color: #000000; font-size: 17px; font-weight: 700; }
QPlainTextEdit#detailText {
    background: #F7F8FA;
    color: #000000;
    border: 1px solid #E2E4E9;
    border-radius: 10px;
    padding: 10px;
    font-size: 14px;
    selection-background-color: #F8C6D5;
    selection-color: #000000;
}
QPushButton#detailCopy {
    background: #DE5578;
    color: #FFFFFF;
    border: none;
    border-radius: 8px;
    padding: 7px 16px;
    font-size: 13px;
    font-weight: 600;
}
QPushButton#detailCopy:hover { background: #D0446A; }
QPushButton#detailClose {
    background: #F1F3F7;
    color: #111111;
    border: 1px solid #DDE2EA;
    border-radius: 8px;
    padding: 7px 16px;
    font-size: 13px;
    font-weight: 600;
}
QPushButton#detailClose:hover { background: #E7EAF0; }
"""


class NoticeDetailDialog(QDialog):
    """完整消息查看窗：独立窗口，正文可滚动、可选文字、可一键复制。"""

    def __init__(self, app: str, title: str, text: str,
                 stamp: str = "", parent=None) -> None:
        super().__init__(parent, Qt.Window)
        self._full_text = text or ""
        self.setObjectName("noticeDetail")
        self.setWindowTitle(f"消息详情 · {app}")
        self.setModal(False)
        self.setAttribute(Qt.WA_DeleteOnClose)
        icon = paths.resource("app.ico")
        if icon.exists():
            self.setWindowIcon(QIcon(str(icon)))
        self.setStyleSheet(_QSS)
        self.setMinimumSize(420, 300)
        self.resize(480, 380)
        self._build(app, title, text, stamp)

    # ---------------- 界面 ----------------
    def _build(self, app: str, title: str, text: str, stamp: str) -> None:
        """搭详情窗：应用徽标 + 收发人/时间 + 标题 + 可滚动正文 + 按钮。"""
        root = QVBoxLayout(self)
        root.setContentsMargins(16, 14, 16, 14)
        root.setSpacing(10)

        head = QHBoxLayout()
        head.setSpacing(10)
        badge = QLabel(_badge_text(app))
        badge.setObjectName("detailBadge")
        badge.setFixedSize(48, 48)
        badge.setAlignment(Qt.AlignCenter)
        head.addWidget(badge, 0, Qt.AlignTop)

        col = QVBoxLayout()
        col.setSpacing(3)
        row = QHBoxLayout()
        row.setSpacing(8)
        lbl_app = QLabel(app)
        lbl_app.setObjectName("detailApp")
        row.addWidget(lbl_app)
        row.addStretch(1)
        if stamp:
            lbl_time = QLabel(stamp)
            lbl_time.setObjectName("detailTime")
            row.addWidget(lbl_time)
        col.addLayout(row)

        lbl_title = QLabel(title)
        lbl_title.setObjectName("detailTitle")
        lbl_title.setWordWrap(True)
        lbl_title.setTextInteractionFlags(Qt.TextSelectableByMouse)
        col.addWidget(lbl_title)
        head.addLayout(col, 1)
        root.addLayout(head)

        self.txt = QPlainTextEdit()
        self.txt.setObjectName("detailText")
        self.txt.setReadOnly(True)
        self.txt.setLineWrapMode(QPlainTextEdit.WidgetWidth)
        self.txt.setPlainText(text or "（新消息）")
        root.addWidget(self.txt, 1)

        btns = QHBoxLayout()
        btns.setSpacing(8)
        btns.addStretch(1)
        self.btn_copy = QPushButton("复制全文")
        self.btn_copy.setObjectName("detailCopy")
        self.btn_copy.clicked.connect(self._copy_all)
        btns.addWidget(self.btn_copy)
        self.btn_close = QPushButton("关闭")
        self.btn_close.setObjectName("detailClose")
        self.btn_close.clicked.connect(self.close)
        btns.addWidget(self.btn_close)
        root.addLayout(btns)

        self._copy_timer = QTimer(self)
        self._copy_timer.setSingleShot(True)
        self._copy_timer.setInterval(1200)
        self._copy_timer.timeout.connect(lambda: self.btn_copy.setText("复制全文"))

    # ---------------- 行为 ----------------
    def _copy_all(self) -> None:
        """把完整正文复制到剪贴板，按钮短暂显示「已复制」。"""
        QApplication.clipboard().setText(self._full_text)
        self.btn_copy.setText("已复制 ✓")
        self._copy_timer.start()
