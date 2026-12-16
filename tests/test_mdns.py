"""mDNS 解析测试：自动发现要能填对 IP / 连接端口 / 配对端口。"""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from scrcpy_toolbox.core.adb import parse_mdns_services  # noqa: E402

SAMPLE = [
    "adb-5347e505-NSAEN9\t_adb-tls-pairing._tcp.\t192.168.1.50:37123",
    "adb-5347e505-NSAEN9\t_adb-tls-connect._tcp.\t192.168.1.50:5555",
]


def test_both_services():
    t = parse_mdns_services(SAMPLE)
    assert len(t) == 2
    kinds = {x["kind"]: x for x in t}
    assert kinds["pairing"]["port"] == "37123"
    assert kinds["connect"]["port"] == "5555"
    assert kinds["connect"]["ip"] == "192.168.1.50"


def test_connect_only():
    t = parse_mdns_services([SAMPLE[1]])
    assert t == [{"kind": "connect", "ip": "192.168.1.50", "port": "5555",
                  "name": "adb-5347e505-NSAEN9"}]


def test_garbage_lines_ignored():
    assert parse_mdns_services([]) == []
    assert parse_mdns_services(["List of discovered mdns services"]) == []
    assert parse_mdns_services(["name\t_adb-tls-connect._tcp."]) == []
    assert parse_mdns_services(["name\t_adb-tls-connect._tcp.\thost:abc"]) == []


if __name__ == "__main__":
    failed = 0
    for name, fn in sorted(globals().items()):
        if name.startswith("test_") and callable(fn):
            try:
                fn()
                print(f"PASS {name}")
            except AssertionError as exc:
                failed += 1
                print(f"FAIL {name}: {exc}")
    print("全部通过" if not failed else f"{failed} 个失败")
    sys.exit(1 if failed else 0)
