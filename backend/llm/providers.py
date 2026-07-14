"""
LLM 服务提供商定义

支持多家 LLM 供应商，前端可选择并配置对应的 API Key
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
    """解析提供商配置为完整的 LLMConfig 参数字典"""
    p = get_provider(provider_id)
    if p is None:
        # 未知提供商，按 deepseek 兜底
        p = LLM_PROVIDERS["deepseek"]

    return {
        "provider": provider_id,
        "api_key": api_key,
        "model": model or p.default_model,
        "base_url": base_url or p.base_url,
    }
