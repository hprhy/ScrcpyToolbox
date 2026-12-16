"""Win32 窗口辅助：悬浮工具栏跟随 scrcpy 窗口。"""
from __future__ import annotations

import ctypes
from ctypes import wintypes

user32 = ctypes.WinDLL("user32", use_last_error=True)

GWL_EXSTYLE = -20
GWLP_HWNDPARENT = -8
SWP_NOSIZE = 0x0001
SWP_NOMOVE = 0x0002
SWP_NOZORDER = 0x0004
SWP_NOACTIVATE = 0x0010
HWND_TOPMOST = wintypes.HWND(-1)
WNDENUMPROC = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)


class RECT(ctypes.Structure):
    _fields_ = [("left", ctypes.c_long), ("top", ctypes.c_long),
                ("right", ctypes.c_long), ("bottom", ctypes.c_long)]


def find_window_by_title(title: str) -> int:
    """按标题前缀查找窗口句柄（用于抓 scrcpy 窗口）。"""
    try:
        return int(user32.FindWindowW(None, title) or 0)
    except Exception:
        return 0


def is_window(hwnd: int) -> bool:
    """句柄是否仍然是有效窗口（窗口可能已被关闭）。"""
    return bool(hwnd) and bool(user32.IsWindow(wintypes.HWND(hwnd)))


def get_window_rect(hwnd: int) -> tuple[int, int, int, int]:
    """取窗口在屏幕上的矩形（左/上/宽/高）。"""
    r = RECT()
    if not user32.GetWindowRect(wintypes.HWND(hwnd), ctypes.byref(r)):
        return (0, 0, 0, 0)
    return (r.left, r.top, r.right, r.bottom)


def set_owner(child_hwnd: int, owner_hwnd: int) -> bool:
    """把悬浮栏挂到 scrcpy 窗口下：owner 最小化时子窗自动隐藏，且永远压在其上。"""
    try:
        fn = getattr(user32, "SetWindowLongPtrW", None) or user32.SetWindowLongW
        fn(wintypes.HWND(child_hwnd), GWLP_HWNDPARENT, owner_hwnd)
        return True
    except Exception:
        return False


def bring_to_front(hwnd: int) -> None:
    """把窗口置前并激活。"""
    try:
        user32.SetWindowPos(wintypes.HWND(hwnd), HWND_TOPMOST, 0, 0, 0, 0,
                            SWP_NOMOVE | SWP_NOSIZE | SWP_NOACTIVATE)
    except Exception:
        pass


def is_minimized(hwnd: int) -> bool:
    """窗口是否处于最小化状态。"""
    return bool(user32.IsIconic(wintypes.HWND(hwnd)))


def find_window_by_pid(pid: int) -> int:
    """按进程 PID 找顶层可见窗口（找不到标题时的兜底）。"""
    found = [0]

    def _cb(hwnd, _lparam):
        wnd_pid = wintypes.DWORD()
        user32.GetWindowThreadProcessId(wintypes.HWND(hwnd), ctypes.byref(wnd_pid))
        if wnd_pid.value == pid and user32.IsWindowVisible(wintypes.HWND(hwnd)):
            found[0] = int(hwnd)
            return False
        return True

    try:
        user32.EnumWindows(WNDENUMPROC(_cb), 0)
    except Exception:
        return 0
    return found[0]


def window_title_of(hwnd: int) -> str:
    """读取窗口当前标题。"""
    n = user32.GetWindowTextLengthW(wintypes.HWND(hwnd))
    buf = ctypes.create_unicode_buffer(n + 2)
    user32.GetWindowTextW(wintypes.HWND(hwnd), buf, n + 2)
    return buf.value
