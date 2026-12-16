"""端到端内核验证：用本工具拼出的参数真正跑一次 scrcpy（无窗口，录 6 秒）。"""
from __future__ import annotations

import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from scrcpy_toolbox import paths                          # noqa: E402
from scrcpy_toolbox.config import MirrorOptions           # noqa: E402
from scrcpy_toolbox.core.adb import AdbClient             # noqa: E402
from scrcpy_toolbox.core.scrcpy_cmd import (              # noqa: E402
    RunContext, build_args, explain, record_path_for,
)

KERNEL = Path(r"D:\Program Files\scrcpy-win64-v5.0.1")


def main() -> int:
    adb = AdbClient(KERNEL / "adb.exe")
    devices = [d for d in adb.devices() if d.online]
    if not devices:
        print("没有在线设备，跳过 E2E")
        return 0
    serial = devices[0].serial
    size = adb.wm_size(serial)
    print("设备:", serial, "分辨率:", size)

    o = MirrorOptions(bitrate_mbps="8", video_buffer_ms=0, record_on_start=True)
    rec = record_path_for(serial, Path(paths.records_dir()))
    args = build_args(o, serial, RunContext(serial=serial, record_path=rec, device_size=size))
    args = [paths.short_path(a) if a == str(rec) else a for a in args]
    args += ["--no-window", "--time-limit=6"]
    print("命令:", explain(KERNEL / "scrcpy.exe", args))

    proc = subprocess.run([str(KERNEL / "scrcpy.exe"), *args], capture_output=True,
                          timeout=90, creationflags=0x08000000)
    err = (proc.stdout or b"") + (proc.stderr or b"")
    print("退出码:", proc.returncode)
    print("输出:", err.decode("utf-8", "replace").strip()[:600])
    if rec.exists():
        print("录像:", rec, f"{rec.stat().st_size/1024:.0f} KB")
    ok = proc.returncode == 0 and rec.exists() and rec.stat().st_size > 1024
    print("E2E", "通过" if ok else "失败")
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
