"""无线连接页（简化版）：填 IP → 连接；首次才需要配对码。"""
from __future__ import annotations

import logging
import threading

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QGroupBox, QHBoxLayout, QLabel, QLineEdit, QPushButton,
    QPlainTextEdit, QVBoxLayout, QWidget,
)

from ...config import MAX_REMEMBERED_IPS
from ...logging_setup import log_event

log = logging.getLogger("ui.wireless")


class WirelessPage(QWidget):
    logText = Signal(str)        # 后台线程 → 界面日志
    ipDiscovered = Signal(str)   # 后台线程 → 界面输入框
    ipRemembered = Signal(str)   # 后台线程 → 记入 IP 历史（主线程更新下拉）
    mdnsResult = Signal(list)    # 后台线程 → mDNS 解析结果
    refreshRequested = Signal()  # 后台线程 → 主窗口刷新设备列表
    wifiDone = Signal(bool, str)  # 一键开启无线调试：成功与否 + 说明

    def __init__(self, win, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.win = win
        self.setObjectName("pageBody")
        self._build_ui()
        self.logText.connect(self._append)
        self.ipDiscovered.connect(self.ed_ip.setCurrentText)
        self.ipRemembered.connect(self._remember_ip_value)
        self.mdnsResult.connect(self._on_mdns)
        self.refreshRequested.connect(lambda: self.win.request_refresh())
        self.wifiDone.connect(self._on_wifi_done)
        self.cb_remember.blockSignals(True)
        self.cb_remember.setChecked(bool(win.cfg.remember_ip))
        self.cb_remember.blockSignals(False)

    # ---------------- UI ----------------
    def _build_ui(self) -> None:
        """搭无线页：配对区、连接区、USB 切无线区，自上而下三块。"""
        root = QVBoxLayout(self)
        root.setContentsMargins(12, 10, 12, 10)
        root.setSpacing(8)

        title = QLabel("无线连接")
        title.setObjectName("pageTitle")
        root.addWidget(title)

        tip = QLabel("① 手机与电脑连同一个 WiFi　② 手机打开「无线调试」"
                     "　③ 点「自动发现」→「连接」即可；只有在第一次连这台电脑时才需要配对码")
        tip.setObjectName("hint")
        tip.setWordWrap(True)
        root.addWidget(tip)


        # ---- 一键开启 WiFi 调试（需先用数据线连一次） ----
        gb_wifi = QGroupBox("一键开启 WiFi 调试")
        wf = QVBoxLayout(gb_wifi)
        wf.setContentsMargins(10, 8, 10, 10)
        wf.setSpacing(6)
        wf_tip = QLabel("手机端：先用数据线连上并点「允许 USB 调试」。"
                        "这里会自动取 IP、开启 tcpip 并连接无线，之后可拔线。"
                        "鸿蒙（华为/荣耀新版）不支持该方式，只能用数据线。")
        wf_tip.setObjectName("hint")
        wf_tip.setWordWrap(True)
        wf.addWidget(wf_tip)

        wrow = QHBoxLayout()
        wrow.setSpacing(6)
        wrow.addWidget(QLabel("手机品牌"))
        self.cmb_brand = QComboBox()
        for name in ("自动识别", "华为", "荣耀", "vivo", "OPPO", "小米", "其他"):
            self.cmb_brand.addItem(name)
        self.cmb_brand.setFixedWidth(120)
        wrow.addWidget(self.cmb_brand)
        self.btn_wifi_on = QPushButton("一键开启")
        self.btn_wifi_on.setObjectName("accentBtn")
        self.btn_wifi_on.setFixedWidth(96)
        self.btn_wifi_on.setToolTip("插线状态下执行：取 WiFi IP → adb tcpip 5555 → connect 并校验")
        self.btn_wifi_on.clicked.connect(self._one_click_wifi)
        wrow.addWidget(self.btn_wifi_on)
        self.lbl_wifi = QLabel("")
        self.lbl_wifi.setObjectName("hint")
        self.lbl_wifi.setWordWrap(True)
        wrow.addWidget(self.lbl_wifi, 1)
        wf.addLayout(wrow)
        root.addWidget(gb_wifi)

        gb = QGroupBox("连接手机")
        g = QVBoxLayout(gb)
        g.setContentsMargins(10, 8, 10, 10)
        g.setSpacing(6)

        # ---- 主流程：填 IP → 连接 ----
        row1 = QHBoxLayout()
        row1.addWidget(QLabel("手机 IP"))
        self.ed_ip = QComboBox()          # 可编辑下拉框：记过的 IP 可选，也能直接输入新地址
        self.ed_ip.setEditable(True)
        self.ed_ip.setInsertPolicy(QComboBox.NoInsert)
        self.ed_ip.setMaxVisibleItems(12)
        self.ed_ip.setToolTip(
            "开启「记住手机 IP」后，连过的 IP 会记在下拉列表里（最多 20 个，最近的在最前），\n"
            "点右侧箭头即可选择；也可以直接输入新的 IP。")
        line_ip = self.ed_ip.lineEdit()
        line_ip.setPlaceholderText("例如 192.168.1.23（点「自动发现」可自动填）")
        line_ip.returnPressed.connect(self._connect)
        row1.addWidget(self.ed_ip, 1)
        self.btn_discover = QPushButton("自动发现")
        self.btn_discover.setToolTip("在同一 WiFi 下扫描开了无线调试的手机，并自动填好 IP 和端口")
        self.btn_discover.clicked.connect(self._discover)
        row1.addWidget(self.btn_discover)
        self.btn_connect = QPushButton("连接")
        self.btn_connect.setObjectName("primaryBtn")
        self.btn_connect.setFixedWidth(96)
        self.btn_connect.setToolTip("连接端口默认 5555，一般不用改")
        self.btn_connect.clicked.connect(self._connect)
        row1.addWidget(self.btn_connect)
        g.addLayout(row1)

        self.lbl_step = QLabel("连接端口默认 5555，不需要改。连上后就可以去「投屏」页启动。")
        self.lbl_step.setObjectName("hint")
        self.lbl_step.setWordWrap(True)
        g.addWidget(self.lbl_step)

        # ---- 折叠：首次配对 ----
        self.btn_pair_toggle = self._make_toggle("首次连接这台电脑？需要手机上的配对码")
        self.btn_pair_toggle.toggled.connect(self._toggle_pair_box)
        g.addWidget(self.btn_pair_toggle)

        self.box_pair = QWidget()
        bp = QVBoxLayout(self.box_pair)
        bp.setContentsMargins(18, 2, 0, 2)
        bp.setSpacing(4)
        pair_hint = QLabel(
            "配对码 = 手机「无线调试 → 使用配对码配对设备」弹窗里的 6 位数字。"
            "它只用于第一次建立信任，输过一次后手机就记住这台电脑，以后不用再输。")
        pair_hint.setObjectName("hint")
        pair_hint.setWordWrap(True)
        bp.addWidget(pair_hint)
        row2 = QHBoxLayout()
        row2.addWidget(QLabel("配对码"))
        self.ed_code = QLineEdit()
        self.ed_code.setPlaceholderText("6 位数字，如 123456")
        self.ed_code.setFixedWidth(150)
        self.ed_code.returnPressed.connect(self._pair)
        row2.addWidget(self.ed_code)
        self.btn_pair = QPushButton("开始配对")
        self.btn_pair.setToolTip("配对成功后会自动填入 IP，接着点「连接」")
        self.btn_pair.clicked.connect(self._pair)
        row2.addWidget(self.btn_pair)
        row2.addStretch(1)
        bp.addLayout(row2)
        self.box_pair.setVisible(False)
        g.addWidget(self.box_pair)

        # ---- 折叠：高级 ----
        self.btn_adv_toggle = self._make_toggle("高级：端口 / 隐私")
        self.btn_adv_toggle.toggled.connect(self._toggle_adv_box)
        g.addWidget(self.btn_adv_toggle)

        self.box_adv = QWidget()
        ap = QVBoxLayout(self.box_adv)
        ap.setContentsMargins(18, 2, 0, 2)
        ap.setSpacing(5)
        row3 = QHBoxLayout()
        row3.addWidget(QLabel("连接端口"))
        self.ed_port = QLineEdit("5555")
        self.ed_port.setFixedWidth(80)
        self.ed_port.setToolTip("无线调试的「连接」端口，默认 5555")
        row3.addWidget(self.ed_port)
        row3.addSpacing(10)
        row3.addWidget(QLabel("配对端口"))
        self.ed_pair_port = QLineEdit()
        self.ed_pair_port.setPlaceholderText("自动识别，通常不用填")
        self.ed_pair_port.setFixedWidth(120)
        self.ed_pair_port.setToolTip("「使用配对码配对设备」弹窗里 IP 后面的那个端口，和 5555 不一样")
        row3.addWidget(self.ed_pair_port)
        row3.addStretch(1)
        ap.addLayout(row3)

        row4 = QHBoxLayout()
        self.cb_remember = QCheckBox("记住手机 IP（默认关闭；勾选后保存连过的 IP，可下拉选择）")
        self.cb_remember.setToolTip(
            "不勾选时：IP 只用一次，不写入硬盘、分享软件不会带出你的内网地址。\n"
            "勾选后：连过的 IP 会保存在下拉列表里（最多 20 个，最近的在最前），随时可选。")
        self.cb_remember.toggled.connect(self._on_remember_toggled)
        row4.addWidget(self.cb_remember)
        self.btn_clear_ip = QPushButton("清除已存 IP")
        self.btn_clear_ip.clicked.connect(self._clear_ip)
        row4.addWidget(self.btn_clear_ip)
        self.btn_disconnect = QPushButton("断开全部无线")
        self.btn_disconnect.clicked.connect(self._disconnect)
        row4.addWidget(self.btn_disconnect)
        row4.addStretch(1)
        ap.addLayout(row4)
        self.box_adv.setVisible(False)
        g.addWidget(self.box_adv)
        root.addWidget(gb)

        # ---- USB 转无线 ----
        gb_usb = QGroupBox("没有 WiFi？用数据线切到无线")
        u = QHBoxLayout(gb_usb)
        u.setContentsMargins(10, 6, 10, 8)
        self.cmb_usb = QComboBox()
        self.cmb_usb.setMinimumWidth(220)
        u.addWidget(self.cmb_usb, 1)
        self.btn_tcpip = QPushButton("用当前 USB 设备开启无线")
        self.btn_tcpip.setToolTip("先 USB 连一次并授权，再切到无线（需同网段）")
        self.btn_tcpip.clicked.connect(self._to_wireless)
        u.addWidget(self.btn_tcpip)
        root.addWidget(gb_usb)

        self.out = QPlainTextEdit()
        self.out.setReadOnly(True)
        self.out.setPlaceholderText("操作结果会显示在这里…")
        root.addWidget(self.out, 1)

        # 调试/截图用：SCB_WIFI_EXPAND=pair|adv|all 直接展开折叠区
        import os as _os
        expand = _os.environ.get("SCB_WIFI_EXPAND", "").lower()
        if expand in ("pair", "all"):
            self.btn_pair_toggle.setChecked(True)
        if expand in ("adv", "all"):
            self.btn_adv_toggle.setChecked(True)

    def _make_toggle(self, label: str) -> QPushButton:
        """造一个「展开/收起」小按钮，绑定到指定容器。"""
        btn = QPushButton()
        btn.setObjectName("linkBtn")
        btn.setCheckable(True)
        btn.setCursor(Qt.PointingHandCursor)
        btn.setProperty("label", label)
        btn.setText(f"▸ {label}")
        btn.toggled.connect(lambda on, b=btn, t=label: b.setText(("▾ " if on else "▸ ") + t))
        return btn

    def _toggle_pair_box(self, on: bool) -> None:
        self.box_pair.setVisible(on)

    def _toggle_adv_box(self, on: bool) -> None:
        self.box_adv.setVisible(on)

    # ---------- 辅助 ----------
    def set_usb_devices(self, devices) -> None:
        """把当前 USB 在线设备填进「切换无线」下拉框。"""
        cur = self.cmb_usb.currentData()
        self.cmb_usb.clear()
        for d in devices:
            if d.online and not d.wireless:
                self.cmb_usb.addItem(f"{d.serial}  {d.model}", d.serial)
        if cur:
            i = self.cmb_usb.findData(cur)
            if i >= 0:
                self.cmb_usb.setCurrentIndex(i)

    def set_last_ip(self, ip: str) -> None:
        """启动时恢复 IP 历史下拉，并默认填入最近用过的 IP（仅开启记住 IP 时）。"""
        self._reload_ip_history()
        if ip and self.win.cfg.remember_ip and not self.ed_ip.currentText().strip():
            self.ed_ip.setCurrentText(ip)

    # ---------- IP 历史下拉 ----------
    def _reload_ip_history(self, keep: str = "") -> None:
        """重建 IP 下拉历史（未开启「记住 IP」时列表为空，输入框文字保留）。"""
        cur = keep or self.ed_ip.currentText().strip()
        self.ed_ip.blockSignals(True)
        self.ed_ip.clear()          # 清空历史项（连带编辑框文字）
        if self.win.cfg.remember_ip:
            for ip in self.win.cfg.wireless_ips:
                self.ed_ip.addItem(ip)
        if cur:
            self.ed_ip.setCurrentText(cur)
        self.ed_ip.blockSignals(False)

    def _remember_ip_value(self, ip: str) -> None:
        """把用过的 IP 记入历史：仅「记住 IP」开启时生效，最近在前、去重、最多 20 个。"""
        ip = (ip or "").strip()
        if not ip:
            return
        cfg = self.win.cfg
        cfg.remember_ip = self._remember_ok()
        if not cfg.remember_ip:
            return
        ips = [x for x in cfg.wireless_ips if x and x != ip]
        ips.insert(0, ip)
        cfg.wireless_ips = ips[:MAX_REMEMBERED_IPS]
        cfg.last_wireless_ip = cfg.wireless_ips[0]
        self.win.save_config()
        self._reload_ip_history(keep=ip)

    def sync_remember(self, on: bool) -> None:
        """安全页切换「记住 IP」后同步本页复选框与下拉历史（不重复保存）。"""
        self.cb_remember.blockSignals(True)
        self.cb_remember.setChecked(on)
        self.cb_remember.blockSignals(False)
        self._reload_ip_history()

    # ---------- 隐私 ----------
    def _remember_ok(self) -> bool:
        return self.cb_remember.isChecked()

    def _save_ip(self, ip: str) -> None:
        """记录本次 IP（开启记住 IP 才记入历史）。"""
        self.win.cfg.remember_ip = self._remember_ok()
        if self._remember_ok():
            self._remember_ip_value(ip)
        else:
            self.win.cfg.wireless_ips = []
            self.win.cfg.last_wireless_ip = ""
            self.win.save_config()

    def _on_remember_toggled(self, on: bool) -> None:
        cfg = self.win.cfg
        cfg.remember_ip = on
        if not on:
            cfg.wireless_ips = []
            cfg.last_wireless_ip = ""
        self.win.save_config()
        self._reload_ip_history()   # 关：下拉历史清空但保留正在输入的文字
        self._log("已开启「记住手机 IP」：连过的 IP 会记入下拉列表" if on
                  else "已关闭「记住手机 IP」：地址历史已清空，不再写入硬盘")

    def note_connected_wireless(self, devices) -> None:
        """把当前在线的无线设备（ip:port）也补记进 IP 历史（仅「记住 IP」开启时）。"""
        cfg = self.win.cfg
        if not cfg.remember_ip:
            return
        ips: list[str] = []
        for d in devices:
            serial = str(getattr(d, "serial", "") or "")
            if not getattr(d, "online", False) or ":" not in serial:
                continue
            ip = serial.split(":", 1)[0].strip()
            if ip and ip not in ips:
                ips.append(ip)
        if not ips:
            return
        hist = list(cfg.wireless_ips)
        added = False
        for ip in ips:
            if ip not in hist:
                hist.append(ip)
                added = True
        if not added:
            return
        cfg.wireless_ips = hist[:MAX_REMEMBERED_IPS]
        cfg.last_wireless_ip = cfg.wireless_ips[0] if cfg.wireless_ips else ""
        self.win.save_config()
        self._reload_ip_history()

    def clear_saved_ips(self) -> None:
        """清空已保存的全部 IP 历史与输入框（无线页 / 安全页共用）。"""
        cfg = self.win.cfg
        cfg.wireless_ips = []
        cfg.last_wireless_ip = ""
        self.win.save_config()
        self.ed_ip.clear()

    def _clear_ip(self) -> None:
        self.clear_saved_ips()
        self._log("已清除保存的手机 IP 历史")

    def _log(self, text: str) -> None:
        self._append(text)
        log.info(text)

    def _append(self, text: str) -> None:
        self.out.appendPlainText(text)

    def _bg(self, fn, ok_msg: str = "") -> None:
        """在后台线程执行一段操作，把异常转成界面提示。"""
        def run() -> None:
            """后台线程体：执行一次无线相关操作（连接 / 配对 / 切换）。"""
            try:
                res = fn()
                msg = f"{ok_msg}\n{res}".strip() if ok_msg else str(res)
                self.logText.emit(msg)
            except Exception as exc:
                self.logText.emit(f"失败：{exc}")

        threading.Thread(target=run, daemon=True).start()

    # ---------- 动作 ----------
    def _discover(self) -> None:
        """后台执行 mDNS 扫描，不阻塞界面。"""
        adb = self.win.adb
        self.lbl_step.setText("正在扫描同一 WiFi 下的手机…")

        def job() -> None:
            """后台线程体：在工作线程里做耗时操作，结果通过信号回主线程。"""
            try:
                targets = adb.mdns_targets()
            except Exception:
                targets = []
            self.mdnsResult.emit(targets)

        threading.Thread(target=job, daemon=True).start()

    def _on_mdns(self, targets: list) -> None:
        """处理「自动发现」结果：回填 IP、连接端口与配对端口。"""
        if not targets:
            self.lbl_step.setText("没扫到手机：确认手机和电脑在同一 WiFi、"
                                  "并已打开「无线调试」，然后手动填 IP 点「连接」。")
            self._log("mDNS 未发现设备")
            return
        ip = targets[0].get("ip", "")
        connect = [t for t in targets if t.get("kind") == "connect"]
        pairing = [t for t in targets if t.get("kind") == "pairing"]
        if ip:
            self.ed_ip.setCurrentText(ip)
        if connect:
            self.ed_port.setText(connect[0]["port"])
        if pairing:
            self.ed_pair_port.setText(pairing[0]["port"])
            self.btn_pair_toggle.setChecked(True)
            self.lbl_step.setText(
                f"已找到手机 {ip}（配对端口 {pairing[0]['port']}）。"
                "第一次连这台电脑：打开手机弹窗里的配对码填进来点「开始配对」；"
                "连过的直接点「连接」。")
        else:
            self.lbl_step.setText(f"已找到手机 {ip}，直接点「连接」即可（无需配对码）。")
        self._log(f"发现 {len(targets)} 条 mDNS 服务：{ip}")

    def _one_click_wifi(self) -> None:
        """插线状态下一键开启无线调试：取 IP → tcpip → connect → 校验。"""
        usb = ""
        for dev in self.win.adb.devices():
            if dev.online and ":" not in dev.serial:
                usb = dev.serial
                break
        if not usb:
            self.lbl_wifi.setText("没找到 USB 设备：请先用数据线连接，并在手机上允许 USB 调试。")
            return

        self.btn_wifi_on.setEnabled(False)
        self.lbl_wifi.setText("正在读取机型与 WiFi 地址…")
        brand_choice = self.cmb_brand.currentText()
        adb = self.win.adb

        def job() -> None:
            """后台线程体：读机型 → 取 IP → 开 tcpip → 无线连接 → 校验。"""
            try:
                prof = adb.device_profile(usb)
                brand = self._guess_brand(prof)
                if self._is_harmony(prof):
                    log_event(log, "WIFI_ADB_SKIP", important=True,
                              reason="harmony_hdc", brand=brand, model=prof.get("model"))
                    self.wifiDone.emit(False, self._hint_harmony(prof))
                    return
                if brand_choice == "自动识别" and brand:
                    self.wifiDone.emit(False, f"__brand__{brand}")
                ip = adb.device_ip(usb)
                if not ip:
                    self.wifiDone.emit(False, self._hint_no_wifi(brand))
                    return
                adb.tcpip(usb, 5555)
                import time as _t
                _t.sleep(2.5)          # adbd 重启需要几秒
                adb.connect(ip, 5555)
                _t.sleep(1.0)
                ok = any(d.serial == f"{ip}:5555" and d.online for d in adb.devices())
                if ok:
                    log_event(log, "WIFI_ADB_ON", important=True, ip=ip, brand=brand,
                              model=prof.get("model"))
                    self.wifiDone.emit(True, f"已连上 {ip}:5555，可以拔掉数据线了。")
                else:
                    self.wifiDone.emit(False, self._hint_failed(brand, ip))
            except Exception as exc:
                self.wifiDone.emit(False, f"开启失败：{exc}")

        threading.Thread(target=job, daemon=True).start()

    @staticmethod
    def _guess_brand(prof: dict) -> str:
        """从品牌字段猜品牌，用于自动选中与给针对性提示。"""
        raw = " ".join(str(prof.get(k, "")) for k in ("brand", "manufacturer", "model")).lower()
        if "honor" in raw:
            return "荣耀"
        if "huawei" in raw:
            return "华为"
        if "vivo" in raw or "iqoo" in raw:
            return "vivo"
        if "oppo" in raw or "oneplus" in raw or "realme" in raw:
            return "OPPO"
        if "xiaomi" in raw or "redmi" in raw or "poco" in raw:
            return "小米"
        return "其他"

    @staticmethod
    def _hint_no_wifi(brand: str) -> str:
        return {
            "华为": "没取到 WiFi 地址：请确认已连 WiFi（不要用流量），并在开发者选项里允许「仅充电时 ADB 调试」。",
            "荣耀": "没取到 WiFi 地址：请确认已连 WiFi；MagicOS 需在开发者选项开启「仅充电时允许调试」。",
            "vivo": "没取到 WiFi 地址：请确认已连 WiFi（OriginOS 关闭移动数据再试）。",
            "OPPO": "没取到 WiFi 地址：请确认已连 WiFi；ColorOS 需关闭「权限监控」。",
            "小米": "没取到 WiFi 地址：请确认已连 WiFi，并开启「USB 调试(安全设置)」。",
        }.get(brand, "没取到 WiFi 地址：请确认手机已连上 WiFi（不能是流量）。")

    @staticmethod
    def _is_harmony(prof: dict) -> bool:
        """判断是不是鸿蒙：有 emui/harmony 版本号，或品牌是华为且系统版本 >= 4。

        注意：鸿蒙 4+ 的「无线调试」是 hdc，不是 adb；scrcpy 只认 adb，
        所以这类机器无线投屏是走不通的，只能 USB。
        """
        raw = " ".join(str(prof.get(k, "")) for k in ("emui", "harmony", "magic")).lower()
        if "harmony" in raw or "emotion" in raw:
            return True
        brand = str(prof.get("brand", "")).lower()
        return brand in ("huawei", "honor") and bool(prof.get("emui"))

    @staticmethod
    def _hint_harmony(prof: dict) -> str:
        """鸿蒙的准确说法：无线调试是 hdc，不是 adb，投屏只能用数据线。"""
        ver = prof.get("emui") or prof.get("harmony") or "鸿蒙"
        hdc = ""
        try:
            import shutil
            from pathlib import Path as _P
            hdc = shutil.which("hdc") or ""
            if not hdc:
                for base in (r"C:\Program Files\Huawei\DevEco Studio\sdk",
                             r"C:\Program Files\Huawei\DevEco Studio"):
                    hit = list(_P(base).rglob("hdc.exe"))[:1] if _P(base).exists() else []
                    if hit:
                        hdc = str(hit[0])
                        break
        except Exception:
            hdc = ""
        tail = (f"本机已找到 hdc：{hdc}；它只用于鸿蒙开发调试（hdc pair / hdc tconn），"
                "不能用来投屏。" if hdc else
                "本机未安装 hdc（DevEco Studio 自带），如需鸿蒙开发调试请装 DevEco。")
        return (f"这台是鸿蒙（{ver}）：无线调试走的是 hdc，不是 adb，"
                "adb tcpip 5555 被系统屏蔽，所以无线投屏连不上。"
                f"请改用数据线投屏。{tail}")

    @staticmethod
    def _hint_failed(brand: str, ip: str) -> str:
        return {
            "华为": f"已开启 tcpip，但连不上 {ip}:5555。若系统是鸿蒙，无线调试走 hdc，请直接用数据线。",
            "荣耀": f"已开启 tcpip，但连不上 {ip}:5555。MagicOS 建议用「无线调试 → 配对码」；鸿蒙机型请用数据线。",
            "vivo": f"已开启 tcpip，但连不上 {ip}:5555。OriginOS 高版本会限制，请用「无线调试 → 使用配对码」。",
            "OPPO": f"已开启 tcpip，但连不上 {ip}:5555。请关闭「权限监控」后重试，或改用配对码方式。",
            "小米": f"已开启 tcpip，但连不上 {ip}:5555。请开启「USB 调试(安全设置)」（需登录小米账号、插 SIM）。",
        }.get(brand, f"已开启 tcpip，但连不上 {ip}:5555。可改用手机「无线调试 → 配对码」方式。")

    def _on_wifi_done(self, ok: bool, message: str) -> None:
        """一键开启的结果回到界面：按钮复位、提示、成功则回填 IP。"""
        self.btn_wifi_on.setEnabled(True)
        if message.startswith("__brand__"):
            self.cmb_brand.setCurrentText(message.replace("__brand__", ""))
            return
        self.lbl_wifi.setText(message)
        if ok:
            ip = message.split("已连上 ")[-1].split(":")[0]
            self.ed_ip.setCurrentText(ip)
            self._remember_ip_value(ip)     # 「记住 IP」开启时记入历史
            self.refreshRequested.emit()

    def _pair(self) -> None:
        """用配对端口 + 配对码完成首次配对。"""
        ip = self.ed_ip.currentText().strip()
        port = self.ed_pair_port.text().strip()
        code = self.ed_code.text().strip()
        if not ip:
            self._log("请先填手机 IP（可点「自动发现」）。")
            return
        if not port:
            self.lbl_step.setText("没有拿到配对端口：请点「自动发现」，"
                                  "或在「高级」里填手机弹窗中 IP 后面的端口（不是 5555）。")
            self._log("缺少配对端口")
            return
        if len(code) != 6 or not code.isdigit():
            self._log("配对码是手机弹窗里的 6 位数字，请检查。")
            return
        adb = self.win.adb
        self._bg(lambda: adb.pair(ip, port, code), "配对结果：")
        self._save_ip(ip)
        self.lbl_step.setText("正在配对…成功后点「连接」。")

    def _connect(self) -> None:
        """连接指定 IP:端口，成功后刷新设备列表。"""
        ip = self.ed_ip.currentText().strip()
        port = self.ed_port.text().strip() or "5555"
        if not ip:
            self._log("请先填手机 IP（可点「自动发现」）。")
            return
        adb = self.win.adb
        self._save_ip(ip)              # 主线程记入历史 / 刷新下拉
        self.lbl_step.setText(f"正在连接 {ip}:{port} …")

        def job():
            """后台线程体：在工作线程里做耗时操作，结果通过信号回主线程。"""
            try:
                res = adb.connect(ip, port)
                text = str(res).lower()
                log_event(log, "DEVICE_CONNECT", important=True,
                          ip=ip, port=port, ok=("connected" in text or "already" in text),
                          result=str(res).strip()[:120])
            finally:
                self.refreshRequested.emit()   # 等 connect 真正结束再刷新，列表立刻出现
            return res

        self._bg(job, "连接结果：")

    def _disconnect(self) -> None:
        """断开该无线设备并从列表移除。"""
        adb = self.win.adb

        def job():
            """后台线程体：在工作线程里做耗时操作，结果通过信号回主线程。"""
            try:
                log_event(log, "DEVICE_DISCONNECT", important=True)
                return adb.disconnect()
            finally:
                self.refreshRequested.emit()

        self._bg(job, "断开结果：")

    def _to_wireless(self) -> None:
        """把 USB 设备切到无线：开 tcpip、读手机 IP、断开 USB、重新连接。"""
        serial = self.cmb_usb.currentData()
        if not serial:
            self._log("没有可用的 USB 设备，请先插线并授权。")
            return
        adb = self.win.adb
        remember = self._remember_ok()

        def job():
            """后台线程体：在工作线程里做耗时操作，结果通过信号回主线程。"""
            out = []
            try:
                out.append(adb.tcpip(serial, 5555).strip())
                log_event(log, "DEVICE_TO_WIRELESS", important=True,
                          serial=serial, port=5555)
                ip = adb.device_ip(serial)
                if ip:
                    self.ipDiscovered.emit(ip)
                    if remember:
                        self.ipRemembered.emit(ip)   # 信号回主线程记入历史下拉
                    out.append(f"手机 IP：{ip}")
                    out.append(adb.connect(ip, 5555).strip())
                else:
                    out.append("未能读取手机 IP，请手动填写后点「连接」。")
            finally:
                self.refreshRequested.emit()
            return "\n".join(out)

        self._bg(job, "切换无线：")
