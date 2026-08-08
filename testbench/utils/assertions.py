"""
自定义测试断言

针对芯片手册提取场景设计的专用断言，支持近似匹配、包含检查、外设存在性验证等。
"""
from __future__ import annotations

from typing import Any, Dict, List, Optional, Set


def assert_approx_match(
    actual: float,
    expected: float,
    tolerance: float = 0.05,
    msg: str = "",
) -> None:
    """近似相等断言（用于召回率、准确率等浮点指标）"""
    diff = abs(actual - expected)
    if diff > tolerance:
        raise AssertionError(
            f"{msg or '值不匹配'}: 实际={actual}, 期望={expected}, "
            f"差值={diff:.4f}, 容差={tolerance}"
        )


def assert_contains(
    text: str,
    substring: str,
    msg: str = "",
) -> None:
    """包含断言（不区分大小写）"""
    if substring.lower() not in text.lower():
        raise AssertionError(
            f"{msg or '文本不包含期望子串'}: 期望包含 '{substring}'"
        )


def assert_peripheral_exists(
    peripherals: List[Dict[str, Any]],
    name: str,
    msg: str = "",
) -> Dict[str, Any]:
    """断言外设存在，返回该外设数据"""
    for p in peripherals:
        if p.get("name", "").upper() == name.upper():
            return p
    raise AssertionError(
        f"{msg or '外设不存在'}: 未找到外设 '{name}'"
    )


def assert_no_ghost_peripherals(
    peripherals: List[Dict[str, Any]],
    allowed_set: Set[str],
    msg: str = "",
) -> List[str]:
    """断言没有虚假外设（即所有外设都必须在允许列表中）

    返回发现的虚假外设名称列表（为空表示全部合法）。
    """
    ghost = []
    for p in peripherals:
        name = p.get("name", "")
        base_name = _strip_suffix(name)
        if base_name.upper() not in {a.upper() for a in allowed_set}:
            if name.upper() not in {a.upper() for a in allowed_set}:
                ghost.append(name)

    if ghost:
        raise AssertionError(
            f"{msg or '发现虚假外设'}: {ghost}"
        )
    return ghost


def assert_register_exists(
    peripheral: Dict[str, Any],
    reg_name: str,
    msg: str = "",
) -> Dict[str, Any]:
    """断言寄存器存在于外设中"""
    registers = peripheral.get("registers", [])
    for r in registers:
        if r.get("name", "").upper() == reg_name.upper():
            return r
    raise AssertionError(
        f"{msg or '寄存器不存在'}: 外设 {peripheral.get('name')} 中未找到寄存器 '{reg_name}'"
    )


def assert_field_exists(
    register: Dict[str, Any],
    field_name: str,
    msg: str = "",
) -> Dict[str, Any]:
    """断言位域存在于寄存器中"""
    fields = register.get("fields", [])
    for f in fields:
        if f.get("name", "").upper() == field_name.upper():
            return f
    raise AssertionError(
        f"{msg or '位域不存在'}: 寄存器 {register.get('name')} 中未找到位域 '{field_name}'"
    )


def assert_bilingual(
    obj: Dict[str, Any],
    msg: str = "",
) -> None:
    """断言描述字段包含中英文（en 和 zh 均非空）"""
    desc = obj.get("description", {})
    en = desc.get("en", "") if isinstance(desc, dict) else ""
    zh = desc.get("zh", "") if isinstance(desc, dict) else ""

    missing = []
    if not en:
        missing.append("en")
    if not zh:
        missing.append("zh")

    if missing:
        raise AssertionError(
            f"{msg or '双语描述不完整'}: 缺少 {missing}"
        )


def assert_address_aligned(
    address: int,
    alignment: int = 4,
    msg: str = "",
) -> None:
    """断言地址对齐"""
    if address % alignment != 0:
        raise AssertionError(
            f"{msg or '地址未对齐'}: 0x{address:08X} 未按 {alignment} 字节对齐"
        )


def _strip_suffix(name: str) -> str:
    """去除外设名后缀（数字或单字母）"""
    if not name:
        return name
    # 去数字后缀
    while name and name[-1].isdigit():
        name = name[:-1]
    # 去单字母后缀（仅 GPIO 场景）
    if len(name) >= 4 and name.startswith("GPIO") and len(name) == 5:
        name = name[:-1]
    return name
