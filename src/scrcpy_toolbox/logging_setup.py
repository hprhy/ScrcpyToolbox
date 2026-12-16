"""日志：结构化记录 + 分级保留 + 中文说明 + 隐私脱敏。

记录规范（贴近 logfmt / 结构化日志的通用做法，方便事后检索与统计）：

    2026-11-03 09:20:01.123 | INFO  | device   | 事件=MIRROR_START serial=xxx ip=192.168.1.5

约定：
- 时间用「年-月-日 时:分:秒.毫秒」；
- 级别固定 5 字符宽，便于肉眼对齐；模块名简短（app / device / mirror / ime / capture）；
- 业务事件统一写成 `事件=XXX key=value`，字段名英文、值原样保留，
  既好读也能直接 grep / 导入表格；
- 外部程序（scrcpy / adb）的英文报错，先给中文解释，再在下一行附 `↳ 原文: …`，
  这样既看得懂，也不会因为翻译失真而误判。

文件分两类，按重要性保留不同时长：
- app.log        普通运行日志，保留 7 天
- important.log  关键事件（连接/断开/投屏起止/错误/崩溃），保留 30 天
两份都按天轮转，启动时再兜底清一次过期文件。
"""
from __future__ import annotations

import logging
import re
import time
from datetime import datetime
from logging.handlers import TimedRotatingFileHandler
from pathlib import Path

from PySide6.QtCore import QObject, Signal

# 普通日志保留 7 天，重要日志保留 30 天
APP_KEEP_DAYS = 7
IMPORTANT_KEEP_DAYS = 30

_FMT = "%(asctime)s.%(msecs)03d | %(levelname)-5s | %(name)-10s | %(message)s"
_DATE_FMT = "%Y-%m-%d %H:%M:%S"

# 日志脱敏开关（默认开）；设备 IP 默认保留，因为要看清"连的是哪台手机"
REDACT_ENABLED = True
LOG_DEVICE_IP = True

_IP_RE = re.compile(r"\b(?:\d{1,3}\.){3}\d{1,3}(?::\d{2,5})?\b")
_MDNS_RE = re.compile(r"adb-[0-9A-Za-z][0-9A-Za-z\-]*\._adb[^\s,;)）]*")
_SERIAL_RE = re.compile(r"\b(?=[0-9a-f]*[0-9])(?=[0-9a-f]*[a-f])[0-9a-f]{8,20}\b")
_USER_RE = re.compile(r"([A-Za-z]:\\Users\\)([^\\\s\"')]+)")


def redact(text: str, keep_ip: bool | None = None) -> str:
    """把文本里的网络地址、设备序列号、用户名替换为掩码。

    keep_ip=None 时按全局设置（默认保留 IP），显式 True/False 可覆盖。
    """
    if not text:
        return text
    keep = LOG_DEVICE_IP if keep_ip is None else keep_ip
    out = _MDNS_RE.sub("adb-****", text)
    if not keep:
        out = _IP_RE.sub("***.***.***.***", out)
    out = _SERIAL_RE.sub("********", out)
    out = _USER_RE.sub(r"\1***", out)
    return out


def set_redaction(enabled: bool, keep_device_ip: bool | None = None) -> None:
    """开关文件日志脱敏；界面实时日志始终保持原文，便于排错。"""
    global REDACT_ENABLED, LOG_DEVICE_IP
    REDACT_ENABLED = bool(enabled)
    if keep_device_ip is not None:
        LOG_DEVICE_IP = bool(keep_device_ip)


class RedactFilter(logging.Filter):
    """只加在写文件的 handler 上：界面实时日志保持原样，便于自己排错。"""

    def filter(self, record: logging.LogRecord) -> bool:
        if not REDACT_ENABLED:
            return True
        try:
            record.msg = redact(str(record.getMessage()))
            record.args = ()
        except Exception:
            pass
        return True


class ImportantFilter(logging.Filter):
    """重要日志单独一份：WARNING 以上，或调用方显式标记 important=True。"""

    def filter(self, record: logging.LogRecord) -> bool:
        return record.levelno >= logging.WARNING or bool(getattr(record, "important", False))


class QtLogEmitter(QObject):
    message = Signal(str, str)  # level, text


class QtLogHandler(logging.Handler):
    def __init__(self, emitter: QtLogEmitter) -> None:
        super().__init__()
        self.emitter = emitter

    def emit(self, record: logging.LogRecord) -> None:
        """把日志记录转成 Qt 信号发给界面（跨线程安全）。"""
        try:
            self.emitter.message.emit(record.levelname, self.format(record))
        except Exception:
            pass


def log_event(logger: logging.Logger, event: str, level: int = logging.INFO,
              important: bool = False, **fields) -> None:
    """记录一条结构化业务事件：`事件=XXX key=value …`。

    fields 里 None / 空串会被跳过，布尔值写成 true/false，便于 grep 与统计。
    """
    parts = [f"事件={event}"]
    for key, value in fields.items():
        if value is None or value == "":
            continue
        if isinstance(value, bool):
            value = "true" if value else "false"
        parts.append(f"{key}={value}")
    logger.log(level, " ".join(parts), extra={"important": important})


def log_external(logger: logging.Logger, level: int, zh: str, raw: str,
                 important: bool = False) -> None:
    """记录外部程序的英文输出：先中文解释，再在下一行附原文。

    译文只做可读性解释、不改变原意；拿不准时调用方传 explain() 的原话，
    保证既有中文又不丢信息。
    """
    text = (raw or "").strip()
    if not text:
        return
    logger.log(level, "%s", zh, extra={"important": important})
    first = text.splitlines()[0][:300]
    logger.log(level, "↳ 原文: %s", first)


# ---------- 常见 scrcpy / adb 英文输出的中文解释 ----------
_EXPLAIN = (
    ("server connection failed", "投屏服务连接失败：通常是手机未授权、端口未就绪或 scrcpy-server 未启动"),
    ("stream disabled due to connection error", "视频/音频流因连接中断被关闭"),
    ("could not open video stream", "无法打开视频流：检查分辨率/编码参数，或重新连接"),
    ("failed to push", "推送文件到手机失败：检查存储权限与剩余空间"),
    ("device offline", "设备离线：数据线/网络断开，或手机端授权失效"),
    ("device unauthorized", "设备未授权：请在手机上点「允许 USB 调试」"),
    ("no devices/emulators found", "没有找到设备：确认已连接并开启调试"),
    ("error: closed", "连接被关闭：多为手机侧断开或 adb 服务重启"),
    ("connection refused", "连接被拒绝：目标端口没有服务在监听"),
    ("cannot connect", "无法连接：检查 IP/端口与网络是否互通"),
    ("permission denied", "权限不足：手机端限制或文件不可写"),
    ("protocol fault", "协议错误：adb 版本不匹配或数据被截断"),
    ("adb server version", "adb 服务版本不一致：可能有其它 adb 程序占用 5037 端口"),
    ("recording failed", "录制失败：检查输出目录与剩余空间"),
)


def explain(text: str) -> str | None:
    """给英文报错找一条中文解释；找不到返回 None（调用方保留原文）。"""
    low = (text or "").lower()
    for key, zh in _EXPLAIN:
        if key in low:
            return zh
    return None


def setup_logging(log_dir: Path, level: int = logging.INFO) -> QtLogEmitter:
    """配置日志：普通/重要两份文件 + 界面转发，并清理过期文件。"""
    emitter = QtLogEmitter()
    log_dir = Path(log_dir)
    log_dir.mkdir(parents=True, exist_ok=True)
    root = logging.getLogger()
    root.setLevel(level)
    for h in list(root.handlers):
        root.removeHandler(h)

    fmt = logging.Formatter(_FMT, _DATE_FMT)

    # 普通日志：按天轮转，保留 7 天
    fh = TimedRotatingFileHandler(log_dir / "app.log", when="midnight",
                                  backupCount=APP_KEEP_DAYS, encoding="utf-8")
    fh.setFormatter(fmt)
    fh.addFilter(RedactFilter())
    root.addHandler(fh)

    # 重要日志：连接/断开/投屏起止/错误，保留 30 天
    ih = TimedRotatingFileHandler(log_dir / "important.log", when="midnight",
                                  backupCount=IMPORTANT_KEEP_DAYS, encoding="utf-8")
    ih.setFormatter(fmt)
    ih.addFilter(ImportantFilter())
    ih.addFilter(RedactFilter())
    root.addHandler(ih)

    qh = QtLogHandler(emitter)
    qh.setFormatter(logging.Formatter("%(asctime)s %(message)s", "%H:%M:%S"))
    qh.setLevel(level)
    root.addHandler(qh)

    logging.getLogger("PIL").setLevel(logging.WARNING)
    cleanup_logs(log_dir)
    return emitter


def cleanup_logs(log_dir: Path, app_days: int = APP_KEEP_DAYS,
                 important_days: int = IMPORTANT_KEEP_DAYS) -> int:
    """兜底清理：删掉超过保留期的日志文件，返回删除数量。

    逐日轮转的 handler 只会在「下次轮转」时删旧文件；若电脑很久不打开程序，
    旧文件会一直躺着，所以启动时再扫一遍。
    """
    log_dir = Path(log_dir)
    if not log_dir.exists():
        return 0
    now = time.time()
    removed = 0
    for p in list(log_dir.glob("*.log*")):
        try:
            keep = important_days if p.name.startswith("important") else app_days
            if now - p.stat().st_mtime > keep * 86400:
                p.unlink()
                removed += 1
        except OSError:
            continue
    for p in list(log_dir.glob("crash-*.log")):
        try:
            if now - p.stat().st_mtime > important_days * 86400:
                p.unlink()
                removed += 1
        except OSError:
            continue
    if removed:
        logging.getLogger("app").info("已清理过期日志 %d 个（普通 %d 天 / 重要 %d 天）",
                                      removed, app_days, important_days)
    return removed


def write_crash_log(log_dir: Path, text: str) -> Path:
    """把未捕获异常写入带时间戳的崩溃日志（落盘前脱敏）。"""
    log_dir = Path(log_dir)
    log_dir.mkdir(parents=True, exist_ok=True)
    p = log_dir / f"crash-{datetime.now():%Y%m%d_%H%M%S}.log"
    try:
        p.write_text(redact(text) if REDACT_ENABLED else text, encoding="utf-8")
    except OSError:
        pass
    return p


def clear_logs(log_dir: Path) -> int:
    """清空所有日志文件，返回删除的文件数。"""
    n = 0
    for p in Path(log_dir).glob("*.log*"):
        try:
            p.unlink()
            n += 1
        except OSError:
            pass
    return n


def log_stats(log_dir: Path) -> dict:
    """统计日志占用与保留策略，供设置页展示。"""
    log_dir = Path(log_dir)
    files = list(log_dir.glob("*.log*")) if log_dir.exists() else []
    total = sum(p.stat().st_size for p in files if p.exists())
    return {"files": len(files), "bytes": total,
            "app_days": APP_KEEP_DAYS, "important_days": IMPORTANT_KEEP_DAYS}
