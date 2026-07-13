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
UPLOAD_DIR = ROOT_DIR / 'backend' / 'uploads'
CACHE_DIR = ROOT_DIR / 'backend' / 'cache'
UPLOAD_DIR.mkdir(parents=True, exist_ok=True)
CACHE_DIR.mkdir(parents=True, exist_ok=True)

sys.path.insert(0, str(ROOT_DIR / 'backend'))
sys.path.insert(0, str(ROOT_DIR / 'backend' / 'extractors'))
sys.path.insert(0, str(ROOT_DIR / 'backend' / 'llm'))

from extractors.pdf_parser import PDFParser
from extractors.pdf_to_svd_json import PdfToSvdJsonExtractor

regex_extractor = PdfToSvdJsonExtractor()
_llm_agent_team = None

_parse_tasks: dict = {}
_parse_tasks_lock = threading.Lock()


def get_llm_agent_team():
    global _llm_agent_team
    if _llm_agent_team is None:
        import os
        api_key = os.environ.get('DEEPSEEK_API_KEY', '')
        base_url = os.environ.get('DEEPSEEK_BASE_URL', 'https://api.deepseek.com/v1')
        os.environ['OPENAI_API_KEY'] = api_key
        os.environ['OPENAI_API_BASE'] = base_url
        
        from llm.agent_team_v2 import LangChainAgentTeam
        _llm_agent_team = LangChainAgentTeam(
            llm_model='deepseek-chat',
            api_key=api_key,
            base_url=base_url,
            temperature=0.1,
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
        super().do_GET()

    def do_POST(self):
        if self.path == '/api/upload_pdf':
            self._handle_upload_pdf()
        elif self.path == '/api/parse_svd':
            self._handle_parse_svd()
        elif self.path == '/api/parse_svd_async':
            self._handle_parse_svd_async()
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
        import os
        api_key_set = bool(os.environ.get('DEEPSEEK_API_KEY', ''))
        self._send_json({
            'llm_available': api_key_set,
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


def main():
    port = 8000
    server = HTTPServer(('0.0.0.0', port), MyHandler)
    print(f"服务器运行在 http://localhost:{port}")
    print(f"静态文件根目录: {ROOT_DIR}")
    print(f"上传目录: {UPLOAD_DIR}")
    print(f"缓存目录: {CACHE_DIR}")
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
