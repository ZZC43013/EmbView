<div align="center">

# EmbView

### 嵌入式芯片寄存器可视化工具

从 PDF 数据手册自动提取寄存器信息，生成交互式可视化地址空间映射

[功能特性](#-功能特性) ·
[架构设计](#-架构设计) ·
[快速开始](#-快速开始) ·
[数据格式](#-数据格式) ·
[配置说明](#-配置说明)

</div>

---

## 简介

EmbView 是一款面向嵌入式开发者的工具，能够 **从芯片数据手册 PDF 中自动提取外设、寄存器、位域信息**，并生成贴近 ARM CMSIS-SVD 标准的 JSON 数据格式，同时提供交互式前端界面进行可视化浏览。

支持两种提取引擎：

| 引擎 | 方式 | 速度 | 准确度 | 依赖 |
|------|------|------|--------|------|
| **快速模式** | 正则匹配 + 文本模式识别 | ~8s | 中等 | 无 |
| **AI 智能模式** | LangChain 多 Agent 协作 + LLM 提取 | 较慢 | 高 | DeepSeek API |

---

## 功能特性

### PDF 解析

- **层次化结构解析** — 将 PDF 解析为章节树，按需加载章节内容，避免整本手册喂给 LLM，大幅节省 Token
- **持久化缓存** — 基于 PDF 内容 Hash 缓存解析结果，二次加载 < 1s
- **表格提取** — 自动识别数据手册中的寄存器映射表

### LLM 调用可靠性

- **指数退避重试** — 最多 3 次重试，延迟递增 (1s → 2s → 4s)
- **超时控制** — 默认 60s 超时，避免卡死
- **调用缓存** — 基于内容 Hash 缓存 LLM 响应，相同问题不重复调用
- **错误分类** — 区分认证错误 / 限流 / 网络问题，给出友好提示
- **调用统计** — 总调用数 / 成功 / 失败 / 缓存命中

### Agent 团队架构

多 Agent 协作解析，各司其职：

```
┌─────────────────┐     ┌──────────────────┐     ┌──────────────────┐
│  文档分析 Agent  │────▶│  寄存器提取 Agent  │────▶│  数据整合 Agent   │
│  定位外设章节     │     │  分阶段提取寄存器   │     │  生成 SVD JSON    │
└─────────────────┘     └──────────────────┘     └──────────────────┘
                                │
                                ▼
                        ┌──────────────────┐
                        │  地址解析 Agent   │
                        │  提取基地址映射    │
                        └──────────────────┘
```

- **分阶段提取**：先提取寄存器列表，再逐个提取位域详情
- **混合模式**：正则初筛 + LLM 验证补充，兼顾速度与准确度

### 前端可视化

- **外设分组配色** — System / GPIO / Timer / Analog / Connectivity 等分组各有主色
- **地址空间视图** — 横向地址条展示寄存器色块，压缩大空白区域，标注 Flash / SRAM / Periph 区域
- **双排序模式** — 按地址排序 / 按外设分组排序，一键切换
- **异步任务进度** — 实时进度条 + 逐条日志显示
- **错误处理** — 失败时展示错误详情，支持一键重试
- **AI 助手面板** — 搜索数据手册相关章节并显示内容

---

## 架构设计

```
EmbView/
├── server.py                    # 主服务器（静态文件 + API）
├── frontend/
│   └── index.html               # 前端单页应用
├── backend/
│   ├── extractors/
│   │   ├── pdf_parser.py        # PDF 基础解析器
│   │   ├── structured_pdf.py    # 层次化 PDF 解析（章节树 + 缓存）
│   │   ├── pdf_to_svd_json.py   # 正则提取引擎
│   │   └── svd_json_schema.py   # SVD-like JSON 数据模型
│   ├── llm/
│   │   ├── reliable_llm.py      # LLM 可靠调用封装
│   │   ├── agent_team_v2.py     # Agent 团队（层次化提取）
│   │   ├── prompts.py           # LLM Prompt 模板
│   │   └── client.py            # LLM 客户端
│   ├── app/
│   │   ├── models/chip_model.py # 芯片数据模型
│   │   └── storage.py           # 存储管理
│   └── pipeline/
│       └── pipeline.py          # 数据处理流水线
├── data/samples/                # 示例数据
└── 实现手册.md                   # 开发文档
```

### 技术栈

| 层 | 技术 |
|----|------|
| 前端 | 原生 HTML/CSS/JS + ECharts |
| 后端 | Python + `http.server` |
| PDF 解析 | PyMuPDF (fitz) |
| LLM | OpenAI SDK + DeepSeek API |
| Agent 框架 | LangChain + LangGraph |

---

## 快速开始

### 环境要求

- Python 3.10+
- pip

### 安装

```bash
git clone https://github.com/ZZC43013/EmbView.git
cd EmbView

# 安装依赖
pip install -r backend/requirements.txt
```

### 运行

```bash
python server.py
```

打开浏览器访问 **http://localhost:8000**

### 使用

1. 将芯片数据手册 PDF 拖入上传区域
2. 选择解析模式：
   - **快速模式** — 正则提取，约 8 秒出结果
   - **AI 智能模式** — LLM 提取，更准确（需配置 API 密钥）
3. 查看提取结果：
   - 外设分组配色卡片
   - 地址空间可视化
   - 寄存器位域详情

---

## 数据格式

生成贴近 ARM CMSIS-SVD 标准的 JSON 格式，支持中英文双语描述：

```json
{
  "$schema": "https://example.com/svd-json/v1.0/schema.json",
  "device": {
    "name": "STM32F103C8T6",
    "vendor": "STMicroelectronics",
    "family": "STM32F1",
    "core": "ARM Cortex-M3",
    "description": {
      "en": "STM32F103C8T6 ARM Cortex-M3 Microcontroller",
      "zh": "STM32F103C8T6 ARM Cortex-M3 微控制器"
    }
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
              "enumerated_values": [
                { "name": "ANALOG", "value": 0, "description": { "en": "Analog mode", "zh": "模拟模式" } }
              ]
            }
          ]
        }
      ]
    }
  ]
}
```

---

## 配置说明

### LLM 配置（AI 智能模式）

使用 AI 智能模式需要配置 DeepSeek API：

```bash
# PowerShell
$env:DEEPSEEK_API_KEY = "sk-your-api-key-here"
$env:DEEPSEEK_BASE_URL = "https://api.deepseek.com/v1"

python server.py
```

| 环境变量 | 默认值 | 说明 |
|----------|--------|------|
| `DEEPSEEK_API_KEY` | (空) | DeepSeek API 密钥 |
| `DEEPSEEK_BASE_URL` | `https://api.deepseek.com/v1` | API 地址 |

### API 接口

| 方法 | 路径 | 说明 |
|------|------|------|
| `GET` | `/api/config` | 获取配置信息 |
| `POST` | `/api/parse_svd_async` | 创建异步解析任务 |
| `GET` | `/api/task/<id>` | 查询任务状态和进度 |
| `POST` | `/api/upload` | 上传 PDF 文件 |

---

## 性能数据

以 STM32F1 参考手册（835 页）为测试样本：

| 指标 | 数值 |
|------|------|
| PDF 总页数 | 835 |
| 章节数 | 1,627 |
| 总字符数 | 7,067,004 |
| 总表格数 | 3,557 |
| 首次层次化解析 | ~274s |
| 缓存命中解析 | < 1s |
| 快速模式提取 | ~8s（21 个外设，201 个寄存器）|

---

## 路线图

### P0 — 基础可视化（进行中）

- [x] PDF → 寄存器提取（正则快速模式）
- [x] PDF → 寄存器提取（LLM Agent 智能模式）
- [x] 层次化 PDF 解析，节省 Token
- [x] LLM 调用可靠性增强（重试 / 缓存 / 超时）
- [x] 外设分组配色 + 地址空间视图
- [x] 双排序模式（按地址 / 按外设）
- [x] 异步任务进度 + 实时日志
- [x] SVD XML → SVD JSON 转换器
- [x] 关联信息（derived_from / instance_of / groups）
- [ ] SVD / SVD JSON 文件拖入直接可视化
- [ ] 枚举值完整交互展示
- [ ] 引脚分配可视化

### P1 — 关联可视化

- [ ] 总线拓扑图（AHB / APB）
- [ ] 中断树 / DMA 通道分配图
- [ ] 时钟树可视化
- [ ] 外设依赖关系图
- [ ] 导出标准 SVD XML

### P2 — AI 辅助设计

- [ ] 寄存器配置对话（「配置 USART1 为 115200 8N1」）
- [ ] C 初始化代码生成
- [ ] 引脚分配助手
- [ ] 外设工作原理解释（学习辅助）

详细规划见 [产品规划文档](docs/产品规划.md)。

---

## 项目结构

```
EmbView/
├── docs/
│   └── 产品规划.md            # 产品定位与功能规划（开发指南）
├── frontend/
│   └── index.html             # 前端单页应用
├── backend/
│   ├── extractors/
│   │   ├── svd_json_schema.py # 核心数据模型
│   │   ├── pdf_parser.py      # PDF 基础解析
│   │   ├── structured_pdf.py  # 层次化 PDF 解析
│   │   └── pdf_to_svd_json.py # 正则提取引擎
│   ├── llm/
│   │   ├── reliable_llm.py    # LLM 可靠调用
│   │   └── agent_team_v2.py   # Agent 团队提取
│   ├── svd_converter.py       # SVD XML → JSON 转换
│   └── requirements.txt
├── server.py                  # 主服务器
└── data/samples/              # 示例数据
```

---

## License

MIT License
