"""
FastAPI 应用 - 替换基于 http.server 的 server.py

迁移现有路由，并新增 AI 聊天 / PDF 查看 / Agent 知识库 端点。

新增能力：
- /api/pdf_list          列出可用 PDF 文件
- /api/pdf/{filename}    返回 PDF 二进制流
- /api/agent/build        构建 Agent 知识库索引
- /api/chat               SSE 流式聊天（基于 MultiAgentRAGEngine）
"""
import json
import os
import sys
import time
import threading
import uuid
from pathlib import Path
from typing import List, Dict, Any, Optional

from fastapi import FastAPI, HTTPException, UploadFile, File
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

# ───────────────────────── 路径与配置 ─────────────────────────

# 本文件位于 backend/ 下，项目根为上一级
BACKEND_DIR = Path(__file__).parent.resolve()
ROOT_DIR = BACKEND_DIR.parent

# 确保 backend 子目录可导入
sys.path.insert(0, str(BACKEND_DIR))
sys.path.insert(0, str(BACKEND_DIR / 'extractors'))
sys.path.insert(0, str(BACKEND_DIR / 'llm'))

# 导入统一配置（会加载 .env 文件，注入 os.environ）
try:
    from config import settings
except ImportError:
    sys.path.insert(0, str(BACKEND_DIR))
    from config import settings

UPLOAD_DIR = BACKEND_DIR / "uploads"
SAMPLES_DIR = ROOT_DIR / "data" / "samples"
DATASHEETS_DIR = ROOT_DIR / "data" / "datasheets"
CACHE_DIR = settings.cache.root
CHIPS_DIR = settings.chips.root

# 确保目录存在
UPLOAD_DIR.mkdir(parents=True, exist_ok=True)
SAMPLES_DIR.mkdir(parents=True, exist_ok=True)
DATASHEETS_DIR.mkdir(parents=True, exist_ok=True)
CHIPS_DIR.mkdir(parents=True, exist_ok=True)

# 芯片文件管理器（V6 统一管理 data/chips/{chip}/）
from chip_file_manager import ChipFileManager, _sanitize_chip_name
_chip_manager = ChipFileManager(CHIPS_DIR)

# 初始化日志系统（最早调用，确保后续模块可用 get_logger）
from logger import setup_logging, get_logger, get_log_files, read_log_tail
setup_logging()
sys_log = get_logger("system", "api")
sys_log.info("=" * 60)
sys_log.info("EmbView FastAPI 应用初始化")
sys_log.info("日志目录: %s", settings.log.dir)

# 导入提取器与编排层（懒加载 LLM/Agent）
from extractors.pdf_parser import PDFParser
from orchestrator import ExtractionOrchestrator

# 独立编排层：HTTP 层不再直接持有提取器，所有提取流程经此入口
_orchestrator = ExtractionOrchestrator(cache_root=str(CACHE_DIR), settings=settings)


# ───────────────────────── 全局变量 ─────────────────────────

# Agent 引擎全局实例（由 /api/agent/build 构建，供 /api/chat 使用）
# V6: 按芯片缓存引擎实例 {chip_name: engine}
_agent_engines: Dict[str, Any] = {}
_agent_engine_lock = threading.Lock()

# 兼容旧代码：_agent_engine 指向最近使用的引擎
_agent_engine = None

# 异步解析任务存储
_tasks: dict = {}
_tasks_lock = threading.Lock()


# ───────────────────────── 异步任务管理 ─────────────────────────

def create_parse_task() -> str:
    """创建一个解析任务，返回 task_id"""
    task_id = str(uuid.uuid4())[:12]
    with _tasks_lock:
        _tasks[task_id] = {
            'task_id': task_id,
            'status': 'pending',
            'progress': 0.0,
            'step': 'init',
            'message': '任务已创建',
            'logs': [],
            'result': None,
            'error': None,
            'warnings': [],
            'llm_stats': None,
            'created_at': time.time(),
            'started_at': None,
            'finished_at': None,
        }
    return task_id


def update_task_progress(task_id: str, step: str, progress: float, message: str, level: str = 'info'):
    """更新任务进度"""
    with _tasks_lock:
        task = _tasks.get(task_id)
        if not task:
            return
        task['step'] = step
        task['progress'] = max(0.0, min(1.0, progress))
        task['message'] = message
        task['logs'].append({
            'step': step,
            'progress': progress,
            'message': message,
            'level': level,
            'timestamp': time.time(),
        })
        if len(task['logs']) > 200:
            task['logs'] = task['logs'][-200:]


def get_task(task_id: str) -> Optional[dict]:
    """查询任务详情"""
    with _tasks_lock:
        task = _tasks.get(task_id)
        if not task:
            return None
        return {
            'task_id': task['task_id'],
            'status': task['status'],
            'progress': task['progress'],
            'step': task['step'],
            'message': task['message'],
            'logs': task['logs'][-50:],
            'result': task['result'] if task['status'] == 'completed' else None,
            'error': task['error'],
            'warnings': task['warnings'],
            'llm_stats': task['llm_stats'],
            'created_at': task['created_at'],
            'started_at': task['started_at'],
            'finished_at': task['finished_at'],
            'duration': (task['finished_at'] - task['started_at']) if task['finished_at'] and task['started_at'] else None,
        }


def run_parse_task(task_id: str, pdf_path: str, mode: str):
    """后台线程执行 PDF 解析任务"""
    task = _tasks.get(task_id)
    if not task:
        return

    def progress_callback(step, progress, message, level='info'):
        update_task_progress(task_id, step, progress, message, level)

    try:
        task['status'] = 'running'
        task['started_at'] = time.time()
        update_task_progress(task_id, 'start', 0.0, '开始解析...')

        svd_doc = _orchestrator.extract_pdf(pdf_path, mode=mode, progress_callback=progress_callback)

        task['warnings'] = list(_orchestrator.last_warnings)
        task['llm_stats'] = _orchestrator.last_llm_stats

        result = {
            'svd_json': svd_doc.to_dict(),
            'peripheral_count': len(svd_doc.peripherals),
            'register_count': sum(len(p.registers) for p in svd_doc.peripherals),
            'memory_region_count': len(svd_doc.memory_map),
            'pin_count': sum(len(pkg.pins) for pkg in svd_doc.packages),
            'package_count': len(svd_doc.packages),
            'interrupt_count': len(svd_doc.interrupts),
            'dma_channel_count': len(svd_doc.dma_channels),
            'clock_source_count': len(svd_doc.clock_tree.sources) if svd_doc.clock_tree else 0,
            'bus_topology_count': len(svd_doc.bus_topology),
            'flash_sector_count': len(svd_doc.flash_sectors),
            'clock_enable_bit_count': len(svd_doc.clock_enable_bits),
            'boot_mode_count': len(svd_doc.boot_modes),
            'power_mode_count': len(svd_doc.power_modes),
            'group_count': len(svd_doc.groups),
            'relation_count': len(svd_doc.relations),
            'device_name': svd_doc.device.name,
            'mode': mode,
        }

        # V6.2: 持久化到 data/chips/{chip}/registers_pdf.json（同时写 registers.json 兼容）
        # 保留 SVD 与 PDF 提取结果的区别
        try:
            raw_name = svd_doc.device.name or Path(pdf_path).stem
            safe_name = _sanitize_chip_name(raw_name)
            doc_dict = svd_doc.to_dict()
            # 保存到芯片目录 registers_pdf.json + registers.json（兼容）
            _chip_manager.save_json(safe_name, "registers_pdf_json", doc_dict)
            _chip_manager.save_json(safe_name, "registers_json", doc_dict)
            result['saved_path'] = f"{safe_name}/registers_pdf.json"
            result['source'] = svd_doc.source or 'pdf'
            update_task_progress(task_id, 'save', 1.0, f'已保存到 {safe_name}/registers_pdf.json')
        except Exception as e:
            update_task_progress(task_id, 'save', 1.0, f'保存失败: {e}', 'warning')

        task['result'] = result
        task['status'] = 'completed'
        task['finished_at'] = time.time()
        update_task_progress(task_id, 'done', 1.0, '解析完成')

    except Exception as e:
        import traceback
        error_detail = traceback.format_exc()
        task['error'] = {
            'message': str(e),
            'detail': error_detail,
        }
        task['status'] = 'failed'
        task['finished_at'] = time.time()
        update_task_progress(task_id, 'error', 1.0, f'解析失败: {str(e)}', 'error')


def run_datasheet_task(task_id: str, pdf_path: str):
    """后台线程执行数据手册（DS）提取任务

    提取结果保存到 data/datasheets/{chip}.pins.json 和 {chip}.electrical.json
    """
    task = _tasks.get(task_id)
    if not task:
        return

    def progress_callback(step, progress, message, level='info'):
        update_task_progress(task_id, step, progress, message, level)

    try:
        task['status'] = 'running'
        task['started_at'] = time.time()
        update_task_progress(task_id, 'start', 0.0, '开始解析数据手册...')

        ds_result = _orchestrator.extract_datasheet(pdf_path, progress_callback=progress_callback)

        task['warnings'] = list(_orchestrator.last_warnings)
        task['llm_stats'] = _orchestrator.last_llm_stats

        # 持久化到 data/datasheets/
        device_name = ds_result.get('device', {}).get('name', '') or Path(pdf_path).stem
        safe_name = _sanitize_chip_name(device_name)

        pins_data = ds_result.get('pins', {})
        electrical_data = ds_result.get('electrical', {})
        mechanical_data = ds_result.get('mechanical', {})

        # V6.2: 保存到 data/chips/{chip}/pins.json 和 electrical.json
        _chip_manager.save_json(safe_name, "pins_json", pins_data)
        _chip_manager.save_json(safe_name, "electrical_json", electrical_data)

        package_count = len(pins_data.get('packages', []))
        pin_count = sum(len(p.get('pins', [])) for p in pins_data.get('packages', []))
        electrical_param_count = sum(len(v) for v in electrical_data.get('categories', {}).values())

        result = {
            'device_name': device_name,
            'package_count': package_count,
            'pin_count': pin_count,
            'electrical_param_count': electrical_param_count,
            'electrical_category_count': len(electrical_data.get('categories', {})),
            'has_mechanical': bool(mechanical_data.get('packages')),
            'pins_path': f"{safe_name}/pins.json",
            'electrical_path': f"{safe_name}/electrical.json",
            'pins_data': pins_data,
            'electrical_data': electrical_data,
            'source': 'datasheet',
        }

        task['result'] = result
        task['status'] = 'completed'
        task['finished_at'] = time.time()
        update_task_progress(task_id, 'done', 1.0,
                             f'DS 提取完成：{package_count}封装, {pin_count}引脚, {electrical_param_count}电气参数')

    except Exception as e:
        import traceback
        error_detail = traceback.format_exc()
        task['error'] = {
            'message': str(e),
            'detail': error_detail,
        }
        task['status'] = 'failed'
        task['finished_at'] = time.time()
        update_task_progress(task_id, 'error', 1.0, f'DS 解析失败: {str(e)}', 'error')


def _update_pdf_list():
    """扫描上传目录，生成 backend/pdf_list.json 供前端加载"""
    try:
        pdf_files = []
        if UPLOAD_DIR.exists():
            for f in sorted(UPLOAD_DIR.glob('*.pdf')):
                pdf_files.append({
                    'name': f.name,
                    'path': str(f),
                })
        list_path = BACKEND_DIR / 'pdf_list.json'
        with open(list_path, 'w', encoding='utf-8') as fp:
            json.dump({'files': pdf_files}, fp, ensure_ascii=False, indent=2)
        sys_log.info("已更新 PDF 列表: %d 个文件", len(pdf_files))
    except Exception as e:
        sys_log.warning("更新 pdf_list.json 失败: %s", e, exc_info=True)


def _save_env_settings(kv: dict):
    """更新 .env 文件中的指定 key，保留其他 key 和注释"""
    env_path = ROOT_DIR / '.env'
    if not env_path.exists():
        with open(env_path, 'w', encoding='utf-8') as f:
            for k, v in kv.items():
                f.write(f"{k}={v}\n")
        return

    with open(env_path, 'r', encoding='utf-8') as f:
        lines = f.readlines()

    new_lines = []
    updated = set()
    for line in lines:
        stripped = line.strip()
        # 注释或空行
        if not stripped or stripped.startswith('#'):
            new_lines.append(line)
            continue
        # 匹配 key=
        if '=' in stripped:
            key = stripped.split('=', 1)[0].strip()
            if key in kv:
                new_lines.append(f"{key}={kv[key]}\n")
                updated.add(key)
            else:
                new_lines.append(line)
        else:
            new_lines.append(line)

    # 追加未存在的 key
    for k, v in kv.items():
        if k not in updated:
            new_lines.append(f"{k}={v}\n")

    with open(env_path, 'w', encoding='utf-8') as f:
        f.writelines(new_lines)


def _get_llm_config() -> dict:
    """从 .env / 环境变量 / settings 读取当前 LLM 配置"""
    return {
        'api_key': settings.llm.api_key,
        'base_url': settings.llm.base_url,
        'model': settings.llm.model,
        'provider': settings.llm.provider,
    }


# ───────────────────────── Pydantic 请求模型 ─────────────────────────

class LlmSettingsRequest(BaseModel):
    provider: str = ""
    api_key: str = ""
    model: str = ""
    base_url: str = ""


class EmbeddingSettingsRequest(BaseModel):
    """嵌入 API 设置请求"""
    mode: str = "local"  # local / api
    local_model: str = "BAAI/bge-m3"
    local_device: str = "auto"
    provider: str = "openai"
    api_key: str = ""
    base_url: str = ""
    model: str = "text-embedding-3-small"
    reuse_llm_key: bool = True


class TranslationSettingsRequest(BaseModel):
    """翻译 API 设置请求"""
    mode: str = "llm"  # llm / api
    provider: str = "baidu"
    api_key: str = ""
    api_secret: str = ""
    base_url: str = ""
    target_lang: str = "zh"
    reuse_llm_key: bool = True


class ParseSvdRequest(BaseModel):
    pdf_path: str
    mode: str = "regex"


class ParseSvdFileRequest(BaseModel):
    svd_path: str
    use_llm: bool = False


class SearchPdfRequest(BaseModel):
    pdf_path: str
    query: str = ""


class ChapterContentRequest(BaseModel):
    pdf_path: str
    page_start: int = 0
    page_end: int = 0


class AgentBuildRequest(BaseModel):
    pdf_files: List[str] = []
    json_dir: str = "data/samples"
    chip_name: str = ""
    rebuild: bool = False


class ChatRequest(BaseModel):
    message: str
    chip_name: str = ""
    pdf_name: str = ""
    history: List[Dict[str, Any]] = []


# ───────────────────────── FastAPI 应用 ─────────────────────────

app = FastAPI(title="EmbView FastAPI", description="嵌入式可视化工具后端")

# CORS 允许所有源
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


# ───────────────────────── GET 路由 ─────────────────────────

@app.get("/api/config")
def get_config():
    """返回 LLM 配置 / 模式 / 特性"""
    return {
        'llm_available': settings.llm.available,
        'current_provider': settings.llm.provider,
        'current_model': settings.llm.model,
        'modes': [
            {'id': 'regex', 'name': '快速模式', 'desc': '基于文本模式匹配，速度快'},
            {'id': 'llm', 'name': 'AI智能模式', 'desc': '基于LLM解析，更精准'},
        ],
        'features': [
            '层次化PDF结构解析',
            '分阶段寄存器提取',
            'LLM调用缓存',
            '混合模式（正则+LLM）',
            'Agent知识库（RAG）',
            'AI流式聊天',
        ],
    }


@app.get("/api/samples")
def list_samples():
    """列出可用芯片（V6：从 data/chips/{chip}/ 加载）

    V6 变更：
    - 不再扫描 data/samples/，改为扫描 data/chips/{chip}/
    - 寄存器数据从 data/chips/{chip}/registers.json 加载
    - 引脚数据从 data/chips/{chip}/pins.json 加载
    - 电气参数从 data/chips/{chip}/electrical.json 加载
    - 兼容回退：若 data/chips/ 无芯片，回退扫描 data/samples/
    """
    files = []

    # V6.2: 优先扫描 data/chips/{chip}/，SVD 和 PDF 分别返回
    chips = _chip_manager.list_chips()
    for chip in chips:
        # V6.2: 分别检查 SVD 和 PDF 提取结果
        for file_key, source, source_tag in [
            ("registers_svd_json", "svd", "SVD"),
            ("registers_pdf_json", "pdf", "PDF"),
        ]:
            reg_path = _chip_manager.get_file_path(chip, file_key)
            if not reg_path.exists():
                continue

            label = chip
            stats = {}
            has_pin_data = False

            try:
                with open(reg_path, 'r', encoding='utf-8') as f:
                    data = json.load(f)
                if isinstance(data, dict):
                    dev = data.get('device') or data.get('chip') or {}
                    if isinstance(dev, dict) and dev.get('name'):
                        label = dev['name']
                    stats = {
                        'peripheral_count': len(data.get('peripherals', [])),
                        'register_count': sum(len(p.get('registers', [])) for p in data.get('peripherals', [])),
                        'memory_region_count': len(data.get('memory_map', [])),
                        'interrupt_count': len(data.get('interrupts', [])),
                        'dma_channel_count': len(data.get('dma_channels', [])),
                        'clock_source_count': len(data.get('clock_tree', {}).get('sources', [])) if isinstance(data.get('clock_tree'), dict) else 0,
                        'bus_topology_count': len(data.get('bus_topology', [])),
                        'flash_sector_count': len(data.get('flash_sectors', [])),
                        'clock_enable_bit_count': len(data.get('clock_enable_bits', [])),
                        'boot_mode_count': len(data.get('boot_modes', [])),
                        'power_mode_count': len(data.get('power_modes', [])),
                        'group_count': len(data.get('groups', [])),
                        'relation_count': len(data.get('relations', [])),
                    }
                    packages = data.get('packages', [])
                    if packages and isinstance(packages, list) and len(packages) > 0:
                        pkg0 = packages[0] if isinstance(packages[0], dict) else {}
                        stats['package_type'] = pkg0.get('package_type') or pkg0.get('name') or ''
                        stats['pin_count'] = pkg0.get('pin_count') or len(pkg0.get('pins', []))
                        has_pin_data = len(pkg0.get('pins', [])) > 0
                    vendor = dev.get('vendor') if isinstance(dev, dict) else ''
                    if vendor:
                        stats['vendor'] = vendor
            except Exception as e:
                sys_log.warning("[samples] 读取 %s 失败: %s", reg_path, e)

            entry = {
                'name': f"{label} [{source_tag}]",
                'chip_name': label,
                'path': f"/api/chips/{chip}/files/{file_key}",
                'filename': f"{chip}.json",
                'source': source,
                'source_tag': source_tag,
                'stats': stats,
                'chip_dir': chip,
            }

            # V6: 引脚和电气参数从 data/chips/{chip}/ 加载
            pins_path = _chip_manager.get_file_path(chip, "pins_json")
            if pins_path.exists():
                entry['pins'] = f"/api/chips/{chip}/files/pins_json"
                entry['has_datasheet'] = True
                entry['datasheet_pins'] = f"/api/chips/{chip}/files/pins_json"

            electrical_path = _chip_manager.get_file_path(chip, "electrical_json")
            if electrical_path.exists():
                entry['has_datasheet'] = True
                entry['datasheet_electrical'] = f"/api/chips/{chip}/files/electrical_json"

            files.append(entry)

        # V6.2 兼容：若 registers_svd/pdf.json 都不存在，回退到 registers.json
        if not any(_chip_manager.get_file_path(chip, k).exists()
                   for k in ("registers_svd_json", "registers_pdf_json")):
            reg_path = _chip_manager.get_file_path(chip, "registers_json")
            if not reg_path.exists():
                continue
            source = 'pdf'
            stats = {}
            try:
                with open(reg_path, 'r', encoding='utf-8') as f:
                    data = json.load(f)
                if isinstance(data, dict):
                    doc_source = data.get('source')
                    if doc_source in ('pdf', 'svd'):
                        source = doc_source
                    dev = data.get('device') or data.get('chip') or {}
                    if isinstance(dev, dict) and dev.get('name'):
                        label = dev['name']
                    stats = {
                        'peripheral_count': len(data.get('peripherals', [])),
                        'register_count': sum(len(p.get('registers', [])) for p in data.get('peripherals', [])),
                    }
            except Exception:
                pass
            source_tag = 'SVD' if source == 'svd' else 'PDF'
            files.append({
                'name': f"{chip} [{source_tag}]",
                'chip_name': chip,
                'path': f"/api/chips/{chip}/files/registers_json",
                'filename': f"{chip}.json",
                'source': source,
                'source_tag': source_tag,
                'stats': stats,
                'chip_dir': chip,
            })

    return {'files': files}


# 注：/api/providers 端点已统一到下方 V6 多 API 区域（返回 LLM+Embedding+Translation 三类）


@app.get("/api/llm_settings")
def get_llm_settings():
    """获取当前 LLM 设置（API Key 脱敏）"""
    key = settings.llm.api_key
    masked = (key[:6] + '****' + key[-4:]) if len(key) > 12 else '****'
    return {
        'provider': settings.llm.provider,
        'model': settings.llm.model,
        'base_url': settings.llm.base_url,
        'api_key_masked': masked,
        'api_key_set': bool(key),
    }


@app.get("/api/task/{task_id}")
def get_task_status(task_id: str):
    """查询异步解析任务状态"""
    task = get_task(task_id)
    if not task:
        raise HTTPException(status_code=404, detail='任务不存在')
    return task


@app.get("/api/tasks")
def list_tasks():
    """列出最近任务"""
    with _tasks_lock:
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
    return {'tasks': task_list[:20]}


@app.get("/api/pdf_list")
def pdf_list():
    """返回可用 PDF 文件列表（V6：按芯片组织，扫描 data/chips/{chip}/）

    返回格式：
        {
          "files": [
            {
              "name": "STM32F103xx - 参考手册 (RM)",
              "filename": "STM32F103xx/rm.pdf",   # 新格式：{chip}/{file}
              "chip_name": "STM32F103xx",
              "file_key": "rm_pdf",
              "type": "rm",
              "size": 13119426
            },
            ...
          ]
        }

    兼容旧格式：若 data/chips/ 下没有芯片，回退扫描 backend/uploads/
    """
    files = []

    # V6: 扫描 data/chips/{chip}/
    chips = _chip_manager.list_chips()
    for chip in chips:
        # 参考手册
        rm_path = _chip_manager.get_file_path(chip, "rm_pdf")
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
        ds_path = _chip_manager.get_file_path(chip, "ds_pdf")
        if ds_path.exists():
            files.append({
                'name': f"{chip} - 数据手册 (DS)",
                'filename': f"{chip}/ds.pdf",
                'chip_name': chip,
                'file_key': 'ds_pdf',
                'type': 'ds',
                'size': ds_path.stat().st_size,
            })

    return {'files': files}


@app.get("/api/pdf/{filename:path}")
def get_pdf(filename: str):
    """返回 PDF 二进制流（V6：{chip}/rm.pdf 或 {chip}/ds.pdf 格式）"""
    parts = filename.split('/')
    if len(parts) == 2 and parts[1] in ('rm.pdf', 'ds.pdf'):
        chip_name = parts[0]
        file_key = 'rm_pdf' if parts[1] == 'rm.pdf' else 'ds_pdf'
        if _chip_manager.chip_exists(chip_name):
            path = _chip_manager.get_file_path(chip_name, file_key)
            if path.exists():
                return FileResponse(str(path), media_type="application/pdf", filename=path.name)
            raise HTTPException(status_code=404, detail=f'PDF文件不存在: {filename}')
        raise HTTPException(status_code=404, detail=f'芯片不存在: {chip_name}')

    raise HTTPException(status_code=404, detail=f'PDF文件不存在: {filename}')


# ───────────────────────── POST 路由 ─────────────────────────

@app.post("/api/llm_settings")
def set_llm_settings(req: LlmSettingsRequest):
    """保存 LLM 设置到 .env（运行时切换提供商 / API Key / Model）"""
    provider = req.provider.strip() or settings.llm.provider
    api_key = req.api_key.strip()
    # 留空表示保持当前 Key 不变（与前端 placeholder 说明一致）
    if not api_key:
        api_key = settings.llm.api_key
    model = req.model.strip()
    base_url = req.base_url.strip()

    # V6.1: custom provider 必须由用户自行填写 model 和 base_url，不做兜底
    if provider == "custom":
        if not model:
            raise HTTPException(
                status_code=400,
                detail='自定义模式必须填写"自定义模型名"（custom provider 无默认模型）'
            )
        if not base_url:
            raise HTTPException(
                status_code=400,
                detail='自定义模式必须填写 API Base URL（custom provider 无默认地址）'
            )

    # 自动根据 provider 推断 base_url 和 default_model（custom 已在上文校验，其他 provider 兜底）
    try:
        from llm.providers import resolve_provider
        resolved = resolve_provider(provider, api_key, model, base_url)
    except Exception as e:
        raise HTTPException(status_code=400, detail=f'解析提供商失败: {e}')

    # 更新内存中的 settings
    settings.llm.provider = resolved['provider']
    settings.llm.api_key = resolved['api_key']
    settings.llm.model = resolved['model']
    settings.llm.base_url = resolved['base_url']

    # 同步到 os.environ
    if resolved['api_key']:
        os.environ['OPENAI_API_KEY'] = resolved['api_key']
    if resolved['base_url']:
        os.environ['OPENAI_API_BASE'] = resolved['base_url']

    # 持久化到 .env
    try:
        _save_env_settings({
            'LLM_PROVIDER': resolved['provider'],
            'LLM_API_KEY': resolved['api_key'],
            'LLM_MODEL': resolved['model'],
            'LLM_BASE_URL': resolved['base_url'],
        })
    except Exception as e:
        sys_log.warning("持久化 .env 失败: %s", e, exc_info=True)

    # 失效编排层内部的 LLM / Agent 单例，强制下次重新初始化
    _orchestrator._llm_agent_team = None
    _orchestrator._llm = None

    return {
        'ok': True,
        'provider': settings.llm.provider,
        'model': settings.llm.model,
        'base_url': settings.llm.base_url,
    }


# ───────────────────────── API 提供商配置（V6 多 API） ─────────────────────────

@app.get("/api/providers")
def get_all_providers():
    """返回所有 API 提供商（LLM + Embedding + Translation）"""
    try:
        from llm.providers import list_all_providers
        return list_all_providers()
    except Exception as e:
        raise HTTPException(status_code=500, detail=f'加载提供商列表失败: {e}')


@app.get("/api/embedding_settings")
def get_embedding_settings():
    """获取当前嵌入 API 设置"""
    key = settings.embedding.api_key
    masked = (key[:6] + '****' + key[-4:]) if len(key) > 12 else ('****' if key else '')
    return {
        'mode': settings.embedding.mode,
        'local_model': settings.embedding.local_model,
        'local_device': settings.embedding.local_device,
        'provider': settings.embedding.provider,
        'model': settings.embedding.model,
        'base_url': settings.embedding.base_url,
        'api_key_masked': masked,
        'api_key_set': bool(key),
        'reuse_llm_key': settings.embedding.reuse_llm_key,
        'available': settings.embedding.available,
        'is_local': settings.embedding.is_local,
        # V6.4: 当前配置签名，前端可用于显示是否需要重建
        'signature': _embedding_signature(settings.embedding),
    }


@app.post("/api/embedding_settings")
def set_embedding_settings(req: EmbeddingSettingsRequest):
    """保存嵌入 API 设置到 .env

    V6.4: 自动解析 provider 的 base_url/default_model，检测模型变更返回 need_rebuild
    """
    # 记录旧配置，用于检测是否需要重建向量库
    old_signature = _embedding_signature(settings.embedding)

    # 自动解析 provider 的 base_url 和默认模型（API 模式）
    base_url = req.base_url
    model = req.model
    if req.mode == "api" and req.provider:
        try:
            from llm.providers import get_embedding_provider
            p = get_embedding_provider(req.provider)
            if p:
                if not base_url:
                    base_url = p.base_url
                if not model:
                    model = p.default_model
        except Exception:
            pass

    settings.embedding.mode = req.mode
    settings.embedding.local_model = req.local_model
    settings.embedding.local_device = req.local_device
    settings.embedding.provider = req.provider
    settings.embedding.api_key = req.api_key
    settings.embedding.base_url = base_url
    settings.embedding.model = model
    settings.embedding.reuse_llm_key = req.reuse_llm_key

    try:
        _save_env_settings({
            'EMBEDDING_MODE': req.mode,
            'EMBEDDING_LOCAL_MODEL': req.local_model,
            'EMBEDDING_LOCAL_DEVICE': req.local_device,
            'EMBEDDING_PROVIDER': req.provider,
            'EMBEDDING_API_KEY': req.api_key,
            'EMBEDDING_BASE_URL': base_url,
            'EMBEDDING_MODEL': model,
            'EMBEDDING_REUSE_LLM_KEY': str(req.reuse_llm_key).lower(),
        })
    except Exception as e:
        sys_log.warning("持久化嵌入配置到 .env 失败: %s", e, exc_info=True)

    # 检测模型是否变更（需要重建向量库）
    new_signature = _embedding_signature(settings.embedding)
    need_rebuild = old_signature != new_signature

    # 失效已缓存的引擎（嵌入模型可能变了）
    with _agent_engine_lock:
        _agent_engines.clear()
        global _agent_engine
        _agent_engine = None

    return {
        'ok': True,
        'mode': settings.embedding.mode,
        'available': settings.embedding.available,
        'need_rebuild': need_rebuild,
    }


def _embedding_signature(cfg) -> str:
    """生成嵌入配置签名，用于检测是否需要重建向量库

    只要 mode + 模型名 + provider 变化，就认为需要重建。
    """
    if cfg.is_local:
        return f"local:{cfg.local_model}"
    else:
        return f"api:{cfg.provider}:{cfg.model}"


@app.get("/api/translation_settings")
def get_translation_settings():
    """获取当前翻译 API 设置"""
    key = settings.translation.api_key
    masked = (key[:6] + '****' + key[-4:]) if len(key) > 12 else ('****' if key else '')
    return {
        'mode': settings.translation.mode,
        'provider': settings.translation.provider,
        'base_url': settings.translation.base_url,
        'api_key_masked': masked,
        'api_key_set': bool(key),
        'api_secret_set': bool(settings.translation.api_secret),
        'target_lang': settings.translation.target_lang,
        'reuse_llm_key': settings.translation.reuse_llm_key,
        'available': settings.translation.available,
    }


@app.post("/api/translation_settings")
def set_translation_settings(req: TranslationSettingsRequest):
    """保存翻译 API 设置到 .env"""
    settings.translation.mode = req.mode
    settings.translation.provider = req.provider
    settings.translation.api_key = req.api_key
    settings.translation.api_secret = req.api_secret
    settings.translation.base_url = req.base_url
    settings.translation.target_lang = req.target_lang
    settings.translation.reuse_llm_key = req.reuse_llm_key

    try:
        _save_env_settings({
            'TRANSLATION_MODE': req.mode,
            'TRANSLATION_PROVIDER': req.provider,
            'TRANSLATION_API_KEY': req.api_key,
            'TRANSLATION_API_SECRET': req.api_secret,
            'TRANSLATION_BASE_URL': req.base_url,
            'TRANSLATION_TARGET_LANG': req.target_lang,
            'TRANSLATION_REUSE_LLM_KEY': str(req.reuse_llm_key).lower(),
        })
    except Exception as e:
        sys_log.warning("持久化翻译配置到 .env 失败: %s", e, exc_info=True)

    return {'ok': True, 'mode': settings.translation.mode, 'available': settings.translation.available}


@app.get("/api/translation/local_status")
def get_local_translation_status():
    """查询本地翻译模型下载状态"""
    try:
        from llm.local_translator import is_available, get_model_status
        return {
            'available': is_available(),
            'models': get_model_status(),
        }
    except Exception as e:
        return {'available': False, 'models': {}, 'error': str(e)}


@app.post("/api/translation/download_local_model")
def download_local_translation_model(direction: str = "en-zh"):
    """下载本地翻译模型

    Args:
        direction: en-zh (英→中) 或 zh-en (中→英)
    """
    import threading

    direction_map = {
        "en-zh": ("en", "zh"),
        "zh-en": ("zh", "en"),
    }
    if direction not in direction_map:
        raise HTTPException(status_code=400, detail=f"不支持的方向: {direction}（可选: en-zh / zh-en）")

    src, tgt = direction_map[direction]

    # 用后台线程下载，避免 HTTP 超时
    download_status = {'progress': 0.0, 'done': False, 'error': None}

    def _download():
        try:
            from llm.local_translator import _download_model_files, _get_local_models_root, DEFAULT_MODELS
            from pathlib import Path

            model_name = DEFAULT_MODELS[(src, tgt)]
            local_root = _get_local_models_root()
            local_root.mkdir(parents=True, exist_ok=True)
            local_dir = local_root / model_name.split("/")[-1]

            sys_log.info("开始下载本地翻译模型 %s → %s", model_name, local_dir)

            # V6.1: 用 requests 直接下载，绕过 huggingface_hub 缓存权限问题
            # （huggingface_hub 1.23+ 在 hf-mirror.com 上 HEAD 请求验证失败）
            ok = _download_model_files(model_name, local_dir, mirror="https://hf-mirror.com")
            if not ok:
                raise RuntimeError("模型文件下载失败（关键文件缺失）")

            download_status['progress'] = 1.0
            download_status['done'] = True
            sys_log.info("本地翻译模型下载完成: %s", local_dir)
        except Exception as e:
            download_status['error'] = str(e)
            download_status['done'] = True
            sys_log.error("本地翻译模型下载失败: %s", e, exc_info=True)

    thread = threading.Thread(target=_download, daemon=True)
    thread.start()

    return {
        'ok': True,
        'message': f'正在后台下载 {src}→{tgt} 翻译模型，约 300MB',
        'direction': direction,
        'model_name': f"Helsinki-NLP/opus-mt-{src}-{tgt}",
    }


@app.get("/api/translation/download_progress")
def get_download_progress():
    """查询下载进度（简化版：检查模型文件是否就绪）"""
    try:
        from llm.local_translator import get_model_status
        return {'models': get_model_status()}
    except Exception as e:
        return {'models': {}, 'error': str(e)}


# ───────────────────────── 芯片文件管理（V6） ─────────────────────────

@app.get("/api/chips")
def list_chips():
    """列出所有芯片及其文件完备状态"""
    chips = _chip_manager.list_chips()
    result = []
    for chip in chips:
        completeness = _chip_manager.get_chip_completeness(chip)
        manifest = _chip_manager.load_manifest(chip)
        result.append({
            'chip_name': chip,
            'completeness': completeness,
            'manifest': {
                'vectors': manifest.get('vectors', {}),
                'device_info': manifest.get('device_info', {}),
                'updated_at': manifest.get('updated_at', ''),
            },
        })
    return {'chips': result}


@app.get("/api/chips/{chip_name}")
def get_chip_detail(chip_name: str):
    """获取单个芯片的详细文件状态和 manifest"""
    if not _chip_manager.chip_exists(chip_name):
        raise HTTPException(status_code=404, detail=f'芯片不存在: {chip_name}')
    file_status = _chip_manager.get_file_status(chip_name)
    completeness = _chip_manager.get_chip_completeness(chip_name)
    manifest = _chip_manager.load_manifest(chip_name)
    return {
        'chip_name': chip_name,
        'file_status': file_status,
        'completeness': completeness,
        'manifest': manifest,
    }


@app.delete("/api/chips/{chip_name}")
def delete_chip(chip_name: str):
    """删除芯片整个目录（包括向量库）"""
    # 同时清除缓存的引擎
    with _agent_engine_lock:
        _agent_engines.pop(chip_name, None)
    ok = _chip_manager.delete_chip(chip_name)
    if not ok:
        raise HTTPException(status_code=500, detail=f'删除失败: {chip_name}')
    return {'ok': True, 'chip_name': chip_name}


@app.delete("/api/chips/{chip_name}/vectors")
def clear_chip_vectors(chip_name: str):
    """清除芯片向量库（保留其他文件）"""
    with _agent_engine_lock:
        _agent_engines.pop(chip_name, None)
    ok = _chip_manager.clear_vectors(chip_name)
    if not ok:
        raise HTTPException(status_code=500, detail=f'清除向量库失败: {chip_name}')
    return {'ok': True, 'chip_name': chip_name}


@app.get("/api/chips/{chip_name}/files/{file_key}")
def get_chip_file(chip_name: str, file_key: str):
    """获取芯片某文件内容（JSON 文件返回 JSON，PDF 返回二进制流）"""
    if not _chip_manager.chip_exists(chip_name):
        raise HTTPException(status_code=404, detail=f'芯片不存在: {chip_name}')
    try:
        path = _chip_manager.get_file_path(chip_name, file_key)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    if not path.exists():
        raise HTTPException(status_code=404, detail=f'文件不存在: {file_key}')
    if path.suffix == '.pdf':
        return FileResponse(str(path), media_type="application/pdf", filename=path.name)
    return FileResponse(str(path), media_type="application/json", filename=path.name)


@app.post("/api/upload_pdf")
async def upload_pdf(
    file: UploadFile = File(...),
    chip_name: str = "",
    pdf_type: str = "rm",  # rm / ds
):
    """上传 PDF 文件（V6：按芯片归档到 data/chips/{chip}/）

    Args:
        chip_name: 芯片名（可选，不传则自动从文件名推断）
        pdf_type: PDF 类型，"rm"=参考手册 或 "ds"=数据手册
    """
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
        content = await file.read()

        # V6: 直接保存到 data/chips/{chip}/{rm|ds}.pdf
        _chip_manager.ensure_chip_dir(chip_name)
        path = _chip_manager.save_file_bytes(chip_name, file_key, content)

        parser = PDFParser(str(path))
        doc = parser.parse()

        # 更新 manifest
        _chip_manager.update_manifest(chip_name, {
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
        _update_pdf_list()

        sys_log.info("[upload_pdf] 已保存 %s → %s/%s (%d页)",
                     file.filename, chip_name, path.name, doc.total_pages)

        return {
            'chip_name': chip_name,
            'file_key': file_key,
            'filename': file.filename,
            'filepath': str(path),
            'pdf_title': doc.title,
            'total_pages': doc.total_pages,
            'chapter_count': len(doc.get_flat_chapters()),
            'message': f'PDF上传成功，已归档到芯片 {chip_name}',
        }
    except Exception as e:
        import traceback
        traceback.print_exc()
        raise HTTPException(status_code=500, detail=f'PDF解析失败: {str(e)}')


def _infer_chip_name_from_pdf(filename: str) -> str:
    """从 PDF 文件名推断芯片名（保守策略，无法推断时返回 'unknown_chip'）

    规则：
    1. 去掉常见前缀（8位hex_ 哈希）和路径
    2. 搜索常见 STM32 命名模式：STM32F1xx / STM32F103xx / STM32F407 等
    3. 搜索 GD32 / CH32 / ESP32 / nRF 等常见品牌
    4. 若都未匹配，取文件名第一段（下划线分隔）
    """
    import re
    if not filename:
        return 'unknown_chip'

    # 仅取文件名（去路径）
    name = filename.rsplit('/', 1)[-1].rsplit('\\', 1)[-1]
    # 去扩展名
    name = name.rsplit('.pdf', 1)[0]
    # 去掉8位hex前缀（上传时加的哈希）
    name = re.sub(r'^[0-9a-f]{8}_', '', name, flags=re.IGNORECASE)

    # 常见芯片命名模式
    patterns = [
        r'(STM32F\d{1,3}[A-Z]*\d*[A-Z]*)',   # STM32F103xx, STM32F407VG
        r'(STM32H\d{1,3}[A-Z]*\d*[A-Z]*)',   # STM32H7
        r'(STM32L\d{1,3}[A-Z]*\d*[A-Z]*)',   # STM32L4
        r'(STM32G\d{1,3}[A-Z]*\d*[A-Z]*)',   # STM32G4
        r'(GD32F\d{1,3}[A-Z]*\d*[A-Z]*)',    # GD32F103
        r'(CH32V\d{1,3}[A-Z]*\d*[A-Z]*)',    # CH32V307
        r'(ESP32[A-Z0-9]*)',                 # ESP32, ESP32S3
        r'(nRF\d{4,5}[A-Z]*)',               # nRF52840
        r'(ATmega\d+[A-Z]*)',                # ATmega328P
        r'(ATSAM\d+[A-Z]*)',                 # ATSAM3X8E
    ]
    for pat in patterns:
        m = re.search(pat, name, re.IGNORECASE)
        if m:
            chip = m.group(1)
            # 规范化：将末尾的纯数字（如 103）替换为 xx（如 STM32F103xx）
            # 但保留 STM32F407 这种完整型号
            # 这里保守策略：原样返回匹配到的型号
            return chip

    # 兜底：取文件名第一段（下划线分隔的第一个 token）
    first_token = name.split('_')[0].split('-')[0]
    if first_token and first_token.lower() not in ('cd', 'en', 'dm', 'an'):
        return first_token

    return 'unknown_chip'


@app.post("/api/upload_svd")
async def upload_svd(file: UploadFile = File(...)):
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

        content = await file.read()
        with open(str(filepath), 'wb') as f:
            f.write(content)

        return {
            'file_id': file_id,
            'filename': file.filename,
            'filepath': str(filepath),
            'file_size': len(content),
            'file_type': 'svd_xml',
            'message': 'SVD 文件上传成功',
        }
    except Exception as e:
        import traceback
        traceback.print_exc()
        raise HTTPException(status_code=500, detail=f'SVD上传失败: {str(e)}')


@app.post("/api/convert_svd")
def convert_svd(req: ParseSvdFileRequest):
    """解析 SVD XML 并转换为 SvdJsonDocument，保存到 data/chips/{chip}/registers_svd.json"""
    if not req.svd_path:
        raise HTTPException(status_code=400, detail='缺少 svd_path')

    if not os.path.exists(req.svd_path):
        raise HTTPException(status_code=404, detail='SVD 文件不存在')

    try:
        doc = _orchestrator.extract_svd(
            req.svd_path,
            use_llm=req.use_llm,
        )

        total_regs = sum(len(p.registers) for p in doc.peripherals)
        total_fields = sum(len(r.fields) for p in doc.peripherals for r in p.registers)

        # V6.2: 保存到 data/chips/{chip}/registers_svd.json（同时写 registers.json 兼容）
        # 保留 SVD 与 PDF 提取结果的区别
        try:
            raw_name = doc.device.name or Path(req.svd_path).stem
            safe_name = _sanitize_chip_name(raw_name)
            doc_dict = doc.to_dict()
            _chip_manager.save_json(safe_name, "registers_svd_json", doc_dict)
            _chip_manager.save_json(safe_name, "registers_json", doc_dict)
            saved_path = f"{safe_name}/registers_svd.json"
        except Exception:
            saved_path = None

        return {
            'device_name': doc.device.name,
            'peripheral_count': len(doc.peripherals),
            'register_count': total_regs,
            'field_count': total_fields,
            'group_count': len(doc.groups),
            'svd_json': doc.to_dict(),
            'saved_path': saved_path,
            'source': doc.source or 'svd',
            'message': 'SVD 转换完成',
        }
    except Exception as e:
        import traceback
        traceback.print_exc()
        raise HTTPException(status_code=500, detail=f'SVD转换失败: {str(e)}')


@app.post("/api/parse_svd_async")
def parse_svd_async(req: ParseSvdRequest):
    """异步解析 PDF 为 SVD（后台线程，返回 task_id）"""
    if not req.pdf_path:
        raise HTTPException(status_code=400, detail='缺少PDF路径')

    if not os.path.exists(req.pdf_path):
        raise HTTPException(status_code=404, detail='PDF文件不存在')

    task_id = create_parse_task()
    thread = threading.Thread(
        target=run_parse_task,
        args=(task_id, req.pdf_path, req.mode),
        daemon=True,
    )
    thread.start()

    return {
        'task_id': task_id,
        'status': 'pending',
        'message': '任务已创建，正在排队...',
    }


@app.post("/api/upload_datasheet")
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
        content = await file.read()

        # V6: 直接保存到 data/chips/{chip}/ds.pdf
        _chip_manager.ensure_chip_dir(chip_name)
        path = _chip_manager.save_file_bytes(chip_name, "ds_pdf", content)

        parser = PDFParser(str(path))
        doc = parser.parse()

        # 更新 manifest
        _chip_manager.update_manifest(chip_name, {
            "ds_pdf_info": {
                "original_name": file.filename,
                "uploaded_at": time.strftime("%Y-%m-%d %H:%M:%S"),
                "pages": doc.total_pages,
            },
        })

        return {
            'chip_name': chip_name,
            'file_key': 'ds_pdf',
            'filename': file.filename,
            'filepath': str(path),
            'pdf_title': doc.title,
            'total_pages': doc.total_pages,
            'chapter_count': len(doc.get_flat_chapters()),
            'file_type': 'datasheet_pdf',
            'message': f'数据手册上传成功，已归档到芯片 {chip_name}',
        }
    except Exception as e:
        import traceback
        traceback.print_exc()
        raise HTTPException(status_code=500, detail=f'DS上传失败: {str(e)}')


class ParseDatasheetRequest(BaseModel):
    pdf_path: str


@app.post("/api/parse_datasheet_async")
def parse_datasheet_async(req: ParseDatasheetRequest):
    """异步解析数据手册（DS）PDF，提取引脚封装和电气参数

    结果保存到 data/datasheets/{chip}.pins.json 和 {chip}.electrical.json
    """
    if not req.pdf_path:
        raise HTTPException(status_code=400, detail='缺少PDF路径')

    if not os.path.exists(req.pdf_path):
        raise HTTPException(status_code=404, detail='PDF文件不存在')

    task_id = create_parse_task()
    thread = threading.Thread(
        target=run_datasheet_task,
        args=(task_id, req.pdf_path),
        daemon=True,
    )
    thread.start()

    return {
        'task_id': task_id,
        'status': 'pending',
        'message': 'DS 提取任务已创建，正在排队...',
    }


@app.get("/api/datasheets/{chip}")
def get_datasheet_data(chip: str):
    """获取指定芯片的数据手册（DS）数据

    返回 pins.json 和 electrical.json 的合并内容
    """
    pins_path = DATASHEETS_DIR / f"{chip}.pins.json"
    electrical_path = DATASHEETS_DIR / f"{chip}.electrical.json"

    pins_data = None
    electrical_data = None

    if pins_path.exists():
        try:
            with open(pins_path, 'r', encoding='utf-8') as f:
                pins_data = json.load(f)
        except Exception:
            pass

    if electrical_path.exists():
        try:
            with open(electrical_path, 'r', encoding='utf-8') as f:
                electrical_data = json.load(f)
        except Exception:
            pass

    if pins_data is None and electrical_data is None:
        raise HTTPException(status_code=404, detail=f'未找到 {chip} 的数据手册数据')

    return {
        'chip': chip,
        'pins': pins_data,
        'electrical': electrical_data,
        'has_pins': pins_data is not None,
        'has_electrical': electrical_data is not None,
    }


@app.get("/api/datasheets")
def list_datasheets():
    """列出所有已提取的数据手册（DS）数据"""
    result = []
    if DATASHEETS_DIR.exists():
        # 收集所有 chips（去重 pins/electrical 后缀）
        chips = set()
        for p in DATASHEETS_DIR.glob('*.pins.json'):
            # 文件名格式 {chip}.pins.json，去掉 ".pins.json" 后缀（9 字符）
            chips.add(p.name[:-len('.pins.json')])
        for p in DATASHEETS_DIR.glob('*.electrical.json'):
            # 文件名格式 {chip}.electrical.json，去掉 ".electrical.json" 后缀（16 字符）
            chips.add(p.name[:-len('.electrical.json')])

        for chip in sorted(chips):
            pins_path = DATASHEETS_DIR / f"{chip}.pins.json"
            electrical_path = DATASHEETS_DIR / f"{chip}.electrical.json"

            entry = {
                'chip': chip,
                'has_pins': pins_path.exists(),
                'has_electrical': electrical_path.exists(),
            }

            if pins_path.exists():
                try:
                    with open(pins_path, 'r', encoding='utf-8') as f:
                        pins_data = json.load(f)
                    entry['package_count'] = len(pins_data.get('packages', []))
                    entry['pin_count'] = sum(
                        len(p.get('pins', []))
                        for p in pins_data.get('packages', [])
                    )
                    entry['source'] = pins_data.get('source', 'datasheet')
                except Exception:
                    pass

            if electrical_path.exists():
                try:
                    with open(electrical_path, 'r', encoding='utf-8') as f:
                        electrical_data = json.load(f)
                    entry['electrical_param_count'] = sum(
                        len(v) for v in electrical_data.get('categories', {}).values()
                    )
                except Exception:
                    pass

            result.append(entry)

    return {'datasheets': result}


@app.post("/search_pdf")
def search_pdf(req: SearchPdfRequest):
    """搜索 PDF 章节标题（模糊匹配）"""
    if not req.pdf_path or not req.query:
        raise HTTPException(status_code=400, detail='缺少 pdf_path 或 query')

    if not os.path.exists(req.pdf_path):
        raise HTTPException(status_code=404, detail='PDF文件不存在')

    try:
        doc = _orchestrator.get_parsed_doc(req.pdf_path)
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
        return {'results': results}
    except Exception as e:
        import traceback
        traceback.print_exc()
        raise HTTPException(status_code=500, detail=f'搜索失败: {str(e)}')


@app.post("/get_chapter_content")
def get_chapter_content(req: ChapterContentRequest):
    """获取指定页码范围的文本块和表格内容"""
    if not req.pdf_path:
        raise HTTPException(status_code=400, detail='缺少 pdf_path')

    if not os.path.exists(req.pdf_path):
        raise HTTPException(status_code=404, detail='PDF文件不存在')

    try:
        # 前端传入的是 1-based 页码，转为 0-based
        p_start = max(0, req.page_start - 1)
        p_end = max(0, req.page_end - 1)

        doc = _orchestrator.get_parsed_doc(req.pdf_path)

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

        return {
            'text_blocks': text_blocks,
            'tables': tables,
        }
    except Exception as e:
        import traceback
        traceback.print_exc()
        raise HTTPException(status_code=500, detail=f'获取内容失败: {str(e)}')


# ───────────────────────── Agent 知识库 / 聊天 ─────────────────────────

@app.post("/api/agent/build")
def agent_build(req: AgentBuildRequest):
    """构建 Agent 知识库索引（按芯片分库，PDF + JSON）

    V6: 支持 chip_name 按芯片分库，rebuild 强制重建。
    若不传 chip_name，则回退到全局共享库（兼容旧行为）。
    """
    global _agent_engine

    # V6: 清洗 chip_name（剥离前端可能传入的 [PDF]/[SVD] 等 UI 后缀）
    from config import clean_chip_name
    chip_name = clean_chip_name(req.chip_name or "")

    # V6: 若传了 chip_name，优先从 data/chips/{chip}/ 读取文件
    pdf_paths = []
    json_dir = ""

    if chip_name and _chip_manager.chip_exists(chip_name):
        # 从芯片目录读取 RM PDF
        rm_pdf = _chip_manager.get_file_path(chip_name, "rm_pdf")
        if rm_pdf.exists():
            pdf_paths.append(str(rm_pdf))
        # JSON 目录指向芯片目录（registers.json 在那里）
        json_dir = str(_chip_manager.chip_dir(chip_name))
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
        json_dir = req.json_dir
        if not os.path.isabs(json_dir):
            json_dir = str(ROOT_DIR / json_dir)

    if not os.path.isdir(json_dir):
        raise HTTPException(status_code=400, detail=f'JSON目录不存在: {json_dir}')

    # 读取 LLM 配置
    llm_cfg = _get_llm_config()
    if not llm_cfg['api_key']:
        raise HTTPException(status_code=400, detail='LLM API Key 未配置，请先在设置中填写')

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
        import traceback
        traceback.print_exc()
        raise HTTPException(status_code=500, detail=f'构建多Agent索引失败: {str(e)}')

    # 存入按芯片缓存的引擎字典
    with _agent_engine_lock:
        _agent_engines[chip_name] = engine
        _agent_engine = engine  # 兼容旧代码

    # 统计索引块数
    pdf_chunks = len(engine.pdf_index.retriever.documents)
    json_chunks = len(engine.json_index.retriever.documents)

    # V6: 更新芯片 manifest 的向量库状态
    if chip_name:
        embed_model = settings.embedding.local_model if settings.embedding.is_local else settings.embedding.model
        _chip_manager.mark_vectors_built(chip_name, pdf_chunks, json_chunks, embed_model)

    return {
        'status': 'ok',
        'chip_name': chip_name,
        'pdf_chunks': pdf_chunks,
        'json_chunks': json_chunks,
        'pdf_files': [Path(p).name for p in pdf_paths],
        'reused': not req.rebuild and pdf_chunks > 0,
    }


@app.post("/api/chat")
def chat(req: ChatRequest):
    """SSE 流式聊天 - 调用全局 agent_engine.run()，逐个 AgentEvent 推送"""
    if not req.message:
        raise HTTPException(status_code=400, detail='缺少 message 参数')

    chat_log = get_logger("chat", "api")
    req_id = str(uuid.uuid4())[:8]
    chat_log.info("[询问 %s] 开始 chip=%s pdf=%s message=%s",
                  req_id, req.chip_name or '(空)', req.pdf_name or '(空)', req.message[:200])

    # 同步生成器（agent.run 是同步 generator，不能放在 async 函数中用 await）
    def event_generator():
        global _agent_engine
        t_start = time.time()
        event_count = 0
        final_answer = ""
        confidence = None
        level = None
        try:
            # V6: 按芯片查找已缓存的引擎
            # 指定了 chip_name 时，只用按芯片的引擎，不回退到全局 _agent_engine（避免误用其他芯片的库）
            # 清洗 chip_name：剥离前端可能传入的 [PDF]/[SVD] 等 UI 后缀
            from config import clean_chip_name
            chip = clean_chip_name(req.chip_name or "")
            with _agent_engine_lock:
                if chip:
                    engine = _agent_engines.get(chip)
                else:
                    engine = _agent_engine
            if engine is None:
                # 首次使用，加载已有索引或构建新索引
                chat_log.info("[询问 %s] 首次使用，加载知识库 (chip=%s)", req_id, chip or "(空)")
                yield f"data: {json.dumps({'type': 'thinking', 'content': '正在加载知识库索引...'}, ensure_ascii=False)}\n\n"

                llm_cfg = _get_llm_config()
                if not llm_cfg.get('api_key'):
                    chat_log.error("[询问 %s] 失败：LLM API Key 未配置", req_id)
                    yield f"data: {json.dumps({'type': 'error', 'content': 'LLM API Key 未配置，请先在设置中填写'}, ensure_ascii=False)}\n\n"
                    return

                # V6: 优先按芯片目录构建
                pdf_paths = []
                json_dir = ""
                if chip and _chip_manager.chip_exists(chip):
                    rm_pdf = _chip_manager.get_file_path(chip, "rm_pdf")
                    if rm_pdf.exists():
                        pdf_paths.append(str(rm_pdf))
                    json_dir = str(_chip_manager.chip_dir(chip))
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
                with _agent_engine_lock:
                    _agent_engines[chip] = engine
                    _agent_engine = engine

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
                    # 验证事件含 confidence/level
                    try:
                        if isinstance(event.content, dict):
                            confidence = event.content.get('confidence')
                            level = event.content.get('level')
                        elif isinstance(event.content, str):
                            import json as _json
                            data = _json.loads(event.content)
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
            import traceback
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


# ───────────────────────── 静态文件服务 ─────────────────────────

# 日志查询端点（必须在静态文件挂载前注册）
@app.get("/api/logs")
def list_logs():
    """列出日志文件及大小，供前端查验"""
    from pathlib import Path as _P
    result = {}
    for cat, path_str in get_log_files().items():
        p = _P(path_str)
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
    return {'log_dir': str(settings.log.dir), 'files': result}


@app.get("/api/logs/{category}")
def get_log_content(category: str, lines: int = 200):
    """读取指定分类日志的末尾 N 行"""
    return {
        'category': category,
        'lines': lines,
        'content': read_log_tail(category, lines),
    }


# 挂载根目录为静态文件，让 /frontend/index.html 能访问。
# 必须放在所有 API 路由定义之后，否则会拦截路由请求。
app.mount("/", StaticFiles(directory=str(ROOT_DIR), html=True), name="static")


# ───────────────────────── 启动入口 ─────────────────────────

@app.on_event("startup")
def _on_startup():
    """应用启动时同步 PDF 列表"""
    _update_pdf_list()
    sys_log.info("FastAPI 应用启动")
    sys_log.info("  静态文件根目录: %s", ROOT_DIR)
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
    with _agent_engine_lock:
        engines = list(_agent_engines.values())
        _agent_engines.clear()
        global _agent_engine
        _agent_engine = None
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
    import gc
    gc.collect()
    sys_log.info("资源释放完成")


def _prewarm_all_chips():
    """后台预热所有已构建向量库的芯片引擎

    遍历 data/chips/{chip}/vectors/ 存在的芯片，在后台线程中调用 create_multi_agent_engine
    加载索引到内存缓存，使首次聊天时无需等待。
    """
    try:
        chips = _chip_manager.list_chips()
        # 仅预热 manifest 中标记 vectors.built=True 的芯片
        chips_to_prewarm = []
        for chip in chips:
            try:
                manifest = _chip_manager.load_manifest(chip)
                vectors_info = manifest.get("vectors", {}) if manifest else {}
                if vectors_info.get("built"):
                    chips_to_prewarm.append(chip)
            except Exception:
                # manifest 不存在或读取失败，检查 vectors 目录是否有内容
                vdir = _chip_manager.vectors_dir(chip)
                if vdir.exists() and any(vdir.iterdir()):
                    chips_to_prewarm.append(chip)

        if not chips_to_prewarm:
            sys_log.info("[Prewarm] 无已构建向量库的芯片，跳过预热")
            return

        sys_log.info("[Prewarm] 计划预热 %d 个芯片: %s", len(chips_to_prewarm), chips_to_prewarm)

        def _prewarm_thread():
            for chip in chips_to_prewarm:
                try:
                    with _agent_engine_lock:
                        if chip in _agent_engines:
                            continue  # 已缓存，跳过
                    sys_log.info("[Prewarm] 预热芯片 %s ...", chip)
                    rm_pdf = _chip_manager.get_file_path(chip, "rm_pdf")
                    pdf_paths = [str(rm_pdf)] if rm_pdf.exists() else []
                    json_dir = str(_chip_manager.chip_dir(chip))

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
                    with _agent_engine_lock:
                        _agent_engines[chip] = engine
                        _agent_engine = engine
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
