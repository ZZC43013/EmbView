"""
数据手册（Datasheet, DS）Agent Team

专门从数据手册 PDF 提取：
1. 封装引脚定义（物理引脚号 + 引脚名 + 类型 + 复用功能）
2. 电气参数（供电/GPIO/时钟/温度/功耗/ADC/调试等分类）
3. 封装机械尺寸（可选）

与参考手册（RM）提取的 agent_team_v2.py 解耦：
- RM 提取产物：data/samples/{chip}.json（寄存器+外设+GPIO 复用映射）
- DS 提取产物：data/datasheets/{chip}.pins.json + {chip}.electrical.json

前端加载时按芯片名关联两份数据。
"""
from __future__ import annotations

import json
import os
import time
from pathlib import Path
from typing import Dict, List, Optional, Any, Callable

# 日志（懒导入）
_log = None
def _get_log():
    global _log
    if _log is None:
        try:
            from logger import get_logger
            _log = get_logger('llm', 'ds_agent_team')
        except Exception:
            import logging
            _log = logging.getLogger('embview.llm.ds_agent_team')
    return _log

from reliable_llm import ReliableLLM, LLMError, format_error_for_user

from extractors.structured_pdf import (
    StructuredPdfDocument, ChapterIndex,
    parse_to_structured, get_cache_dir
)


class DatasheetAgentTeam:
    """数据手册提取 Agent Team"""

    def __init__(
        self,
        llm_model: str = "",
        api_key: str = "",
        base_url: str = "",
        temperature: float = 0.1,
        progress_callback: Optional[Callable[[str, float, str], None]] = None,
        cache_root: Optional[str] = None,
    ):
        self.cache_root = cache_root
        self.progress_callback = progress_callback or (lambda step, progress, msg: None)
        self.warnings: List[str] = []
        self.logs: List[Dict[str, Any]] = []

        self.llm = ReliableLLM(
            api_key=api_key,
            base_url=base_url,
            model=llm_model,
            temperature=temperature,
            max_retries=3,
            cache_dir=str(Path(cache_root) / "llm_cache") if cache_root else None,
            enable_cache=True,
        )

    def _report(self, step: str, progress: float, message: str, level: str = "info"):
        self.progress_callback(step, progress, message)
        self.logs.append({
            "step": step,
            "progress": progress,
            "message": message,
            "level": level,
        })
        log = _get_log()
        log_msg = f"[{step}] {message}"
        if level == "warning":
            log.warning(log_msg)
        elif level == "error":
            log.error(log_msg)
        else:
            log.info(log_msg)

    def _report_warning(self, step: str, message: str):
        self.warnings.append(message)
        self._report(step, -1, message, "warning")

    # ---------- 端到端提取 ----------

    def extract(self, pdf_path: str) -> Dict[str, Any]:
        """端到端提取 DS 数据

        Returns:
            {
                "device": {...},
                "pins": {...},          # pins.json 内容
                "electrical": {...},    # electrical.json 内容
                "source_files": [pdf_name],
            }
        """
        self.warnings = []
        self.logs = []

        pdf_name = Path(pdf_path).name
        self._report("struct_parse", 0.02, f"正在解析 DS PDF: {pdf_name}")

        def struct_progress(step, progress, msg):
            mapped_progress = 0.02 + progress * 0.18
            self._report("struct_parse", mapped_progress, msg)

        struct_doc = parse_to_structured(
            pdf_path,
            cache_root=self.cache_root,
            progress_callback=struct_progress,
        )
        self._report("struct_parse", 0.20,
                     f"结构化完成：{struct_doc.total_chapters}章节, "
                     f"{struct_doc.total_text_chars // 1000}K字符, "
                     f"{struct_doc.total_tables}张表")

        return self.extract_from_structured(struct_doc, pdf_name)

    def extract_from_structured(self, struct_doc: StructuredPdfDocument,
                                pdf_name: str = "") -> Dict[str, Any]:
        """从已解析的 StructuredPdfDocument 提取 DS 数据"""
        # 设备基本信息
        device_info = {
            "name": struct_doc.title or "Unknown",
            "vendor": "",
            "family": "",
        }

        # 第1阶段：章节分类定位
        self._report("chapter_walk", 0.22, "正在分析章节结构...")
        ds_chapters = self._classify_ds_chapters(struct_doc)
        pinout_cids = ds_chapters.get("pinout", [])
        electrical_cids = ds_chapters.get("electrical", [])
        mechanical_cids = ds_chapters.get("mechanical", [])

        self._report("chapter_walk", 0.28,
                     f"章节定位完成：引脚定义{len(pinout_cids)}节, "
                     f"电气参数{len(electrical_cids)}节, "
                     f"机械尺寸{len(mechanical_cids)}节")

        # 第2阶段：并行提取引脚和电气参数
        pins_data = self._extract_pins(struct_doc, pinout_cids, device_info, pdf_name)
        electrical_data = self._extract_electrical(struct_doc, electrical_cids, device_info, pdf_name)

        # 第3阶段：机械尺寸（可选，不阻塞主流程）
        mechanical_data = self._extract_mechanical(struct_doc, mechanical_cids)

        self._report("done", 1.0,
                     f"DS 提取完成：{len(pins_data.get('packages', []))}封装, "
                     f"{sum(len(p.get('pins', [])) for p in pins_data.get('packages', []))}引脚, "
                     f"{len(electrical_data.get('categories', {}))}类电气参数")

        return {
            "device": device_info,
            "pins": pins_data,
            "electrical": electrical_data,
            "mechanical": mechanical_data,
            "source_files": [pdf_name] if pdf_name else [],
        }

    # ---------- 章节分类 ----------

    def _classify_ds_chapters(self, doc: StructuredPdfDocument) -> Dict[str, List[str]]:
        """用 LLM 识别 DS 章节类型，定位 pinout / electrical / mechanical"""
        flat_chapters = doc.get_flat_chapters()
        if not flat_chapters:
            return {"pinout": [], "electrical": [], "mechanical": []}

        # 构造章节列表
        node_lines = []
        for i, node in enumerate(flat_chapters):
            preview = (node.text_preview or "")[:150].replace("\n", " ")
            node_lines.append(
                f"[{i + 1}] 层级{node.level} \"{node.title}\"  预览: \"{preview}\""
            )
        nodes_text = "\n".join(node_lines)

        system_prompt = """你是一位芯片数据手册结构分析专家。
数据手册（Datasheet）通常包含：封装引脚定义、电气特性、时序参数、温度范围、机械尺寸等。
请判断每个章节属于以下哪类：
- pinout: 引脚定义、引脚分配、引脚排布图、引脚功能表、封装引脚表
- electrical: 电气特性、供电电压、GPIO 电压阈值、功耗电流、ADC 特性、复位参数、时钟参数、温度范围
- mechanical: 封装机械尺寸、封装外形图、打码标记、订购信息
- other: 其他（目录、简介、修订历史等）

只输出JSON数组，不要解释。"""

        user_prompt = f"""请判断以下{len(flat_chapters)}个章节的类型：

{nodes_text}

输出 JSON 数组，每个元素格式：
[{{"index": 1, "type": "pinout|electrical|mechanical|other"}}]"""

        try:
            result = self.llm.chat_json(system_prompt, user_prompt)
            if not isinstance(result, list):
                result = result.get("chapters", []) if isinstance(result, dict) else []

            chapter_types = {"pinout": [], "electrical": [], "mechanical": []}
            for item in result:
                if not isinstance(item, dict):
                    continue
                idx = item.get("index", 0) - 1
                ctype = item.get("type", "other")
                if 0 <= idx < len(flat_chapters) and ctype in chapter_types:
                    chapter_types[ctype].append(flat_chapters[idx].chapter_id)

            # 兜底：若 LLM 未识别到 pinout，按关键词找
            if not chapter_types["pinout"]:
                chapter_types["pinout"] = self._fallback_find_chapters(
                    flat_chapters,
                    ["pin", "引脚", "pinout", "pin assignment", "terminal"]
                )
            if not chapter_types["electrical"]:
                chapter_types["electrical"] = self._fallback_find_chapters(
                    flat_chapters,
                    ["electrical", "电气", "voltage", "current", "power", "thermal", "temperature"]
                )

            return chapter_types
        except LLMError as e:
            self._report_warning("chapter_walk", f"章节分类失败，使用关键词兜底: {format_error_for_user(e)}")
            return {
                "pinout": self._fallback_find_chapters(flat_chapters, ["pin", "引脚", "pinout"]),
                "electrical": self._fallback_find_chapters(flat_chapters, ["electrical", "电气", "voltage"]),
                "mechanical": self._fallback_find_chapters(flat_chapters, ["mechanical", "尺寸", "package"]),
            }

    def _fallback_find_chapters(self, flat_chapters: List[ChapterIndex],
                                 keywords: List[str]) -> List[str]:
        """关键词兜底匹配章节"""
        result = []
        kw_lowers = [k.lower() for k in keywords]
        for ch in flat_chapters:
            title_lower = ch.title.lower()
            if any(kw in title_lower for kw in kw_lowers):
                result.append(ch.chapter_id)
        return result

    # ---------- 引脚提取 ----------

    def _extract_pins(self, doc: StructuredPdfDocument, chapter_ids: List[str],
                      device_info: Dict, pdf_name: str) -> Dict[str, Any]:
        """从 pinout 章节提取封装引脚"""
        self._report("pin_extract", 0.30, "正在提取引脚定义...")

        if not chapter_ids:
            self._report_warning("pin_extract", "未找到引脚定义章节")
            return self._empty_pins_data(device_info, pdf_name)

        # 收集章节内容（表格优先）
        tables_text = ""
        search_text = ""
        for cid in chapter_ids[:6]:
            tables_text += doc.get_subtree_tables_md(cid, max_tables=30) + "\n"
            search_text += doc.get_subtree_text(cid, max_chars=10000) + "\n"

        if not tables_text.strip() and not search_text.strip():
            self._report_warning("pin_extract", "引脚章节内容为空")
            return self._empty_pins_data(device_info, pdf_name)

        combined = f"表格内容:\n{tables_text[:15000]}\n\n文本内容:\n{search_text[:8000]}"

        system_prompt = """你是一位芯片封装引脚提取专家，擅长从数据手册的引脚定义表中提取完整的引脚信息。
数据手册的引脚表通常包含：物理引脚号、引脚名、引脚类型、复用功能。
请严格按照JSON格式输出，不要任何解释文字。"""

        user_prompt = f"""从下面的数据手册内容中，提取所有封装的引脚定义。

重要规则：
1. 数据手册包含物理引脚号（如 1, 2, 3...），这是本提取的核心
2. 一个芯片可能有多种封装（LQFP48/QFN48/BGA144），每种封装单独一个 package
3. 引脚名要准确（PA0/PB12/VDD/VSS/NRST/BOOT0 等）
4. 引脚类型：power/ground/gpio/reset/clock/debug/analog/boot/nc
5. 复用功能（alternate_functions）：如果表格中列出，请提取；如果没有则留空数组
6. port 字段：GPIO 引脚填 GPIOA/GPIOB 等，非 GPIO 留空
7. bit_position：GPIO 引脚的位号（0-15），非 GPIO 填 -1

内容：
{combined[:22000]}

请输出 JSON 对象：
{{
  "packages": [
    {{
      "name": "封装名，如 LQFP48",
      "package_type": "lqfp/qfp/bga/qfn/sop/dip/wlcsp",
      "pin_count": 引脚总数,
      "description_en": "英文描述",
      "description_zh": "中文描述",
      "pins": [
        {{
          "number": 物理引脚号,
          "name": "引脚名",
          "pin_type": "gpio/power/ground/reset/clock/debug/analog/boot/nc",
          "port": "GPIOA 或空",
          "bit_position": 0-15 或 -1,
          "analog_channel": "ADC1_IN0 或空",
          "description_en": "",
          "description_zh": "",
          "alternate_functions": [
            {{"name": "USART2_CTS", "peripheral": "USART2", "function_num": 7, "description_en": "", "description_zh": ""}}
          ]
        }}
      ]
    }}
  ]
}}

只输出 JSON 对象，不要解释。"""

        try:
            result = self.llm.chat_json(system_prompt, user_prompt)
            pkgs_data = result.get("packages", []) if isinstance(result, dict) else []

            packages = []
            for pd in pkgs_data:
                if not isinstance(pd, dict):
                    continue
                pins = []
                for pin_data in pd.get("pins", []):
                    if not isinstance(pin_data, dict):
                        continue
                    af_list = []
                    for af in pin_data.get("alternate_functions", []):
                        if not isinstance(af, dict):
                            continue
                        af_list.append({
                            "name": af.get("name", ""),
                            "peripheral": af.get("peripheral", ""),
                            "function_num": af.get("function_num", 0),
                            "description": {
                                "en": af.get("description_en", ""),
                                "zh": af.get("description_zh", ""),
                            },
                        })
                    pins.append({
                        "number": pin_data.get("number", 0),
                        "name": pin_data.get("name", ""),
                        "pin_type": pin_data.get("pin_type", "gpio"),
                        "port": pin_data.get("port", ""),
                        "bit_position": pin_data.get("bit_position", -1),
                        "analog_channel": pin_data.get("analog_channel", ""),
                        "description": {
                            "en": pin_data.get("description_en", ""),
                            "zh": pin_data.get("description_zh", ""),
                        },
                        "alternate_functions": af_list,
                        "merge_status": "ds_only",
                    })
                if not pins:
                    continue
                packages.append({
                    "name": pd.get("name", ""),
                    "package_type": pd.get("package_type", ""),
                    "pin_count": pd.get("pin_count", len(pins)),
                    "description": {
                        "en": pd.get("description_en", ""),
                        "zh": pd.get("description_zh", ""),
                    },
                    "pins": pins,
                })

            total_pins = sum(len(p["pins"]) for p in packages)
            self._report("pin_extract", 0.55,
                         f"引脚提取完成：{len(packages)}个封装, {total_pins}个引脚")

            return {
                "$schema": "pinout/v1.0",
                "device": device_info,
                "source": "datasheet",
                "source_files": [pdf_name] if pdf_name else [],
                "extracted_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
                "merge_summary": None,
                "packages": packages,
            }
        except LLMError as e:
            self._report_warning("pin_extract", f"引脚提取失败: {format_error_for_user(e)}")
            return self._empty_pins_data(device_info, pdf_name)

    def _empty_pins_data(self, device_info: Dict, pdf_name: str) -> Dict[str, Any]:
        return {
            "$schema": "pinout/v1.0",
            "device": device_info,
            "source": "datasheet",
            "source_files": [pdf_name] if pdf_name else [],
            "extracted_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
            "merge_summary": None,
            "packages": [],
        }

    # ---------- 电气参数提取 ----------

    def _extract_electrical(self, doc: StructuredPdfDocument, chapter_ids: List[str],
                            device_info: Dict, pdf_name: str) -> Dict[str, Any]:
        """从 electrical 章节提取电气参数"""
        self._report("electrical_extract", 0.58, "正在提取电气参数...")

        if not chapter_ids:
            self._report_warning("electrical_extract", "未找到电气参数章节")
            return self._empty_electrical_data(device_info, pdf_name)

        # 收集章节内容（表格优先，电气参数主要在表格中）
        tables_text = ""
        search_text = ""
        for cid in chapter_ids[:6]:
            tables_text += doc.get_subtree_tables_md(cid, max_tables=40) + "\n"
            search_text += doc.get_subtree_text(cid, max_chars=12000) + "\n"

        if not tables_text.strip() and not search_text.strip():
            self._report_warning("electrical_extract", "电气参数章节内容为空")
            return self._empty_electrical_data(device_info, pdf_name)

        combined = f"表格内容:\n{tables_text[:20000]}\n\n文本内容:\n{search_text[:8000]}"

        system_prompt = """你是一位芯片电气参数提取专家，擅长从数据手册的电气特性表中提取参数。
请严格按照JSON格式输出，不要任何解释文字。"""

        user_prompt = f"""从下面的数据手册内容中，提取所有电气参数，按以下分类组织。

分类说明：
- power: 供电电压（VDD/VDDA/VBAT/VPP）、总功耗、上电电流
- gpio: GPIO 电压阈值（V_IL/V_IH/V_OL/V_OH）、驱动电流（I_sink/I_source）、漏电流、上下拉电阻
- clock: 时钟频率（HSE/HSI/LSE/LSI/SYSCLK/APB1/APB2）、建立/保持时间、传播延迟
- thermal: 工作温度、存储温度、结温、热阻
- reset: 复位阈值（V_POR/V_PDR）、复位脉冲宽度
- current_consumption: 各模式电流（Run/Sleep/Stop/Standby/VBAT）
- input_output: IO 电容、输出阻抗
- adc: ADC 分辨率、采样率、INL/DNL、参考电压
- debug: SWD/JTAG 电压、频率

每个参数格式：
{{
  "name": "参数名（如 VDD）",
  "symbol": "符号（如 VDD）",
  "description_en": "英文描述",
  "description_zh": "中文描述",
  "min": 最小值（数值或null）,
  "typ": 典型值（数值或null）,
  "max": 最大值（数值或null）,
  "unit": "单位（V/mA/μA/MHz/kHz/°C/Ω/kΩ/pF/ns/μs/ms/bit/LSB/MSPS）",
  "conditions": "测试条件",
  "notes": "附加说明"
}}

重要规则：
1. min/typ/max 必须是数值或 null，禁止字符串
2. 科学计数法允许：1.2e-6 表示 1.2 μA
3. 范围值必须拆分为 min 和 max，不要写成 "2.0 to 3.6"
4. 单位统一为 SI 单位
5. 如果某分类无参数，返回空数组

内容：
{combined[:25000]}

请输出 JSON 对象：
{{
  "power": [参数列表],
  "gpio": [参数列表],
  "clock": [参数列表],
  "thermal": [参数列表],
  "reset": [参数列表],
  "current_consumption": [参数列表],
  "input_output": [参数列表],
  "adc": [参数列表],
  "debug": [参数列表]
}}

只输出 JSON 对象，不要解释。"""

        try:
            result = self.llm.chat_json(system_prompt, user_prompt)
            if not isinstance(result, dict):
                result = {}

            # 统一 description 字段
            categories = {}
            for cat_name in ["power", "gpio", "clock", "thermal", "reset",
                             "current_consumption", "input_output", "adc", "debug"]:
                params = result.get(cat_name, [])
                if not isinstance(params, list):
                    params = []
                cleaned = []
                for p in params:
                    if not isinstance(p, dict):
                        continue
                    desc = p.get("description", {})
                    if not isinstance(desc, dict):
                        desc = {
                            "en": p.get("description_en", ""),
                            "zh": p.get("description_zh", ""),
                        }
                    cleaned.append({
                        "name": p.get("name", ""),
                        "symbol": p.get("symbol", ""),
                        "description": desc,
                        "min": p.get("min"),
                        "typ": p.get("typ"),
                        "max": p.get("max"),
                        "unit": p.get("unit", ""),
                        "conditions": p.get("conditions", ""),
                        "notes": p.get("notes", ""),
                    })
                categories[cat_name] = cleaned

            total_params = sum(len(v) for v in categories.values())
            self._report("electrical_extract", 0.85,
                         f"电气参数提取完成：{total_params}个参数, {len(categories)}个分类")

            return {
                "$schema": "electrical/v1.0",
                "device": device_info,
                "source": "datasheet",
                "source_files": [pdf_name] if pdf_name else [],
                "extracted_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
                "categories": categories,
            }
        except LLMError as e:
            self._report_warning("electrical_extract", f"电气参数提取失败: {format_error_for_user(e)}")
            return self._empty_electrical_data(device_info, pdf_name)

    def _empty_electrical_data(self, device_info: Dict, pdf_name: str) -> Dict[str, Any]:
        return {
            "$schema": "electrical/v1.0",
            "device": device_info,
            "source": "datasheet",
            "source_files": [pdf_name] if pdf_name else [],
            "extracted_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
            "categories": {
                "power": [], "gpio": [], "clock": [], "thermal": [],
                "reset": [], "current_consumption": [], "input_output": [],
                "adc": [], "debug": [],
            },
        }

    # ---------- 机械尺寸提取（可选） ----------

    def _extract_mechanical(self, doc: StructuredPdfDocument,
                            chapter_ids: List[str]) -> Dict[str, Any]:
        """从 mechanical 章节提取封装机械尺寸（可选，不阻塞主流程）"""
        if not chapter_ids:
            return {"packages": []}

        self._report("mechanical_extract", 0.88, "正在提取机械尺寸...")

        tables_text = ""
        for cid in chapter_ids[:3]:
            tables_text += doc.get_subtree_tables_md(cid, max_tables=10) + "\n"

        if not tables_text.strip():
            return {"packages": []}

        system_prompt = """你是芯片封装机械尺寸提取专家。从表格中提取封装尺寸信息。
只输出JSON，不要解释。"""

        user_prompt = f"""从以下内容提取封装机械尺寸：

{tables_text[:10000]}

输出 JSON：
{{
  "packages": [
    {{
      "name": "LQFP48",
      "length_mm": 7.0,
      "width_mm": 7.0,
      "height_mm": 1.4,
      "pitch_mm": 0.5,
      "notes": ""
    }}
  ]
}}"""

        try:
            result = self.llm.chat_json(system_prompt, user_prompt)
            pkgs = result.get("packages", []) if isinstance(result, dict) else []
            self._report("mechanical_extract", 0.92,
                         f"机械尺寸提取完成：{len(pkgs)}个封装")
            return {"packages": pkgs}
        except LLMError as e:
            self._report_warning("mechanical_extract", f"机械尺寸提取失败: {format_error_for_user(e)}")
            return {"packages": []}

    # ---------- 统计 ----------

    def get_llm_stats(self) -> Dict[str, Any]:
        """获取 LLM 调用统计"""
        try:
            return self.llm.get_stats()
        except Exception:
            return {}
