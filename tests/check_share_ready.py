"""分享前自检：检查配置文件与日志里是否还残留个人信息。"""
from __future__ import annotations

import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from scrcpy_toolbox import paths  # noqa: E402

IP = re.compile(r"\b(?:\d{1,3}\.){3}\d{1,3}\b")


def main() -> int:
    data = Path(paths.data_dir())
    cfg = data / "config.ini"
    problems = 0
    print(f"数据目录: {data}")
    if cfg.exists():
        text = cfg.read_text(encoding="utf-8", errors="replace")
        has_ip = bool(IP.search(text))
        has_mei = "_MEI" in text
        print(f"config.ini 含 IP={has_ip}  含临时内核路径={has_mei}")
        if has_ip:
            problems += 1
            for line in text.splitlines():
                if IP.search(line):
                    print("   ", line)
        if has_mei:
            problems += 1
    for p in (data / "logs").glob("*.log*"):
        text = p.read_text(encoding="utf-8", errors="replace")
        if IP.search(text):
            problems += 1
            print(f"日志仍含 IP: {p.name}")
    print("结论:", "干净" if problems == 0 else f"{problems} 处需要处理")
    return 0 if problems == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
