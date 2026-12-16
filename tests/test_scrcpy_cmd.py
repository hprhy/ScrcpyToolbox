"""参数拼装单测（无需设备）：python -m pytest tests 或直接 python tests/test_scrcpy_cmd.py"""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from scrcpy_toolbox.config import MirrorOptions          # noqa: E402
from scrcpy_toolbox.core.scrcpy_cmd import (            # noqa: E402
    RunContext, build_args, explain, max_size_for, validate,
)


def _args(**kw):
    o = MirrorOptions(**kw)
    return build_args(o, "ABC123", RunContext(serial="ABC123", device_size=(1080, 2400)))


def test_basic_serial_and_title():
    a = _args()
    assert a[0] == "-s" and a[1] == "ABC123"
    assert "--window-title" in a and "SCB|ABC123" in a


def test_bitrate_and_buffer():
    a = _args(bitrate_mbps="50", video_buffer_ms=200)
    assert "-b" in a and "50M" in a
    assert "--video-buffer" in a and "200" in a


def test_buffer_zero_not_passed():
    assert "--video-buffer" not in _args(video_buffer_ms=0)


def test_preset_max_size():
    assert max_size_for(MirrorOptions(resolution="1920", strict_vertical=True), (1080, 2400)) == "4267"
    assert max_size_for(MirrorOptions(resolution="1920", strict_vertical=False), (1080, 2400)) == "1920"


def test_new_display_args():
    a = _args(new_display=True, new_display_size="1920x1080")
    assert "--new-display=1920x1080" in a
    assert "--no-vd-system-decorations" in a


def test_flags():
    a = _args(always_on_top=True, show_touches=True, turn_screen_off=True,
              fullscreen=True, render_opengl=True, rotate=True, orientation="90")
    for flag in ("--always-on-top", "-t", "-S", "-f", "--render-driver=opengl",
                 "--capture-orientation=90"):
        assert flag in a, flag


def test_camera_mode_excludes_display_flags():
    a = _args(camera_mode=True, turn_screen_off=True, new_display=True, show_touches=True)
    assert "--video-source=camera" in a
    assert "-S" not in a and "-t" not in a and "--new-display" not in " ".join(a)
    assert "--no-audio" in a


def test_record_and_shortpath_slot():
    a = _args(record_on_start=True)
    ctx = RunContext(serial="ABC123", record_path=Path(r"D:\tmp\a.mp4"))
    args = build_args(MirrorOptions(record_on_start=True), "ABC123", ctx)
    assert "-r" in args and "--record-format=mp4" in args


def test_validate_bitrate():
    assert validate(MirrorOptions(bitrate_mbps="abc"))
    assert not validate(MirrorOptions(bitrate_mbps="50"))


def test_explain_quotes_spaces():
    s = explain(r"D:\Program Files\scrcpy\scrcpy.exe", ["-s", "ABC"])
    assert '"D:\\Program Files' in s


def test_exit_code_signed():
    """Windows 无符号退出码不能直接 emit 进 Qt 的 int 信号（会 OverflowError）。"""
    from scrcpy_toolbox.core.scrcpy_runner import to_signed
    assert to_signed(0) == 0
    assert to_signed(1) == 1
    assert to_signed(4294967295) == -1
    assert to_signed(3221225477) == -1073741819
    assert to_signed(None) == -1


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
