"""工具页：摄像头镜像（广角/主摄/长焦/前置）/ 文件传输 / 高级选项。"""
from __future__ import annotations

import logging
import threading
import time

from PySide6.QtCore import Qt, QTimer, Signal
from PySide6.QtWidgets import (
    QApplication, QCheckBox, QComboBox, QFileDialog, QGroupBox, QHBoxLayout,
    QLabel, QLineEdit, QPlainTextEdit, QPushButton, QVBoxLayout, QWidget,
)

from ...core import cameras as cams_mod
from ...core import filepush
from ...core import notify_watch
from ...logging_setup import log_event

log = logging.getLogger("ui.tools")


class DropArea(QLabel):
    filesDropped = Signal(list)

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.setAcceptDrops(True)
        self.setAlignment(Qt.AlignCenter)
        self.setMinimumHeight(72)
        self.setText("把文件拖到这里 → 发送到手机 Downloads")
        self._style("border: 1px dashed #E8B7C6; border-radius: 8px; color:#A08D95;"
                    "background:#FFFAFC; padding:8px;")

    def _style(self, css: str) -> None:
        self.setStyleSheet(css)

    def dragEnterEvent(self, e) -> None:  # noqa: N802
        """拖入文件时判断是否接受（只接受普通文件）。"""
        if e.mimeData().hasUrls():
            e.acceptProposedAction()
            self._style("border: 1px dashed #F0537E; border-radius: 8px;"
                        "color:#E8557F; background:#FFF0F4; padding:8px;")

    def dragLeaveEvent(self, e) -> None:  # noqa: N802
        """拖拽离开时恢复提示文案。"""
        self._style("border: 1px dashed #E8B7C6; border-radius: 8px;"
                    "color:#A08D95; background:#FFFAFC; padding:8px;")

    def dropEvent(self, e) -> None:  # noqa: N802
        """放下文件后填入待推送路径。"""
        paths = [u.toLocalFile() for u in e.mimeData().urls() if u.isLocalFile()]
        if paths:
            self.filesDropped.emit(paths)
        self.dragLeaveEvent(e)


class ToolsPage(QWidget):
    cameraLaunchRequested = Signal(object)
    camerasLoaded = Signal(list, dict, str)   # cams, presets, error
    pushFetched = Signal(str, list, str, int)   # serial, 通知列表, 错误, 代次

    # 消息推送轮询间隔（秒）：太密会占用 adb，1.5~2 秒足够及时
    PUSH_INTERVAL = 2.0

    def __init__(self, win, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.win = win
        self._cams: list[cams_mod.Camera] = []
        self._presets: dict[str, int | None] = {}
        self._want_camera_id: str = ""
        self._loading = False
        # 消息推送状态
        self._push_ui_ready = False
        self._push_busy = False
        self._push_primed = False
        self._push_serial = ""
        self._push_seen: set[tuple[str, str, str]] = set()
        self._push_gen = 0
        self._push_notice_until = 0.0     # 「已推送」提示保留到此时刻
        self._push_status_cache = ""
        self.setObjectName("pageBody")
        self._build_ui()
        self.camerasLoaded.connect(self._on_cameras)
        self.pushFetched.connect(self._on_push_fetched)
        self._push_timer = QTimer(self)
        self._push_timer.setInterval(int(self.PUSH_INTERVAL * 1000))
        self._push_timer.timeout.connect(self._push_tick)
        self._push_ui_ready = True

    # ---------------- UI ----------------
    def _build_ui(self) -> None:
        """搭素材页：摄像头镜像、文件推送、命令预览。"""
        root = QVBoxLayout(self)
        root.setContentsMargins(12, 10, 12, 10)
        root.setSpacing(8)
        title = QLabel("更多工具")
        title.setObjectName("pageTitle")
        root.addWidget(title)

        # ---- 摄像头 ----
        gb_cam = QGroupBox("摄像头镜像（把手机当电脑摄像头）")
        v = QVBoxLayout(gb_cam)
        v.setContentsMargins(10, 6, 10, 8)
        v.setSpacing(6)

        row = QHBoxLayout()
        row.addWidget(QLabel("镜头"))
        self.cmb_cam = QComboBox()
        self.cmb_cam.setMinimumWidth(230)
        self.cmb_cam.currentIndexChanged.connect(lambda _i: self._on_cam_changed())
        row.addWidget(self.cmb_cam, 1)
        self.btn_cam_refresh = QPushButton("刷新")
        self.btn_cam_refresh.setToolTip("重新读取手机摄像头列表（约 3~6 秒）")
        self.btn_cam_refresh.clicked.connect(lambda: self.refresh_cameras_async(force=True))
        row.addWidget(self.btn_cam_refresh)
        self.btn_cam = QPushButton("启动摄像头镜像")
        self.btn_cam.clicked.connect(self._start_camera)
        row.addWidget(self.btn_cam)
        v.addLayout(row)

        row2cam = QHBoxLayout()
        row2cam.addWidget(QLabel("分辨率"))
        self.ed_cam_size = QLineEdit()
        self.ed_cam_size.setPlaceholderText("留空=自动，如 1920x1080")
        self.ed_cam_size.setFixedWidth(170)
        row2cam.addWidget(self.ed_cam_size)
        row2cam.addWidget(QLabel("变焦"))
        self.ed_cam_zoom = QLineEdit()
        self.ed_cam_zoom.setPlaceholderText("如 3.2")
        self.ed_cam_zoom.setFixedWidth(70)
        self.ed_cam_zoom.setToolTip("可选：变焦倍率，1 为原始视角；留空表示不设置")
        row2cam.addWidget(self.ed_cam_zoom)
        row2cam.addStretch(1)
        v.addLayout(row2cam)

        self.lbl_cam_detail = QLabel("正在读取摄像头信息…")
        self.lbl_cam_detail.setObjectName("hint")
        self.lbl_cam_detail.setWordWrap(True)
        v.addWidget(self.lbl_cam_detail)
        root.addWidget(gb_cam)

        # ---- 文件传输 ----
        gb_file = QGroupBox("文件传输")
        f = QVBoxLayout(gb_file)
        f.setContentsMargins(10, 6, 10, 8)
        self.drop = DropArea()
        self.drop.filesDropped.connect(self._push_files)
        f.addWidget(self.drop)
        row2 = QHBoxLayout()
        row2.addWidget(QLabel("目标目录"))
        self.ed_remote = QLineEdit("/sdcard/Download/")
        self.ed_remote.setFixedWidth(240)
        row2.addWidget(self.ed_remote)
        self.btn_pick = QPushButton("选择文件…")
        self.btn_pick.clicked.connect(self._pick_files)
        row2.addWidget(self.btn_pick)
        row2.addStretch(1)
        f.addLayout(row2)
        root.addWidget(gb_file)

        # ---- 消息推送（微信 / QQ） ----
        gb_push = QGroupBox("消息推送（微信 / QQ → 电脑）")
        p = QVBoxLayout(gb_push)
        p.setContentsMargins(10, 6, 10, 8)
        p.setSpacing(5)
        row_push = QHBoxLayout()
        self.cb_notify = QCheckBox("开启微信 / QQ 消息推送到电脑")
        self.cb_notify.setToolTip(
            "电脑每 2 秒读一次手机通知；收到新的微信 / QQ 消息时在屏幕右下角弹通知。"
            "仅通过 adb 读取，无需在手机装 App。")
        self.cb_notify.toggled.connect(self._on_notify_toggled)
        row_push.addWidget(self.cb_notify)
        row_push.addStretch(1)
        self.btn_push_test = QPushButton("测试弹窗")
        self.btn_push_test.setToolTip("立即弹一张示例通知卡片，检查桌面通知是否正常")
        self.btn_push_test.clicked.connect(self._test_push)
        row_push.addWidget(self.btn_push_test)
        p.addLayout(row_push)
        self.lbl_push_status = QLabel("未开启")
        self.lbl_push_status.setObjectName("hint")
        self.lbl_push_status.setWordWrap(True)
        p.addWidget(self.lbl_push_status)
        root.addWidget(gb_push)

        # ---- 高级 ----
        gb_adv = QGroupBox("高级选项")
        a = QVBoxLayout(gb_adv)
        a.setContentsMargins(10, 6, 10, 8)
        a.setSpacing(5)
        row3 = QHBoxLayout()
        self.cb_awake = QCheckBox("保持设备唤醒")
        row3.addWidget(self.cb_awake)
        row3.addStretch(1)
        a.addLayout(row3)
        tip_kbd = QLabel("键盘 / 输入法、声音相关设置都在「投屏」页；这里只放摄像头、文件与高级项。")
        tip_kbd.setObjectName("hint")
        tip_kbd.setWordWrap(True)
        a.addWidget(tip_kbd)
        row4 = QHBoxLayout()
        row4.addWidget(QLabel("启动后自动打开应用（包名）"))
        self.ed_start_app = QLineEdit()
        self.ed_start_app.setPlaceholderText("可留空，例如 com.tencent.mm")
        row4.addWidget(self.ed_start_app, 1)
        a.addLayout(row4)
        row5 = QHBoxLayout()
        row5.addWidget(QLabel("当前等效命令行"))
        self.btn_copy = QPushButton("复制")
        self.btn_copy.clicked.connect(self._copy_cmd)
        row5.addStretch(1)
        row5.addWidget(self.btn_copy)
        a.addLayout(row5)
        self.txt_cmd = QPlainTextEdit()
        self.txt_cmd.setReadOnly(True)
        self.txt_cmd.setFixedHeight(62)
        a.addWidget(self.txt_cmd)
        root.addWidget(gb_adv)
        root.addStretch(1)
        self._rebuild_combo()

    # ---------------- 摄像头 ----------------
    def refresh_cameras_async(self, force: bool = False) -> None:
        """异步刷新相机列表（需要设备在线）。"""
        serial = self.win.current_serial()
        if not serial:
            self.lbl_cam_detail.setText("没有在线设备，插好手机后会自动读取摄像头。")
            self._rebuild_combo()
            return
        if self._loading:
            return
        self._loading = True
        self.btn_cam_refresh.setEnabled(False)
        self.lbl_cam_detail.setText("正在读取摄像头列表（首次约 3~6 秒）…")
        kernel = self.win.kernel_dir
        model = ""
        for d in self.win._devices:
            if d.serial == serial:
                model = f"{d.model} {d.product}"
                break

        def job() -> None:
            """后台线程体：在工作线程里做耗时操作，结果通过信号回主线程。"""
            try:
                cams = cams_mod.list_cameras(kernel, serial, force=force)
                if not cams:
                    self.camerasLoaded.emit([], {}, "没有读取到摄像头（相机可能被其它应用占用）")
                    return
                self.camerasLoaded.emit(cams, cams_mod.resolve_presets(model, "", cams), "")
            except Exception as exc:
                self.camerasLoaded.emit([], {}, f"读取摄像头失败：{exc}")

        threading.Thread(target=job, daemon=True).start()

    def _on_cameras(self, cams: list, presets: dict, error: str) -> None:
        """相机列表异步加载完成后的回填与提示。"""
        self._loading = False
        self.btn_cam_refresh.setEnabled(True)
        if error:
            self._cams, self._presets = [], {}
            self.lbl_cam_detail.setText(error + "；仍可点「启动摄像头镜像」用默认后置。")
            self._rebuild_combo()
            return
        self._cams, self._presets = cams, presets
        self._rebuild_combo()
        self._on_cam_changed()

    def _rebuild_combo(self) -> None:
        """镜头下拉只保留「后置主摄」和「前置」两项（自动/其余摄像头不再列出）。"""
        self._loading = True
        cur = self.cmb_cam.currentData()
        if cur is None and self._want_camera_id:
            cur = ("id", str(self._want_camera_id))
        self.cmb_cam.clear()
        by_id = {c.id: c for c in self._cams}

        for key, label in cams_mod.MENU_PRESET_ORDER:
            cid = self._presets.get(key)
            if cid is not None and cid in by_id:
                self.cmb_cam.addItem(f"{label}　(id={cid})", ("preset", key))
            else:
                self.cmb_cam.addItem(f"{label}　(未检测到)", ("preset", key))

        idx = -1
        if cur is not None:
            idx = self.cmb_cam.findData(cur)
        if idx < 0 and self._want_camera_id:
            want = str(self._want_camera_id)
            for i in range(self.cmb_cam.count()):
                d = self.cmb_cam.itemData(i)
                if not d:
                    continue
                if d[0] == "id" and d[1] == want:
                    idx = i
                    break
                if d[0] == "preset" and str(self._presets.get(d[1])) == want:
                    idx = i
                    break
        if idx >= 0:
            self.cmb_cam.setCurrentIndex(idx)
        self._loading = False

    def _on_cam_changed(self) -> None:
        """相机选择变化时，联动更新分辨率、缩放等控件。"""
        if self._loading:
            return
        cid, facing, label = self._choice()
        if cid:
            cam = next((c for c in self._cams if str(c.id) == str(cid)), None)
            extra = f"　{cam.size_text}" if cam else ""
            self.lbl_cam_detail.setText(
                f"{label} → camera-id={cid}{extra}。若黑屏或画面不对：可改选「前置」，"
                "或确认相机没有被其它应用占用。")
        else:
            self.lbl_cam_detail.setText(
                f"{label} → 使用 --camera-facing={facing}。"
                "请等摄像头列表读取完成后再选「后置主摄」或「前置」。")

    def _choice(self) -> tuple[str, str, str]:
        """取下拉框里 data 对应的值，没有就返回默认值。"""
        data = self.cmb_cam.currentData()
        if not data:
            return ("", "back", self.cmb_cam.currentText() or "自动（默认后置）")
        kind, value = data
        if kind == "preset":
            cid = self._presets.get(value)
            label = dict(cams_mod.PRESET_ORDER).get(value, value)
            facing = "front" if value == "front" else "back"
            return (str(cid) if cid is not None else "", facing, label)
        if kind == "id":
            cam = next((c for c in self._cams if str(c.id) == str(value)), None)
            facing = cam.facing if cam else "back"
            return (value, facing, f"摄像头{value}")
        return ("", value, "自动（默认前置）" if value == "front" else "自动（默认后置）")

    # ---------------- 消息推送 ----------------
    def _push_status(self, text: str) -> None:
        """更新推送状态文字（相同内容不重复刷新，避免界面抖动）。"""
        if text == self._push_status_cache:
            return
        self._push_status_cache = text
        self.lbl_push_status.setText(text)

    def _on_notify_toggled(self, checked: bool) -> None:
        """开关切换：保存到配置并启停轮询。"""
        if not self._push_ui_ready:
            return
        cfg = getattr(self.win, "cfg", None)
        if cfg is not None and getattr(cfg, "notify_push", None) != checked:
            cfg.notify_push = checked
            try:
                self.win.save_config()
            except Exception:
                pass
        if checked:
            self._start_push()
        else:
            self._stop_push()

    def _start_push(self) -> None:
        """启动消息轮询（首轮只建基线，不把旧通知当新消息弹）。"""
        self._push_gen += 1
        self._push_busy = False
        self._push_primed = False
        self._push_serial = ""
        self._push_seen = set()
        self._push_notice_until = 0.0
        tray = getattr(self.win, "tray", None)
        if tray is not None:
            try:
                tray.ensure()      # 系统通知需要托盘图标
            except Exception:
                pass
        self._push_status("已开启，正在连接设备…")
        if not self._push_timer.isActive():
            self._push_timer.start()
        self._push_tick()

    def _stop_push(self) -> None:
        """关闭推送（停止轮询）。"""
        self._push_gen += 1
        self._push_timer.stop()
        self._push_busy = False
        self._push_primed = False
        self._push_notice_until = 0.0
        self._push_status("未开启")

    def shutdown_push(self) -> None:
        """程序退出前停掉定时器。"""
        try:
            self._push_timer.stop()
        except Exception:
            pass

    def _push_tick(self) -> None:
        """定时器回调（主线程）：把这一轮读取交给后台线程。"""
        if not self._push_timer.isActive() or self._push_busy:
            return
        serial = self.win.current_serial()
        if not serial:
            self._push_serial = ""
            self._push_primed = False
            self._push_status("等待设备连接：插好 USB 或先在「无线」页连上手机")
            return
        self._push_busy = True
        adb = self.win.adb
        gen = self._push_gen

        def job() -> None:
            try:
                items = notify_watch.fetch_notifications(adb, serial)
                self.pushFetched.emit(serial, items, "", gen)
            except Exception as exc:
                self.pushFetched.emit(serial, [], str(exc), gen)

        threading.Thread(target=job, daemon=True).start()

    def _on_push_fetched(self, serial: str, items: list, error: str, gen: int) -> None:
        """后台读完通知后回到主线程：对比快照，有新消息就弹窗。"""
        if gen != self._push_gen:
            return      # 期间开/关过推送，旧结果丢弃
        self._push_busy = False
        if not self.cb_notify.isChecked():
            return
        if error:
            self._push_serial = ""
            self._push_primed = False
            self._push_notice_until = 0.0
            log.warning("读取手机通知失败：%s", error)
            self._push_status(f"读取通知失败：{error[:80]}（会自动重试）")
            return
        sigs = {n.sig for n in items}
        if not self._push_primed or serial != self._push_serial:
            # 第一轮 / 换设备：只记基线，不弹旧消息
            self._push_seen = sigs
            self._push_primed = True
            self._push_serial = serial
            self._push_notice_until = 0.0
            self._push_status(self._push_running_text(serial))
            return
        new = [n for n in items if n.sig not in self._push_seen]
        self._push_seen = sigs
        for n in new:
            # 只记条数/长度，不把聊天内容写进日志
            log_event(log, "NOTIFY_PUSH", app=n.app,
                      title_len=len(n.title), text_len=len(n.text))
            try:
                self.win.notify_phone_message(
                    n.app, n.title or "新消息", n.text or "（新消息）")
            except Exception as exc:
                log.warning("消息弹窗失败：%s", exc)
        if new:
            last = new[-1]
            head = f"{last.app} · {last.title}" if last.title else last.app
            extra = f" 等 {len(new)} 条" if len(new) > 1 else ""
            self._push_notice_until = time.time() + 8
            self._push_status(f"已推送：{head}{extra}（{time.strftime('%H:%M:%S')}）")
        elif time.time() >= self._push_notice_until:
            self._push_status(self._push_running_text(serial))

    def _push_running_text(self, serial: str) -> str:
        """运行中的状态文案。"""
        return (f"正在监听 {serial}：每 {self.PUSH_INTERVAL:g} 秒检查一次，"
                "微信 / QQ 新消息弹右下角通知（消息内容不写日志）")

    def _test_push(self) -> None:
        """弹一张示例通知卡片，验证桌面通知是否可用。"""
        try:
            ok = self.win.notify_phone_message(
                "测试", "消息推送测试", "看到这张卡片说明桌面通知正常；点一下可恢复主窗口。")
        except Exception as exc:
            ok = False
            log.warning("测试弹窗失败：%s", exc)
        if not ok:
            self._push_status("桌面通知不可用，已改用窗口提示条")

    # ---------------- 绑定 ----------------
    def load_from(self, o) -> None:
        """把配置里的素材页选项回填到界面。"""
        self.ed_cam_size.setText(o.camera_size)
        self.ed_cam_zoom.setText(o.camera_zoom)
        self.cb_awake.setChecked(o.stay_awake)
        self.ed_start_app.setText(o.start_app)
        self._want_camera_id = str(o.camera_id or "")
        if self._want_camera_id:
            self._rebuild_combo()
        # 消息推送开关：从配置恢复并启动（默认开启）
        want = bool(getattr(getattr(self.win, "cfg", None), "notify_push", True))
        if self.cb_notify.isChecked() != want:
            self.cb_notify.setChecked(want)   # 触发 toggled → 保存并启停
        elif want:
            self._start_push()

    def apply_to(self, o):
        """把界面上的素材页选项写回配置。"""
        cid, facing, _label = self._choice()
        o.camera_id = cid
        o.camera_facing = facing
        o.camera_size = self.ed_cam_size.text().strip()
        o.camera_zoom = self.ed_cam_zoom.text().strip()
        o.stay_awake = self.cb_awake.isChecked()
        o.start_app = self.ed_start_app.text().strip()
        return o

    def set_command_preview(self, text: str) -> None:
        """显示「等效命令」文本。"""
        self.txt_cmd.setPlainText(text)

    # ---------------- 动作 ----------------
    def _start_camera(self) -> None:
        """用当前相机参数启动一次摄像头镜像。"""
        serial = self.win.current_serial()
        if not serial:
            self.win.notify.emit("没有在线设备")
            return
        import dataclasses
        o = dataclasses.replace(self.win.mirror_options())
        o.camera_mode = True
        o.turn_screen_off = False
        o.new_display = False
        o.show_touches = False
        o.fullscreen = False
        o.record_on_start = False
        cid, facing, _label = self._choice()
        o.camera_id = cid
        o.camera_facing = facing
        o.camera_size = self.ed_cam_size.text().strip()
        o.camera_zoom = self.ed_cam_zoom.text().strip()
        self.cameraLaunchRequested.emit(o)

    def _pick_files(self) -> None:
        paths, _ = QFileDialog.getOpenFileNames(self, "选择要发送的文件")
        if paths:
            self._push_files(paths)

    def _push_files(self, paths: list[str]) -> None:
        """把选中的本地文件推送到设备指定目录。"""
        serial = self.win.current_serial()
        if not serial:
            self.win.notify.emit("没有在线设备")
            return
        remote = self.ed_remote.text().strip() or "/sdcard/Download/"
        if not remote.endswith("/"):
            remote += "/"
        adb = self.win.adb

        def job() -> None:
            """后台线程体：在工作线程里做耗时操作，结果通过信号回主线程。"""
            ok, failed = filepush.push_files(adb, serial, paths, remote)
            msg = f"已发送 {ok}/{len(paths)} 个文件到 {remote}"
            if failed:
                msg += f"（失败 {len(failed)} 个，详见日志）"
            self.win.notify.emit(msg)

        threading.Thread(target=job, daemon=True).start()
        self.win.notify.emit(f"正在发送 {len(paths)} 个文件…")

    def _copy_cmd(self) -> None:
        QApplication.clipboard().setText(self.txt_cmd.toPlainText())
        self.win.notify.emit("命令行已复制")
