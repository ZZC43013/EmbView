"""
FastAPI 应用入口（阶段 A：瘦身为组装层）

路由逻辑已拆分到 backend/api/（settings / chips / parse / rag / knowledge），
本文件只负责：
- 创建 app、配置 CORS
- 挂载所有 API 路由 + 旧路径 307 兼容
- 统一异常响应 {code, data, message}
- 静态前端资源服务
- 启动预热 / 关闭释放 ChromaDB
"""
import gc
import sys
import threading
from pathlib import Path

# 确保 backend 子目录可导入（源码运行 / 测试 / 打包后均可）
BACKEND_DIR = Path(__file__).parent.resolve()
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from fastapi import FastAPI, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from api import routers
from api.state import (
    settings,
    sys_log,
    FRONTEND_DIR,
    CACHE_DIR,
    UPLOAD_DIR,
    SAMPLES_DIR,
    chip_manager,
    agent_engines,
    agent_engine_lock,
    task_executor,
    _update_pdf_list,
    _get_llm_config,
)
from api.knowledge import register_legacy_redirects

# ───────────────────────── FastAPI 应用 ─────────────────────────

app = FastAPI(title="EmbView FastAPI", description="嵌入式可视化工具后端")

# 桌面模式使用同源前端，不需要 CORS。仅在用户显式配置可信 Origin 时启用。
if settings.server.cors_origins:
    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.server.cors_origins,
        allow_credentials=False,
        allow_methods=["GET", "POST", "DELETE"],
        allow_headers=["Content-Type", "Authorization"],
    )

# 统一 API 响应格式：{code, data, message}
# 仅包装 /api/ 路径；非 API 路径（静态资源等）保留 FastAPI 默认行为。
@app.exception_handler(HTTPException)
async def http_exception_handler(request: Request, exc: HTTPException):
    if request.url.path.startswith('/api/'):
        return JSONResponse(
            status_code=exc.status_code,
            content={
                'code': exc.status_code,
                'data': None,
                'message': str(exc.detail),
            },
            headers=getattr(exc, 'headers', None),
        )
    return JSONResponse(
        status_code=exc.status_code,
        content={'detail': str(exc.detail)},
        headers=getattr(exc, 'headers', None),
    )


@app.exception_handler(Exception)
async def unhandled_exception_handler(request: Request, exc: Exception):
    sys_log.error("未处理异常 %s %s: %s", request.method, request.url.path, exc, exc_info=True)
    if request.url.path.startswith('/api/'):
        return JSONResponse(
            status_code=500,
            content={'code': 500, 'data': None, 'message': f'服务器内部错误: {exc}'},
        )
    return JSONResponse(status_code=500, content={'detail': f'服务器内部错误: {exc}'})


# 挂载所有 API 路由模块
for r in routers:
    app.include_router(r)

# 旧路径 307 兼容：/search_pdf、/get_chapter_content → /api/ 前缀
register_legacy_redirects(app)


# ───────────────────────── 静态文件服务 ─────────────────────────

@app.get("/", include_in_schema=False)
def frontend_index():
    """桌面应用首页；不暴露项目根目录中的配置、源码和运行数据。"""
    return FileResponse(str(FRONTEND_DIR / "index.html"), media_type="text/html")


@app.get("/showcase", include_in_schema=False)
def showcase_page():
    """项目交互展示页；与完整工作台共享受控静态资源。"""
    return FileResponse(str(FRONTEND_DIR / "showcase.html"), media_type="text/html")


# 只暴露前端资源。芯片数据、日志、配置和上传文件必须经过受控 API。
app.mount("/frontend", StaticFiles(directory=str(FRONTEND_DIR), html=True), name="frontend")


# ───────────────────────── 启动 / 关闭 ─────────────────────────

@app.on_event("startup")
def _on_startup():
    """应用启动时同步 PDF 列表"""
    _update_pdf_list()
    sys_log.info("FastAPI 应用启动")
    sys_log.info("  前端静态目录: %s", FRONTEND_DIR)
    sys_log.info("  上传目录: %s", UPLOAD_DIR)
    sys_log.info("  缓存目录: %s", CACHE_DIR)
    sys_log.info("  样本目录: %s", SAMPLES_DIR)
    sys_log.info("  日志目录: %s", settings.log.dir)
    sys_log.info("  LLM 可用: %s (%s)", '是' if settings.llm.available else '否', settings.llm.provider)

    # V6.1: 后台预热所有已构建向量库的芯片引擎，避免首次查询时阻塞
    _prewarm_all_chips()


@app.on_event("shutdown")
def _on_shutdown():
    """应用关闭时清理资源

    V6.1: 显式释放所有引擎的 ChromaDB 客户端，确保 HNSW 索引被正确持久化。
    不释放的话，后台 compactor 可能被强制中断，导致 HNSW 索引文件缺失
    （这是 "每次打开都要重新嵌入" 的根因）。
    """
    sys_log.info("应用关闭中，释放 ChromaDB 资源...")
    with agent_engine_lock:
        engines = list(agent_engines.values())
        agent_engines.clear()
    task_executor.shutdown(wait=False, cancel_futures=True)
    # 释放每个引擎的 ChromaDB 客户端
    for engine in engines:
        try:
            # 显式置空引用，让 GC 回收 ChromaDB 客户端，触发持久化
            if hasattr(engine, 'pdf_index') and hasattr(engine.pdf_index, 'retriever'):
                engine.pdf_index.retriever._client = None
                engine.pdf_index.retriever._collection = None
            if hasattr(engine, 'json_index') and hasattr(engine.json_index, 'retriever'):
                engine.json_index.retriever._client = None
                engine.json_index.retriever._collection = None
        except Exception:
            pass
    # 给 GC 一点时间回收 ChromaDB 客户端
    gc.collect()
    sys_log.info("资源释放完成")


def _prewarm_all_chips():
    """后台预热所有已构建向量库的芯片引擎

    遍历 data/chips/{chip}/vectors/ 存在的芯片，在后台线程中调用 create_multi_agent_engine
    加载索引到内存缓存，使首次聊天时无需等待。
    """
    try:
        chips = chip_manager.list_chips()
        # 仅预热 manifest 中标记 vectors.built=True 的芯片
        chips_to_prewarm = []
        for chip in chips:
            try:
                manifest = chip_manager.load_manifest(chip)
                vectors_info = manifest.get("vectors", {}) if manifest else {}
                if vectors_info.get("built"):
                    chips_to_prewarm.append(chip)
            except Exception:
                # manifest 不存在或读取失败，检查 vectors 目录是否有内容
                vdir = chip_manager.vectors_dir(chip)
                if vdir.exists() and any(vdir.iterdir()):
                    chips_to_prewarm.append(chip)

        if not chips_to_prewarm:
            sys_log.info("[Prewarm] 无已构建向量库的芯片，跳过预热")
            return

        sys_log.info("[Prewarm] 计划预热 %d 个芯片: %s", len(chips_to_prewarm), chips_to_prewarm)

        def _prewarm_thread():
            for chip in chips_to_prewarm:
                try:
                    with agent_engine_lock:
                        if chip in agent_engines:
                            continue  # 已缓存，跳过
                    sys_log.info("[Prewarm] 预热芯片 %s ...", chip)
                    rm_pdf = chip_manager.get_file_path(chip, "rm_pdf")
                    pdf_paths = [str(rm_pdf)] if rm_pdf.exists() else []
                    json_dir = str(chip_manager.chip_dir(chip))

                    llm_cfg = _get_llm_config()
                    if not llm_cfg.get('api_key'):
                        sys_log.warning("[Prewarm] LLM API Key 未配置，跳过预热 %s", chip)
                        continue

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
                    pdf_n = len(engine.pdf_index.retriever.documents)
                    json_n = len(engine.json_index.retriever.documents)
                    src = "loaded" if engine.loaded_from_disk else "built"
                    sys_log.info("[Prewarm] ✅ %s 预热完成: PDF=%d JSON=%d 来源=%s",
                                 chip, pdf_n, json_n, src)
                except Exception as e:
                    sys_log.warning("[Prewarm] 预热 %s 失败: %s", chip, e, exc_info=True)

        t = threading.Thread(target=_prewarm_thread, name="prewarm", daemon=True)
        t.start()
    except Exception as e:
        sys_log.warning("[Prewarm] 预热初始化失败: %s", e, exc_info=True)


if __name__ == '__main__':
    import uvicorn
    host = settings.server.host
    port = settings.server.port
    sys_log.info("服务器运行在 http://localhost:%s", port)
    uvicorn.run(app, host=host, port=port)
