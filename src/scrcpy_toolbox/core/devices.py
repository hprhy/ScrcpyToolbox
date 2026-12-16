"""设备热插拔监听：track-devices(-l) 事件驱动 + 并发轮询兜底。"""
from __future__ import annotations

import logging
import threading
import time

from PySide6.QtCore import QThread, Signal

from ..logging_setup import log_event
from .adb import AdbClient, Device

log = logging.getLogger("devices")


class DeviceWatcher(QThread):
    devicesChanged = Signal(list)   # list[Device]
    error = Signal(str)

    def __init__(self, adb: AdbClient, poll_interval: float = 2.0, parent=None) -> None:
        super().__init__(parent)
        self.adb = adb
        self.poll_interval = poll_interval
        self._stop = threading.Event()
        self._last_key: tuple = ()
        self._lock = threading.Lock()

    # ---------- 生命周期 ----------
    def stop(self) -> None:
        """停止监听：结束事件流线程与轮询兜底线程。"""
        self._stop.set()

    def run(self) -> None:
        # 轮询兜底常驻：track-devices 万一卡住/被 adb server 重启打断，列表照样能刷新
        """QThread 主体：持续消费 adb 的设备变化事件。"""
        threading.Thread(target=self._poll_loop, daemon=True, name="adb-poll").start()

        while not self._stop.is_set():
            try:
                for devs in self.adb.track_devices(self._stop):
                    if self._stop.is_set():
                        break
                    self._emit(devs)
            except Exception as exc:
                log.debug("track-devices 中断: %s", exc)
            if self._stop.is_set():
                break
            # track 断了就等一会儿再重连，期间由轮询兜底
            for _ in range(10):
                if self._stop.is_set():
                    return
                time.sleep(0.1)

    def _poll_loop(self) -> None:
        """轮询兜底：事件流不可用时也能及时发现设备上下线。"""
        while not self._stop.is_set():
            try:
                self._emit(self.adb.devices())
            except Exception as exc:
                self.error.emit(f"设备检测失败：{exc}")
            for _ in range(int(self.poll_interval * 10)):
                if self._stop.is_set():
                    return
                time.sleep(0.1)

    def _emit(self, devs: list[Device]) -> None:
        """按「序列号 + 状态 + 机型」去重后发出设备变化信号，避免刷屏。"""
        devs = self._enrich(devs)
        key = tuple(sorted((d.serial, d.state, d.model) for d in devs))
        with self._lock:
            if key == self._last_key:
                return
            self._last_key = key
        online = [d for d in devs if d.online]
        log_event(log, "DEVICE_LIST", total=len(devs), online=len(online),
                  serials=",".join(d.serial for d in online) or None)
        self.devicesChanged.emit(devs)

    def _enrich(self, devs: list[Device]) -> list[Device]:
        """track-devices -l 已带型号；个别机型缺型号时再补一次 `adb devices -l`。"""
        if not any(d.online and not d.model for d in devs):
            return devs
        try:
            full = {d.serial: d for d in self.adb.devices()}
        except Exception:
            return devs
        for d in devs:
            f = full.get(d.serial)
            if f and f.model:
                d.model = f.model
                d.product = d.product or f.product
        return devs

    def force_refresh(self) -> None:
        """立即触发一次设备刷新，不等下一轮轮询。"""
        try:
            self._emit(self.adb.devices())
        except Exception as exc:
            self.error.emit(str(exc))
