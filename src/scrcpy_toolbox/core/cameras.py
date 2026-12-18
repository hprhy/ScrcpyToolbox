"""摄像头枚举与「后置广角/主摄/长焦/前置」预设映射。"""
from __future__ import annotations

import logging
import re
import subprocess
import time
from dataclasses import dataclass, field
from pathlib import Path

from .adb import CREATE_NO_WINDOW

log = logging.getLogger("cameras")

# INFO:     --camera-id=0    (back, 4096x3072, fps={15, 24, 30}, zoom-range=[0.6, 10])
_CAM_RE = re.compile(
    r"--camera-id=(\d+)\s*\(\s*(\w+)\s*,\s*(\d+)x(\d+)\s*,\s*fps=\{([^}]*)\}"
    r"(?:\s*,\s*zoom-range=\[([\d.]+)\s*,\s*([\d.]+)\])?\s*\)"
)

PRESET_ORDER = [("wide", "后置广角"), ("main", "后置主摄"),
                ("tele", "后置长焦"), ("front", "前置")]

# 工具页镜头下拉只展示的两项：后置主摄、前置
MENU_PRESET_ORDER = [("main", "后置主摄"), ("front", "前置")]

# 已知机型：型号/代号 → 预设对应的 camera-id（来自机型摄像头参数与实测列表顺序）
KNOWN_PROFILES: dict[str, dict[str, int]] = {
    # 小米14（houji，23127PN0CC）：0=主摄(23mm) 2=超广角(14mm) 3=长焦(75mm) 1=前置
    "23127PN0CC": {"main": 0, "wide": 2, "tele": 3, "front": 1},
    "houji": {"main": 0, "wide": 2, "tele": 3, "front": 1},
}

_CACHE: dict[str, tuple[float, list["Camera"]]] = {}
_TTL = 120.0


@dataclass
class Camera:
    id: int
    facing: str = "back"
    width: int = 0
    height: int = 0
    fps: list[int] = field(default_factory=list)
    zoom_min: float = 1.0
    zoom_max: float = 1.0

    @property
    def size_text(self) -> str:
        """相机分辨率的可读文本，例如 1920x1080。"""
        return f"{self.width}x{self.height}" if self.width else "未知"

    @property
    def label(self) -> str:
        """相机在下拉框里的显示名（朝向 + 分辨率 + ID）。"""
        face = {"back": "后置", "front": "前置", "external": "外接"}.get(self.facing, self.facing)
        zoom = ""
        if self.zoom_min < 1:
            zoom = f" 变焦{self.zoom_min:g}~{self.zoom_max:g}x"
        return f"摄像头{self.id}（{face} {self.size_text}{zoom}）"


def parse_cameras(text: str) -> list[Camera]:
    """把 `scrcpy --list-cameras` 的文本输出解析成结构化列表。"""
    out: list[Camera] = []
    for m in _CAM_RE.finditer(text):
        cid, facing, w, h, fps_text, zmin, zmax = m.groups()
        fps = []
        for tok in (fps_text or "").split(","):
            tok = tok.strip()
            if tok.isdigit():
                fps.append(int(tok))
        out.append(Camera(
            id=int(cid), facing=facing, width=int(w), height=int(h), fps=fps,
            zoom_min=float(zmin) if zmin else 1.0,
            zoom_max=float(zmax) if zmax else 1.0,
        ))
    return out


def list_cameras(kernel_dir: Path, serial: str, force: bool = False) -> list[Camera]:
    """调用 scrcpy --list-cameras 枚举设备摄像头（带 2 分钟缓存）。"""
    now = time.time()
    if not force:
        hit = _CACHE.get(serial)
        if hit and now - hit[0] < _TTL:
            return hit[1]
    exe = Path(kernel_dir) / "scrcpy.exe"
    if not exe.exists():
        return []
    try:
        proc = subprocess.run([str(exe), "-s", serial, "--list-cameras"],
                              capture_output=True, timeout=60,
                              creationflags=CREATE_NO_WINDOW)
        text = (proc.stdout or b"").decode("utf-8", "replace") + \
               (proc.stderr or b"").decode("utf-8", "replace")
        cams = parse_cameras(text)
    except Exception as exc:
        log.warning("枚举摄像头失败：%s", exc)
        return []
    _CACHE[serial] = (now, cams)
    return cams


def resolve_presets(model: str, product: str, cams: list[Camera]) -> dict[str, int | None]:
    """把四种镜头名映射到 camera-id；先查机型档案，再按顺序推断。"""
    by_id = {c.id: c for c in cams}
    profile: dict[str, int] | None = None
    hay = f"{model} {product}".strip()
    for key, prof in KNOWN_PROFILES.items():
        if key and (key in hay):
            profile = prof
            break
    if profile and all(pid in by_id for pid in profile.values()):
        return dict(profile)

    backs = sorted([c.id for c in cams if c.facing == "back"])
    fronts = sorted([c.id for c in cams if c.facing == "front"])
    out: dict[str, int | None] = {"main": None, "wide": None, "tele": None, "front": None}
    if backs:
        out["main"] = backs[0]
    if len(backs) > 1:
        out["wide"] = backs[1]
    if len(backs) > 2:
        out["tele"] = backs[2]
    # 只有一颗后置时，广角/长焦也指向它，保证四项都能用
    if backs:
        out["wide"] = out["wide"] if out["wide"] is not None else backs[0]
        out["tele"] = out["tele"] if out["tele"] is not None else backs[-1]
    if fronts:
        out["front"] = fronts[0]
    return out
