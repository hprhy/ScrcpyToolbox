"""隐私与安全测试：日志脱敏 + 设备 IP 策略 + 无线序列号不持久化。"""
from __future__ import annotations

import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from scrcpy_toolbox.config import AppConfig, ConfigStore   # noqa: E402
from scrcpy_toolbox.logging_setup import redact            # noqa: E402

IP = "192.168.1.50"


def test_redact_keeps_device_ip_by_default():
    """默认策略：保留设备 IP（要看清连的哪台手机），其它敏感项照常脱敏。"""
    s = redact(r"启动 [192.168.1.50:5555] 用户 C:\Users\tester")
    assert IP in s
    assert "tester" not in s


def test_redact_can_hide_ip_explicitly():
    s = redact(f"启动 [{IP}:5555]", keep_ip=False)
    assert IP not in s
    assert "***.***.***.***" in s


def test_redact_mdns_and_serial():
    s = redact("adb-5347e505-NSAEN9._adb-tls-connect._tcp  5347e505  device")
    assert "5347e505" not in s
    assert "adb-****" in s


def test_redact_username_path():
    s = redact(r"C:\Users\tester\AppData\Local\ScrcpyToolbox\logs\app.log")
    assert "tester" not in s
    assert r"C:\Users\***" in s


def test_redact_keeps_normal_numbers():
    s = redact("比特率 50M 延迟 200ms 分辨率 1920x1080")
    assert s == "比特率 50M 延迟 200ms 分辨率 1920x1080"


def test_ip_not_saved_by_default():
    with tempfile.TemporaryDirectory() as d:
        store = ConfigStore(Path(d) / "config.ini")
        cfg = AppConfig(last_wireless_ip=IP, remember_ip=False)
        store.save(cfg)
        text = store.path.read_text(encoding="utf-8")
        assert IP not in text, "默认不应把手机 IP 写进配置"
        assert store.load().last_wireless_ip == ""


def test_ip_saved_only_when_enabled():
    with tempfile.TemporaryDirectory() as d:
        store = ConfigStore(Path(d) / "config.ini")
        store.save(AppConfig(last_wireless_ip=IP, remember_ip=True))
        assert IP in store.path.read_text(encoding="utf-8")
        assert store.load().last_wireless_ip == IP


def test_disable_remember_wipes_old_ip():
    with tempfile.TemporaryDirectory() as d:
        p = Path(d) / "config.ini"
        store = ConfigStore(p)
        store.save(AppConfig(last_wireless_ip=IP, remember_ip=True))
        # 用户后来关掉「记住 IP」并保存 → 旧地址必须被抹掉
        store.save(AppConfig(last_wireless_ip=IP, remember_ip=False))
        assert IP not in p.read_text(encoding="utf-8")


def test_wireless_serial_not_persisted():
    with tempfile.TemporaryDirectory() as d:
        p = Path(d) / "config.ini"
        store = ConfigStore(p)
        cfg = AppConfig(last_serials=[f"{IP}:5555", "USB12345"])
        store.save(cfg)
        text = p.read_text(encoding="utf-8")
        assert IP not in text
        assert "USB12345" in text
        assert store.load().last_serials == ["USB12345"]


def test_defaults_are_private():
    cfg = AppConfig()
    assert cfg.remember_ip is False
    assert cfg.redact_logs is True


def test_safe_serial_hides_ip_in_paths():
    from scrcpy_toolbox.core.naming import safe_serial
    from scrcpy_toolbox.core.scrcpy_cmd import record_path_for

    assert safe_serial("5347e505") == "5347e505"
    s = safe_serial(f"{IP}:5555")
    assert "192" not in s and s.startswith("wifi-")
    with tempfile.TemporaryDirectory() as d:
        p = record_path_for(f"{IP}:5555", Path(d), tag="screen")
        assert "192.168" not in str(p)
        assert "wifi-" in p.parent.name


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
