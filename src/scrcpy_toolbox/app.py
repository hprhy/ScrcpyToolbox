"""应用引导：高 DPI、主题、单实例、崩溃兜底。"""
from __future__ import annotations

import logging
import os
import re
import shutil
import sys
import threading
import traceback
from pathlib import Path

from PySide6.QtCore import QLocale, QLockFile, Qt
from PySide6.QtGui import QFont, QIcon
from PySide6.QtNetwork import QLocalServer, QLocalSocket
from PySide6.QtWidgets import QApplication, QMessageBox

from . import constants as C
from . import paths
from .config import ConfigStore
from .logging_setup import log_event, setup_logging, write_crash_log

log = logging.getLogger("app")

SINGLE_KEY = "ScrcpyToolbox-6f4b1c9a"

# 发布目录：每次构建后由 tools/release.py 放一份带版本号的安装包
APP_NAME = "Scrcpy工具箱"


def _install_target() -> Path:
    """安装位置：用户目录下的独立文件夹（不往用户目录根上扔文件）。"""
    return Path(os.environ.get("USERPROFILE", str(Path.home()))) / APP_NAME


def _unblock(path: Path) -> None:
    """去掉「来自网络」标记（Zone.Identifier），减少一次"Windows 已保护你的电脑"。

    微信/共享盘拷来的 exe 会带这个备用数据流；删掉它只解除"来源可疑"标记，
    并不绕过 SmartScreen 对未签名程序的提示。
    """
    try:
        import ctypes
        ctypes.windll.kernel32.DeleteFileW(ctypes.c_wchar_p(f"{path}:Zone.Identifier"))
    except Exception:
        pass


def _make_shortcut(target: Path) -> bool:
    """在桌面创建快捷方式（用系统自带 PowerShell 的 WScript.Shell，无额外依赖）。"""
    desktop = Path(os.environ.get("USERPROFILE", str(Path.home()))) / "Desktop"
    lnk = desktop / f"{APP_NAME}.lnk"
    if lnk.exists():
        return True
    script = (
        "$s=(New-Object -ComObject WScript.Shell).CreateShortcut('{lnk}');"
        "$s.TargetPath='{exe}';$s.WorkingDirectory='{wd}';$s.IconLocation='{exe},0';"
        "$s.Description='Scrcpy 投屏工具箱';$s.Save()"
    ).format(lnk=str(lnk), exe=str(target), wd=str(target.parent))
    try:
        import subprocess
        subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", script],
                       capture_output=True, timeout=20,
                       creationflags=0x08000000)      # CREATE_NO_WINDOW
        return lnk.exists()
    except Exception as exc:
        log.warning("创建桌面快捷方式失败：%s", exc)
        return False


def _ensure_shortcut_for_installed() -> None:
    """已在安装目录运行时，若桌面没快捷方式就补一个（老版本装的用户也能补上）。"""
    if not paths.is_frozen():
        return
    target = (_install_target() / f"{APP_NAME}.exe").resolve()
    if Path(sys.executable).resolve() != target:
        return
    done = paths.data_dir() / "shortcut_done"
    if done.exists():
        return
    if _make_shortcut(target):
        try:
            done.write_text("ok", encoding="utf-8")
        except OSError:
            pass


def _maybe_install(app: QApplication) -> bool:
    """首次运行（打包版）时询问是否安装到用户目录。返回 True 表示已转交新副本。"""
    if not paths.is_frozen():
        return False
    here = Path(sys.executable).resolve()
    target = (_install_target() / f"{APP_NAME}.exe").resolve()
    if here == target or target.exists():
        return False
    if (paths.data_dir() / "no_install").exists():
        return False
    ans = QMessageBox.question(
        None, "首次使用",
        f"是否安装到你的用户目录？\n\n{_install_target()}\n\n"
        "安装后会：\n"
        "· 在该目录放一份程序（升级时直接替换该文件）\n"
        "· 在桌面创建「Scrcpy工具箱」快捷方式\n\n"
        "提示：本程序未购买数字签名，首次运行时 Windows 可能弹"
        "「Windows 已保护你的电脑」，点「更多信息」→「仍要运行」即可。\n\n"
        "选择「否」则继续以绿色版运行。")
    if ans != QMessageBox.Yes:
        try:
            paths.ensure_dirs()
            (paths.data_dir() / "no_install").write_text("skip", encoding="utf-8")
        except OSError:
            pass
        return False
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(here, target)
        _unblock(target)
        made = _make_shortcut(target)
        log_event(log, "APP_INSTALLED", important=True, target=str(target),
                  shortcut=made)
        os.startfile(str(target))      # 从安装位置重新启动
        return True
    except OSError as exc:
        log.warning("安装到用户目录失败：%s", exc)
        QMessageBox.warning(None, "安装失败", f"无法复制到用户目录：\n{exc}\n\n将继续以绿色版运行。")
        return False


def _share_newest(share_dir: str = "") -> tuple[str, Path] | None:
    """在共享目录里找版本号最大的安装包；没有返回 None。"""
    share = Path(share_dir) if share_dir else None
    if share is None or not share.exists():
        return None
    best: tuple[tuple[int, ...], str, Path] | None = None
    for f in share.glob(f"{APP_NAME}-全内置-v*.exe"):
        m = re.search(r"-v([\d.]+)\.exe$", f.name)
        if not m:
            continue
        key = tuple(int(x) for x in m.group(1).split(".") if x.isdigit())
        if best is None or key > best[0]:
            best = (key, m.group(1), f)
    return (best[1], best[2]) if best else None


def _check_update(win) -> None:
    """启动后查一次共享盘：有新版本就提示（只提示，不自动替换，避免自更新风险）。"""
    def job() -> None:
        found = _share_newest(getattr(getattr(win, "cfg", None), "share_dir", ""))
        if not found:
            return
        ver, path = found
        cur = tuple(int(x) for x in C.APP_VERSION.split(".") if x.isdigit())
        new = tuple(int(x) for x in ver.split(".") if x.isdigit())
        if new <= cur:
            return
        log_event(log, "UPDATE_AVAILABLE", important=True, newest=ver, current=C.APP_VERSION)
        win.notify.emit(f"发现新版本 v{ver}（当前 v{C.APP_VERSION}）")
        QMessageBox.information(
            win, "发现新版本",
            f"共享目录里有更新版本：v{ver}\n\n{path}\n\n"
            "可直接复制该文件使用；关闭本程序后替换即可。备注：不会自动替换当前程序。")
    threading.Thread(target=job, daemon=True).start()


def _load_qss(app: QApplication) -> None:
    """加载主题样式；文件缺失只记警告，不影响启动。"""
    qss = paths.resource("theme", "pink.qss")
    if not qss.exists():
        qss = Path(__file__).resolve().parent / "ui" / "theme" / "pink.qss"
    try:
        text = qss.read_text(encoding="utf-8")
        # QSS 里的相对 url 按「工作目录」解析，打包后目录会变，
        # 所以这里把 %THEME% 替换成主题文件的绝对目录。
        app.setStyleSheet(text.replace("%THEME%", qss.parent.as_posix()))
    except Exception as exc:
        log.warning("主题加载失败：%s", exc)


def _notify_existing(retries: int = 6, wait_ms: int = 400) -> str | None:
    """尝试唤起已在运行的实例（它会自己弹到前台）。

    需要重试：单文件版第二次启动要先把 50MB 解压出来，等它拿到锁时，
    先启动的实例可能还没把 QLocalServer 监听起来，一次连接必然失败，
    于是会弹「已在运行」的模态框，看起来像开了两个程序。
    """
    import time
    for i in range(retries):
        sock = QLocalSocket()
        sock.connectToServer(SINGLE_KEY)
        if sock.waitForConnected(wait_ms):
            sock.write(b"show")
            sock.flush()
            sock.waitForBytesWritten(wait_ms)
            sock.disconnectFromServer()
            return True
        sock.abort()
        if i < retries - 1:
            time.sleep(0.3)
    return None


def _ask_existing_version(retries: int = 3, wait_ms: int = 500) -> str | None:
    """问一下已在运行的实例是哪个版本，用于被告知"你打开的是旧版"。"""
    import time
    for i in range(retries):
        sock = QLocalSocket()
        sock.connectToServer(SINGLE_KEY)
        if sock.waitForConnected(wait_ms):
            sock.write(b"ping")
            sock.flush()
            sock.waitForBytesWritten(wait_ms)
            if sock.waitForReadyRead(wait_ms):
                data = bytes(sock.readAll()).decode("utf-8", "replace").strip()
                sock.disconnectFromServer()
                return data or None
            sock.disconnectFromServer()
            return None
        sock.abort()
        if i < retries - 1:
            time.sleep(0.2)
    return None


def _acquire_single_lock() -> QLockFile | None:
    """用 QLockFile 做单实例：能识别崩溃/被强杀留下的陈旧锁，不会误判。"""
    lock = QLockFile(str(paths.data_dir() / "app.lock"))
    lock.setStaleLockTime(30_000)
    return lock if lock.tryLock(100) else None


def main(argv: list[str] | None = None) -> int:
    """程序入口：初始化 Qt、日志、主题、单实例与主窗口，然后进入事件循环。"""
    paths.ensure_dirs()

    QApplication.setHighDpiScaleFactorRoundingPolicy(
        Qt.HighDpiScaleFactorRoundingPolicy.PassThrough)
    app = QApplication(argv if argv is not None else sys.argv)
    app.setApplicationName("ScrcpyToolbox")
    # 点 X 只是收进托盘，不能让「最后一个窗口关闭」顺带把进程结束掉
    app.setQuitOnLastWindowClosed(False)
    app.setApplicationVersion(C.APP_VERSION)
    QLocale.setDefault(QLocale(QLocale.Chinese, QLocale.China))

    emitter = setup_logging(paths.logs_dir())
    import platform
    import time as _time
    _start_ts = _time.time()
    log_event(log, "APP_START", important=True,
              version=C.APP_VERSION, frozen=paths.is_frozen(),
              python=platform.python_version(), os=platform.platform(terse=True))
    app.setFont(QFont("Microsoft YaHei UI", 9))
    _load_qss(app)

    icon = paths.resource("app.ico")
    if icon.exists():
        app.setWindowIcon(QIcon(str(icon)))

    lock = _acquire_single_lock()
    if lock is None:
        log.info("已有一个实例在运行，尝试唤起")
        running_ver = _ask_existing_version()
        if running_ver and running_ver != C.APP_VERSION:
            # 磁盘上是新版，但托盘里还挂着旧版 → 双击新版只会唤起旧窗口，
            # 用户会以为"发的是新版却打开旧的"。这里当面说清楚。
            QMessageBox.information(
                None, "检测到旧版本仍在后台",
                f"你现在打开的是 v{C.APP_VERSION}，但后台还在运行 v{running_ver}。\n\n"
                "所以弹出的仍是旧窗口。请先到任务栏右下角托盘：\n"
                "右键 Scrcpy 图标 →「退出」，然后再打开本程序。")
        if not _notify_existing():
            # 不弹模态框：第二个进程会一直挂着等用户点确定，看起来像卡死。
            log.info("唤起已有实例失败，本次启动直接退出")
        return 0
    app._lock = lock   # 持有引用，进程存活期间保持锁

    if _maybe_install(app):
        log.info("已安装到用户目录，转交新副本启动")
        return 0
    _ensure_shortcut_for_installed()

    server = QLocalServer()
    server.listen(SINGLE_KEY)   # 仅用于唤起窗口，失败不影响使用

    from .ui.main_window import MainWindow

    def excepthook(exc_type, exc_value, exc_tb) -> None:
        """全局异常兜底：写崩溃日志并提示用户，避免进程静默消失。"""
        text = "".join(traceback.format_exception(exc_type, exc_value, exc_tb))
        path = write_crash_log(paths.logs_dir(), text)
        log.error("未捕获异常：%s", text)
        try:
            QMessageBox.critical(None, "程序出错",
                                 f"发生未预期错误，已记录到：\n{path}\n\n{exc_value}")
        except Exception:
            pass

    sys.excepthook = excepthook

    try:
        win = MainWindow(ConfigStore())
    except SystemExit as exc:
        return int(exc.code or 0)

    emitter.message.connect(win.pages_log.append)
    win.pages_log.set_kernel(str(win.kernel_dir), win.kernel_version())
    log.info("内核目录：%s", win.kernel_dir)
    log.info("数据目录：%s", paths.data_dir())

    def on_new_connection() -> None:
        """收到「又启动了一次」的连接请求：回一句话版本，再把窗口唤到前台。"""
        conn = server.nextPendingConnection()
        if conn:
            conn.waitForReadyRead(200)
            try:
                payload = bytes(conn.readAll()).decode("utf-8", "replace").strip()
            except Exception:
                payload = ""
            if payload == "ping":
                # 告诉新进程：现在跑着的是哪个版本
                conn.write(C.APP_VERSION.encode("utf-8"))
                conn.flush()
                conn.waitForBytesWritten(300)
            win.showNormal()
            win.raise_()
            win.activateWindow()

    server.newConnection.connect(on_new_connection)
    app._server = server  # 防止被回收
    win.show()
    if getattr(win.cfg, "check_update", True):
        from PySide6.QtCore import QTimer as _QT
        _QT.singleShot(1500, lambda: _check_update(win))
    try:
        return app.exec()
    finally:
        log_event(log, "APP_EXIT", important=True,
                  uptime_sec=round(_time.time() - _start_ts, 1))


if __name__ == "__main__":
    raise SystemExit(main())
