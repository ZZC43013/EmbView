import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))

from app.models.chip_model import ChipDescription
from app.models.chip_model import (
    PeripheralDependency,
    RegisterInteraction,
    ConfigSequence,
)


def load_chip_config(json_path: str) -> ChipDescription:
    with open(json_path, "r", encoding="utf-8") as f:
        data = json.load(f)
    chip = ChipDescription(**data)
    return chip


def validate_chip_config(chip: ChipDescription) -> list:
    warnings = []
    errors = []

    for periph_name, periph in chip.peripherals.items():
        reg_offsets = set()
        for reg in periph.registers:
            if reg.offset in reg_offsets:
                errors.append(
                    f"外设 {periph_name} 中寄存器 {reg.name} 的偏移 0x{reg.offset:02x} 重复"
                )
            reg_offsets.add(reg.offset)

            bit_positions = set()
            for bf in reg.bitfields:
                start, end = bf.bits[0], bf.bits[1] if len(bf.bits) > 1 else bf.bits[0]
                low = min(start, end)
                high = max(start, end)
                if high >= reg.width:
                    errors.append(
                        f"{periph_name}.{reg.name}.{bf.name} 位域范围 {low}-{high} 超出寄存器宽度 {reg.width}"
                    )
                for b in range(low, high + 1):
                    if b in bit_positions:
                        errors.append(
                            f"{periph_name}.{reg.name} 的 bit {b} 被多个位域占用"
                        )
                    bit_positions.add(b)

                if bf.enum_values:
                    num_values = 2 ** (high - low + 1)
                    if len(bf.enum_values) > num_values:
                        warnings.append(
                            f"{periph_name}.{reg.name}.{bf.name} 枚举值数量({len(bf.enum_values)})超过位宽容量({num_values})"
                        )

    for dep in chip.config_relations.peripheral_dependencies:
        if dep.from_peripheral not in chip.peripherals:
            warnings.append(
                f"依赖关系中的源外设 {dep.from_peripheral} 不存在"
            )
        if dep.to_peripheral not in chip.peripherals:
            warnings.append(
                f"依赖关系中的目标外设 {dep.to_peripheral} 不存在"
            )
        if dep.control_register:
            parts = dep.control_register.split(".")
            if len(parts) >= 2:
                p_name, r_name = parts[0], parts[1]
                if p_name in chip.peripherals:
                    regs = [r.name for r in chip.peripherals[p_name].registers]
                    if r_name not in regs:
                        warnings.append(
                            f"依赖关系引用的寄存器 {dep.control_register} 不存在"
                        )

    return errors, warnings


def print_summary(chip: ChipDescription):
    print("=" * 60)
    print(f"芯片: {chip.chip.name}")
    print(f"厂商: {chip.chip.vendor or '未知'}")
    print(f"系列: {chip.chip.family or '未知'}")
    print(f"内核: {chip.chip.core or '未知'}")
    print(f"格式版本: {chip.format_version}")
    print("-" * 60)

    print(f"\n外设数量: {len(chip.peripherals)}")
    total_regs = 0
    total_bfs = 0
    groups = {}
    for p_name, periph in chip.peripherals.items():
        g = periph.group or "Other"
        groups.setdefault(g, []).append(p_name)
        total_regs += len(periph.registers)
        for reg in periph.registers:
            total_bfs += len(reg.bitfields)

    print(f"寄存器总数: {total_regs}")
    print(f"位域总数: {total_bfs}")

    print(f"\n外设分组:")
    for g, names in groups.items():
        print(f"  {g}: {', '.join(names)}")

    print(f"\n配置关系:")
    print(f"  外设依赖: {len(chip.config_relations.peripheral_dependencies)} 条")
    print(f"  寄存器联动: {len(chip.config_relations.register_interactions)} 条")
    print(f"  配置序列: {len(chip.config_relations.config_sequences)} 条")

    print(f"\n置信度: {chip.metadata.confidence}")
    if chip.metadata.warnings:
        print(f"提取警告: {len(chip.metadata.warnings)} 条")
        for w in chip.metadata.warnings:
            print(f"  - {w}")


def demo_queries(chip: ChipDescription):
    print("\n" + "=" * 60)
    print("数据查询演示")
    print("=" * 60)

    result = chip.get_register("GPIOA.CRL")
    if result:
        periph, reg = result
        print(f"\n查询寄存器 GPIOA.CRL:")
        print(f"  外设: {periph.name} (基地址: 0x{periph.base_address:08X})")
        print(f"  寄存器: {reg.name}")
        print(f"  偏移: 0x{reg.offset:02X}")
        print(f"  访问: {reg.access}")
        print(f"  复位值: 0x{reg.reset_value:08X}")
        print(f"  位域数量: {len(reg.bitfields)}")

    result = chip.get_bitfield("RCC.APB2ENR.IOPAEN")
    if result:
        periph, reg, bf = result
        print(f"\n查询位域 RCC.APB2ENR.IOPAEN:")
        print(f"  描述: {bf.description}")
        print(f"  位: {bf.bits}")
        if bf.enum_values:
            print(f"  枚举值:")
            for v, d in bf.enum_values.items():
                print(f"    {v}: {d}")

    print(f"\nGPIOA 的时钟依赖:")
    for dep in chip.config_relations.peripheral_dependencies:
        if dep.to_peripheral == "GPIOA" and dep.type == "clock_enable":
            print(f"  {dep.from_peripheral} → {dep.to_peripheral}")
            print(f"    控制: {dep.control_register}.{dep.control_bit}")
            print(f"    {dep.description}")

    print(f"\n可用配置序列:")
    for seq in chip.config_relations.config_sequences:
        print(f"  - {seq.name}: {seq.purpose or seq.description}")


if __name__ == "__main__":
    sample_path = Path(__file__).parent.parent / "data" / "samples" / "stm32f103c8.json"

    if not sample_path.exists():
        print(f"错误: 示例文件不存在: {sample_path}")
        sys.exit(1)

    print(f"加载配置文件: {sample_path}")
    chip = load_chip_config(str(sample_path))

    errors, warnings = validate_chip_config(chip)

    print_summary(chip)

    if errors:
        print(f"\n❌ 校验错误 ({len(errors)} 条):")
        for e in errors:
            print(f"  - {e}")
    else:
        print(f"\n✅ 结构校验通过")

    if warnings:
        print(f"\n⚠️  警告 ({len(warnings)} 条):")
        for w in warnings:
            print(f"  - {w}")

    demo_queries(chip)

    output_path = sample_path.parent / "stm32f103c8_validated.json"
    with open(output_path, "w", encoding="utf-8") as f:
        json.dump(chip.model_dump(), f, ensure_ascii=False, indent=2)
    print(f"\n已导出校验后的数据到: {output_path}")
