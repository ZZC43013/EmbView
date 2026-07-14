# -*- mode: python ; coding: utf-8 -*-
"""
EmbView PyInstaller 打包配置

使用：
    pyinstaller EmbView.spec --clean

生成单文件夹模式：
    dist/EmbView/EmbView.exe（Windows）
    直接双击运行，自动启动浏览器打开前端
"""

import sys
from pathlib import Path

block_cipher = None

# 项目根目录
ROOT = Path('.').resolve()

# 收集数据文件（前端等）
datas = [
    ('frontend', 'frontend'),
    ('.env.example', '.'),
    ('docs', 'docs'),
    ('README.md', '.'),
    ('LICENSE', '.'),
]

# 隐藏导入（PyInstaller 可能漏掉的）
hiddenimports = [
    'pydantic',
    'pydantic_core',
    'fitz',  # PyMuPDF
    'httpx',
    'httpx._transports',
    'openai',
    'langchain',
    'langchain_core',
    'langchain_deepseek',
    'langchain_openai',
    'langchain_text_splitters',
    'langgraph',
    'tenacity',
    'multiprocessing',
    'config',
    'extractors.pdf_parser',
    'extractors.pdf_to_svd_json',
    'extractors.svd_parser',
    'extractors.svd_json_schema',
    'llm.client',
    'llm.reliable_llm',
    'llm.providers',
    'llm.agent_team_v2',
    'svd_converter',
    'svd_relation_agent',
]

# 排除大模块以减小体积
excludes = [
    'tkinter',
    'matplotlib',
    'numpy.tests',
    'PIL.tests',
    'pytest',
    'IPython',
    'jupyter',
    'notebook',
    'pandas.tests',
    'scipy',
    'sympy',
]

a = Analysis(
    ['embview_app.py'],
    pathex=[str(ROOT / 'backend')],
    binaries=[],
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=excludes,
    win_no_prefer_redirects=False,
    win_private_assemblies=False,
    cipher=block_cipher,
    noarchive=False,
)

pyz = PYZ(a.pure, a.zipped_data, cipher=block_cipher)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name='EmbView',
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=True,
    console=True,  # 控制台模式（方便查看启动日志）
    disable_windowed_traceback=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
)

coll = COLLECT(
    exe,
    a.binaries,
    a.zipfiles,
    a.datas,
    strip=False,
    upx=True,
    upx_exclude=[],
    name='EmbView',
)
