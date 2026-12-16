"""安全与隐私页：日志脱敏、IP 记忆开关、一键清理、分享前检查。"""
from __future__ import annotations

import logging
import re
import shutil
from pathlib import Path

from PySide6.QtWidgets import (
    QCheckBox, QFileDialog, QGroupBox, QHBoxLayout, QLabel, QMessageBox,
    QPlainTextEdit, QPushButton, QVBoxLayout, QWidget,
)

from ... import paths
from ...config import AppConfig
from ...logging_setup import clear_logs, log_stats, set_redaction
from ..tray import TrayController

log = logging.getLogger("ui.security")

_IP_HINT = re.compile(r"\b(?:\d{1,3}\.){3}\d{1,3}\b")

SECURITY_TEXT = """\
【这个工具会碰哪些数据】
· 只在本机运行，ADB 默认只监听 127.0.0.1:5037，不会把手机暴露到公网。
· 不联网、不上传任何内容；没有账号、没有统计上报。
· 所有配置/日志/截图/录像只存在本机：%LOCALAPPDATA%\\ScrcpyToolbox

【默认已经做的保护】
· 不记住手机 IP：无线地址只在当次输入，不写进配置文件。
· 日志脱敏：写入硬盘的日志把 IP、无线序列号、用户名替换成 ***。
· 不保存无线设备序列号（形如 192.168.x.x:5555），只保存 USB 设备。

【分享给别人时】
· exe 本身不含任何个人信息，直接发即可。
· 不要连同 %LOCALAPPDATA%\\ScrcpyToolbox 一起发（里面有日志/截图/录像）。
· 用下面的「生成干净分享包」只会复制 exe 和说明文件。

【日常安全建议】
· 无线调试用完就关：手机会保持 5555 端口开放，同网段设备可能尝试连接。
· 配对码只用一次，不要截图外发。
· 公共 WiFi（酒店/咖啡厅）不建议开无线调试，优先用数据线。
· 不要把「USB 调试(安全设置)」长期开着给不信任的电脑授权。

【怀疑泄露怎么办】
· 点「清除手机 IP」「清空日志」；
· 手机上：开发者选项 → 撤销 USB 调试授权 → 关闭无线调试；
· 修改手机锁屏密码/指纹不会受影响，无需重装系统。
"""


class SecurityPage(QWidget):
    def __init__(self, win, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.win = win
        self.setObjectName("pageBody")
        self._build_ui()
        self._sync_from_cfg()

    # ---------------- UI ----------------
    def _build_ui(self) -> None:
        """搭安全页：窗口行为、隐私开关、一键清理、分享与安全说明。"""
        root = QVBoxLayout(self)
        root.setContentsMargins(12, 10, 12, 10)
        root.setSpacing(8)

        title = QLabel("安全与隐私")
        title.setObjectName("pageTitle")
        root.addWidget(title)


        gb_privacy = QGroupBox("隐私设置")
        p = QVBoxLayout(gb_privacy)
        p.setContentsMargins(10, 6, 10, 8)
        p.setSpacing(4)
        self.cb_remember = QCheckBox("记住手机 IP（默认关闭；勾选后才会写进配置文件）")
        self.cb_remember.setToolTip("不勾选时，无线地址只在当次使用，关闭软件即忘")
        self.cb_remember.toggled.connect(self._on_remember)
        p.addWidget(self.cb_remember)
        root.addWidget(gb_privacy)

        gb_clean = QGroupBox("一键清理")
        c = QHBoxLayout(gb_clean)
        c.setContentsMargins(10, 6, 10, 8)
        c.setSpacing(6)
        self.btn_clear_ip = QPushButton("清除手机 IP")
        self.btn_clear_ip.clicked.connect(self._clear_ip)
        c.addWidget(self.btn_clear_ip)
        self.btn_clear_logs = QPushButton("清空日志")
        self.btn_clear_logs.clicked.connect(self._clear_logs)
        c.addWidget(self.btn_clear_logs)
        self.btn_clear_cache = QPushButton("清除缓存")
        self.btn_clear_cache.clicked.connect(self._clear_cache)
        c.addWidget(self.btn_clear_cache)
        self.btn_reset = QPushButton("恢复默认设置")
        self.btn_reset.clicked.connect(self._reset_all)
        c.addWidget(self.btn_reset)
        c.addStretch(1)
        root.addWidget(gb_clean)

        # 日志保留策略：普通 7 天、重要 30 天，过期自动删除
        self.lbl_logs = QLabel()
        self.lbl_logs.setObjectName("hint")
        self.lbl_logs.setWordWrap(True)
        root.addWidget(self.lbl_logs)
        self._refresh_log_label()

        gb_share = QGroupBox("分享给别人")
        s = QVBoxLayout(gb_share)
        s.setContentsMargins(10, 6, 10, 8)
        s.setSpacing(6)
        tip = QLabel("exe 本身不含任何个人信息。选一个文件夹，会生成"
                     "「Scrcpy工具箱-分享版」子目录，里面只有程序本体、说明文件，"
                     "不带配置、日志、截图、录像。")
        tip.setObjectName("hint")
        tip.setWordWrap(True)
        s.addWidget(tip)
        row = QHBoxLayout()
        self.btn_export = QPushButton("生成干净分享包")
        self.btn_export.setObjectName("accentBtn")
        self.btn_export.clicked.connect(self._export_share)
        row.addWidget(self.btn_export)
        self.btn_scan = QPushButton("检查本机残留")
        self.btn_scan.setToolTip("列出配置/日志/素材里可能含 IP 或设备号的文件")
        self.btn_scan.clicked.connect(self._scan)
        row.addWidget(self.btn_scan)
        row.addStretch(1)
        s.addLayout(row)
        root.addWidget(gb_share)

        gb_info = QGroupBox("安全说明")
        i = QVBoxLayout(gb_info)
        i.setContentsMargins(8, 6, 8, 8)
        self.txt = QPlainTextEdit()
        self.txt.setReadOnly(True)
        self.txt.setPlainText(SECURITY_TEXT.replace("%LOCALAPPDATA%", "%LOCALAPPDATA%"))
        i.addWidget(self.txt)
        root.addWidget(gb_info, 1)

    # ---------------- 状态同步 ----------------
    def _refresh_log_label(self) -> None:
        """显示日志占用与自动清理策略，让用户知道不会无限增长。"""
        try:
            st = log_stats(self.win.logs_dir)
            mb = st["bytes"] / 1024 / 1024
            self.lbl_logs.setText(
                f"日志：当前 {st['files']} 个文件、共 {mb:.1f} MB；"
                f"普通日志保留 {st['app_days']} 天、重要日志（连接/投屏/错误）保留 "
                f"{st['important_days']} 天，过期自动删除。")
        except Exception:
            self.lbl_logs.setText("日志：普通保留 7 天、重要保留 30 天，过期自动删除。")

    def _sync_from_cfg(self) -> None:
        """把配置回填到各勾选框（屏蔽信号，避免误触发保存）。"""
        cfg = self.win.cfg
        for cb, val in ((self.cb_remember, cfg.remember_ip),
                        ):
            cb.blockSignals(True)
            cb.setChecked(bool(val))
            cb.blockSignals(False)

    def _on_tray(self, on: bool) -> None:
        """切换「关闭时最小化到托盘」。立即存盘，无需重启。"""
        if on and not TrayController.available():
            self.cb_tray.blockSignals(True)
            self.cb_tray.setChecked(False)
            self.cb_tray.blockSignals(False)
            self.win.notify.emit("当前系统不支持托盘图标，无法启用该功能")
            return
        self.win.cfg.minimize_to_tray = on
        self.win.save_config()
        self.win.notify.emit("已设置：点 X " + ("最小化到托盘" if on else "直接退出程序"))

    def _on_redact(self, on: bool) -> None:
        self.win.cfg.redact_logs = on
        set_redaction(on)
        self.win.save_config()
        self.win.notify.emit("日志脱敏已开启" if on else "日志脱敏已关闭（日志将记录完整地址）")

    def _on_remember(self, on: bool) -> None:
        """切换「记住手机 IP」；关闭时立即抹掉已存地址。"""
        self.win.cfg.remember_ip = on
        if not on:
            self.win.cfg.last_wireless_ip = ""
        self.win.save_config()
        self.win.pages_wireless.cb_remember.blockSignals(True)
        self.win.pages_wireless.cb_remember.setChecked(on)
        self.win.pages_wireless.cb_remember.blockSignals(False)
        self.win.notify.emit("已允许记住手机 IP" if on else "已关闭记忆，IP 不再写入硬盘")

    # ---------------- 清理 ----------------
    def _clear_ip(self) -> None:
        self.win.cfg.last_wireless_ip = ""
        self.win.save_config()
        self.win.pages_wireless.ed_ip.clear()
        self.win.notify.emit("已清除保存的手机 IP")

    def _clear_logs(self) -> None:
        n = clear_logs(self.win.logs_dir)
        self.win.notify.emit(f"已清空 {n} 个日志文件")

    def _clear_cache(self) -> None:
        """清空缓存目录。"""
        n = 0
        for p in Path(self.win.cache_dir).glob("*"):
            try:
                if p.is_file():
                    p.unlink()
                    n += 1
            except OSError:
                pass
        self.win.notify.emit(f"已清除 {n} 个缓存文件")

    def _reset_all(self) -> None:
        """恢复默认设置（保留内核路径），重启后完全生效。"""
        ok = QMessageBox.question(
            self, "恢复默认设置",
            "将清除所有界面设置、记住的 IP 与设备记录（不影响已保存的截图/录像）。\n"
            "恢复后需要重新启动程序。是否继续？")
        if ok != QMessageBox.Yes:
            return
        keeps = (self.win.cfg.kernel_dir, self.win.cfg.adb_path)
        fresh = AppConfig(kernel_dir=keeps[0], adb_path=keeps[1])
        self.win.cfg = fresh
        self.win.save_config()
        set_redaction(fresh.redact_logs)
        self._refresh_log_label()
        self._sync_from_cfg()
        self.win.notify.emit("已恢复默认设置，重启后完全生效")

    # ---------------- 分享 ----------------
    def _export_share(self) -> None:
        """导出干净分享包：只复制 exe 与说明，不带配置和日志。"""
        target = QFileDialog.getExistingDirectory(self, "选择分享包存放位置")
        if not target:
            return
        dest = Path(target) / "Scrcpy工具箱-分享版"
        try:
            dest.mkdir(parents=True, exist_ok=True)
        except OSError as exc:
            QMessageBox.warning(self, "无法创建目录", str(exc))
            return
        app_dir = paths.app_dir()
        copied: list[str] = []
        for name in ("Scrcpy工具箱.exe", "Scrcpy工具箱-全内置.exe", "README.txt"):
            src = app_dir / name
            if src.exists():
                try:
                    shutil.copy2(src, dest / name)
                    copied.append(name)
                except OSError as exc:
                    log.warning("复制失败 %s: %s", name, exc)
        if not copied:
            QMessageBox.warning(self, "没有可复制的文件",
                                f"未在 {app_dir} 找到程序本体，请在安装目录里运行本工具。")
            return
        QMessageBox.information(
            self, "分享包已生成",
            f"位置：{dest}\n\n包含：\n  " + "\n  ".join(copied) +
            "\n\n该目录不含配置文件、日志、截图与录像，可以放心发给别人。")

    def _scan(self) -> None:
        """扫描本机残留（配置 / 日志 / 素材），用于「干净分享包」前的提示。"""
        report: list[str] = []
        cfg_path = Path(self.win.data_dir) / "config.ini"
        if cfg_path.exists():
            try:
                text = cfg_path.read_text(encoding="utf-8", errors="replace")
                ips = set(_IP_HINT.findall(text))
                if ips:
                    report.append(f"config.ini：仍记录着 {len(ips)} 个 IP（可在无线页/本页清除）")
                else:
                    report.append("config.ini：未发现 IP")
            except OSError:
                report.append("config.ini：读取失败")
        logs = list(Path(self.win.logs_dir).glob("*.log*"))
        if logs:
            hit = 0
            for p in logs:
                try:
                    if _IP_HINT.search(p.read_text(encoding="utf-8", errors="replace")):
                        hit += 1
                except OSError:
                    pass
            report.append(f"日志：{len(logs)} 个文件，其中 {hit} 个含 IP（已脱敏的历史文件不会含）")
        shots = list(Path(self.win.shots_dir).rglob("*.png"))
        recs = list(Path(self.win.records_dir).rglob("*.mp4"))
        if shots or recs:
            report.append(f"素材：{len(shots)} 张截图 / {len(recs)} 段录像"
                          "（截图可能含手机画面，分享前请勿一并发送）")
        report.append(f"数据目录：{self.win.data_dir}（分享时不要包含此目录）")
        QMessageBox.information(self, "本机残留检查", "\n".join(report))
