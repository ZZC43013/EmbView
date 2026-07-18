"""
RAG 知识库模块

提供：
- 芯片 JSON / PDF 章节的文档切分（PDF 按章节切分，带页码）
- ChromaDB 向量检索器（持久化，复用本地 bge-small-zh-v1.5 模型）
- 多 Agent RAG 引擎（V3-V4，协调Agent + 双专家 + 答案验证）
"""
from .chip_json_splitter import ChipJsonSplitter, ChunkMetadata, DocumentChunk
from .pdf_chunk_splitter import split_pdf_to_chunks, get_page_range_from_metadata
from .chroma_retriever import ChromaRetriever, is_chroma_available
from .agentic_rag import (
    PdfKnowledgeIndex,
    JsonKnowledgeIndex,
    AgentEvent,
    ToolResult,
)
from .multi_agent_rag import (
    MultiAgentRAGEngine,
    CoordinatorAgent,
    PdfSpecialistAgent,
    PdfKeywordSpecialist,
    JsonSpecialistAgent,
    AnswerVerifier,
    create_multi_agent_engine,
)

__all__ = [
    # 切分与检索
    "ChipJsonSplitter",
    "ChunkMetadata",
    "DocumentChunk",
    "split_pdf_to_chunks",
    "get_page_range_from_metadata",
    "ChromaRetriever",
    "is_chroma_available",
    # 数据结构与索引
    "PdfKnowledgeIndex",
    "JsonKnowledgeIndex",
    "AgentEvent",
    "ToolResult",
    # V3-V4 多 Agent RAG
    "MultiAgentRAGEngine",
    "CoordinatorAgent",
    "PdfSpecialistAgent",
    "PdfKeywordSpecialist",
    "JsonSpecialistAgent",
    "AnswerVerifier",
    "create_multi_agent_engine",
]
