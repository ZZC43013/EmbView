"""
EmbView 统一日志系统

日志分类（按文件分）：
  - system.log       系统启动 / API 请求 / 全局错误
  - pdf_extract.log  PDF 解析 / SVD 提取 / 寄存器与引脚提取
  - chat.log         用户询问 / RAG 检索 / 回答 / 验证
  - llm.log          LLM 调用 / Agent 协调
  - all.log          汇总所有日志，便于综合查验

使用方式：
    from logger import get_logger
    log = get_logger('pdf')              # 输出到 pdf_extract.log + 控制台 + all.log
    log = get_logger('pdf', 'extractor') # 子 logger，继承 pdf 分类
    log.info("解析开始")
    log.debug("详细字段: %s", field)
    log.error("失败: %s", e, exc_info=True)

架构说明：
  - 根 logger `embview`：控制台 handler + all.log handler，捕获所有子 logger 日志
  - 分类 logger `embview.<category>`：附加自己的 file handler，propagate=True
    日志会同时进入：分类文件 + 控制台 + all.log（通过根 logger 传播）
"""
from __future__ import annotations

import logging
import sys
from logging.handlers import RotatingFileHandler
from pathlib import Path
from typing import Optional

# 延迟导入 settings，避免循环依赖
_settings = None


def _get_settings():
    global _settings
    if _settings is None:
        from config import settings
        _settings = settings
    return _settings


# 日志分类 → 文件名映射
_CATEGORY_FILES = {
    "system": "system.log",
    "pdf": "pdf_extract.log",
    "chat": "chat.log",
    "llm": "llm.log",
}

# 格式
_LOG_FORMAT = "%(asctime)s [%(levelname)s] [%(name)s] %(message)s"
_DATE_FMT = "%Y-%m-%d %H:%M:%S"

# 全局初始化标记
_setup_done = False
_root_logger: Optional[logging.Logger] = None


def setup_logging() -> None:
    """初始化全局日志系统。在应用启动时调用一次。

    幂等：重复调用不会重复添加 handler。
    """
    global _setup_done, _root_logger
    if _setup_done:
        return
    _setup_done = True

    s = _get_settings().log

    # 根 logger：embview
    root = logging.getLogger("embview")
    root.setLevel(logging.DEBUG)  # 根设为最低，由各 handler 自己过滤
    root.propagate = False  # 不向 Python 默认 root 传播
    _root_logger = root

    formatter = logging.Formatter(_LOG_FORMAT, _DATE_FMT)

    # 控制台 handler
    if s.to_console:
        console = logging.StreamHandler(sys.stdout)
        console.setLevel(s.console_level_value)
        console.setFormatter(formatter)
        root.addHandler(console)

    # all.log 汇总文件
    if s.to_file and s.enable_all_log:
        all_handler = RotatingFileHandler(
            s.dir / "all.log",
            maxBytes=s.max_size_mb * 1024 * 1024,
            backupCount=s.backup_count,
            encoding="utf-8",
        )
        all_handler.setLevel(s.file_level_value)
        all_handler.setFormatter(formatter)
        root.addHandler(all_handler)

    # 各分类 file handler（挂在分类 logger 上，propagate=True 让根 logger 也接收）
    if s.to_file:
        for category, filename in _CATEGORY_FILES.items():
            cat_logger = logging.getLogger(f"embview.{category}")
            cat_logger.setLevel(logging.DEBUG)
            cat_logger.propagate = True  # 让日志冒泡到根 logger（控制台 + all.log）

            file_handler = RotatingFileHandler(
                s.dir / filename,
                maxBytes=s.max_size_mb * 1024 * 1024,
                backupCount=s.backup_count,
                encoding="utf-8",
            )
            file_handler.setLevel(s.file_level_value)
            file_handler.setFormatter(formatter)
            cat_logger.addHandler(file_handler)


def get_logger(category: str = "system", name: Optional[str] = None) -> logging.Logger:
    """获取分类 logger。

    Args:
        category: 日志分类，可选 system / pdf / chat / llm。
                  未知分类归入 system。
        name: 子模块名（可选），用于进一步区分来源。

    Returns:
        logging.Logger 实例，可直接调用 .info/.debug/.warning/.error/.exception。

    使用示例：
        log = get_logger('pdf', 'extractor')
        log.info("开始解析 PDF: %s", path)
    """
    if not _setup_done:
        # 模块独立运行（如脚本测试）时自动初始化
        setup_logging()

    category = category if category in _CATEGORY_FILES else "system"
    if name:
        logger_name = f"embview.{category}.{name}"
    else:
        logger_name = f"embview.{category}"
    return logging.getLogger(logger_name)


def get_log_files() -> dict:
    """返回当前存在的日志文件路径字典，供 API 查询"""
    s = _get_settings().log
    files = {}
    files["all"] = str(s.dir / "all.log")
    for category, filename in _CATEGORY_FILES.items():
        files[category] = str(s.dir / filename)
    return files


def read_log_tail(category: str = "system", lines: int = 200) -> str:
    """读取指定分类日志的末尾 N 行，供前端查验

    Args:
        category: system / pdf / chat / llm / all
        lines: 返回行数

    Returns:
        日志文本（末尾 N 行）。文件不存在返回空串。
    """
    s = _get_settings().log
    if category == "all":
        path = s.dir / "all.log"
    elif category in _CATEGORY_FILES:
        path = s.dir / _CATEGORY_FILES[category]
    else:
        path = s.dir / "system.log"

    if not path.exists():
        return ""

    try:
        with open(path, "r", encoding="utf-8", errors="replace") as f:
            all_lines = f.readlines()
        return "".join(all_lines[-lines:])
    except Exception as e:
        return f"[读取日志失败: {e}]"
