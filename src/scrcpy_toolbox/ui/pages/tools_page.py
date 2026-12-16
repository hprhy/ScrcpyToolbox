"""工具页：摄像头镜像（广角/主摄/长焦/前置）/ 文件传输 / 高级选项。"""
from __future__ import annotations

import logging
import threading

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QApplication, QCheckBox, QComboBox, QFileDialog, QGroupBox, QHBoxLayout,
    QLabel, QLineEdit, QPlainTextEdit, QPushButton, QVBoxLayout, QWidget,
)

from ...core import cameras as cams_mod
from ...core import filepush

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

    def __init__(self, win, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.win = win
        self._cams: list[cams_mod.Camera] = []
        self._presets: dict[str, int | None] = {}
        self._want_camera_id: str = ""
        self._loading = False
        self.setObjectName("pageBody")
        self._build_ui()
        self.camerasLoaded.connect(self._on_cameras)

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
        """按「广角/主摄/长焦/前置 → 自动 → 全部摄像头」重建下拉框。"""
        self._loading = True
        cur = self.cmb_cam.currentData()
        if cur is None and self._want_camera_id:
            cur = ("id", str(self._want_camera_id))
        self.cmb_cam.clear()
        by_id = {c.id: c for c in self._cams}

        for key, label in cams_mod.PRESET_ORDER:
            cid = self._presets.get(key)
            if cid is not None and cid in by_id:
                self.cmb_cam.addItem(f"{label}　(id={cid})", ("preset", key))
            else:
                self.cmb_cam.addItem(f"{label}　(未检测到)", ("preset", key))

        self.cmb_cam.insertSeparator(self.cmb_cam.count())
        self.cmb_cam.addItem("自动（默认后置）", ("auto", "back"))
        self.cmb_cam.addItem("自动（默认前置）", ("auto", "front"))

        if self._cams:
            self.cmb_cam.insertSeparator(self.cmb_cam.count())
            for c in sorted(self._cams, key=lambda x: (x.facing != "back", x.id)):
                self.cmb_cam.addItem(c.label, ("id", str(c.id)))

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
                f"{label} → camera-id={cid}{extra}。若黑屏或画面不对：小米等机型可能限制"
                "第三方读取长焦，可改选「后置主摄」并把「变焦」填 3.2。")
        else:
            self.lbl_cam_detail.setText(
                f"{label} → 使用 --camera-facing={facing}。想看广角/主摄/长焦切换，"
                "请等摄像头列表读取完成后再选。")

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
