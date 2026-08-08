"""
API 层全局共享状态（阶段 A：从 fastapi_app.py 抽离）

集中管理路径、配置、芯片管理器、编排器、异步任务池、Agent 引擎缓存，
供 fastapi_app.py 与 backend/api/ 各路由模块共同引用，避免循环导入。
"""
import json
import os
import sys
import time
import threading
import uuid
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import List, Dict, Any, Optional

# ───────────────────────── 路径与配置 ─────────────────────────

# state.py 位于 backend/api/ 下，backend/ 为上一级，项目根为上上级
BACKEND_DIR = Path(__file__).parent.parent.resolve()
ROOT_DIR = BACKEND_DIR.parent
FRONTEND_DIR = ROOT_DIR / "frontend"

# 确保 backend 子目录可导入
for _p in (str(BACKEND_DIR), str(BACKEND_DIR / 'extractors'), str(BACKEND_DIR / 'llm')):
    if _p not in sys.path:
        sys.path.insert(0, _p)

# 导入统一配置（会加载 .env 文件，注入 os.environ）
from config import settings  # noqa: E402

UPLOAD_DIR = settings.upload.dir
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
from chip_file_manager import ChipFileManager, _sanitize_chip_name  # noqa: E402
chip_manager = ChipFileManager(CHIPS_DIR)

# 初始化日志系统（最早调用，确保后续模块可用 get_logger）
from logger import setup_logging, get_logger, get_log_files, read_log_tail  # noqa: E402
setup_logging()
sys_log = get_logger("system", "api")
sys_log.info("=" * 60)
sys_log.info("EmbView FastAPI 应用初始化")
sys_log.info("日志目录: %s", settings.log.dir)

# 导入提取器与编排层（懒加载 LLM/Agent）
from extractors.pdf_parser import PDFParser  # noqa: E402
from orchestrator import ExtractionOrchestrator  # noqa: E402

# 独立编排层：HTTP 层不再直接持有提取器，所有提取流程经此入口
orchestrator = ExtractionOrchestrator(cache_root=str(CACHE_DIR), settings=settings)


# ───────────────────────── 全局变量 ─────────────────────────

# Agent 引擎全局实例（由 /api/agent/build 构建，供 /api/chat 使用）
# V6: 按芯片缓存引擎实例 {chip_name: engine}
agent_engines: Dict[str, Any] = {}
agent_engine_lock = threading.Lock()

# 兼容旧代码：_agent_engine 指向最近使用的引擎
agent_engine = None

# 异步解析任务存储
tasks: dict = {}
tasks_lock = threading.Lock()
task_executor = ThreadPoolExecutor(
    max_workers=settings.server.task_max_workers,
    thread_name_prefix="embview-task",
)


# ───────────────────────── 异步任务管理 ─────────────────────────

def _prune_tasks_locked(now: Optional[float] = None) -> None:
    """清理过期的已结束任务；调用方必须持有 tasks_lock。"""
    current = now or time.time()
    ttl = settings.server.task_ttl_seconds
    expired = [
        task_id
        for task_id, task in tasks.items()
        if task.get('status') in ('completed', 'failed', 'cancelled')
        and current - (task.get('finished_at') or task.get('created_at') or current) > ttl
    ]
    for task_id in expired:
        tasks.pop(task_id, None)


def create_parse_task() -> str:
    """创建一个解析任务，返回 task_id"""
    task_id = str(uuid.uuid4())[:12]
    with tasks_lock:
        _prune_tasks_locked()
        tasks[task_id] = {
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
    with tasks_lock:
        task = tasks.get(task_id)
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


def _set_task_fields(task_id: str, **fields: Any) -> None:
    """原子更新任务字段，避免状态查询读到半更新对象。"""
    with tasks_lock:
        task = tasks.get(task_id)
        if task:
            task.update(fields)


def get_task(task_id: str) -> Optional[dict]:
    """查询任务详情"""
    with tasks_lock:
        _prune_tasks_locked()
        task = tasks.get(task_id)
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


def _extract_pdf_sync(pdf_path: str, mode: str, chip_name: str = "") -> dict:
    """同步执行 PDF 提取并持久化，返回任务结果字典（供后台任务与同步兼容端点复用）"""
    task_orchestrator = ExtractionOrchestrator(cache_root=str(CACHE_DIR), settings=settings)
    svd_doc = task_orchestrator.extract_pdf(pdf_path, mode=mode)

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
        raw_name = chip_name or svd_doc.device.name or Path(pdf_path).stem
        safe_name = _sanitize_chip_name(raw_name)
        doc_dict = svd_doc.to_dict()
        chip_manager.save_json(safe_name, "registers_pdf_json", doc_dict)
        chip_manager.save_json(safe_name, "registers_json", doc_dict)
        result['saved_path'] = f"{safe_name}/registers_pdf.json"
        result['source'] = svd_doc.source or 'pdf'
        result['warnings'] = list(task_orchestrator.last_warnings)
        result['llm_stats'] = task_orchestrator.last_llm_stats
    except Exception as e:
        result['saved_path'] = None
        result['warnings'] = list(task_orchestrator.last_warnings)
        result['llm_stats'] = task_orchestrator.last_llm_stats

    return result


def run_parse_task(task_id: str, pdf_path: str, mode: str, chip_name: str = ""):
    """后台线程执行 PDF 解析任务"""
    task = tasks.get(task_id)
    if not task:
        return

    def progress_callback(step, progress, message, level='info'):
        update_task_progress(task_id, step, progress, message, level)

    try:
        # 每个后台任务使用独立编排器，避免 Agent 回调、告警和统计在并发任务间串扰。
        _set_task_fields(task_id, status='running', started_at=time.time())
        update_task_progress(task_id, 'start', 0.0, '开始解析...')

        result = _extract_pdf_sync(pdf_path, mode, chip_name)

        if result.get('saved_path'):
            update_task_progress(task_id, 'save', 1.0, f"已保存到 {result['saved_path']}")
        else:
            update_task_progress(task_id, 'save', 1.0, '保存失败（结果仍可用）', 'warning')

        _set_task_fields(task_id, result=result, status='completed', finished_at=time.time())
        update_task_progress(task_id, 'done', 1.0, '解析完成')

    except Exception as e:
        import traceback
        error_detail = traceback.format_exc()
        _set_task_fields(
            task_id,
            error={'message': str(e), 'detail': error_detail},
            status='failed',
            finished_at=time.time(),
        )
        update_task_progress(task_id, 'error', 1.0, f'解析失败: {str(e)}', 'error')


def _extract_datasheet_sync(pdf_path: str, chip_name: str = "") -> dict:
    """同步执行数据手册（DS）提取并持久化，返回任务结果字典（供后台任务与同步兼容端点复用）"""
    task_orchestrator = ExtractionOrchestrator(cache_root=str(CACHE_DIR), settings=settings)
    ds_result = task_orchestrator.extract_datasheet(pdf_path)

    device_name = ds_result.get('device', {}).get('name', '') or chip_name or Path(pdf_path).stem
    safe_name = _sanitize_chip_name(chip_name or device_name)

    pins_data = ds_result.get('pins', {})
    electrical_data = ds_result.get('electrical', {})
    mechanical_data = ds_result.get('mechanical', {})

    # V6.2: 保存到 data/chips/{chip}/pins.json 和 electrical.json
    chip_manager.save_json(safe_name, "pins_json", pins_data)
    chip_manager.save_json(safe_name, "electrical_json", electrical_data)

    package_count = len(pins_data.get('packages', []))
    pin_count = sum(len(p.get('pins', [])) for p in pins_data.get('packages', []))
    electrical_param_count = sum(len(v) for v in electrical_data.get('categories', {}).values())

    return {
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
        'warnings': list(task_orchestrator.last_warnings),
        'llm_stats': task_orchestrator.last_llm_stats,
    }


def run_datasheet_task(task_id: str, pdf_path: str, chip_name: str = ""):
    """后台线程执行数据手册（DS）提取任务

    提取结果保存到 data/chips/{chip}/pins.json 和 electrical.json
    """
    task = tasks.get(task_id)
    if not task:
        return

    def progress_callback(step, progress, message, level='info'):
        update_task_progress(task_id, step, progress, message, level)

    try:
        _set_task_fields(task_id, status='running', started_at=time.time())
        update_task_progress(task_id, 'start', 0.0, '开始解析数据手册...')

        result = _extract_datasheet_sync(pdf_path, chip_name)

        _set_task_fields(task_id, result=result, status='completed', finished_at=time.time())
        update_task_progress(task_id, 'done', 1.0,
                             f"DS 提取完成：{result['package_count']}封装, {result['pin_count']}引脚, {result['electrical_param_count']}电气参数")

    except Exception as e:
        import traceback
        error_detail = traceback.format_exc()
        _set_task_fields(
            task_id,
            error={'message': str(e), 'detail': error_detail},
            status='failed',
            finished_at=time.time(),
        )
        update_task_progress(task_id, 'error', 1.0, f'DS 解析失败: {str(e)}', 'error')


# ───────────────────────── 配置持久化 / 工具 ─────────────────────────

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


def _llm_config_available(config: dict) -> bool:
    """按 provider 判断问答服务是否就绪，免密 Ollama 不应被 Key 校验拦截。"""
    provider = str(config.get('provider', '')).lower()
    if provider == 'ollama':
        return bool(config.get('base_url') and config.get('model'))
    return bool(config.get('api_key') and config.get('model'))


def _resolve_managed_path(raw_path: str, roots: List[Path], suffixes: tuple) -> Path:
    """解析并校验客户端传入的路径，只允许访问应用管理目录中的指定文件类型。"""
    from fastapi import HTTPException
    try:
        candidate = Path(raw_path).expanduser().resolve(strict=True)
    except (OSError, RuntimeError, ValueError):
        raise HTTPException(status_code=404, detail='文件不存在')

    if not candidate.is_file() or candidate.suffix.lower() not in suffixes:
        raise HTTPException(status_code=400, detail='文件类型不受支持')

    for root in roots:
        try:
            candidate.relative_to(root.resolve())
            return candidate
        except ValueError:
            continue
    raise HTTPException(status_code=400, detail='文件路径不在应用管理目录中')


async def _read_upload_limited(file, kind: str) -> bytes:
    """以固定块读取上传内容，执行大小上限和基础文件签名检查。"""
    from fastapi import HTTPException
    max_bytes = settings.upload.max_size_mb * 1024 * 1024
    chunks: List[bytes] = []
    total = 0
    while True:
        chunk = await file.read(1024 * 1024)
        if not chunk:
            break
        total += len(chunk)
        if total > max_bytes:
            raise HTTPException(
                status_code=413,
                detail=f'文件超过 {settings.upload.max_size_mb} MB 上限',
            )
        chunks.append(chunk)

    content = b''.join(chunks)
    if not content:
        raise HTTPException(status_code=400, detail='上传文件为空')
    if kind == 'pdf' and b'%PDF-' not in content[:1024]:
        raise HTTPException(status_code=400, detail='文件内容不是有效的 PDF')
    if kind == 'xml':
        prefix = content[:4096].lstrip().lower()
        if not (prefix.startswith(b'<?xml') or b'<device' in prefix):
            raise HTTPException(status_code=400, detail='文件内容不是有效的 SVD XML')
    return content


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
            return chip

    # 兜底：取文件名第一段（下划线分隔的第一个 token）
    first_token = name.split('_')[0].split('-')[0]
    if first_token and first_token.lower() not in ('cd', 'en', 'dm', 'an'):
        return first_token

    return 'unknown_chip'


def _embedding_signature(cfg) -> str:
    """生成嵌入配置签名，用于检测是否需要重建向量库

    只要 mode + 模型名 + provider 变化，就认为需要重建。
    """
    if cfg.is_local:
        return f"local:{cfg.local_model}"
    else:
        return f"api:{cfg.provider}:{cfg.model}"


def _mask_key(key: str) -> str:
    """API Key 脱敏：仅保留前 6 后 4，其余以 **** 代替。"""
    if not key:
        return ''
    return (key[:6] + '****' + key[-4:]) if len(key) > 12 else '****'
