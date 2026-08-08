"""
上传 / 解析 / 任务 API（阶段 A）

- POST /api/upload_pdf / upload_svd / upload_datasheet   上传归档
- POST /api/convert_svd / parse_svd_async / parse_datasheet_async  解析
- POST /api/parse_pdf / parse_ds  同步兼容端点（修复旧前端契约断链，A3）
- GET  /api/task/{task_id} / api/tasks  任务状态
"""
import os
import time
import traceback
import uuid
from pathlib import Path
from typing import List, Dict, Any, Optional

from fastapi import APIRouter, HTTPException, UploadFile, File
from pydantic import BaseModel, Field

from .state import (
    settings,
    sys_log,
    UPLOAD_DIR,
    CHIPS_DIR,
    DATASHEETS_DIR,
    chip_manager,
    _sanitize_chip_name,
    _resolve_managed_path,
    _read_upload_limited,
    _infer_chip_name_from_pdf,
    orchestrator,
    task_executor,
    create_parse_task,
    get_task as _get_task,
    tasks as _tasks,
    tasks_lock,
    _prune_tasks_locked,
    _extract_pdf_sync,
    _extract_datasheet_sync,
    run_parse_task,
    run_datasheet_task,
)
from .common import ok

router = APIRouter(prefix="/api", tags=["parse"])


# ───────────────────────── Pydantic 请求模型 ─────────────────────────

class ParseSvdRequest(BaseModel):
    pdf_path: str
    mode: str = "regex"
    chip_name: str = ""


class ParseSvdFileRequest(BaseModel):
    svd_path: str
    use_llm: bool = False
    chip_name: str = ""


class ParseDatasheetRequest(BaseModel):
    pdf_path: str
    chip_name: str = ""


# ───────────────────────── 上传 ─────────────────────────

@router.post("/upload_pdf")
async def upload_pdf(
    file: UploadFile = File(...),
    chip_name: str = "",
    pdf_type: str = "rm",  # rm / ds
):
    """上传 PDF 文件（V6：按芯片归档到 data/chips/{chip}/）"""
    if not file.filename or not file.filename.lower().endswith('.pdf'):
        raise HTTPException(status_code=400, detail="请上传 PDF 文件")

    # V6: 自动推断芯片名（若未传）
    if not chip_name:
        chip_name = _infer_chip_name_from_pdf(file.filename)
        sys_log.info("[upload_pdf] 自动推断芯片名: %s (from filename=%s)", chip_name, file.filename)

    if pdf_type not in ('rm', 'ds'):
        pdf_type = 'rm'
    file_key = 'rm_pdf' if pdf_type == 'rm' else 'ds_pdf'

    try:
        content = await _read_upload_limited(file, "pdf")

        # V6: 直接保存到 data/chips/{chip}/{rm|ds}.pdf
        chip_manager.ensure_chip_dir(chip_name)
        path = chip_manager.save_file_bytes(chip_name, file_key, content)

        from extractors.pdf_parser import PDFParser
        parser = PDFParser(str(path))
        doc = parser.parse()

        # 更新 manifest
        chip_manager.update_manifest(chip_name, {
            f"{file_key}_info": {
                "original_name": file.filename,
                "uploaded_at": time.strftime("%Y-%m-%d %H:%M:%S"),
                "pages": doc.total_pages,
                "chapters": len(doc.get_flat_chapters()),
            },
            "device_info": {
                "name": chip_name,
            },
        })

        # 同步刷新 PDF 列表缓存
        from .state import _update_pdf_list
        _update_pdf_list()

        sys_log.info("[upload_pdf] 已保存 %s → %s/%s (%d页)",
                     file.filename, chip_name, path.name, doc.total_pages)

        return ok({
            'chip_name': chip_name,
            'file_key': file_key,
            'filename': file.filename,
            'filepath': str(path),
            'pdf_title': doc.title,
            'total_pages': doc.total_pages,
            'chapter_count': len(doc.get_flat_chapters()),
            'message': f'PDF上传成功，已归档到芯片 {chip_name}',
        }, message='PDF 上传成功')
    except HTTPException:
        raise
    except Exception as e:
        traceback.print_exc()
        raise HTTPException(status_code=500, detail=f'PDF解析失败: {str(e)}')


@router.post("/upload_svd")
async def upload_svd(file: UploadFile = File(...), chip_name: str = ""):
    """上传 SVD XML 文件到 backend/uploads/"""
    if not file.filename:
        raise HTTPException(status_code=400, detail="缺少文件名")

    fname_lower = file.filename.lower()
    if not (fname_lower.endswith('.svd') or fname_lower.endswith('.xml')):
        raise HTTPException(status_code=400, detail="请上传 SVD XML 文件 (.svd 或 .xml)")

    try:
        file_id = str(uuid.uuid4())[:8]
        safe_filename = f"{file_id}_{file.filename}"
        filepath = UPLOAD_DIR / safe_filename

        content = await _read_upload_limited(file, "xml")
        with open(str(filepath), 'wb') as f:
            f.write(content)

        return ok({
            'file_id': file_id,
            'filename': file.filename,
            'filepath': str(filepath),
            'file_size': len(content),
            'file_type': 'svd_xml',
            'chip_name': _sanitize_chip_name(chip_name) if chip_name else '',
            'message': 'SVD 文件上传成功',
        }, message='SVD 文件上传成功')
    except HTTPException:
        raise
    except Exception as e:
        traceback.print_exc()
        raise HTTPException(status_code=500, detail=f'SVD上传失败: {str(e)}')


@router.post("/upload_datasheet")
async def upload_datasheet(
    file: UploadFile = File(...),
    chip_name: str = "",
    pdf_type: str = "ds",
):
    """上传数据手册（DS）PDF 文件（V6：按芯片归档到 data/chips/{chip}/ds.pdf）"""
    if not file.filename or not file.filename.lower().endswith('.pdf'):
        raise HTTPException(status_code=400, detail="请上传 PDF 文件")

    # V6: 自动推断芯片名
    if not chip_name:
        chip_name = _infer_chip_name_from_pdf(file.filename)
        sys_log.info("[upload_datasheet] 自动推断芯片名: %s (from filename=%s)", chip_name, file.filename)

    try:
        content = await _read_upload_limited(file, "pdf")

        # V6: 直接保存到 data/chips/{chip}/ds.pdf
        chip_manager.ensure_chip_dir(chip_name)
        path = chip_manager.save_file_bytes(chip_name, "ds_pdf", content)

        from extractors.pdf_parser import PDFParser
        parser = PDFParser(str(path))
        doc = parser.parse()

        # 更新 manifest
        chip_manager.update_manifest(chip_name, {
            "ds_pdf_info": {
                "original_name": file.filename,
                "uploaded_at": time.strftime("%Y-%m-%d %H:%M:%S"),
                "pages": doc.total_pages,
            },
        })

        return ok({
            'chip_name': chip_name,
            'file_key': 'ds_pdf',
            'filename': file.filename,
            'filepath': str(path),
            'pdf_title': doc.title,
            'total_pages': doc.total_pages,
            'chapter_count': len(doc.get_flat_chapters()),
            'file_type': 'datasheet_pdf',
            'message': f'数据手册上传成功，已归档到芯片 {chip_name}',
        }, message='数据手册上传成功')
    except HTTPException:
        raise
    except Exception as e:
        traceback.print_exc()
        raise HTTPException(status_code=500, detail=f'DS上传失败: {str(e)}')


# ───────────────────────── 转换 / 异步解析 ─────────────────────────

@router.post("/convert_svd")
def convert_svd(req: ParseSvdFileRequest):
    """解析 SVD XML 并转换为 SvdJsonDocument，保存到 data/chips/{chip}/registers_svd.json"""
    if not req.svd_path:
        raise HTTPException(status_code=400, detail='缺少 svd_path')

    svd_path = _resolve_managed_path(req.svd_path, [UPLOAD_DIR], ('.svd', '.xml'))

    try:
        doc = orchestrator.extract_svd(
            str(svd_path),
            use_llm=req.use_llm,
        )

        total_regs = sum(len(p.registers) for p in doc.peripherals)
        total_fields = sum(len(r.fields) for p in doc.peripherals for r in p.registers)

        # V6.2: 保存到 data/chips/{chip}/registers_svd.json（同时写 registers.json 兼容）
        saved_path = None
        try:
            raw_name = req.chip_name or doc.device.name or svd_path.stem
            safe_name = _sanitize_chip_name(raw_name)
            doc_dict = doc.to_dict()
            chip_manager.save_json(safe_name, "registers_svd_json", doc_dict)
            chip_manager.save_json(safe_name, "registers_json", doc_dict)
            saved_path = f"{safe_name}/registers_svd.json"
        except Exception:
            saved_path = None

        return ok({
            'device_name': doc.device.name,
            'peripheral_count': len(doc.peripherals),
            'register_count': total_regs,
            'field_count': total_fields,
            'group_count': len(doc.groups),
            'svd_json': doc.to_dict(),
            'saved_path': saved_path,
            'source': doc.source or 'svd',
            'message': 'SVD 转换完成',
        }, message='SVD 转换完成')
    except Exception as e:
        traceback.print_exc()
        raise HTTPException(status_code=500, detail=f'SVD转换失败: {str(e)}')


@router.post("/parse_svd_async")
def parse_svd_async(req: ParseSvdRequest):
    """异步解析 PDF 为 SVD（后台线程，返回 task_id）"""
    if not req.pdf_path:
        raise HTTPException(status_code=400, detail='缺少PDF路径')

    pdf_path = _resolve_managed_path(req.pdf_path, [CHIPS_DIR, UPLOAD_DIR], ('.pdf',))

    task_id = create_parse_task()
    task_executor.submit(run_parse_task, task_id, str(pdf_path), req.mode, req.chip_name)

    return ok({
        'task_id': task_id,
        'status': 'pending',
        'message': '任务已创建，正在排队...',
    }, message='解析任务已创建')


@router.post("/parse_datasheet_async")
def parse_datasheet_async(req: ParseDatasheetRequest):
    """异步解析数据手册（DS）PDF，提取引脚封装和电气参数

    结果保存到 data/chips/{chip}/pins.json 和 electrical.json
    """
    if not req.pdf_path:
        raise HTTPException(status_code=400, detail='缺少PDF路径')

    pdf_path = _resolve_managed_path(req.pdf_path, [CHIPS_DIR, UPLOAD_DIR], ('.pdf',))

    task_id = create_parse_task()
    task_executor.submit(run_datasheet_task, task_id, str(pdf_path), req.chip_name)

    return ok({
        'task_id': task_id,
        'status': 'pending',
        'message': 'DS 提取任务已创建，正在排队...',
    }, message='DS 提取任务已创建')


# ───────────────────────── 同步兼容端点（A3 契约修复） ─────────────────────────

@router.post("/parse_pdf")
def parse_pdf(req: ParseSvdRequest):
    """同步解析 PDF（兼容旧前端契约，直接返回 svd_json）

    说明：解析大手册耗时较长，新前端请改用 upload_pdf + parse_svd_async 轮询任务。
    """
    if not req.pdf_path:
        raise HTTPException(status_code=400, detail='缺少PDF路径')

    pdf_path = _resolve_managed_path(req.pdf_path, [CHIPS_DIR, UPLOAD_DIR], ('.pdf',))

    try:
        result = _extract_pdf_sync(str(pdf_path), req.mode, req.chip_name)
        return ok(result, message='PDF 解析完成')
    except HTTPException:
        raise
    except Exception as e:
        traceback.print_exc()
        raise HTTPException(status_code=500, detail=f'PDF解析失败: {str(e)}')


@router.post("/parse_ds")
def parse_ds(req: ParseDatasheetRequest):
    """同步解析数据手册（兼容旧前端契约，直接返回 pins_data）

    说明：新前端请改用 upload_datasheet + parse_datasheet_async 轮询任务。
    """
    if not req.pdf_path:
        raise HTTPException(status_code=400, detail='缺少PDF路径')

    pdf_path = _resolve_managed_path(req.pdf_path, [CHIPS_DIR, UPLOAD_DIR], ('.pdf',))

    try:
        result = _extract_datasheet_sync(str(pdf_path), req.chip_name)
        return ok(result, message='DS 提取完成')
    except HTTPException:
        raise
    except Exception as e:
        traceback.print_exc()
        raise HTTPException(status_code=500, detail=f'DS提取失败: {str(e)}')


# ───────────────────────── 任务状态 ─────────────────────────

@router.get("/task/{task_id}")
def get_task_status(task_id: str):
    """查询异步解析任务状态"""
    task = _get_task(task_id)
    if not task:
        raise HTTPException(status_code=404, detail='任务不存在')
    return ok(task)


@router.get("/tasks")
def list_tasks():
    """列出最近任务"""
    with tasks_lock:
        _prune_tasks_locked()
        task_list = []
        for tid, task in _tasks.items():
            task_list.append({
                'task_id': task['task_id'],
                'status': task['status'],
                'progress': task['progress'],
                'step': task['step'],
                'message': task['message'],
                'created_at': task['created_at'],
            })
        task_list.sort(key=lambda x: x['created_at'], reverse=True)
    return ok({'tasks': task_list[:20]})
