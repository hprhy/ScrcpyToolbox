"""手机消息推送：读 `dumpsys notification`，把任意 App 的新通知转到电脑。

纯 adb，不需要在手机装额外 App。原始 dumpsys 约 700KB，所以先在
手机端用 sed + grep 把「Notification List」里每条记录的标题/正文/标志
压缩出来（约 10KB），再在电脑端解析。

要不要手机先弹通知：要——这里读的就是手机通知栏当前挂着的通知。
所以在手机上关闭某 App 的通知 / 关闭某个通知渠道 / 开启免打扰，
电脑端也就收不到；App 正在前台使用时不产生通知，同样读不到。
"""
from __future__ import annotations

import re
from dataclasses import dataclass

# 常见应用包名 → 显示名（未收录的显示包名最后一段）
APP_NAMES: dict[str, str] = {
    "com.tencent.mm": "微信",
    "com.tencent.mobileqq": "QQ",
    "com.tencent.tim": "TIM",
    "com.tencent.wework": "企业微信",
    "com.tencent.workbuddy.app": "WorkBuddy",
    "com.alibaba.android.rimet": "钉钉",
    "com.ss.android.lark": "飞书",
    "com.kdweibo.client": "云之家",
    "com.eg.android.AlipayGphone": "支付宝",
    "com.taobao.taobao": "淘宝",
    "com.taobao.idlefish": "闲鱼",
    "com.jingdong.app.mall": "京东",
    "com.xunmeng.pinduoduo": "拼多多",
    "com.ss.android.ugc.aweme": "抖音",
    "com.smile.gifmaker": "快手",
    "com.xingin.xhs": "小红书",
    "com.sina.weibo": "微博",
    "tv.danmaku.bili": "哔哩哔哩",
    "com.dragon.read": "番茄小说",
    "com.ss.android.article.news": "今日头条",
    "com.android.mms": "短信",
    "com.android.phone": "电话",
    "com.android.incallui": "通话",
    "com.android.server.telecom": "电话",
    "com.android.soundrecorder": "录音机",
    "com.android.deskclock": "时钟",
    "com.android.calendar": "日历",
    "com.netease.mail": "网易邮箱",
    "com.tencent.androidqqmail": "QQ邮箱",
    "com.sankuai.meituan": "美团",
    "me.ele": "饿了么",
    "com.autonavi.minimap": "高德地图",
    "com.baidu.BaiduMap": "百度地图",
    "com.netease.cloudmusic": "网易云音乐",
    "com.tencent.qqmusic": "QQ音乐",
    "com.kugou.android": "酷狗音乐",
    "com.baidu.netdisk": "百度网盘",
    "com.quark.browser": "夸克",
}

# 系统界面自身的状态类通知（截屏、勿扰、电量提示、adb 调试通知等）不是消息，不推送
SKIP_PKGS = frozenset({"com.android.systemui", "com.android.shell"})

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
# 常驻 / 汇总类通知不是聊天消息（前台服务、正在运行、下载中等都靠这个排除）
_SKIP_FLAGS = ("ONGOING_EVENT", "FOREGROUND_SERVICE", "GROUP_SUMMARY", "LOCAL_ONLY")


@dataclass(frozen=True)
class PhoneNotification:
    """一条手机通知（已过滤掉常驻通知）。"""

    pkg: str
    title: str = ""
    text: str = ""

    @property
    def app(self) -> str:
        """应用显示名：常见 App 用中文名，未收录的显示包名最后一段。"""
        if self.pkg in APP_NAMES:
            return APP_NAMES[self.pkg]
        return self.pkg.rsplit(".", 1)[-1] or self.pkg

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
    """解析过滤后的 dumpsys 文本，返回所有普通通知（按 pkg/title/text 去重）。

    apps=None 表示不过滤应用（全部推送）；传入 {包名: ...} 时只保留这些应用。
    """
    out: list[PhoneNotification] = []
    seen: set[tuple[str, str, str]] = set()

    pkg = ""
    flags = ""
    fields: dict[str, str] = {}

    def flush() -> None:
        nonlocal pkg, flags, fields
        wanted = bool(pkg) and pkg not in SKIP_PKGS
        if wanted and apps is not None and pkg not in apps:
            wanted = False
        if wanted and not any(f in flags for f in _SKIP_FLAGS):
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
    """通过 adb 取一次手机当前通知快照，返回所有普通应用通知。"""
    out = adb.shell(serial, _SNAPSHOT_CMD, timeout=timeout)
    return parse_notifications(out or "", apps)
