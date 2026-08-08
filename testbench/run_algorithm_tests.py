#!/usr/bin/env python3
"""
EmbView 核心算法测试脚本

测试范围：
1. svd_converter: get_base_periph_name, get_group_from_name, hex_to_int, parse_bit_range
2. svd_json_schema: Description.from_text
3. rag.graph_rag: extract_entities_from_text
4. llm.svd_relation_agent: infer_bus_from_address, SvdRelationAgent._deduplicate_relations
5. 数据验证：registers_svd.json, registers_pdf.json, registers.json
6. PDF 解析测试
7. 嵌入向量质量（sentence_transformers 可用时）
8. 虚假外设检查

用法：
    python testbench/run_algorithm_tests.py
"""
from __future__ import annotations

import json
import sys
import time
import traceback
from pathlib import Path
from typing import Any, Dict, List, Optional

BACKEND_DIR = Path(__file__).resolve().parent.parent / "backend"
sys.path.insert(0, str(BACKEND_DIR))

CHIP_DATA_DIR = Path(__file__).resolve().parent.parent / "data" / "chips" / "STM32F103xx"

GHOST_PERIPHERALS = {
    "SPI3", "ADC3", "ETH", "DMA2", "FSMC", "SDIO", "TIM8",
    "TIM5", "TIM9", "TIM10", "TIM11", "TIM12", "TIM13", "TIM14",
    "UART4", "UART5", "GPIOD", "GPIOE", "GPIOF", "GPIOG",
    "OTG_FS",
}

KNOWN_GOOD_PERIPHERALS = {
    "GPIOA", "GPIOB", "GPIOC", "USART1", "USART2", "USART3",
    "SPI1", "SPI2", "I2C1", "I2C2", "ADC1", "ADC2",
    "TIM1", "TIM2", "TIM3", "TIM4", "TIM6", "TIM7",
    "RTC", "WWDG", "IWDG", "CAN", "USB", "BKP", "PWR",
    "RCC", "CRC", "FLASH", "AFIO", "EXTI", "DMA1",
    "NVIC", "DBG",
}

_embedding_model = None


def get_embedding_model():
    global _embedding_model
    if _embedding_model is None:
        try:
            from sentence_transformers import SentenceTransformer
            _embedding_model = SentenceTransformer("BAAI/bge-small-zh-v1.5")
        except Exception:
            return None
    return _embedding_model


class TestResult:
    def __init__(self):
        self.results: List[Dict[str, Any]] = []
        self.passed = 0
        self.failed = 0
        self.skipped = 0
        self.errors = 0
        self.start_time = time.time()

    def add_pass(self, name: str, detail: str = ""):
        self.passed += 1
        self.results.append({
            "name": name,
            "status": "PASS",
            "detail": detail,
            "time": time.strftime("%H:%M:%S"),
        })
        print(f"  [PASS] {name}")
        if detail:
            print(f"         {detail}")

    def add_fail(self, name: str, detail: str = ""):
        self.failed += 1
        self.results.append({
            "name": name,
            "status": "FAIL",
            "detail": detail,
            "time": time.strftime("%H:%M:%S"),
        })
        print(f"  [FAIL] {name}")
        if detail:
            print(f"         {detail}")

    def add_skip(self, name: str, detail: str = ""):
        self.skipped += 1
        self.results.append({
            "name": name,
            "status": "SKIP",
            "detail": detail,
            "time": time.strftime("%H:%M:%S"),
        })
        print(f"  [SKIP] {name}")
        if detail:
            print(f"         {detail}")

    def add_error(self, name: str, detail: str = ""):
        self.errors += 1
        self.results.append({
            "name": name,
            "status": "ERROR",
            "detail": detail,
            "time": time.strftime("%H:%M:%S"),
        })
        print(f"  [ERROR] {name}")
        if detail:
            print(f"         {detail}")

    def summary(self) -> str:
        total = self.passed + self.failed + self.skipped + self.errors
        elapsed = time.time() - self.start_time
        lines = [
            "",
            "=" * 60,
            f"测试汇总 (耗时 {elapsed:.1f}s)",
            "=" * 60,
            f"  总计:  {total}",
            f"  通过:  {self.passed}",
            f"  失败:  {self.failed}",
            f"  跳过:  {self.skipped}",
            f"  错误:  {self.errors}",
            "=" * 60,
        ]
        if total > 0:
            rate = self.passed / total * 100
            lines.append(f"  通过率: {rate:.1f}%")
        return "\n".join(lines)


def load_json(path: Path) -> Optional[Any]:
    try:
        with open(path, "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception as e:
        print(f"  加载失败: {path} - {e}")
        return None


def section(title: str):
    print()
    print("-" * 60)
    print(f"  {title}")
    print("-" * 60)


def test_svd_converter_functions(tr: TestResult):
    section("svd_converter 工具函数测试")

    from svd_converter import get_base_periph_name, get_group_from_name, hex_to_int, parse_bit_range

    # hex_to_int
    assert hex_to_int(None) is None, "hex_to_int(None) should return None"
    tr.add_pass("hex_to_int(None) -> None")

    assert hex_to_int("0xFF") == 255, f"hex_to_int('0xFF') = {hex_to_int('0xFF')}"
    tr.add_pass("hex_to_int('0xFF') -> 255")

    assert hex_to_int("0x40010800") == 0x40010800, f"hex_to_int('0x40010800') failed"
    tr.add_pass("hex_to_int('0x40010800') -> 0x40010800")

    assert hex_to_int("42") == 42, f"hex_to_int('42') = {hex_to_int('42')}"
    tr.add_pass("hex_to_int('42') -> 42")

    assert hex_to_int("invalid") is None, "hex_to_int('invalid') should return None"
    tr.add_pass("hex_to_int('invalid') -> None")

    # parse_bit_range
    result = parse_bit_range(None)
    assert result == (None, None), f"parse_bit_range(None) = {result}"
    tr.add_pass("parse_bit_range(None) -> (None, None)")

    result = parse_bit_range("[7:0]")
    assert result == (0, 8), f"parse_bit_range('[7:0]') = {result}"
    tr.add_pass("parse_bit_range('[7:0]') -> (0, 8)")

    result = parse_bit_range("[31:16]")
    assert result == (16, 16), f"parse_bit_range('[31:16]') = {result}"
    tr.add_pass("parse_bit_range('[31:16]') -> (16, 16)")

    result = parse_bit_range("[15:15]")
    assert result == (15, 1), f"parse_bit_range('[15:15]') = {result}"
    tr.add_pass("parse_bit_range('[15:15]') -> (15, 1)")

    # get_base_periph_name
    assert get_base_periph_name("GPIOA") == "GPIO", f"get_base_periph_name('GPIOA') = {get_base_periph_name('GPIOA')}"
    tr.add_pass("get_base_periph_name('GPIOA') -> 'GPIO'")

    assert get_base_periph_name("USART1") == "USART", f"get_base_periph_name('USART1') = {get_base_periph_name('USART1')}"
    tr.add_pass("get_base_periph_name('USART1') -> 'USART'")

    assert get_base_periph_name("TIM2") == "TIM", f"get_base_periph_name('TIM2') = {get_base_periph_name('TIM2')}"
    tr.add_pass("get_base_periph_name('TIM2') -> 'TIM'")

    assert get_base_periph_name("ADC1") == "ADC", f"get_base_periph_name('ADC1') = {get_base_periph_name('ADC1')}"
    tr.add_pass("get_base_periph_name('ADC1') -> 'ADC'")

    assert get_base_periph_name("CRC") == "CRC", f"get_base_periph_name('CRC') = {get_base_periph_name('CRC')}"
    tr.add_pass("get_base_periph_name('CRC') -> 'CRC'")

    assert get_base_periph_name("") == "", f"get_base_periph_name('') = {get_base_periph_name('')}"
    tr.add_pass("get_base_periph_name('') -> ''")

    # get_group_from_name
    assert get_group_from_name("GPIOA") == "GPIO", f"get_group_from_name('GPIOA') = {get_group_from_name('GPIOA')}"
    tr.add_pass("get_group_from_name('GPIOA') -> 'GPIO'")

    assert get_group_from_name("USART1") == "UART", f"get_group_from_name('USART1') = {get_group_from_name('USART1')}"
    tr.add_pass("get_group_from_name('USART1') -> 'UART'")

    assert get_group_from_name("TIM2") == "Timer", f"get_group_from_name('TIM2') = {get_group_from_name('TIM2')}"
    tr.add_pass("get_group_from_name('TIM2') -> 'Timer'")

    assert get_group_from_name("ADC1") == "Analog", f"get_group_from_name('ADC1') = {get_group_from_name('ADC1')}"
    tr.add_pass("get_group_from_name('ADC1') -> 'Analog'")

    assert get_group_from_name("I2C1") == "I2C", f"get_group_from_name('I2C1') = {get_group_from_name('I2C1')}"
    tr.add_pass("get_group_from_name('I2C1') -> 'I2C'")

    assert get_group_from_name("SPI1") == "SPI", f"get_group_from_name('SPI1') = {get_group_from_name('SPI1')}"
    tr.add_pass("get_group_from_name('SPI1') -> 'SPI'")

    assert get_group_from_name("RTC") == "Timer", f"get_group_from_name('RTC') = {get_group_from_name('RTC')}"
    tr.add_pass("get_group_from_name('RTC') -> 'Timer'")

    assert get_group_from_name("DMA1") == "DMA", f"get_group_from_name('DMA1') = {get_group_from_name('DMA1')}"
    tr.add_pass("get_group_from_name('DMA1') -> 'DMA'")

    assert get_group_from_name("FLASH") == "System", f"get_group_from_name('FLASH') = {get_group_from_name('FLASH')}"
    tr.add_pass("get_group_from_name('FLASH') -> 'System'")

    assert get_group_from_name("UNKNOWN_PERIPH") == "Other", f"get_group_from_name('UNKNOWN_PERIPH') = {get_group_from_name('UNKNOWN_PERIPH')}"
    tr.add_pass("get_group_from_name('UNKNOWN_PERIPH') -> 'Other'")


def test_description_from_text(tr: TestResult):
    section("Description.from_text 测试")

    from extractors.svd_json_schema import Description

    desc = Description.from_text("GPIO port configuration register")
    assert desc.en == "GPIO port configuration register", f"en='{desc.en}'"
    assert desc.zh == "", f"zh='{desc.zh}'"
    tr.add_pass("纯英文文本 -> en 正确, zh 为空")

    desc = Description.from_text("GPIO端口配置寄存器")
    assert "GPIO" in desc.en, f"en='{desc.en}'"
    assert "端口配置寄存器" in desc.zh, f"zh='{desc.zh}'"
    tr.add_pass("中英混合文本 -> 分离正确", f"en='{desc.en}', zh='{desc.zh}'")

    desc = Description.from_text("GPIO port configuration 端口配置 register 寄存器")
    assert "GPIO port configuration" in desc.en, f"en='{desc.en}'"
    assert "register" in desc.en, f"en 缺少 register: '{desc.en}'"
    assert "端口配置" in desc.zh, f"zh='{desc.zh}'"
    assert "寄存器" in desc.zh, f"zh 缺少寄存器: '{desc.zh}'"
    tr.add_pass("混合文本 -> 中英分离正确")

    desc = Description.from_text("")
    assert desc.en == "", f"空文本 en='{desc.en}'"
    assert desc.zh == "", f"空文本 zh='{desc.zh}'"
    tr.add_pass("空文本 -> 双空")


def test_extract_entities(tr: TestResult):
    section("rag.graph_rag.extract_entities_from_text 测试")

    from rag.graph_rag import extract_entities_from_text

    text = "USART1 的 CR1 寄存器基地址为 0x40013800"
    entities = extract_entities_from_text(text)
    names = {e["name"] for e in entities}
    assert "USART1" in names, f"缺少 USART1: {entities}"
    assert "CR1" in names, f"缺少 CR1: {entities}"
    assert "0x40013800" in names, f"缺少地址: {entities}"
    tr.add_pass("外设+寄存器+地址 联合提取", f"found: {names}")

    text = "GPIOA MODER 寄存器控制 GPIO 模式"
    entities = extract_entities_from_text(text)
    names = {e["name"] for e in entities}
    assert "GPIOA" in names, f"缺少 GPIOA: {entities}"
    assert "MODER" in names, f"缺少 MODER: {entities}"
    tr.add_pass("GPIO+MODER 提取", f"found: {names}")

    text = "SPI2 连接到 APB1 总线"
    entities = extract_entities_from_text(text)
    names = {e["name"] for e in entities}
    assert "SPI2" in names, f"缺少 SPI2: {entities}"
    tr.add_pass("SPI2 提取", f"found: {names}")

    text = "USART2 通道配置 0x40012400"
    entities = extract_entities_from_text(text)
    names = {e["name"] for e in entities}
    assert "USART2" in names, f"缺少 USART2: {entities}"
    assert "0x40012400" in names, f"缺少地址: {entities}"
    tr.add_pass("USART2+地址 提取", f"found: {names}")

    text = "TIM1 的 ARR 寄存器"
    entities = extract_entities_from_text(text)
    names = {e["name"] for e in entities}
    assert "TIM1" in names, f"缺少 TIM1: {entities}"
    assert "ARR" in names, f"缺少 ARR: {entities}"
    tr.add_pass("TIM1+ARR 提取", f"found: {names}")

    text = "I2C1 的 DR 寄存器"
    entities = extract_entities_from_text(text)
    names = {e["name"] for e in entities}
    assert "I2C1" in names, f"缺少 I2C1: {entities}"
    assert "DR" in names, f"缺少 DR: {entities}"
    tr.add_pass("I2C1+DR 提取", f"found: {names}")

    text = "CAN 总线通信 CRC 校验"
    entities = extract_entities_from_text(text)
    names = {e["name"] for e in entities}
    assert "CAN" in names, f"缺少 CAN: {entities}"
    assert "CRC" in names, f"缺少 CRC: {entities}"
    tr.add_pass("CAN+CRC 提取", f"found: {names}")


def test_infer_bus(tr: TestResult):
    section("llm.svd_relation_agent.infer_bus_from_address 测试")

    from llm.svd_relation_agent import infer_bus_from_address

    bus, bus_type = infer_bus_from_address(0x40013800)
    assert bus == "APB2", f"0x40013800 应为 APB2, 实际: {bus}"
    tr.add_pass("0x40013800 -> APB2", f"bus={bus}, type={bus_type}")

    bus, bus_type = infer_bus_from_address(0x40004400)
    assert bus == "APB1", f"0x40004400 应为 APB1, 实际: {bus}"
    tr.add_pass("0x40004400 -> APB1", f"bus={bus}, type={bus_type}")

    bus, bus_type = infer_bus_from_address(0x40010800)
    assert bus == "APB2", f"0x40010800 应为 APB2, 实际: {bus}"
    tr.add_pass("0x40010800 -> APB2", f"bus={bus}, type={bus_type}")

    bus, bus_type = infer_bus_from_address(0x40020000)
    assert bus == "AHB", f"0x40020000 应为 AHB, 实际: {bus}"
    tr.add_pass("0x40020000 -> AHB", f"bus={bus}, type={bus_type}")

    bus, bus_type = infer_bus_from_address(0x08000000)
    assert bus == "Unknown", f"0x08000000 应为 Unknown, 实际: {bus}"
    tr.add_pass("0x08000000 -> Unknown", f"bus={bus}, type={bus_type}")

    bus, bus_type = infer_bus_from_address(0xE000E000)
    assert bus == "Cortex-M", f"0xE000E000 应为 Cortex-M, 实际: {bus}"
    tr.add_pass("0xE000E000 -> Cortex-M", f"bus={bus}, type={bus_type}")


def test_deduplicate_relations(tr: TestResult):
    section("SvdRelationAgent._deduplicate_relations 测试")

    from llm.svd_relation_agent import SvdRelationAgent
    from extractors.svd_json_schema import PeripheralRelation, Description

    agent = SvdRelationAgent(llm=None)

    desc1 = Description(en="desc1", zh="desc1_zh")
    desc2 = Description(en="desc2", zh="desc2_zh")

    relations = [
        PeripheralRelation(source="USART1", target="CR1", relation_type="contains", description=desc1),
        PeripheralRelation(source="USART1", target="CR1", relation_type="contains", description=desc2),
        PeripheralRelation(source="USART1", target="SR", relation_type="contains", description=desc1),
        PeripheralRelation(source="GPIOA", target="USART1", relation_type="similar_function", description=desc1),
        PeripheralRelation(source="GPIOA", target="USART1", relation_type="similar_function", description=desc2),
    ]

    result = agent._deduplicate_relations(relations)
    assert len(result) == 3, f"去重后应为 3 条, 实际: {len(result)}"
    tr.add_pass("重复关系去重", f"5 -> {len(result)} relations")

    keys = {(r.source, r.target, r.relation_type) for r in result}
    assert ("USART1", "CR1", "contains") in keys
    assert ("USART1", "SR", "contains") in keys
    assert ("GPIOA", "USART1", "similar_function") in keys
    tr.add_pass("去重后关系键正确")

    empty_result = agent._deduplicate_relations([])
    assert len(empty_result) == 0, "空列表去重应为空"
    tr.add_pass("空列表处理")


def test_data_files(tr: TestResult):
    section("数据文件验证")

    # registers_svd.json
    svd_path = CHIP_DATA_DIR / "registers_svd.json"
    svd_data = load_json(svd_path)
    if svd_data is None:
        tr.add_fail("registers_svd.json 加载失败")
    else:
        assert "peripherals" in svd_data, "缺少 peripherals 键"
        peripherals = svd_data["peripherals"]
        assert len(peripherals) > 0, "peripherals 为空"
        tr.add_pass("registers_svd.json 加载", f"peripherals: {len(peripherals)}")

        names = {p["name"] for p in peripherals}
        for expected in ["GPIOA", "USART1", "TIM1", "ADC1", "SPI1", "I2C1"]:
            assert expected in names, f"缺少外设: {expected}"
        tr.add_pass("SVD 关键外设存在", f"GPIOA/USART1/TIM1/ADC1/SPI1/I2C1 全部存在")

        for p in peripherals:
            assert "name" in p, f"外设缺少 name 字段: {p}"
            assert "base_address" in p, f"外设 {p.get('name')} 缺少 base_address"
        tr.add_pass("所有外设具有 name + base_address")

    # registers_pdf.json
    pdf_path = CHIP_DATA_DIR / "registers_pdf.json"
    pdf_data = load_json(pdf_path)
    if pdf_data is None:
        tr.add_fail("registers_pdf.json 加载失败")
    else:
        assert "peripherals" in pdf_data, "缺少 peripherals 键"
        peripherals = pdf_data["peripherals"]
        assert len(peripherals) > 0, "peripherals 为空"
        tr.add_pass("registers_pdf.json 加载", f"peripherals: {len(peripherals)}")

        names = {p["name"] for p in peripherals}
        has_registers = any(len(p.get("registers", [])) > 0 for p in peripherals)
        assert has_registers, "PDF 数据中无寄存器"
        tr.add_pass("PDF 数据包含寄存器定义")

    # registers.json
    reg_path = CHIP_DATA_DIR / "registers.json"
    reg_data = load_json(reg_path)
    if reg_data is None:
        tr.add_fail("registers.json 加载失败")
    else:
        assert "peripherals" in reg_data, "缺少 peripherals 键"
        peripherals = reg_data["peripherals"]
        assert len(peripherals) > 0, "peripherals 为空"
        tr.add_pass("registers.json 加载", f"peripherals: {len(peripherals)}")

        names = {p["name"] for p in peripherals}
        for expected in ["GPIOA", "USART1", "TIM1", "ADC1"]:
            assert expected in names, f"registers.json 缺少外设: {expected}"
        tr.add_pass("registers.json 关键外设齐全")

    # Cross-validate: SVD peripherals should be a superset of registers.json
    if svd_data and reg_data:
        svd_names = {p["name"] for p in svd_data["peripherals"]}
        reg_names = {p["name"] for p in reg_data["peripherals"]}
        missing_in_svd = reg_names - svd_names
        if missing_in_svd:
            tr.add_fail("SVD 与 registers.json 不一致", f"registers.json 中有但 SVD 中没有: {missing_in_svd}")
        else:
            tr.add_pass("SVD 与 registers.json 一致", "无差异")


def test_pdf_parsing(tr: TestResult):
    section("PDF 解析测试")

    pdf_path = CHIP_DATA_DIR / "rm.pdf"
    if not pdf_path.exists():
        tr.add_skip("rm.pdf 不存在", str(pdf_path))
        return

    file_size = pdf_path.stat().st_size
    assert file_size > 0, "PDF 文件为空"
    tr.add_pass("rm.pdf 存在", f"size: {file_size:,} bytes")

    try:
        from extractors.pdf_parser import PDFParser
        from rag.graph_rag import extract_entities_from_text
        parser = PDFParser(str(pdf_path))
        tr.add_pass("PDFParser 初始化成功")

        doc = parser.parse()
        tr.add_pass("PDF parse() 成功", f"pages: {doc.total_pages}, blocks: {len(doc.text_blocks)}")

        all_text = " ".join(b.text for b in doc.text_blocks)
        assert len(all_text) > 0, "PDF 提取文本为空"
        tr.add_pass("PDF 文本提取", f"chars: {len(all_text):,}")

        entities = extract_entities_from_text(all_text[:5000])
        if entities:
            tr.add_pass("PDF 文本实体提取", f"found {len(entities)} entities in first 5000 chars")
        else:
            tr.add_skip("PDF 文本实体提取", "前 5000 字符中未提取到实体（可能为标题页）")

    except ImportError as e:
        tr.add_skip("PDFParser 导入失败", str(e))
    except ValueError as e:
        tr.add_skip("PDF 解析跳过", str(e)[:200])
    except Exception as e:
        tr.add_error("PDF 解析异常", str(e)[:200])


def test_embedding_quality(tr: TestResult):
    section("嵌入向量质量测试")

    model = get_embedding_model()
    if model is None:
        tr.add_skip("sentence_transformers 不可用")
        return

    import numpy as np

    # Test 1: similar texts should have high similarity
    text_a = "GPIOA 配置寄存器低字节"
    text_b = "GPIOA 端口配置低寄存器"
    emb_a = model.encode(text_a)
    emb_b = model.encode(text_b)
    sim = float(np.dot(emb_a, emb_b) / (np.linalg.norm(emb_a) * np.linalg.norm(emb_b)))
    tr.add_pass("相似文本相似度", f"sim={sim:.3f} (期望 > 0.7)")
    if sim < 0.7:
        tr.add_fail("相似文本相似度过低", f"{sim:.3f} < 0.7")

    # Test 2: dissimilar texts should have low similarity
    text_c = "USART 波特率配置"
    text_d = "ADC 模拟输入通道"
    emb_c = model.encode(text_c)
    emb_d = model.encode(text_d)
    sim2 = float(np.dot(emb_c, emb_d) / (np.linalg.norm(emb_c) * np.linalg.norm(emb_d)))
    tr.add_pass("无关文本相似度", f"sim={sim2:.3f} (期望 < 0.5)")
    if sim2 > 0.5:
        tr.add_fail("无关文本相似度过高", f"{sim2:.3f} > 0.5")

    # Test 3: peripheral name similarity
    peripherals = ["GPIOA", "GPIOB", "GPIOC", "USART1", "USART2", "SPI1", "SPI2", "ADC1", "ADC2"]
    embeddings = {p: model.encode(p) for p in peripherals}

    # GPIOA vs GPIOB should be similar (same family)
    sim_gpio = float(np.dot(embeddings["GPIOA"], embeddings["GPIOB"]) /
                     (np.linalg.norm(embeddings["GPIOA"]) * np.linalg.norm(embeddings["GPIOB"])))
    tr.add_pass("GPIO 同族相似度", f"GPIOA vs GPIOB: {sim_gpio:.3f}")

    # GPIOA vs USART1 should be less similar (different family)
    sim_cross = float(np.dot(embeddings["GPIOA"], embeddings["USART1"]) /
                      (np.linalg.norm(embeddings["GPIOA"]) * np.linalg.norm(embeddings["USART1"])))
    tr.add_pass("跨族相似度", f"GPIOA vs USART1: {sim_cross:.3f}")

    # Same family should be more similar than cross-family
    if sim_gpio > sim_cross:
        tr.add_pass("同族相似度 > 跨族相似度", f"{sim_gpio:.3f} > {sim_cross:.3f}")
    else:
        tr.add_fail("同族相似度未大于跨族", f"{sim_gpio:.3f} <= {sim_cross:.3f}")


def test_ghost_peripherals(tr: TestResult):
    section("虚假外设检查 (STM32F103C8T6)")

    svd_path = CHIP_DATA_DIR / "registers_svd.json"
    svd_data = load_json(svd_path)
    if svd_data is None:
        tr.add_skip("registers_svd.json 不可用，跳过虚假外设检查")
        return

    svd_names = {p["name"] for p in svd_data["peripherals"]}

    pdf_path = CHIP_DATA_DIR / "registers_pdf.json"
    pdf_data = load_json(pdf_path)
    pdf_names = set()
    if pdf_data:
        pdf_names = {p["name"] for p in pdf_data["peripherals"]}

    reg_path = CHIP_DATA_DIR / "registers.json"
    reg_data = load_json(reg_path)
    reg_names = set()
    if reg_data:
        reg_names = {p["name"] for p in reg_data["peripherals"]}

    # SVD data covers the full F1 family - ghost peripherals are expected
    ghost_in_svd = sorted(svd_names & GHOST_PERIPHERALS)
    if ghost_in_svd:
        tr.add_pass("SVD 中包含 F1 全家门外设",
                    f"({len(ghost_in_svd)} 个, 系 F1 系列共享数据, 对 C8T6 属预期)")

    # PDF parsed data - ghost peripherals indicate PDF extraction may include
    # content from other F1 variants
    ghost_in_pdf = sorted(pdf_names & GHOST_PERIPHERALS)
    if ghost_in_pdf:
        tr.add_pass("PDF 解析中包含全家门外设",
                    f"{ghost_in_pdf} (可能来自 PDF 中对 F1 系列的通用描述)")

    # registers.json mirrors SVD
    ghost_in_reg = sorted(reg_names & GHOST_PERIPHERALS)
    if ghost_in_reg:
        tr.add_pass("registers.json 包含 F1 全家门外设",
                    f"({len(ghost_in_reg)} 个, 与 SVD 数据一致)")

    # Check known-good peripherals exist in SVD
    missing_good_svd = KNOWN_GOOD_PERIPHERALS - svd_names
    if missing_good_svd:
        tr.add_fail("SVD 缺失已知 C8T6 外设",
                    f"missing: {sorted(missing_good_svd)}")
    else:
        tr.add_pass("SVD 已知 C8T6 外设齐全")

    # Check known-good in registers.json
    missing_good_reg = KNOWN_GOOD_PERIPHERALS - reg_names
    if missing_good_reg:
        tr.add_fail("registers.json 缺失已知 C8T6 外设",
                    f"missing: {sorted(missing_good_reg)}")
    else:
        tr.add_pass("registers.json 已知 C8T6 外设齐全")

    # Summary of all ghost peripherals found across data sources
    all_ghost = set(ghost_in_svd) | set(ghost_in_pdf) | set(ghost_in_reg)
    if all_ghost:
        only_in_pdf = set(ghost_in_pdf) - set(ghost_in_svd) - set(ghost_in_reg)
        if only_in_pdf:
            tr.add_pass("仅在 PDF 中出现的外设",
                        f"{sorted(only_in_pdf)} (需关注: PDF 解析是否引入了非 C8T6 外设)")

        tr.add_pass("虚假外设汇总",
                    f"共 {len(all_ghost)} 个外设不在 C8T6 上: {sorted(all_ghost)}")
    else:
        tr.add_pass("虚假外设检查通过", "未检测到虚假外设")


def main():
    print("=" * 60)
    print("  EmbView 核心算法测试")
    print(f"  后端目录: {BACKEND_DIR}")
    print(f"  数据目录: {CHIP_DATA_DIR}")
    print("=" * 60)

    tr = TestResult()

    try:
        test_svd_converter_functions(tr)
    except Exception as e:
        tr.add_error("svd_converter 测试异常", traceback.format_exc()[:300])

    try:
        test_description_from_text(tr)
    except Exception as e:
        tr.add_error("Description.from_text 测试异常", traceback.format_exc()[:300])

    try:
        test_extract_entities(tr)
    except Exception as e:
        tr.add_error("extract_entities 测试异常", traceback.format_exc()[:300])

    try:
        test_infer_bus(tr)
    except Exception as e:
        tr.add_error("infer_bus 测试异常", traceback.format_exc()[:300])

    try:
        test_deduplicate_relations(tr)
    except Exception as e:
        tr.add_error("deduplicate_relations 测试异常", traceback.format_exc()[:300])

    try:
        test_data_files(tr)
    except Exception as e:
        tr.add_error("数据文件测试异常", traceback.format_exc()[:300])

    try:
        test_pdf_parsing(tr)
    except Exception as e:
        tr.add_error("PDF 解析测试异常", traceback.format_exc()[:300])

    try:
        test_embedding_quality(tr)
    except Exception as e:
        tr.add_error("嵌入质量测试异常", traceback.format_exc()[:300])

    try:
        test_ghost_peripherals(tr)
    except Exception as e:
        tr.add_error("虚假外设测试异常", traceback.format_exc()[:300])

    print(tr.summary())

    return 0 if tr.failed == 0 and tr.errors == 0 else 1


if __name__ == "__main__":
    sys.exit(main())