#!/usr/bin/env python3
"""
SVD XML → SvdJsonDocument 转换器

功能：
1. 解析标准 CMSIS-SVD XML 文件
2. 转换为 SvdJsonDocument 新格式（含中英文双语描述）
3. 通过 LLM 翻译英文描述为中文
4. 自动生成外设分组关联、同类实例关联、中断关联

使用方法：
    python svd_converter.py <svd_file> [--output out.json] [--no-llm]
"""
from __future__ import annotations

import json
import os
import re
import sys
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Dict, List, Optional, Tuple, Any

# 添加路径
sys.path.insert(0, str(Path(__file__).parent / "extractors"))
sys.path.insert(0, str(Path(__file__).parent / "llm"))

# 日志（懒导入）
_log = None
def _get_log():
    global _log
    if _log is None:
        try:
            from logger import get_logger
            _log = get_logger('pdf', 'svd_converter')
        except Exception:
            import logging
            _log = logging.getLogger('embview.pdf.svd_converter')
    return _log

try:
    from extractors.svd_json_schema import (
        SvdJsonDocument, Device, Peripheral, Register, Field,
        EnumeratedValue, Description, AddressBlock, Interrupt,
        PeripheralGroup,
    )
except ImportError:
    from svd_json_schema import (
        SvdJsonDocument, Device, Peripheral, Register, Field,
        EnumeratedValue, Description, AddressBlock, Interrupt,
        PeripheralGroup,
    )


# ========== 工具函数 ==========

def hex_to_int(value) -> Optional[int]:
    if value is None:
        return None
    v = str(value).strip()
    if v.startswith('0x') or v.startswith('0X'):
        return int(v, 16)
    try:
        return int(v)
    except ValueError:
        return None


def parse_bit_range(bit_range: Optional[str]) -> Tuple[Optional[int], Optional[int]]:
    """解析 SVD bitRange 格式 [MSB:LSB] → (bit_offset, bit_width)

    第一阶段：正则快速解析结构化数据。
    """
    if not bit_range:
        return None, None
    # 格式: [MSB:LSB]
    m = re.match(r'\[(\d+):(\d+)\]', bit_range.strip())
    if m:
        msb = int(m.group(1))
        lsb = int(m.group(2))
        return lsb, msb - lsb + 1
    return None, None


def get_base_periph_name(name: str) -> str:
    """提取外设基础名（去除实例编号/字母后缀）

    GPIOA → GPIO, USART2 → USART, TIM1 → TIM, ADC1 → ADC
    但 CRC/DAC/FLASH 等不以字母后缀区分实例的外设保持不变（避免 CRC→CR 误匹配）

    第一阶段：正则快速提取。
    """
    if not name:
        return name
    # 1. 数字后缀（USART1, TIM2, ADC1, DMA1）
    m = re.match(r'^(.*?)(\d+)$', name)
    if m and m.group(1):
        return m.group(1)
    # 2. GPIO 字母后缀（GPIOA-GPIOG）——只对 GPIO 特殊处理
    #    避免把 CRC→CR、DAC→DA 等误匹配（这些不是字母后缀实例）
    m = re.match(r'^(GPIO)([A-G])$', name)
    if m:
        return m.group(1)
    return name


# ========== 外设分组映射 ==========

GROUP_MAPPING = {
    'GPIO': 'GPIO',
    'AFIO': 'GPIO',
    'EXTI': 'GPIO',
    'RCC': 'System',
    'CRC': 'System',
    'PWR': 'System',
    'BKP': 'System',
    'NVIC': 'System',
    'SCB': 'System',
    'SysTick': 'System',
    'STK': 'System',
    'FLASH': 'System',
    'SYSCFG': 'System',
    'DBGMCU': 'Debug',
    'DBG': 'Debug',
    'DMA': 'DMA',
    'DMAMUX': 'DMA',
    'TIM': 'Timer',
    'RTC': 'Timer',
    'IWDG': 'Watchdog',
    'WWDG': 'Watchdog',
    'ADC': 'Analog',
    'DAC': 'Analog',
    'COMP': 'Analog',
    'OPAMP': 'Analog',
    # —— 通信外设按协议细分（V6.3.2）——
    'USART': 'UART',
    'UART': 'UART',
    'SPI': 'SPI',
    'I2C': 'I2C',
    'I2S': 'I2S',
    'CAN': 'CAN',
    'USB': 'USB',
    'OTG': 'USB',          # OTG_FS_*, OTG_HS_*
    'SDIO': 'SDIO',
    'ETH': 'Ethernet',
    'Ethernet': 'Ethernet',  # Ethernet_DMA/MAC/MMC/PTP
    # —— 存储 / 高速总线 ——
    'QUADSPI': 'Memory',
    'FSMC': 'Memory',
    'FMC': 'Memory',
    # —— 安全 / 加密（V6.3.2 新增）——
    'CRYP': 'Security',
    'HASH': 'Security',
    'RNG': 'Security',
    # —— 显示 / 摄像头 / 音频（V6.3.2 新增）——
    'LTDC': 'Display',
    'DCMI': 'Camera',
    'SAI': 'Audio',
    # —— 内核 ——
    'FPU': 'Core',
    'MPU': 'Core',
}

GROUP_DESC_ZH = {
    'GPIO': '通用输入输出',
    'System': '系统控制',
    'DMA': '直接内存访问',
    'Timer': '定时器',
    'Analog': '模拟外设',
    'UART': '串口',
    'SPI': 'SPI 总线',
    'I2C': 'I2C 总线',
    'I2S': 'I2S 音频总线',
    'CAN': 'CAN 总线',
    'USB': 'USB 接口',
    'SDIO': 'SD 卡接口',
    'Ethernet': '以太网',
    'Watchdog': '看门狗',
    'Memory': '存储控制器',
    'Core': '处理器内核',
    'Debug': '调试支持',
    'Security': '安全与加密',
    'Display': '显示控制器',
    'Camera': '摄像头接口',
    'Audio': '音频接口',
    'Other': '其他',
}

GROUP_DESC_EN = {
    'GPIO': 'General-purpose I/O',
    'System': 'System control',
    'DMA': 'Direct memory access',
    'Timer': 'Timer and counters',
    'Analog': 'Analog peripherals',
    'UART': 'UART serial',
    'SPI': 'SPI bus',
    'I2C': 'I2C bus',
    'I2S': 'I2S audio',
    'CAN': 'CAN bus',
    'USB': 'USB interface',
    'SDIO': 'SD card interface',
    'Ethernet': 'Ethernet',
    'Watchdog': 'Watchdog timers',
    'Memory': 'Memory controllers',
    'Core': 'Processor core',
    'Debug': 'Debug support',
    'Security': 'Security and crypto',
    'Display': 'Display controller',
    'Camera': 'Camera interface',
    'Audio': 'Audio interface',
    'Other': 'Other',
}


def get_group_from_name(name: str) -> str:
    for prefix, group in GROUP_MAPPING.items():
        if name.startswith(prefix):
            return group
    return 'Other'


# ========== SVD XML 解析 ==========

def parse_svd_xml(svd_path: str) -> SvdJsonDocument:
    """解析 SVD XML 文件为 SvdJsonDocument（旧接口，保持兼容）"""
    with open(svd_path, 'r', encoding='utf-8') as f:
        xml_content = f.read()
    return parse_svd_from_string(xml_content)


def parse_svd_from_string(xml_content: str) -> SvdJsonDocument:
    """从 SVD XML 字符串解析为 SvdJsonDocument（不依赖文件路径）"""
    root = ET.fromstring(xml_content)
    return _parse_svd_root(root)


def _parse_svd_root(root: ET.Element) -> SvdJsonDocument:
    """从 SVD XML 根元素解析（内部解析逻辑）"""

    # --- Device 级别 ---
    device = Device(
        name=root.findtext('name', 'Unknown'),
        vendor=root.findtext('vendor', ''),
        family=root.findtext('series', ''),
        series=root.findtext('series', ''),
        address_unit_bits=int(root.findtext('addressUnitBits', '8')),
        width=int(root.findtext('width', '32')),
    )

    # CPU 信息
    cpu_elem = root.find('cpu')
    if cpu_elem is not None:
        cpu_name = cpu_elem.findtext('name', '')
        cpu_rev = cpu_elem.findtext('revision', '')
        device.core = cpu_name
        device.core_revision = cpu_rev

    device_desc_text = root.findtext('description', '')
    device.description = Description(en=device_desc_text, zh='')

    # 默认值
    default_size = hex_to_int(root.findtext('size')) or 32
    default_access = root.findtext('access', 'read-write')
    default_reset = hex_to_int(root.findtext('resetValue')) or 0
    default_mask = hex_to_int(root.findtext('resetMask')) or 0xFFFFFFFF

    # --- Peripheral 级别 ---
    peripherals = []

    for periph_elem in root.findall('peripherals/peripheral'):
        p_name = periph_elem.findtext('name', '')
        if not p_name:
            continue

        # V6.2 修复：对 groupName 也做前缀映射，避免厂商原始标签（如 "USART"）直接作为分组名
        # 导致串口被分到独立分组而非 Connectivity
        raw_group = periph_elem.findtext('groupName') or ''
        mapped = get_group_from_name(raw_group) if raw_group else 'Other'
        if mapped != 'Other':
            p_group = mapped
        else:
            p_group = get_group_from_name(p_name)
        p_base = hex_to_int(periph_elem.findtext('baseAddress')) or 0
        p_desc_text = periph_elem.findtext('description', '')
        p_version = periph_elem.findtext('version', '1.0')
        p_derived = periph_elem.get('derivedFrom', '')

        # AddressBlock
        ab_elem = periph_elem.find('addressBlock')
        if ab_elem is not None:
            addr_block = AddressBlock(
                offset=hex_to_int(ab_elem.findtext('offset')) or 0,
                size=hex_to_int(ab_elem.findtext('size')) or 0,
                usage=ab_elem.findtext('usage', 'registers'),
            )
        else:
            addr_block = AddressBlock()

        # Interrupts
        interrupts = []
        for int_elem in periph_elem.findall('interrupt'):
            int_name = int_elem.findtext('name', '')
            int_value = hex_to_int(int_elem.findtext('value')) or 0
            int_desc = int_elem.findtext('description', '')
            interrupts.append(Interrupt(
                name=int_name,
                value=int_value,
                description=Description(en=int_desc, zh=''),
            ))

        # Registers
        registers = []
        for reg_elem in periph_elem.findall('registers/register'):
            r_name = reg_elem.findtext('name', '')
            if not r_name:
                continue
            r_offset = hex_to_int(reg_elem.findtext('addressOffset')) or 0
            r_desc = reg_elem.findtext('description', '')
            r_size = hex_to_int(reg_elem.findtext('size')) or default_size
            r_access = reg_elem.findtext('access', default_access)
            r_reset = hex_to_int(reg_elem.findtext('resetValue'))
            r_mask = hex_to_int(reg_elem.findtext('resetMask'))

            # Fields
            fields = []
            for field_elem in reg_elem.findall('fields/field'):
                f_name = field_elem.findtext('name', '')
                if not f_name:
                    continue
                f_desc = field_elem.findtext('description', '')
                f_access = field_elem.findtext('access', r_access)

                # 优先 bitRange，其次 bitOffset+bitWidth
                bit_range = field_elem.findtext('bitRange')
                if bit_range:
                    f_offset, f_width = parse_bit_range(bit_range)
                else:
                    f_offset = hex_to_int(field_elem.findtext('bitOffset'))
                    f_width = hex_to_int(field_elem.findtext('bitWidth'))

                if f_offset is None:
                    f_offset = 0
                if f_width is None:
                    f_width = 1

                # EnumeratedValues
                enum_values = []
                for ev_elem in field_elem.findall('enumeratedValues/enumeratedValue'):
                    ev_name = ev_elem.findtext('name', '')
                    ev_value = hex_to_int(ev_elem.findtext('value'))
                    ev_desc = ev_elem.findtext('description', '')
                    if ev_name and ev_value is not None:
                        enum_values.append(EnumeratedValue(
                            name=ev_name,
                            value=ev_value,
                            description=Description(en=ev_desc, zh=''),
                        ))

                fields.append(Field(
                    name=f_name,
                    description=Description(en=f_desc, zh=''),
                    bit_offset=f_offset,
                    bit_width=f_width,
                    access=f_access,
                    enumerated_values=enum_values,
                ))

            reg = Register(
                name=r_name,
                description=Description(en=r_desc, zh=''),
                address_offset=r_offset,
                size=r_size,
                access=r_access,
                reset_value=r_reset,
                reset_mask=r_mask,
                fields=fields,
            )
            registers.append(reg)

        # 同类实例关联
        base_name = get_base_periph_name(p_name)
        instance_of = base_name if base_name != p_name else ''

        peripheral = Peripheral(
            name=p_name,
            version=p_version,
            description=Description(en=p_desc_text, zh=''),
            group_name=p_group,
            base_address=p_base,
            address_block=addr_block,
            interrupts=interrupts,
            registers=registers,
            derived_from=p_derived,
            instance_of=instance_of,
        )
        peripherals.append(peripheral)

    # --- 生成分组关联 ---
    groups = _build_groups(peripherals)

    return SvdJsonDocument(
        device=device,
        peripherals=peripherals,
        groups=groups,
    )


def _build_groups(peripherals: List[Peripheral]) -> List[PeripheralGroup]:
    """根据外设列表自动生成分组关联信息"""
    group_map: Dict[str, List[str]] = {}
    for p in peripherals:
        g = p.group_name or 'Other'
        group_map.setdefault(g, []).append(p.name)

    groups = []
    for g_name, members in sorted(group_map.items()):
        groups.append(PeripheralGroup(
            name=g_name,
            description=Description(
                en=GROUP_DESC_EN.get(g_name, g_name),
                zh=GROUP_DESC_ZH.get(g_name, g_name),
            ),
            members=members,
        ))
    return groups


# ========== LLM 翻译 ==========

def translate_descriptions(
    doc: SvdJsonDocument,
    llm=None,
    batch_size: int = 20,
) -> int:
    """
    使用 LLM 将所有英文描述翻译为中文，原地填充 zh 字段。

    Args:
        doc: SvdJsonDocument
        llm: ReliableLLM 实例，如果为 None 则跳过翻译
        batch_size: 每批翻译的条目数

    Returns:
        翻译的条目数
    """
    if llm is None:
        return 0

    # 收集所有需要翻译的英文描述
    items: List[Tuple[str, Description]] = []
    items.append(('device', doc.device.description))
    for p in doc.peripherals:
        items.append((f'peripheral:{p.name}', p.description))
        for r in p.registers:
            items.append((f'register:{p.name}.{r.name}', r.description))
            for f in r.fields:
                items.append((f'field:{p.name}.{r.name}.{f.name}', f.description))
                for ev in f.enumerated_values:
                    items.append((f'enum:{p.name}.{r.name}.{f.name}.{ev.name}', ev.description))

    # 过滤掉已经有中文或没有英文的
    to_translate = [(key, desc) for key, desc in items if desc.en and not desc.zh]
    if not to_translate:
        return 0

    translated_count = 0

    for i in range(0, len(to_translate), batch_size):
        batch = to_translate[i:i + batch_size]
        en_texts = [d.en for _, d in batch]

        try:
            zh_texts = _llm_batch_translate(llm, en_texts)
            for (_, desc), zh in zip(batch, zh_texts):
                desc.zh = zh
                translated_count += 1
        except Exception as e:
            # 翻译失败不中断，跳过这批
            _get_log().warning("批次 %d 翻译失败: %s", i // batch_size, e, exc_info=True)
            continue

    return translated_count


def _llm_batch_translate(llm, en_texts: List[str]) -> List[str]:
    """调用 LLM 批量翻译

    第二阶段：LLM 翻译。返回 JSON 格式以适配 chat_json 接口。
    """
    numbered = '\n'.join(f'{i+1}. {t}' for i, t in enumerate(en_texts))

    system_prompt = "你是一个专业的嵌入式技术文档翻译助手。将英文技术描述翻译为简洁的中文。"
    user_prompt = f"""请将以下嵌入式技术描述逐条翻译为中文。

{numbered}

请以 JSON 格式输出结果，格式如下：
{{"translations": ["中文翻译1", "中文翻译2", ...]}}

注意：
- translations 数组的长度必须与输入条数一致
- 每个翻译项仅包含中文译文，不要包含编号或原文
- 不要输出 JSON 以外的任何内容"""

    result = llm.chat_json(
        system_prompt=system_prompt,
        user_prompt=user_prompt,
        temperature=0.1,
    )

    # 优先使用 JSON 结构化结果
    if isinstance(result, dict) and 'translations' in result:
        translations = result['translations']
        if isinstance(translations, list) and len(translations) == len(en_texts):
            return [str(t) for t in translations]
        if isinstance(translations, list) and translations:
            return [str(t) for t in translations][:len(en_texts)]

    # 兜底：尝试解析纯文本（正则提取 "数字. 中文翻译" 格式）
    text = str(result).strip()
    lines = text.split('\n')
    zh_texts = []
    pattern = re.compile(r'^\s*\d+\s*[.、]\s*(.+)$')
    for line in lines:
        stripped = line.strip()
        if not stripped:
            continue
        m = pattern.match(stripped)
        if m:
            zh_texts.append(m.group(1).strip())
        else:
            zh_texts.append(stripped)

    if len(zh_texts) == len(en_texts):
        return zh_texts
    elif len(zh_texts) > 0:
        return zh_texts[:len(en_texts)]
    else:
        return en_texts  # fallback 返回原文


# ========== 主入口 ==========

def convert_svd_to_json(
    svd_path: str,
    output_path: Optional[str] = None,
    use_llm: bool = True,
    api_key: Optional[str] = None,
    base_url: Optional[str] = None,
) -> SvdJsonDocument:
    """
    将 SVD XML 转换为 SvdJsonDocument 并保存。

    Args:
        svd_path: SVD 文件路径
        output_path: 输出 JSON 路径（可选）
        use_llm: 是否使用 LLM 翻译中文描述
        api_key: LLM API key
        base_url: LLM base URL

    Returns:
        SvdJsonDocument
    """
    svd_path = Path(svd_path)
    if not svd_path.exists():
        raise FileNotFoundError(f"SVD 文件不存在: {svd_path}")

    print(f"正在解析 SVD 文件: {svd_path.name}")
    doc = parse_svd_xml(str(svd_path))

    periph_count = len(doc.peripherals)
    reg_count = sum(len(p.registers) for p in doc.peripherals)
    field_count = sum(len(f.fields) for p in doc.peripherals for r in p.registers for f in [r]) if False else sum(
        len(r.fields) for p in doc.peripherals for r in p.registers
    )
    print(f"  外设: {periph_count}")
    print(f"  寄存器: {reg_count}")
    print(f"  位域: {field_count}")
    print(f"  分组: {len(doc.groups)}")

    # LLM 翻译 + 关联分析
    if use_llm:
        llm = _create_llm(api_key, base_url)
        if llm:
            print("正在通过 LLM 翻译描述为中文...")
            count = translate_descriptions(doc, llm)
            print(f"  翻译完成: {count} 条")

            print("正在通过 Agent 进行关联分析...")
            from svd_relation_agent import SvdRelationAgent
            agent = SvdRelationAgent(llm=llm)
            agent.analyze(doc)
            print(f"  关联关系: {len(doc.relations)} 条")
            print(f"  总线拓扑: {len(doc.bus_topology)} 条")
        else:
            print("  [跳过] LLM 未配置，仅做规则关联分析")
            from svd_relation_agent import SvdRelationAgent
            agent = SvdRelationAgent(llm=None)
            agent.analyze(doc)
    else:
        # 不使用 LLM，只做规则推理
        from svd_relation_agent import SvdRelationAgent
        agent = SvdRelationAgent(llm=None)
        agent.analyze(doc)

    # 标记来源为 SVD 提取
    doc.source = "svd"

    # 保存：SVD 提取结果统一使用 .svd.json 扩展名
    if output_path is None:
        output_path = str(svd_path.with_suffix('.svd.json'))
    else:
        output_path = str(output_path)

    doc.save(output_path)
    print(f"已保存: {output_path}")

    return doc


def _create_llm(api_key: Optional[str] = None, base_url: Optional[str] = None):
    """创建 LLM 实例（优先传入参数，其次统一配置系统）"""
    # 尝试从统一配置系统读取
    if not api_key or not base_url:
        try:
            from config import settings as _cfg
            api_key = api_key or _cfg.llm.api_key
            base_url = base_url or _cfg.llm.base_url
        except ImportError:
            pass

    # 回退到环境变量
    api_key = api_key or os.environ.get('DEEPSEEK_API_KEY', '')
    base_url = base_url or os.environ.get('DEEPSEEK_BASE_URL', 'https://api.deepseek.com/v1')

    if not api_key:
        return None

    try:
        from reliable_llm import ReliableLLM
        return ReliableLLM(
            api_key=api_key,
            base_url=base_url,
            temperature=0.1,
            max_retries=3,
            enable_cache=True,
        )
    except Exception as e:
        _get_log().error("创建 LLM 失败: %s", e, exc_info=True)
        return None


def convert_single_svd(svd_path: str, output: Optional[str] = None, no_llm: bool = False):
    """转换单个 SVD 文件"""
    doc = convert_svd_to_json(svd_path, output, use_llm=not no_llm)
    print(f"\n✅ 转换完成!")
    print(f"  设备: {doc.device.name}")
    print(f"  厂商: {doc.device.vendor}")
    print(f"  外设: {len(doc.peripherals)}")
    print(f"  寄存器: {sum(len(p.registers) for p in doc.peripherals)}")


if __name__ == '__main__':
    import argparse

    parser = argparse.ArgumentParser(description='SVD → SvdJsonDocument 转换器')
    parser.add_argument('svd_file', help='SVD XML 文件路径')
    parser.add_argument('--output', '-o', help='输出 JSON 文件路径')
    parser.add_argument('--no-llm', action='store_true', help='不使用 LLM 翻译')

    args = parser.parse_args()
    convert_single_svd(args.svd_file, args.output, args.no_llm)
