"""截图与录像管理（含一键录屏）。"""
from __future__ import annotations

import logging
import subprocess
import threading
import time
from pathlib import Path

from PySide6.QtCore import QSize, Qt, QTimer, Signal
from PySide6.QtGui import QIcon
from PySide6.QtWidgets import (
    QGroupBox, QHBoxLayout, QLabel, QListWidget, QListWidgetItem,
    QPushButton, QVBoxLayout, QWidget,
)

from ... import paths
from ...core import capture as cap
from ...core.scrcpy_cmd import record_path_for
from ...logging_setup import log_event
from ..common import open_path

log = logging.getLogger("ui.capture")
from ...core.scrcpy_runner import ScrcpyRunner


class CapturePage(QWidget):
    capsUpdated = Signal()

    def __init__(self, win, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.win = win
        self._recorder: ScrcpyRunner | None = None
        self._rec_path: Path | None = None
        self._rec_start = 0.0
        self.setObjectName("pageBody")
        self._build_ui()
        self.capsUpdated.connect(self.refresh)
        self._tick = QTimer(self)
        self._tick.setInterval(1000)
        self._tick.timeout.connect(self._update_record_text)
        self.refresh()

    def _build_ui(self) -> None:
        """搭素材页：截图/录屏按钮、素材列表与容量信息。"""
        root = QVBoxLayout(self)
        root.setContentsMargins(12, 10, 12, 10)
        root.setSpacing(8)

        title = QLabel("截图与录像")
        title.setObjectName("pageTitle")
        root.addWidget(title)

        row = QHBoxLayout()
        row.setSpacing(6)
        self.btn_shot = QPushButton("立即截屏")
        self.btn_shot.setObjectName("primaryBtn")
        self.btn_shot.setFixedHeight(34)
        self.btn_shot.setFixedWidth(118)
        self.btn_shot.clicked.connect(self._screenshot)
        row.addWidget(self.btn_shot)
        self.btn_record = QPushButton("开始录屏")
        self.btn_record.setObjectName("accentBtn")
        self.btn_record.setFixedHeight(34)
        self.btn_record.setFixedWidth(150)
        self.btn_record.setToolTip("在后台录制手机画面与声音，文件自动存到素材目录（与截图同一文件夹）")
        self.btn_record.clicked.connect(self._toggle_record)
        row.addWidget(self.btn_record)
        self.btn_refresh = QPushButton("刷新")
        self.btn_refresh.clicked.connect(self.refresh)
        row.addWidget(self.btn_refresh)
        self.btn_open = QPushButton("打开所在目录")
        self.btn_open.clicked.connect(self._open_dir)
        row.addWidget(self.btn_open)
        row.addStretch(1)
        self.lbl_size = QLabel("")
        self.lbl_size.setObjectName("hint")
        row.addWidget(self.lbl_size)
        root.addLayout(row)

        gb = QGroupBox("素材库")
        g = QVBoxLayout(gb)
        g.setContentsMargins(8, 6, 8, 8)
        self.lst = QListWidget()
        self.lst.setViewMode(QListWidget.IconMode)
        self.lst.setIconSize(QSize(112, 112))
        self.lst.setGridSize(QSize(140, 150))
        self.lst.setResizeMode(QListWidget.Adjust)
        self.lst.setWordWrap(True)
        self.lst.itemDoubleClicked.connect(self._open_item)
        g.addWidget(self.lst)
        root.addWidget(gb, 1)

    # ---------- 数据 ----------
    def refresh(self) -> None:
        """刷新素材列表与磁盘占用显示。"""
        self.lst.clear()
        shots = cap.list_media(self.win.shots_dir, (".png", ".jpg"))
        recs = cap.list_media(self.win.records_dir, (".mp4", ".mkv"))
        for p in shots[:60]:
            it = QListWidgetItem(QIcon(str(p)), p.name)
            it.setData(Qt.UserRole, str(p))
            it.setToolTip(f"{p}\n{cap.human_size(p.stat().st_size)}")
            self.lst.addItem(it)
        for p in recs[:40]:
            it = QListWidgetItem("🎬 " + p.name)
            it.setData(Qt.UserRole, str(p))
            it.setToolTip(f"{p}\n{cap.human_size(p.stat().st_size)}")
            self.lst.addItem(it)
        total = cap.folder_size(self.win.shots_dir)
        if Path(self.win.records_dir) != Path(self.win.shots_dir):
            total += cap.folder_size(self.win.records_dir)   # 旧配置分目录时相加；统一后只算一次
        self.lbl_size.setText(f"{len(shots)} 图 / {len(recs)} 录像 · {cap.human_size(total)}")
        if not self.lst.count():
            it = QListWidgetItem("还没有素材：点上方「立即截屏」或「开始录屏」试试")
            it.setFlags(Qt.NoItemFlags)
            it.setTextAlignment(Qt.AlignLeft | Qt.AlignVCenter)
            it.setSizeHint(QSize(420, 40))
            self.lst.addItem(it)

    def _screenshot(self) -> None:
        """后台截图并刷新素材列表。"""
        serial = self.win.current_serial()
        if not serial:
            self.win.notify.emit("没有在线设备")
            return
        adb = self.win.adb
        base = self.win.shots_dir

        def job() -> None:
            """后台线程体：在工作线程里做耗时操作，结果通过信号回主线程。"""
            try:
                p = cap.take_screenshot(adb, serial, base)
                log_event(log, "SHOT_SAVED", serial=serial, file=p.name,
                          size=cap.human_size(p.stat().st_size if p.exists() else 0))
                self.win.notify.emit(f"已截图：{p.name}")
                self.capsUpdated.emit()
            except Exception as exc:
                self.win.notify.emit(f"截图失败：{exc}")

        threading.Thread(target=job, daemon=True).start()

    # ---------- 录屏 ----------
    @property
    def is_recording(self) -> bool:
        """当前是否正在录屏。"""
        return bool(self._recorder and self._recorder.is_running)

    def _toggle_record(self) -> None:
        if self.is_recording:
            self._stop_record()
        else:
            self._start_record()

    def _start_record(self) -> None:
        """开始录屏：校验设备、生成文件名、启动子进程。"""
        serial = self.win.current_serial()
        if not serial:
            self.win.notify.emit("没有在线设备")
            return
        path = record_path_for(serial, self.win.records_dir, tag="screen")
        args = [
            "-s", serial,
            "--no-window",
            "-r", paths.short_path(path),
            "--record-format=mp4",
            "-b", "8M",
        ]
        runner = ScrcpyRunner(serial, args, self.win.kernel_dir, self.win.shots_dir)
        runner.failed.connect(self._on_record_failed)
        runner.exited.connect(self._on_record_exited)
        if not runner.start():
            return
        self._recorder = runner
        self._rec_path = path
        self._rec_start = time.time()
        self._tick.start()
        self._update_record_text()
        self.win.notify.emit("开始录屏，再点一次「停止录屏」即可保存")

    def _stop_record(self) -> None:
        if self._recorder:
            self._recorder.stop()

    def stop_recording(self) -> None:
        """供主窗口退出时调用。"""
        if self._recorder:
            self._recorder.stop()
            self._recorder = None

    def _on_record_failed(self, serial: str, message: str) -> None:
        self._reset_record_ui()
        self.win.notify.emit(f"录屏启动失败：{message}")

    def _on_record_exited(self, serial: str, code: int, reason: str) -> None:
        """录屏进程退出后的收尾与提示。"""
        path = self._rec_path
        self._reset_record_ui()
        if path and path.exists() and path.stat().st_size > 1024:
            self.win.notify.emit(f"录屏已保存：{path.name}（{cap.human_size(path.stat().st_size)}）")
        elif reason == "normal":
            self.win.notify.emit("录屏结束，但文件为空（可能刚启动就被停止）")
        else:
            self.win.notify.emit(f"录屏异常结束（代码 {code}），详见日志")
        self.capsUpdated.emit()

    def _reset_record_ui(self) -> None:
        self._tick.stop()
        self.btn_record.setText("开始录屏")
        self.btn_record.setToolTip("在后台录制手机画面与声音，文件自动存到素材目录（与截图同一文件夹）")
        self._recorder = None

    def _update_record_text(self) -> None:
        if not self.is_recording:
            return
        sec = int(time.time() - self._rec_start)
        self.btn_record.setText(f"停止录屏 {sec // 60:02d}:{sec % 60:02d}")

    # ---------- 打开 ----------
    def _open_dir(self) -> None:
        """打开统一的素材目录（截图和录像在同一个文件夹）。"""
        d = self.win.shots_dir
        ok, err = open_path(d)
        if not ok:
            self.win.notify.emit(f"打开目录失败：{err}")

    def _open_item(self, item: QListWidgetItem) -> None:
        """打开选中的素材文件；直接打开失败时退化为「在资源管理器中定位」。"""
        path = item.data(Qt.UserRole)
        if not path:
            return
        ok, _err = open_path(path)
        if not ok:
            try:
                subprocess.Popen(["explorer", "/select,", str(path)])
            except OSError as exc:
                log.debug("定位文件失败：%s", exc)
