"""文件推送到设备。"""
from __future__ import annotations

import logging
from pathlib import Path

from .adb import AdbClient

log = logging.getLogger("filepush")


def push_files(adb: AdbClient, serial: str, paths: list[str | Path],
               remote_dir: str = "/sdcard/Download/") -> tuple[int, list[str]]:
    """返回 (成功数, 失败文件列表)。"""
    remote = remote_dir if remote_dir.endswith("/") else remote_dir + "/"
    ok = 0
    failed: list[str] = []
    for p in paths:
        src = Path(p)
        try:
            adb.push(serial, src, remote + src.name, timeout=600)
            ok += 1
        except Exception as exc:
            log.warning("推送失败 %s: %s", src, exc)
            failed.append(str(src))
    return ok, failed
