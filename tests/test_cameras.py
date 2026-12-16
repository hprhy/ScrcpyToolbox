"""摄像头列表解析与四种镜头映射测试。"""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from scrcpy_toolbox.core.cameras import (   # noqa: E402
    parse_cameras, resolve_presets,
)

SAMPLE = """scrcpy 5.0.1 <https://github.com/Genymobile/scrcpy>
[server] INFO: List of cameras:
    --camera-id=0    (back, 4096x3072, fps={15, 24, 30}, zoom-range=[0.6, 10])
    --camera-id=1    (front, 3264x2448, fps={10, 15, 20, 24, 30}, zoom-range=[1, 10])
    --camera-id=2    (back, 4096x3072, fps={15, 24, 30}, zoom-range=[1, 10])
    --camera-id=3    (back, 4080x3072, fps={10, 15, 24, 30}, zoom-range=[1, 10])
    --camera-id=7    (front, 3264x2448, fps={10, 15, 24, 30}, zoom-range=[1, 10])
INFO: done
"""


def test_parse():
    cams = parse_cameras(SAMPLE)
    assert [c.id for c in cams] == [0, 1, 2, 3, 7]
    assert cams[0].facing == "back"
    assert (cams[0].width, cams[0].height) == (4096, 3072)
    assert cams[0].zoom_min == 0.6
    assert cams[1].fps == [10, 15, 20, 24, 30]
    assert "后置" in cams[0].label


def test_houji_profile():
    """小米14：0=主摄 2=广角 3=长焦 1=前置。"""
    cams = parse_cameras(SAMPLE)
    p = resolve_presets("23127PN0CC houji", "houji", cams)
    assert p == {"main": 0, "wide": 2, "tele": 3, "front": 1}


def test_unknown_device_heuristic():
    cams = parse_cameras(SAMPLE)
    p = resolve_presets("SomePhone", "xx", cams)
    assert p["main"] == 0 and p["wide"] == 2 and p["tele"] == 3 and p["front"] == 1


def test_single_back_camera():
    text = """    --camera-id=0    (back, 1920x1080, fps={30}, zoom-range=[1, 10])
    --camera-id=1    (front, 1280x720, fps={30}, zoom-range=[1, 10])"""
    p = resolve_presets("X", "", parse_cameras(text))
    assert p["main"] == 0 and p["wide"] == 0 and p["tele"] == 0 and p["front"] == 1


def test_no_camera():
    assert parse_cameras("no cameras here") == []
    p = resolve_presets("X", "", [])
    assert p == {"main": None, "wide": None, "tele": None, "front": None}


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
