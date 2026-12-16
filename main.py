"""打包入口（PyInstaller 用）。"""
from __future__ import annotations

from scrcpy_toolbox.app import main

if __name__ == "__main__":
    raise SystemExit(main())
