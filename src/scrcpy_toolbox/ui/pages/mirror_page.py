"""投屏页：1:1 复刻「Scrcpy控制器」界面 + 5.0.1 新特性。"""
from __future__ import annotations

import dataclasses
import logging
from pathlib import Path

from PySide6.QtCore import QSize, Qt, QTimer, Signal
from PySide6.QtGui import QIcon
from PySide6.QtWidgets import (
    QButtonGroup, QCheckBox, QComboBox, QDialog, QFrame, QGridLayout, QGroupBox,
    QHBoxLayout, QLabel, QMessageBox, QPushButton, QRadioButton,
    QLineEdit, QProgressBar, QSizePolicy, QSlider, QTextEdit, QVBoxLayout, QWidget,
)

from ... import constants as C
from ...paths import resource
from ...config import MirrorOptions
from ...core.adb import Device
from ..widgets.device_list import DeviceList
from ..widgets.hint_checkbox import HintCheckBox

log = logging.getLogger("ui.mirror")

HINTS = {
    "audio_pc": "勾选：电脑播放手机里的声音；取消：电脑静音（手机自己照常出声）。\n"
                "右侧两档决定怎么取声音：\n"
                "· 手机也出声：抓媒体播放，Android 13+ 两边同时响（部分国产 ROM 抓不到，改选下一档）。\n"
                "· 手机静音：抓整机输出，兼容性最好，但手机自己没声。\n"
                "改完要停止投屏再启动；拿不准就点「试听 5 秒」挨个试。",
    "audio_mode": "取声音的方式：手机也出声（playback+dup）/ 手机静音（output）。\n"
                  "配合左边的「电脑播放手机声音」开关使用。",
    "mic_to_pc": "把手机麦克风收到的声音送到电脑（录手机周围的声音用）。\n"
                 "注意：反方向（电脑麦克风送进手机）scrcpy 5.0 不支持，打电话请用蓝牙耳机或手机免提。",
    "disable_ime": "投屏时把投屏窗口的输入语言锁成英文：按键直接进手机，不会被电脑输入法吃掉。"
                   "只影响这个投屏窗口，其它软件照常打中文；"
                   "要在手机里打中文，用下面的「键盘输入：关闭键盘」或复制粘贴。",
    "always_on_top": "投屏窗口永远显示在最前面，方便边对照边操作。",
    "float_toolbar": "在投屏窗口上方显示一条浮动工具条：返回/主页/多任务/音量/电源/截图。",
    "record_on_start": "启动投屏的同时开始录像，文件保存在「素材」页可见的素材目录（与截图同一文件夹）。",
    "show_touches": "在手机上显示触摸位置的小圆点，录屏演示时很直观。",
    "turn_screen_off": "投屏时熄灭手机屏幕（画面仍在电脑上显示），省电且防误触。",
    "new_display": "在手机上新建一块「虚拟桌面」（第二桌面）并单独投到电脑，"
                   "可自定义分辨率与 DPI，适合当扩展屏或双开应用。",
    "rotate": "把画面旋转 90/180/270 度，或水平翻转后再旋转。",
    "fullscreen": "投屏窗口一启动就全屏。",
    "render_opengl": "改用 OpenGL 渲染，部分显卡上画面更清晰、撕裂更少；"
                     "若出现黑屏请关闭此项。",
    "lock_on_close": "关闭投屏窗口后自动让手机熄屏（不会误点亮）。"
                     "小米/红米需开启「USB调试(安全设置)」。",
}


def _media_icon(name: str) -> QIcon:
    """加载媒体按钮图标（theme/icons 或 assets/icons 下的 PNG）。"""
    for rel in (("icons", f"{name}.png"), ("theme", "icons", f"{name}.png")):
        p = resource(*rel)
        if p.exists():
            return QIcon(str(p))
    return QIcon()


class MirrorPage(QWidget):
    mediaState = Signal(int, int, bool)   # 当前音量 / 最大音量 / 是否播放中
    batteryInfo = Signal(dict)            # 电池信息（后台线程 → 界面）
    callInfo = Signal(int, str)           # 通话状态（0 空闲 / 1 来电 / 2 通话中, 号码）
    launchRequested = Signal(list, object)   # serials, MirrorOptions
    stopRequested = Signal()

    def __init__(self, cfg_mirror: MirrorOptions, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("pageBody")
        self._running = False
        self._build_ui()
        self.apply_options(cfg_mirror)

    # ---------------- UI ----------------
    def _build_ui(self) -> None:
        """搭投屏页：设备列表 + 参数面板 + 启动/停止按钮，并接好信号。"""
        root = QVBoxLayout(self)
        root.setContentsMargins(12, 10, 12, 10)
        root.setSpacing(8)

        self.lbl_title = QLabel("Scrcpy控制器【连接 0 个设备】")
        self.lbl_title.setObjectName("titleBar")
        root.addWidget(self.lbl_title)

        top = QHBoxLayout()
        top.setSpacing(8)

        # ---- 分辨率 ----
        gb_res = QGroupBox("分辨率")
        v = QVBoxLayout(gb_res)
        v.setContentsMargins(10, 6, 10, 8)
        v.setSpacing(4)
        self.rb_native = QRadioButton("按原设备比例约束纵向分辨率")
        self.rb_adaptive = QRadioButton("自适应")
        self.rb_native.setToolTip("保持手机原始比例，不裁切、不拉伸（推荐）")
        self.rb_adaptive.setToolTip("窗口可自由拉伸，画面按比例留黑边")
        v.addWidget(self.rb_native)
        v.addWidget(self.rb_adaptive)
        preset_row = QHBoxLayout()
        self.rb_presets: dict[str, QRadioButton] = {}
        for name in C.RES_PRESETS:
            rb = QRadioButton(name)
            self.rb_presets[name] = rb
            preset_row.addWidget(rb)
        v.addLayout(preset_row)
        self.cb_strict = QCheckBox("严格按纵向换算")
        self.cb_strict.setToolTip("勾选后让「短边」等于所选数值；不勾选则限制长边。")
        v.addWidget(self.cb_strict)
        v.addStretch(1)
        self._res_group = QButtonGroup(self)
        for rb in [self.rb_native, self.rb_adaptive, *self.rb_presets.values()]:
            self._res_group.addButton(rb)
        top.addWidget(gb_res, 1)
        top.setStretch(0, 1)
        top.setStretch(1, 1)

        right = QVBoxLayout()
        right.setSpacing(6)

        gb_dev = QGroupBox("多设备启动")
        dv = QVBoxLayout(gb_dev)
        dv.setContentsMargins(10, 12, 10, 8)
        dv.setSpacing(2)
        self.dev_list = DeviceList()
        dv.addWidget(self.dev_list)
        self.lbl_dev_hint = QLabel("勾选要投屏的设备（可多选）")
        self.lbl_dev_hint.setObjectName("hint")
        dv.addWidget(self.lbl_dev_hint)
        right.addWidget(gb_dev)
        right.addStretch(1)
        top.addLayout(right, 1)
        top_w = QWidget()
        top_w.setLayout(top)
        top_w.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Maximum)
        root.addWidget(top_w)

        # ---- 附加设置 ----
        gb_add = QGroupBox("附加设置（鼠标停留看帮助）")
        grid = QGridLayout(gb_add)
        grid.setContentsMargins(10, 6, 10, 8)
        grid.setHorizontalSpacing(10)
        grid.setVerticalSpacing(5)
        self.cb_top = HintCheckBox("主界面置顶", HINTS["always_on_top"])
        self.cb_float = HintCheckBox("悬浮工具栏", HINTS["float_toolbar"])
        self.cb_record = HintCheckBox("启动时录屏", HINTS["record_on_start"])
        self.cb_touch = HintCheckBox("显示触摸屏", HINTS["show_touches"])
        self.cb_black = HintCheckBox("黑屏启动", HINTS["turn_screen_off"])
        self.cb_vd = HintCheckBox("第二桌面", HINTS["new_display"])
        self.cb_rotate = HintCheckBox("旋转镜像", HINTS["rotate"])
        self.cb_full = HintCheckBox("全屏启动", HINTS["fullscreen"])
        self.cb_lock = HintCheckBox("关闭后锁屏", HINTS["lock_on_close"])
        self.cb_audio_pc = HintCheckBox("电脑播放手机声音", HINTS["audio_pc"])
        self.cmb_audio = QComboBox()
        self.cmb_audio.addItem("手机也出声", "playback")
        self.cmb_audio.addItem("手机静音", "output")
        self.cmb_audio.setFixedWidth(104)
        self.cmb_audio.setToolTip(HINTS["audio_mode"])
        self.btn_audio_test = QPushButton("试听 5 秒")
        self.btn_audio_test.setObjectName("accentBtn")
        self.btn_audio_test.setFixedWidth(88)
        self.btn_audio_test.setToolTip("用当前声音模式放 5 秒，听完再决定选哪档（需手机正在放声音）")
        self.btn_audio_test.clicked.connect(self._audio_test)
        audio_row = QWidget()
        ar = QHBoxLayout(audio_row)
        ar.setContentsMargins(0, 0, 0, 0)
        ar.setSpacing(6)
        ar.addWidget(self.cmb_audio)
        ar.addWidget(self.btn_audio_test)
        ar.addStretch(1)
        cells = [
            (self.cb_top, 0, 0), (self.cb_float, 0, 1),
            (self.cb_record, 1, 0), (self.cb_touch, 1, 1),
            (self.cb_black, 2, 0), (self.cb_vd, 2, 1),
            (self.cb_rotate, 3, 0), (self.cb_full, 3, 1),
            (self.cb_lock, 4, 0),
            (self.cb_audio_pc, 5, 0), (audio_row, 5, 1),
        ]
        for w, r, c in cells:
            grid.addWidget(w, r, c)

        sub = QHBoxLayout()
        sub.setSpacing(6)
        sub.addWidget(QLabel("第二桌面尺寸"))
        self.cmb_vd_size = QComboBox()
        self.cmb_vd_size.setEditable(True)
        self.cmb_vd_size.addItems(["1920x1080", "1600x900", "1280x800", "2560x1600", "1080x1920"])
        self.cmb_vd_size.setFixedWidth(118)
        self.cmb_vd_size.setToolTip("虚拟桌面分辨率，例如 1920x1080；留空则与手机屏幕一致。")
        sub.addWidget(self.cmb_vd_size)
        sub.addWidget(QLabel("旋转角度"))
        self.cmb_orient = QComboBox()
        for label, val in C.ORIENTATIONS:
            self.cmb_orient.addItem(label, val)
        self.cmb_orient.setFixedWidth(106)
        sub.addWidget(self.cmb_orient)
        sub.addStretch(1)
        grid.addLayout(sub, 6, 0, 1, 2)

        root.addWidget(gb_add)

        # ---- 操作条 ----
        act = QHBoxLayout()
        act.setSpacing(8)
        self.btn_launch = QPushButton("启  动")
        self.btn_launch.setObjectName("primaryBtn")
        self.btn_launch.clicked.connect(self._on_launch)
        act.addWidget(self.btn_launch, 1)
        self.btn_keys = QPushButton("快捷键")
        self.btn_keys.setObjectName("accentBtn")
        self.btn_keys.setFixedWidth(72)
        self.btn_keys.clicked.connect(self._show_shortcuts)
        act.addWidget(self.btn_keys)
        self.btn_about = QPushButton("关于")
        self.btn_about.setObjectName("accentBtn")
        self.btn_about.setFixedWidth(60)
        self.btn_about.clicked.connect(self._show_about)
        act.addWidget(self.btn_about)
        root.addLayout(act)

        # ---- 媒体控制条：上一曲 / 播放暂停 / 下一曲 / 音量 ----
        media = QHBoxLayout()
        media.setSpacing(6)
        self.btn_prev = QPushButton()
        self.btn_play = QPushButton()
        self.btn_next = QPushButton()
        for b, tip, ic in ((self.btn_prev, "上一曲", "prev"),
                           (self.btn_play, "播放 / 暂停", "play"),
                           (self.btn_next, "下一曲", "next")):
            b.setFixedSize(38, 32)
            b.setToolTip(tip)
            b.setObjectName("mediaBtn")
            icon = _media_icon(ic)
            if icon.isNull():          # 图标缺失时退回文字，避免空白按钮
                b.setText({"prev": "⏮", "play": "▶", "next": "⏭"}[ic])
            else:
                b.setIcon(icon)
                b.setIconSize(QSize(18, 18))
            media.addWidget(b)
        media.addSpacing(10)
        media.addWidget(QLabel("音量"))
        self.sld_vol = QSlider(Qt.Horizontal)
        self.sld_vol.setRange(0, 100)
        self.sld_vol.setFixedWidth(130)
        self.sld_vol.setToolTip("拖动调节手机媒体音量（松手生效）")
        media.addWidget(self.sld_vol)
        self.lbl_vol = QLabel("—")
        self.lbl_vol.setFixedWidth(38)
        media.addWidget(self.lbl_vol)
        self.btn_mute = QPushButton("静音")
        self.btn_mute.setFixedWidth(52)
        self.btn_mute.setToolTip("一键静音 / 恢复媒体音量")
        self.btn_mute.setObjectName("accentBtn")
        media.addWidget(self.btn_mute)
        media.addStretch(1)
        root.addLayout(media)

        # ---- 电池卡片（带边框）：电量条 + 充电功率 + 温度 + 手动刷新 ----
        self.batt_box = QFrame()
        self.batt_box.setObjectName("batteryBox")
        bb = QHBoxLayout(self.batt_box)
        bb.setContentsMargins(10, 4, 8, 4)
        bb.setSpacing(6)
        bb.addWidget(QLabel("电池"))
        self.batt_bar = QProgressBar()
        self.batt_bar.setObjectName("battBar")
        self.batt_bar.setRange(0, 100)
        self.batt_bar.setTextVisible(False)
        self.batt_bar.setFixedSize(90, 8)
        bb.addWidget(self.batt_bar)
        self.lbl_batt_pct = QLabel("—")
        self.lbl_batt_pct.setFixedWidth(34)
        bb.addWidget(self.lbl_batt_pct)
        self.lbl_batt_chg = QLabel("—")
        self.lbl_batt_chg.setFixedWidth(92)
        bb.addWidget(self.lbl_batt_chg)
        self.lbl_batt_temp = QLabel("")
        bb.addWidget(self.lbl_batt_temp)
        bb.addStretch(1)
        self.btn_batt_refresh = QPushButton("刷新")
        self.btn_batt_refresh.setObjectName("battRefresh")
        self.btn_batt_refresh.setFixedSize(54, 22)
        self.btn_batt_refresh.setToolTip("立即重新读取电池（平时每 5 秒自动刷新一次）")
        self.btn_batt_refresh.clicked.connect(self._manual_refresh_battery)
        bb.addWidget(self.btn_batt_refresh)
        root.addWidget(self.batt_box)

        # ---- 通话卡片：状态 + 接听 / 挂断 + 拨号 ----
        self.call_box = QFrame()
        self.call_box.setObjectName("callBox")
        cb = QHBoxLayout(self.call_box)
        cb.setContentsMargins(10, 4, 8, 4)
        cb.setSpacing(6)
        self.lbl_call_state = QLabel("通话：空闲")
        self.lbl_call_state.setObjectName("hint")
        self.lbl_call_state.setFixedWidth(190)
        cb.addWidget(self.lbl_call_state)
        self.btn_answer = QPushButton("接听")
        self.btn_answer.setObjectName("callAnswer")
        self.btn_answer.setFixedSize(52, 24)
        self.btn_answer.setToolTip("接听来电（KEYCODE_CALL）")
        cb.addWidget(self.btn_answer)
        self.btn_hangup = QPushButton("挂断")
        self.btn_hangup.setObjectName("callHangup")
        self.btn_hangup.setFixedSize(52, 24)
        self.btn_hangup.setToolTip("挂断 / 结束通话（KEYCODE_ENDCALL）")
        cb.addWidget(self.btn_hangup)
        cb.addSpacing(6)
        cb.addWidget(QLabel("号码"))
        self.ed_dial = QLineEdit()
        self.ed_dial.setPlaceholderText("输入号码，例如 10086")
        self.ed_dial.setFixedWidth(130)
        cb.addWidget(self.ed_dial)
        self.btn_dial = QPushButton("拨打")
        self.btn_dial.setObjectName("callAnswer")
        self.btn_dial.setFixedSize(52, 24)
        self.btn_dial.setToolTip("直接拨出该号码")
        cb.addWidget(self.btn_dial)
        cb.addStretch(1)
        root.addWidget(self.call_box)

        root.addStretch(1)

        self.btn_prev.clicked.connect(lambda: self._media_key("prev"))
        self.btn_play.clicked.connect(lambda: self._media_key("play_pause"))
        self.btn_next.clicked.connect(lambda: self._media_key("next"))
        self.btn_mute.clicked.connect(self._toggle_mute)
        self.sld_vol.sliderReleased.connect(self._on_volume_released)
        self.sld_vol.valueChanged.connect(self._on_slider_value)
        self._vol_timer = QTimer(self)
        self._vol_timer.setSingleShot(True)
        self._vol_timer.setInterval(300)
        self._vol_timer.timeout.connect(self._on_volume_released)
        self.mediaState.connect(self._apply_media_state)
        self.batteryInfo.connect(self._apply_battery)
        self.callInfo.connect(self._apply_call_state)
        self.btn_answer.clicked.connect(self._answer_call)
        self.btn_hangup.clicked.connect(self._hangup_call)
        self.btn_dial.clicked.connect(self._dial_number)
        self.ed_dial.returnPressed.connect(self._dial_number)
        self._call_timer = QTimer(self)
        self._call_timer.setInterval(2000)
        self._call_timer.timeout.connect(self._refresh_call)
        self._call_timer.start()
        self._bat_timer = QTimer(self)
        self._bat_timer.setInterval(5000)
        self._bat_timer.timeout.connect(self._refresh_battery)
        self._bat_timer.start()   # 自动刷新：每 5 秒；另有「刷新」按钮手动触发
        self._vol_max = 150
        self._vol_cur = 0
        self._vol_dragging = False
        self._vol_before_mute = 0
        self._play_timer = QTimer(self)
        self._play_timer.setInterval(3000)
        self._play_timer.timeout.connect(self._refresh_media)
        self._play_timer.start()

        self.cb_audio_pc.toggled.connect(self._sync_audio_switch)
        self.cmb_audio.currentIndexChanged.connect(self._sync_audio_switch)
        self.cb_vd.toggled.connect(self._sync_enabled)
        self.cb_rotate.toggled.connect(self._sync_enabled)
        self._sync_enabled()

    # ---------------- 数据绑定 ----------------
    def _refresh_battery(self) -> None:
        """每 5 秒读一次电池（后台线程，不卡界面）。"""
        win = getattr(self, "win", None)
        serial = win.current_serial() if win else ""
        if not win or not serial:
            return
        adb = win.adb

        def job() -> None:
            try:
                info = adb.battery_info(serial)
                if info:
                    self.batteryInfo.emit(info)
            except Exception:
                pass

        import threading
        threading.Thread(target=job, daemon=True).start()

    def _apply_battery(self, info: dict) -> None:
        """把电池读数画到电池卡片（进度条 + 百分比 + 充电功率 + 温度）。"""
        level = info.get("level", -1)
        if level is None or level < 0:
            self.batt_bar.setValue(0)
            self.lbl_batt_pct.setText("—")
            self.lbl_batt_chg.setText("—")
            self.lbl_batt_temp.setText("")
            return
        self.batt_bar.setValue(int(level))
        self.lbl_batt_pct.setText(f"{level}%")
        if info.get("charging"):
            w = info.get("power_w")
            self.lbl_batt_chg.setText(f"充电 {w:.1f} W" if w is not None else "充电中")
        else:
            self.lbl_batt_chg.setText("未充电")
        t = info.get("temp_c")
        self.lbl_batt_temp.setText(f"{t:.1f}°C" if t is not None else "")

    def _manual_refresh_battery(self) -> None:
        """手动刷新：立即读一次（自动刷新是每 5 秒）。"""
        self.btn_batt_refresh.setText("读取中")
        QTimer.singleShot(900, lambda: self.btn_batt_refresh.setText("刷新"))
        self._refresh_battery()

    def _refresh_call(self) -> None:
        """每 2 秒读一次通话状态（后台线程）。"""
        win = getattr(self, "win", None)
        serial = win.current_serial() if win else ""
        if not win or not serial:
            return
        adb = win.adb

        def job() -> None:
            try:
                st, disp = adb.call_state(serial)
            except Exception:
                return          # 失败保持上次显示，别误写成「空闲」
            self.callInfo.emit(st, disp)

        import threading
        threading.Thread(target=job, daemon=True).start()

    def _apply_call_state(self, state: int, display: str) -> None:
        """显示通话状态与联系人名/手机号（受标签宽度限制，过长省略并悬停看全）。"""
        display = (display or "").strip()
        if state == 1:
            full = f"来电：{display or '未知号码'}"
        elif state == 2:
            full = f"通话中：{display}" if display else "通话中"
        else:
            full = "通话：空闲"
        width = max(self.lbl_call_state.width() - 2, 60)
        fm = self.lbl_call_state.fontMetrics()
        self.lbl_call_state.setText(fm.elidedText(full, Qt.ElideRight, width))
        self.lbl_call_state.setToolTip(full if state else "")

    def _answer_call(self) -> None:
        """接听来电。"""
        win = getattr(self, "win", None)
        serial = self._media_serial()
        if not win or not serial:
            return
        adb = win.adb

        def job() -> None:
            import time as _t
            try:
                adb.answer_call(serial)
                _t.sleep(0.8)
            except Exception:
                pass
            self._refresh_call()

        import threading
        threading.Thread(target=job, daemon=True).start()

    def _hangup_call(self) -> None:
        """挂断通话。"""
        win = getattr(self, "win", None)
        serial = self._media_serial()
        if not win or not serial:
            return
        adb = win.adb

        def job() -> None:
            import time as _t
            try:
                adb.hangup_call(serial)
                _t.sleep(0.8)
            except Exception:
                pass
            self._refresh_call()

        import threading
        threading.Thread(target=job, daemon=True).start()

    def _dial_number(self) -> None:
        """拨出输入框里的号码。"""
        number = self.ed_dial.text().strip()
        if not number:
            return
        win = getattr(self, "win", None)
        serial = self._media_serial()
        if not win or not serial:
            return
        adb = win.adb

        def job() -> None:
            import time as _t
            try:
                adb.dial_number(serial, number)
                _t.sleep(1.5)
            except Exception:
                pass
            self._refresh_call()

        import threading
        threading.Thread(target=job, daemon=True).start()

    def _media_serial(self) -> str:
        win = getattr(self, "win", None)
        return win.current_serial() if win else ""

    def _media_key(self, key: str) -> None:
        """发媒体键：上一曲 88 / 播放暂停 85 / 下一曲 87。"""
        win = getattr(self, "win", None)
        serial = self._media_serial()
        if not win or not serial:
            return
        code = {"prev": "88", "play_pause": "85", "next": "87"}.get(key, "")
        if not code:
            return
        adb = win.adb
        import threading

        def job() -> None:
            try:
                adb.keyevent(serial, code)
            except Exception:
                pass
            import time as _t
            _t.sleep(0.5)
            self._refresh_media()

        threading.Thread(target=job, daemon=True).start()

    def _toggle_mute(self) -> None:
        """静音 / 恢复：静音就是设 0，恢复时设回上次值。"""
        win = getattr(self, "win", None)
        serial = self._media_serial()
        if not win or not serial:
            return
        adb = win.adb
        if self._vol_cur > 0:
            self._vol_before_mute = self._vol_cur
            target = 0
        else:
            target = self._vol_before_mute or max(1, self._vol_max // 3)

        def job() -> None:
            import time as _t
            try:
                adb.set_media_volume(serial, target)
                _t.sleep(0.6)
            except Exception:
                pass
            self._refresh_media()

        import threading
        threading.Thread(target=job, daemon=True).start()

    def _on_slider_value(self, v: int) -> None:
        """拖动中只更新百分比；点轨道/键盘微调时 300ms 后统一下发。"""
        self.lbl_vol.setText(f"{v}%")
        if not self.sld_vol.isSliderDown():
            self._vol_timer.start()

    def _on_volume_released(self) -> None:
        """松手 / 防抖到期：把滑块百分比换算成目标音量并发给手机。"""
        self._vol_timer.stop()
        win = getattr(self, "win", None)
        serial = self._media_serial()
        if not win or not serial:
            return
        pct = self.sld_vol.value()
        level = round(pct / 100 * max(1, self._vol_max))
        adb = win.adb
        import threading

        def job() -> None:
            try:
                adb.set_media_volume(serial, level)
            except Exception:
                pass
            import time as _t
            _t.sleep(0.4)
            self._refresh_media()

        threading.Thread(target=job, daemon=True).start()

    def _refresh_media(self) -> None:
        """每 3 秒读一次手机媒体音量与播放状态（后台线程，不卡界面）。"""
        win = getattr(self, "win", None)
        serial = self._media_serial()
        if not win or not serial:
            return
        adb = win.adb

        def job() -> None:
            try:
                cur, mx = adb.media_volume(serial)
                playing = adb.is_media_playing(serial)
                if cur >= 0 and mx > 0:
                    self.mediaState.emit(cur, mx, playing)
            except Exception:
                pass

        import threading
        threading.Thread(target=job, daemon=True).start()

    def _apply_media_state(self, cur: int, mx: int, playing: bool) -> None:
        """把读到的状态画到界面上（拖动滑块时不覆盖用户操作）。"""
        self._vol_max = mx
        self._vol_cur = cur
        if not self.sld_vol.isSliderDown():
            self.sld_vol.blockSignals(True)
            self.sld_vol.setValue(round(cur / mx * 100) if mx else 0)
            self.sld_vol.blockSignals(False)
        self.lbl_vol.setText(f"{round(cur / mx * 100) if mx else 0}%")
        icon = _media_icon("pause" if playing else "play")
        if not icon.isNull():
            self.btn_play.setIcon(icon)
            self.btn_play.setIconSize(QSize(18, 18))
        else:
            self.btn_play.setText("⏸" if playing else "▶")
        self.btn_mute.setText("恢复" if cur == 0 else "静音")

    def _audio_test(self) -> None:
        """用当前声音模式放 5 秒（不开画面窗口），让用户自己听哪种模式有效。"""
        import subprocess
        from PySide6.QtCore import QTimer

        win = getattr(self, "win", None)
        serial = win.current_serial() if win else ""
        if not serial:
            self.btn_audio_test.setText("无设备")
            QTimer.singleShot(2000, lambda: self.btn_audio_test.setText("试听 5 秒"))
            return
        if not self.cb_audio_pc.isChecked():
            self.btn_audio_test.setText("已静音")
            QTimer.singleShot(2000, lambda: self.btn_audio_test.setText("试听 5 秒"))
            return
        mode = str(self.cmb_audio.currentData() or "playback")
        if mode == "off":
            self.btn_audio_test.setText("已静音")
            QTimer.singleShot(2000, lambda: self.btn_audio_test.setText("试听 5 秒"))
            return
        exe = win.kernel_dir / "scrcpy.exe"
        args = [str(exe), "-s", serial, "--no-video", f"--audio-source={mode}"]
        try:
            proc = subprocess.Popen(args, stdout=subprocess.DEVNULL,
                                    stderr=subprocess.DEVNULL, cwd=str(win.kernel_dir))
        except Exception as exc:
            self.btn_audio_test.setText("启动失败")
            win.notify.emit(f"试听启动失败：{exc}")
            QTimer.singleShot(2000, lambda: self.btn_audio_test.setText("试听 5 秒"))
            return
        self.btn_audio_test.setText("播放中…")
        win.notify.emit(f"试听中（{mode}）：请确认电脑有没有声音")
        QTimer.singleShot(5000, lambda: (proc.terminate(),
                                         self.btn_audio_test.setText("试听 5 秒")))

    def _sync_audio_switch(self, *_args) -> None:
        """切换声音开关/模式：联动下拉可用性、刷新预览，并提醒重启投屏才生效。"""
        self.cmb_audio.setEnabled(self.cb_audio_pc.isChecked())
        win = getattr(self, "win", None)
        if win is None:            # 单独使用本页（测试/预览）时不做任何跨页面操作
            return
        try:
            running = any(v for v in win.sessions.running_map().values())
        except Exception:
            running = False
        if running:
            if self.cb_audio_pc.isChecked():
                name = f"电脑播放（{self.cmb_audio.currentText()}）"
            else:
                name = "电脑不出声"
            win.notify.emit(f"声音已设为「{name}」，需停止投屏重新启动才生效")

    def _sync_enabled(self) -> None:
        self.cmb_vd_size.setEnabled(self.cb_vd.isChecked())
        self.cmb_orient.setEnabled(self.cb_rotate.isChecked())
        if self.cb_rotate.isChecked() and str(self.cmb_orient.currentData() or "0") == "0":
            self.cmb_orient.setCurrentIndex(1)  # 默认顺时针 90°

    def set_devices(self, devices: list[Device], keep: set[str] | None = None,
                    fallback_checked: set[str] | None = None) -> None:
        """刷新设备列表，尽量保留原来的勾选状态。"""
        self.dev_list.set_devices(devices, keep, fallback_checked)
        n = sum(1 for d in devices if d.online)
        self.lbl_title.setText(f"Scrcpy控制器【连接 {n} 个设备】")
        if n == 0:
            self.lbl_dev_hint.setText("未检测到设备：请插好 USB 数据线并开启「USB 调试」")
        elif n == 1:
            self.lbl_dev_hint.setText("已连接 1 台设备，可直接启动")
        else:
            self.lbl_dev_hint.setText(f"已连接 {n} 台设备，可多选同时投屏")

    def checked_serials(self) -> list[str]:
        """返回当前被勾选的设备序列号。"""
        return sorted(self.dev_list.checked_serials())

    def set_running(self, running: bool) -> None:
        """根据运行状态更新列表标记与按钮可用性。"""
        self._running = running
        self.btn_launch.setText("停止投屏" if running else "启  动")
        self.btn_launch.setToolTip("点击停止全部投屏会话" if running else "开始投屏")

    def _on_launch(self) -> None:
        """点「启动投屏」：先做环境预检，再交给主窗口启动。"""
        if self._running:
            self.stopRequested.emit()
            return
        serials = self.checked_serials()
        if not serials:
            QMessageBox.information(self, "提示", "请先在「多设备启动」里勾选至少一台设备。")
            return
        self.launchRequested.emit(serials, self.collect_options())

    def collect_options(self) -> MirrorOptions:
        """把界面上的投屏选项收集成 MirrorOptions。"""
        base = getattr(self, "_base_options", MirrorOptions())
        o = dataclasses.replace(base)
        if self.rb_adaptive.isChecked():
            o.resolution = C.RES_ADAPTIVE
        elif self.rb_native.isChecked():
            o.resolution = C.RES_NATIVE
        else:
            for name, rb in self.rb_presets.items():
                if rb.isChecked():
                    o.resolution = name
                    break
        o.strict_vertical = self.cb_strict.isChecked()
        o.always_on_top = self.cb_top.isChecked()
        o.float_toolbar = self.cb_float.isChecked()
        o.record_on_start = self.cb_record.isChecked()
        o.show_touches = self.cb_touch.isChecked()
        o.turn_screen_off = self.cb_black.isChecked()
        o.new_display = self.cb_vd.isChecked()
        o.new_display_size = self.cmb_vd_size.currentText().strip()
        o.rotate = self.cb_rotate.isChecked()
        o.orientation = str(self.cmb_orient.currentData() or "0")
        o.fullscreen = self.cb_full.isChecked()
        o.lock_on_close = self.cb_lock.isChecked()
        if self.cb_audio_pc.isChecked():
            m = str(self.cmb_audio.currentData() or "playback")
            o.audio_mode = m if m in ("playback", "output") else "playback"
        else:
            o.audio_mode = "off"
        o.audio_pc = o.audio_mode != "off"
        return o

    def apply_options(self, o: MirrorOptions) -> None:
        """把配置里的投屏选项回填到界面控件。"""
        self._base_options = dataclasses.replace(o)
        if o.resolution == C.RES_ADAPTIVE:
            self.rb_adaptive.setChecked(True)
        elif o.resolution in self.rb_presets:
            self.rb_presets[o.resolution].setChecked(True)
        else:
            self.rb_native.setChecked(True)
        self.cb_strict.setChecked(o.strict_vertical)
        self.cb_top.setChecked(o.always_on_top)
        self.cb_float.setChecked(o.float_toolbar)
        self.cb_record.setChecked(o.record_on_start)
        self.cb_touch.setChecked(o.show_touches)
        self.cb_black.setChecked(o.turn_screen_off)
        self.cb_vd.setChecked(o.new_display)
        idx = self.cmb_vd_size.findText(o.new_display_size)
        if idx >= 0:
            self.cmb_vd_size.setCurrentIndex(idx)
        else:
            self.cmb_vd_size.setEditText(o.new_display_size)
        self.cb_rotate.setChecked(o.rotate)
        i = self.cmb_orient.findData(o.orientation)
        self.cmb_orient.setCurrentIndex(max(0, i))
        self.cb_full.setChecked(o.fullscreen)
        self.cb_lock.setChecked(o.lock_on_close)
        mode = getattr(o, "audio_mode", "") or ("playback" if getattr(o, "audio_pc", True) else "off")
        if mode not in ("playback", "output", "off"):
            mode = "playback"
        self.cb_audio_pc.setChecked(mode != "off")
        i = self.cmb_audio.findData("playback" if mode == "off" else mode)
        self.cmb_audio.setCurrentIndex(max(0, i))
        self.cmb_audio.setEnabled(mode != "off")
        self._sync_enabled()
        self._base_options = dataclasses.replace(o)

    # ---------------- 对话框 ----------------


    def _show_shortcuts(self) -> None:
        """弹出快捷键说明对话框。"""
        dlg = QDialog(self)
        dlg.setWindowTitle("快捷键 / 鼠标操作")
        dlg.resize(430, 520)
        lay = QVBoxLayout(dlg)
        txt = QTextEdit(dlg)
        txt.setReadOnly(True)
        txt.setPlainText(C.SHORTCUT_HELP)
        lay.addWidget(txt)
        btn = QPushButton("知道了", dlg)
        btn.clicked.connect(dlg.accept)
        lay.addWidget(btn, 0, Qt.AlignRight)
        dlg.exec()

    def _show_about(self) -> None:
        """关于窗口：版本、正在运行的文件（含修改时间），便于核对是不是新版。"""
        import os
        import sys
        from datetime import datetime

        exe = Path(sys.executable if getattr(sys, "frozen", False) else __file__)
        try:
            mtime = datetime.fromtimestamp(exe.stat().st_mtime).strftime("%Y-%m-%d %H:%M")
        except OSError:
            mtime = "未知"
        QMessageBox.about(
            self, "关于",
            f"<b>Scrcpy 投屏工具箱 v{C.APP_VERSION}</b><br>"
            f"<span style='color:#666'>运行文件：{exe}<br>"
            f"文件时间：{mtime}（PID {os.getpid()}）</span><br><br>"
            "基于开源项目 <b>scrcpy 5.0.1</b>（Genymobile）制作的中文图形界面。<br>"
            "本工具只负责界面与参数拼装，投屏内核与版权归 scrcpy 项目所有。<br><br>"
            "内核要求：Android 5.0 及以上；「第二桌面」需 Android 12+。<br>"
            "配置文件与截图/录像保存在：<br>%LOCALAPPDATA%\\ScrcpyToolbox\\",
        )
