"""路径解析：冻结(exe) 与源码两种模式统一入口。"""
from __future__ import annotations

import ctypes
import os
import sys
from pathlib import Path

APP_NAME = "ScrcpyToolbox"
APP_TITLE = "Scrcpy 投屏工具箱"


def is_frozen() -> bool:
    """当前是否运行在 PyInstaller 打包后的 exe 里。"""
    return bool(getattr(sys, "frozen", False))


def app_dir() -> Path:
    """程序所在目录（冻结：exe 所在目录；源码：工程根目录）。"""
    if is_frozen():
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parents[2]


def bundle_dir() -> Path:
    """资源根目录（PyInstaller onefile 解压目录 / 源码包目录）。"""
    if is_frozen():
        return Path(getattr(sys, "_MEIPASS", Path(sys.executable).resolve().parent))
    return Path(__file__).resolve().parent


def resource(*parts: str) -> Path:
    """定位随包资源：assets/<parts>；源码模式下兼容直接放包内。"""
    pkg = Path(__file__).resolve().parent
    for base in (bundle_dir() / "assets", pkg / "assets", pkg / "ui" / "theme"):
        p = base.joinpath(*parts)
        if p.exists():
            return p
    return bundle_dir() / "assets" / Path(*parts)


def _portable_marker() -> bool:
    try:
        return (app_dir() / "scrcpy.ini").exists()
    except OSError:
        return False


def _writable(d: Path) -> bool:
    """目录是否真的可写（用写探针判断，避免权限不足时误判）。"""
    try:
        d.mkdir(parents=True, exist_ok=True)
        probe = d / ".write_probe"
        probe.write_text("1", encoding="utf-8")
        probe.unlink()
        return True
    except Exception:
        return False


def data_dir() -> Path:
    """运行数据目录：便携模式 → 程序目录\\data；否则 %LOCALAPPDATA%\\ScrcpyToolbox。"""
    if _portable_marker():
        d = app_dir() / "data"
        if _writable(d):
            return d
    base = os.environ.get("LOCALAPPDATA") or str(Path.home() / "AppData" / "Local")
    d = Path(base) / APP_NAME
    if _writable(d):
        return d
    d = Path(os.environ.get("TEMP", str(Path.home()))) / APP_NAME
    d.mkdir(parents=True, exist_ok=True)
    return d


def logs_dir() -> Path:
    """日志目录。"""
    return data_dir() / "logs"


def shots_dir() -> Path:
    """截图目录。"""
    return data_dir() / "Screenshots"


def records_dir() -> Path:
    """录像目录。"""
    return data_dir() / "Records"


def cache_dir() -> Path:
    """缓存目录（可安全删除）。"""
    return data_dir() / "cache"


def ensure_dirs() -> None:
    """创建所有必需目录（幂等，重复调用无副作用）。"""
    for d in (data_dir(), logs_dir(), shots_dir(), records_dir(), cache_dir()):
        d.mkdir(parents=True, exist_ok=True)


def short_path(p: Path | str) -> str:
    """转 8.3 短路径，规避中文/空格/特殊字符传给 scrcpy 与 ffmpeg 的编码问题。"""
    s = str(p)
    try:
        buf = ctypes.create_unicode_buffer(600)
        n = ctypes.windll.kernel32.GetShortPathNameW(str(p), buf, 600)
        if 0 < n < 600 and buf.value:
            return buf.value
    except Exception:
        pass
    return s
