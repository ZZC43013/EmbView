"""
简易 HTTP 服务器 - 支持静态文件 + PDF 上传解析

支持两种解析模式：
1. 正则解析模式（默认）- 基于文本模式匹配的快速解析
2. LLM Agent模式 - 基于LangChain的多Agent协作解析（v2版本，层次化结构）

新增功能：
- 实时进度查询（SSE-like polling）
- 解析日志查询
- 任务状态管理
- 更详细的错误信息
"""
from http.server import HTTPServer, SimpleHTTPRequestHandler
import json
import os
import sys
import uuid
import threading
import time
from pathlib import Path

ROOT_DIR = Path(__file__).parent
sys.path.insert(0, str(ROOT_DIR / 'backend'))
sys.path.insert(0, str(ROOT_DIR / 'backend' / 'extractors'))
sys.path.insert(0, str(ROOT_DIR / 'backend' / 'llm'))

# 导入统一配置（会加载 .env 文件）
try:
    from config import settings
except ImportError:
    # 确保 backend 目录在路径中
    sys.path.insert(0, str(ROOT_DIR / 'backend'))
    from config import settings

UPLOAD_DIR = settings.upload.dir
CACHE_DIR = settings.cache.root

from extractors.pdf_parser import PDFParser
from extractors.pdf_to_svd_json import PdfToSvdJsonExtractor

regex_extractor = PdfToSvdJsonExtractor()
_llm_agent_team = None

_parse_tasks: dict = {}
_parse_tasks_lock = threading.Lock()


def get_llm_agent_team():
    global _llm_agent_team
    if _llm_agent_team is None:
        from llm.agent_team_v2 import LangChainAgentTeam
        _llm_agent_team = LangChainAgentTeam(
            llm_model=settings.llm.model,
            api_key=settings.llm.api_key,
            base_url=settings.llm.base_url,
            temperature=settings.llm.temperature,
            cache_root=str(CACHE_DIR),
            use_hybrid_mode=True,
        )
    return _llm_agent_team


def create_parse_task():
    task_id = str(uuid.uuid4())[:12]
    with _parse_tasks_lock:
        _parse_tasks[task_id] = {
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
    with _parse_tasks_lock:
        task = _parse_tasks.get(task_id)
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


def get_task(task_id: str):
    with _parse_tasks_lock:
        task = _parse_tasks.get(task_id)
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
    task = _parse_tasks.get(task_id)
    if not task:
        return

    def progress_callback(step, progress, message, level='info'):
        update_task_progress(task_id, step, progress, message, level)

    try:
        task['status'] = 'running'
        task['started_at'] = time.time()
        update_task_progress(task_id, 'start', 0.0, '开始解析...')

        if mode == 'llm':
            from llm.agent_team_v2 import LangChainAgentTeam
            agent_team = get_llm_agent_team()
            
            agent_team.progress_callback = progress_callback
            svd_doc = agent_team.extract(pdf_path)
            
            task['warnings'] = list(agent_team.warnings)
            task['llm_stats'] = agent_team.get_llm_stats()
        else:
            update_task_progress(task_id, 'pdf_parse', 0.1, '正在解析PDF...')
            from extractors.pdf_parser import PDFParser
            parser = PDFParser(pdf_path)
            doc = parser.parse()
            update_task_progress(task_id, 'pdf_parse', 0.3, f'PDF解析完成，{doc.total_pages}页')
            
            update_task_progress(task_id, 'regex_extract', 0.4, '正在提取外设寄存器...')
            svd_doc = regex_extractor.extract_from_pdf_with_progress(pdf_path, progress_callback)

        result = {
            'svd_json': svd_doc.to_dict(),
            'peripheral_count': len(svd_doc.peripherals),
            'register_count': sum(len(p.registers) for p in svd_doc.peripherals),
            'device_name': svd_doc.device.name,
            'mode': mode,
        }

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


class MyHandler(SimpleHTTPRequestHandler):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, directory=str(ROOT_DIR), **kwargs)

    def do_GET(self):
        if self.path.startswith('/api/task/'):
            task_id = self.path.split('/api/task/')[1].split('?')[0]
            self._handle_get_task(task_id)
            return
        elif self.path == '/api/tasks':
            self._handle_list_tasks()
            return
        elif self.path == '/api/config':
            self._handle_get_config()
            return
        elif self.path == '/api/providers':
            self._handle_list_providers()
            return
        elif self.path == '/api/llm_settings':
            self._handle_get_llm_settings()
            return
        super().do_GET()

    def do_POST(self):
        if self.path == '/api/upload_pdf':
            self._handle_upload_pdf()
        elif self.path == '/api/upload_svd':
            self._handle_upload_svd()
        elif self.path == '/api/parse_svd':
            self._handle_parse_svd()
        elif self.path == '/api/parse_svd_async':
            self._handle_parse_svd_async()
        elif self.path == '/api/convert_svd':
            self._handle_convert_svd()
        elif self.path == '/search_pdf':
            self._handle_search_pdf()
        elif self.path == '/get_chapter_content':
            self._handle_get_chapter_content()
        elif self.path == '/api/llm_settings':
            self._handle_set_llm_settings()
            return
        else:
            self.send_error(404)

    def do_OPTIONS(self):
        self.send_response(200)
        self.send_header('Access-Control-Allow-Origin', '*')
        self.send_header('Access-Control-Allow-Methods', 'GET, POST, OPTIONS')
        self.send_header('Access-Control-Allow-Headers', 'Content-Type')
        self.end_headers()

    def _send_json(self, data, status=200):
        body = json.dumps(data, ensure_ascii=False).encode('utf-8')
        self.send_response(status)
        self.send_header('Content-Type', 'application/json; charset=utf-8')
        self.send_header('Access-Control-Allow-Origin', '*')
        self.send_header('Content-Length', len(body))
        self.end_headers()
        self.wfile.write(body)

    def _send_error(self, message, status=400):
        self._send_json({'detail': message}, status=status)

    def _read_body(self):
        content_length = int(self.headers.get('Content-Length', 0))
        return self.rfile.read(content_length)

    def _handle_get_config(self):
        self._send_json({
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
            ],
        })

    def _handle_list_providers(self):
        """返回所有支持的 LLM 提供商列表"""
        try:
            from llm.providers import list_providers
            self._send_json({'providers': list_providers()})
        except Exception as e:
            self._send_error(f'获取提供商列表失败: {e}')

    def _handle_get_llm_settings(self):
        """返回当前生效的 LLM 设置（API Key 脱敏）"""
        key = settings.llm.api_key
        masked = (key[:6] + '****' + key[-4:]) if len(key) > 12 else '****'
        self._send_json({
            'provider': settings.llm.provider,
            'model': settings.llm.model,
            'base_url': settings.llm.base_url,
            'api_key_masked': masked,
            'api_key_set': bool(key),
        })

    def _handle_set_llm_settings(self):
        """运行时切换 LLM 提供商/API Key/Model（保存在 .env）"""
        try:
            payload = json.loads(self._read_body().decode('utf-8'))
        except Exception as e:
            self._send_error(f'JSON 解析失败: {e}')
            return

        provider = payload.get('provider', '').strip() or settings.llm.provider
        api_key = payload.get('api_key', '').strip()
        # 留空表示保持当前 Key 不变（与前端 placeholder 说明一致）
        if not api_key:
            api_key = settings.llm.api_key
        model = payload.get('model', '').strip()
        base_url = payload.get('base_url', '').strip()

        # 自动根据 provider 推断 base_url 和 default_model
        try:
            from llm.providers import resolve_provider
            resolved = resolve_provider(provider, api_key, model, base_url)
        except Exception as e:
            self._send_error(f'解析提供商失败: {e}')
            return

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
            self._save_env_settings({
                'LLM_PROVIDER': resolved['provider'],
                'LLM_API_KEY': resolved['api_key'],
                'LLM_MODEL': resolved['model'],
                'LLM_BASE_URL': resolved['base_url'],
            })
        except Exception as e:
            print(f"  [警告] 持久化 .env 失败: {e}", flush=True)

        # 失效单例 LLM 客户端，强制下次重新初始化
        global _llm_agent_team
        _llm_agent_team = None

        self._send_json({
            'ok': True,
            'provider': settings.llm.provider,
            'model': settings.llm.model,
            'base_url': settings.llm.base_url,
        })

    def _save_env_settings(self, kv: dict):
        """更新 .env 文件中的指定 key，保留其他 key 和注释"""
        env_path = ROOT_DIR / '.env'
        if not env_path.exists():
            with open(env_path, 'w', encoding='utf-8') as f:
                for k, v in kv.items():
                    f.write(f"{k}={v}\n")
            return

        # 读取现有内容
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

    def _handle_upload_pdf(self):
        print("=== _handle_upload_pdf 被调用 ===", flush=True)
        try:
            content_type = self.headers.get('Content-Type', '')
            if 'multipart/form-data' not in content_type:
                self._send_error('需要 multipart/form-data 格式')
                return

            boundary = content_type.split('boundary=')[1].strip()
            content_length = int(self.headers.get('Content-Length', 0))
            body = self.rfile.read(content_length)

            lines = body.split(b'--' + boundary.encode())
            file_content = None
            filename = None

            for part in lines:
                if b'filename=' in part and (b'Content-Type: application/pdf' in part or b'Content-Type: application/octet-stream' in part):
                    header_end = part.find(b'\r\n\r\n')
                    if header_end > 0:
                        filename_match = part[:header_end].decode('utf-8', errors='ignore')
                        import re
                        fn_match = re.search(r'filename="([^"]+)"', filename_match)
                        if fn_match:
                            filename = fn_match.group(1)
                        file_content = part[header_end + 4:]
                        last_boundary = file_content.rfind(b'\r\n--')
                        if last_boundary > 0:
                            file_content = file_content[:last_boundary]

            if not file_content or not filename:
                self._send_error('未找到PDF文件')
                return

            file_id = str(uuid.uuid4())[:8]
            safe_filename = f"{file_id}_{filename}"
            filepath = str(UPLOAD_DIR / safe_filename)

            with open(filepath, 'wb') as f:
                f.write(file_content)

            parser = PDFParser(filepath)
            doc = parser.parse()

            # 更新 PDF 列表文件（供前端 AI 助手加载）
            _update_pdf_list()

            self._send_json({
                'file_id': file_id,
                'filename': filename,
                'filepath': filepath,
                'pdf_title': doc.title,
                'total_pages': doc.total_pages,
                'chapter_count': len(doc.get_flat_chapters()),
                'message': 'PDF上传解析成功'
            })

        except Exception as e:
            import traceback
            traceback.print_exc()
            self._send_error(f'PDF解析失败: {str(e)}', status=500)

    def _handle_upload_svd(self):
        print("=== _handle_upload_svd 被调用 ===", flush=True)
        try:
            content_type = self.headers.get('Content-Type', '')
            if 'multipart/form-data' not in content_type:
                self._send_error('需要 multipart/form-data 格式')
                return

            boundary = content_type.split('boundary=')[1].strip()
            content_length = int(self.headers.get('Content-Length', 0))
            body = self.rfile.read(content_length)

            parts = body.split(b'--' + boundary.encode())
            file_content = None
            filename = None

            for part in parts:
                if b'filename=' in part:
                    header_end = part.find(b'\r\n\r\n')
                    if header_end > 0:
                        header_text = part[:header_end].decode('utf-8', errors='ignore')
                        import re
                        fn_match = re.search(r'filename="([^"]+)"', header_text)
                        if fn_match:
                            filename = fn_match.group(1)
                        file_content = part[header_end + 4:]
                        last_boundary = file_content.rfind(b'\r\n--')
                        if last_boundary > 0:
                            file_content = file_content[:last_boundary]

            if not file_content or not filename:
                self._send_error('未找到文件')
                return

            ext = os.path.splitext(filename)[1].lower()
            if ext not in ('.svd', '.json', '.xml'):
                self._send_error(f'不支持的文件格式: {ext}，请上传 .svd 或 .svd.json 文件')
                return

            file_id = str(uuid.uuid4())[:8]
            safe_filename = f"{file_id}_{filename}"
            filepath = str(UPLOAD_DIR / safe_filename)

            with open(filepath, 'wb') as f:
                f.write(file_content)

            file_size = len(file_content)

            self._send_json({
                'file_id': file_id,
                'filename': filename,
                'filepath': filepath,
                'file_size': file_size,
                'file_type': 'svd' if ext == '.svd' else 'svd_json',
                'message': f'{filename} 上传成功'
            })

        except Exception as e:
            import traceback
            traceback.print_exc()
            self._send_error(f'上传失败: {str(e)}', status=500)

    def _handle_convert_svd(self):
        print("=== _handle_convert_svd 被调用 ===", flush=True)
        try:
            body = self._read_body()
            data = json.loads(body.decode('utf-8'))
            svd_path = data.get('svd_path', '')
            use_llm = data.get('use_llm', False)

            if not svd_path:
                self._send_error('缺少SVD文件路径')
                return

            if not os.path.exists(svd_path):
                self._send_error('SVD文件不存在', status=404)
                return

            print(f"开始转换SVD: {svd_path}, use_llm={use_llm}", flush=True)

            ext = os.path.splitext(svd_path)[1].lower()

            if ext == '.svd' or ext == '.xml':
                from svd_converter import parse_svd_xml
                svd_doc = parse_svd_xml(svd_path)

                # 关联分析（规则 + LLM）
                llm = None
                if use_llm and settings.llm.available:
                    from reliable_llm import ReliableLLM
                    from svd_converter import translate_descriptions
                    llm = ReliableLLM(
                        api_key=settings.llm.api_key,
                        base_url=settings.llm.base_url,
                        model=settings.llm.model,
                    )
                    print("正在翻译描述...", flush=True)
                    count = translate_descriptions(svd_doc, llm)
                    print(f"翻译完成: {count} 条", flush=True)

                print("正在关联分析...", flush=True)
                from svd_relation_agent import SvdRelationAgent
                agent = SvdRelationAgent(llm=llm)
                agent.analyze(svd_doc)
                print(f"关联关系: {len(svd_doc.relations)}, 总线: {len(svd_doc.bus_topology)}", flush=True)
            else:
                from svd_json_schema import SvdJsonDocument
                with open(svd_path, 'r', encoding='utf-8') as f:
                    svd_doc = SvdJsonDocument.from_dict(json.load(f))

            periph_count = len(svd_doc.peripherals)
            reg_count = sum(len(p.registers) for p in svd_doc.peripherals)
            field_count = sum(len(r.fields) for p in svd_doc.peripherals for r in p.registers)
            group_count = len(svd_doc.groups)
            relation_count = len(svd_doc.relations)
            bus_count = len(svd_doc.bus_topology)

            print(f"转换完成: {periph_count} 外设, {reg_count} 寄存器, {field_count} 位域, {relation_count} 关联", flush=True)

            self._send_json({
                'svd_json': svd_doc.to_dict(),
                'device_name': svd_doc.device.name,
                'peripheral_count': periph_count,
                'register_count': reg_count,
                'field_count': field_count,
                'group_count': group_count,
                'relation_count': relation_count,
                'bus_count': bus_count,
                'message': '转换完成',
            })

        except Exception as e:
            import traceback
            traceback.print_exc()
            self._send_error(f'转换失败: {str(e)}', status=500)

    def _handle_parse_svd(self):
        print("=== _handle_parse_svd 被调用 ===", flush=True)
        try:
            body = self._read_body()
            data = json.loads(body.decode('utf-8'))
            pdf_path = data.get('pdf_path', '')
            mode = data.get('mode', 'regex')
            print(f"pdf_path: {pdf_path}, mode: {mode}", flush=True)

            if not pdf_path:
                self._send_error('缺少PDF路径')
                return

            if not os.path.exists(pdf_path):
                self._send_error('PDF文件不存在', status=404)
                return

            print(f"开始解析PDF: {pdf_path}, 模式: {mode}", flush=True)

            if mode == 'llm':
                agent_team = get_llm_agent_team()
                svd_doc = agent_team.extract(pdf_path)
            else:
                svd_doc = regex_extractor.extract_from_pdf(pdf_path)

            print(f"解析完成: {len(svd_doc.peripherals)} 个外设, {sum(len(p.registers) for p in svd_doc.peripherals)} 个寄存器", flush=True)

            result = {
                'svd_json': svd_doc.to_dict(),
                'peripheral_count': len(svd_doc.peripherals),
                'register_count': sum(len(p.registers) for p in svd_doc.peripherals),
                'device_name': svd_doc.device.name,
                'message': '解析完成',
                'mode': mode,
            }
            print(f"返回结果: peripheral_count={result['peripheral_count']}", flush=True)

            self._send_json(result)

        except Exception as e:
            import traceback
            traceback.print_exc()
            self._send_error(f'解析失败: {str(e)}', status=500)

    def _handle_parse_svd_async(self):
        print("=== _handle_parse_svd_async 被调用 ===", flush=True)
        try:
            body = self._read_body()
            data = json.loads(body.decode('utf-8'))
            pdf_path = data.get('pdf_path', '')
            mode = data.get('mode', 'regex')

            if not pdf_path:
                self._send_error('缺少PDF路径')
                return

            if not os.path.exists(pdf_path):
                self._send_error('PDF文件不存在', status=404)
                return

            task_id = create_parse_task()
            
            thread = threading.Thread(
                target=run_parse_task,
                args=(task_id, pdf_path, mode),
                daemon=True,
            )
            thread.start()

            self._send_json({
                'task_id': task_id,
                'status': 'pending',
                'message': '任务已创建，正在排队...',
            })

        except Exception as e:
            import traceback
            traceback.print_exc()
            self._send_error(f'创建任务失败: {str(e)}', status=500)

    def _handle_get_task(self, task_id: str):
        task = get_task(task_id)
        if not task:
            self._send_error('任务不存在', status=404)
            return
        self._send_json(task)

    def _handle_list_tasks(self):
        with _parse_tasks_lock:
            task_list = []
            for tid, task in _parse_tasks.items():
                task_list.append({
                    'task_id': task['task_id'],
                    'status': task['status'],
                    'progress': task['progress'],
                    'step': task['step'],
                    'message': task['message'],
                    'created_at': task['created_at'],
                })
            task_list.sort(key=lambda x: x['created_at'], reverse=True)
        self._send_json({'tasks': task_list[:20]})

    def _handle_search_pdf(self):
        """搜索 PDF 章节标题（模糊匹配）"""
        try:
            data = json.loads(self._read_body().decode('utf-8'))
            pdf_path = data.get('pdf_path', '')
            query = data.get('query', '').strip()

            if not pdf_path or not query:
                self._send_error('缺少 pdf_path 或 query')
                return
            if not os.path.exists(pdf_path):
                self._send_error('PDF文件不存在', status=404)
                return

            parser = PDFParser(pdf_path)
            doc = parser.parse()

            results = []
            for ch in doc.get_flat_chapters():
                if query.lower() in ch.title.lower():
                    parent_title = ch.parent.title if ch.parent else ''
                    results.append({
                        'title': ch.title,
                        'level': ch.level,
                        'page_start': ch.page_start + 1,  # 转为 1-based
                        'page_end': (ch.page_end or ch.page_start) + 1,
                        'parent_title': parent_title,
                    })

            self._send_json({'results': results})
        except Exception as e:
            import traceback
            traceback.print_exc()
            self._send_error(f'搜索失败: {str(e)}', status=500)

    def _handle_get_chapter_content(self):
        """获取指定页码范围的文本块和表格内容"""
        try:
            data = json.loads(self._read_body().decode('utf-8'))
            pdf_path = data.get('pdf_path', '')
            page_start = data.get('page_start', 0)
            page_end = data.get('page_end', 0)

            if not pdf_path:
                self._send_error('缺少 pdf_path')
                return
            if not os.path.exists(pdf_path):
                self._send_error('PDF文件不存在', status=404)
                return

            # 前端传入的是 1-based 页码，转为 0-based
            p_start = max(0, page_start - 1)
            p_end = max(0, page_end - 1)

            parser = PDFParser(pdf_path)
            doc = parser.parse()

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

            self._send_json({
                'text_blocks': text_blocks,
                'tables': tables,
            })
        except Exception as e:
            import traceback
            traceback.print_exc()
            self._send_error(f'获取内容失败: {str(e)}', status=500)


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
        list_path = ROOT_DIR / 'backend' / 'pdf_list.json'
        with open(list_path, 'w', encoding='utf-8') as fp:
            json.dump({'files': pdf_files}, fp, ensure_ascii=False, indent=2)
        print(f"已更新 PDF 列表: {len(pdf_files)} 个文件", flush=True)
    except Exception as e:
        print(f"[警告] 更新 pdf_list.json 失败: {e}", flush=True)


def main():
    host = settings.server.host
    port = settings.server.port
    # 启动时同步已上传的 PDF 列表
    _update_pdf_list()
    server = HTTPServer((host, port), MyHandler)
    print(f"服务器运行在 http://localhost:{port}")
    print(f"静态文件根目录: {ROOT_DIR}")
    print(f"上传目录: {UPLOAD_DIR}")
    print(f"缓存目录: {CACHE_DIR}")
    print(f"LLM 可用: {'是' if settings.llm.available else '否'} ({settings.llm.provider})")
    print(f"支持接口:")
    print(f"  POST /api/upload_pdf  - 上传PDF")
    print(f"  POST /api/parse_svd   - 同步解析")
    print(f"  POST /api/parse_svd_async - 异步解析（推荐）")
    print(f"  GET  /api/task/<id>   - 查询任务状态")
    print(f"  GET  /api/config      - 获取配置信息")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\n服务器已停止")
        server.server_close()


if __name__ == '__main__':
    main()
