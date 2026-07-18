"""
RAG 公共工具模块

抽取 agentic_rag.py 和 multi_agent_rag.py 中重复使用的：
- 中文术语 → 英文缩写映射表
- 停用词表
- ChatOpenAI 延迟初始化
- JSON 健壮解析
"""
from __future__ import annotations

import json
from typing import Any, Dict, Optional

from langchain_openai import ChatOpenAI


# ───────────────────────── 术语映射 ─────────────────────────

# 中文术语 → 英文缩写（芯片领域）
CN_TO_EN: Dict[str, str] = {
    "通用输入输出": "GPIO",
    "串行外设接口": "SPI",
    "内部集成电路": "I2C",
    "通用同步异步收发器": "USART",
    "通用异步收发器": "UART",
    "直接存储器访问": "DMA",
    "复位和时钟控制": "RCC",
    "时钟控制": "RCC",
    "时钟树": "RCC clock",
    "时钟源": "RCC clock source",
    "嵌套向量中断控制器": "NVIC",
    "中断控制器": "NVIC",
    "模数转换器": "ADC",
    "数模转换器": "DAC",
    "定时器": "TIM",
    "看门狗": "WDG",
    "电源控制": "PWR",
    "启动模式": "boot mode",
    "闪存": "Flash",
    "实时时钟": "RTC",
    "外部中断": "EXTI",
    "系统配置控制器": "SYSCFG",
}

# 停用词（疑问词、型号名、冗余词）
STOP_WORDS = [
    "什么是", "怎么", "如何", "请问", "有哪些", "多少", "几个",
    "在哪里", "哪个", "什么", "分别", "列出", "查找", "查询",
    "STM32F103", "STM32F101", "STM32F102", "STM32F105", "STM32F107",
    "芯片", "单片机", "手册", "数据", "数量",
]


def rewrite_query_cn_to_en(query: str) -> str:
    """中文术语替换为英文缩写，返回替换后的字符串（未匹配则返回原串）"""
    for cn, en in CN_TO_EN.items():
        if cn in query:
            return query.replace(cn, en)
    return query


def clean_stop_words(query: str) -> str:
    """去除停用词，返回清洗后的字符串"""
    cleaned = query
    for sw in STOP_WORDS:
        cleaned = cleaned.replace(sw, "")
    cleaned = cleaned.strip()
    return cleaned if cleaned else query


def expand_query(query: str, source_tool: str = "") -> str:
    """
    综合查询改写：
    1. 中文术语 → 英文缩写
    2. JSON 检索时去停用词
    3. PDF 检索时加领域后缀
    """
    q = query.strip()
    if not q:
        return q

    expanded = rewrite_query_cn_to_en(q)
    replaced = expanded != q

    if source_tool == "query_chip_json":
        expanded = clean_stop_words(expanded)
        if len(expanded.strip()) < 3:
            # 提取英文缩写词（纯字符串操作：连续2+大写字母开头的词）
            en_words = []
            for word in q.split():
                cleaned = word.strip('.,;:()[]{}""\'')
                if len(cleaned) >= 2 and cleaned[0].isupper():
                    upper_part = ''
                    for ch in cleaned:
                        if ch.isupper() or ch.isdigit():
                            upper_part += ch
                        else:
                            break
                    if len(upper_part) >= 2:
                        en_words.append(upper_part)
            if en_words:
                expanded = " ".join(en_words)
        expanded = expanded.strip()
        if not expanded:
            expanded = q
    elif source_tool == "search_pdf" and not replaced:
        if any(x in q for x in ["地址", "位", "配置", "寄存器"]):
            expanded = q + " register"
        elif any(x in q for x in ["功能", "介绍", "概述", "特性"]):
            expanded = q + " peripheral feature"

    return expanded if expanded != q else q + " register"


# ───────────────────────── LLM 工具 ─────────────────────────

def create_chat_openai(
    model: str,
    api_key: str = "",
    base_url: str = "",
    temperature: float = 0.3,
    max_retries: int = 2,
) -> ChatOpenAI:
    """创建 ChatOpenAI 实例，自动补全 /v1 URL 后缀"""
    kwargs: Dict[str, Any] = {
        "model": model,
        "temperature": temperature,
        "max_retries": max_retries,
    }
    if api_key:
        kwargs["api_key"] = api_key
    if base_url:
        url = base_url.rstrip("/")
        if not url.endswith("/v1"):
            url = url + "/v1"
        kwargs["base_url"] = url
    return ChatOpenAI(**kwargs)


# ───────────────────────── JSON 解析 ─────────────────────────

def parse_json_robust(text: str) -> Optional[Any]:
    """
    健壮的 JSON 解析（纯字符串操作，无正则），依次尝试：
    1. 直接解析
    2. 去除 markdown 代码块 ```json ... ```
    3. 提取第一个 {...} 块
    """
    text = text.strip()
    try:
        return json.loads(text)
    except Exception:
        pass

    # 去除 markdown 代码块（纯字符串查找）
    start_marker = '```'
    # 查找第一个 ``` 开始
    start_idx = text.find(start_marker)
    if start_idx >= 0:
        # 跳过 ``` 和可选的语言标记（如 json）
        content_start = start_idx + len(start_marker)
        # 跳过同一行的语言标记
        newline_after = text.find('\n', content_start)
        if newline_after >= 0:
            content_start = newline_after + 1
        # 查找结束 ```
        end_idx = text.find(start_marker, content_start)
        if end_idx > content_start:
            inner = text[content_start:end_idx].strip()
            try:
                return json.loads(inner)
            except Exception:
                pass

    # 提取第一个 {...} 块（匹配大括号，纯字符串操作）
    brace_start = text.find('{')
    if brace_start >= 0:
        depth = 0
        in_string = False
        escape = False
        for i in range(brace_start, len(text)):
            ch = text[i]
            if escape:
                escape = False
                continue
            if ch == '\\':
                escape = True
                continue
            if ch == '"' and not escape:
                in_string = not in_string
                continue
            if in_string:
                continue
            if ch == '{':
                depth += 1
            elif ch == '}':
                depth -= 1
                if depth == 0:
                    candidate = text[brace_start:i + 1]
                    try:
                        return json.loads(candidate)
                    except Exception:
                        pass
                    break

    return None
