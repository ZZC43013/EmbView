"""
API 路由聚合（阶段 A：从 fastapi_app.py 单文件拆分为模块化路由）

- common.py      统一响应格式 {code, data, message}
- state.py       全局共享状态（路径/配置/任务池/引擎缓存）
- settings.py    配置与设置 API（llm / embedding / translation / rerank）
- chips.py       芯片管理 / 示例 / 数据手册 / 图谱 / 搜索
- parse.py       上传 / 解析 / 异步任务
- rag.py         Agent 知识库构建 / SSE 聊天
- knowledge.py   PDF 列表 / 章节检索 / 日志
"""
from . import common, state  # noqa: F401
from .settings import router as settings_router
from .chips import router as chips_router
from .parse import router as parse_router
from .rag import router as rag_router
from .knowledge import router as knowledge_router

routers = [
    settings_router,
    chips_router,
    parse_router,
    rag_router,
    knowledge_router,
]

__all__ = ['routers', 'settings_router', 'chips_router', 'parse_router', 'rag_router', 'knowledge_router']
