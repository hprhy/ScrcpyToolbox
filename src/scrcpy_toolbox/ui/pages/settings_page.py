"""设置页：放不常用的画面参数、窗口行为与日志策略。

投屏页只留「每次都要选」的东西（设备、分辨率、第二桌面、键盘输入），
其余一次性配置集中在这里，避免投屏页被塞满。
"""
from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QGroupBox, QHBoxLayout, QLabel, QLineEdit, QPushButton,
    QVBoxLayout, QWidget,
)

from ... import constants as C
from ...config import MirrorOptions
from ...logging_setup import log_stats, set_redaction


class SettingsPage(QWidget):
    def __init__(self, win, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.win = win
        self.setObjectName("pageBody")
        self._build_ui()
        self.sync_from_cfg()

    # ---------------- UI ----------------
    def _build_ui(self) -> None:
        """搭设置页：画面参数 / 窗口行为 / 日志与隐私。"""
        root = QVBoxLayout(self)
        root.setContentsMargins(12, 10, 12, 10)
        root.setSpacing(8)

        title = QLabel("设置")
        title.setObjectName("pageTitle")
        root.addWidget(title)
        tip = QLabel("这些是「设一次就不用常改」的选项。投屏页只放每次启动要确认的参数。")
        tip.setObjectName("hint")
        tip.setWordWrap(True)
        root.addWidget(tip)

        # ---- 画面与性能 ----
        gb_v = QGroupBox("画面与性能")
        v = QVBoxLayout(gb_v)
        v.setContentsMargins(10, 6, 10, 8)
        v.setSpacing(5)
        row = QHBoxLayout()
        row.setSpacing(6)
        row.addWidget(QLabel("比特率(Mbps)"))
        self.ed_bitrate = QLineEdit(str(C.DEFAULT_BITRATE_MBPS))
        self.ed_bitrate.setFixedWidth(64)
        self.ed_bitrate.setAlignment(Qt.AlignCenter)
        self.ed_bitrate.setToolTip("画质与带宽的平衡，常用 8~50；越大越清晰也越吃网络/CPU。")
        row.addWidget(self.ed_bitrate)
        row.addSpacing(10)
        row.addWidget(QLabel("画面缓冲(ms)"))
        self.ed_delay = QLineEdit(str(C.DEFAULT_VIDEO_BUFFER_MS))
        self.ed_delay.setFixedWidth(64)
        self.ed_delay.setAlignment(Qt.AlignCenter)
        self.ed_delay.setToolTip("0 = 不额外缓冲（最跟手）；网络差、画面卡时加到 50~200。")
        row.addWidget(self.ed_delay)
        row.addStretch(1)
        v.addLayout(row)

        self.cb_gl = QCheckBox("OpenGL 渲染（部分显卡更顺，异常时关掉）")
        v.addWidget(self.cb_gl)

        mic_row = QHBoxLayout()
        mic_row.setSpacing(8)
        mic_tip = QLabel("想把电脑麦克风的声音送进手机（用电脑打电话）：")
        mic_tip.setObjectName("hint")
        mic_row.addWidget(mic_tip)
        self.btn_mic_help = QPushButton("看可行方案")
        self.btn_mic_help.setFixedWidth(96)
        self.btn_mic_help.clicked.connect(self._show_mic_help)
        mic_row.addWidget(self.btn_mic_help)
        mic_row.addStretch(1)
        v.addLayout(mic_row)
        root.addWidget(gb_v)

        # ---- 窗口行为 ----
        gb_w = QGroupBox("窗口行为")
        w = QVBoxLayout(gb_w)
        w.setContentsMargins(10, 6, 10, 8)
        w.setSpacing(4)
        self.cb_tray = QCheckBox("点右上角 X 时最小化到托盘，而不是退出程序")
        self.cb_tray.setToolTip("勾选：投屏/录屏在后台继续；退出请右键托盘图标选「退出」。\n"
                                "不勾选：点 X 直接退出（有会话时会先确认）。")
        self.cb_tray.toggled.connect(self._on_tray)
        w.addWidget(self.cb_tray)
        tip_tray = QLabel("托盘图标在任务栏右下角，可能要先点「^」展开才能看到。")
        tip_tray.setObjectName("hint")
        tip_tray.setWordWrap(True)
        w.addWidget(tip_tray)

        self.cb_reconnect = QCheckBox("无线投屏断开后自动重连（最多 3 次）")
        self.cb_reconnect.setToolTip("手机 Wi-Fi 休眠时常会先掉线再回来，勾选后无需手动重开。")
        self.cb_reconnect.toggled.connect(self._on_reconnect)
        w.addWidget(self.cb_reconnect)

        self.cb_update = QCheckBox("启动时检查共享目录里的新版本（只提示，不自动替换）")
        self.cb_update.setToolTip("在 config.ini 的 [general] share_dir 填共享目录后生效（留空则不检查）")
        self.cb_update.toggled.connect(self._on_update_check)
        w.addWidget(self.cb_update)
        root.addWidget(gb_w)

        # ---- 键盘与输入（从投屏页搬来：设一次就不用常改） ----
        gb_k = QGroupBox("键盘与输入")
        k = QVBoxLayout(gb_k)
        k.setContentsMargins(10, 6, 10, 8)
        k.setSpacing(4)
        krow = QHBoxLayout()
        krow.setSpacing(6)
        krow.addWidget(QLabel("键盘模式"))
        self.cmb_keyboard = QComboBox()
        for label, mode in C.KEYBOARD_MODES:
            self.cmb_keyboard.addItem(label, mode)
        self.cmb_keyboard.currentIndexChanged.connect(self._on_keyboard_changed)
        krow.addWidget(self.cmb_keyboard, 1)
        k.addLayout(krow)

        self.cb_ime = QCheckBox("投屏窗口内禁用电脑输入法（只出英文）")
        self.cb_ime.setToolTip("只在投屏窗口聚焦时生效；切到别的软件会自动恢复中文输入法。")
        self.cb_ime.toggled.connect(self._on_ime_toggled)
        k.addWidget(self.cb_ime)
        self.lbl_kbd = QLabel("")
        self.lbl_kbd.setObjectName("hint")
        self.lbl_kbd.setWordWrap(True)
        k.addWidget(self.lbl_kbd)
        root.addWidget(gb_k)

        # ---- 日志与隐私 ----
        gb_l = QGroupBox("日志与隐私")
        lg = QVBoxLayout(gb_l)
        lg.setContentsMargins(10, 6, 10, 8)
        lg.setSpacing(4)
        self.cb_redact = QCheckBox("日志脱敏（设备号 / 用户名显示为 ***；设备 IP 保留）")
        self.cb_redact.toggled.connect(self._on_redact)
        lg.addWidget(self.cb_redact)
        self.lbl_logs = QLabel()
        self.lbl_logs.setObjectName("hint")
        self.lbl_logs.setWordWrap(True)
        lg.addWidget(self.lbl_logs)
        root.addWidget(gb_l)
        root.addStretch(1)

    # ---------------- 读写 ----------------
    def sync_from_cfg(self) -> None:
        """把配置回填到控件（屏蔽信号，避免一进来就触发保存）。"""
        mo = self.win.cfg.mirror
        for wdg in (self.ed_bitrate, self.ed_delay, self.cb_gl, self.cb_tray,
                    self.cb_redact, self.cb_reconnect, self.cb_update):
            wdg.blockSignals(True)
        self.ed_bitrate.setText(str(mo.bitrate_mbps))
        self.ed_delay.setText(str(mo.video_buffer_ms))
        self.cb_gl.setChecked(bool(mo.render_opengl))
        self.cb_tray.setChecked(bool(self.win.cfg.minimize_to_tray))
        self.cb_reconnect.setChecked(bool(self.win.cfg.auto_reconnect))
        self.cb_update.setChecked(bool(self.win.cfg.check_update))
        self.cb_redact.setChecked(bool(self.win.cfg.redact_logs))
        i = self.cmb_keyboard.findData(mo.keyboard_mode or "")
        self.cmb_keyboard.setCurrentIndex(max(0, i))
        self.cb_ime.setChecked(bool(mo.disable_ime))
        self._on_keyboard_changed()
        for wdg in (self.ed_bitrate, self.ed_delay, self.cb_gl, self.cb_tray,
                    self.cb_redact, self.cb_reconnect, self.cb_update):
            wdg.blockSignals(False)
        self._refresh_logs()

    def collect(self) -> tuple[str, int, bool]:
        """返回界面上的（比特率文本, 缓冲毫秒, 是否 OpenGL）。"""
        try:
            delay = int(float(self.ed_delay.text().strip() or 0))
        except ValueError:
            delay = C.DEFAULT_VIDEO_BUFFER_MS
        return (self.ed_bitrate.text().strip(), delay, self.cb_gl.isChecked(),
                str(self.cmb_keyboard.currentData() or ""), self.cb_ime.isChecked())

    def apply_to(self, o: MirrorOptions) -> MirrorOptions:
        """把设置页的值并进投屏选项（比特率/缓冲/渲染只在这里维护）。"""
        bitrate, delay, gl, kbd, ime = self.collect()
        o.bitrate_mbps = bitrate or str(C.DEFAULT_BITRATE_MBPS)
        o.video_buffer_ms = delay
        o.render_opengl = gl
        o.keyboard_mode = kbd
        o.disable_ime = ime
        return o

    def save_values(self) -> None:
        """改动后立刻落盘，下次启动沿用。"""
        bitrate, delay, gl, kbd, ime = self.collect()
        mo = self.win.cfg.mirror
        mo.bitrate_mbps = bitrate or str(C.DEFAULT_BITRATE_MBPS)
        mo.video_buffer_ms = delay
        mo.render_opengl = gl
        mo.keyboard_mode = kbd
        mo.disable_ime = ime
        self.win.save_config()

    # ---------------- 事件 ----------------
    def _on_tray(self, on: bool) -> None:
        """切换「关闭时最小化到托盘」，立即生效，无需重启。"""
        from ..tray import TrayController
        if on and not TrayController.available():
            self.cb_tray.blockSignals(True)
            self.cb_tray.setChecked(False)
            self.cb_tray.blockSignals(False)
            self.win.notify.emit("当前系统不支持托盘图标，无法启用该功能")
            return
        self.win.cfg.minimize_to_tray = bool(on)
        self.win.save_config()
        self.win.notify.emit("已设置：点 X " + ("最小化到托盘" if on else "直接退出程序"))

    def _on_keyboard_changed(self, *_args) -> None:
        """键盘模式变了：更新提示，并决定「禁用电脑输入法」是否还有意义。"""
        mode = str(self.cmb_keyboard.currentData() or "")
        if mode == "disabled":
            self.cb_ime.setEnabled(False)
            self.lbl_kbd.setText("键盘已交给手机：点手机里的输入框，用手机输入法打中文")
        else:
            self.cb_ime.setEnabled(True)
            self.lbl_kbd.setText(
                "电脑键盘只发英文/数字，中文打不进手机；想在电脑打中文就复制后在手机粘贴"
                if mode != "uhid" else "模拟外接键盘：同样只发键码，中文打不进手机")

    def _on_ime_toggled(self, on: bool) -> None:
        """切换「投屏窗口内禁用电脑输入法」，立即作用于已开的投屏窗口。"""
        self.win.cfg.mirror.disable_ime = bool(on)
        self.win.save_config()
        self.win._sync_ime()

    def _show_mic_help(self) -> None:
        """说明为什么"电脑麦克风进手机"做不到，给可落地的替代方案。"""
        from PySide6.QtWidgets import QMessageBox
        QMessageBox.information(
            self, "电脑麦克风 → 手机",
            "scrcpy 5.0.1 只能把手机的声音“取出来”，<b>没有</b>把电脑麦克风“送进去”的能力。\n\n"
            "要边看投屏边用电脑麦克风打电话，可行方案：\n"
            "1. 蓝牙耳机：耳机连手机，通话走耳机麦克风（最省事，推荐）\n"
            "2. USB 声卡 / UAC：部分机型支持，手机把电脑当外接麦克风\n"
            "3. WO Mic：手机装 WO Mic，电脑装客户端，通话时手机麦克风选 WO Mic（免费版有提示音）\n\n"
            "这三种都要在手机上选一下音频设备，程序无法代劳。")
        self.btn_mic_help.setFocus()

    def _on_update_check(self, on: bool) -> None:
        """切换启动时检查共享目录新版本。"""
        self.win.cfg.check_update = bool(on)
        self.win.save_config()

    def _on_reconnect(self, on: bool) -> None:
        """切换断线自动重连。"""
        self.win.cfg.auto_reconnect = bool(on)
        self.win.save_config()

    def _on_redact(self, on: bool) -> None:
        """切换日志脱敏；只影响写盘，界面日志保持原文。"""
        self.win.cfg.redact_logs = bool(on)
        set_redaction(bool(on))
        self.win.save_config()

    def _refresh_logs(self) -> None:
        """显示日志占用与自动清理策略。"""
        try:
            st = log_stats(self.win.logs_dir)
            self.lbl_logs.setText(
                f"日志：{st['files']} 个文件、共 {st['bytes'] / 1024 / 1024:.1f} MB；"
                f"普通保留 {st['app_days']} 天、重要保留 {st['important_days']} 天，过期自动删除。")
        except Exception:
            self.lbl_logs.setText("日志：普通保留 7 天、重要保留 30 天，过期自动删除。")
