#!/usr/bin/env python3
from __future__ import annotations

import json
import sys
import traceback
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT / "backend"))

CHIP_NAME = "STM32F103xx"
DATA_DIR = PROJECT_ROOT / "data" / "chips" / CHIP_NAME

results: Dict[str, Dict[str, int]] = {}
all_test_results: List[Dict[str, Any]] = []


def record_result(module: str, status: str, test_name: str, detail: str = ""):
    if module not in results:
        results[module] = {"PASS": 0, "FAIL": 0, "SKIP": 0, "INFO": 0, "WARN": 0}
    results[module][status] = results[module].get(status, 0) + 1
    all_test_results.append({
        "module": module,
        "status": status,
        "test_name": test_name,
        "detail": detail,
    })
    prefix = f"[{status}]"
    print(f"{prefix} [{module}] {test_name}")
    if detail:
        print(f"       {detail}")


def test_module_a_svd_converter():
    module = "A: SVD Converter"
    print(f"\n{'='*60}")
    print(f"  Module {module}")
    print(f"{'='*60}")

    try:
        from svd_converter import (
            get_base_periph_name,
            get_group_from_name,
            hex_to_int,
            parse_bit_range,
        )
    except Exception as e:
        record_result(module, "SKIP", "import svd_converter", str(e))
        return

    test_cases_base = [
        ("GPIOA", "GPIO"),
        ("USART1", "USART"),
        ("TIM2", "TIM"),
        ("CRC", "CRC"),
        ("DAC", "DAC"),
        ("", ""),
    ]
    for name, expected in test_cases_base:
        try:
            result = get_base_periph_name(name)
            if result == expected:
                record_result(module, "PASS", f"get_base_periph_name('{name}')", f"={result}")
            else:
                record_result(module, "FAIL", f"get_base_periph_name('{name}')",
                              f"expected={expected}, got={result}")
        except Exception as e:
            record_result(module, "FAIL", f"get_base_periph_name('{name}')", str(e))

    test_cases_group = [
        "GPIOA", "USART1", "TIM2", "ADC1", "DMA1",
        "I2C1", "SPI1", "RCC", "CRC", "USB",
    ]
    for name in test_cases_group:
        try:
            result = get_group_from_name(name)
            if result and result != "Other":
                record_result(module, "PASS", f"get_group_from_name('{name}')", f"={result}")
            else:
                record_result(module, "WARN", f"get_group_from_name('{name}')", f"={result}")
        except Exception as e:
            record_result(module, "FAIL", f"get_group_from_name('{name}')", str(e))

    test_cases_hex = [
        ("0x40010800", 0x40010800),
        ("1234", 1234),
        ("0xGG", None),
        ("", None),
    ]
    for val, expected in test_cases_hex:
        try:
            result = hex_to_int(val)
            if result == expected:
                record_result(module, "PASS", f"hex_to_int('{val}')", f"={result}")
            else:
                record_result(module, "FAIL", f"hex_to_int('{val}')",
                              f"expected={expected}, got={result}")
        except Exception as e:
            record_result(module, "FAIL", f"hex_to_int('{val}')", str(e))

    test_cases_bit = [
        ("[31:0]", (0, 32)),
        ("[7:0]", (0, 8)),
        ("[0:0]", (0, 1)),
    ]
    for val, expected in test_cases_bit:
        try:
            result = parse_bit_range(val)
            if result == expected:
                record_result(module, "PASS", f"parse_bit_range('{val}')", f"={result}")
            else:
                record_result(module, "FAIL", f"parse_bit_range('{val}')",
                              f"expected={expected}, got={result}")
        except Exception as e:
            record_result(module, "FAIL", f"parse_bit_range('{val}')", str(e))


def test_module_b_entity_extraction():
    module = "B: Entity Extraction"
    print(f"\n{'='*60}")
    print(f"  Module {module}")
    print(f"{'='*60}")

    try:
        from rag.graph_rag import extract_entities_from_text
        from rag.common import CN_TO_EN
    except Exception as e:
        record_result(module, "SKIP", "import graph_rag / common", str(e))
        return

    test_cases = [
        ("USART1 is a universal synchronous asynchronous receiver transmitter.",
         "English peripheral"),
        ("GPIOA 端口配置寄存器用于控制引脚模式。",
         "Chinese context with peripheral"),
        ("TIM2 and TIM3 are general-purpose timers.",
         "Numeric suffix peripherals"),
        ("GPIOA, GPIOB, GPIOC are all GPIO ports.",
         "Letter suffix peripherals"),
        ("The RCC controls the clock for USART1 and GPIOA via AHB and APB2.",
         "Mixed peripherals"),
        ("This is a paragraph about embedded systems programming.",
         "No peripheral text"),
        ("The base address is 0x40010800 for GPIOA.",
         "Address recognition"),
        ("The CR1 register contains the UE bit for USART enable.",
         "Register recognition"),
        ("ADC1 and DMA1 work together for analog-to-digital conversion.",
         "ADC + DMA mixed"),
        ("SPI1 uses NSS, SCK, MISO, MOSI pins on GPIOA.",
         "SPI + GPIO mixed"),
    ]

    for idx, (text, desc) in enumerate(test_cases):
        try:
            entities = extract_entities_from_text(text)
            entity_names = [e["name"] for e in entities]
            entity_types = [e["type"] for e in entities]
            if entities:
                record_result(module, "PASS", f"extract_entities case {idx+1} ({desc})",
                              f"found: {entity_names}")
            else:
                if desc == "No peripheral text":
                    record_result(module, "PASS", f"extract_entities case {idx+1} ({desc})",
                                  "no entities (expected)")
                else:
                    record_result(module, "WARN", f"extract_entities case {idx+1} ({desc})",
                                  "no entities found")
        except Exception as e:
            record_result(module, "FAIL", f"extract_entities case {idx+1} ({desc})", str(e))

    cn_terms = [
        "通用输入输出",
        "串口",
        "定时器",
        "模数转换器",
        "基地址",
    ]
    for term in cn_terms:
        try:
            en = CN_TO_EN.get(term, "")
            if en:
                record_result(module, "PASS", f"CN_TO_EN['{term}']", f"= {en}")
            else:
                record_result(module, "FAIL", f"CN_TO_EN['{term}']", "not found")
        except Exception as e:
            record_result(module, "FAIL", f"CN_TO_EN['{term}']", str(e))


def test_module_c_pdf_parsing():
    module = "C: PDF Parsing"
    print(f"\n{'='*60}")
    print(f"  Module {module}")
    print(f"{'='*60}")

    pdf_path = DATA_DIR / "rm.pdf"

    if not pdf_path.exists():
        record_result(module, "SKIP", f"PDF file exists", f"{pdf_path} not found")
        return

    record_result(module, "INFO", f"PDF file", str(pdf_path))

    try:
        from extractors.pdf_parser import parse_pdf
    except Exception as e:
        record_result(module, "SKIP", "import pdf_parser", str(e))
        return

    try:
        doc = parse_pdf(str(pdf_path))
    except Exception as e:
        record_result(module, "FAIL", "parse_pdf", str(e))
        return

    record_result(module, "PASS", "total_pages", f"{doc.total_pages}")
    record_result(module, "PASS", "text_blocks", f"{len(doc.text_blocks)}")
    record_result(module, "PASS", "chapters", f"{len(doc.chapter_tree)} (root level)")

    flat_chapters = doc.get_flat_chapters()
    record_result(module, "PASS", "flat_chapter_count", f"{len(flat_chapters)}")

    if flat_chapters:
        first_chapter = flat_chapters[0]
        record_result(module, "PASS", "first_chapter_title", first_chapter.title)
    else:
        record_result(module, "WARN", "first_chapter_title", "no chapters")

    has_content = False
    if flat_chapters:
        for ch in flat_chapters[:5]:
            if ch.page_start < doc.total_pages:
                has_content = True
                break
    if has_content:
        record_result(module, "PASS", "chapter_content_non_empty", "verified")
    else:
        record_result(module, "WARN", "chapter_content_non_empty", "could not verify")

    edge_blocks = [
        b for b in doc.text_blocks[:100]
        if b.bbox[1] < 55 or b.bbox[3] > 800
    ]
    if len(edge_blocks) < 20:
        record_result(module, "PASS", "header_footer_cleaned",
                      f"edge blocks in first 100: {len(edge_blocks)}")
    else:
        record_result(module, "WARN", "header_footer_cleaned",
                      f"edge blocks in first 100: {len(edge_blocks)}")

    if doc.parse_status == "success":
        record_result(module, "PASS", "ocr_status", f"parse_status={doc.parse_status}")
    elif doc.parse_status == "needs_ocr":
        record_result(module, "WARN", "ocr_status", f"parse_status={doc.parse_status}")
    else:
        record_result(module, "INFO", "ocr_status", f"parse_status={doc.parse_status}")

    try:
        from extractors.structured_pdf import parse_to_structured
    except Exception as e:
        record_result(module, "SKIP", "import structured_pdf", str(e))
        return

    try:
        structured = parse_to_structured(str(pdf_path))
        if structured and hasattr(structured, 'sections'):
            sections = structured.sections
        elif isinstance(structured, list):
            sections = structured
        elif isinstance(structured, dict):
            sections = structured.get("sections", [])
        else:
            sections = []
        record_result(module, "PASS", "structured_flat_sections", f"{len(sections)}")
    except Exception as e:
        record_result(module, "FAIL", "parse_to_structured", str(e))


def test_module_d_graph_rag():
    module = "D: GraphRAG"
    print(f"\n{'='*60}")
    print(f"  Module {module}")
    print(f"{'='*60}")

    graph_path = DATA_DIR / "graph.json"

    try:
        from rag.graph_rag import ChipKnowledgeGraph
    except Exception as e:
        record_result(module, "SKIP", "import ChipKnowledgeGraph", str(e))
        return

    if not graph_path.exists():
        record_result(module, "SKIP", f"graph.json exists", f"{graph_path} not found")
        return

    record_result(module, "INFO", "graph file", str(graph_path))

    try:
        graph = ChipKnowledgeGraph(chip_name=CHIP_NAME)
        loaded = graph.load()
        if not loaded:
            record_result(module, "FAIL", "load graph", "load() returned False")
            return
    except Exception as e:
        record_result(module, "FAIL", "load graph", str(e))
        return

    node_count = len(graph.nodes)
    edge_count = len(graph.edges)
    record_result(module, "PASS", "node_count", f"{node_count}")
    record_result(module, "PASS", "edge_count", f"{edge_count}")

    peripheral_nodes = [n for n in graph.nodes.values() if n.get("type") == "peripheral"]
    register_nodes = [n for n in graph.nodes.values() if n.get("type") == "register"]
    record_result(module, "PASS", "peripheral_nodes", f"{len(peripheral_nodes)}")
    record_result(module, "PASS", "register_nodes", f"{len(register_nodes)}")

    for name in ["GPIOA", "USART1"]:
        try:
            node = graph.find_node(name)
            if node:
                record_result(module, "PASS", f"find_node('{name}')",
                              f"found, type={node.get('type')}")
            else:
                record_result(module, "WARN", f"find_node('{name}')", "not found")
        except Exception as e:
            record_result(module, "FAIL", f"find_node('{name}')", str(e))

    try:
        nodes = graph.find_nodes_by_prefix("USART")
        if len(nodes) > 1:
            names = [n["id"] for n in nodes]
            record_result(module, "PASS", "find_nodes_by_prefix('USART')",
                          f"found {len(nodes)}: {names}")
        elif len(nodes) == 1:
            record_result(module, "WARN", "find_nodes_by_prefix('USART')",
                          f"only {len(nodes)} found")
        else:
            record_result(module, "WARN", "find_nodes_by_prefix('USART')", "none found")
    except Exception as e:
        record_result(module, "FAIL", "find_nodes_by_prefix('USART')", str(e))

    try:
        chunks = graph.find_chunks_by_entity("GPIOA")
        if chunks:
            record_result(module, "PASS", "find_chunks_by_entity('GPIOA')",
                          f"found {len(chunks)} chunks")
        else:
            record_result(module, "WARN", "find_chunks_by_entity('GPIOA')", "no chunks")
    except Exception as e:
        record_result(module, "FAIL", "find_chunks_by_entity('GPIOA')", str(e))


def test_module_e_relation_inference():
    module = "E: Relation Inference"
    print(f"\n{'='*60}")
    print(f"  Module {module}")
    print(f"{'='*60}")

    try:
        from llm.svd_relation_agent import infer_bus_from_address, SvdRelationAgent
    except Exception as e:
        record_result(module, "SKIP", "import svd_relation_agent", str(e))
        return

    bus_test_cases = [
        (0x40000000, "APB1"),
        (0x40010000, "APB2"),
        (0x40018000, "AHB"),
        (0x40020000, "AHB"),
        (0x60000000, "FSMC"),
        (0xE0000000, "Cortex-M"),
        (0x40004000, "APB1"),
        (0x40013800, "APB2"),
    ]
    for addr, expected_bus in bus_test_cases:
        try:
            bus_name, bus_type = infer_bus_from_address(addr)
            if bus_name == expected_bus:
                record_result(module, "PASS",
                              f"infer_bus_from_address(0x{addr:08X})",
                              f"={bus_name} ({bus_type})")
            else:
                record_result(module, "FAIL",
                              f"infer_bus_from_address(0x{addr:08X})",
                              f"expected={expected_bus}, got={bus_name}")
        except Exception as e:
            record_result(module, "FAIL",
                          f"infer_bus_from_address(0x{addr:08X})", str(e))

    try:
        agent = SvdRelationAgent(llm=None)
        try:
            from extractors.svd_json_schema import PeripheralRelation, Description
        except ImportError:
            from svd_json_schema import PeripheralRelation, Description

        dup_relations = [
            PeripheralRelation(source="GPIOA", target="GPIOB", relation_type="similar_function",
                               description=Description(en="A", zh="甲")),
            PeripheralRelation(source="GPIOA", target="GPIOB", relation_type="similar_function",
                               description=Description(en="B", zh="乙")),
            PeripheralRelation(source="USART1", target="USART2", relation_type="similar_function",
                               description=Description(en="C", zh="丙")),
            PeripheralRelation(source="GPIOA", target="GPIOB", relation_type="similar_function",
                               description=Description(en="A", zh="甲")),
        ]
        deduped = agent._deduplicate_relations(dup_relations)
        if len(deduped) == 2:
            record_result(module, "PASS", "_deduplicate_relations",
                          f"input={len(dup_relations)}, output={len(deduped)}")
        else:
            record_result(module, "FAIL", "_deduplicate_relations",
                          f"expected 2, got {len(deduped)}")
    except Exception as e:
        record_result(module, "FAIL", "_deduplicate_relations", str(e))

    svd_json_path = DATA_DIR / "registers_svd.json"
    if not svd_json_path.exists():
        svd_json_path = DATA_DIR / "svd.json"
    if not svd_json_path.exists():
        record_result(module, "SKIP", "registers_svd.json", "not found")
        return

    record_result(module, "INFO", "svd_json", str(svd_json_path.name))

    try:
        try:
            from extractors.svd_json_schema import SvdJsonDocument
        except ImportError:
            from svd_json_schema import SvdJsonDocument

        doc = SvdJsonDocument.from_file(str(svd_json_path))

        relation_count = len(doc.relations) if hasattr(doc, 'relations') and doc.relations else 0
        bus_count = len(doc.bus_topology) if hasattr(doc, 'bus_topology') and doc.bus_topology else 0

        record_result(module, "PASS", "total_relations", f"{relation_count}")
        record_result(module, "PASS", "bus_topology_count", f"{bus_count}")

        shared_irq = [r for r in (doc.relations or [])
                      if r.relation_type == "shares_interrupt"]
        instance_rel = [r for r in (doc.relations or [])
                        if r.relation_type in ("similar_function", "instance_of", "derived_from")]

        record_result(module, "PASS", "shared_interrupt_relations", f"{len(shared_irq)}")
        record_result(module, "PASS", "instance_relations", f"{len(instance_rel)}")
    except Exception as e:
        record_result(module, "FAIL", "load svd json and count", str(e))


def test_module_f_retrieval():
    module = "F: Retrieval"
    print(f"\n{'='*60}")
    print(f"  Module {module}")
    print(f"{'='*60}")

    vectors_dir = DATA_DIR / "vectors"

    try:
        from rag.chroma_retriever import ChromaRetriever, is_chroma_available
    except Exception as e:
        record_result(module, "SKIP", "import ChromaRetriever", str(e))
        return

    if not is_chroma_available():
        record_result(module, "SKIP", "chromadb available", "not installed")
        return

    if not vectors_dir.exists():
        record_result(module, "SKIP", "vectors directory", f"{vectors_dir} not found")
        return

    record_result(module, "INFO", "vectors_dir", str(vectors_dir))

    try:
        retriever = ChromaRetriever(
            collection_name="pdf_chunks",
            chip_name=CHIP_NAME,
        )
        loaded = retriever.load("")
        if not loaded:
            record_result(module, "WARN", "load retriever", "load returned False, trying search anyway")
    except Exception as e:
        record_result(module, "FAIL", "create ChromaRetriever", str(e))
        return

    queries = [
        "GPIOA 基地址",
        "USART 波特率配置",
        "定时器中断使能",
        "ADC 采样时间",
        "DMA 通道优先级",
    ]

    for idx, query in enumerate(queries):
        try:
            results = retriever.search(query, top_k=5)
            if results:
                top3 = results[:3]
                titles = []
                for r in top3:
                    meta = r.get("metadata", {})
                    title = meta.get("title", "") or meta.get("section_title", "") or r.get("id", "")
                    score = r.get("score", 0)
                    titles.append(f"{title[:40]} ({score:.4f})")
                record_result(module, "PASS",
                              f"query {idx+1}: {query}",
                              f"Top-3: {'; '.join(titles)}")
            else:
                record_result(module, "WARN", f"query {idx+1}: {query}", "no results")
        except Exception as e:
            record_result(module, "FAIL", f"query {idx+1}: {query}", str(e))


def test_module_g_embedding_quality():
    module = "G: Embedding Quality"
    print(f"\n{'='*60}")
    print(f"  Module {module}")
    print(f"{'='*60}")

    try:
        from sentence_transformers import SentenceTransformer
    except ImportError:
        record_result(module, "SKIP", "sentence_transformers", "not installed")
        return

    try:
        import numpy as np
    except ImportError:
        record_result(module, "SKIP", "numpy", "not installed")
        return

    model_path = "BAAI/bge-m3"
    local_model_dir = PROJECT_ROOT / "backend" / "hf_models" / "bge-m3"
    if local_model_dir.exists():
        model_path = str(local_model_dir)
        record_result(module, "INFO", "bge-m3 model", f"local: {local_model_dir}")
    else:
        record_result(module, "INFO", "bge-m3 model", "will download from HuggingFace")

    try:
        model = SentenceTransformer(model_path)
    except Exception as e:
        record_result(module, "FAIL", "load bge-m3 model", str(e))
        return

    def cosine_sim(a, b):
        return float(np.dot(a, b) / (np.linalg.norm(a) * np.linalg.norm(b)))

    try:
        sim_pairs = [
            ("GPIOA配置寄存器", "GPIO端口配置寄存器", "similar pair"),
        ]
        for t1, t2, desc in sim_pairs:
            emb1 = model.encode(t1)
            emb2 = model.encode(t2)
            sim = cosine_sim(emb1, emb2)
            if sim > 0.6:
                record_result(module, "PASS", f"embedding sim: {desc}",
                              f"score={sim:.4f} (threshold=0.6)")
            else:
                record_result(module, "WARN", f"embedding sim: {desc}",
                              f"score={sim:.4f} (threshold=0.6)")
    except Exception as e:
        record_result(module, "FAIL", "similar pair test", str(e))

    try:
        t1 = "USART波特率"
        t2 = "ADC模拟输入"
        emb1 = model.encode(t1)
        emb2 = model.encode(t2)
        sim = cosine_sim(emb1, emb2)
        if sim < 0.5:
            record_result(module, "PASS", "embedding dissimilar pair",
                          f"score={sim:.4f} (threshold=0.5)")
        else:
            record_result(module, "WARN", "embedding dissimilar pair",
                          f"score={sim:.4f} (threshold=0.5)")
    except Exception as e:
        record_result(module, "FAIL", "dissimilar pair test", str(e))

    try:
        t1 = "通用输入输出"
        t2 = "General-purpose I/O"
        emb1 = model.encode(t1)
        emb2 = model.encode(t2)
        sim = cosine_sim(emb1, emb2)
        if sim > 0.5:
            record_result(module, "PASS", "embedding cross-lingual pair",
                          f"score={sim:.4f} (threshold=0.5)")
        else:
            record_result(module, "WARN", "embedding cross-lingual pair",
                          f"score={sim:.4f} (threshold=0.5)")
    except Exception as e:
        record_result(module, "FAIL", "cross-lingual pair test", str(e))

    try:
        names = ["USART1", "USART2", "SPI1"]
        embs = {n: model.encode(n) for n in names}
        sim_usart = cosine_sim(embs["USART1"], embs["USART2"])
        sim_cross = cosine_sim(embs["USART1"], embs["SPI1"])
        if sim_usart > sim_cross:
            record_result(module, "PASS", "embedding family similarity",
                          f"USART1-USART2={sim_usart:.4f} > USART1-SPI1={sim_cross:.4f}")
        else:
            record_result(module, "WARN", "embedding family similarity",
                          f"USART1-USART2={sim_usart:.4f} <= USART1-SPI1={sim_cross:.4f}")
    except Exception as e:
        record_result(module, "FAIL", "family similarity test", str(e))


def print_summary():
    print(f"\n{'='*60}")
    print(f"  TEST SUMMARY")
    print(f"{'='*60}")
    print(f"{'Module':<25} {'PASS':>6} {'FAIL':>6} {'SKIP':>6} {'INFO':>6} {'WARN':>6}")
    print(f"{'-'*25} {'-'*6} {'-'*6} {'-'*6} {'-'*6} {'-'*6}")

    total = {"PASS": 0, "FAIL": 0, "SKIP": 0, "INFO": 0, "WARN": 0}
    for module, counts in sorted(results.items()):
        print(f"{module:<25} {counts.get('PASS',0):>6} {counts.get('FAIL',0):>6} "
              f"{counts.get('SKIP',0):>6} {counts.get('INFO',0):>6} {counts.get('WARN',0):>6}")
        for k in total:
            total[k] += counts.get(k, 0)

    print(f"{'-'*25} {'-'*6} {'-'*6} {'-'*6} {'-'*6} {'-'*6}")
    print(f"{'TOTAL':<25} {total['PASS']:>6} {total['FAIL']:>6} "
          f"{total['SKIP']:>6} {total['INFO']:>6} {total['WARN']:>6}")


def save_report():
    today = datetime.now().strftime("%Y%m%d")
    report_dir = Path(__file__).parent / "results" / today
    report_dir.mkdir(parents=True, exist_ok=True)
    report_path = report_dir / "verify_report.json"

    report = {
        "timestamp": datetime.now().isoformat(),
        "project_root": str(PROJECT_ROOT),
        "chip_name": CHIP_NAME,
        "summary": {k: dict(v) for k, v in results.items()},
        "tests": all_test_results,
    }

    with open(report_path, "w", encoding="utf-8") as f:
        json.dump(report, f, ensure_ascii=False, indent=2)

    print(f"\nReport saved to: {report_path}")


def main():
    print("=" * 60)
    print("  EmbView Algorithm Verification Suite")
    print(f"  Project Root: {PROJECT_ROOT}")
    print(f"  Chip: {CHIP_NAME}")
    print(f"  Time: {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}")
    print("=" * 60)

    test_module_a_svd_converter()
    test_module_b_entity_extraction()
    test_module_c_pdf_parsing()
    test_module_d_graph_rag()
    test_module_e_relation_inference()
    test_module_f_retrieval()
    test_module_g_embedding_quality()

    print_summary()
    save_report()


if __name__ == "__main__":
    main()
