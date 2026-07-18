<div align="center">

# EmbView

### 嵌入式芯片寄存器可视化与 AI 问答工具

从 PDF 数据手册 / SVD XML 自动提取寄存器信息 · 多 Agent RAG 智能问答 · 本地离线翻译 · 交互式可视化

[功能特性](#-功能特性) ·
[架构设计](#-架构设计) ·
[快速开始](#-快速开始) ·
[配置说明](#-配置说明)

</div>

---

## 简介

EmbView 是一款面向嵌入式开发者的工具，能够 **从芯片参考手册 PDF 或 SVD XML 中自动提取外设、寄存器、位域信息**，生成贴近 ARM CMSIS-SVD 标准的 JSON 数据格式，并提供交互式前端可视化与基于 RAG 的 AI 智能问答。

### 核心能力

| 能力 | 说明 |
|------|------|
| **双引擎提取** | PDF 参考手册（正则 + LLM Agent）/ SVD XML（正则 + LLM 翻译） |
| **AI 智能问答** | 多 Agent RAG 架构，基于 ChromaDB 向量检索 + LLM 合成，支持 PDF/JSON 双源交叉验证 |
| **本地离线翻译** | Helsinki-NLP/opus-mt 模型，零 API 成本中英双向翻译 |
| **芯片统一管理** | V6 按芯片分库（data/chips/{chip}/），PDF/JSON/向量库集中管理 |
| **可视化浏览** | 外设分组配色、地址空间映射、寄存器位域详情、双排序模式 |

---

## 功能特性

### PDF / SVD 提取

- **层次化 PDF 解析** — 将 PDF 解析为章节树，按需加载，大幅节省 Token
- **持久化缓存** — 基于 PDF 内容 Hash 缓存，二次加载 < 1s
- **双引擎**：正则快速模式（~8s）/ LLM Agent 智能模式（更准确）
- **SVD XML 转换** — 解析 SVD XML，LLM 翻译英文描述为中文
- **来源区分** — SVD 与 PDF 提取结果分别保存（registers_svd.json / registers_pdf.json）

### AI 智能问答（RAG）

基于多 Agent 架构的检索增强生成：

```
用户提问
   │
   ▼
┌──────────────┐    ┌─────────────────────────────────────┐
│ Coordinator  │───▶│ 问题分析 → 任务分解 → 专家路由       │
└──────────────┘    └─────────────────────────────────────┘
                              │
           ┌──────────────────┼──────────────────┐
           ▼                  ▼                  ▼
   ┌──────────────┐  ┌──────────────┐  ┌──────────────────┐
   │ PDF 专家     │  │ JSON 专家    │  │ PDF 关键词专家   │
   │ 章节语义检索 │  │ 结构化查询   │  │ 地址/寄存器精确匹配│
   └──────────────┘  └──────────────┘  └──────────────────┘
           │                  │                  │
           └──────────────────┼──────────────────┘
                              ▼
                   ┌──────────────────┐
                   │ 答案验证 + 合成   │
                   │ 断言校验 + 置信度 │
                   └──────────────────┘
```

- **三专家协作**：PDF 语义检索 / JSON 结构化查询 / 关键词精确匹配
- **答案验证**：关键断言逐条校验，PDF+JSON 双源交叉验证加分
- **置信度分级**：high(≥0.75) / medium(≥0.45) / low
- **页码引用**：回答中附 `[第N页]` 链接，点击跳转左侧 PDF 对应页
- **向量库持久化**：ChromaDB 按芯片分库，索引从磁盘加载，无需重复嵌入

### 本地离线翻译

- **零 API 成本** — 基于 Helsinki-NLP/opus-mt 模型，完全本地运行
- **GPU 加速** — 自动检测 CUDA，RTX 4060 批量翻译加速
- **中英双向** — opus-mt-en-zh / opus-mt-zh-en
- **鸭子类型兼容** — 实现 chat_json() 接口，可直接替换 LLM 翻译

### 前端可视化

- **外设分组配色** — System / GPIO / Timer / Analog / Connectivity / DMA 等
- **地址空间视图** — 横向地址条展示寄存器色块，压缩大空白区域
- **AI 对话界面** — 左侧 PDF 浏览（IntersectionObserver 懒渲染）+ 右侧 AI 问答（Markdown 渲染）
- **异步任务进度** — 实时进度条 + 逐条日志
- **多 API 配置** — LLM / Embedding / Translation 三类 API 统一配置中心

---

## 架构设计

```
EmbView/
├── embview_app.py                  # 应用入口（启动 FastAPI）
├── frontend/
│   └── index.html                  # 前端单页应用
├── backend/
│   ├── fastapi_app.py              # FastAPI 应用（HTTP 路由 + 异步任务）
│   ├── orchestrator.py             # 提取流程编排层
│   ├── chip_file_manager.py        # 芯片文件统一管理（V6）
│   ├── config.py                   # 统一配置系统（.env + 环境变量）
│   ├── logger.py                   # 日志系统
│   ├── svd_converter.py            # SVD XML → JSON 转换 + 外设分组映射
│   ├── extractors/
│   │   ├── pdf_parser.py           # PDF 基础解析器
│   │   ├── structured_pdf.py       # 层次化 PDF 解析（章节树 + 缓存）
│   │   ├── pdf_to_svd_json.py      # 正则提取引擎
│   │   └── svd_json_schema.py      # SVD JSON 数据模型
│   ├── llm/
│   │   ├── reliable_llm.py         # LLM 可靠调用（重试 + 缓存）
│   │   ├── providers.py            # LLM/Embedding/Translation Provider 配置
│   │   ├── agent_team_v2.py        # LLM Agent 团队（PDF 提取）
│   │   ├── datasheet_agent_team.py # 数据手册 Agent 团队
│   │   ├── chapter_walker.py       # 章节遍历 + LLM 分类
│   │   ├── svd_relation_agent.py   # SVD 关联分析
│   │   └── local_translator.py     # 本地离线翻译（opus-mt）
│   └── rag/
│       ├── multi_agent_rag.py      # 多 Agent RAG 引擎
│       ├── agentic_rag.py          # PDF/JSON 知识索引
│       ├── chroma_retriever.py     # ChromaDB 检索器（持久化 + 自动恢复）
│       ├── semantic_retriever.py   # 语义检索（bge-small-zh-v1.5）
│       ├── pdf_chunk_splitter.py   # PDF 章节切分
│       └── chip_json_splitter.py   # 芯片 JSON 切分
├── data/
│   ├── chips/{chip}/               # 芯片数据（PDF/JSON/向量库，运行时生成）
│   │   ├── rm.pdf / ds.pdf
│   │   ├── registers_svd.json / registers_pdf.json
│   │   ├── pins.json / electrical.json
│   │   └── vectors/                # ChromaDB 持久化
│   └── models/                     # 本地翻译模型（运行时下载）
├── .env.example                    # 配置模板
└── backend/requirements.txt
```

### 技术栈

| 层 | 技术 |
|----|------|
| 前端 | 原生 HTML/CSS/JS + ECharts + marked.js + pdf.js |
| 后端 | Python + FastAPI + Uvicorn |
| PDF 解析 | PyMuPDF (fitz) + pdfplumber |
| LLM | LangChain + OpenAI SDK（兼容 DeepSeek 等 OpenAI 兼容接口）|
| 向量检索 | ChromaDB + bge-small-zh-v1.5 嵌入模型 |
| 本地翻译 | Helsinki-NLP/opus-mt + transformers + torch (CUDA) |

---

## 快速开始

### 环境要求

- Python 3.10+（推荐 3.11）
- pip
- （可选）NVIDIA GPU + CUDA（用于本地翻译加速）

### 安装

```bash
git clone https://github.com/ZZC43013/EmbView.git
cd EmbView

# 创建虚拟环境
python -m venv venv
# Windows
venv\Scripts\activate
# Linux/macOS
source venv/bin/activate

# 安装依赖
pip install -r backend/requirements.txt
```

### 配置

复制配置模板并填写 LLM API 密钥：

```bash
cp .env.example .env
```

编辑 `.env` 填写配置（详见 [配置说明](#-配置说明)）。

### 运行

```bash
# Windows
venv\Scripts\python.exe -m uvicorn fastapi_app:app --host 0.0.0.0 --port 8000

# Linux/macOS
python -m uvicorn fastapi_app:app --host 0.0.0.0 --port 8000
```

打开浏览器访问 **http://localhost:8000/frontend/index.html**

### 使用流程

1. **上传芯片文件** — 在"芯片管理"视图上传参考手册 PDF（rm.pdf）和数据手册 PDF（ds.pdf）
2. **提取寄存器** — 选择解析模式（快速 / AI 智能），等待异步提取完成
3. **构建知识库** — 点击"构建知识库"，为 RAG 问答建立向量索引
4. **AI 问答** — 切换到"AI 对话"视图，左侧浏览 PDF，右侧提问（如"GPIOA 的基地址是多少"）
5. **可视化浏览** — 在"寄存器视图"查看外设分组、地址空间、位域详情

---

## 配置说明

所有配置通过 `.env` 文件管理（参考 `.env.example`），支持运行时通过前端"API 设置"对话框修改。

### LLM 配置

| 环境变量 | 说明 | 示例 |
|----------|------|------|
| `LLM_PROVIDER` | LLM 提供商 | `deepseek` / `openai` / `custom` |
| `LLM_API_KEY` | API 密钥 | `sk-xxxx` |
| `LLM_BASE_URL` | API 地址 | `https://api.deepseek.com/v1` |
| `LLM_MODEL` | 模型名（支持自定义） | `deepseek-chat` |
| `LLM_TEMPERATURE` | 采样温度 | `0.1` |
| `LLM_TIMEOUT` | 超时秒数 | `120` |

### Embedding 配置

| 环境变量 | 说明 | 示例 |
|----------|------|------|
| `EMBEDDING_MODE` | 嵌入模式 | `local`（本地）/ `openai` |
| `EMBEDDING_LOCAL_MODEL` | 本地嵌入模型 | `BAAI/bge-small-zh-v1.5` |
| `EMBEDDING_LOCAL_DEVICE` | 计算设备 | `auto` / `cuda` / `cpu` |

### 翻译配置

| 环境变量 | 说明 | 示例 |
|----------|------|------|
| `TRANSLATION_MODE` | 翻译模式 | `llm`（复用 LLM）/ `local`（本地离线）/ `api` |
| `TRANSLATION_TARGET_LANG` | 目标语言 | `zh` |

**本地翻译模式**：首次使用需下载 opus-mt 模型（~300MB），在前端"API 设置 → 翻译"Tab 点击下载按钮，完成后完全离线可用。

### 芯片数据管理

V6 按芯片统一管理所有文件：

```
data/chips/{chip_name}/
├── rm.pdf                    # 参考手册
├── ds.pdf                    # 数据手册
├── registers_svd.json        # SVD XML 提取结果
├── registers_pdf.json        # PDF 提取结果
├── pins.json                 # 引脚封装（数据手册提取）
├── electrical.json           # 电气参数（数据手册提取）
└── vectors/                  # ChromaDB 向量库
    └── chroma.sqlite3
```

---

## API 接口

| 方法 | 路径 | 说明 |
|------|------|------|
| `GET` | `/api/pdf_list` | 列出所有芯片的 PDF 文件 |
| `GET` | `/api/pdf/{filename}` | 获取 PDF 文件流 |
| `POST` | `/api/upload_pdf` | 上传 PDF（支持 chip_name 自动推断）|
| `POST` | `/api/parse_svd_async` | 异步提取 PDF 寄存器 |
| `POST` | `/api/convert_svd` | SVD XML → JSON 转换 |
| `GET` | `/api/samples` | 列出已提取的芯片数据（区分 SVD/PDF 来源）|
| `POST` | `/api/agent/build` | 构建 RAG 知识库索引 |
| `POST` | `/api/chat` | AI 对话（SSE 流式）|
| `GET/POST` | `/api/llm_settings` | LLM 配置查询/保存 |
| `GET/POST` | `/api/translation_settings` | 翻译配置查询/保存 |
| `GET` | `/api/translation/local_status` | 本地翻译模型状态 |
| `POST` | `/api/translation/download_local_model` | 下载本地翻译模型 |
| `GET` | `/api/chips/{chip}/files/{file_key}` | 获取芯片文件 |

---

## 数据格式

生成贴近 ARM CMSIS-SVD 标准的 JSON 格式，支持中英文双语描述：

```json
{
  "source": "pdf",
  "device": {
    "name": "STM32F103C8T6",
    "vendor": "STMicroelectronics",
    "core": "ARM Cortex-M3"
  },
  "peripherals": [
    {
      "name": "GPIOA",
      "group_name": "GPIO",
      "base_address": "0x40010800",
      "registers": [
        {
          "name": "CRL",
          "address_offset": "0x00",
          "size": 32,
          "access": "read-write",
          "fields": [
            {
              "name": "CNF0",
              "bit_offset": 0,
              "bit_width": 2,
              "description": { "en": "Port n configuration bits", "zh": "端口配置位" }
            }
          ]
        }
      ]
    }
  ],
  "groups": [
    { "name": "GPIO", "members": ["GPIOA", "GPIOB", "GPIOC"] }
  ]
}
```

---

## 性能数据

以 STM32F103xx 参考手册为测试样本：

| 指标 | 数值 |
|------|------|
| PDF 章节数 | 1,076 |
| JSON 结构化块 | 412 |
| 向量索引构建 | ~46s（首次）|
| 向量索引加载 | ~0.4s（持久化）|
| 单次 RAG 查询 | 3-5s（含 LLM 合成）|
| 本地翻译速度 | ~100 条/秒（RTX 4060）|

---

## License

MIT License
