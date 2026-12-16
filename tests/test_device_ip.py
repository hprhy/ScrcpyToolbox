"""device_ip 解析：必须只认 wlan0，不能取到移动数据接口。"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from scrcpy_toolbox.core.adb import AdbClient  # noqa: E402

ROUTE = """10.42.23.64/30 dev rmnet_data4 proto kernel scope link src 10.42.23.65
192.168.200.0/22 dev wlan0 proto kernel scope link src 192.168.1.50"""

GET = "1.1.1.1 via 192.168.200.254 dev wlan0 table 1025 src 192.168.1.50 uid 2000"


def test_prefers_wlan0():
    assert AdbClient._src_of(ROUTE, "wlan0") == "192.168.1.50"


def test_route_get_line():
    assert AdbClient._src_of(GET, "wlan0") == "192.168.1.50"


def test_fallback_when_no_wlan0():
    assert AdbClient._src_of(ROUTE, "eth0") == "10.42.23.65"


def test_empty():
    assert AdbClient._src_of("", "wlan0") == ""
    assert AdbClient._src_of("default via 192.168.200.254 dev wlan0", "wlan0") == ""


if __name__ == "__main__":
    bad = 0
    for name, fn in list(globals().items()):
        if name.startswith("test_") and callable(fn):
            try:
                fn(); print("PASS", name)
            except AssertionError as e:
                bad += 1; print("FAIL", name, e)
    print("全部通过" if not bad else f"{bad} 个失败")
    sys.exit(1 if bad else 0)
