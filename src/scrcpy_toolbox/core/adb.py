"""ADB 服务层：设备枚举、无线配对、shell 注入等。"""
from __future__ import annotations

import os
import shutil
import subprocess
import threading
from dataclasses import dataclass
from pathlib import Path

CREATE_NO_WINDOW = 0x08000000 if os.name == "nt" else 0


def parse_mdns_services(lines: list[str]) -> list[dict]:
    """解析 `adb mdns services` 的行：名字 + 服务类型 + ip:port。"""
    out: list[dict] = []
    for raw in lines:
        parts = raw.split()
        if len(parts) < 3:
            continue
        svc = parts[1].lower()
        host, _, port = parts[2].rpartition(":")
        if not host or not port.isdigit():
            continue
        kind = "pairing" if "pairing" in svc else ("connect" if "connect" in svc else "other")
        out.append({"kind": kind, "ip": host, "port": port, "name": parts[0]})
    return out


class AdbError(RuntimeError):
    def __init__(self, args: list[str], code: int, stderr: str) -> None:
        self.args_list = args
        self.code = code
        self.stderr = (stderr or "").strip()
        super().__init__(f"adb {' '.join(args)} 失败(code={code}): {self.stderr}")


@dataclass
class Device:
    serial: str
    state: str = "device"
    model: str = ""
    product: str = ""
    transport_id: str = ""

    @property
    def online(self) -> bool:
        """设备是否处于可用状态（device，而不是 offline / unauthorized）。"""
        return self.state == "device"

    @property
    def wireless(self) -> bool:
        """该设备是否走无线连接（序列号里带冒号的即为无线）。"""
        return ":" in self.serial

    @property
    def display(self) -> str:
        """界面显示名：优先机型，其次序列号。"""
        name = self.model or self.product or "未知机型"
        link = "无线" if self.wireless else "USB"
        extra = "" if self.online else f"  [{self.state}]"
        return f"{self.serial}    {name}    {link}{extra}"


class AdbClient:
    def __init__(self, adb_path: Path | str, server_port: int | None = None) -> None:
        self.adb_path = Path(adb_path)
        self.server_port = server_port
        self._lock = threading.Lock()

    # ---------- 基础 ----------
    @property
    def available(self) -> bool:
        """adb 可执行文件是否存在且能正常应答。"""
        return self.adb_path.exists()

    def _env(self) -> dict[str, str]:
        env = os.environ.copy()
        if self.server_port:
            env["ANDROID_ADB_SERVER_PORT"] = str(self.server_port)
        return env

    def _run(self, *args: str, timeout: float = 20.0, binary: bool = False):
        """执行一次 adb 命令：统一超时、隐藏控制台窗口、失败时包装成 AdbError。"""
        if not self.available:
            raise AdbError(list(args), -1, f"未找到 adb: {self.adb_path}")
        cmd = [str(self.adb_path), *args]
        with self._lock:
            proc = subprocess.run(
                cmd,
                capture_output=True,
                timeout=timeout,
                creationflags=CREATE_NO_WINDOW,
                env=self._env(),
            )
        if binary:
            return proc
        out = proc.stdout.decode("utf-8", "replace")
        err = proc.stderr.decode("utf-8", "replace")
        if proc.returncode != 0:
            raise AdbError(list(args), proc.returncode, err or out)
        return out

    # ---------- 服务 ----------
    def version(self) -> tuple[str, str]:
        """读取 adb 版本号；调用失败返回空字符串。"""
        try:
            out = self._run("version", timeout=8)
        except Exception:
            return ("", "")
        ver = sdk = ""
        for line in out.splitlines():
            if line.startswith("Android Debug Bridge version"):
                ver = line.split()[-1]
            elif line.startswith("Version "):
                sdk = line.split()[-1]
        return (ver, sdk)

    def start_server(self) -> None:
        """启动 adb 后台服务（已启动时是幂等的）。"""
        self._run("start-server", timeout=15)

    def kill_server(self) -> None:
        """关闭 adb 后台服务，释放 5037 端口与可执行文件占用。"""
        try:
            self._run("kill-server", timeout=10)
        except Exception:
            pass

    # ---------- 设备 ----------
    @staticmethod
    def _parse_device_line(line: str) -> Device | None:
        """解析 `adb devices -l` 的一行，得到序列号、状态与机型。"""
        line = line.strip()
        if not line or line.startswith("List of devices") or line.startswith("*"):
            return None
        parts = line.split()
        if len(parts) < 2:
            return None
        dev = Device(serial=parts[0], state=parts[1])
        for token in parts[2:]:
            if ":" in token:
                k, v = token.split(":", 1)
                if k == "model":
                    dev.model = v
                elif k == "product":
                    dev.product = v
                elif k == "transport_id":
                    dev.transport_id = v
        return dev

    def devices(self, long: bool = True) -> list[Device]:
        """列出设备；long=True 时附带型号等详细信息。"""
        out = self._run("devices", "-l", timeout=15) if long else self._run("devices", timeout=15)
        result: list[Device] = []
        for line in out.splitlines():
            dev = self._parse_device_line(line)
            if dev:
                result.append(dev)
        return result

    def track_devices(self, stop_event: threading.Event | None = None):
        """事件驱动监听设备变化（yield list[Device]）。

        注意：必须带 `-l`。Windows 版 adb 的 `track-devices`（不带 -l）实测不输出
        任何字节，进程会一直挂着不返回，导致上层永远拿不到事件。
        """
        cmd = [str(self.adb_path), "track-devices", "-l"]
        proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                creationflags=CREATE_NO_WINDOW, env=self._env())
        try:
            stream = proc.stdout
            assert stream is not None
            while not (stop_event and stop_event.is_set()):
                head = stream.read(4)
                if not head or len(head) < 4:
                    break
                try:
                    size = int(head.decode("ascii", "replace"), 16)
                except ValueError:
                    break
                payload = stream.read(size).decode("utf-8", "replace")
                devs = [d for d in (self._parse_device_line(ln) for ln in payload.splitlines()) if d]
                yield devs
        finally:
            try:
                proc.kill()
            except Exception:
                pass
            try:
                proc.wait(timeout=2)
            except Exception:
                pass

    # ---------- 无线 ----------
    def pair(self, host: str, port: int | str, code: str) -> str:
        """无线调试配对（首次连接必需，端口取自手机配对弹窗）。"""
        return self._run("pair", f"{host}:{port}", str(code), timeout=60)

    def connect(self, host: str, port: int | str = 5555) -> str:
        """连接无线设备（主机 + 端口）。"""
        return self._run("connect", f"{host}:{port}", timeout=40)

    def disconnect(self, host: str | None = None) -> str:
        """断开指定的无线设备。"""
        if host:
            return self._run("disconnect", host, timeout=20)
        return self._run("disconnect", timeout=20)

    def tcpip(self, serial: str, port: int = 5555) -> str:
        """让设备在指定端口开启 TCP 调试，拔线后仍可无线连接。"""
        return self._run("-s", serial, "tcpip", str(port), timeout=25)

    def mdns_services(self) -> list[str]:
        """查询 mDNS 广播的无线调试服务，用于「自动发现」。"""
        try:
            out = self._run("mdns", "services", timeout=12)
        except Exception:
            return []
        return [ln.strip() for ln in out.splitlines() if "_adb-tls" in ln or "_adb." in ln]

    def mdns_targets(self) -> list[dict]:
        """把 mDNS 服务列表解析成 [{kind, ip, port, name}]。"""
        return parse_mdns_services(self.mdns_services())

    def can_inject_input(self, serial: str) -> bool:
        """检查是否允许模拟输入（控制手机）。

        Android 12+ / 澎湃 OS 4 起，注入事件需要「USB 调试（安全设置）」；
        没开的话表现就是"有画面、点了没反应"，这里主动探一次。
        """
        try:
            out = self._run("-s", serial, "shell", "input keyevent 0", timeout=15)
        except Exception:
            return False
        low = (out or "").lower()
        if "inject_events" in low or "securityexception" in low:
            return False
        return True

    def device_profile(self, serial: str) -> dict:
        """读机型的品牌/型号/系统版本，用于「一键开启无线调试」的品牌判断与提示。"""
        keys = {
            "brand": "ro.product.brand",
            "manufacturer": "ro.product.manufacturer",
            "model": "ro.product.model",
            "release": "ro.build.version.release",
            "sdk": "ro.build.version.sdk",
            "emui": "ro.build.version.emui",
            "harmony": "hw_sc.build.platform.version",
            "magic": "ro.build.version.magic",
        }
        out: dict = {}
        for name, prop in keys.items():
            try:
                out[name] = self.shell(serial, "getprop", prop).strip()
            except Exception:
                out[name] = ""
        return out

    def device_ip(self, serial: str) -> str:
        """取手机的 WiFi 地址。

        ⚠️ 不能直接取 `ip route` 里第一条带 src 的路由：手机同时开着移动数据时，
        第一条往往是 `rmnet_data4 ... src 10.42.23.65`，会把 4G 的内网地址当成
        WiFi IP 存进配置，下次预填这个地址必然连不上。
        正确做法：用 `ip route get` 看去 1.1.1.1 实际走哪个网卡，只认 wlan0 的 src。
        """
        try:
            out = self.shell(serial, "ip", "route", "get", "1.1.1.1")
            ip = self._src_of(out, "wlan0")
            if ip:
                return ip
        except Exception:
            pass
        try:
            out = self.shell(serial, "ip", "route")
            return self._src_of(out, "wlan0")
        except Exception:
            return ""

    @staticmethod
    def _src_of(text: str, prefer_iface: str = "") -> str:
        """从 ip route 输出里取 src 地址；优先 prefer_iface 那条。"""
        fallback = ""
        for line in text.splitlines():
            parts = line.split()
            if "src" not in parts:
                continue
            i = parts.index("src")
            if i + 1 >= len(parts):
                continue
            src = parts[i + 1].strip()
            if not src or "/" in src:
                continue
            if prefer_iface and f"dev {prefer_iface}" in line:
                return src
            fallback = fallback or src
        return fallback

    # ---------- 设备信息 ----------
    def getprop(self, serial: str, key: str) -> str:
        """读取设备属性（getprop 的键值对）。"""
        try:
            return self.shell(serial, "getprop", key).strip()
        except Exception:
            return ""

    def sdk_level(self, serial: str) -> int:
        """读取 Android API 级别，用于判断系统能力。"""
        raw = self.getprop(serial, "ro.build.version.sdk")
        try:
            return int(raw)
        except ValueError:
            return 0

    def wm_size(self, serial: str) -> tuple[int, int]:
        """读取设备屏幕分辨率（wm size）。"""
        try:
            out = self.shell(serial, "wm", "size")
        except Exception:
            return (0, 0)
        override = physical = (0, 0)
        for line in out.splitlines():
            line = line.strip()
            if line.startswith("Override size:"):
                override = self._parse_size(line.split(":", 1)[1])
            elif line.startswith("Physical size:"):
                physical = self._parse_size(line.split(":", 1)[1])
        return override if override != (0, 0) else physical

    @staticmethod
    def _parse_size(text: str) -> tuple[int, int]:
        """把 `wm size` 的输出解析成 (宽, 高)。"""
        text = text.strip().lower().replace(" ", "")
        if "x" not in text:
            return (0, 0)
        a, b = text.split("x", 1)
        try:
            return (int(a), int(b))
        except ValueError:
            return (0, 0)

    # ---------- 命令 ----------
    def shell(self, serial: str, *cmd: str, timeout: float = 15.0) -> str:
        """在设备上执行 shell 命令并返回标准输出。"""
        return self._run("-s", serial, "shell", *cmd, timeout=timeout)

    def battery_info(self, serial: str) -> dict:
        """读电池：电量 / 状态 / 电压 / 温度 / 电流；能算就算出充电功率(W)。

        电流不走 /sys（Android 14+ 对 shell 限权），改用 `cmd battery get current_now`
        （单位 µA，实测小米充电时为负值，这里统一取绝对值）。
        """
        import re
        info: dict = {}
        try:
            out = self.shell(serial, "dumpsys battery", timeout=10)
        except Exception:
            return info
        pats = {
            "level": r"^\s*level:\s*(\d+)",
            "status": r"^\s*status:\s*(\d+)",
            "voltage_mv": r"^\s*voltage:\s*(\d+)",
            "temperature": r"^\s*temperature:\s*(-?\d+)",
        }
        for key, pat in pats.items():
            m = re.search(pat, out or "", re.M)
            if m:
                info[key] = int(m.group(1))
        if "temperature" in info:
            info["temp_c"] = info.pop("temperature") / 10.0
        info["charging"] = info.get("status") in (2, 5)     # 2=充电中 5=已充满
        try:
            raw = self.shell(serial, "cmd battery get current_now", timeout=10)
            m = re.search(r"(-?\d+)", raw or "")
            if m:
                ua = int(m.group(1))
                info["current_ma"] = round(abs(ua) / 1000.0, 1)
                if info["charging"] and info.get("voltage_mv"):
                    info["power_w"] = round(abs(ua) / 1e6 * info["voltage_mv"] / 1000.0, 2)
        except Exception:
            pass
        return info

    def media_volume(self, serial: str) -> tuple[int, int]:
        """读媒体音量：返回 (当前值, 最大值)；读不到返回 (-1, -1)。"""
        import re
        try:
            out = self.shell(serial, "cmd", "media_session", "volume", "--stream", "3", "--get")
        except Exception:
            return (-1, -1)
        m = re.search(r"volume is (\d+) in range \[0\.\.(\d+)\]", out or "")
        return (int(m.group(1)), int(m.group(2))) if m else (-1, -1)

    def set_media_volume(self, serial: str, level: int) -> None:
        """把媒体音量设到 level（0..最大值）。

        Android 17 / 澎湃 OS 4 上 `cmd media_session volume --set` 读回不变化（不生效），
        改用 `input keyevent 24/25` 步进（实测每步 10，150 档共 15 格）。
        """
        import time as _t
        cur, mx = self.media_volume(serial)
        if cur < 0 or mx <= 0:
            return
        step = max(1, round(mx / 15))
        target = max(0, min(mx, int(level)))
        n = round((target - cur) / step)
        if n == 0:
            return
        code = "24" if n > 0 else "25"
        left = abs(n)
        while left > 0:
            k = min(left, 8)
            try:
                self.shell(serial, "input", "keyevent", *([code] * k), timeout=20)
            except Exception:
                break
            left -= k
            _t.sleep(0.06)

    def is_media_playing(self, serial: str) -> bool:
        """当前是否有媒体会话处于播放状态。"""
        try:
            out = self.shell(serial, "dumpsys", "media_session", timeout=10)
        except Exception:
            return False
        return "state=PLAYING(3)" in (out or "")

    def call_state(self, serial: str) -> tuple[int, str]:
        """读通话状态：(0 空闲 / 1 响铃来电 / 2 通话中, 显示文本)。

        双卡机必须遍历所有 Phone Id 块取最大状态——只读第一个块的话，
        卡 2 来电/通话会一直显示「空闲」。号码/备注从通话界面通知
        （com.android.incallui，含联系人名 + 号码+归属地）取，取不到退回来电号码。
        """
        import re
        out = self.shell(
            serial,
            "dumpsys telephony.registry | grep -E "
            "'Phone Id=|mCallState=|mCallIncomingNumber='",
            timeout=10)
        blocks: list[dict] = []
        for raw in (out or "").splitlines():
            s = raw.strip()
            if s.startswith("Phone Id="):
                blocks.append({"state": 0, "num": ""})
                continue
            if not blocks:
                continue
            m = re.match(r"mCallState=(\d+)", s)
            if m:
                blocks[-1]["state"] = int(m.group(1))
            elif s.startswith("mCallIncomingNumber="):
                blocks[-1]["num"] = s.split("=", 1)[1].strip()
        states = [b["state"] for b in blocks]
        state = max(states) if states else 0
        if state <= 0:
            return (0, "")
        incoming = next((b["num"] for b in blocks if b["state"] > 0 and b["num"]), "")

        name, number = self._call_identity(serial)
        if not number:
            number = incoming
        if not name and number:
            name = self._contact_name(serial, number)
        parts: list[str] = []
        for item in (name, number):
            if item and item not in parts:
                parts.append(item)
        return (state, " ".join(parts))

    @staticmethod
    def _paren_value(raw: str) -> str:
        """把 dumpsys 里的 `String (xxx)` 还原成 xxx；null 返回空。"""
        raw = raw.strip()
        if not raw or raw == "null":
            return ""
        i = raw.find("(")
        if i < 0:
            return raw
        val = raw[i + 1:]
        if val.endswith(")"):
            val = val[:-1]
        return val.strip()

    def _call_identity(self, serial: str) -> tuple[str, str]:
        """从通话界面通知（com.android.incallui）读联系人名与手机号码。

        实测（小米 Android 17）通知里会同时有「通话录音」提示（标题=电话、
        正文=正在通话录音）和真正的通话通知（标题=联系人名/备注、正文=号码+归属地）。
        要跳过录音提示，优先取带号码的那条。
        """
        import re
        try:
            out = self.shell(
                serial,
                "dumpsys notification --noredact | grep -A 40 'pkg=com.android.incallui' "
                "| grep -E 'android\\.(title|text)=' | head -12",
                timeout=10)
        except Exception:
            return ("", "")
        pairs: list[tuple[str, str]] = []
        title = ""
        for raw in (out or "").splitlines():
            s = raw.strip()
            m = re.match(r"android\.title=(.*)$", s)
            if m:
                title = self._paren_value(m.group(1))
                continue
            m = re.match(r"android\.text=(.*)$", s)
            if m:
                pairs.append((title, self._paren_value(m.group(1))))
                title = ""

        name = number = ""
        for t, text in pairs:
            if "录音" in text or t in ("电话", "通话录音"):
                continue          # 通话录音提示，不是通话对象
            mt = re.search(r"\+?\d[\d -]{5,}\d", text or "")
            num = re.sub(r"[^\d+]", "", mt.group(0)) if mt else ""
            t_strip = (t or "").strip()
            title_num = bool(re.fullmatch(r"[+\d][\d +-]{5,}", t_strip))
            nm = "" if title_num else t_strip
            if not num and title_num:
                num = re.sub(r"[^\d+]", "", t_strip)
            if num and not number:
                name = nm or name
                number = num
            if not name and nm:
                name = nm
            if number and name:
                break
        return (name, number)

    def _contact_name(self, serial: str, number: str) -> str:
        """按号码查通讯录显示名（含备注名）；查不到返回空。"""
        import re
        digits = re.sub(r"\D", "", number or "")
        if len(digits) < 5:
            return ""
        try:
            out = self.shell(
                serial,
                f"content query --uri content://com.android.contacts/phone_lookup/{digits}"
                " --projection display_name",
                timeout=10)
        except Exception:
            return ""
        m = re.search(r"display_name=([^,]*)", out or "")
        if not m:
            return ""
        name = m.group(1).strip()
        return "" if name in ("", "NULL", "null") else name

    def dial_number(self, serial: str, number: str) -> None:
        """拨号：直接调起系统通话界面拨出（shell 已具备 CALL_PHONE 权限）。"""
        num = "".join(ch for ch in number if ch.isdigit() or ch == "+")
        if not num:
            return
        self.shell(serial, "am", "start", "-a", "android.intent.action.CALL",
                   "-d", f"tel:{num}", timeout=15)

    def answer_call(self, serial: str) -> None:
        """接听来电：KEYCODE_CALL (5)。"""
        self.keyevent(serial, "5")

    def hangup_call(self, serial: str) -> None:
        """挂断 / 结束通话：KEYCODE_ENDCALL (6)。"""
        self.keyevent(serial, "6")

    def keyevent(self, serial: str, code: str) -> None:
        """发送按键事件（223 = 熄屏）。"""
        self.shell(serial, "input", "keyevent", str(code))

    def screencap(self, serial: str, dest: Path) -> Path:
        """直接截屏并保存到本地文件。"""
        dest.parent.mkdir(parents=True, exist_ok=True)
        proc = self._run("-s", serial, "exec-out", "screencap", "-p", timeout=40, binary=True)
        data = proc.stdout
        if not data or len(data) < 100:
            raise AdbError(["exec-out", "screencap"], proc.returncode, "截图返回为空")
        dest.write_bytes(data)
        return dest

    def push(self, serial: str, local: Path | str, remote: str, timeout: float = 120) -> str:
        """把本地文件推送到设备指定路径。"""
        return self._run("-s", serial, "push", str(local), remote, timeout=timeout)

    def push_server(self, serial: str, kernel_dir: Path) -> None:
        """预热：把 scrcpy-server 推到设备，避免多设备并发启动时互相覆盖。"""
        server = Path(kernel_dir) / "scrcpy-server"
        if not server.exists():
            return
        try:
            self.push(serial, server, "/data/local/tmp/scrcpy-server-manual.jar", timeout=60)
        except Exception:
            pass

    # ---------- 清理 ----------
    def cleanup_server(self, serial: str) -> None:
        """会话收尾：撤销该设备的端口转发并断开无线连接。"""
        for cmd in (("pkill", "-f", "com.genymobile.scrcpy.Server"),
                    ("rm", "-f", "/data/local/tmp/scrcpy-server-manual.jar")):
            try:
                self.shell(serial, *cmd, timeout=8)
            except Exception:
                pass

    def remove_forwards(self, serial: str) -> None:
        """移除该设备的端口转发规则。"""
        try:
            self._run("-s", serial, "forward", "--remove-all", timeout=8)
        except Exception:
            pass

    def kill_server_process(self) -> None:
        """强制结束本机 adb server（仅在异常时使用）。"""
        if os.name == "nt":
            try:
                subprocess.run(["taskkill", "/F", "/IM", "adb.exe"], capture_output=True,
                               creationflags=CREATE_NO_WINDOW, timeout=10)
            except Exception:
                pass
        else:
            shutil.which("adb") and self.kill_server()
