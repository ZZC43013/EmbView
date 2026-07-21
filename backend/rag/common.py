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
# V6.3 扩展：覆盖外设全称/简称/俗称/功能描述，供术语对齐图与查询改写共用
CN_TO_EN: Dict[str, str] = {
    # —— 通信外设 ——
    "通用输入输出": "GPIO",
    "串行外设接口": "SPI",
    "内部集成电路": "I2C",
    "集成电路总线": "I2C",
    "通用同步异步收发器": "USART",
    "通用异步收发器": "UART",
    "串口": "USART",
    "异步串口": "UART",
    "同步串口": "SPI",
    "两线串口": "I2C",
    "串行通信": "USART",
    "CAN总线": "CAN",
    "控制器局域网": "CAN",
    "USB全速": "USB FS",
    "USB高速": "USB HS",
    "SDIO接口": "SDIO",
    "安全数字输入输出": "SDIO",

    # —— DMA / 存储 ——
    "直接存储器访问": "DMA",
    "存储器到存储器": "DMA M2M",
    "闪存": "Flash",
    "闪存控制器": "FMC",
    "外部存储器控制器": "FMC",
    "静态存储器控制器": "FSMC",
    "可编程只读存储器": "OTP",
    "系统存储器": "System memory",

    # —— 时钟 / 复位 / 电源 ——
    "复位和时钟控制": "RCC",
    "时钟控制": "RCC",
    "时钟树": "RCC clock tree",
    "时钟源": "clock source",
    "时钟配置": "RCC",
    "锁相环": "PLL",
    "外部高速时钟": "HSE",
    "外部低速时钟": "LSE",
    "内部高速时钟": "HSI",
    "内部低速时钟": "LSI",
    "主时钟": "SYSCLK",
    "电源控制": "PWR",
    "电源管理": "PWR",
    "低功耗模式": "low power mode",
    "睡眠模式": "Sleep mode",
    "停机模式": "Stop mode",
    "待机模式": "Standby mode",
    "独立看门狗": "IWDG",
    "窗口看门狗": "WWDG",
    "看门狗": "WDG",
    "启动模式": "boot mode",
    "启动配置": "boot config",

    # —— 中断 / 异常 ——
    "嵌套向量中断控制器": "NVIC",
    "中断控制器": "NVIC",
    "外部中断": "EXTI",
    "外部中断事件": "EXTI",
    "中断优先级": "interrupt priority",
    "中断向量": "interrupt vector",
    "异常": "exception",

    # —— 定时器 ——
    "定时器": "TIM",
    "高级定时器": "TIM1",
    "通用定时器": "TIM",
    "基本定时器": "TIM6",
    "脉宽调制": "PWM",
    "输入捕获": "input capture",
    "输出比较": "output compare",
    "编码器接口": "encoder mode",
    "实时时钟": "RTC",

    # —— 模拟外设 ——
    "模数转换器": "ADC",
    "数模转换器": "DAC",
    "模拟比较器": "COMP",
    "运算放大器": "OPAMP",
    "温度传感器": "temperature sensor",
    "参考电压": "VREFINT",

    # —— 调试 / 系统 ——
    "系统配置控制器": "SYSCFG",
    "系统配置": "SYSCFG",
    "调试端口": "SWD",
    "串行线调试": "SWD",
    "联合测试动作组": "JTAG",
    "跟踪接口": "TRACE",
    "嵌入式跟踪宏单元": "ETM",

    # —— 寄存器通用术语 ——
    "基地址": "base address",
    "偏移地址": "offset address",
    "寄存器": "register",
    "状态寄存器": "status register",
    "控制寄存器": "control register",
    "数据寄存器": "data register",
    "配置寄存器": "config register",
    "使能位": "enable bit",
    "标志位": "flag bit",
    "中断使能": "interrupt enable",
    "中断标志": "interrupt flag",
    "复位值": "reset value",
    "读写权限": "access",
    "只读": "read-only",
    "只写": "write-only",
    "读写": "read-write",

    # —— GPIO 模式 ——
    "推挽输出": "push-pull",
    "开漏输出": "open-drain",
    "复用功能": "alternate function",
    "上拉电阻": "pull-up",
    "下拉电阻": "pull-down",
    "浮空输入": "floating input",
    "模拟输入": "analog input",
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
