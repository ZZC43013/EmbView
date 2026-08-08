"""
PDF -> SvdJsonDocument 端到端提取测试

验证 PdfToSvdJsonExtractor 和 LangChainAgentTeam 的提取质量：
- 虚假外设检测（核心问题）
- 寄存器完整性
- 基地址正确性
- 引脚提取质量
"""
from __future__ import annotations

import pytest
from pathlib import Path

from utils.assertions import (
    assert_no_ghost_peripherals,
    assert_peripheral_exists,
    assert_register_exists,
    assert_approx_match,
)

pytestmark = [pytest.mark.extraction, pytest.mark.slow]


# STM32F103C8T6 (48pin, 基础版) 的实际外设白名单
# 用于检测虚假外设
STM32F103C8T6_PERIPHERALS = {
    "GPIOA", "GPIOB", "GPIOC", "GPIOD", "GPIOE",
    "AFIO", "EXTI",
    "USART1", "USART2", "USART3",
    "SPI1", "SPI2",
    "I2C1", "I2C2",
    "TIM1", "TIM2", "TIM3", "TIM4",
    "ADC1", "ADC2",
    "DMA1",
    "RCC", "PWR", "BKP", "CRC",
    "RTC", "IWDG", "WWDG",
    "FLASH", "NVIC", "SCB", "STK",
    "USB",
    "CAN1",
}


class TestGhostPeripheralDetection:
    """虚假外设检测测试 —— 核心问题"""

    def test_no_spi3_on_f103c8(self, sample_pdf_path, test_logger, chip_name):
        """STM32F103C8T6 不应提取到 SPI3"""
        if chip_name != "STM32F103C8T6":
            test_logger.skipped(f"仅针对 F103C8T6，当前芯片: {chip_name}")
            return

        test_logger.start().set_input(
            pdf_path=str(sample_pdf_path),
            chip_name=chip_name,
        )

        from extractors.pdf_to_svd_json import PdfToSvdJsonExtractor
        extractor = PdfToSvdJsonExtractor(llm=None)

        from extractors.pdf_parser import PDFParser
        parser = PDFParser(str(sample_pdf_path))
        parsed = parser.parse()

        doc = extractor.extract_from_parsed(parsed)
        periph_names = {p.name for p in doc.peripherals}

        test_logger.set_actual(peripherals=list(periph_names))

        if "SPI3" in periph_names:
            test_logger.failed(
                "发现虚假外设 SPI3",
                issues=["STM32F103C8T6 没有 SPI3，但被错误提取"]
            )
        else:
            test_logger.passed("未检测到虚假外设 SPI3")

    def test_no_adc3_on_f103c8(self, sample_pdf_path, test_logger, chip_name):
        """STM32F103C8T6 不应提取到 ADC3"""
        if chip_name != "STM32F103C8T6":
            test_logger.skipped(f"仅针对 F103C8T6，当前芯片: {chip_name}")
            return

        test_logger.start().set_input(
            pdf_path=str(sample_pdf_path),
            chip_name=chip_name,
        )

        from extractors.pdf_to_svd_json import PdfToSvdJsonExtractor
        extractor = PdfToSvdJsonExtractor(llm=None)

        from extractors.pdf_parser import PDFParser
        parser = PDFParser(str(sample_pdf_path))
        parsed = parser.parse()

        doc = extractor.extract_from_parsed(parsed)
        periph_names = {p.name for p in doc.peripherals}

        test_logger.set_actual(peripherals=list(periph_names))

        if "ADC3" in periph_names:
            test_logger.failed(
                "发现虚假外设 ADC3",
                issues=["STM32F103C8T6 没有 ADC3，但被错误提取"]
            )
        else:
            test_logger.passed("未检测到虚假外设 ADC3")

    def test_no_eth_on_f103c8(self, sample_pdf_path, test_logger, chip_name):
        """STM32F103C8T6 不应提取到 ETH"""
        if chip_name != "STM32F103C8T6":
            test_logger.skipped(f"仅针对 F103C8T6，当前芯片: {chip_name}")
            return

        test_logger.start().set_input(
            pdf_path=str(sample_pdf_path),
            chip_name=chip_name,
        )

        from extractors.pdf_to_svd_json import PdfToSvdJsonExtractor
        extractor = PdfToSvdJsonExtractor(llm=None)

        from extractors.pdf_parser import PDFParser
        parser = PDFParser(str(sample_pdf_path))
        parsed = parser.parse()

        doc = extractor.extract_from_parsed(parsed)
        periph_names = {p.name for p in doc.peripherals}

        test_logger.set_actual(peripherals=list(periph_names))

        if "ETH" in periph_names:
            test_logger.failed(
                "发现虚假外设 ETH",
                issues=["STM32F103C8T6 没有以太网外设，但被错误提取"]
            )
        else:
            test_logger.passed("未检测到虚假外设 ETH")

    def test_all_peripherals_in_allowlist(self, sample_pdf_path, test_logger, chip_name):
        """所有提取到的外设都应在白名单中"""
        if chip_name != "STM32F103C8T6":
            test_logger.skipped(f"仅针对 F103C8T6，当前芯片: {chip_name}")
            return

        test_logger.start().set_input(
            pdf_path=str(sample_pdf_path),
            chip_name=chip_name,
            allowlist=list(STM32F103C8T6_PERIPHERALS),
        )

        from extractors.pdf_to_svd_json import PdfToSvdJsonExtractor
        extractor = PdfToSvdJsonExtractor(llm=None)

        from extractors.pdf_parser import PDFParser
        parser = PDFParser(str(sample_pdf_path))
        parsed = parser.parse()

        doc = extractor.extract_from_parsed(parsed)

        try:
            ghosts = assert_no_ghost_peripherals(
                [p.to_dict() for p in doc.peripherals],
                STM32F103C8T6_PERIPHERALS,
            )
            test_logger.passed("所有外设都在白名单中")
        except AssertionError as e:
            test_logger.failed(str(e))


class TestRegisterExtractionQuality:
    """寄存器提取质量测试"""

    def test_gpioa_has_crl(self, sample_pdf_path, test_logger):
        """GPIOA 应包含 CRL 寄存器"""
        test_logger.start().set_input(pdf_path=str(sample_pdf_path))

        from extractors.pdf_to_svd_json import PdfToSvdJsonExtractor
        extractor = PdfToSvdJsonExtractor(llm=None)

        from extractors.pdf_parser import PDFParser
        parser = PDFParser(str(sample_pdf_path))
        parsed = parser.parse()

        doc = extractor.extract_from_parsed(parsed)
        gpioa = next((p for p in doc.peripherals if p.name == "GPIOA"), None)

        if not gpioa:
            test_logger.skipped("未提取到 GPIOA")
            return

        try:
            crl = assert_register_exists(gpioa.to_dict(), "CRL")
            test_logger.set_actual(crl_found=True)
            test_logger.passed("GPIOA 包含 CRL 寄存器")
        except AssertionError as e:
            test_logger.failed(str(e))

    def test_gpioa_crl_offset_zero(self, sample_pdf_path, test_logger):
        """GPIOA.CRL 偏移应为 0x00"""
        test_logger.start().set_input(pdf_path=str(sample_pdf_path))

        from extractors.pdf_to_svd_json import PdfToSvdJsonExtractor
        extractor = PdfToSvdJsonExtractor(llm=None)

        from extractors.pdf_parser import PDFParser
        parser = PDFParser(str(sample_pdf_path))
        parsed = parser.parse()

        doc = extractor.extract_from_parsed(parsed)
        gpioa = next((p for p in doc.peripherals if p.name == "GPIOA"), None)

        if not gpioa:
            test_logger.skipped("未提取到 GPIOA")
            return

        crl = next((r for r in gpioa.registers if r.name == "CRL"), None)
        if not crl:
            test_logger.skipped("GPIOA 中未找到 CRL")
            return

        assert crl.address_offset == 0, f"CRL 偏移应为 0x00，实际: {hex(crl.address_offset)}"
        test_logger.set_actual(crl_offset=hex(crl.address_offset))
        test_logger.passed("CRL 偏移地址正确: 0x00")

    def test_register_count_reasonable(self, sample_pdf_path, test_logger):
        """每个外设的寄存器数量应在合理范围内"""
        test_logger.start().set_input(pdf_path=str(sample_pdf_path))

        from extractors.pdf_to_svd_json import PdfToSvdJsonExtractor
        extractor = PdfToSvdJsonExtractor(llm=None)

        from extractors.pdf_parser import PDFParser
        parser = PDFParser(str(sample_pdf_path))
        parsed = parser.parse()

        doc = extractor.extract_from_parsed(parsed)

        issues = []
        for p in doc.peripherals:
            count = len(p.registers)
            if count == 0:
                issues.append(f"{p.name}: 无寄存器")
            elif count > 50:
                issues.append(f"{p.name}: 寄存器过多 ({count} 个)")

        test_logger.set_actual(
            total_peripherals=len(doc.peripherals),
            issues_found=len(issues),
        )

        if issues:
            test_logger.failed("部分外设寄存器数量异常", issues=issues)
        else:
            test_logger.passed("所有外设寄存器数量合理")


class TestBaseAddressCorrectness:
    """基地址正确性测试"""

    def test_gpioa_base_address(self, sample_pdf_path, test_logger):
        """GPIOA 基地址应为 0x40010800"""
        test_logger.start().set_input(pdf_path=str(sample_pdf_path))

        from extractors.pdf_to_svd_json import PdfToSvdJsonExtractor
        extractor = PdfToSvdJsonExtractor(llm=None)

        from extractors.pdf_parser import PDFParser
        parser = PDFParser(str(sample_pdf_path))
        parsed = parser.parse()

        doc = extractor.extract_from_parsed(parsed)
        gpioa = next((p for p in doc.peripherals if p.name == "GPIOA"), None)

        if not gpioa:
            test_logger.skipped("未提取到 GPIOA")
            return

        expected = 0x40010800
        if gpioa.base_address != expected:
            test_logger.failed(
                f"GPIOA 基地址错误",
                issues=[f"期望: {hex(expected)}, 实际: {hex(gpioa.base_address)}"]
            )
        else:
            test_logger.set_actual(base_address=hex(gpioa.base_address))
            test_logger.passed(f"GPIOA 基地址正确: {hex(gpioa.base_address)}")
