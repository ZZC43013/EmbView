"""
LLM 客户端封装 - 统一的 LLM 调用接口
支持多家供应商：DeepSeek / OpenAI / 自定义网关
"""
from __future__ import annotations

import json
import os
import time
from dataclasses import dataclass, field
from typing import Optional, List, Dict, Any

import httpx


@dataclass
class LLMResponse:
    content: str
    model: str
    input_tokens: int = 0
    output_tokens: int = 0
    total_tokens: int = 0
    latency: float = 0.0


# 尝试导入统一配置系统（如果可用）
try:
    from config import settings as _app_settings
    _HAS_APP_CONFIG = True
except ImportError:
    _HAS_APP_CONFIG = False


@dataclass
class LLMConfig:
    provider: str = ""
    api_key: str = ""
    base_url: str = ""
    model: str = ""
    temperature: float = 0.1
    max_retries: int = 3
    timeout: int = 120
    skip_json_format: bool = False

    def __post_init__(self):
        # 优先从统一配置系统读取
        if _HAS_APP_CONFIG and not self.api_key:
            self.provider = self.provider or _app_settings.llm.provider
            self.api_key = self.api_key or _app_settings.llm.api_key
            self.base_url = self.base_url or _app_settings.llm.base_url
            self.model = self.model or _app_settings.llm.model
            self.temperature = self.temperature or _app_settings.llm.temperature
            self.max_retries = self.max_retries or _app_settings.llm.max_retries
            self.timeout = self.timeout or _app_settings.llm.timeout

        # 回退到环境变量
        if not self.api_key:
            env_key = f"{self.provider.upper()}_API_KEY" if self.provider else "LLM_API_KEY"
            self.api_key = os.environ.get(env_key, "") or os.environ.get("DEEPSEEK_API_KEY", "")
        if not self.base_url:
            defaults = {
                "deepseek": "https://api.deepseek.com/v1",
                "openai": "https://api.openai.com/v1",
            }
            self.base_url = defaults.get(self.provider, "https://api.deepseek.com/v1")
        if not self.model:
            defaults = {
                "deepseek": "deepseek-chat",
                "openai": "gpt-4o-mini",
            }
            self.model = defaults.get(self.provider, "deepseek-chat")
        # deepseek-v4-flash 不兼容 response_format: json_object
        if "v4-flash" in self.model.lower():
            self.skip_json_format = True


class LLMClient:
    def __init__(self, config: Optional[LLMConfig] = None):
        self.config = config or LLMConfig()
        self._client = httpx.Client(
            timeout=self.config.timeout,
        )
        self.total_tokens_used = 0
        self.last_response: Optional[LLMResponse] = None

    def chat(
        self,
        messages: List[Dict[str, str]],
        temperature: Optional[float] = None,
        response_format: Optional[str] = None,
        max_tokens: Optional[int] = None,
    ) -> LLMResponse:
        t0 = time.time()
        url = f"{self.config.base_url}/chat/completions"
        headers = {
            "Authorization": f"Bearer {self.config.api_key}",
            "Content-Type": "application/json",
        }
        body: Dict[str, Any] = {
            "model": self.config.model,
            "messages": messages,
            "temperature": temperature if temperature is not None else self.config.temperature,
        }
        if response_format == "json":
            body["response_format"] = {"type": "json_object"}
        if max_tokens:
            body["max_tokens"] = max_tokens

        last_error = None
        for attempt in range(self.config.max_retries):
            try:
                resp = self._client.post(url, json=body, headers=headers)
                resp.raise_for_status()
                data = resp.json()
                content = data["choices"][0]["message"]["content"]
                usage = data.get("usage", {})
                result = LLMResponse(
                    content=content,
                    model=self.config.model,
                    input_tokens=usage.get("prompt_tokens", 0),
                    output_tokens=usage.get("completion_tokens", 0),
                    total_tokens=usage.get("total_tokens", 0),
                    latency=time.time() - t0,
                )
                self.total_tokens_used += result.total_tokens
                self.last_response = result
                return result
            except Exception as e:
                last_error = e
                if attempt < self.config.max_retries - 1:
                    time.sleep(2 ** attempt)
                    continue
        raise RuntimeError(f"LLM 调用失败 ({self.config.max_retries}次重试): {last_error}")

    def chat_json(
        self,
        system_prompt: str,
        user_prompt: str,
        temperature: Optional[float] = None,
        max_tokens: Optional[int] = None,
    ) -> Dict:
        messages = [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_prompt},
        ]

        # 如果模型不兼容 JSON 模式，直接用普通模式
        if self.config.skip_json_format:
            resp = self.chat(
                messages,
                temperature=temperature,
                response_format=None,
                max_tokens=max_tokens,
            )
        else:
            # 第一次尝试：使用 JSON 模式
            resp = self.chat(
                messages,
                temperature=temperature,
                response_format="json",
                max_tokens=max_tokens,
            )
            # 空响应回退：去掉 response_format 重试
            if not resp.content or not resp.content.strip():
                resp = self.chat(
                    messages,
                    temperature=temperature,
                    response_format=None,
                    max_tokens=max_tokens,
                )

        try:
            return json.loads(resp.content)
        except json.JSONDecodeError:
            cleaned = resp.content.strip()
            if cleaned.startswith("```json"):
                cleaned = cleaned[7:]
            if cleaned.endswith("```"):
                cleaned = cleaned[:-3]
            cleaned = cleaned.strip()
            try:
                return json.loads(cleaned)
            except json.JSONDecodeError:
                repaired = _repair_truncated_json(cleaned)
                if repaired:
                    try:
                        return json.loads(repaired)
                    except json.JSONDecodeError as e2:
                        raise RuntimeError(f"LLM 返回不是有效 JSON: {e2}\n{resp.content[:500]}")
                raise RuntimeError(f"LLM 返回不是有效 JSON (无法修复)\n{resp.content[:500]}")


def get_llm_client(
    provider: str = "deepseek",
    api_key: str = "",
    model: str = "",
) -> LLMClient:
    config = LLMConfig(
        provider=provider,
        api_key=api_key,
        model=model,
    )
    return LLMClient(config)


def _repair_truncated_json(text: str) -> Optional[str]:
    """尝试修复被截断的 JSON，通过找到最后一个完整的对象并关闭 JSON。"""
    if not text or not text.strip():
        return None

    text = text.strip()

    # 追踪括号深度，找到所有 depth==1 的 "}" 位置（即寄存器对象的结束）
    depth = 0
    in_string = False
    escape_next = False
    last_reg_end = -1

    for i, ch in enumerate(text):
        if escape_next:
            escape_next = False
            continue
        if ch == '\\':
            escape_next = True
            continue
        if ch == '"':
            in_string = not in_string
            continue
        if in_string:
            continue
        if ch == '{':
            depth += 1
        elif ch == '}':
            depth -= 1
            if depth == 1:
                last_reg_end = i

    if last_reg_end < 0:
        return None

    # 截断到最后一个完整寄存器对象之后
    truncated = text[:last_reg_end + 1]

    # 关闭数组和外层对象
    truncated += '\n]\n}'

    return truncated
