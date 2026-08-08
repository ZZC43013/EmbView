"""芯片名称规范化公共函数。"""
from __future__ import annotations


def sanitize_chip_name(name: str) -> str:
    """将芯片名清理为安全、稳定的目录名。"""
    if not name:
        return "unknown"
    safe = [ch if ch.isalnum() or ch in "_.-" else "_" for ch in name]
    return "".join(safe).strip("_") or "unknown"
