"""
pytest 共享配置与 fixture

使用方式：
    pytest testbench/ -v
"""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path
from typing import Dict, Any, List

import pytest

# 将 backend 加入路径
BACKEND_DIR = Path(__file__).resolve().parent.parent / "backend"
sys.path.insert(0, str(BACKEND_DIR))


# ── 命令行选项 ──

def pytest_addoption(parser):
    parser.addoption(
        "--with-llm",
        action="store_true",
        default=False,
        help="运行需要 LLM 的测试（耗时较长，需要 API Key）",
    )
    parser.addoption(
        "--chip",
        action="store",
        default="",
        help="指定测试芯片型号（如 STM32F103C8T6）",
    )
    parser.addoption(
        "--save-results",
        action="store_true",
        default=True,
        help="保存测试结果到 results/ 目录",
    )


# ── Fixture ──

@pytest.fixture(scope="session")
def test_config(request) -> Dict[str, Any]:
    """测试全局配置"""
    return {
        "with_llm": request.config.getoption("--with-llm"),
        "chip": request.config.getoption("--chip") or "STM32F103C8T6",
        "save_results": request.config.getoption("--save-results"),
        "backend_dir": BACKEND_DIR,
        "testbench_dir": Path(__file__).resolve().parent,
        "fixtures_dir": Path(__file__).resolve().parent / "fixtures",
        "results_dir": Path(__file__).resolve().parent / "results",
    }


@pytest.fixture(scope="session")
def chip_name(test_config) -> str:
    """当前测试芯片型号"""
    return test_config["chip"]


@pytest.fixture(scope="session")
def fixtures_dir(test_config) -> Path:
    """测试数据目录"""
    return test_config["fixtures_dir"]


@pytest.fixture(scope="session")
def results_dir(test_config) -> Path:
    """测试结果目录"""
    d = test_config["results_dir"]
    d.mkdir(parents=True, exist_ok=True)
    return d


@pytest.fixture(scope="function")
def test_logger(results_dir, request):
    """每个测试用例独立的日志记录器"""
    from utils.test_logger import TestLogger
    logger = TestLogger(results_dir, request.node.name)
    yield logger
    logger.flush()


@pytest.fixture(scope="session")
def skip_without_llm(request):
    """没有 --with-llm 时跳过需要 LLM 的测试"""
    if not request.config.getoption("--with-llm"):
        pytest.skip("需要 --with-llm 选项（LLM 测试耗时较长）")


@pytest.fixture(scope="session")
def sample_svd_path(fixtures_dir) -> Path:
    """样本 SVD 文件路径（如果不存在返回空）"""
    p = fixtures_dir / "svds" / "STM32F103.svd"
    if not p.exists():
        pytest.skip(f"样本 SVD 不存在: {p}")
    return p


@pytest.fixture(scope="session")
def sample_pdf_path(fixtures_dir) -> Path:
    """样本 PDF 文件路径（如果不存在返回空）"""
    p = fixtures_dir / "pdfs" / "stm32f103_rm.pdf"
    if not p.exists():
        pytest.skip(f"样本 PDF 不存在: {p}")
    return p


# ── 自定义标记 ──

def pytest_configure(config):
    config.addinivalue_line("markers", "llm: 标记需要 LLM 的测试")
    config.addinivalue_line("markers", "slow: 标记耗时较长的测试")
    config.addinivalue_line("markers", "extraction: 提取相关测试")
    config.addinivalue_line("markers", "embedding: 嵌入相关测试")
    config.addinivalue_line("markers", "knowledge_base: 知识库相关测试")
