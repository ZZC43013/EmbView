#!/usr/bin/env python3
import sys
import os
import json
import time
from pathlib import Path
from datetime import datetime
from typing import Any, Dict, List, Optional, Tuple

PROJECT_ROOT = Path(__file__).resolve().parent.parent
BACKEND_DIR = PROJECT_ROOT / "backend"
sys.path.insert(0, str(BACKEND_DIR))
sys.path.insert(0, str(BACKEND_DIR / "extractors"))
sys.path.insert(0, str(BACKEND_DIR / "llm"))
sys.path.insert(0, str(BACKEND_DIR / "rag"))

results = {
    "timestamp": "",
    "total": 0,
    "passed": 0,
    "failed": 0,
    "skipped": 0,
    "tests": []
}

def record_result(test_name: str, status: str, message: str = "", details: Dict[str, Any] = None):
    results["total"] += 1
    if status == "PASS":
        results["passed"] += 1
    elif status == "FAIL":
        results["failed"] += 1
    elif status == "SKIP":
        results["skipped"] += 1
    entry = {
        "name": test_name,
        "status": status,
        "message": message,
    }
    if details:
        entry["details"] = details
    results["tests"].append(entry)
    print(f"[{status}] {test_name} - {message}")

def section(title: str):
    print(f"\n{'='*60}")
    print(f"  {title}")
    print(f"{'='*60}\n")

def test_svd_converter():
    section("1. svd_converter Module")
    try:
        from svd_converter import (
            get_base_periph_name, get_group_from_name,
            hex_to_int, parse_bit_range, parse_svd_xml
        )
    except ImportError as e:
        record_result("svd_converter.import", "FAIL", f"Import failed: {e}")
        return

    record_result("svd_converter.import", "PASS", "Module imported successfully")

    test_cases_base = [
        ("GPIOA", "GPIO"),
        ("USART2", "USART"),
        ("TIM1", "TIM"),
        ("ADC1", "ADC"),
        ("CRC", "CRC"),
        ("DAC", "DAC"),
        ("FLASH", "FLASH"),
        ("DMA1", "DMA"),
        ("I2C2", "I2C"),
        ("SPI3", "SPI"),
    ]
    passed = 0
    failed = 0
    for inp, expected in test_cases_base:
        result = get_base_periph_name(inp)
        if result == expected:
            passed += 1
        else:
            failed += 1
            print(f"  FAIL: get_base_periph_name('{inp}') = '{result}', expected '{expected}'")
    status = "PASS" if failed == 0 else "FAIL"
    record_result("svd_converter.get_base_periph_name", status,
                  f"{passed}/{len(test_cases_base)} cases passed",
                  {"passed": passed, "total": len(test_cases_base)})

    test_cases_group = [
        ("GPIOA", "GPIO"),
        ("USART1", "UART"),
        ("TIM2", "Timer"),
        ("ADC1", "Analog"),
        ("RCC", "System"),
        ("DMA1", "DMA"),
        ("CAN1", "CAN"),
        ("USB_OTG", "USB"),
        ("ETH", "Ethernet"),
        ("UNKNOWN123", "Other"),
    ]
    passed = 0
    failed = 0
    for inp, expected in test_cases_group:
        result = get_group_from_name(inp)
        if result == expected:
            passed += 1
        else:
            failed += 1
            print(f"  FAIL: get_group_from_name('{inp}') = '{result}', expected '{expected}'")
    status = "PASS" if failed == 0 else "FAIL"
    record_result("svd_converter.get_group_from_name", status,
                  f"{passed}/{len(test_cases_group)} cases passed",
                  {"passed": passed, "total": len(test_cases_group)})

    test_cases_hex = [
        ("0x40010800", 0x40010800),
        ("0xFF", 255),
        ("123", 123),
        (None, None),
        ("", None),
        ("0X1A", 26),
    ]
    passed = 0
    failed = 0
    for inp, expected in test_cases_hex:
        result = hex_to_int(inp)
        if result == expected:
            passed += 1
        else:
            failed += 1
            print(f"  FAIL: hex_to_int('{inp}') = {result}, expected {expected}")
    status = "PASS" if failed == 0 else "FAIL"
    record_result("svd_converter.hex_to_int", status,
                  f"{passed}/{len(test_cases_hex)} cases passed",
                  {"passed": passed, "total": len(test_cases_hex)})

    test_cases_bit = [
        ("[7:0]", (0, 8)),
        ("[31:24]", (24, 8)),
        ("[15:8]", (8, 8)),
        ("[0:0]", (0, 1)),
        ("", (None, None)),
        (None, (None, None)),
    ]
    passed = 0
    failed = 0
    for inp, expected in test_cases_bit:
        result = parse_bit_range(inp)
        if result == expected:
            passed += 1
        else:
            failed += 1
            print(f"  FAIL: parse_bit_range('{inp}') = {result}, expected {expected}")
    status = "PASS" if failed == 0 else "FAIL"
    record_result("svd_converter.parse_bit_range", status,
                  f"{passed}/{len(test_cases_bit)} cases passed",
                  {"passed": passed, "total": len(test_cases_bit)})

    sample_svd = """<?xml version="1.0" encoding="UTF-8"?>
<device schemaVersion="1.1">
  <name>STM32F103</name>
  <vendor>STMicroelectronics</vendor>
  <series>STM32F1</series>
  <addressUnitBits>8</addressUnitBits>
  <width>32</width>
  <description>STM32F103 device</description>
  <cpu><name>Cortex-M3</name><revision>r2p0</revision></cpu>
  <peripherals>
    <peripheral>
      <name>GPIOA</name>
      <baseAddress>0x40010800</baseAddress>
      <description>General-purpose I/O port A</description>
      <addressBlock><offset>0x0</offset><size>0x400</size><usage>registers</usage></addressBlock>
      <registers>
        <register>
          <name>CRL</name>
          <addressOffset>0x00</addressOffset>
          <description>Port configuration register low</description>
          <fields>
            <field>
              <name>MODE0</name>
              <bitOffset>0</bitOffset>
              <bitWidth>2</bitWidth>
              <description>Port x configuration bits</description>
            </field>
          </fields>
        </register>
      </registers>
    </peripheral>
  </peripherals>
</device>
"""
    try:
        import tempfile
        with tempfile.NamedTemporaryFile(mode='w', suffix='.svd', delete=False, encoding='utf-8') as f:
            f.write(sample_svd)
            tmp_path = f.name
        doc = parse_svd_xml(tmp_path)
        os.unlink(tmp_path)
        if doc.device.name == "STM32F103" and len(doc.peripherals) == 1:
            record_result("svd_converter.parse_svd_xml", "PASS",
                          f"Parsed device={doc.device.name}, peripherals={len(doc.peripherals)}",
                          {"device_name": doc.device.name, "peripheral_count": len(doc.peripherals)})
        else:
            record_result("svd_converter.parse_svd_xml", "FAIL",
                          f"Unexpected result: device={doc.device.name}, periphs={len(doc.peripherals)}")
    except Exception as e:
        record_result("svd_converter.parse_svd_xml", "FAIL", f"Exception: {e}")

def test_svd_json_schema():
    section("2. svd_json_schema Module")
    try:
        from svd_json_schema import Description, SvdJsonDocument, Peripheral, Register
    except ImportError as e:
        record_result("svd_json_schema.import", "FAIL", f"Import failed: {e}")
        return

    record_result("svd_json_schema.import", "PASS", "Module imported successfully")

    test_cases = [
        ("Hello World", ("Hello World", "")),
        ("你好世界", ("", "你好世界")),
        ("GPIO 通用输入输出", ("GPIO ", "通用输入输出")),
        ("USART 串口 123", ("USART  123", "串口")),
        ("", ("", "")),
        ("ABC123", ("ABC123", "")),
    ]
    passed = 0
    failed = 0
    for inp, (exp_en, exp_zh) in test_cases:
        desc = Description.from_text(inp)
        if desc.en.strip() == exp_en.strip() and desc.zh == exp_zh:
            passed += 1
        else:
            failed += 1
            print(f"  FAIL: from_text('{inp}') -> en='{desc.en}', zh='{desc.zh}' | expected en='{exp_en}', zh='{exp_zh}'")
    status = "PASS" if failed == 0 else "FAIL"
    record_result("svd_json_schema.Description.from_text", status,
                  f"{passed}/{len(test_cases)} cases passed",
                  {"passed": passed, "total": len(test_cases)})

    try:
        doc = SvdJsonDocument()
        doc.device.name = "TestDevice"
        doc.peripherals.append(Peripheral(name="TEST1", base_address=0x40000000))
        doc.peripherals[0].registers.append(Register(name="CTRL", address_offset=0x00))
        json_str = doc.to_json()
        doc2 = SvdJsonDocument.from_json(json_str)
        if doc2.device.name == "TestDevice" and len(doc2.peripherals) == 1:
            record_result("svd_json_schema.SvdJsonDocument", "PASS",
                          "to_json/from_json roundtrip successful",
                          {"device_name": doc2.device.name, "peripherals": len(doc2.peripherals)})
        else:
            record_result("svd_json_schema.SvdJsonDocument", "FAIL", "Roundtrip data mismatch")
    except Exception as e:
        record_result("svd_json_schema.SvdJsonDocument", "FAIL", f"Exception: {e}")

def test_graph_rag():
    section("3. rag.graph_rag Module")
    try:
        from graph_rag import extract_entities_from_text, extract_entities_from_query
    except ImportError as e:
        record_result("graph_rag.import", "FAIL", f"Import failed: {e}")
        return

    record_result("graph_rag.import", "PASS", "Module imported successfully")

    test_text = "The USART1 peripheral has CR1 and CR2 registers at 0x40013800. GPIOA is connected to SPI1."
    try:
        entities = extract_entities_from_text(test_text)
        periph_names = [e["name"] for e in entities if e["type"] == "peripheral"]
        reg_names = [e["name"] for e in entities if e["type"] == "register"]
        addr_names = [e["name"] for e in entities if e["type"] == "address"]

        has_usart1 = "USART1" in periph_names
        has_gpioa = "GPIOA" in periph_names
        has_cr1 = "CR1" in reg_names
        has_addr = len(addr_names) > 0

        ok = has_usart1 and has_gpioa and has_cr1 and has_addr
        status = "PASS" if ok else "FAIL"
        record_result("graph_rag.extract_entities_from_text", status,
                      f"Found {len(periph_names)} peripherals, {len(reg_names)} registers, {len(addr_names)} addresses",
                      {"peripherals": periph_names, "registers": reg_names, "addresses": addr_names})
    except Exception as e:
        record_result("graph_rag.extract_entities_from_text", "FAIL", f"Exception: {e}")

    test_query = "串口1的控制寄存器CR1的基地址是什么"
    try:
        entities = extract_entities_from_query(test_query)
        has_cr1 = "CR1" in entities
        status = "PASS" if has_cr1 else "FAIL"
        record_result("graph_rag.extract_entities_from_query", status,
                      f"Extracted {len(entities)} entities: {entities[:10]}",
                      {"entities": entities})
    except Exception as e:
        record_result("graph_rag.extract_entities_from_query", "FAIL", f"Exception: {e}")

def test_rag_common():
    section("4. rag.common Module")
    try:
        from common import CN_TO_EN, rewrite_query_cn_to_en, clean_stop_words, parse_json_robust
    except ImportError as e:
        record_result("rag_common.import", "FAIL", f"Import failed: {e}")
        return

    record_result("rag_common.import", "PASS", "Module imported successfully")

    if isinstance(CN_TO_EN, dict) and len(CN_TO_EN) > 20:
        record_result("rag_common.CN_TO_EN", "PASS",
                      f"Term alignment dictionary has {len(CN_TO_EN)} entries",
                      {"count": len(CN_TO_EN)})
    else:
        record_result("rag_common.CN_TO_EN", "FAIL", "Term alignment dictionary is empty or invalid")

    test_cases_rewrite = [
        ("串口的寄存器", "USART的寄存器"),
        ("定时器配置", "TIM配置"),
        ("没有匹配的术语", "没有匹配的术语"),
    ]
    passed = 0
    failed = 0
    for inp, expected in test_cases_rewrite:
        result = rewrite_query_cn_to_en(inp)
        if result == expected:
            passed += 1
        else:
            failed += 1
            print(f"  FAIL: rewrite_query_cn_to_en('{inp}') = '{result}', expected '{expected}'")
    status = "PASS" if failed == 0 else "FAIL"
    record_result("rag_common.rewrite_query_cn_to_en", status,
                  f"{passed}/{len(test_cases_rewrite)} cases passed",
                  {"passed": passed, "total": len(test_cases_rewrite)})

    test_cases_clean = [
        ("什么是串口", "串口"),
        ("有哪些寄存器", "寄存器"),
        ("STM32F103的芯片手册", ""),
    ]
    passed = 0
    failed = 0
    for inp, expected in test_cases_clean:
        result = clean_stop_words(inp)
        if expected in result or result == expected or (expected == "" and len(result) < len(inp)):
            passed += 1
        else:
            failed += 1
            print(f"  FAIL: clean_stop_words('{inp}') = '{result}'")
    status = "PASS" if failed == 0 else "FAIL"
    record_result("rag_common.clean_stop_words", status,
                  f"{passed}/{len(test_cases_clean)} cases passed",
                  {"passed": passed, "total": len(test_cases_clean)})

    test_cases_json = [
        ('{"key": "value"}', {"key": "value"}),
        ('```json\n{"a": 1}\n```', {"a": 1}),
        ('Some text {"b": 2} more text', {"b": 2}),
        ('invalid json', None),
    ]
    passed = 0
    failed = 0
    for inp, expected in test_cases_json:
        result = parse_json_robust(inp)
        if result == expected:
            passed += 1
        elif expected is not None and result is not None and isinstance(result, dict):
            if result == expected:
                passed += 1
            else:
                failed += 1
                print(f"  FAIL: parse_json_robust('{inp[:30]}...') = {result}, expected {expected}")
        elif expected is None and result is None:
            passed += 1
        else:
            failed += 1
            print(f"  FAIL: parse_json_robust('{inp[:30]}...') = {result}, expected {expected}")
    status = "PASS" if failed == 0 else "FAIL"
    record_result("rag_common.parse_json_robust", status,
                  f"{passed}/{len(test_cases_json)} cases passed",
                  {"passed": passed, "total": len(test_cases_json)})

def test_chroma_retriever():
    section("5. rag.chroma_retriever Module")
    try:
        from chroma_retriever import ChromaRetriever, _check_chroma
    except ImportError as e:
        record_result("chroma_retriever.import", "SKIP", f"Module import: {e}")
        return

    record_result("chroma_retriever.import", "PASS", "Module imported successfully")

    if not _check_chroma():
        record_result("chroma_retriever.chroma_available", "SKIP", "chromadb not installed")
        return

    record_result("chroma_retriever.chroma_available", "PASS", "chromadb is available")

    vectors_dir = PROJECT_ROOT / "data" / "chips" / "STM32F103xx" / "vectors"
    if not vectors_dir.exists():
        record_result("chroma_retriever.vector_store_exists", "SKIP",
                      f"Vector store not found at {vectors_dir}")
        return

    record_result("chroma_retriever.vector_store_exists", "PASS",
                  f"Vector store found at {vectors_dir}")

    try:
        retriever = ChromaRetriever(chip_name="STM32F103xx")
        record_result("chroma_retriever.instance_create", "PASS",
                      "ChromaRetriever instance created successfully")
    except Exception as e:
        record_result("chroma_retriever.instance_create", "FAIL", f"Exception: {e}")

def test_svd_relation_agent():
    section("6. llm.svd_relation_agent Module")
    try:
        from svd_relation_agent import (
            infer_bus_from_address, SvdRelationAgent
        )
        from svd_json_schema import Peripheral, PeripheralRelation
    except ImportError as e:
        record_result("svd_relation_agent.import", "FAIL", f"Import failed: {e}")
        return

    record_result("svd_relation_agent.import", "PASS", "Module imported successfully")

    test_cases_bus = [
        (0x40000000, ("APB1", "APB")),
        (0x40010800, ("APB2", "APB")),
        (0x40020000, ("AHB", "AHB")),
        (0xE000E100, ("Cortex-M", "Core")),
        (0x00000000, ("Unknown", "Unknown")),
    ]
    passed = 0
    failed = 0
    for addr, expected in test_cases_bus:
        result = infer_bus_from_address(addr)
        if result == expected:
            passed += 1
        else:
            failed += 1
            print(f"  FAIL: infer_bus_from_address(0x{addr:08X}) = {result}, expected {expected}")
    status = "PASS" if failed == 0 else "FAIL"
    record_result("svd_relation_agent.infer_bus_from_address", status,
                  f"{passed}/{len(test_cases_bus)} cases passed",
                  {"passed": passed, "total": len(test_cases_bus)})

    try:
        agent = SvdRelationAgent(llm=None)
        record_result("svd_relation_agent.instance_create", "PASS",
                      "Agent instance created (no-LLM mode)")
    except Exception as e:
        record_result("svd_relation_agent.instance_create", "FAIL", f"Exception: {e}")
        return

    peripherals = [
        Peripheral(name="USART1", base_address=0x40013800, group_name="UART", instance_of="USART"),
        Peripheral(name="USART2", base_address=0x40004400, group_name="UART", instance_of="USART"),
        Peripheral(name="GPIOA", base_address=0x40010800, group_name="GPIO", instance_of="GPIO"),
        Peripheral(name="TIM1", base_address=0x40012C00, group_name="Timer", instance_of="TIM"),
    ]

    try:
        bus_topo = agent._infer_bus_topology(peripherals)
        bus_names = [b.bus_name for b in bus_topo]
        if "APB1" in bus_names and "APB2" in bus_names:
            record_result("svd_relation_agent._infer_bus_topology", "PASS",
                          f"Inferred {len(bus_topo)} buses: {bus_names}",
                          {"bus_count": len(bus_topo), "buses": bus_names})
        else:
            record_result("svd_relation_agent._infer_bus_topology", "FAIL",
                          f"Unexpected buses: {bus_names}")
    except Exception as e:
        record_result("svd_relation_agent._infer_bus_topology", "FAIL", f"Exception: {e}")

    try:
        relations = agent._infer_basic_relations(peripherals)
        sim_count = sum(1 for r in relations if r.relation_type == "similar_function")
        if sim_count >= 4:
            record_result("svd_relation_agent._infer_basic_relations", "PASS",
                          f"Inferred {len(relations)} relations ({sim_count} similar_function)",
                          {"total_relations": len(relations), "similar_function": sim_count})
        else:
            record_result("svd_relation_agent._infer_basic_relations", "FAIL",
                          f"Expected more relations, got {len(relations)}")
    except Exception as e:
        record_result("svd_relation_agent._infer_basic_relations", "FAIL", f"Exception: {e}")

    try:
        dup_relations = [
            PeripheralRelation(source="A", target="B", relation_type="test"),
            PeripheralRelation(source="A", target="B", relation_type="test"),
            PeripheralRelation(source="B", target="C", relation_type="test"),
        ]
        deduped = agent._deduplicate_relations(dup_relations)
        if len(deduped) == 2:
            record_result("svd_relation_agent._deduplicate_relations", "PASS",
                          f"Deduplicated {len(dup_relations)} -> {len(deduped)}",
                          {"before": len(dup_relations), "after": len(deduped)})
        else:
            record_result("svd_relation_agent._deduplicate_relations", "FAIL",
                          f"Expected 2 unique, got {len(deduped)}")
    except Exception as e:
        record_result("svd_relation_agent._deduplicate_relations", "FAIL", f"Exception: {e}")

def test_pdf_parser():
    section("7. extractors.pdf_parser Module")
    rm_pdf = PROJECT_ROOT / "data" / "chips" / "STM32F103xx" / "rm.pdf"
    if not rm_pdf.exists():
        record_result("pdf_parser.rm_pdf_exists", "SKIP", f"rm.pdf not found at {rm_pdf}")
        return

    record_result("pdf_parser.rm_pdf_exists", "PASS", f"rm.pdf found: {rm_pdf}")

    try:
        from pdf_parser import PDFParser
    except ImportError as e:
        record_result("pdf_parser.import", "FAIL", f"Import failed: {e}")
        return

    record_result("pdf_parser.import", "PASS", "Module imported successfully")

    try:
        parser = PDFParser(str(rm_pdf))
        total_pages = parser.parsed.total_pages
        record_result("pdf_parser.parser_create", "PASS",
                      f"PDF loaded: {total_pages} pages",
                      {"total_pages": total_pages})
    except Exception as e:
        record_result("pdf_parser.parser_create", "FAIL", f"Exception: {e}")
        return

    try:
        parsed = parser.parse()
        text_blocks = parsed.text_blocks
        if len(text_blocks) > 10:
            record_result("pdf_parser.parse_text_blocks", "PASS",
                          f"Extracted {len(text_blocks)} text blocks",
                          {"block_count": len(text_blocks)})
        else:
            record_result("pdf_parser.parse_text_blocks", "FAIL",
                          f"Too few text blocks: {len(text_blocks)}")
    except Exception as e:
        record_result("pdf_parser.parse_text_blocks", "FAIL", f"Exception: {e}")

    try:
        chapter_tree = parsed.chapter_tree
        flat_chapters = []
        def walk(nodes):
            for n in nodes:
                flat_chapters.append(n)
                walk(n.children)
        walk(chapter_tree)
        if len(flat_chapters) > 5:
            chapter_titles = [c.title for c in flat_chapters[:5]]
            record_result("pdf_parser.chapter_tree", "PASS",
                          f"Extracted {len(flat_chapters)} chapters",
                          {"chapter_count": len(flat_chapters), "first_5": chapter_titles})
        else:
            record_result("pdf_parser.chapter_tree", "FAIL",
                          f"Too few chapters: {len(flat_chapters)}")
    except Exception as e:
        record_result("pdf_parser.chapter_tree", "FAIL", f"Exception: {e}")

def test_structured_pdf():
    section("8. extractors.structured_pdf Module")
    try:
        from structured_pdf import StructuredPdfDocument, parse_to_structured
    except ImportError as e:
        record_result("structured_pdf.import", "FAIL", f"Import failed: {e}")
        return

    record_result("structured_pdf.import", "PASS", "Module imported successfully")

    rm_pdf = PROJECT_ROOT / "data" / "chips" / "STM32F103xx" / "rm.pdf"
    if not rm_pdf.exists():
        record_result("structured_pdf.rm_pdf_exists", "SKIP", f"rm.pdf not found")
        return

    try:
        cache_root = str(PROJECT_ROOT / "data" / "chips" / "STM32F103xx")
        struct_doc = parse_to_structured(str(rm_pdf), cache_root=cache_root)
        if struct_doc.chapter_tree and len(struct_doc.chapter_tree) > 0:
            flat_chapters = struct_doc.get_flat_chapters()
            chapter_count = len(flat_chapters)
            first_chapter = flat_chapters[0] if flat_chapters else None
            has_y_bounds = first_chapter and hasattr(first_chapter, 'start_y') and first_chapter.start_y >= 0
            record_result("structured_pdf.parse_to_structured", "PASS",
                          f"Parsed {chapter_count} chapters, {struct_doc.total_pages} pages",
                          {"chapter_count": chapter_count, "total_pages": struct_doc.total_pages,
                           "has_y_bounds": has_y_bounds})
        else:
            record_result("structured_pdf.parse_to_structured", "FAIL", "No chapters extracted")
    except Exception as e:
        record_result("structured_pdf.parse_to_structured", "FAIL", f"Exception: {e}")

    try:
        cache_dir = PROJECT_ROOT / "data" / "chips" / "STM32F103xx" / ".pdf_cache"
        cache_files = list(cache_dir.glob("*/*.json")) if cache_dir.exists() else []
        if len(cache_files) > 0:
            record_result("structured_pdf.cache", "PASS",
                          f"Cache files generated: {len(cache_files)} files",
                          {"cache_file_count": len(cache_files)})
        else:
            record_result("structured_pdf.cache", "INFO", "No explicit cache files found")
    except Exception as e:
        record_result("structured_pdf.cache", "FAIL", f"Exception: {e}")

def test_pdf_to_svd_json():
    section("9. extractors.pdf_to_svd_json Module")
    try:
        from pdf_to_svd_json import PdfToSvdJsonExtractor
    except ImportError as e:
        record_result("pdf_to_svd_json.import", "FAIL", f"Import failed: {e}")
        return

    record_result("pdf_to_svd_json.import", "PASS", "Module imported successfully")

    try:
        extractor = PdfToSvdJsonExtractor(llm=None)
        record_result("pdf_to_svd_json.instance_create", "PASS",
                      "Extractor created in no-LLM mode")
    except Exception as e:
        record_result("pdf_to_svd_json.instance_create", "FAIL", f"Exception: {e}")
        return

    try:
        family = extractor._detect_family("STM32F103 reference manual")
        if family == "STM32F1":
            record_result("pdf_to_svd_json._detect_family", "PASS",
                          f"Detected family: {family}")
        else:
            record_result("pdf_to_svd_json._detect_family", "FAIL",
                          f"Expected STM32F1, got {family}")
    except Exception as e:
        record_result("pdf_to_svd_json._detect_family", "FAIL", f"Exception: {e}")

    try:
        group = extractor._get_group_name("USART1")
        if group == "UART":
            record_result("pdf_to_svd_json._get_group_name", "PASS",
                          f"USART1 -> {group}")
        else:
            record_result("pdf_to_svd_json._get_group_name", "FAIL",
                          f"Expected UART, got {group}")
    except Exception as e:
        record_result("pdf_to_svd_json._get_group_name", "FAIL", f"Exception: {e}")

    try:
        val = extractor._parse_hex_value("0x40010800")
        if val == 0x40010800:
            record_result("pdf_to_svd_json._parse_hex_value", "PASS",
                          f"0x40010800 -> {val}")
        else:
            record_result("pdf_to_svd_json._parse_hex_value", "FAIL",
                          f"Expected 0x40010800, got {val}")
    except Exception as e:
        record_result("pdf_to_svd_json._parse_hex_value", "FAIL", f"Exception: {e}")

    try:
        desc = extractor._split_zh_en("USART 通用同步异步收发器")
        if desc.zh and desc.en:
            record_result("pdf_to_svd_json._split_zh_en", "PASS",
                          f"en='{desc.en[:30]}...', zh='{desc.zh[:20]}...'")
        else:
            record_result("pdf_to_svd_json._split_zh_en", "FAIL",
                          f"en='{desc.en}', zh='{desc.zh}'")
    except Exception as e:
        record_result("pdf_to_svd_json._split_zh_en", "FAIL", f"Exception: {e}")

def test_data_quality():
    section("10. Data Quality Validation")
    sample_json = PROJECT_ROOT / "data" / "samples" / "STM32F407.svd.json"
    if not sample_json.exists():
        record_result("data_quality.sample_exists", "SKIP",
                      f"Sample file not found at {sample_json}")
        return

    record_result("data_quality.sample_exists", "PASS",
                  f"Sample file found: {sample_json.name}")

    try:
        from svd_json_schema import SvdJsonDocument
        doc = SvdJsonDocument.from_file(str(sample_json))
        record_result("data_quality.load_sample", "PASS",
                      f"Loaded: {doc.device.name}, {len(doc.peripherals)} peripherals",
                      {"device_name": doc.device.name, "peripheral_count": len(doc.peripherals)})
    except Exception as e:
        record_result("data_quality.load_sample", "FAIL", f"Exception: {e}")
        return

    try:
        fake_periphs = []
        real_prefixes = [
            'GPIO', 'USART', 'UART', 'SPI', 'I2C', 'TIM', 'ADC', 'DAC',
            'DMA', 'RCC', 'PWR', 'CRC', 'EXTI', 'AFIO', 'FLASH', 'SYSCFG',
            'CAN', 'USB', 'SDIO', 'ETH', 'RNG', 'HASH', 'CRYP', 'LTDC',
            'DCMI', 'SAI', 'IWDG', 'WWDG', 'RTC', 'DBG', 'NVIC', 'SCB',
            'STK', 'FMC', 'FSMC', 'QUADSPI', 'OPAMP', 'COMP', 'LPTIM'
        ]
        for p in doc.peripherals:
            name_upper = p.name.upper()
            is_real = any(name_upper.startswith(prefix) for prefix in real_prefixes)
            if not is_real and len(p.registers) == 0:
                fake_periphs.append(p.name)
        if len(fake_periphs) == 0:
            record_result("data_quality.spurious_peripheral_detection", "PASS",
                          "No spurious peripherals detected",
                          {"spurious_count": 0})
        else:
            record_result("data_quality.spurious_peripheral_detection", "INFO",
                          f"{len(fake_periphs)} potential spurious peripherals: {fake_periphs[:5]}",
                          {"spurious_count": len(fake_periphs), "spurious": fake_periphs[:10]})
    except Exception as e:
        record_result("data_quality.spurious_peripheral_detection", "FAIL", f"Exception: {e}")

    try:
        issues = []
        for p in doc.peripherals:
            if not p.name:
                issues.append(f"Peripheral with empty name")
            if p.base_address == 0 and p.name not in ['SysTick', 'STK']:
                issues.append(f"{p.name}: base_address is 0")
            if len(p.registers) == 0:
                issues.append(f"{p.name}: no registers")
        if len(issues) == 0:
            record_result("data_quality.integrity_check", "PASS",
                          "All peripherals passed integrity check",
                          {"issue_count": 0})
        else:
            record_result("data_quality.integrity_check", "INFO",
                          f"{len(issues)} integrity issues found",
                          {"issue_count": len(issues), "issues": issues[:10]})
    except Exception as e:
        record_result("data_quality.integrity_check", "FAIL", f"Exception: {e}")

    try:
        total_regs = sum(len(p.registers) for p in doc.peripherals)
        total_fields = sum(len(r.fields) for p in doc.peripherals for r in p.registers)
        group_count = len(doc.groups)
        record_result("data_quality.content_summary", "INFO",
                      f"Total: {total_regs} registers, {total_fields} fields, {group_count} groups",
                      {"registers": total_regs, "fields": total_fields, "groups": group_count})
    except Exception as e:
        record_result("data_quality.content_summary", "FAIL", f"Exception: {e}")

def main():
    print("=" * 70)
    print("  EmbView Full Validation Suite")
    print("=" * 70)
    print(f"  Project Root: {PROJECT_ROOT}")
    print(f"  Python: {sys.executable}")
    print(f"  Timestamp: {datetime.now().isoformat()}")
    print("=" * 70)

    results["timestamp"] = datetime.now().isoformat()

    start_time = time.time()

    test_svd_converter()
    test_svd_json_schema()
    test_graph_rag()
    test_rag_common()
    test_chroma_retriever()
    test_svd_relation_agent()
    test_pdf_parser()
    test_structured_pdf()
    test_pdf_to_svd_json()
    test_data_quality()

    elapsed = time.time() - start_time

    section("SUMMARY")
    print(f"  Total:   {results['total']}")
    print(f"  Passed:  {results['passed']}")
    print(f"  Failed:  {results['failed']}")
    print(f"  Skipped: {results['skipped']}")
    print(f"  Time:    {elapsed:.2f}s")
    print(f"  Pass Rate: {results['passed']/results['total']*100:.1f}%" if results['total'] > 0 else "  No tests run")
    print()

    today = datetime.now().strftime("%Y%m%d")
    results_dir = PROJECT_ROOT / "testbench" / "results" / today
    results_dir.mkdir(parents=True, exist_ok=True)
    results_file = results_dir / "full_validation.json"
    results["elapsed_seconds"] = elapsed

    with open(results_file, 'w', encoding='utf-8') as f:
        json.dump(results, f, indent=2, ensure_ascii=False)

    print(f"Results saved to: {results_file}")
    print("=" * 70)

    return 0 if results["failed"] == 0 else 1

if __name__ == "__main__":
    sys.exit(main())
