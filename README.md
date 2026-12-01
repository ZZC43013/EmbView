<div align="center">

# EmbView

### 嵌入式芯片寄存器可视化与 AI 问答工具

从芯片参考手册、数据手册和 CMSIS-SVD 中提取结构化知识，提供寄存器可视化、芯片级知识库与可追溯 AI 问答。

</div>

## 项目简介

EmbView 面向嵌入式开发者，将分散在 PDF 和 SVD 文件中的设备、外设、寄存器、位域、引脚、中断、DMA、时钟和电气参数统一为接近 CMSIS-SVD 的 JSON 数据模型。

项目同时提供：

- PDF 规则提取与 LLM Agent 智能提取；
- SVD XML 直接解析、描述翻译和关系补全；
- 按芯片管理原始文件、结构化结果、向量库和知识图谱；
- PDF 语义、JSON 结构、关键词和 GraphRAG 混合检索；
- 多 Agent 答案合成、来源引用、断言验证和置信度；
- 寄存器、位域、地址空间、PDF 和 AI 对话的单页可视化；
- 源码启动与 PyInstaller Windows 桌面打包。

完整实现说明见 [技术路线](docs/技术路线.md)，功能规划见 [产品规划](docs/产品规划.md)。

## 技术路线概览

```mermaid
flowchart LR
    A["PDF / SVD"] --> B["规则解析或 LLM Agent"]
    B --> C["SvdJsonDocument 统一模型"]
    C --> D["data/chips/{chip} 芯片数据仓"]
    D --> E["ChromaDB + 关键词 + GraphRAG"]
    E --> F["多 Agent 合成与验证"]
    F --> G["SSE 流式问答与可视化"]
```

核心原则是“确定性解析打底，LLM 按需增强”：没有 LLM 时仍可进行基础 PDF/SVD 处理；配置模型后可增强章节理解、翻译、关系分析、复杂结构提取和知识问答。

## 技术栈

| 领域 | 当前实现 |
|---|---|
| 前端 | 原生 HTML/CSS/JavaScript、ECharts、pdf.js、marked |
| Web 服务 | Python、FastAPI、Uvicorn、Pydantic |
| PDF 解析 | PyMuPDF，部分提取流程兼容 pdfplumber |
| LLM | LangChain/OpenAI 兼容接口，多 Provider 配置 |
| 向量检索 | 本地 ChromaDB 持久化、OpenAI 兼容 Embedding API |
| 图检索 | 本地 JSON 知识图谱、中英术语对齐、实体邻接检索 |
| 翻译 | 复用 LLM API |
| 桌面分发 | PyInstaller |

## 目录结构

```text
EmbView/
├── embview_app.py                 # 统一启动入口
├── build.py
├── EmbView.spec                   # PyInstaller 配置
├── frontend/
│   ├── index.html                 # 页面结构
│   ├── styles.css                 # 界面样式
│   ├── app.js                     # 应用交互
│   ├── register-values.js         # 寄存器计算
│   └── vendor/                    # 本地前端依赖
├── backend/
│   ├── fastapi_app.py             # API、静态服务、异步任务、SSE
│   ├── orchestrator.py            # PDF/SVD/数据手册提取编排
│   ├── chip_file_manager.py       # 芯片级文件与 manifest 管理
│   ├── config.py                  # .env 与 Provider 配置
│   ├── svd_converter.py           # SVD XML 转统一 JSON
│   ├── extractors/                # PDF 解析、规则提取、数据模型
│   ├── llm/                       # 提取 Agent、翻译、可靠调用封装
│   └── rag/                       # 切块、ChromaDB、GraphRAG、多 Agent
├── data/
│   ├── chips/{chip_name}/         # 芯片原始文件、JSON、向量与图谱
│   ├── datasheets/
│   └── samples/
└── docs/
    ├── 技术路线.md
    └── 产品规划.md
```

## 快速开始

### 环境要求

- Python 3.10+，推荐 Python 3.11；
- 基础解析不要求 GPU；
- Embedding、翻译和 AI 问答通过在线 API 完成，不需要安装本地模型；
- LLM 智能提取和 AI 问答需要配置可用的模型服务。

### 安装

```powershell
python -m venv venv
.\venv\Scripts\Activate.ps1
pip install -r backend\requirements.txt
```

`backend/requirements.txt` 包含服务、LLM 和 RAG 依赖。模型推理全部通过 API 完成，
本地不需要安装 Torch、Transformers 或 Sentence Transformers。

### 配置

```powershell
Copy-Item .env.example .env
```

编辑 `.env`，至少为需要使用的能力配置 Provider、模型和 API Key。不要提交包含真实密钥的 `.env`。

常用配置：

| 配置 | 用途 | 默认值 |
|---|---|---|
| `LLM_PROVIDER` | LLM Provider | `deepseek` |
| `LLM_MODEL` | 对话/提取模型 | Provider 默认模型 |
| `LLM_API_KEY` | LLM 密钥 | 空 |
| `EMBEDDING_PROVIDER` | Embedding API Provider | `openai` |
| `EMBEDDING_MODEL` | 在线嵌入模型 | `text-embedding-3-small` |
| `TRANSLATION_MODE` | 固定为 `llm`，复用 LLM API | `llm` |
| `CHIPS_DIR` | 芯片数据根目录 | `data/chips` |
| `SERVER_PORT` | 直接运行后端时的端口 | `8000` |
| `SERVER_HOST` | 服务监听地址 | `127.0.0.1` |
| `CORS_ORIGINS` | 分离前端的可信 Origin，逗号分隔 | 空 |
| `TASK_MAX_WORKERS` | 后台解析任务最大并发数 | `2` |

全部选项以 [.env.example](.env.example) 和 [backend/config.py](backend/config.py) 为准，也可在前端设置面板中调整模型、Embedding 和翻译配置。

### 运行

推荐使用统一入口：

```powershell
python embview_app.py
```

入口会在缺少 `.env` 时复制配置模板、选择可用端口、启动 FastAPI 并打开浏览器。

也可以直接运行后端：

```powershell
python -m uvicorn backend.fastapi_app:app --host 127.0.0.1 --port 8000
```

访问 `http://localhost:8000/frontend/index.html`。

## 使用流程

1. 在芯片管理界面上传参考手册 PDF、数据手册 PDF 或 SVD 文件。
2. 对参考手册选择规则模式或 LLM 模式，生成寄存器结构数据。
3. 如有数据手册，提取封装引脚和电气参数。
4. 构建当前芯片知识库，生成 PDF/JSON 向量索引和知识图谱。
5. 在寄存器视图查看外设、寄存器、位域和地址空间。
6. 在 AI 对话中提问，查看流式回答、PDF 页码来源和置信度。

## 芯片数据格式

每颗芯片的数据集中在独立目录：

```text
data/chips/{chip_name}/
├── manifest.json
├── rm.pdf
├── ds.pdf
├── registers.json
├── registers_svd.json
├── registers_pdf.json
├── pins.json
├── electrical.json
├── graph.json
├── term_align.json
└── vectors/
    └── chroma.sqlite3
```

结构化数据以 `SvdJsonDocument` 为核心，定义位于 `backend/extractors/svd_json_schema.py`。

## 主要 API

| 方法 | 路径 | 作用 |
|---|---|---|
| `GET` | `/api/chips` | 列出芯片及文件完整度 |
| `POST` | `/api/upload_pdf` | 上传参考手册 |
| `POST` | `/api/upload_datasheet` | 上传数据手册 |
| `POST` | `/api/upload_svd` | 上传 SVD |
| `POST` | `/api/parse_svd_async` | 异步解析参考手册 |
| `POST` | `/api/parse_datasheet_async` | 异步解析数据手册 |
| `POST` | `/api/convert_svd` | 将 SVD 转为统一 JSON |
| `GET` | `/api/task/{task_id}` | 查询异步任务状态 |
| `POST` | `/api/agent/build` | 构建芯片知识库 |
| `POST` | `/api/chat` | SSE 流式 AI 问答 |
| `GET/POST` | `/api/llm_settings` | 读取或更新 LLM 配置 |
| `GET/POST` | `/api/embedding_settings` | 读取或更新嵌入配置 |
| `GET/POST` | `/api/translation_settings` | 读取或更新翻译配置 |
| `GET` | `/api/logs` | 查看日志分类 |

## 打包

```powershell
python build.py
```

或直接使用：

```powershell
pyinstaller EmbView.spec --clean
```

默认生成 `dist/EmbView/EmbView.exe`。桌面版仍以本地 FastAPI 服务加浏览器界面的方式运行。

## 当前注意事项

- ECharts、marked 和 pdf.js 均随应用提供，本地查看界面无需访问 CDN。
- Embedding、翻译、Rerank 和 LLM 均依赖可访问的在线 API；本地只保存文件、缓存、知识图谱和 ChromaDB 向量库。
- 异步任务使用有限线程池，但状态仍保存在当前 Python 进程内，适合本机单实例运行。
- `frontend/index.html` 是较大的单文件应用，继续扩展前建议按功能模块拆分。


## 开发验证

```powershell
python -m pip install pytest
python -m pytest tests -q
node --check frontend/app.js
node --test tests/register-values.test.cjs
```

寄存器数值模拟支持 1～32 位，可输入十六进制或十进制整值，查看位域解码与复位差异；模拟不连接硬件。
明确的单外设基地址、单寄存器复位值/位宽/访问权限查询，在知识库有唯一结构化记录时直接返回来源数据，跳过语言模型。解释、配置建议与多义查询使用原检索流程。
问答中的“证据支持度”为启发式评分，不代表答案正确概率。来源卡片可展开查看检索原文。


## 交互展示页

启动项目后访问 `http://localhost:8000/showcase`（或点击工作台右上角“项目展示”）。
展示页提供 USART6 / CR1 的 32 位交互解码、数值输入与复位操作，以及导入、浏览、分析、问答核对四步说明。
示例定义来自内置 STM32F407 SVD；展示页无需模型 API，不执行硬件写入，流程中的问答内容为固定示意。
