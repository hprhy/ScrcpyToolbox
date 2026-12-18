"""scrcpy 命令行拼装（纯函数，便于单测）。"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from ..config import MirrorOptions
from .. import constants as C
from .naming import safe_serial


@dataclass
class RunContext:
    serial: str
    record_path: Path | None = None
    device_size: tuple[int, int] = (0, 0)
    sdk: int = 0


def window_title(serial: str) -> str:
    """投屏窗口标题：无线设备用哈希，避免任务栏/共享屏幕时暴露内网 IP。"""
    return f"SCB|{safe_serial(serial)}"


def max_size_for(o: MirrorOptions, device_size: tuple[int, int]) -> str:
    """把「档位分辨率」换算成 scrcpy 的 -m 值。

    -m 限制的是「长边」。截图里默认语义是「按原设备比例约束纵向分辨率」，
    即让短边等于所选值（如 1920 档 → 竖屏手机短边=1080 时结果仍是长边 1920）。
    """
    if o.resolution not in C.RES_PRESETS:
        return ""
    try:
        target = int(o.resolution)
    except ValueError:
        return ""
    w, h = device_size
    if o.strict_vertical and w > 0 and h > 0:
        short, long_ = min(w, h), max(w, h)
        return str(int(round(target * long_ / short)))
    return str(target)


def record_path_for(serial: str, base_dir: Path, tag: str = "") -> Path:
    """生成录像文件路径：直接放素材目录（截图/录像同一文件夹），文件名带设备标签。"""
    safe = safe_serial(serial)
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    suffix = f"_{tag}" if tag else ""
    d = Path(base_dir)
    d.mkdir(parents=True, exist_ok=True)
    dest = d / f"{stamp}_{safe}{suffix}.mp4"
    n = 1
    while dest.exists():
        dest = d / f"{stamp}_{safe}{suffix}_{n}.mp4"
        n += 1
    return dest


def validate(o: MirrorOptions) -> list[str]:
    """启动前的选项互斥/依赖检查，返回中文告警（空列表表示通过）。"""
    msgs: list[str] = []
    raw = str(o.bitrate_mbps).strip()
    if raw:
        try:
            v = float(raw.rstrip("MmKk"))
            if v <= 0 or v > 300:
                msgs.append("比特率需在 1~300 Mbps 之间。")
        except ValueError:
            msgs.append("比特率必须是数字，例如 50 或 50M。")
    if o.video_buffer_ms < 0 or o.video_buffer_ms > 2000:
        msgs.append("延迟需在 0~2000 ms 之间。")
    if o.camera_mode:
        if o.turn_screen_off:
            msgs.append("摄像头模式下无法「黑屏启动」，已自动忽略。")
        if o.show_touches:
            msgs.append("摄像头模式下无法「显示触摸屏」，已自动忽略。")
        if o.new_display:
            msgs.append("摄像头模式与「第二桌面」互斥，已自动忽略第二桌面。")
        if o.fullscreen:
            msgs.append("摄像头模式建议关闭「全屏启动」。")
    if o.otg:
        if o.record_on_start:
            msgs.append("OTG 模式不支持录屏，已自动忽略录屏。")
        if o.audio:
            msgs.append("OTG 模式没有音频转发，请知悉。")
    if o.new_display:
        try:
            w, h = o.new_display_size.lower().split("x")
            if int(w) < 320 or int(h) < 320:
                msgs.append("第二桌面分辨率过小，建议不小于 800x600。")
        except Exception:
            msgs.append("第二桌面尺寸格式应为 宽x高，例如 1920x1080。")
    return msgs


def build_args(o: MirrorOptions, serial: str, ctx: RunContext) -> list[str]:
    """把界面选项翻译成 scrcpy 命令行参数（全程序唯一的参数出口）。"""
    # 顺序无关（scrcpy 不要求参数顺序），这里按「视频源 → 画面 → 窗口 → 录制 → 输入」分组，
    # 方便对照界面排查；窗口标题用哈希后的序列号，避免暴露内网 IP。
    a: list[str] = ["-s", serial, "--window-title", window_title(serial)]

    # --- 视频源：摄像头模式不能带音频（scrcpy 限制） ---
    if o.camera_mode:
        a += ["--video-source=camera"]
        if o.camera_id:
            a += [f"--camera-id={o.camera_id}"]
        else:
            a += [f"--camera-facing={o.camera_facing}"]
        if o.camera_size:
            a += [f"--camera-size={o.camera_size}"]
        if o.camera_zoom.strip():
            a += [f"--camera-zoom={o.camera_zoom.strip()}"]
        a += ["--no-audio"]
    else:
        # --- 画面：自适应模式下不解锁宽高比，由 scrcpy 自己按窗口缩放 ---
        ms = max_size_for(o, ctx.device_size)
        if ms:
            a += ["-m", ms]
        elif o.resolution == C.RES_ADAPTIVE:
            a += ["--no-window-aspect-ratio-lock"]
        if o.new_display:
            size = o.new_display_size.strip()
            a += [f"--new-display={size}" if size else "--new-display"]
            if o.no_vd_decorations:
                a += ["--no-vd-system-decorations"]
        if o.show_touches:
            a += ["-t"]
        if o.turn_screen_off:
            a += ["-S"]
        if o.rotate and o.orientation and o.orientation != "0":
            a += [f"--capture-orientation={o.orientation}"]

    # --- 码率与缓冲：0 表示用 scrcpy 默认值，不传参 ---
    bitrate = o.clamped_bitrate()
    if bitrate:
        a += ["-b", bitrate]
    if o.video_buffer_ms > 0:
        a += ["--video-buffer", str(o.video_buffer_ms)]
    # --- 窗口行为 ---
    if o.always_on_top:
        a += ["--always-on-top"]
    if o.fullscreen and not o.camera_mode:
        a += ["-f"]
    if o.stay_awake:
        a += ["-w"]
    if o.render_opengl:
        a += ["--render-driver=opengl"]
    # 键盘输入：disabled 会把物理键盘交还给手机（手机输入法才能弹出来打中文）；
    # 选了具体模式就以它为准，否则沿用旧的 UHID 勾选项。
    if o.keyboard_mode:
        a += [f"--keyboard={o.keyboard_mode}"]
        if o.keyboard_mode == "uhid":
            a += ["--mouse=uhid"]
    elif o.uhid:
        a += ["--keyboard=uhid", "--mouse=uhid"]
    if o.otg:
        a += ["--otg"]
    if not o.camera_mode:
        # 兼容旧配置：没有 audio_mode 时，按老的 audio_pc 布尔值换算
        mode = getattr(o, "audio_mode", "") or ("playback" if getattr(o, "audio_pc", True) else "off")
        if mode == "playback":
            # 电脑播放，同时让手机自己继续出声（Android 13+ 才支持 duplicate）
            a += ["--audio-source=playback"]
            if ctx.sdk >= 33:
                a += ["--audio-dup"]
        elif mode == "output":
            # 抓整机输出：兼容性最好，但系统会把音频路由到电脑，手机会静音
            a += ["--audio-source=output"]
        else:
            # 电脑静音，声音只留在手机上
            a += ["--no-audio"]
    if o.start_app and not o.camera_mode:
        a += [f"--start-app={o.start_app}"]
    if ctx.record_path and not o.otg:
        a += ["-r", str(ctx.record_path), "--record-format=mp4"]
    return a


def explain(exe: Path | str, args: list[str]) -> str:
    """拼出「等效命令」文本，便于排错与复现。"""
    parts: list[str] = [f'"{exe}"']
    for a in args:
        parts.append(f'"{a}"' if (" " in a or "\\" in a or "中" in a) else a)
    return " ".join(parts)
