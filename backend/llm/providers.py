"""
API 服务提供商定义（V6 多 API 支持）

三类 API 提供商：
- LLM 提供商（文本生成 / Agent 协调）
- Embedding 提供商（向量嵌入，在线模式）
- Translation 提供商（翻译 API，独立于 LLM）
"""
from __future__ import annotations
from dataclasses import dataclass
from typing import Optional


@dataclass
class LLMProvider:
    """LLM 服务提供商定义"""
    id: str                # 唯一标识
    name: str              # 显示名称
    base_url: str          # API 基础地址
    default_model: str     # 默认模型
    models: list           # 支持的模型列表
    requires_key: bool = True   # 是否需要 API Key
    notes: str = ""        # 说明


# 预置的 LLM 服务提供商
LLM_PROVIDERS: dict = {
    "deepseek": LLMProvider(
        id="deepseek",
        name="DeepSeek（深度求索）",
        base_url="https://api.deepseek.com/v1",
        default_model="deepseek-chat",
        models=[
            {"id": "deepseek-chat", "name": "DeepSeek-V3（推荐）"},
            {"id": "deepseek-reasoner", "name": "DeepSeek-R1（推理增强）"},
        ],
        notes="国内直连，速度快，性价比高",
    ),
    "openai": LLMProvider(
        id="openai",
        name="OpenAI",
        base_url="https://api.openai.com/v1",
        default_model="gpt-4o-mini",
        models=[
            {"id": "gpt-4o-mini", "name": "GPT-4o mini（推荐）"},
            {"id": "gpt-4o", "name": "GPT-4o"},
            {"id": "gpt-4-turbo", "name": "GPT-4 Turbo"},
            {"id": "gpt-3.5-turbo", "name": "GPT-3.5 Turbo"},
        ],
        notes="需科学上网",
    ),
    "anthropic": LLMProvider(
        id="anthropic",
        name="Anthropic Claude",
        base_url="https://api.anthropic.com/v1",
        default_model="claude-3-5-sonnet-latest",
        models=[
            {"id": "claude-3-5-sonnet-latest", "name": "Claude 3.5 Sonnet（推荐）"},
            {"id": "claude-3-5-haiku-latest", "name": "Claude 3.5 Haiku"},
            {"id": "claude-3-opus-latest", "name": "Claude 3 Opus"},
        ],
        notes="需要 anthropic 兼容网关",
    ),
    "moonshot": LLMProvider(
        id="moonshot",
        name="月之暗面 Moonshot",
        base_url="https://api.moonshot.cn/v1",
        default_model="moonshot-v1-8k",
        models=[
            {"id": "moonshot-v1-8k", "name": "Moonshot v1 8k"},
            {"id": "moonshot-v1-32k", "name": "Moonshot v1 32k"},
            {"id": "moonshot-v1-128k", "name": "Moonshot v1 128k"},
        ],
        notes="国内直连，支持长上下文",
    ),
    "zhipu": LLMProvider(
        id="zhipu",
        name="智谱 GLM",
        base_url="https://open.bigmodel.cn/api/paas/v4",
        default_model="glm-4-flash",
        models=[
            {"id": "glm-4-flash", "name": "GLM-4 Flash（推荐，免费）"},
            {"id": "glm-4", "name": "GLM-4"},
            {"id": "glm-4-plus", "name": "GLM-4 Plus"},
        ],
        notes="国内直连，GLM-4 Flash 有免费额度",
    ),
    "qwen": LLMProvider(
        id="qwen",
        name="通义千问 Qwen",
        base_url="https://dashscope.aliyuncs.com/compatible-mode/v1",
        default_model="qwen-turbo",
        models=[
            {"id": "qwen-turbo", "name": "Qwen Turbo（推荐）"},
            {"id": "qwen-plus", "name": "Qwen Plus"},
            {"id": "qwen-max", "name": "Qwen Max"},
        ],
        notes="阿里云 DashScope 兼容模式",
    ),
    "doubao": LLMProvider(
        id="doubao",
        name="豆包 Doubao",
        base_url="https://ark.cn-beijing.volces.com/api/v3",
        default_model="doubao-1-5-pro-32k-250115",
        models=[
            {"id": "doubao-1-5-pro-32k-250115", "name": "Doubao 1.5 Pro 32k"},
            {"id": "doubao-1-5-lite-32k-250115", "name": "Doubao 1.5 Lite 32k"},
        ],
        notes="字节跳动豆包模型",
    ),
    "ollama": LLMProvider(
        id="ollama",
        name="Ollama（本地）",
        base_url="http://localhost:11434/v1",
        default_model="qwen2.5:7b",
        models=[
            {"id": "qwen2.5:7b", "name": "Qwen2.5 7B（本地）"},
            {"id": "llama3.1:8b", "name": "Llama 3.1 8B（本地）"},
            {"id": "deepseek-coder-v2", "name": "DeepSeek Coder V2（本地）"},
        ],
        requires_key=False,  # 本地服务不需要 key
        notes="本地部署，无需 API Key",
    ),
    "custom": LLMProvider(
        id="custom",
        name="自定义 OpenAI 兼容",
        base_url="",
        default_model="",
        models=[],
        notes="自定义任何 OpenAI 兼容的 API 网关",
    ),
}


def list_providers() -> list:
    """返回所有提供商（用于前端展示）"""
    return [
        {
            "id": p.id,
            "name": p.name,
            "default_model": p.default_model,
            "models": p.models,
            "requires_key": p.requires_key,
            "base_url": p.base_url,
            "notes": p.notes,
        }
        for p in LLM_PROVIDERS.values()
    ]


def get_provider(provider_id: str) -> Optional[LLMProvider]:
    """根据 ID 获取提供商定义"""
    return LLM_PROVIDERS.get(provider_id)


def resolve_provider(
    provider_id: str,
    api_key: str = "",
    model: str = "",
    base_url: str = "",
) -> dict:
    """解析提供商配置为完整的 LLMConfig 参数字典

    V6.1: 对 custom provider 不做 model/base_url 兜底，完全由用户定义。
    其他 provider 留空时才回退到 default_model / base_url。
    """
    p = get_provider(provider_id)
    if p is None:
        # 未知提供商，按 deepseek 兜底
        p = LLM_PROVIDERS["deepseek"]

    # custom provider：用户必须自行填写 model 和 base_url，不兜底
    if provider_id == "custom":
        return {
            "provider": provider_id,
            "api_key": api_key,
            "model": model,  # 不兜底，保留用户传入值（含空字符串）
            "base_url": base_url,  # 不兜底
        }

    return {
        "provider": provider_id,
        "api_key": api_key,
        "model": model or p.default_model,
        "base_url": base_url or p.base_url,
    }


# ───────────────────────── Embedding 提供商 ─────────────────────────

@dataclass
class EmbeddingProvider:
    """嵌入服务提供商定义"""
    id: str
    name: str
    base_url: str = ""
    default_model: str = ""
    models: list = None
    requires_key: bool = True
    notes: str = ""
    is_local: bool = False  # 本地模型标记


# 预置的 Embedding 提供商
EMBEDDING_PROVIDERS: dict = {
    "local": EmbeddingProvider(
        id="local",
        name="本地模型（推荐，无需 API Key）",
        default_model="BAAI/bge-m3",
        models=[
            {"id": "BAAI/bge-m3", "name": "bge-m3（多语言，1024维，推荐）"},
            {"id": "BAAI/bge-small-zh-v1.5", "name": "bge-small-zh-v1.5（纯中文，512维）"},
            {"id": "BAAI/bge-large-zh-v1.5", "name": "bge-large-zh-v1.5（中文，1024维）"},
            {"id": "BAAI/bge-base-en-v1.5", "name": "bge-base-en-v1.5（英文专用，768维）"},
        ],
        requires_key=False,
        is_local=True,
        notes="本地运行，无需 API Key，支持 CUDA 加速。BGE-M3 支持中英文跨语言检索",
    ),
    "openai": EmbeddingProvider(
        id="openai",
        name="OpenAI Embeddings",
        base_url="https://api.openai.com/v1",
        default_model="text-embedding-3-small",
        models=[
            {"id": "text-embedding-3-small", "name": "text-embedding-3-small（1536维，推荐）"},
            {"id": "text-embedding-3-large", "name": "text-embedding-3-large（3072维）"},
            {"id": "text-embedding-ada-002", "name": "text-embedding-ada-002（1536维）"},
        ],
        notes="需科学上网，按使用量计费",
    ),
    "siliconflow": EmbeddingProvider(
        id="siliconflow",
        name="硅基流动 SiliconFlow",
        base_url="https://api.siliconflow.cn/v1",
        default_model="BAAI/bge-m3",
        models=[
            {"id": "BAAI/bge-m3", "name": "bge-m3（多语言，1024维，推荐）"},
            {"id": "BAAI/bge-large-zh-v1.5", "name": "bge-large-zh-v1.5（中文，1024维）"},
            {"id": "BAAI/bge-large-en-v1.5", "name": "bge-large-en-v1.5（英文，1024维）"},
            {"id": "Pro/BAAI/bge-m3", "name": "bge-m3 Pro（付费加速）"},
        ],
        notes="国内直连，免费额度，支持 bge 系列。推荐 bge-m3 用于中英文跨语言检索",
    ),
    "qwen": EmbeddingProvider(
        id="qwen",
        name="通义千问 Embeddings",
        base_url="https://dashscope.aliyuncs.com/compatible-mode/v1",
        default_model="text-embedding-v3",
        models=[
            {"id": "text-embedding-v3", "name": "text-embedding-v3（1024维）"},
            {"id": "text-embedding-v2", "name": "text-embedding-v2（1536维）"},
        ],
        notes="阿里云 DashScope 兼容模式",
    ),
    "custom": EmbeddingProvider(
        id="custom",
        name="自定义 OpenAI 兼容",
        base_url="",
        default_model="",
        models=[],
        notes="自定义任何 OpenAI 兼容的嵌入 API",
    ),
}


def list_embedding_providers() -> list:
    """返回所有嵌入提供商（用于前端展示）"""
    return [
        {
            "id": p.id,
            "name": p.name,
            "default_model": p.default_model,
            "models": p.models or [],
            "requires_key": p.requires_key,
            "is_local": p.is_local,
            "notes": p.notes,
        }
        for p in EMBEDDING_PROVIDERS.values()
    ]


def get_embedding_provider(provider_id: str) -> Optional[EmbeddingProvider]:
    return EMBEDDING_PROVIDERS.get(provider_id)


# ───────────────────────── Translation 提供商 ─────────────────────────

@dataclass
class TranslationProvider:
    """翻译服务提供商定义"""
    id: str
    name: str
    base_url: str = ""
    requires_key: bool = True
    requires_secret: bool = False  # 百度翻译需要 appid + secret
    notes: str = ""
    supported_langs: list = None


# 预置的 Translation 提供商
TRANSLATION_PROVIDERS: dict = {
    "llm": TranslationProvider(
        id="llm",
        name="复用 LLM（推荐，无需额外配置）",
        requires_key=False,
        notes="直接用 LLM API 做翻译，质量高但消耗 token",
        supported_langs=["zh", "en", "ja", "ko"],
    ),
    "local": TranslationProvider(
        id="local",
        name="本地离线翻译（Opus-MT，零 API 成本）",
        requires_key=False,
        notes="基于 Helsinki-NLP/opus-mt，首次使用自动下载 ~600MB 模型，GPU 加速，完全离线",
        supported_langs=["zh", "en"],
    ),
    "baidu": TranslationProvider(
        id="baidu",
        name="百度翻译",
        base_url="https://fanyi-api.baidu.com/api/trans/vip/translate",
        requires_key=True,
        requires_secret=True,
        notes="需要 appid 和密钥，免费额度 5万字/月",
        supported_langs=["zh", "en", "ja", "ko", "fr", "de", "ru"],
    ),
    "deepl": TranslationProvider(
        id="deepl",
        name="DeepL 翻译",
        base_url="https://api-free.deepl.com/v2",
        requires_key=True,
        notes="翻译质量最高，免费版 50万字/月",
        supported_langs=["zh", "en", "ja", "de", "fr", "es"],
    ),
    "youdao": TranslationProvider(
        id="youdao",
        name="有道翻译",
        base_url="https://openapi.youdao.com/api",
        requires_key=True,
        requires_secret=True,
        notes="需要应用ID和密钥",
        supported_langs=["zh", "en", "ja", "ko", "fr"],
    ),
    "tencent": TranslationProvider(
        id="tencent",
        name="腾讯翻译君",
        base_url="https://tmt.tencentcloudapi.com",
        requires_key=True,
        requires_secret=True,
        notes="需要 SecretId 和 SecretKey",
        supported_langs=["zh", "en", "ja", "ko"],
    ),
}


def list_translation_providers() -> list:
    """返回所有翻译提供商（用于前端展示）"""
    return [
        {
            "id": p.id,
            "name": p.name,
            "base_url": p.base_url,
            "requires_key": p.requires_key,
            "requires_secret": p.requires_secret,
            "notes": p.notes,
            "supported_langs": p.supported_langs or [],
        }
        for p in TRANSLATION_PROVIDERS.values()
    ]


def get_translation_provider(provider_id: str) -> Optional[TranslationProvider]:
    return TRANSLATION_PROVIDERS.get(provider_id)


# ───────────────────────── 统一查询接口 ─────────────────────────

def list_all_providers() -> dict:
    """返回所有 API 提供商（LLM + Embedding + Translation），供前端一次性加载"""
    return {
        "llm": list_providers(),
        "embedding": list_embedding_providers(),
        "translation": list_translation_providers(),
    }
