"""把投屏窗口的输入法锁定为英文（只影响该窗口，不动系统全局设置）。

为什么需要：投屏窗口把键盘当外接硬件键盘、只往手机送键码。
但电脑输入法（微软拼音 / 搜狗等）挂在窗口的输入语言上，
中文模式下按键会先被输入法吃掉（组词、弹候选框），手机收不到。
→ 投屏时把该窗口的键盘布局切到 en-US，输入法就只剩英文直通。

两条手段一起用：
1) WM_INPUTLANGCHANGEREQUEST 切换该窗口线程的键盘布局为 en-US（对 TSF 类输入法有效）；
2) ImmAssociateContextEx(hwnd, NULL, 0) 顺手解除 IMM32 输入法关联（老式输入法兜底）。
两者都只作用于指定窗口，其它软件的中文输入不受影响。
"""
from __future__ import annotations

import ctypes
import logging
import time
from ctypes import wintypes

log = logging.getLogger("core.ime")

_user32 = ctypes.WinDLL("user32", use_last_error=True)
_imm32 = ctypes.WinDLL("imm32", use_last_error=True)

WM_INPUTLANGCHANGEREQUEST = 0x0050
KLF_ACTIVATE = 0x00000001
EN_US_LAYOUT = "00000409"          # 美式键盘，对应 HKL 0x04090409
IACE_DEFAULT = 0x0010

_user32.LoadKeyboardLayoutW.restype = ctypes.c_void_p
_user32.GetKeyboardLayout.restype = ctypes.c_void_p
_user32.GetKeyboardLayout.argtypes = [wintypes.DWORD]
_user32.GetWindowThreadProcessId.restype = wintypes.DWORD
_user32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
_user32.PostMessageW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
_imm32.ImmAssociateContextEx.argtypes = [wintypes.HWND, wintypes.HANDLE, wintypes.DWORD]
_imm32.ImmAssociateContextEx.restype = wintypes.BOOL
_user32.ActivateKeyboardLayout.argtypes = [ctypes.c_void_p, wintypes.UINT]
_user32.ActivateKeyboardLayout.restype = ctypes.c_void_p
_user32.GetForegroundWindow.restype = wintypes.HWND
_user32.GetAncestor.argtypes = [wintypes.HWND, wintypes.UINT]
_user32.GetAncestor.restype = wintypes.HWND
_user32.GetWindow.argtypes = [wintypes.HWND, wintypes.UINT]
_user32.GetWindow.restype = wintypes.HWND
_user32.GetKeyboardLayoutList.argtypes = [ctypes.c_int, ctypes.POINTER(ctypes.c_void_p)]
_user32.GetKeyboardLayoutList.restype = ctypes.c_int
_user32.UnloadKeyboardLayout.argtypes = [ctypes.c_void_p]
_user32.UnloadKeyboardLayout.restype = wintypes.BOOL


def loaded_layouts() -> list[int]:
    """系统当前已加载的键盘布局（HKL 列表）。"""
    buf = (ctypes.c_void_p * 64)()
    n = _user32.GetKeyboardLayoutList(64, buf)
    return [int(buf[i] or 0) for i in range(max(0, n))]


def current_layout(hwnd: int) -> int:
    """该窗口所属线程当前的键盘布局（HKL）。取不到返回 0。"""
    if not hwnd:
        return 0
    try:
        tid = _user32.GetWindowThreadProcessId(wintypes.HWND(hwnd), None)
        return int(_user32.GetKeyboardLayout(tid) or 0)
    except Exception:
        return 0


def is_english(layout: int) -> bool:
    """HKL 的低 16 位是语言 ID：0x0409 = en-US。"""
    return (layout & 0xFFFF) == 0x0409


def foreground_window() -> int:
    """当前前台窗口句柄（0 表示取不到）。"""
    try:
        return int(_user32.GetForegroundWindow() or 0)
    except Exception:
        return 0


def belongs_to(hwnd: int, parent: int) -> bool:
    """hwnd 是否就是 parent，或它的根窗口/属主链最终指向 parent。

    scrcpy 窗口上可能挂浮动工具条（owner 关系），点工具条时前台会变成浮条，
    这里一并算作"聚焦在投屏窗口上"。
    """
    if not hwnd or not parent:
        return False
    if hwnd == parent:
        return True
    try:
        for flag in (2, 3):   # GA_ROOT=2, GA_ROOTOWNER=3
            if int(_user32.GetAncestor(wintypes.HWND(hwnd), flag) or 0) == parent:
                return True
        owner = _user32.GetWindow(wintypes.HWND(hwnd), 4)   # GW_OWNER=4
        while owner:
            if int(owner) == parent:
                return True
            owner = _user32.GetWindow(wintypes.HWND(owner), 4)
    except Exception:
        return False
    return False


class ImeGuard:
    """记住窗口原来的键盘布局，退出投屏时能恢复（窗口已关则无所谓）。"""

    def __init__(self, baseline: set[int] | None = None) -> None:
        # 启动时的布局基线：不在基线里的 en-US 就是我们自己加载的，退出时该卸载
        self._baseline = set(baseline or [])
        self._saved: dict[int, int] = {}   # hwnd -> 原 HKL（用于失焦恢复）
        self._taken: set[int] = set()      # 已接管为英文的窗口，避免每轮重复处理
        # 恢复目标：基线里第一个非英文布局（通常是中文）；没有就用 0 交给系统
        self._base_hkl = next((h for h in self._baseline if not is_english(h)), 0)
        self._en_hkl: int = 0
        # en-US 是不是我们自己加载进来的：是的话退出时要卸载，
        # 否则用户的 Win+Space 列表里会凭空多出「英语(美国)」。
        self._own_en = False

    def _english_hkl(self) -> int:
        # 关键：卸载过之后缓存的句柄就失效了，必须重新加载，
        # 否则会拿一个「系统里已不存在的布局」去切换，看着切了实际没生效。
        if self._en_hkl and self._en_hkl not in loaded_layouts():
            self._en_hkl = 0
            self._own_en = False
        if not self._en_hkl:
            existed = any((h & 0xFFFF) == 0x0409 for h in (self._baseline or loaded_layouts()))
            self._en_hkl = int(_user32.LoadKeyboardLayoutW(EN_US_LAYOUT, KLF_ACTIVATE) or 0)
            self._own_en = bool(self._en_hkl) and not existed
            if self._own_en:
                log.info("已临时加载 en-US 键盘布局（退出时卸载）")
        return self._en_hkl

    def disable(self, hwnd: int) -> bool:
        """把窗口锁成英文输入。返回 True 表示当前已是英文布局。"""
        if not hwnd:
            return False
        if hwnd in self._taken:          # 已经处理过：直接返回，不再发请求、不再刷日志
            return True
        layout = current_layout(hwnd)
        if is_english(layout) and layout in loaded_layouts():
            self._taken.add(hwnd)
            return True
        try:
            if hwnd not in self._saved and not is_english(layout):
                self._saved[hwnd] = layout
            en = self._english_hkl()
            # 发完要校验：刚加载布局时立刻发请求，偶尔会被目标线程丢掉，
            # 所以最多重试 3 次（每次间隔 150ms），避免「首次投屏锁不住」。
            for attempt in range(3):
                if en:
                    _user32.PostMessageW(wintypes.HWND(hwnd), WM_INPUTLANGCHANGEREQUEST,
                                         wintypes.WPARAM(0), wintypes.LPARAM(en))
                # 老式（IMM32）输入法兜底：解除窗口与输入法上下文的关联
                _imm32.ImmAssociateContextEx(wintypes.HWND(hwnd), None, IACE_DEFAULT)
                if attempt < 2:
                    time.sleep(0.15)
                now = current_layout(hwnd)
                if is_english(now) and now in loaded_layouts():
                    self._taken.add(hwnd)
                    log.info("投屏窗口切换为英文输入：hwnd=%s（原布局 0x%08x，第 %d 次）",
                             hwnd, layout & 0xFFFFFFFF, attempt + 1)
                    return True
            log.warning("切换英文输入未生效：hwnd=%s（当前 0x%08x）", hwnd, current_layout(hwnd) & 0xFFFFFFFF)
            return False
        except Exception as exc:
            log.warning("切换窗口输入语言失败 hwnd=%s：%s", hwnd, exc)
            return False

    def restore(self, hwnd: int) -> None:
        """把窗口的键盘布局切回原来的（窗口已关闭时调用无副作用）。"""
        self._taken.discard(hwnd)
        old = self._saved.pop(hwnd, None)
        if not hwnd or not old:
            return
        try:
            _user32.PostMessageW(wintypes.HWND(hwnd), WM_INPUTLANGCHANGEREQUEST,
                                 wintypes.WPARAM(0), wintypes.LPARAM(old))
        except Exception:
            pass

    def disable_many(self, hwnds) -> int:
        """批量处理；窗口句柄可能每次扫描都变，所以允许反复调用。"""
        done = 0
        for hwnd in hwnds:
            if hwnd and self.disable(hwnd):
                done += 1
        return done

    def restore_all(self, release_layout: bool = True) -> None:
        """恢复输入语言。

        只对原投屏窗口发请求不够稳：窗口一旦失焦，系统可能忽略这条消息，
        表现就是"切到别的软件还是英文"。所以三路一起做：
        1) 对原窗口发一次（窗口还在前台时最快）；
        2) 对**当前前台窗口**再发一次（失焦后的主要生效路径）；
        3) 对本进程线程 ActivateKeyboardLayout 一次（工具箱自己的输入框立刻是中文）。
        """
        target = 0
        for hwnd in list(self._saved):
            target = self._saved.get(hwnd) or target
            self.restore(hwnd)
        target = target or self._base_hkl
        self._taken.clear()

        fg = foreground_window()
        if target:
            try:
                if fg:
                    _user32.PostMessageW(wintypes.HWND(fg), WM_INPUTLANGCHANGEREQUEST,
                                         wintypes.WPARAM(0), wintypes.LPARAM(target))
                _user32.ActivateKeyboardLayout(ctypes.c_void_p(target), 0)
                log.debug("恢复输入语言：target=0x%08x fg=%s", target & 0xFFFFFFFF, fg)
            except Exception as exc:
                log.debug("恢复输入语言失败：%s", exc)
        if release_layout:
            self.release_layout()

    def release_layout(self) -> None:
        """把「我们自己加载的」en-US 布局卸掉，恢复用户原来的 Win+Space 列表。"""
        if not self._own_en or not self._en_hkl:
            return
        try:
            ok = _user32.UnloadKeyboardLayout(ctypes.c_void_p(self._en_hkl))
            log.info("卸载临时 en-US 布局：%s", "成功" if ok else "仍被占用，稍后系统会自行回收")
        except Exception as exc:
            log.debug("卸载 en-US 布局失败：%s", exc)
        self._own_en = False
        self._en_hkl = 0          # 句柄已失效，下次要重新加载

    def prune(self) -> int:
        """清掉已经销毁的窗口句柄。

        每次投屏都是新窗口句柄；如果窗口异常退出没走到恢复流程，
        字典会一直留着无效 hwnd（长期使用会缓慢增长），这里定期清一次。
        """
        from .win_follow import is_window
        dead = [h for h in self._saved if not is_window(h)]
        for h in dead:
            self._saved.pop(h, None)
            self._taken.discard(h)
        self._taken = {h for h in self._taken if is_window(h)}
        if dead:
            log.debug("清理失效窗口句柄 %d 个", len(dead))
        return len(dead)

    def tracked(self) -> list[int]:
        return list(self._saved)
