"""
LLM 调用工具 - 可靠性增强

功能：
1. 指数退避重试
2. 超时控制
3. 调用缓存（基于内容hash）
4. 错误分类和友好提示
5. 调用统计和限流
"""
from __future__ import annotations

import json
import time
import hashlib
import threading
from typing import Dict, Any, Optional, Callable, List
from dataclasses import dataclass, field
from pathlib import Path

from openai import OpenAI, APIError, APIConnectionError, RateLimitError, AuthenticationError, APITimeoutError


class LLMError(Exception):
    """LLM调用异常基类"""
    def __init__(self, message: str, error_type: str = "unknown", original_error: Optional[Exception] = None):
        super().__init__(message)
        self.error_type = error_type
        self.original_error = original_error


class LLMAuthError(LLMError):
    """认证失败"""
    pass


class LLMRateLimitError(LLMError):
    """限流错误"""
    def __init__(self, message: str, retry_after: float = 0, original_error: Optional[Exception] = None):
        super().__init__(message, "rate_limit", original_error)
        self.retry_after = retry_after


class LLMConnectionError(LLMError):
    """连接错误"""
    pass


class LLMTimeoutError(LLMError):
    """超时错误"""
    pass


@dataclass
class LLMCallStats:
    total_calls: int = 0
    success_calls: int = 0
    failed_calls: int = 0
    cached_hits: int = 0
    total_tokens: int = 0
    total_latency_ms: float = 0.0
    retries_count: int = 0
    errors_by_type: Dict[str, int] = field(default_factory=dict)

    @property
    def avg_latency_ms(self) -> float:
        if self.success_calls == 0:
            return 0
        return self.total_latency_ms / self.success_calls

    @property
    def cache_hit_rate(self) -> float:
        if self.total_calls == 0:
            return 0
        return self.cached_hits / self.total_calls

    @property
    def success_rate(self) -> float:
        if self.total_calls == 0:
            return 0
        return self.success_calls / self.total_calls


# 尝试导入统一配置系统（如果可用）
try:
    from config import settings as _app_settings
    _HAS_APP_CONFIG = True
except ImportError:
    _HAS_APP_CONFIG = False


class ReliableLLM:
    """可靠的LLM调用封装"""

    def __init__(
        self,
        api_key: str = "",
        base_url: str = "",
        model: str = "",
        temperature: float = 0.1,
        max_retries: int = 3,
        base_delay: float = 1.0,
        max_delay: float = 30.0,
        timeout: float = 60.0,
        cache_dir: Optional[str] = None,
        enable_cache: bool = True,
    ):
        import os

        # 从统一配置系统读取默认值
        if _HAS_APP_CONFIG:
            api_key = api_key or _app_settings.llm.api_key
            base_url = base_url or _app_settings.llm.base_url
            model = model or _app_settings.llm.model
            temperature = temperature or _app_settings.llm.temperature
            max_retries = max_retries or _app_settings.llm.max_retries
            timeout = timeout or _app_settings.llm.timeout

        if api_key:
            os.environ['OPENAI_API_KEY'] = api_key
        if base_url:
            os.environ['OPENAI_API_BASE'] = base_url

        self.client = OpenAI(
            api_key=api_key or os.environ.get('OPENAI_API_KEY', ''),
            base_url=base_url or os.environ.get('OPENAI_API_BASE', ''),
            timeout=timeout,
        )
        self.model = model or "deepseek-chat"
        self.temperature = temperature
        self.max_retries = max_retries
        self.base_delay = base_delay
        self.max_delay = max_delay
        self.timeout = timeout
        self.enable_cache = enable_cache
        
        self._cache: Dict[str, str] = {}
        self._cache_dir = Path(cache_dir) if cache_dir else None
        if self._cache_dir and enable_cache:
            self._cache_dir.mkdir(parents=True, exist_ok=True)
            self._load_disk_cache()
        
        self.stats = LLMCallStats()
        self._lock = threading.Lock()

    def _cache_key(self, messages: List[Dict[str, str]], model: str, temperature: float) -> str:
        content = json.dumps({
            "messages": messages,
            "model": model,
            "temperature": temperature,
        }, sort_keys=True, ensure_ascii=False)
        return hashlib.sha256(content.encode('utf-8')).hexdigest()[:32]

    def _load_disk_cache(self):
        if not self._cache_dir:
            return
        try:
            cache_file = self._cache_dir / "llm_cache.json"
            if cache_file.exists():
                with open(cache_file, 'r', encoding='utf-8') as f:
                    data = json.load(f)
                self._cache.update(data)
        except Exception:
            pass

    def _save_disk_cache(self, key: str, value: str):
        if not self._cache_dir or not self.enable_cache:
            return
        try:
            cache_file = self._cache_dir / "llm_cache.json"
            if cache_file.exists():
                with open(cache_file, 'r', encoding='utf-8') as f:
                    data = json.load(f)
            else:
                data = {}
            data[key] = value
            with open(cache_file, 'w', encoding='utf-8') as f:
                json.dump(data, f, ensure_ascii=False)
        except Exception:
            pass

    def chat_json(
        self,
        system_prompt: str,
        user_prompt: str,
        temperature: Optional[float] = None,
        use_cache: Optional[bool] = None,
        max_retries: Optional[int] = None,
    ) -> Dict[str, Any]:
        """
        调用LLM并解析JSON响应
        
        Args:
            system_prompt: 系统提示
            user_prompt: 用户提示
            temperature: 温度（默认使用实例配置）
            use_cache: 是否使用缓存（默认使用实例配置）
            max_retries: 最大重试次数（默认使用实例配置）
            
        Returns:
            解析后的JSON字典
            
        Raises:
            LLMError: 各种LLM调用错误
        """
        messages = [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_prompt},
        ]
        
        if use_cache is None:
            use_cache = self.enable_cache
        
        if use_cache:
            cache_key = self._cache_key(messages, self.model, temperature or self.temperature)
            with self._lock:
                if cache_key in self._cache:
                    self.stats.cached_hits += 1
                    self.stats.total_calls += 1
                    cached_text = self._cache[cache_key]
                    try:
                        return json.loads(cached_text)
                    except json.JSONDecodeError:
                        del self._cache[cache_key]

        if max_retries is None:
            max_retries = self.max_retries
        
        last_error = None
        delay = self.base_delay
        
        for attempt in range(max_retries + 1):
            try:
                start_time = time.time()
                
                response = self.client.chat.completions.create(
                    model=self.model,
                    messages=messages,
                    temperature=temperature if temperature is not None else self.temperature,
                    response_format={"type": "json_object"},
                )
                
                latency_ms = (time.time() - start_time) * 1000
                content = response.choices[0].message.content
                
                with self._lock:
                    self.stats.total_calls += 1
                    self.stats.success_calls += 1
                    self.stats.total_latency_ms += latency_ms
                    if attempt > 0:
                        self.stats.retries_count += attempt
                
                try:
                    result = json.loads(content)
                except json.JSONDecodeError as e:
                    if attempt < max_retries:
                        with self._lock:
                            self.stats.errors_by_type["json_parse"] = self.stats.errors_by_type.get("json_parse", 0) + 1
                        time.sleep(delay)
                        delay = min(delay * 2, self.max_delay)
                        continue
                    raise LLMError(f"JSON解析失败: {e}", "json_parse", e)
                
                if use_cache:
                    self._cache[cache_key] = content
                    self._save_disk_cache(cache_key, content)
                
                return result
                
            except AuthenticationError as e:
                last_error = LLMAuthError(
                    f"API认证失败，请检查API密钥是否正确。错误信息: {e}",
                    original_error=e
                )
                with self._lock:
                    self.stats.errors_by_type["auth"] = self.stats.errors_by_type.get("auth", 0) + 1
                break
                
            except RateLimitError as e:
                retry_after = self._extract_retry_after(e)
                last_error = LLMRateLimitError(
                    f"API限流，请稍后重试。建议等待 {retry_after:.0f} 秒。",
                    retry_after=retry_after,
                    original_error=e
                )
                with self._lock:
                    self.stats.errors_by_type["rate_limit"] = self.stats.errors_by_type.get("rate_limit", 0) + 1
                if attempt < max_retries:
                    time.sleep(max(delay, retry_after))
                    delay = min(delay * 2, self.max_delay)
                    continue
                break
                
            except APITimeoutError as e:
                last_error = LLMTimeoutError(
                    f"API调用超时（{self.timeout}秒），请检查网络连接或稍后重试。",
                    original_error=e
                )
                with self._lock:
                    self.stats.errors_by_type["timeout"] = self.stats.errors_by_type.get("timeout", 0) + 1
                if attempt < max_retries:
                    time.sleep(delay)
                    delay = min(delay * 2, self.max_delay)
                    continue
                break
                
            except APIConnectionError as e:
                last_error = LLMConnectionError(
                    f"API连接失败，请检查网络连接。错误信息: {e}",
                    original_error=e
                )
                with self._lock:
                    self.stats.errors_by_type["connection"] = self.stats.errors_by_type.get("connection", 0) + 1
                if attempt < max_retries:
                    time.sleep(delay)
                    delay = min(delay * 2, self.max_delay)
                    continue
                break
                
            except APIError as e:
                last_error = LLMError(
                    f"API错误: {e}",
                    error_type="api_error",
                    original_error=e
                )
                with self._lock:
                    self.stats.errors_by_type["api_error"] = self.stats.errors_by_type.get("api_error", 0) + 1
                if attempt < max_retries:
                    time.sleep(delay)
                    delay = min(delay * 2, self.max_delay)
                    continue
                break
                
            except LLMError as e:
                last_error = e
                break
                
            except Exception as e:
                last_error = LLMError(
                    f"未知错误: {e}",
                    error_type="unknown",
                    original_error=e
                )
                with self._lock:
                    self.stats.errors_by_type["unknown"] = self.stats.errors_by_type.get("unknown", 0) + 1
                if attempt < max_retries:
                    time.sleep(delay)
                    delay = min(delay * 2, self.max_delay)
                    continue
                break

        with self._lock:
            self.stats.failed_calls += 1
            self.stats.total_calls += 1
        
        raise last_error

    def _extract_retry_after(self, error: RateLimitError) -> float:
        try:
            if hasattr(error, 'response') and error.response:
                retry_after = error.response.headers.get('Retry-After', '')
                if retry_after:
                    return float(retry_after)
        except Exception:
            pass
        return 5.0

    def get_stats(self) -> Dict[str, Any]:
        with self._lock:
            return {
                "total_calls": self.stats.total_calls,
                "success_calls": self.stats.success_calls,
                "failed_calls": self.stats.failed_calls,
                "cached_hits": self.stats.cached_hits,
                "cache_hit_rate": self.stats.cache_hit_rate,
                "success_rate": self.stats.success_rate,
                "avg_latency_ms": self.stats.avg_latency_ms,
                "retries_count": self.stats.retries_count,
                "errors_by_type": dict(self.stats.errors_by_type),
            }

    def clear_cache(self):
        with self._lock:
            self._cache.clear()
        if self._cache_dir:
            try:
                cache_file = self._cache_dir / "llm_cache.json"
                if cache_file.exists():
                    cache_file.unlink()
            except Exception:
                pass


def format_error_for_user(error: LLMError) -> str:
    """将LLM错误格式化为用户友好的提示"""
    if isinstance(error, LLMAuthError):
        return "❌ API密钥无效，请检查你的API密钥设置。\n\n💡 提示：\n1. 确认API密钥是否正确复制\n2. 确认账户余额是否充足\n3. 在环境变量中设置 DEEPSEEK_API_KEY"
    
    if isinstance(error, LLMRateLimitError):
        msg = "⚠️ API调用频率超限"
        if error.retry_after:
            msg += f"，建议等待 {error.retry_after:.0f} 秒后重试"
        msg += "\n\n💡 提示：\n1. 稍等片刻后再试\n2. 减少并发请求数"
        return msg
    
    if isinstance(error, LLMTimeoutError):
        return "⏱️ API调用超时\n\n💡 提示：\n1. 检查网络连接是否稳定\n2. 稍后重试\n3. 如果持续超时，可能是服务端负载过高"
    
    if isinstance(error, LLMConnectionError):
        return "🌐 网络连接失败\n\n💡 提示：\n1. 检查网络连接\n2. 检查API地址是否正确\n3. 确认代理设置（如果使用代理）"
    
    return f"❌ 调用出错: {str(error)}"
