"""日志与诊断页。"""
from __future__ import annotations

import subprocess
import sys

from ..common import open_path

from PySide6.QtWidgets import (
    QApplication, QGroupBox, QHBoxLayout, QLabel, QPlainTextEdit,
    QPushButton, QVBoxLayout, QWidget,
)


class LogPage(QWidget):
    MAX_LINES = 2000

    def __init__(self, win, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.win = win
        self.setObjectName("pageBody")
        self._build_ui()

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(12, 10, 12, 10)
        root.setSpacing(8)

        title = QLabel("运行日志与诊断")
        title.setObjectName("pageTitle")
        root.addWidget(title)

        row = QHBoxLayout()
        self.btn_dir = QPushButton("打开日志目录")
        self.btn_dir.clicked.connect(self._open_dir)
        row.addWidget(self.btn_dir)
        self.btn_copy = QPushButton("复制诊断信息")
        self.btn_copy.clicked.connect(self._copy_diag)
        row.addWidget(self.btn_copy)
        self.btn_hist = QPushButton("更新说明")
        self.btn_hist.clicked.connect(self._show_changelog)
        row.addWidget(self.btn_hist)
        self.btn_clear = QPushButton("清空显示")
        self.btn_clear.clicked.connect(lambda: self.out.clear())
        row.addWidget(self.btn_clear)
        row.addStretch(1)
        self.lbl_kernel = QLabel("")
        self.lbl_kernel.setObjectName("hint")
        row.addWidget(self.lbl_kernel)
        root.addLayout(row)

        gb = QGroupBox("实时日志")
        g = QVBoxLayout(gb)
        g.setContentsMargins(8, 6, 8, 8)
        self.out = QPlainTextEdit()
        self.out.setReadOnly(True)
        self.out.setMaximumBlockCount(self.MAX_LINES)
        self.out.setStyleSheet("font-family: Consolas, 'Microsoft YaHei UI'; font-size: 11px;")
        g.addWidget(self.out)
        root.addWidget(gb, 1)

    def set_kernel(self, kernel_dir: str, version: str) -> None:
        """在页头显示当前使用的内核版本与目录。"""
        self.lbl_kernel.setText(f"内核 {version} @ {kernel_dir}")

    def append(self, level: str, text: str) -> None:
        """追加一行日志（错误/警告按级别着色）。"""
        color = {"ERROR": "#D9534F", "WARNING": "#E8A33D"}.get(level, "")
        if color:
            self.out.appendHtml(f'<span style="color:{color}">{text}</span>')
        else:
            self.out.appendPlainText(text)

    def _show_changelog(self) -> None:
        """更新说明：长文可滚动查看（QMessageBox 长文本不会自动出滚动条）。"""
        from PySide6.QtWidgets import QDialog, QDialogButtonBox
        from ...constants import CHANGELOG

        dlg = QDialog(self)
        dlg.setWindowTitle("更新说明")
        dlg.resize(680, 520)
        lay = QVBoxLayout(dlg)
        lay.setContentsMargins(12, 10, 12, 10)
        lay.setSpacing(8)

        box = QPlainTextEdit()
        box.setReadOnly(True)
        box.setPlainText(CHANGELOG.strip())
        box.setStyleSheet("font-family: Consolas, 'Microsoft YaHei UI'; font-size: 12px;")
        lay.addWidget(box, 1)

        buttons = QDialogButtonBox(QDialogButtonBox.Close)
        buttons.rejected.connect(dlg.reject)
        buttons.button(QDialogButtonBox.Close).setText("关闭")
        lay.addWidget(buttons)
        dlg.exec()

    def _open_dir(self) -> None:
        """在资源管理器里打开日志目录。"""
        ok, err = open_path(self.win.logs_dir)
        if not ok:
            self.win.notify.emit(f"打开失败：{err}")

    def diagnostic_text(self) -> str:
        """汇总环境、设备与配置信息，供反馈问题时复制。"""
        lines = [
            "=== Scrcpy 工具箱诊断信息 ===",
            f"程序版本: {self.win.app_version}",
            f"内核目录: {self.win.kernel_dir}",
            f"数据目录: {self.win.data_dir}",
            f"Python: {sys.version.split()[0]}  frozen={getattr(sys, 'frozen', False)}",
        ]
        try:
            ver = subprocess.run([str(self.win.kernel_dir / "scrcpy.exe"), "--version"],
                                 capture_output=True, timeout=15,
                                 creationflags=0x08000000)
            lines.append("scrcpy: " + ver.stdout.decode("utf-8", "replace").strip().replace("\n", " | "))
        except Exception as exc:
            lines.append(f"scrcpy: 调用失败 {exc}")
        try:
            lines.append("adb devices:\n" + self.win.adb._run("devices", "-l", timeout=15).strip())
        except Exception as exc:
            lines.append(f"adb: 调用失败 {exc}")
        from ...logging_setup import redact
        return redact("\n".join(lines))

    def _copy_diag(self) -> None:
        text = self.diagnostic_text()
        QApplication.clipboard().setText(text)
        self.win.notify.emit("诊断信息已复制到剪贴板")
