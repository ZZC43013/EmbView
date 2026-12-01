"""
PDF 管理 / 章节检索 / 日志 API（阶段 A）

- GET  /api/pdf_list / api/pdf/{filename}    PDF 列表与文件流
- POST /api/search_pdf / api/chapter_content 章节检索（原 /search_pdf、/get_chapter_content）
- GET  /api/logs[/{category}]                日志查询
"""
import json
from pathlib import Path
from typing import Optional

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import FileResponse, RedirectResponse
from pydantic import BaseModel

from .state import (
    settings,
    sys_log,
    UPLOAD_DIR,
    CHIPS_DIR,
    chip_manager,
    orchestrator,
    get_log_files,
    read_log_tail,
)
from .common import ok

router = APIRouter(prefix="/api", tags=["knowledge"])


class SearchPdfRequest(BaseModel):
    pdf_path: str
    query: str = ""


class ChapterContentRequest(BaseModel):
    pdf_path: str
    page_start: int = 0
    page_end: int = 0


def _resolve_pdf_reference(raw_path: str) -> Path:
    """Resolve a public ``{chip}/rm.pdf`` reference or a managed legacy path."""
    normalized = str(raw_path or '').replace('\\', '/').strip('/')
    parts = normalized.split('/')
    if len(parts) == 2 and parts[1] in ('rm.pdf', 'ds.pdf'):
        chip_name = parts[0]
        if chip_manager.chip_exists(chip_name):
            file_key = 'rm_pdf' if parts[1] == 'rm.pdf' else 'ds_pdf'
            candidate = chip_manager.get_file_path(chip_name, file_key)
            if candidate.exists():
                return candidate.resolve()
        raise HTTPException(status_code=404, detail=f'PDF文件不存在: {normalized}')

    from .state import _resolve_managed_path
    return _resolve_managed_path(raw_path, [CHIPS_DIR, UPLOAD_DIR], ('.pdf',))


# ───────────────────────── PDF 列表与文件 ─────────────────────────

@router.get("/pdf_list")
def pdf_list():
    """返回可用 PDF 文件列表（V6：按芯片组织，扫描 data/chips/{chip}/）"""
    from .state import _resolve_managed_path  # noqa: F401 (保留调用链)

    files = []

    # V6: 扫描 data/chips/{chip}/
    chips = chip_manager.list_chips()
    for chip in chips:
        # 参考手册
        rm_path = chip_manager.get_file_path(chip, "rm_pdf")
        if rm_path.exists():
            files.append({
                'name': f"{chip} - 参考手册 (RM)",
                'filename': f"{chip}/rm.pdf",       # 新格式：{chip}/{filename}
                'chip_name': chip,
                'file_key': 'rm_pdf',
                'type': 'rm',
                'size': rm_path.stat().st_size,
            })
        # 数据手册
        ds_path = chip_manager.get_file_path(chip, "ds_pdf")
        if ds_path.exists():
            files.append({
                'name': f"{chip} - 数据手册 (DS)",
                'filename': f"{chip}/ds.pdf",
                'chip_name': chip,
                'file_key': 'ds_pdf',
                'type': 'ds',
                'size': ds_path.stat().st_size,
            })

    return ok({'files': files})


@router.get("/pdf/{filename:path}")
def get_pdf(filename: str):
    """返回 PDF 二进制流（V6：{chip}/rm.pdf 或 {chip}/ds.pdf 格式）"""
    parts = filename.split('/')
    if len(parts) == 2 and parts[1] in ('rm.pdf', 'ds.pdf'):
        chip_name = parts[0]
        file_key = 'rm_pdf' if parts[1] == 'rm.pdf' else 'ds_pdf'
        if chip_manager.chip_exists(chip_name):
            path = chip_manager.get_file_path(chip_name, file_key)
            if path.exists():
                return FileResponse(str(path), media_type="application/pdf", filename=path.name)
            raise HTTPException(status_code=404, detail=f'PDF文件不存在: {filename}')
        raise HTTPException(status_code=404, detail=f'芯片不存在: {chip_name}')

    raise HTTPException(status_code=404, detail=f'PDF文件不存在: {filename}')


# ───────────────────────── 章节检索（原野生路由迁移） ─────────────────────────

@router.post("/search_pdf")
def search_pdf(req: SearchPdfRequest):
    """搜索 PDF 章节标题（模糊匹配）"""
    if not req.pdf_path or not req.query:
        raise HTTPException(status_code=400, detail='缺少 pdf_path 或 query')

    pdf_path = _resolve_pdf_reference(req.pdf_path)

    try:
        doc = orchestrator.get_parsed_doc(str(pdf_path))
        results = []
        for ch in doc.get_flat_chapters():
            if req.query.lower() in ch.title.lower():
                parent_title = ch.parent.title if ch.parent else ''
                results.append({
                    'title': ch.title,
                    'level': ch.level,
                    'page_start': ch.page_start + 1,  # 转为 1-based
                    'page_end': (ch.page_end or ch.page_start) + 1,
                    'parent_title': parent_title,
                })
        return ok({'results': results})
    except Exception as e:
        import traceback
        traceback.print_exc()
        raise HTTPException(status_code=500, detail=f'搜索失败: {str(e)}')


@router.post("/chapter_content")
def get_chapter_content(req: ChapterContentRequest):
    """获取指定页码范围的文本块和表格内容"""
    if not req.pdf_path:
        raise HTTPException(status_code=400, detail='缺少 pdf_path')

    pdf_path = _resolve_pdf_reference(req.pdf_path)

    try:
        # 前端传入的是 1-based 页码，转为 0-based
        p_start = max(0, req.page_start - 1)
        p_end = max(0, req.page_end - 1)

        doc = orchestrator.get_parsed_doc(str(pdf_path))

        text_blocks = []
        for b in doc.text_blocks:
            if p_start <= b.page <= p_end:
                text_blocks.append({
                    'text': b.text,
                    'page': b.page + 1,
                    'font_size': b.font_size,
                    'is_bold': b.is_bold,
                })

        tables = []
        for pg in range(p_start, p_end + 1):
            for tbl in doc.get_tables_by_page(pg):
                tables.append({
                    'page': pg + 1,
                    'markdown': tbl.to_markdown(),
                })

        return ok({
            'text_blocks': text_blocks,
            'tables': tables,
        })
    except Exception as e:
        import traceback
        traceback.print_exc()
        raise HTTPException(status_code=500, detail=f'获取内容失败: {str(e)}')


# ───────────────────────── 旧地址 307 兼容（保留 POST 语义） ─────────────────────────

@router.post("/search_pdf_legacy", include_in_schema=False)
def _search_pdf_legacy():
    raise HTTPException(status_code=404, detail='请使用 /api/search_pdf')


# 旧路由 /search_pdf、/get_chapter_content → 307 重定向到新路径
def register_legacy_redirects(app):
    """注册无 /api 前缀的旧路由，307 保留方法与请求体转发到新端点"""

    @app.post("/search_pdf", include_in_schema=False)
    async def legacy_search_pdf(request: Request):
        return RedirectResponse(url="/api/search_pdf", status_code=307)

    @app.post("/get_chapter_content", include_in_schema=False)
    async def legacy_chapter_content(request: Request):
        return RedirectResponse(url="/api/chapter_content", status_code=307)


# ───────────────────────── 日志 ─────────────────────────

@router.get("/logs")
def list_logs():
    """列出日志文件及大小，供前端查验"""
    result = {}
    for cat, path_str in get_log_files().items():
        p = Path(path_str)
        if p.exists():
            size = p.stat().st_size
            result[cat] = {
                'path': path_str,
                'size': size,
                'size_mb': round(size / 1024 / 1024, 2),
                'exists': True,
            }
        else:
            result[cat] = {'path': path_str, 'exists': False}
    return ok({'log_dir': str(settings.log.dir), 'files': result})


@router.get("/logs/{category}")
def get_log_content(category: str, lines: int = 200):
    """读取指定分类日志的末尾 N 行"""
    return ok({
        'category': category,
        'lines': lines,
        'content': read_log_tail(category, lines),
    })
