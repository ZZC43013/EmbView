"""
Prompt 模板库 - 所有 LLM 提取用的 Prompt 都在这里定义
每个 prompt 都是一个函数，接受参数返回 system + user prompt
"""
from __future__ import annotations

import json
from typing import Dict, List


def _register_schema_json() -> str:
    schema = {
        "type": "object",
        "properties": {
            "registers": {
                "type": "array",
                "items": {
                    "type": "object",
                    "properties": {
                        "name": {"type": "string", "description": "寄存器名称，如 CRL, CR, SR"},
                        "offset": {"type": "string", "description": "偏移地址，十六进制，如 0x00"},
                        "description": {"type": "string", "description": "寄存器功能描述"},
                        "access": {"type": "string", "enum": ["RO", "RW", "WO", "mixed"]},
                        "reset_value": {"type": "string", "description": "复位值，十六进制，如 0x00000000"},
                        "width": {"type": "integer", "description": "寄存器位宽，默认32"},
                        "bitfields": {
                            "type": "array",
                            "items": {
                                "type": "object",
                                "properties": {
                                    "name": {"type": "string", "description": "位域名称"},
                                    "bits": {
                                        "type": "array",
                                        "items": {"type": "integer"},
                                        "description": "位范围 [低位, 高位]，如 [0,1] 表示 bit0 到 bit1"
                                    },
                                    "description": {"type": "string"},
                                    "access": {"type": "string", "enum": ["RO", "RW", "WO", "rc_w1", "rc_w0", "rt_w1"]},
                                    "reset_value": {"type": "integer", "description": "该位域的复位值"},
                                    "enum_values": {
                                        "type": "object",
                                        "description": "枚举值 {数值字符串: 描述}",
                                        "additionalProperties": {"type": "string"}
                                    }
                                },
                                "required": ["name", "bits"]
                            }
                        }
                    },
                    "required": ["name", "offset", "bitfields"]
                }
            }
        },
        "required": ["registers"]
    }
    return json.dumps(schema, ensure_ascii=False, indent=2)


def chapter_locate_prompt(toc_text: str) -> tuple:
    """
    阶段一：从目录中定位所有外设章节
    返回 (system_prompt, user_prompt)
    """
    system = """你是一位芯片手册分析专家，擅长从芯片数据手册的目录中识别外设相关章节。
你需要严格按照 JSON 格式输出，不要任何解释文字。"""

    user = f"""以下是芯片数据手册的目录，请从中识别出所有描述外设（peripheral）的章节。

外设包括但不限于：GPIO, USART/UART, SPI, I2C, CAN, ADC, DAC, TIM, RCC, PWR, DMA, USB, ETH, SDIO, FSMC, CRC, WWDG, IWDG, RTC, EXTI, AFIO, NVIC, SysTick 等。

目录内容：
{toc_text}

请输出 JSON 格式：
{{
  "peripherals": [
    {{
      "name": "外设名称，如 GPIO",
      "group": "外设分组，如 GPIO, UART, SPI, System",
      "chapter_title": "对应的章节标题",
      "chapter_level": 章节层级数字,
      "page_start": 起始页（从1开始）
    }}
  ]
}}

只输出 JSON，不要任何解释。"""

    return system, user


def register_extract_prompt(
    peripheral_name: str,
    peripheral_desc: str,
    chapter_text: str,
    tables_markdown: str = "",
) -> tuple:
    """
    阶段二：从外设章节文本中提取寄存器和位域
    返回 (system_prompt, user_prompt)
    """
    system = f"""你是一位经验丰富的芯片寄存器提取专家，擅长从芯片数据手册中提取结构化的寄存器信息。
你必须严格按照 JSON Schema 输出，只输出 JSON，不要任何解释文字、不要 Markdown 代码块标记。
重要规则：
1. 位编号从 0 开始，0 是最低位（LSB）
2. bits 数组格式是 [低位, 高位]，如 bit 3 到 bit 5 是 [3, 5]
3. 如果信息缺失，对应字段填 null，绝不要编造
4. 复位值统一用十六进制字符串表示，如 "0x00000000"
5. 枚举值的 key 用字符串形式的数值，如 {{"0": "禁用", "1": "启用"}}
6. 只提取文档中明确提到的寄存器和位域，不要推测
7. **极其重要** - offset（偏移地址）必须从文档中的"Register map"表格或寄存器地址表中提取，每个寄存器的offset必须不同！
   例如 GPIO 的寄存器偏移通常是：CRL=0x00, CRH=0x04, IDR=0x08, ODR=0x0C, BSRR=0x10, BRR=0x14, LCKR=0x18
   绝对不要把所有寄存器的offset都填成0x00！如果表格中有偏移地址，必须使用表格中的值。
8. 寄存器名称应去掉外设前缀中的通配符（如 GPIOx_CRL 应为 CRL），保留必要前缀"""

    tables_section = f"\n\n相关表格（Markdown格式）：\n{tables_markdown}" if tables_markdown else ""

    user = f"""请从下面的外设文档中提取所有寄存器及其位域的详细信息。

外设名称：{peripheral_name}
外设描述：{peripheral_desc}

文档内容：
{chapter_text}{tables_section}

输出 JSON Schema：
{_register_schema_json()}

只输出 JSON，不要任何解释。"""

    return system, user


def relation_infer_prompt(
    peripherals_summary: str,
    rcc_content: str = "",
    system_content: str = "",
) -> tuple:
    """
    阶段三a：推理外设之间的依赖关系
    """
    system = """你是一位芯片架构分析专家，擅长分析外设之间的依赖和控制关系。
请严格按 JSON 格式输出，不要解释文字。"""

    user = f"""下面是一款 MCU 的外设列表以及系统控制模块（RCC等）的文档内容。
请分析并提取外设之间的依赖关系。

外设列表：
{peripherals_summary}

系统控制相关文档：
{rcc_content}
{system_content}

请提取以下类型的关系：
1. clock_enable - 时钟使能：哪个寄存器的哪个位控制哪个外设的时钟
2. clock_source - 时钟源选择：时钟源切换关系
3. reset - 复位控制：哪个寄存器控制哪个外设的复位
4. data_path - 数据通路：外设之间的数据连接（如 SPI 和 GPIO 的复用关系）
5. irq - 中断关系
6. dma - DMA 请求关系

输出 JSON 格式：
{{
  "peripheral_dependencies": [
    {{
      "from_peripheral": "源外设名称",
      "to_peripheral": "目标外设名称",
      "type": "clock_enable | clock_source | reset | power | irq | dma | data_path | other",
      "control_register": "控制寄存器路径，如 RCC.APB2ENR",
      "control_bit": "控制位名称，如 IOPAEN",
      "description": "关系的详细描述"
    }}
  ]
}}

只输出 JSON，不要任何解释。"""

    return system, user


def interaction_infer_prompt(
    peripheral_name: str,
    chapter_text: str,
) -> tuple:
    """
    阶段三b：推理寄存器之间的联动关系
    """
    system = """你是一位芯片寄存器专家，擅长分析寄存器之间的联动关系。
请严格按 JSON 格式输出。"""

    user = f"""请从下面的外设文档中，找出寄存器之间的联动关系。
即：写入某个寄存器的某些位后，会导致另一个寄存器的某些位发生硬件自动变化。

常见的联动例子：
- 置位时钟使能位后，时钟就绪标志位会硬件置 1
- 写 BSRR 置位位会导致 ODR 寄存器对应位置 1
- 切换时钟源后，SWS 状态位会更新

外设：{peripheral_name}
文档内容：
{chapter_text}

输出 JSON 格式：
{{
  "interactions": [
    {{
      "trigger_register": "触发寄存器路径，如 RCC.CR.HSION",
      "trigger_bitfield": "触发位域名称",
      "trigger_action": "set | clear | write",
      "affected_register": "受影响寄存器路径",
      "affected_bitfield": "受影响位域名称",
      "effect": "影响描述",
      "delay": "延迟描述，如 '1 个周期'，没有则为 null"
    }}
  ]
}}

只输出 JSON，不要任何解释。"""

    return system, user


def config_sequence_prompt(
    chapter_text: str,
    peripheral_name: str = "",
) -> tuple:
    """
    阶段三c：提取配置序列/初始化流程
    """
    system = """你是一位嵌入式开发专家，擅长从芯片手册中提取初始化配置流程。
请严格按 JSON 格式输出。"""

    user = f"""请从下面的文档中提取常用的配置流程或初始化序列。
包括但不限于：外设初始化流程、时钟配置流程、数据发送/接收流程、中断配置流程等。

外设：{peripheral_name}
文档内容：
{chapter_text}

输出 JSON 格式：
{{
  "sequences": [
    {{
      "name": "流程名称，用英文大写加下划线，如 GPIO_OUTPUT_INIT",
      "description": "流程详细描述",
      "purpose": "用途，如 'GPIO 输出初始化'",
      "steps": [
        {{
          "register_path": "寄存器路径，如 RCC.APB2ENR",
          "bitfield": "操作的位域名称，操作整个寄存器则为 null",
          "action": "set | clear | write | read | mask",
          "value": 写入的数值（整数），读操作则为 null,
          "value_description": "值的含义描述",
          "condition": "前置条件或等待条件，没有则为 null"
        }}
      ]
    }}
  ]
}}

只输出 JSON，不要任何解释。如果没有找到明确的配置流程，返回空数组。"""

    return system, user


def chip_info_prompt(first_pages_text: str) -> tuple:
    """
    从手册前几页提取芯片基本信息
    """
    system = """你是一位芯片手册分析专家，擅长提取芯片基本信息。请严格按 JSON 输出。"""

    user = f"""从下面的芯片手册前几页内容中，提取芯片基本信息。

内容：
{first_pages_text[:5000]}

输出 JSON 格式：
{{
  "name": "芯片型号，如 STM32F103C8T6",
  "vendor": "厂商名称，如 STMicroelectronics",
  "family": "系列名称，如 STM32F1",
  "core": "内核，如 ARM Cortex-M3",
  "description": "芯片简要描述，不超过50字"
}}

只输出 JSON。"""

    return system, user
