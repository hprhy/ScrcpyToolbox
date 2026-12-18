"""配置模型与持久化（INI，原子写）。"""
from __future__ import annotations

import configparser
import os
from dataclasses import dataclass, field
from pathlib import Path

from . import constants as C
from .paths import data_dir


@dataclass
class Shortcut:
    """自定义命令按钮。kind: shell=adb shell 命令；app=包名启动。"""

    name: str = ""
    value: str = ""
    kind: str = "shell"

    @property
    def preview(self) -> str:
        """生成一段人类可读的配置摘要，供日志与诊断信息使用。"""
        return f"adb shell {self.value}" if self.kind == "shell" else f"启动 {self.value}"


@dataclass
class MirrorOptions:
    # 分辨率
    resolution: str = C.RES_NATIVE          # native / adaptive / 1920 / 1440 / 1280
    strict_vertical: bool = True            # 按原设备比例约束「纵向」分辨率
    # 图像
    bitrate_mbps: str = str(C.DEFAULT_BITRATE_MBPS)
    video_buffer_ms: int = C.DEFAULT_VIDEO_BUFFER_MS
    # 附加设置（复刻截图 10 项）
    always_on_top: bool = False
    float_toolbar: bool = False
    record_on_start: bool = False
    show_touches: bool = False
    turn_screen_off: bool = False
    new_display: bool = False
    new_display_size: str = "1920x1080"
    no_vd_decorations: bool = True
    rotate: bool = False
    orientation: str = "0"
    fullscreen: bool = False
    render_opengl: bool = True
    lock_on_close: bool = False
    # 增强
    stay_awake: bool = False
    audio: bool = True
    # 声音模式：playback=电脑播+手机也响；output=电脑播+手机静音（兼容性最好）；off=电脑静音
    audio_mode: str = "playback"
    audio_pc: bool = True      # 兼容旧字段：等价于 audio_mode != "off"
    # 手机麦克风的声音送到电脑（--audio-source=mic），用于录手机周围的声音
    mic_to_pc: bool = False
    uhid: bool = False
    # 键盘模式："" = scrcpy 默认；disabled = 交出键盘让手机输入法接管（打中文用）
    keyboard_mode: str = ""
    # 投屏时关掉投屏窗口的输入法：让按键直达手机，只出英文（默认开）
    disable_ime: bool = True
    otg: bool = False
    camera_mode: bool = False
    camera_facing: str = "back"
    camera_size: str = ""
    camera_id: str = ""          # 具体摄像头 id（后置广角/主摄/长焦/前置 解析结果）
    camera_zoom: str = ""        # 摄像头变焦倍率，如 3.2（留空不设置）
    start_app: str = ""

    def clamped_bitrate(self) -> str:
        """返回可直接拼进命令行的码率，如 50M。"""
        raw = str(self.bitrate_mbps).strip()
        if not raw:
            return ""
        if raw[-1] in "MmKk":
            return raw.upper()
        try:
            v = int(float(raw))
        except ValueError:
            return ""
        if v <= 0:
            return ""
        return f"{v}M"


@dataclass
class AppConfig:
    kernel_dir: str = ""
    adb_path: str = ""
    mirror: MirrorOptions = field(default_factory=MirrorOptions)
    last_serials: list[str] = field(default_factory=list)
    shortcuts: list[Shortcut] = field(default_factory=list)
    last_wireless_ip: str = ""
    # 「记住手机 IP」开启时保存连过的 IP 历史（最近在前，最多 MAX_REMEMBERED_IPS 个）
    wireless_ips: list[str] = field(default_factory=list)
    # 可选：发布/版本检查用的共享目录（留空 = 不检查更新、不联网发版）
    share_dir: str = ""
    window_geometry: str = ""
    # 隐私/安全（默认最保守：不记 IP、日志脱敏）
    remember_ip: bool = False
    redact_logs: bool = True
    # 窗口行为：点 X 时收进托盘（True，默认）还是直接退出（False）
    minimize_to_tray: bool = True
    # 无线投屏掉线后自动重连（无线调试 + 手机省电容易断，默认开）
    auto_reconnect: bool = True
    # 启动时检查共享目录里的新版本（只提示，不自动替换）
    check_update: bool = True
    # 微信 / QQ 消息推送到电脑（手机通知 → 系统通知气泡，默认开）
    notify_push: bool = True


# 记住手机 IP 时最多保存多少个历史地址（最近用的在最前）
MAX_REMEMBERED_IPS = 20

# 投屏选项里有 20 多个布尔开关。这里集中登记字段名，
# 解析与写回都用循环处理，避免手写 20 多行重复代码、也避免漏掉某个键。
_MIRROR_BOOL_FIELDS = (
    "strict_vertical", "always_on_top", "float_toolbar", "record_on_start",
    "show_touches", "turn_screen_off", "new_display", "no_vd_decorations",
    "rotate", "fullscreen", "render_opengl", "lock_on_close",
    "stay_awake", "audio", "uhid", "otg", "camera_mode", "disable_ime",
    "audio_pc", "mic_to_pc",
)


class ConfigStore:
    def __init__(self, path: Path | None = None) -> None:
        self.path = Path(path) if path else data_dir() / "config.ini"

    # ---------- load ----------
    def load(self) -> AppConfig:
        """读取 ini 配置；文件缺失或内容损坏时整份回退到默认值。"""
        cfg = AppConfig()
        if not self.path.exists():
            return cfg
        cp = configparser.ConfigParser()
        try:
            cp.read(self.path, encoding="utf-8")
        except Exception:
            return cfg

        g = cp["general"] if cp.has_section("general") else {}
        cfg.kernel_dir = g.get("kernel_dir", "").strip()
        # 全内置版会把内核解压到 %TEMP%\_MEIxxxx（含用户名），这类临时路径不落地
        if "_MEI" in cfg.kernel_dir or "_mei" in cfg.kernel_dir.lower():
            cfg.kernel_dir = ""
        cfg.adb_path = g.get("adb_path", "").strip()
        cfg.window_geometry = g.get("window_geometry", "").strip()
        cfg.remember_ip = g.get("remember_ip", "0").strip() in ("1", "true", "True", "yes")
        cfg.redact_logs = g.get("redact_logs", "1").strip() in ("1", "true", "True", "yes")
        cfg.minimize_to_tray = g.get("minimize_to_tray", "1").strip() in ("1", "true", "True", "yes")
        cfg.auto_reconnect = g.get("auto_reconnect", "1").strip() in ("1", "true", "True", "yes")
        cfg.check_update = g.get("check_update", "1").strip() in ("1", "true", "True", "yes")
        cfg.notify_push = g.get("notify_push", "1").strip() in ("1", "true", "True", "yes")
        # 未开启「记住 IP」时，即使旧配置里存过也一律不加载，并在下次保存时抹掉
        cfg.last_wireless_ip = ""
        cfg.wireless_ips = []
        if cfg.remember_ip:
            hist: list[str] = []
            for raw in g.get("wireless_ips", "").split(","):
                ip = raw.strip()
                if ip and ip not in hist:
                    hist.append(ip)
            # 兼容老配置：只有单个 last_wireless_ip，迁移进历史列表
            last = g.get("last_wireless_ip", "").strip()
            if last and last not in hist:
                hist.insert(0, last)
            cfg.wireless_ips = hist[:MAX_REMEMBERED_IPS]
            cfg.last_wireless_ip = cfg.wireless_ips[0] if cfg.wireless_ips else ""
        cfg.share_dir = g.get("share_dir", "").strip()

        m = cp["mirror"] if cp.has_section("mirror") else {}
        mo = cfg.mirror
        mo.resolution = m.get("resolution", mo.resolution)
        mo.bitrate_mbps = m.get("bitrate_mbps", mo.bitrate_mbps)
        mo.new_display_size = m.get("new_display_size", mo.new_display_size)
        mo.orientation = m.get("orientation", mo.orientation)
        mo.camera_facing = m.get("camera_facing", mo.camera_facing)
        mo.camera_size = m.get("camera_size", mo.camera_size)
        mo.camera_id = m.get("camera_id", mo.camera_id)
        mo.camera_zoom = m.get("camera_zoom", mo.camera_zoom)
        mo.start_app = m.get("start_app", mo.start_app)
        mo.keyboard_mode = m.get("keyboard_mode", mo.keyboard_mode)
        raw_mode = str(m.get("audio_mode", "") or "").strip().lower()
        if raw_mode in ("playback", "output", "off"):
            mo.audio_mode = raw_mode
        elif raw_mode in ("1", "true", "yes"):
            mo.audio_mode = "playback"
        elif raw_mode in ("0", "false", "no"):
            mo.audio_mode = "off"
        mo.audio_pc = mo.audio_mode != "off"
        # 兼容老配置：以前「工具页 UHID 键鼠」是独立勾选，现在并入键盘模式
        if mo.uhid and not mo.keyboard_mode:
            mo.keyboard_mode = "uhid"
        try:
            mo.video_buffer_ms = int(m.get("video_buffer_ms", mo.video_buffer_ms))
        except ValueError:
            mo.video_buffer_ms = C.DEFAULT_VIDEO_BUFFER_MS
        for name in _MIRROR_BOOL_FIELDS:
            if name in m:
                mo.__dict__[name] = cp.getboolean("mirror", name, fallback=mo.__dict__[name])

        d = cp["devices"] if cp.has_section("devices") else {}
        # 只恢复 USB 设备序列号；无线序列号形如 ip:port，属于个人信息，一律不落地
        cfg.last_serials = [s for s in d.get("serials", "").split(",")
                            if s.strip() and ":" not in s]

        if cp.has_section("shortcuts"):
            for name, value in cp.items("shortcuts"):
                if not name or not value.strip():
                    continue
                if "|" in value:
                    kind, cmd = value.split("|", 1)
                else:
                    kind, cmd = "shell", value
                cfg.shortcuts.append(Shortcut(name=name, value=cmd.strip(), kind=kind.strip()))
        return cfg

    # ---------- save ----------
    def save(self, cfg: AppConfig) -> None:
        """原子写入配置（先写 .tmp 再替换），避免中途失败留下半个文件。"""
        cp = configparser.ConfigParser(interpolation=None)
        cp.optionxform = str  # 保留中文键大小写
        saved_ips = list(cfg.wireless_ips) if cfg.remember_ip else []
        cp["general"] = {
            "kernel_dir": cfg.kernel_dir,
            "adb_path": cfg.adb_path,
            "last_wireless_ip": saved_ips[0] if saved_ips else "",
            "wireless_ips": ",".join(saved_ips),
            "window_geometry": cfg.window_geometry,
            "remember_ip": "1" if cfg.remember_ip else "0",
            "redact_logs": "1" if cfg.redact_logs else "0",
            "minimize_to_tray": "1" if cfg.minimize_to_tray else "0",
            "auto_reconnect": "1" if cfg.auto_reconnect else "0",
            "check_update": "1" if cfg.check_update else "0",
            "notify_push": "1" if cfg.notify_push else "0",
            "share_dir": cfg.share_dir,
        }
        mo = cfg.mirror
        sec = {
            "resolution": mo.resolution,
            "bitrate_mbps": mo.bitrate_mbps,
            "video_buffer_ms": str(mo.video_buffer_ms),
            "new_display_size": mo.new_display_size,
            "orientation": mo.orientation,
            "camera_facing": mo.camera_facing,
            "camera_size": mo.camera_size,
            "camera_id": mo.camera_id,
            "camera_zoom": mo.camera_zoom,
            "start_app": mo.start_app,
            "keyboard_mode": mo.keyboard_mode,
            "audio_mode": mo.audio_mode,
        }
        for name in _MIRROR_BOOL_FIELDS:
            sec[name] = "1" if getattr(mo, name) else "0"
        cp["mirror"] = sec
        cp["devices"] = {"serials": ",".join(s for s in cfg.last_serials if ":" not in s)}
        cp["shortcuts"] = {s.name: f"{s.kind}|{s.value}" for s in cfg.shortcuts if s.name and s.value}
        cp["meta"] = {"version": C.APP_VERSION}

        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".ini.tmp")
        with open(tmp, "w", encoding="utf-8") as f:
            cp.write(f)
        os.replace(tmp, self.path)

    # ---------- 旧工具配置导入 ----------
    @staticmethod
    def import_legacy(src: Path) -> list[Shortcut]:
        """从旧版 sconfig.ini 的 [Apps] 段导入自定义命令。"""
        out: list[Shortcut] = []
        if not src.exists():
            return out
        cp = configparser.ConfigParser(interpolation=None)
        cp.optionxform = str
        try:
            cp.read(src, encoding="gbk")
            if not cp.has_section("Apps"):
                cp.read(src, encoding="utf-8")
        except Exception:
            try:
                cp.read(src, encoding="utf-8")
            except Exception:
                return out
        sec = cp["Apps"] if cp.has_section("Apps") else {}
        for i in range(1, 20):
            name = sec.get(f"app{i}name", "").strip()
            act = sec.get(f"app{i}act", "").strip()
            if not name or not act or "未定义" in name:
                continue
            if act.startswith("shell "):
                act = act[6:]
            out.append(Shortcut(name=name, value=act, kind="shell"))
        return out
