"""
提取流程编排层 - 独立于 HTTP，可被 server / CLI / 知识库构建调用

提供统一的端到端提取接口，管理缓存和进度回调。
所有提取流程通过本编排器入口，HTTP 层不再直接持有提取器。
"""
from __future__ import annotations

from pathlib import Path
from typing import Optional, Callable, Any, Dict

from extractors.pdf_parser import PDFParser, ParsedDocument
from extractors.structured_pdf import structured_from_parsed, StructuredPdfDocument
from extractors.pdf_to_svd_json import PdfToSvdJsonExtractor
from extractors.svd_json_schema import SvdJsonDocument


class ExtractionOrchestrator:
    """提取流程编排器"""

    def __init__(self, cache_root: Optional[str] = None, settings: Any = None):
        # 统一配置系统（延迟读取，保证 server 运行时改配置生效）
        self._settings = settings
        self.cache_root = Path(cache_root) if cache_root else Path('.') / 'backend' / 'cache'
        self.cache_root.mkdir(parents=True, exist_ok=True)
        self._llm_agent_team = None
        self._ds_agent_team = None
        self._llm = None
        # 提取器延迟创建，待 LLM 可用时注入
        self._regex_extractor = None
        # ParsedDocument 内存缓存，供 search/chapter 接口复用，避免重复解析
        self._parsed_doc_cache: Dict[str, ParsedDocument] = {}
        # 最近一次 LLM 提取的附属信息（供 HTTP 层上报 warnings / llm_stats）
        self.last_warnings: list = []
        self.last_llm_stats: Optional[Dict[str, Any]] = None

    # ---------- 配置 / 依赖懒加载 ----------

    def _get_settings(self):
        if self._settings is not None:
            return self._settings
        try:
            from config import settings as _s
            self._settings = _s
            return _s
        except ImportError:
            return None

    def _get_llm(self) -> Optional[Any]:
        """懒加载 ReliableLLM，失败返回 None"""
        if self._llm is not None:
            return self._llm
        s = self._get_settings()
        if s is None or not getattr(s.llm, 'available', False):
            return None
        try:
            from reliable_llm import ReliableLLM
            self._llm = ReliableLLM(
                api_key=s.llm.api_key,
                base_url=s.llm.base_url,
                model=s.llm.model,
                temperature=getattr(s.llm, 'temperature', 0.1),
                max_retries=3,
                enable_cache=True,
            )
            return self._llm
        except Exception:
            return None

    def _get_agent_team(self):
        """懒加载 LLM Agent Team"""
        if self._llm_agent_team is not None:
            return self._llm_agent_team
        s = self._get_settings()
        from llm.agent_team_v2 import LangChainAgentTeam
        self._llm_agent_team = LangChainAgentTeam(
            llm_model=getattr(s.llm, 'model', '') if s else "",
            api_key=getattr(s.llm, 'api_key', '') if s else "",
            base_url=getattr(s.llm, 'base_url', '') if s else "",
            temperature=getattr(s.llm, 'temperature', 0.1) if s else 0.1,
            cache_root=str(self.cache_root),
            use_hybrid_mode=True,
        )
        return self._llm_agent_team

    def _get_ds_agent_team(self):
        """懒加载数据手册 Agent Team"""
        if self._ds_agent_team is not None:
            return self._ds_agent_team
        s = self._get_settings()
        from llm.datasheet_agent_team import DatasheetAgentTeam
        self._ds_agent_team = DatasheetAgentTeam(
            llm_model=getattr(s.llm, 'model', '') if s else "",
            api_key=getattr(s.llm, 'api_key', '') if s else "",
            base_url=getattr(s.llm, 'base_url', '') if s else "",
            temperature=getattr(s.llm, 'temperature', 0.1) if s else 0.1,
            cache_root=str(self.cache_root),
        )
        return self._ds_agent_team

    @property
    def regex_extractor(self):
        """延迟创建提取器，自动注入 LLM（若有）"""
        if self._regex_extractor is None:
            llm = self._get_llm()
            self._regex_extractor = PdfToSvdJsonExtractor(llm=llm)
        return self._regex_extractor

    # ---------- 端到端 PDF 提取 ----------

    def extract_pdf(self, pdf_path: str, mode: str = "regex",
                    progress_callback: Optional[Callable] = None) -> SvdJsonDocument:
        """
        端到端 PDF 提取

        Args:
            pdf_path: PDF 文件路径
            mode: "regex" 或 "llm"
            progress_callback: 进度回调，签名 callback(step, progress, message)
        """
        self.last_warnings = []
        self.last_llm_stats = None
        if mode == "llm":
            doc = self.extract_pdf_llm(pdf_path, progress_callback)
        else:
            doc = self.extract_pdf_regex(pdf_path, progress_callback)
        doc.source = "pdf"
        return doc

    def extract_pdf_regex(self, pdf_path: str,
                          progress_callback: Optional[Callable] = None) -> SvdJsonDocument:
        """正则模式提取（PDF 只解析 1 次）"""
        def report(step, progress, msg):
            if progress_callback:
                progress_callback(step, progress, msg)

        report("pdf_parse", 0.1, "正在解析PDF...")
        parsed_doc = self.parse_pdf_cached(pdf_path)
        report("pdf_parse", 0.3, f"PDF解析完成，{parsed_doc.total_pages}页")
        report("regex_extract", 0.4, "正在提取外设寄存器...")

        result = self.regex_extractor.extract_from_parsed(parsed_doc, progress_callback)
        report("done", 1.0, "提取完成")
        return result

    def extract_pdf_llm(self, pdf_path: str,
                        progress_callback: Optional[Callable] = None) -> SvdJsonDocument:
        """LLM 模式提取（PDF 只解析 1 次）"""
        agent_team = self._get_agent_team()
        if progress_callback:
            agent_team.progress_callback = progress_callback

        result = agent_team.extract(pdf_path)

        self.last_warnings = list(agent_team.warnings)
        try:
            self.last_llm_stats = agent_team.get_llm_stats()
        except Exception:
            self.last_llm_stats = None

        if progress_callback:
            progress_callback("done", 1.0, "提取完成")
        return result

    # ---------- 从内存对象提取 ----------

    def extract_from_parsed(self, parsed_doc: ParsedDocument, mode: str = "regex",
                            progress_callback: Optional[Callable] = None) -> SvdJsonDocument:
        """从已解析的 ParsedDocument 提取"""
        if mode == "llm":
            struct_doc = structured_from_parsed(parsed_doc)
            doc = self.extract_from_structured(struct_doc, progress_callback)
        else:
            doc = self.regex_extractor.extract_from_parsed(parsed_doc, progress_callback)
        doc.source = "pdf"
        return doc

    def extract_from_structured(self, struct_doc: StructuredPdfDocument,
                                progress_callback: Optional[Callable] = None) -> SvdJsonDocument:
        """从已解析的 StructuredPdfDocument 提取（LLM 模式）"""
        agent_team = self._get_agent_team()
        if progress_callback:
            agent_team.progress_callback = progress_callback

        result = agent_team.extract_from_structured(struct_doc)

        self.last_warnings = list(agent_team.warnings)
        try:
            self.last_llm_stats = agent_team.get_llm_stats()
        except Exception:
            self.last_llm_stats = None
        return result

    # ---------- 端到端 SVD 提取 ----------

    def extract_svd(self, svd_path: str, use_llm: bool = True,
                    progress_callback: Optional[Callable] = None) -> SvdJsonDocument:
        """
        端到端 SVD XML 提取

        Args:
            svd_path: SVD XML 文件路径
            use_llm: 是否启用 LLM 翻译和关系分析
            progress_callback: 进度回调
        """
        from svd_converter import parse_svd_xml, translate_descriptions

        def report(step, progress, msg):
            if progress_callback:
                progress_callback(step, progress, msg)

        report("svd_parse", 0.1, "正在解析SVD XML...")
        doc = parse_svd_xml(svd_path)
        report("svd_parse", 0.5, "SVD解析完成")

        self._apply_relations(doc, use_llm, progress_callback)

        doc.source = "svd"
        report("done", 1.0, "提取完成")
        return doc

    def extract_svd_from_string(self, xml_content: str, use_llm: bool = True,
                                progress_callback: Optional[Callable] = None) -> SvdJsonDocument:
        """从 SVD XML 字符串提取"""
        from svd_converter import parse_svd_from_string

        doc = parse_svd_from_string(xml_content)
        self._apply_relations(doc, use_llm, progress_callback)
        doc.source = "svd"
        return doc

    def _apply_relations(self, doc: SvdJsonDocument, use_llm: bool,
                         progress_callback: Optional[Callable] = None):
        """执行翻译 + 关联分析"""
        def report(step, progress, msg):
            if progress_callback:
                progress_callback(step, progress, msg)

        from svd_relation_agent import SvdRelationAgent
        from svd_converter import translate_descriptions

        # V6.1: 检查翻译模式 — local 模式用本地翻译器，llm 模式用 LLM API
        translation_mode = "llm"
        try:
            from config import settings as _settings
            translation_mode = _settings.translation.mode
        except Exception:
            pass

        # 获取翻译器：local 模式优先用本地翻译器，失败回退到 LLM
        translator = None
        translator_source = "none"

        if translation_mode == "local":
            try:
                from llm.local_translator import LocalTranslator, is_available
                if is_available():
                    translator = LocalTranslator(target_lang="zh", src_lang="en")
                    translator_source = "local"
                    report("local_translate_init", 0.55, "正在加载本地翻译模型...")
                else:
                    report("local_translate_fallback", 0.55,
                           "本地翻译依赖未就绪，回退到 LLM 翻译...")
            except Exception as e:
                report("local_translate_fallback", 0.55,
                       f"本地翻译器加载失败 ({e})，回退到 LLM 翻译...")

        # 如果 local 不可用，回退到 LLM
        if translator is None and use_llm:
            translator = self._get_llm()
            translator_source = "llm" if translator is not None else "none"

        if translator is not None:
            if translator_source == "local":
                report("local_translate", 0.6, "正在用本地 Opus-MT 翻译描述...")
            else:
                report("llm_translate", 0.6, "正在用 LLM 翻译描述...")
            translate_descriptions(doc, translator)

            # 关联分析仍需 LLM（本地翻译器不支持）
            llm_for_relations = self._get_llm() if use_llm else None
            if llm_for_relations is not None:
                report("llm_relations", 0.8, "正在分析外设关系...")
                SvdRelationAgent(llm=llm_for_relations).analyze(doc)
            else:
                report("rules_only", 0.8, "无LLM，仅规则分析关联...")
                SvdRelationAgent(llm=None).analyze(doc)
        else:
            report("rules_only", 0.6, "无LLM，仅规则分析...")
            SvdRelationAgent(llm=None).analyze(doc)

    # ---------- ParsedDocument 缓存（供 search/chapter 接口复用）----------

    def parse_pdf_cached(self, pdf_path: str, force: bool = False) -> ParsedDocument:
        """解析 PDF 并缓存 ParsedDocument，避免 search/chapter 接口重复解析"""
        path = Path(pdf_path).resolve()
        stat = path.stat()
        key = f"{path}:{stat.st_size}:{stat.st_mtime_ns}"
        if not force and key in self._parsed_doc_cache:
            return self._parsed_doc_cache[key]
        path_prefix = f"{path}:"
        for stale_key in [cached for cached in self._parsed_doc_cache if cached.startswith(path_prefix)]:
            self._parsed_doc_cache.pop(stale_key, None)
        parser = PDFParser(pdf_path)
        doc = parser.parse()
        self._parsed_doc_cache[key] = doc
        return doc

    def get_parsed_doc(self, pdf_path: str) -> ParsedDocument:
        """获取已缓存的 ParsedDocument（不存在则解析）"""
        return self.parse_pdf_cached(pdf_path)

    # ---------- 端到端数据手册（DS）提取 ----------

    def extract_datasheet(self, pdf_path: str,
                          progress_callback: Optional[Callable] = None) -> Dict[str, Any]:
        """端到端数据手册提取

        返回 DS 数据字典：
        {
            "device": {...},
            "pins": {...},         # pins.json 内容
            "electrical": {...},   # electrical.json 内容
            "mechanical": {...},   # 机械尺寸（可选）
            "source_files": [...],
        }

        由调用方（HTTP 层）负责持久化到 data/datasheets/{chip}.pins.json 等文件。
        """
        self.last_warnings = []
        self.last_llm_stats = None

        agent_team = self._get_ds_agent_team()
        if progress_callback:
            agent_team.progress_callback = progress_callback

        result = agent_team.extract(pdf_path)

        self.last_warnings = list(agent_team.warnings)
        try:
            self.last_llm_stats = agent_team.get_llm_stats()
        except Exception:
            self.last_llm_stats = None

        if progress_callback:
            progress_callback("done", 1.0, "DS 提取完成")
        return result
