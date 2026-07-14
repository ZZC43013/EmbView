"""
EmbView 统一配置加载系统

用法：
    from config import settings
    api_key = settings.llm.api_key
"""
from __future__ import annotations

import os
import re
from pathlib import Path
from dataclasses import dataclass, field
from typing import Optional

# 项目根目录（兼容多种导入方式）
_CONFIG_DIR = Path(__file__).parent.resolve()
if _CONFIG_DIR.name == "backend":
    ROOT_DIR = _CONFIG_DIR.parent
    BACKEND_DIR = _CONFIG_DIR
else:
    ROOT_DIR = _CONFIG_DIR
    BACKEND_DIR = _CONFIG_DIR / "backend"


def _load_dotenv(filepath: Path) -> dict:
    """手动解析 .env 文件（不依赖 python-dotenv）"""
    env_vars = {}
    if not filepath.exists():
        return env_vars
    with open(filepath, "r", encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line or line.startswith("#"):
                continue
            if "=" in line:
                key, value = line.split("=", 1)
                key = key.strip()
                value = value.strip().strip('"').strip("'")
                env_vars[key] = value
    return env_vars


# 加载 .env 文件（优先级：.env.local > .env）
_env_file = ROOT_DIR / ".env"
_env_local = ROOT_DIR / ".env.local"
_env_vars = _load_dotenv(_env_file)
_env_vars.update(_load_dotenv(_env_local))

# 注入到 os.environ（但不覆盖已有环境变量）
for k, v in _env_vars.items():
    if k not in os.environ:
        os.environ[k] = v


def _env(key: str, default: str = "") -> str:
    """读取环境变量（优先 os.environ，其次 .env 文件）"""
    return os.environ.get(key, _env_vars.get(key, default))


def _env_bool(key: str, default: bool = False) -> bool:
    """读取布尔类型环境变量"""
    val = _env(key, str(default).lower())
    return val.lower() in ("true", "1", "yes", "on")


def _env_int(key: str, default: int = 0) -> int:
    """读取整数类型环境变量"""
    try:
        return int(_env(key, str(default)))
    except ValueError:
        return default


def _env_float(key: str, default: float = 0.0) -> float:
    """读取浮点类型环境变量"""
    try:
        return float(_env(key, str(default)))
    except ValueError:
        return default


@dataclass
class LLMConfig:
    """LLM 相关配置"""
    provider: str = field(default_factory=lambda: _env("LLM_PROVIDER", "deepseek"))
    api_key: str = field(default_factory=lambda: _env("LLM_API_KEY", ""))
    base_url: str = field(default_factory=lambda: _env("LLM_BASE_URL", ""))
    model: str = field(default_factory=lambda: _env("LLM_MODEL", ""))
    temperature: float = field(default_factory=lambda: _env_float("LLM_TEMPERATURE", 0.1))
    max_retries: int = field(default_factory=lambda: _env_int("LLM_MAX_RETRIES", 3))
    timeout: int = field(default_factory=lambda: _env_int("LLM_TIMEOUT", 120))

    def __post_init__(self):
        # 兼容性：如果设置了 DEEPSEEK_API_KEY 但 LLM_API_KEY 为空
        if not self.api_key:
            self.api_key = _env("DEEPSEEK_API_KEY", "")
        if not self.base_url:
            self.base_url = _env("DEEPSEEK_BASE_URL", "")

        # 自动推断默认值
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

        # 设置 OPENAI 兼容环境变量（供 openai SDK 使用）
        if self.api_key:
            os.environ.setdefault("OPENAI_API_KEY", self.api_key)
        if self.base_url:
            os.environ.setdefault("OPENAI_API_BASE", self.base_url)

    @property
    def skip_json_format(self) -> bool:
        """v4-flash 等模型不兼容 JSON 模式"""
        return "v4-flash" in self.model.lower()

    @property
    def available(self) -> bool:
        """API Key 是否已配置"""
        return bool(self.api_key)


@dataclass
class ServerConfig:
    """服务器配置"""
    host: str = field(default_factory=lambda: _env("SERVER_HOST", "0.0.0.0"))
    port: int = field(default_factory=lambda: _env_int("SERVER_PORT", 8000))
    debug: bool = field(default_factory=lambda: _env_bool("SERVER_DEBUG", False))


@dataclass
class CacheConfig:
    """缓存配置"""
    root: Path = field(default_factory=lambda: ROOT_DIR / _env("CACHE_DIR", "backend/cache"))
    enable_llm_cache: bool = field(default_factory=lambda: _env_bool("ENABLE_LLM_CACHE", True))

    def __post_init__(self):
        if isinstance(self.root, str):
            self.root = Path(self.root)
        self.root.mkdir(parents=True, exist_ok=True)


@dataclass
class UploadConfig:
    """上传文件配置"""
    dir: Path = field(default_factory=lambda: ROOT_DIR / _env("UPLOAD_DIR", "backend/uploads"))
    max_size_mb: int = field(default_factory=lambda: _env_int("UPLOAD_MAX_SIZE_MB", 50))

    def __post_init__(self):
        if isinstance(self.dir, str):
            self.dir = Path(self.dir)
        self.dir.mkdir(parents=True, exist_ok=True)


@dataclass
class Settings:
    """EmbView 全局配置"""
    llm: LLMConfig = field(default_factory=LLMConfig)
    server: ServerConfig = field(default_factory=ServerConfig)
    cache: CacheConfig = field(default_factory=CacheConfig)
    upload: UploadConfig = field(default_factory=UploadConfig)
    root_dir: Path = ROOT_DIR
    backend_dir: Path = BACKEND_DIR


# 全局单例
settings = Settings()
