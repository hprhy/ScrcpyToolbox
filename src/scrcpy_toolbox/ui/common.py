"""界面层通用小工具。

把「打开目录 / 确认对话框」这类重复代码收在一处：
页面里只调用函数，异常处理与提示口径统一，避免每个页面各写一套 try/except。
"""
from __future__ import annotations

import logging
import os
from pathlib import Path

from PySide6.QtWidgets import QMessageBox, QWidget

log = logging.getLogger("ui.common")


def open_path(path: str | Path) -> tuple[bool, str]:
    """用资源管理器打开文件或目录。

    返回 (是否成功, 失败原因)。调用方自行决定是弹提示还是只记日志，
    这样页面不必重复写 try/except，也不会因为打不开目录而崩溃。
    """
    target = Path(path)
    if not target.exists():
        return False, "路径不存在"
    try:
        os.startfile(str(target))  # noqa: S606 - 仅打开本地目录/文件
        return True, ""
    except OSError as exc:
        log.warning("打开路径失败：%s（%s）", target, exc)
        return False, str(exc)


def confirm(parent: QWidget | None, title: str, text: str,
            ok_text: str = "确定", cancel_text: str = "取消") -> bool:
    """带自定义按钮文字的确认框，避免各处写法不一致。"""
    box = QMessageBox(parent)
    box.setWindowTitle(title)
    box.setText(text)
    box.setIcon(QMessageBox.Question)
    yes = box.addButton(ok_text, QMessageBox.YesRole)
    box.addButton(cancel_text, QMessageBox.NoRole)
    box.exec()
    return box.clickedButton() is yes
