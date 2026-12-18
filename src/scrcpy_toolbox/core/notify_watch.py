"""手机消息推送：读 `dumpsys notification`，抓微信 / QQ 新消息。

纯 adb，不需要在手机装额外 App。原始 dumpsys 有 700KB 左右，所以先在
手机端用 sed + grep 把「Notification List」里每条记录的标题/正文/标志
压缩出来（约 10KB），再在电脑端解析。
"""
from __future__ import annotations

import re
from dataclasses import dataclass

# 需要转发到电脑的应用：包名 → 显示名
PUSH_APPS: dict[str, str] = {
    "com.tencent.mm": "微信",
    "com.tencent.mobileqq": "QQ",
}

# 手机端过滤命令：
# 1) sed 只截「Notification List」段（排除归档、渠道等无关配置）
# 2) grep 只留每条记录的头部、flags 与标题/正文行
# 末尾 || true：没有匹配时 grep 退出码为 1，避免被 adb 当成失败
_SNAPSHOT_CMD = (
    "dumpsys notification --noredact"
    " | sed -n '/^  Notification List:/,/^  Notification attention state:/p'"
    " | grep -E 'NotificationRecord|^      flags=|android\\.(title|text|bigText)='"
    " || true"
)

_RECORD_HEAD = re.compile(r"^\s*NotificationRecord\(.*?\bpkg=([\w.]+)\b")
_FLAGS_RE = re.compile(r"\bflags=([A-Z_|0-9]+)")
_FIELD_RE = re.compile(r"^\s*android\.(title|text|bigText)=(.*)$")
# 常驻通知 / 分组汇总不是聊天消息（微信、QQ 前台服务通知就靠这个排除）
_SKIP_FLAGS = ("ONGOING_EVENT", "FOREGROUND_SERVICE", "GROUP_SUMMARY")


@dataclass(frozen=True)
class PhoneNotification:
    """一条手机通知（已过滤掉常驻通知）。"""

    pkg: str
    title: str = ""
    text: str = ""

    @property
    def app(self) -> str:
        """应用显示名（微信 / QQ）。"""
        return PUSH_APPS.get(self.pkg, self.pkg.rsplit(".", 1)[-1])

    @property
    def sig(self) -> tuple[str, str, str]:
        """用于判断是否为新消息的签名。"""
        return (self.pkg, self.title, self.text)


def _clean_field(raw: str) -> str:
    """把 `String (xxx)` / `SpannableString (xxx)` 还原成 xxx；null 返回空。"""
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


def parse_notifications(text: str,
                        apps: dict[str, str] | None = None) -> list[PhoneNotification]:
    """解析过滤后的 dumpsys 文本，返回微信 / QQ 的普通通知（去重）。"""
    apps = PUSH_APPS if apps is None else apps
    out: list[PhoneNotification] = []
    seen: set[tuple[str, str, str]] = set()

    pkg = ""
    flags = ""
    fields: dict[str, str] = {}

    def flush() -> None:
        nonlocal pkg, flags, fields
        if pkg in apps and not any(f in flags for f in _SKIP_FLAGS):
            title = fields.get("title", "")
            body = fields.get("text", "") or fields.get("bigText", "")
            if title or body:
                n = PhoneNotification(pkg=pkg, title=title, text=body)
                if n.sig not in seen:
                    seen.add(n.sig)
                    out.append(n)
        pkg, flags, fields = "", "", {}

    for line in text.splitlines():
        m = _RECORD_HEAD.match(line)
        if m:
            flush()
            pkg = m.group(1)
            fm = _FLAGS_RE.search(line)
            if fm:
                flags = fm.group(1)
            continue
        if not pkg:
            continue
        stripped = line.lstrip()
        if stripped.startswith("flags="):
            fm = _FLAGS_RE.search(line)
            if fm:
                flags = f"{flags}|{fm.group(1)}" if flags else fm.group(1)
            continue
        f = _FIELD_RE.match(line)
        if f:
            fields[f.group(1)] = _clean_field(f.group(2))
    flush()
    return out


def fetch_notifications(adb, serial: str, apps: dict[str, str] | None = None,
                        timeout: float = 12.0) -> list[PhoneNotification]:
    """通过 adb 取一次手机当前通知快照，返回微信 / QQ 的消息通知。"""
    out = adb.shell(serial, _SNAPSHOT_CMD, timeout=timeout)
    return parse_notifications(out or "", apps)
