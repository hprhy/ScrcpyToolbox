"""主窗口：侧边栏导航 + 各功能页 + 会话编排。"""
from __future__ import annotations

import dataclasses
import logging
import os
import time
from pathlib import Path

from PySide6.QtCore import QSize, Qt, QTimer, Signal
from PySide6.QtGui import QFont, QGuiApplication, QIcon
from PySide6.QtWidgets import (
    QApplication, QFileDialog, QHBoxLayout, QLabel, QListWidget, QListWidgetItem,
    QMainWindow, QMessageBox, QStackedWidget, QVBoxLayout, QWidget,
)

from .. import constants as C
from .. import paths
from ..config import AppConfig, ConfigStore, MirrorOptions
from ..core.adb import AdbClient
from ..core.devices import DeviceWatcher
from ..core.ime import (ImeGuard, belongs_to, current_layout, foreground_window,
                        is_english, loaded_layouts)
from ..core.scrcpy_cmd import (RunContext, build_args, explain, record_path_for,
                               validate, window_title)
from ..core.win_follow import find_window_by_title
from ..logging_setup import log_event
from ..core.scrcpy_runner import SessionManager
from ..logging_setup import set_redaction
from .pages.capture_page import CapturePage
from .pages.log_page import LogPage
from .pages.mirror_page import MirrorPage
from .pages.security_page import SecurityPage
from .pages.settings_page import SettingsPage
from .pages.tools_page import ToolsPage
from .pages.wireless_page import WirelessPage
from .tray import TrayController
from .widgets.device_list import Toast
from .widgets.float_toolbar import FloatToolbar
from .widgets.notice_detail import NoticeDetailDialog
from .widgets.popup_notice import NoticeCard

log = logging.getLogger("ui.main")

# 一级菜单：分组标题（不可点）+ 条目。
# 分组只负责归类，条目才是页面；顺序与 stack 里的页面顺序一致。
NAV = [
    ("group", "连接"),
    ("投屏", "手机投屏与画面参数"),
    ("无线", "无线配对与连接"),
    ("group", "内容"),
    ("素材", "截图与录屏"),
    ("工具", "摄像头 / 文件 / 高级"),
    ("group", "系统"),
    ("日志", "运行日志与诊断"),
    ("安全", "隐私、清理与分享检查"),
    ("设置", "画面参数、窗口行为与日志策略"),
]


class MainWindow(QMainWindow):
    notify = Signal(str)   # 供后台线程安全地弹提示

    def __init__(self, store: ConfigStore) -> None:
        super().__init__()
        self.store = store
        self.cfg: AppConfig = store.load()
        set_redaction(self.cfg.redact_logs)
        self.app_version = C.APP_VERSION
        self.data_dir = paths.data_dir()
        self.logs_dir = paths.logs_dir()
        self.shots_dir = paths.shots_dir()
        self.records_dir = paths.records_dir()
        self.cache_dir = paths.cache_dir()
        paths.ensure_dirs()

        self.kernel_dir = self._resolve_kernel()
        self.adb = AdbClient(self.cfg.adb_path or (self.kernel_dir / "adb.exe"))
        self.sessions = SessionManager(self.adb, self)
        self.watcher: DeviceWatcher | None = None
        self.float_bars: dict[str, FloatToolbar] = {}
        self._notice_cards: list[NoticeCard] = []    # 右下角消息通知卡片
        self._notice_details: list[NoticeDetailDialog] = []   # 已打开的「消息详情」窗口
        # 断线重连：记住每台设备上次的启动参数与已重试次数
        self._last_args: dict[str, list[str]] = {}
        self._reconnect_try: dict[str, int] = {}
        self._devices = []
        # 关闭行为：点 X 默认收进托盘；用户可在「安全与隐私」页关掉这个行为。
        # _allow_close 是内部闸门：只有托盘菜单「退出」或系统关机才会置 True，
        # 置 True 后 closeEvent 才走真正的收尾流程。
        self._allow_close = False
        self.tray = TrayController(self, paths.APP_TITLE, self.windowIcon())
        # 投屏窗口的输入法守卫：窗口是异步出现的，用定时器反复扫描补挂
        self.ime = ImeGuard(set(loaded_layouts()))
        self._ime_locked: set[int] = set()   # 当前处于「已锁英文」的投屏窗口
        self._ime_timer = QTimer(self)
        self._ime_timer.setInterval(400)     # 聚焦切换要跟手：400ms 轮询开销可忽略
        self._ime_timer.timeout.connect(self._sync_ime)


        self.setWindowTitle(f"Scrcpy 投屏工具箱 v{C.APP_VERSION}")
        icon = paths.resource("app.ico")
        if icon.exists():
            self.setWindowIcon(QIcon(str(icon)))
        self.resize(760, 730)
        self.setMinimumSize(700, 660)
        self._build_ui()
        self._wire()
        self.toast = Toast(self)
        self.notify.connect(self.toast.show_text)

        if self.cfg.window_geometry:
            try:
                from PySide6.QtCore import QByteArray
                self.restoreGeometry(QByteArray.fromBase64(
                    self.cfg.window_geometry.encode("ascii")))
            except Exception:
                pass

        self._start_watcher()
        self.pages_tools.load_from(self.cfg.mirror)
        self.pages_wireless.set_last_ip(self.cfg.last_wireless_ip)

    # ---------------- 界面 ----------------
    def _build_ui(self) -> None:
        """搭主窗口骨架：左侧导航 + 右侧页面栈 + 底部状态栏。"""
        central = QWidget()
        central.setObjectName("central")
        root = QHBoxLayout(central)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        # 侧栏容器：整列统一深色底，方便做「分组 + 条目」两级菜单
        side = QWidget()
        side.setObjectName("sidebarHost")
        side.setFixedWidth(132)
        left = QVBoxLayout(side)
        left.setContentsMargins(0, 0, 0, 0)
        left.setSpacing(0)

        brand = QLabel("Scrcpy 工具箱")
        brand.setObjectName("brand")
        f = QFont()
        f.setPointSize(11)
        f.setBold(True)
        brand.setFont(f)
        left.addWidget(brand)
        sub = QLabel("投屏控制台")
        sub.setObjectName("brandSub")
        left.addWidget(sub)

        self.nav = QListWidget()
        self.nav.setObjectName("sidebar")
        self._nav_map: dict[int, int] = {}      # 行号 -> 页面下标（分组行不映射）
        page_index = 0
        for name, tip in NAV:
            it = QListWidgetItem(name)
            it.setToolTip(tip)
            if name == "group":
                # 分组标题：不可选中、不可点，只承担分类作用
                it.setText(tip)
                it.setFlags(Qt.NoItemFlags)
                it.setSizeHint(QSize(0, 26))
                self.nav.addItem(it)
            else:
                it.setTextAlignment(Qt.AlignLeft | Qt.AlignVCenter)
                self._nav_map[self.nav.count()] = page_index
                self.nav.addItem(it)
                page_index += 1
        self.nav.currentRowChanged.connect(self._on_nav)
        left.addWidget(self.nav, 1)
        root.addWidget(side)

        self.stack = QStackedWidget()
        self.pages_mirror = MirrorPage(self.cfg.mirror)
        self.pages_mirror.win = self      # 供页面回调主窗口（提示、刷新预览）
        self.pages_wireless = WirelessPage(self)
        self.pages_capture = CapturePage(self)
        self.pages_tools = ToolsPage(self)
        self.pages_log = LogPage(self)
        self.pages_security = SecurityPage(self)
        self.pages_settings = SettingsPage(self)
        for p in (self.pages_mirror, self.pages_wireless, self.pages_capture,
                  self.pages_tools, self.pages_log, self.pages_security,
                  self.pages_settings):
            self.stack.addWidget(p)
        root.addWidget(self.stack, 1)
        self.setCentralWidget(central)
        # 托盘信号：显示窗口 / 真正退出（托盘图标本身懒创建，第一次隐藏时才建）
        self.tray.showRequested.connect(self._show_from_tray)
        self.tray.quitRequested.connect(self.quit_app)
        try:
            start_page = int(os.environ.get("SCB_START_PAGE", "0") or 0)
        except ValueError:
            start_page = 0
        start_page = max(0, min(start_page, self.stack.count() - 1))
        row = next((r for r, idx in self._nav_map.items() if idx == start_page), 0)
        self.nav.setCurrentRow(row)
        self.statusBar().showMessage("就绪")

    def _wire(self) -> None:
        """把各页面的信号统一接到主窗口的处理函数上。"""
        self.pages_mirror.launchRequested.connect(self._launch)
        self.pages_mirror.stopRequested.connect(self._stop_all)
        self.pages_tools.cameraLaunchRequested.connect(self._launch_camera)
        self.sessions.started.connect(self._on_session_started)
        self.sessions.exited.connect(self._on_session_exited)
        self.sessions.failed.connect(self._on_session_failed)
        self.sessions.logLine.connect(self._on_session_log)

    def _on_nav(self, row: int) -> None:
        """切换页面时的懒刷新（分组标题行没有对应页面，直接忽略）。"""
        idx = self._nav_map.get(row)
        if idx is not None and 0 <= idx < self.stack.count():
            self.stack.setCurrentIndex(idx)
            page = self.stack.currentWidget()
            if page is self.pages_capture:
                self.pages_capture.refresh()
            elif page is self.pages_tools:
                self.pages_tools.refresh_cameras_async()

    # ---------------- 内核与环境 ----------------
    def _ensure_persistent_kernel(self, src: Path) -> Path | None:
        """把打包在 _MEI 里的内核复制到用户目录，之后固定从这里启动。

        好处：adb server 从稳定路径启动，退出时不再锁住 PyInstaller 的临时目录；
        顺带避免每次启动都依赖临时解压结果。
        """
        import shutil
        try:
            dst = paths.data_dir() / f"kernel-{C.APP_VERSION}"
            if ((dst / ".ready").exists() and (dst / "adb.exe").exists()
                    and (dst / "scrcpy.exe").exists()):
                self._purge_old_kernels(dst)
                return dst
            tmp = dst.with_name(dst.name + ".part")
            if tmp.exists():
                shutil.rmtree(tmp, ignore_errors=True)
            shutil.copytree(src, tmp)
            (tmp / ".ready").write_text("ok", encoding="utf-8")
            if dst.exists():
                shutil.rmtree(dst, ignore_errors=True)
            tmp.rename(dst)
            log.info("内核已固化到 %s", dst)
            self._purge_old_kernels(dst)
            return dst
        except Exception as exc:
            log.warning("内核固化失败，回退到临时目录：%s", exc)
            return None

    def _purge_old_kernels(self, keep: Path) -> None:
        """清掉旧版本固化的内核目录，避免越积越多（每个约 40MB）。"""
        try:
            for d in paths.data_dir().glob("kernel-*"):
                if d.is_dir() and d != keep and ".part" not in d.name:
                    import shutil
                    shutil.rmtree(d, ignore_errors=True)
        except Exception:
            pass

    def _valid_kernel(self, d: Path) -> bool:
        try:
            return all((Path(d) / f).exists() for f in C.KERNEL_REQUIRED_FILES)
        except OSError:
            return False

    def _resolve_kernel(self) -> Path:
        """定位 scrcpy 内核：全内置版先固化到用户目录，再依次尝试本地候选路径。"""
        cands: list[Path] = []
        bundled = paths.bundle_dir() / "kernel"
        # 全内置版：内核原本在 _MEIxxxx 临时目录里，退出时 adb server 还占着
        # 里面的 adb.exe，PyInstaller 删不掉临时目录 → 每次都弹
        # 「Failed to remove temporary directory」。先把内核固化到用户目录再启动。
        if paths.is_frozen() and bundled.exists():
            stable = self._ensure_persistent_kernel(bundled)
            if stable:
                cands.append(stable)
        cands.append(bundled)
        if self.cfg.kernel_dir:
            cands.append(Path(self.cfg.kernel_dir))
        # 绿色版：exe 与 scrcpy.exe 放在同一个文件夹里
        cands.append(paths.app_dir())
        cands.append(paths.app_dir() / "kernel")
        cands.append(paths.app_dir() / "scrcpy")
        for c in C.KERNEL_CANDIDATES:
            cands.append(Path(c))
        base = paths.app_dir()
        cands += [base / "scrcpy", base.parent / "scrcpy-win64-v5.0.1", base.parent / "scrcpy"]
        try:
            cands += sorted([p for p in base.parent.glob("scrcpy*") if p.is_dir()],
                            key=lambda p: p.name, reverse=True)
        except OSError:
            pass
        for d in cands:
            if self._valid_kernel(d):
                # 内置/临时目录不写进配置：避免把 %TEMP%\_MEIxxxx（含用户名）存下来
                try:
                    bundled = paths.bundle_dir() in Path(d).resolve().parents
                except OSError:
                    bundled = False
                if not bundled:
                    self.cfg.kernel_dir = str(d)
                return Path(d)

        QMessageBox.information(
            None, "首次使用",
            "没有自动找到 scrcpy 内核（scrcpy.exe / scrcpy-server / adb.exe）。\n"
            "请在下一步选择 scrcpy.exe 所在的文件夹。")
        d = QFileDialog.getExistingDirectory(None, "选择 scrcpy 内核目录（含 scrcpy.exe）")
        if d and self._valid_kernel(Path(d)):
            self.cfg.kernel_dir = d
            return Path(d)
        QMessageBox.critical(
            None, "无法启动",
            "未找到可用的 scrcpy 内核。\n\n"
            "请从 https://github.com/Genymobile/scrcpy/releases 下载 "
            "scrcpy-win64-v5.x 压缩包并解压，然后重新打开本工具并选择该目录。")
        raise SystemExit(1)

    def kernel_version(self) -> str:
        """读取 scrcpy 版本号用于界面显示；失败返回「未知」。"""
        exe = self.kernel_dir / "scrcpy.exe"
        try:
            import subprocess
            out = subprocess.run([str(exe), "--version"], capture_output=True, timeout=15,
                                 creationflags=0x08000000)
            first = out.stdout.decode("utf-8", "replace").splitlines()
            return first[0].strip() if first else "未知"
        except Exception:
            return "未知"

    def _start_watcher(self) -> None:
        """启动设备监听（事件流优先，轮询兜底）。"""
        if not self.adb.available:
            self.statusBar().showMessage(f"未找到 adb：{self.adb.adb_path}")
            return
        self.watcher = DeviceWatcher(self.adb, parent=self)
        self.watcher.devicesChanged.connect(self._on_devices)
        self.watcher.error.connect(lambda m: log.warning(m))
        self.watcher.start()

    def _on_devices(self, devices: list) -> None:
        # 过滤 mDNS 自动发现留下的占位项（如 adb-xxx._adb-tls-connect._tcp）
        """设备列表变化时刷新界面与状态栏。"""
        devices = [d for d in devices
                   if d.online or ("_adb-tls-" not in d.serial and "._tcp" not in d.serial)]
        # 同一台手机既走 USB/ip:port 又被 mDNS 自动连上时，只保留正常那条
        models = {d.model for d in devices
                  if "_adb-tls-connect._tcp" not in d.serial and d.model}
        devices = [d for d in devices
                   if not ("_adb-tls-connect._tcp" in d.serial and d.model in models)]
        self._devices = devices
        # 以界面当前勾选为准：用户取消勾选后不会被配置或自动逻辑还原；
        # 首次出现的新设备由 DeviceList 内部按「未见过」规则自动勾选
        keep = self.pages_mirror.checked_serials()
        self.pages_mirror.set_devices(devices, keep)
        self.pages_wireless.set_usb_devices(devices)
        self.pages_wireless.note_connected_wireless(devices)   # 已连无线 IP 补记入历史下拉
        online = sum(1 for d in devices if d.online)
        running = sum(1 for v in self.sessions.running_map().values() if v)
        self.statusBar().showMessage(f"在线设备 {online} 台 · 投屏中 {running} 台")

    def request_refresh(self) -> None:
        """请求刷新设备列表（带防抖，避免频繁触发）。"""
        if self.watcher:
            self.watcher.force_refresh()

    # ---------------- 选项 ----------------
    def mirror_options(self) -> MirrorOptions:
        """从界面控件收集当前的投屏选项。"""
        o = self.pages_mirror.collect_options()
        o = self.pages_settings.apply_to(o)   # 比特率/缓冲/渲染统一由设置页维护
        return self.pages_tools.apply_to(o)

    def current_serial(self) -> str:
        """当前选中的设备序列号（优先勾选列表）。"""
        serials = self.pages_mirror.checked_serials()
        if serials:
            return serials[0]
        for d in self._devices:
            if d.online:
                return d.serial
        return ""

    # ---------------- 启动 ----------------
    def _preflight(self, serials: list[str], o: MirrorOptions) -> tuple[list[str], list[str]]:
        """启动前自检：内核是否完整、adb 是否可用、5037 端口是否被占用。"""
        errors: list[str] = []
        warns: list[str] = []
        if not self._valid_kernel(self.kernel_dir):
            errors.append(f"内核不完整：{self.kernel_dir}")
            return errors, warns
        ver, _ = self.adb.version()
        if not ver:
            errors.append("ADB 无响应。可能有其它程序（应用宝、模拟器）占用了 5037 端口，"
                          "请关闭后重试。")
        try:
            online = {d.serial: d for d in self.adb.devices()}
        except Exception as exc:
            online = {}
            errors.append(f"读取设备失败：{exc}")
        for s in serials:
            dev = online.get(s)
            if not dev:
                errors.append(f"设备 {s} 不在线（可能已断开）")
            elif dev.state != "device":
                errors.append(f"设备 {s} 状态为 {dev.state}：请在手机上点「允许 USB 调试」")
        # 控制权限：Android 12+ / 澎湃 OS 4 需要「USB 调试（安全设置）」
        for s in serials:
            if not self.adb.can_inject_input(s):
                errors.append(
                    f"设备 {s} 没有「模拟输入」权限，投屏能看但不能操作。" +
                    "请到手机：设置 → 更多设置 → 开发者选项 → 打开" +
                    "「USB 调试（安全设置）」（需登录小米账号、插入 SIM 卡），" +
                    "开完重新插拔一次数据线/重连无线调试再试。")
                break
        warns += validate(o)
        if o.new_display:
            for s in serials:
                if self.adb.sdk_level(s) < 31:
                    errors.append(f"设备 {s} 的 Android 版本低于 12，不支持「第二桌面」")
        if o.start_app:
            for s in serials:
                if self.adb.sdk_level(s) < 28:
                    warns.append(f"设备 {s} 的 Android 版本低于 9，可能无法自动打开应用")
        if o.audio and o.camera_mode is False:
            for s in serials:
                if 0 < self.adb.sdk_level(s) < 30:
                    warns.append(f"设备 {s} 低于 Android 11，音频转发会自动失效")
        return errors, warns

    def _launch(self, serials: list, options: MirrorOptions) -> None:
        """启动投屏：收集选项 → 生成参数 → 交给会话管理器批量拉起。"""
        o: MirrorOptions = options
        errors, warns = self._preflight(serials, o)
        if errors:
            QMessageBox.warning(self, "启动前检查未通过", "\n".join(f"• {e}" for e in errors))
            return
        if warns:
            QMessageBox.information(self, "请注意", "\n".join(f"• {w}" for w in warns))

        tasks: list[tuple[str, list[str]]] = []
        for s in serials:
            size = self.adb.wm_size(s)
            record = record_path_for(s, self.records_dir) if o.record_on_start else None
            ctx = RunContext(serial=s, record_path=record, device_size=size,
                             sdk=self.adb.sdk_level(s))
            args = build_args(o, s, ctx)
            if record:
                args = [paths.short_path(a) if a == str(record) else a for a in args]
            log.info("等效命令：%s", explain(self.kernel_dir / "scrcpy.exe", args))
            log_event(log, "AUDIO_MODE", important=True, serial=s,
                      audio_mode=getattr(o, "audio_mode", "?"), sdk=self.adb.sdk_level(s),
                      args=" ".join(x for x in args if "audio" in x) or "none")
            tasks.append((s, args))
            self._last_args[s] = list(args)      # 掉线后据此重连
            self._reconnect_try[s] = 0

        self.pages_mirror.set_running(True)
        n = self.sessions.start_many(tasks, self.kernel_dir, self.shots_dir, o)
        self.toast.show_text(f"正在启动 {n} 个投屏会话…")
        self._save_options(o)

    def _launch_camera(self, options) -> None:
        """以摄像头模式启动一次投屏。"""
        serial = self.current_serial()
        if not serial:
            self.toast.show_text("没有在线设备")
            return
        ctx = RunContext(serial=serial, sdk=self.adb.sdk_level(serial))
        args = build_args(options, serial, ctx)
        tasks = [(serial, args)]
        self.pages_mirror.set_running(True)
        self.sessions.start_many(tasks, self.kernel_dir, self.shots_dir, options)
        self.toast.show_text("正在启动摄像头镜像…")

    def _stop_all(self) -> None:
        if not self.sessions.running_map():
            self.pages_mirror.set_running(False)
            return
        self.sessions.stop_all()
        self.pages_mirror.set_running(False)
        self.toast.show_text("已停止全部投屏")

    def _save_options(self, o: MirrorOptions) -> None:
        keep = dataclasses.replace(o)
        keep.camera_mode = False
        self.cfg.mirror = keep
        self.cfg.last_serials = list(self.pages_mirror.checked_serials())
        self.save_config()

    def save_config(self) -> None:
        """把当前配置写入 ini；失败只记日志不打断使用。"""
        try:
            self.store.save(self.cfg)
        except Exception as exc:
            log.warning("保存配置失败：%s", exc)

    # ---------------- 消息推送 ----------------
    def notify_phone_message(self, app: str, title: str, text: str) -> bool:
        """手机新消息：右下角弹通知卡片（卡片只显示摘要，点开看完整内容）。

        自绘卡片创建失败时才退回系统托盘气泡 / 窗口提示条。
        """
        app = (app or "消息").strip()[:12]
        full_title = (title or "").strip().replace("\r", "")
        full_text = (text or "").strip().replace("\r", "")
        if len(full_text) > 4000:                # 防极端长文吃内存
            full_text = full_text[:4000] + "…"
        disp_title = full_title if len(full_title) <= 40 else full_title[:40] + "…"
        disp_text = full_text if len(full_text) <= 160 else full_text[:160] + "…"
        try:
            card = NoticeCard(app, disp_title or "新消息", disp_text or "（新消息）")
            card.full_app = app
            card.full_title = full_title or "新消息"
            card.full_text = full_text or "（新消息）"
            card.received_at = time.strftime("%Y-%m-%d %H:%M:%S")
            card.clicked.connect(lambda c=card: self._on_notice_clicked(c))
            card.dismissed.connect(lambda c=card: self._on_notice_closed(c))
            self._notice_cards.append(card)
            while len(self._notice_cards) > 4:
                old = self._notice_cards[0]
                self._notice_cards.pop(0)
                old.close_now()
            self._layout_notices()
            card.popup()
            log_event(log, "NOTIFY_SHOW", app=app, cards=len(self._notice_cards))
            return True
        except Exception as exc:
            log.warning("自绘通知失败：%s", exc)
        try:
            if self.tray.notify(f"{app} · {disp_title or '新消息'}", disp_text or "（新消息）", 7000):
                return True
        except Exception as exc:
            log.warning("系统通知失败：%s", exc)
        self.toast.show_text(
            f"{app} · {disp_title or '新消息'}：{disp_text or '（新消息）'}", 4000)
        return False

    def _layout_notices(self) -> None:
        """把通知卡片沿屏幕右下角从下往上排列。"""
        screen = QGuiApplication.primaryScreen()
        if screen is None:
            return
        geo = screen.availableGeometry()
        y = geo.bottom() - 4
        for card in reversed(self._notice_cards):
            card.adjustSize()
            h = card.height()
            card.move(geo.right() - card.width() - 4, y - h)
            y -= h - 6        # 相邻卡片底/顶阴影略微重叠，看上去间距更均匀

    def _on_notice_clicked(self, card: NoticeCard | None = None) -> None:
        """点通知卡片：打开「消息详情」窗口，查看完整标题与正文。"""
        if card is None:
            self._show_from_tray()
            return
        app = getattr(card, "full_app", "消息")
        title = getattr(card, "full_title", card.lbl_title.text())
        text = getattr(card, "full_text", card.lbl_text.text())
        stamp = getattr(card, "received_at", "")
        try:
            dlg = NoticeDetailDialog(app, title, text, stamp)
            dlg.destroyed.connect(lambda _o=None, d=dlg: self._drop_notice_detail(d))
            self._notice_details.append(dlg)
            dlg.show()
            dlg.raise_()
            dlg.activateWindow()
            log_event(log, "NOTIFY_DETAIL", app=app, text_len=len(text))
        except Exception as exc:
            log.warning("打开消息详情失败：%s", exc)
            self._show_from_tray()

    def _drop_notice_detail(self, dlg: NoticeDetailDialog) -> None:
        """详情窗口关闭后从列表移除引用。"""
        try:
            self._notice_details.remove(dlg)
        except ValueError:
            pass

    def _on_notice_closed(self, card: NoticeCard) -> None:
        """卡片消失后把它移出列表并重排其余卡片。"""
        try:
            self._notice_cards.remove(card)
        except ValueError:
            pass
        self._layout_notices()

    # ---------------- 会话回调 ----------------
    def _on_session_started(self, serial: str, pid: int) -> None:
        self.pages_mirror.set_running(True)
        # 投屏窗口要 1~3 秒才创建，先开定时器，等窗口出现后立刻关掉它的输入法
        if self.cfg.mirror.disable_ime and not self._ime_timer.isActive():
            self._ime_timer.start()
            self._sync_ime()
        self.statusBar().showMessage(f"[{serial}] 已启动 (pid={pid})")
        if self.mirror_options().float_toolbar:
            self._ensure_float_bar(serial, pid)

    def _ensure_float_bar(self, serial: str, pid: int = 0) -> None:
        """为指定设备准备浮动工具条（没有就新建）。"""
        if serial in self.float_bars:
            return
        bar = FloatToolbar(serial, self.adb, pid)
        bar.closeRequested.connect(lambda s: self.sessions.stop(s))
        bar.screenshotRequested.connect(self._shot_for)
        self.float_bars[serial] = bar
        bar.start()

    def _shot_for(self, serial: str) -> None:
        """为指定设备截一张图，并刷新素材页。"""
        import threading
        from ..core import capture as cap

        def job() -> None:
            """后台线程体：在工作线程里做耗时操作，结果通过信号回主线程。"""
            try:
                p = cap.take_screenshot(self.adb, serial, self.shots_dir)
                self.notify.emit(f"已截图：{p.name}")
                self.pages_capture.capsUpdated.emit()
            except Exception as exc:
                self.notify.emit(f"截图失败：{exc}")

        threading.Thread(target=job, daemon=True).start()

    def _sync_ime(self) -> None:
        """只在「聚焦投屏窗口」时锁英文；切到别的窗口就恢复原输入法。

        为什么要轮询：scrcpy 窗口由子进程异步创建，启动瞬间还拿不到句柄；
        而用户的焦点随时会切走切回，所以每 400ms 对一次前台窗口。
        """
        running = [s for s, on in self.sessions.running_map().items() if on]
        if not running:
            self._ime_timer.stop()
            self._ime_locked.clear()
            self.ime.restore_all()
            return
        if not self.cfg.mirror.disable_ime:
            # 投屏中途取消勾选：立刻把输入法还回去
            self._ime_locked.clear()
            self.ime.restore_all()
            return

        self.ime.prune()
        fg = foreground_window()
        target = 0
        for serial in running:
            hwnd = find_window_by_title(window_title(serial))
            if hwnd and belongs_to(fg, hwnd):
                target = hwnd
                break

        if target:
            # 只在第一次真正锁上时记一条，避免每 400ms 刷屏
            if target not in self._ime_locked and self.ime.disable(target):
                self._ime_locked.add(target)
                log_event(log, "IME_LOCK", hwnd=target, reason="mirror_focused")
        elif self._ime_locked:
            # 焦点已经离开投屏窗口：把输入法还回去（布局先留着，会话结束再卸载）
            self.ime.restore_all(release_layout=False)
            # 校验一下：系统偶尔会忽略切换请求，没恢复成功就留到下一轮重试
            still = [h for h in self._ime_locked
                     if is_english(current_layout(h))]
            if still:
                self._ime_locked = set(still)
                log_event(log, "IME_UNLOCK_RETRY", reason="still_english", windows=len(still))
            else:
                self._ime_locked.clear()
                log_event(log, "IME_UNLOCK", reason="focus_left_mirror")

    def _on_session_exited(self, serial: str, code: int, reason: str) -> None:
        """单个会话退出后的界面收尾：状态、浮窗、输入法恢复与提示。"""
        bar = self.float_bars.pop(serial, None)
        if bar:
            bar.stop()
        running = any(v for v in self.sessions.running_map().values())
        self.pages_mirror.set_running(running)
        # 无线投屏常见：手机先掉线、1 秒后又回来，但 scrcpy 连接已断 → 自动用原参数重连
        if reason == "crashed" and self.cfg.auto_reconnect:
            args = self._last_args.get(serial)
            tried = self._reconnect_try.get(serial, 0)
            if args and tried < 3:
                self._reconnect_try[serial] = tried + 1
                log_event(log, "RECONNECT_SCHEDULED", important=True,
                          serial=serial, attempt=tried + 1)
                self.toast.show_text(f"[{serial}] 连接断开，2 秒后自动重连（第 {tried + 1} 次）")
                QTimer.singleShot(2000, lambda s=serial, a=list(args): self._reconnect_now(s, a))
                return
        if reason == "crashed" and code != 0:
            self.toast.show_text(f"[{serial}] 异常退出（代码 {code}），详见日志")
        else:
            self.toast.show_text(f"[{serial}] 已关闭")
        if not running:
            self.statusBar().showMessage("就绪")
            self._ime_timer.stop()
            self._ime_locked.clear()
            self.ime.restore_all()

    def _reconnect_now(self, serial: str, args: list[str]) -> None:
        """用上次的参数重连一台掉线的设备。"""
        if not self.sessions.running_map().get(serial):
            self.pages_mirror.set_running(True)
            self.sessions.start_many([(serial, args)], self.kernel_dir,
                                     self.shots_dir, self.mirror_options())
            log_event(log, "RECONNECT_START", important=True, serial=serial)

    def _on_session_failed(self, serial: str, message: str) -> None:
        self.toast.show_text(f"[{serial}] {message}")
        log.error("[%s] %s", serial, message)
        self.pages_mirror.set_running(any(v for v in self.sessions.running_map().values()))

    def _on_session_log(self, serial: str, line: str) -> None:
        low = line.lower()
        if ("error" in low or "exception" in low) and len(line) < 300:
            log.warning("[%s] %s", serial, line)

    # ---------------- 关闭 / 托盘 ----------------
    def _show_from_tray(self) -> None:
        """从托盘恢复窗口：还原、置前、抢焦点（缺一不可，否则可能只闪一下）。"""
        self.showNormal()
        self.raise_()
        self.activateWindow()

    def quit_app(self) -> None:
        """真正退出。只有这里和系统关机才会结束进程。"""
        self._allow_close = True
        self.close()
        QApplication.quit()

    def _hide_to_tray(self) -> bool:
        """把窗口收进托盘。返回 False 表示托盘不可用，调用方应改为正常退出。"""
        if not self.tray.ensure():
            return False
        try:
            # 隐藏前存一次窗口位置，下次从托盘恢复时回到原处
            self.cfg.window_geometry = bytes(self.saveGeometry().toBase64()).decode("ascii")
            self.store.save(self.cfg)
        except Exception as exc:
            log.warning("隐藏前保存失败：%s", exc)
        self.hide()
        self.tray.tip_once(
            "仍在后台运行",
            "已最小化到托盘：双击图标恢复窗口；要退出请右键托盘图标选「退出」。")
        return True

    def closeEvent(self, event) -> None:  # noqa: N802
        """点 X 的两种行为，由配置 minimize_to_tray 决定：

        - 开（默认）：收进托盘，投屏/录屏继续跑；要退出走托盘菜单
        - 关：走下面正常的收尾流程（有会话在跑会先确认）
        托盘不可用时自动退化为「直接退出」，避免窗口没了却关不掉。
        """
        if not self._allow_close and self.cfg.minimize_to_tray:
            if self._hide_to_tray():
                event.ignore()
                return
        if self.sessions.running_map():
            ok = QMessageBox.question(self, "确认退出", "还有投屏会话在运行，关闭后将全部断开。是否继续？")
            if ok != QMessageBox.Yes:
                event.ignore()
                return
        try:
            self.cfg.window_geometry = bytes(self.saveGeometry().toBase64()).decode("ascii")
            self.cfg.mirror = dataclasses.replace(self.mirror_options())
            self.cfg.last_serials = list(self.pages_mirror.checked_serials())
            self.store.save(self.cfg)
        except Exception as exc:
            log.warning("退出保存失败：%s", exc)
        for bar in list(self.float_bars.values()):
            bar.stop()
        self.pages_capture.stop_recording()
        self.pages_tools.shutdown_push()
        for card in list(self._notice_cards):
            try:
                card.close_now()
            except Exception:
                pass
        self._notice_cards.clear()
        for dlg in list(self._notice_details):
            try:
                dlg.close()
            except Exception:
                pass
        self._notice_details.clear()
        serials = list(self.sessions.sessions.keys())
        self.sessions.stop_all()
        if self.watcher:
            self.watcher.stop()
            self.watcher.wait(2000)
        self._ime_timer.stop()
        self.ime.restore_all()
        for s in serials:
            try:
                self.adb.cleanup_server(s)
            except Exception:
                pass
        self.tray.hide()
        # 兜底：如果内核仍在临时解压目录里（固化失败），退出前杀掉 adb server，
        # 否则那个进程会锁住 _MEI 里的 adb.exe，PyInstaller 删不掉临时目录。
        if "_MEI" in str(self.kernel_dir):
            try:
                self.adb.kill_server()
            except Exception:
                pass
        super().closeEvent(event)
        # 因为 app.py 里关掉了「最后一个窗口关闭即退出」（托盘模式需要），
        # 所以这里必须显式结束事件循环，否则关掉窗口后进程会变成幽灵进程。
        QTimer.singleShot(0, QApplication.quit)
