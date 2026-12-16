"""发布脚本：把新版放到共享盘 + 归档源码 + 只保留最近两个版本。

用法（在项目根目录）：
    python tools/release.py            # 用 constants.py 里的版本号
    python tools/release.py --dry-run  # 只看会做什么，不落盘

约定：
- 共享目录：环境变量 SCRCPY_TOOLBOX_SHARE_DIR 或 config.ini [general] share_dir
- 发布物命名：Scrcpy工具箱-全内置-v{版本}.exe（文件名带版本，避免发错）
- 源码归档：源码归档\\Scrcpy工具箱-src-v{版本}.zip
- 保留策略：按版本号排序，只保留最近 2 个版本（exe 与 zip 同步清理）
"""
from __future__ import annotations

import argparse
import re
import shutil
import subprocess
import zipfile
import configparser
import os
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
def _share_dir() -> Path:
    """发布目录：优先环境变量 SCRCPY_TOOLBOX_SHARE_DIR，其次本机 config.ini 的 share_dir。"""
    env = os.environ.get("SCRCPY_TOOLBOX_SHARE_DIR", "").strip()
    if env:
        return Path(env)
    ini = Path(os.environ.get("LOCALAPPDATA", str(Path.home()))) / "ScrcpyToolbox" / "config.ini"
    try:
        cp = configparser.ConfigParser(interpolation=None)
        cp.read(ini, encoding="utf-8-sig")
        val = cp.get("general", "share_dir", fallback="").strip()
        if val:
            return Path(val)
    except Exception:
        pass
    raise SystemExit("未配置共享目录：设置环境变量 SCRCPY_TOOLBOX_SHARE_DIR，或在 config.ini [general] 里填 share_dir")
ARCHIVE_DIR_NAME = "源码归档"
KEEP = 2          # 只保留最近两个版本
PROTECTED_VERSIONS = {"1.6.9"}   # 永久保留的版本（用户满意版，清理时跳过）
APP_NAME = "Scrcpy工具箱"


def current_version() -> str:
    """从 constants.py 读版本号，避免手填出错。"""
    text = (ROOT / "src/scrcpy_toolbox/constants.py").read_text(encoding="utf-8")
    m = re.search(r'APP_VERSION\s*=\s*"([\d.]+)"', text)
    if not m:
        raise SystemExit("没有在 constants.py 里找到 APP_VERSION")
    return m.group(1)


def key_of(version: str) -> tuple[int, ...]:
    return tuple(int(x) for x in version.split(".") if x.isdigit())


def find_versions(folder: Path, pattern: str, flags=0) -> list[tuple[str, Path]]:
    """列出某个目录下符合命名规则的文件，返回 (版本, 路径)，按版本升序。"""
    out = []
    if not folder.exists():
        return out
    for p in folder.glob("*"):
        m = re.search(pattern, p.name, flags)
        if m:
            out.append((m.group(1), p))
    return sorted(out, key=lambda x: key_of(x[0]))


def _delete(path: Path) -> bool:
    """删除文件：网络共享上没有回收站，直接调系统 API，失败再退回 unlink。"""
    try:
        import ctypes
        if ctypes.windll.kernel32.DeleteFileW(ctypes.c_wchar_p(str(path))):
            return True
    except Exception:
        pass
    try:
        path.unlink(missing_ok=True)
        return True
    except OSError as exc:
        print(f"  删除失败：{path.name}（{exc}）")
        return False


def zip_source(dest: Path) -> None:
    """把源码打成一个 zip：src/ + main.py + build/version_info.txt。"""
    dest.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(dest, "w", zipfile.ZIP_DEFLATED) as z:
        z.write(ROOT / "main.py", "main.py")
        for f in (ROOT / "src").rglob("*.py"):
            z.write(f, f.relative_to(ROOT).as_posix())
        (ROOT / "src/scrcpy_toolbox/ui/theme").joinpath("pink.qss")
        z.write(ROOT / "src/scrcpy_toolbox/ui/theme/pink.qss",
                "src/scrcpy_toolbox/ui/theme/pink.qss")
        z.write(ROOT / "src/scrcpy_toolbox/ui/theme/check.svg",
                "src/scrcpy_toolbox/ui/theme/check.svg")
        z.write(ROOT / "build/version_info.txt", "build/version_info.txt")


def git_rev() -> str:
    try:
        out = subprocess.run(["git", "rev-parse", "--short", "HEAD"], cwd=ROOT,
                             capture_output=True, text=True, timeout=10)
        return out.stdout.strip() or "nogit"
    except Exception:
        return "nogit"


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry-run", action="store_true", help="只打印，不写文件")
    args = ap.parse_args()

    SHARE = _share_dir()
    ver = current_version()
    exe = ROOT / f"{APP_NAME}-全内置.exe"
    if not exe.exists():
        raise SystemExit(f"没找到待发布的 exe：{exe}")

    if not SHARE.exists():
        raise SystemExit(f"共享目录不可访问：{SHARE}")

    target_exe = SHARE / f"{APP_NAME}-全内置-v{ver}.exe"
    archive = SHARE / ARCHIVE_DIR_NAME
    target_zip = archive / f"{APP_NAME}-src-v{ver}.zip"

    print(f"版本：{ver}（git {git_rev()}）")
    print(f"发布 exe → {target_exe}")
    print(f"源码归档 → {target_zip}")

    if args.dry_run:
        print("（dry-run，未写入）")
        return 0

    shutil.copy2(exe, target_exe)
    zip_source(target_zip)

    # 清理：exe 与 zip 都只保留最近 KEEP 个版本
    exes = find_versions(SHARE, rf"{APP_NAME}-全内置-v([\d.]+)\.exe")
    zips = find_versions(archive, rf"{APP_NAME}-src-v([\d.]+)\.zip")
    for group, label in ((exes, "exe"), (zips, "源码")):
        for v, p in group[:-KEEP] if len(group) > KEEP else []:
            if v in PROTECTED_VERSIONS:
                continue
            if _delete(p):
                print(f"  清理旧{label}：v{v}")

    kept = [v for v, _ in exes[-KEEP:]]
    for v, _ in exes:
        if v in PROTECTED_VERSIONS and v not in kept:
            kept.append(v)
    print("保留：", ", ".join(f"v{v}" for v in kept) or "无")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
