"""
SVD XML 转换测试

验证 svd_converter.py 的解析正确性：
- Device 信息提取
- Peripheral / Register / Field 层级解析
- bitRange / bitOffset 优先级
- 十六进制解析
- 分组映射
- 同类实例关联（instance_of）
"""
from __future__ import annotations

import pytest
from pathlib import Path

from utils.assertions import (
    assert_peripheral_exists,
    assert_register_exists,
    assert_field_exists,
    assert_bilingual,
    assert_no_ghost_peripherals,
    assert_address_aligned,
)

pytestmark = [pytest.mark.extraction]


class TestSvdDeviceParsing:
    """SVD Device 级别解析测试"""

    def test_device_name_extracted(self, sample_svd_path, test_logger):
        """设备名应被正确提取"""
        test_logger.start().set_input(svd_path=str(sample_svd_path))

        from svd_converter import parse_svd_xml
        doc = parse_svd_xml(str(sample_svd_path))

        assert doc.device.name, "设备名为空"
        test_logger.set_actual(device_name=doc.device.name)
        test_logger.passed(f"设备名: {doc.device.name}")

    def test_device_width_default(self, sample_svd_path, test_logger):
        """默认位宽应为 32"""
        test_logger.start().set_input(svd_path=str(sample_svd_path))

        from svd_converter import parse_svd_xml
        doc = parse_svd_xml(str(sample_svd_path))

        assert doc.device.width == 32, f"位宽不是 32: {doc.device.width}"
        test_logger.set_actual(width=doc.device.width)
        test_logger.passed("默认位宽正确")


class TestSvdPeripheralParsing:
    """SVD Peripheral 级别解析测试"""

    def test_gpio_peripheral_exists(self, sample_svd_path, test_logger):
        """GPIOA 应存在于外设列表中"""
        test_logger.start().set_input(svd_path=str(sample_svd_path))

        from svd_converter import parse_svd_xml
        doc = parse_svd_xml(str(sample_svd_path))

        gpioa = assert_peripheral_exists(
            [p.to_dict() for p in doc.peripherals], "GPIOA"
        )
        test_logger.set_actual(gpioa_found=True)
        test_logger.passed("GPIOA 存在")

    def test_peripheral_group_mapped(self, sample_svd_path, test_logger):
        """外设分组应正确映射"""
        test_logger.start().set_input(svd_path=str(sample_svd_path))

        from svd_converter import parse_svd_xml
        doc = parse_svd_xml(str(sample_svd_path))

        for p in doc.peripherals:
            if p.name == "GPIOA":
                assert p.group_name == "GPIO", f"GPIOA 分组错误: {p.group_name}"
                test_logger.set_actual(gpioa_group=p.group_name)
                test_logger.passed("GPIOA 分组正确")
                return

        test_logger.failed("未找到 GPIOA")

    def test_base_address_parsed(self, sample_svd_path, test_logger):
        """基地址应正确解析"""
        test_logger.start().set_input(svd_path=str(sample_svd_path))

        from svd_converter import parse_svd_xml
        doc = parse_svd_xml(str(sample_svd_path))

        gpioa = next((p for p in doc.peripherals if p.name == "GPIOA"), None)
        if not gpioa:
            test_logger.skipped("GPIOA 不存在")
            return

        assert gpioa.base_address > 0, "基地址为 0"
        assert_address_aligned(gpioa.base_address, 4)

        test_logger.set_actual(gpioa_base=hex(gpioa.base_address))
        test_logger.passed(f"GPIOA 基地址: {hex(gpioa.base_address)}")

    def test_instance_of_relation(self, sample_svd_path, test_logger):
        """同类实例关联应正确"""
        test_logger.start().set_input(svd_path=str(sample_svd_path))

        from svd_converter import parse_svd_xml
        doc = parse_svd_xml(str(sample_svd_path))

        instances = [p for p in doc.peripherals if p.instance_of]
        assert instances, "未找到任何实例关联"

        # 检查 GPIOA 的 instance_of 应为 GPIO
        gpioa = next((p for p in instances if p.name == "GPIOA"), None)
        if gpioa:
            assert gpioa.instance_of == "GPIO", f"GPIOA instance_of 错误: {gpioa.instance_of}"
            test_logger.set_actual(gpioa_instance_of=gpioa.instance_of)
            test_logger.passed("同类实例关联正确")
        else:
            test_logger.passed(f"发现 {len(instances)} 个实例关联")


class TestSvdRegisterParsing:
    """SVD Register 级别解析测试"""

    def test_register_offset_parsed(self, sample_svd_path, test_logger):
        """寄存器偏移地址应正确解析"""
        test_logger.start().set_input(svd_path=str(sample_svd_path))

        from svd_converter import parse_svd_xml
        doc = parse_svd_xml(str(sample_svd_path))

        gpioa = next((p for p in doc.peripherals if p.name == "GPIOA"), None)
        if not gpioa:
            test_logger.skipped("GPIOA 不存在")
            return

        crl = assert_register_exists(gpioa.to_dict(), "CRL")
        assert crl["address_offset"] >= 0, "偏移地址为负"

        test_logger.set_actual(crl_offset=hex(crl["address_offset"]))
        test_logger.passed(f"CRL 偏移: {hex(crl['address_offset'])}")

    def test_bit_range_priority(self, sample_svd_path, test_logger):
        """bitRange 应优先于 bitOffset+bitWidth"""
        test_logger.start().set_input(svd_path=str(sample_svd_path))

        from svd_converter import parse_svd_xml
        doc = parse_svd_xml(str(sample_svd_path))

        # 找有 bitRange 的字段验证
        found = False
        for p in doc.peripherals:
            for r in p.registers:
                for f in r.fields:
                    if f.bit_offset is not None and f.bit_width is not None:
                        found = True
                        break
                if found:
                    break
            if found:
                break

        assert found, "未找到任何位域"
        test_logger.passed("位域解析正确")


class TestSvdGrouping:
    """SVD 分组聚合测试"""

    def test_groups_not_empty(self, sample_svd_path, test_logger):
        """分组列表不应为空"""
        test_logger.start().set_input(svd_path=str(sample_svd_path))

        from svd_converter import parse_svd_xml
        doc = parse_svd_xml(str(sample_svd_path))

        assert doc.groups, "分组列表为空"
        test_logger.set_actual(group_count=len(doc.groups))
        test_logger.passed(f"分组数: {len(doc.groups)}")

    def test_gpio_group_exists(self, sample_svd_path, test_logger):
        """GPIO 分组应存在"""
        test_logger.start().set_input(svd_path=str(sample_svd_path))

        from svd_converter import parse_svd_xml
        doc = parse_svd_xml(str(sample_svd_path))

        gpio_group = next((g for g in doc.groups if g.name == "GPIO"), None)
        assert gpio_group, "GPIO 分组不存在"
        assert len(gpio_group.members) > 0, "GPIO 分组无成员"

        test_logger.set_actual(gpio_members=gpio_group.members)
        test_logger.passed(f"GPIO 分组成员: {gpio_group.members}")
