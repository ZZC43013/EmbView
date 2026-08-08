"""
EmbView 桌面应用入口

功能：
1. 启动后端 HTTP 服务器
2. 自动打开浏览器到前端页面
3. 读取 .env 配置（无则用 .env.example）
4. 支持单端口双模式（可同时使用快速模式和 AI 模式）
"""
from __future__ import annotations

import os
import sys
import time
import socket
import threading
import webbrowser
from pathlib import Path

# 让 PyInstaller 单目录模式能找到 backend 子目录
def _setup_paths():
    """初始化 Python 路径（兼容源码运行 + 打包后运行）"""
    if getattr(sys, 'frozen', False):
        # PyInstaller 打包后
        app_dir = Path(sys.executable).parent
        os.chdir(app_dir)
        sys.path.insert(0, str(app_dir))
        sys.path.insert(0, str(app_dir / 'backend'))
        sys.path.insert(0, str(app_dir / 'backend' / 'extractors'))
        sys.path.insert(0, str(app_dir / 'backend' / 'llm'))
    else:
        # 源码运行
        app_dir = Path(__file__).parent.resolve()
        os.chdir(app_dir)
        sys.path.insert(0, str(app_dir))
        sys.path.insert(0, str(app_dir / 'backend'))
        sys.path.insert(0, str(app_dir / 'backend' / 'extractors'))
        sys.path.insert(0, str(app_dir / 'backend' / 'llm'))


_setup_paths()


def _ensure_env_file():
    """如果 .env 不存在，复制 .env.example"""
    env_file = Path('.env')
    example_file = Path('.env.example')
    if not env_file.exists() and example_file.exists():
        env_file.write_text(example_file.read_text(encoding='utf-8'), encoding='utf-8')
        print(f"[初始化] 已从 .env.example 复制生成 .env，请编辑后填入 API Key")


def _find_free_port(preferred=8000):
    """寻找可用端口"""
    def is_port_free(port):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            try:
                s.bind(('0.0.0.0', port))
                return True
            except OSError:
                return False

    if is_port_free(preferred):
        return preferred
    # 寻找下一个空闲端口
    for port in range(preferred + 1, preferred + 20):
        if is_port_free(port):
            return port
    raise RuntimeError(f"未找到 {preferred} 起的可用端口")


def _wait_for_server(host, port, timeout=10):
    """等待服务器就绪"""
    start = time.time()
    while time.time() - start < timeout:
        try:
            with socket.create_connection((host if host != '0.0.0.0' else '127.0.0.1', port), timeout=1):
                return True
        except OSError:
            time.sleep(0.2)
    return False


def main():
    _ensure_env_file()

    # 先加载统一配置，使 .env 中的 SERVER_* 在桌面入口同样生效。
    from backend.config import settings as app_settings
    port = _find_free_port(preferred=int(os.environ.get('EMBVIEW_PORT', app_settings.server.port)))
    # 桌面模式默认仅监听回环地址，避免把配置与芯片资料暴露到局域网。
    host = os.environ.get('EMBVIEW_HOST', app_settings.server.host)

    print("=" * 60)
    print("  EmbView · 嵌入式芯片寄存器可视化工具")
    print("=" * 60)
    print(f"  📍 端口: {port}")
    print(f"  📂 工作目录: {Path.cwd()}")
    print()

    # 启动 FastAPI 后端服务器
    import uvicorn
    from backend.fastapi_app import app

    url = f"http://localhost:{port}/frontend/index.html"
    print(f"  ✅ FastAPI 服务器准备启动")
    print(f"  🌐 访问地址: {url}")
    print(f"  📋 API 文档: http://localhost:{port}/api/config")
    print(f"  💬 AI对话: http://localhost:{port}/frontend/index.html (切换到「AI对话」tab)")
    print()
    print("  按 Ctrl+C 停止服务")
    print("=" * 60)

    # 自动打开浏览器（延迟 1.5s 让服务器完全启动）
    def open_browser():
        time.sleep(1.5)
        try:
            webbrowser.open_new_tab(url)
        except Exception as e:
            print(f"  [警告] 自动打开浏览器失败: {e}")

    threading.Thread(target=open_browser, daemon=True).start()

    try:
        uvicorn.run(app, host=host, port=port, log_level="info")
    except KeyboardInterrupt:
        print("\n  👋 正在关闭服务器...")
        print("  ✅ 已退出")


if __name__ == '__main__':
    main()
