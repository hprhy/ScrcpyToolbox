"""截图与素材管理。"""
from __future__ import annotations

from datetime import datetime
from pathlib import Path

from .adb import AdbClient
from .naming import safe_serial


def take_screenshot(adb: AdbClient, serial: str, base_dir: Path) -> Path:
    """截一张图并按「日期_时间_设备」命名保存到素材目录。"""
    d = Path(base_dir) / safe_serial(serial)
    d.mkdir(parents=True, exist_ok=True)
    dest = d / f"Screenshot_{datetime.now():%Y%m%d_%H%M%S}.png"
    return adb.screencap(serial, dest)


def human_size(n: int) -> str:
    """字节数转成人类可读的大小文本。"""
    for unit in ("B", "KB", "MB", "GB"):
        if n < 1024 or unit == "GB":
            return f"{n:.0f} {unit}" if unit == "B" else f"{n:.1f} {unit}"
        n /= 1024.0
    return f"{n:.1f} GB"


def list_media(base_dir: Path, exts: tuple[str, ...]) -> list[Path]:
    """列出目录下指定扩展名的素材文件，按时间倒序。"""
    base = Path(base_dir)
    if not base.exists():
        return []
    files = [p for p in base.rglob("*") if p.suffix.lower() in exts and p.is_file()]
    files.sort(key=lambda p: p.stat().st_mtime, reverse=True)
    return files


def folder_size(p: Path) -> int:
    """递归统计目录占用字节数。"""
    total = 0
    for f in Path(p).rglob("*"):
        if f.is_file():
            try:
                total += f.stat().st_size
            except OSError:
                pass
    return total
