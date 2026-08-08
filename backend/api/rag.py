"""
Agent 知识库构建 / AI 问答 API（阶段 A）

- POST /api/agent/build  构建知识库索引（body 全可选，A3 契约修复）
- POST /api/chat         SSE 流式问答（保持事件流格式，不套统一响应包装）
"""
import json
import os
import time
import traceback
import uuid
from pathlib import Path
from typing import List, Dict, Any, Optional

from fastapi import APIRouter, HTTPException
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field

from .state import (
    settings,
    sys_log,
    UPLOAD_DIR,
    SAMPLES_DIR,
    CACHE_DIR,
    chip_manager,
    orchestrator,
    agent_engines,
    agent_engine_lock,
    _get_llm_config,
    _llm_config_available,
)
from . import state
from .common import ok

router = APIRouter(prefix="/api", tags=["rag"])


class AgentBuildRequest(BaseModel):
    """知识库构建请求（所有字段可选：不传时按当前选中芯片构建）"""
    pdf_files: List[str] = Field(default_factory=list)
    json_dir: str = ""
    chip_name: str = ""
    rebuild: bool = False


class ChatRequest(BaseModel):
    message: str
    chip_name: str = ""
    pdf_name: str = ""
    history: List[Dict[str, Any]] = Field(default_factory=list)


@router.post("/agent/build")
def agent_build(req: Optional[AgentBuildRequest] = None):
    """构建 Agent 知识库索引（按芯片分库，PDF + JSON）

    V6: 支持 chip_name 按芯片分库，rebuild 强制重建。
    阶段 A: body 可为空（旧前端 POST 无 body 不再 422）。
    """
    req = req or AgentBuildRequest()

    # V6: 清洗 chip_name（剥离前端可能传入的 [PDF]/[SVD] 等 UI 后缀）
    from config import clean_chip_name
    chip_name = clean_chip_name(req.chip_name or "")

    # V6: 若传了 chip_name，优先从 data/chips/{chip}/ 读取文件
    pdf_paths = []
    json_dir = ""

    if chip_name and chip_manager.chip_exists(chip_name):
        # 从芯片目录读取 RM PDF
        rm_pdf = chip_manager.get_file_path(chip_name, "rm_pdf")
        if rm_pdf.exists():
            pdf_paths.append(str(rm_pdf))
        # JSON 目录指向芯片目录（registers.json 在那里）
        json_dir = str(chip_manager.chip_dir(chip_name))
    else:
        # 兼容旧路径：从 uploads 收集 PDF
        for name in req.pdf_files:
            if not name:
                continue
            candidate = Path(name)
            if not candidate.is_absolute():
                candidate = UPLOAD_DIR / name
            candidate = candidate.resolve()
            try:
                candidate.relative_to(UPLOAD_DIR.resolve())
            except ValueError:
                continue
            if candidate.exists() and candidate.is_file():
                pdf_paths.append(str(candidate))
        json_dir = req.json_dir or "data/samples"
        if not os.path.isabs(json_dir):
            json_dir = str(state.ROOT_DIR / json_dir)

        resolved_json_dir = Path(json_dir).resolve()
        allowed_json_dir = False
        for allowed_root in (SAMPLES_DIR.resolve(), chip_manager.root.resolve()):
            try:
                resolved_json_dir.relative_to(allowed_root)
                allowed_json_dir = True
                break
            except ValueError:
                continue
        if not allowed_json_dir:
            raise HTTPException(status_code=400, detail='JSON目录不在应用管理目录中')
        json_dir = str(resolved_json_dir)

    if not os.path.isdir(json_dir):
        raise HTTPException(status_code=400, detail=f'JSON目录不存在: {json_dir}')

    # 建库依赖 Embedding，不应强制要求 LLM Key；未配置 LLM 时
    # GraphRAG 使用确定性规则抽取。
    llm_cfg = _get_llm_config()

    try:
        from rag.multi_agent_rag import create_multi_agent_engine
    except ImportError as e:
        raise HTTPException(status_code=500, detail=f'加载 MultiAgentRAG 模块失败: {e}')

    try:
        engine = create_multi_agent_engine(
            pdf_paths=pdf_paths,
            json_dir=json_dir,
            llm_model=llm_cfg['model'],
            api_key=llm_cfg['api_key'],
            base_url=llm_cfg['base_url'],
            cache_root=str(CACHE_DIR),
            chip_name=chip_name,
            rebuild=req.rebuild,
        )
    except Exception as e:
        traceback.print_exc()
        raise HTTPException(status_code=500, detail=f'构建多Agent索引失败: {str(e)}')

    # 存入按芯片缓存的引擎字典
    with agent_engine_lock:
        agent_engines[chip_name] = engine
        state.agent_engine = engine  # 兼容旧代码

    # 统计索引块数
    pdf_chunks = len(engine.pdf_index.retriever.documents)
    json_chunks = len(engine.json_index.retriever.documents)
    if pdf_chunks == 0 and json_chunks == 0:
        raise HTTPException(status_code=422, detail='未生成任何可检索文档，请检查 PDF/JSON 源数据和 Embedding 配置')

    # V6: 更新芯片 manifest 的向量库状态
    if chip_name:
        embed_model = settings.embedding.local_model if settings.embedding.is_local else settings.embedding.model
        chip_manager.mark_vectors_built(chip_name, pdf_chunks, json_chunks, embed_model)

    return ok({
        'status': 'ok',
        'chip_name': chip_name,
        'pdf_chunks': pdf_chunks,
        'json_chunks': json_chunks,
        'pdf_files': [Path(p).name for p in pdf_paths],
        'reused': not req.rebuild and pdf_chunks > 0,
    }, message='知识库构建完成')


@router.post("/chat")
def chat(req: ChatRequest):
    """SSE 流式聊天 - 调用全局 agent_engine.run()，逐个 AgentEvent 推送

    注意：SSE 事件流不套用统一 {code,data,message} 包装。
    """
    if not req.message:
        raise HTTPException(status_code=400, detail='缺少 message 参数')

    from logger import get_logger
    chat_log = get_logger("chat", "api")
    req_id = str(uuid.uuid4())[:8]
    chat_log.info("[询问 %s] 开始 chip=%s pdf=%s message=%s",
                  req_id, req.chip_name or '(空)', req.pdf_name or '(空)', req.message[:200])

    # 同步生成器（agent.run 是同步 generator，不能放在 async 函数中用 await）
    def event_generator():
        t_start = time.time()
        event_count = 0
        final_answer = ""
        confidence = None
        level = None
        try:
            # V6: 按芯片查找已缓存的引擎
            # 指定了 chip_name 时，只用按芯片的引擎，不回退到全局引擎（避免误用其他芯片的库）
            from config import clean_chip_name
            chip = clean_chip_name(req.chip_name or "")
            with agent_engine_lock:
                if chip:
                    engine = agent_engines.get(chip)
                else:
                    engine = state.agent_engine
            if engine is None:
                # 首次使用，加载已有索引或构建新索引
                chat_log.info("[询问 %s] 首次使用，加载知识库 (chip=%s)", req_id, chip or "(空)")
                yield f"data: {json.dumps({'type': 'thinking', 'content': '正在加载知识库索引...'}, ensure_ascii=False)}\n\n"

                llm_cfg = _get_llm_config()
                if not _llm_config_available(llm_cfg):
                    chat_log.error("[询问 %s] 失败：LLM 服务未配置完整", req_id)
                    yield f"data: {json.dumps({'type': 'error', 'content': 'LLM 服务未配置完整，请先在设置中选择提供商和模型'}, ensure_ascii=False)}\n\n"
                    return

                # V6: 优先按芯片目录构建
                pdf_paths = []
                json_dir = ""
                if chip and chip_manager.chip_exists(chip):
                    rm_pdf = chip_manager.get_file_path(chip, "rm_pdf")
                    if rm_pdf.exists():
                        pdf_paths.append(str(rm_pdf))
                    json_dir = str(chip_manager.chip_dir(chip))
                else:
                    # 兼容旧路径
                    pdf_files = sorted([f.name for f in UPLOAD_DIR.glob("*.pdf")])
                    if not pdf_files:
                        chat_log.warning("[询问 %s] 失败：未找到PDF文件", req_id)
                        yield f"data: {json.dumps({'type': 'error', 'content': '未找到PDF文件，请先上传PDF手册'}, ensure_ascii=False)}\n\n"
                        return
                    pdf_paths = [str(UPLOAD_DIR / f) for f in pdf_files[:2]]
                    json_dir = str(SAMPLES_DIR)

                from rag.multi_agent_rag import create_multi_agent_engine
                engine = create_multi_agent_engine(
                    pdf_paths=pdf_paths,
                    json_dir=json_dir,
                    llm_model=llm_cfg['model'],
                    api_key=llm_cfg['api_key'],
                    base_url=llm_cfg['base_url'],
                    cache_root=str(CACHE_DIR),
                    chip_name=chip,
                )
                with agent_engine_lock:
                    agent_engines[chip] = engine
                    state.agent_engine = engine

                pdf_n = len(engine.pdf_index.retriever.documents)
                json_n = len(engine.json_index.retriever.documents)
                # V6.1: 根据 loaded_from_disk 显示不同消息
                if engine.loaded_from_disk:
                    chat_log.info("[询问 %s] ✅ 知识库从磁盘加载 chip=%s PDF块=%d JSON块=%d (无需重新嵌入)",
                                  req_id, chip, pdf_n, json_n)
                    yield f"data: {json.dumps({'type': 'thinking', 'content': f'已从磁盘加载知识库：{pdf_n}个PDF块 + {json_n}个JSON块，开始查询...'}, ensure_ascii=False)}\n\n"
                else:
                    chat_log.info("[询问 %s] 知识库构建完成 chip=%s PDF块=%d JSON块=%d 来源=%s",
                                  req_id, chip, pdf_n, json_n, engine.index_source)
                    yield f"data: {json.dumps({'type': 'thinking', 'content': f'知识库构建完成：{pdf_n}个PDF块 + {json_n}个JSON块，开始查询...'}, ensure_ascii=False)}\n\n"

            for event in engine.run(
                req.message,
                chip_name=req.chip_name,
                pdf_name=req.pdf_name,
                history=req.history,
            ):
                event_count += 1
                # 捕获关键事件用于日志汇总
                if event.type == 'final_answer':
                    final_answer = str(event.content)[:500]
                elif event.type == 'verify':
                    try:
                        if isinstance(event.content, dict):
                            confidence = event.content.get('confidence')
                            level = event.content.get('level')
                        elif isinstance(event.content, str):
                            data = json.loads(event.content)
                            confidence = data.get('confidence')
                            level = data.get('level')
                    except Exception:
                        pass
                payload = {
                    'type': event.type,
                    'content': event.content,
                }
                data = json.dumps(payload, ensure_ascii=False, default=str)
                yield f"data: {data}\n\n"

            elapsed = time.time() - t_start
            chat_log.info("[询问 %s] 完成 耗时=%.2fs 事件数=%d 置信度=%s 级别=%s",
                          req_id, elapsed, event_count,
                          f"{confidence:.2f}" if isinstance(confidence, (int, float)) else str(confidence),
                          level or '(无)')
            if final_answer:
                chat_log.debug("[询问 %s] 回答摘要: %s", req_id, final_answer[:200])
        except Exception as e:
            elapsed = time.time() - t_start
            chat_log.error("[询问 %s] 异常 耗时=%.2fs: %s\n%s", req_id, elapsed, e,
                           traceback.format_exc()[-500:], exc_info=False)
            err_payload = {
                'type': 'error',
                'content': f'Agent执行错误: {str(e)}\n{traceback.format_exc()[-300:]}',
            }
            data = json.dumps(err_payload, ensure_ascii=False, default=str)
            yield f"data: {data}\n\n"

    return StreamingResponse(
        event_generator(),
        media_type="text/event-stream; charset=utf-8",
        headers={
            'Cache-Control': 'no-cache',
            'X-Accel-Buffering': 'no',  # 禁用 nginx 缓冲，保证 SSE 实时推送
        },
    )
