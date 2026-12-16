"""文件名安全化：避免把内网 IP 直接写进截图/录像目录名。"""
from __future__ import annotations

import hashlib
import re

_IP_LIKE = re.compile(r"^\d{1,3}(?:[.:]\d{1,3}){1,3}(?::\d{2,5})?$")


def safe_serial(serial: str) -> str:
    """USB 序列号原样返回；形如 ip:port / ip 的无线标识换成 wifi-<短哈希>。

    这样截图、录像的目录名里不会出现你家的内网地址，分享素材也不会泄露网络信息。
    """
    s = (serial or "").strip()
    if not s:
        return "unknown"
    if ":" in s or _IP_LIKE.match(s):
        digest = hashlib.sha1(s.encode("utf-8")).hexdigest()[:8]
        return f"wifi-{digest}"
    return re.sub(r"[^0-9A-Za-z._-]", "_", s)
