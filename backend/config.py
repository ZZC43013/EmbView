"""
EmbView 统一配置加载系统（V6 多 API 提供商 + 芯片文件管理）

支持三类 API 独立配置：
- LLM API（文本生成 / Agent 协调 / 关系分析）
- Embedding API（向量嵌入，默认本地 bge，可选在线）
- Translation API（PDF 手册翻译，可选独立提供商）

用法：
    from config import settings
    api_key = settings.llm.api_key
    embed_model = settings.embedding.model
    chip_dir = settings.chips.root
"""
from __future__ import annotations

import os
from pathlib import Path
from dataclasses import dataclass, field
from typing import List

from chip_naming import sanitize_chip_name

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


# ───────────────────────── LLM API 配置 ─────────────────────────

@dataclass
class LLMConfig:
    """LLM API 配置（文本生成 / Agent 协调 / 关系分析）"""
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

        # V6.1: custom provider 完全由用户定义，不做任何兜底
        if self.provider == "custom":
            # 不强制 base_url / model 的默认值，保留用户传入值（含空字符串）
            # 上层 API 应在保存时校验必填字段
            pass
        else:
            # 其他 provider 留空时回退到预置默认值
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
        """LLM 服务是否已配置（Ollama 不需要 API Key）。"""
        if self.provider.lower() == "ollama":
            return bool(self.base_url and self.model)
        return bool(self.api_key and self.model)


# ───────────────────────── Embedding API 配置 ─────────────────────────

@dataclass
class EmbeddingConfig:
    """嵌入 API 配置（向量嵌入，用于 RAG 检索）

    支持两种模式：
    - local: 本地 sentence-transformers 模型（默认 bge-small-zh-v1.5，无需 API Key）
    - api: 在线嵌入 API（OpenAI text-embedding-3-small 等，需要 API Key）
    """
    mode: str = field(default_factory=lambda: _env("EMBEDDING_MODE", "local"))
    # 本地模式参数（V6.4: 默认改为 BGE-M3，支持中英文跨语言检索）
    local_model: str = field(default_factory=lambda: _env("EMBEDDING_LOCAL_MODEL", "BAAI/bge-m3"))
    local_device: str = field(default_factory=lambda: _env("EMBEDDING_LOCAL_DEVICE", "auto"))
    # API 模式参数
    provider: str = field(default_factory=lambda: _env("EMBEDDING_PROVIDER", "openai"))
    api_key: str = field(default_factory=lambda: _env("EMBEDDING_API_KEY", ""))
    base_url: str = field(default_factory=lambda: _env("EMBEDDING_BASE_URL", ""))
    model: str = field(default_factory=lambda: _env("EMBEDDING_MODEL", "text-embedding-3-small"))
    # 通用参数
    dimension: int = field(default_factory=lambda: _env_int("EMBEDDING_DIMENSION", 0))
    # 复用 LLM 的 key（默认 True，避免重复配置）
    reuse_llm_key: bool = field(default_factory=lambda: _env_bool("EMBEDDING_REUSE_LLM_KEY", True))

    @property
    def effective_api_key(self) -> str:
        """实际使用的 API Key（若 reuse_llm_key 且自身 key 为空，则复用 LLM key）"""
        if self.api_key:
            return self.api_key
        if self.reuse_llm_key:
            return _env("LLM_API_KEY", "")
        return ""

    @property
    def effective_base_url(self) -> str:
        """实际使用的 base_url"""
        if self.base_url:
            return self.base_url
        if self.reuse_llm_key:
            return _env("LLM_BASE_URL", "")
        return ""

    @property
    def available(self) -> bool:
        """嵌入服务是否可用"""
        if self.mode == "local":
            return True  # 本地模式总是可用
        return bool(self.effective_api_key)

    @property
    def is_local(self) -> bool:
        return self.mode == "local"


# ───────────────────────── Translation API 配置 ─────────────────────────

@dataclass
class TranslationConfig:
    """翻译 API 配置（PDF 手册描述翻译 / 中文化）

    独立于 LLM 配置，可使用专门的翻译 API（如 DeepL、百度翻译），
    也可复用 LLM API 做翻译（默认），或使用本地离线翻译（V6.1 新增）。
    """
    mode: str = field(default_factory=lambda: _env("TRANSLATION_MODE", "llm"))
    # mode=llm 时复用 LLM 配置（无需单独填）
    # mode=api 时使用以下配置
    # mode=local 时使用本地 opus-mt 模型（V6.1 新增，零 API 成本）
    provider: str = field(default_factory=lambda: _env("TRANSLATION_PROVIDER", "baidu"))
    api_key: str = field(default_factory=lambda: _env("TRANSLATION_API_KEY", ""))
    api_secret: str = field(default_factory=lambda: _env("TRANSLATION_API_SECRET", ""))
    base_url: str = field(default_factory=lambda: _env("TRANSLATION_BASE_URL", ""))
    # 翻译目标语言
    target_lang: str = field(default_factory=lambda: _env("TRANSLATION_TARGET_LANG", "zh"))
    # 复用 LLM 的 key
    reuse_llm_key: bool = field(default_factory=lambda: _env_bool("TRANSLATION_REUSE_LLM_KEY", True))

    @property
    def available(self) -> bool:
        """翻译服务是否可用"""
        if self.mode == "llm":
            return True  # LLM 可用时自动可用
        if self.mode == "local":
            # 本地翻译：检查 transformers + torch 是否可用
            try:
                from llm.local_translator import is_available
                return is_available()
            except Exception:
                return False
        return bool(self.api_key)

    @property
    def effective_provider(self) -> str:
        """实际使用的 provider"""
        if self.mode == "llm":
            return "llm"
        if self.mode == "local":
            return "local"
        return self.provider


# ───────────────────────── 芯片文件管理配置 ─────────────────────────

@dataclass
class ChipsConfig:
    """芯片文件管理配置

    所有芯片数据统一放在 data/chips/{chip_name}/ 目录下：
    - rm.pdf          参考手册（寄存器/外设）
    - ds.pdf          数据手册（封装/引脚/电气参数）
    - registers.json  寄存器外设提取结果
    - pins.json       引脚封装提取结果
    - electrical.json 电气参数提取结果
    - manifest.json   芯片清单（记录所有文件状态、向量库状态、构建时间）
    - vectors/        ChromaDB 向量库（按芯片分库）
    """
    root: Path = field(default_factory=lambda: ROOT_DIR / _env("CHIPS_DIR", "data/chips"))

    def __post_init__(self):
        if isinstance(self.root, str):
            self.root = Path(self.root)
        self.root.mkdir(parents=True, exist_ok=True)

    def chip_dir(self, chip_name: str) -> Path:
        """获取芯片目录路径"""
        safe = sanitize_chip_name(chip_name)
        return self.root / safe

# 已知的 UI 后缀（来自 /api/samples 的 name 字段和上传流程）
# 在清洗芯片型号时剥离这些后缀，避免污染向量库目录名
_CHIP_UI_SUFFIXES = (
    " [PDF]",
    " [SVD]",
    " [DS]",
    " (上传)",
    " (上传芯片)",
    " [pdf]",
    " [svd]",
    " [ds]",
)


def clean_chip_name(name: str) -> str:
    """清洗芯片名：剥离 UI 后缀（如 [PDF]/[SVD]/(上传)），再做字符级清理

    用于 /api/chat、/api/agent/build 等入口，确保 chip_name 是纯型号
    （如 "STM32F103xx"），而非前端显示文本（如 "STM32F103xx [PDF]"）。
    """
    if not name:
        return ""
    cleaned = name.strip()
    # 反复剥离已知后缀（防止多个后缀叠加）
    changed = True
    while changed:
        changed = False
        for suffix in _CHIP_UI_SUFFIXES:
            if cleaned.endswith(suffix):
                cleaned = cleaned[: -len(suffix)].strip()
                changed = True
                break
    return cleaned


# ───────────────────────── 其他配置 ─────────────────────────

@dataclass
class ServerConfig:
    """服务器配置"""
    # 桌面应用默认只允许本机访问；需要局域网共享时由用户显式改为 0.0.0.0。
    host: str = field(default_factory=lambda: _env("SERVER_HOST", "127.0.0.1"))
    port: int = field(default_factory=lambda: _env_int("SERVER_PORT", 8000))
    debug: bool = field(default_factory=lambda: _env_bool("SERVER_DEBUG", False))
    cors_origins: List[str] = field(default_factory=lambda: [
        item.strip()
        for item in _env("CORS_ORIGINS", "").split(",")
        if item.strip()
    ])
    task_max_workers: int = field(default_factory=lambda: max(1, _env_int("TASK_MAX_WORKERS", 2)))
    task_ttl_seconds: int = field(default_factory=lambda: max(60, _env_int("TASK_TTL_SECONDS", 86400)))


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
class RerankConfig:
    """Rerank 精排配置（阶段 C：云 API / 本地轻量双模式）

    - off:   不启用精排（默认，兼容旧流程）
    - api:   公有云 rerank API（如 SiliconFlow /v1/rerank，无需显卡）
    - local: 本地轻量模型（bge-reranker-base / v2-m3，CUDA/CPU 自适应）
    """
    mode: str = field(default_factory=lambda: _env("RERANK_MODE", "off"))
    api_base: str = field(default_factory=lambda: _env("RERANK_API_BASE", "https://api.siliconflow.cn/v1"))
    api_key: str = field(default_factory=lambda: _env("RERANK_API_KEY", ""))
    api_model: str = field(default_factory=lambda: _env("RERANK_API_MODEL", "BAAI/bge-reranker-v2-m3"))
    local_model: str = field(default_factory=lambda: _env("RERANK_LOCAL_MODEL", "BAAI/bge-reranker-base"))
    local_device: str = field(default_factory=lambda: _env("RERANK_LOCAL_DEVICE", "auto"))
    top_n: int = field(default_factory=lambda: max(1, _env_int("RERANK_TOP_N", 5)))

    @property
    def available(self) -> bool:
        mode = (self.mode or "off").strip().lower()
        if mode == "api":
            return bool(self.api_key and self.api_model)
        if mode == "local":
            return bool(self.local_model)
        return False


@dataclass
class UploadConfig:
    """上传文件配置（保留用于临时上传缓冲，最终文件会移到 chips 目录）"""
    dir: Path = field(default_factory=lambda: ROOT_DIR / _env("UPLOAD_DIR", "backend/uploads"))
    max_size_mb: int = field(default_factory=lambda: _env_int("UPLOAD_MAX_SIZE_MB", 50))

    def __post_init__(self):
        if isinstance(self.dir, str):
            self.dir = Path(self.dir)
        self.dir.mkdir(parents=True, exist_ok=True)


@dataclass
class LogConfig:
    """日志系统配置"""
    dir: Path = field(default_factory=lambda: ROOT_DIR / _env("LOG_DIR", "backend/logs"))
    to_console: bool = field(default_factory=lambda: _env_bool("LOG_TO_CONSOLE", True))
    to_file: bool = field(default_factory=lambda: _env_bool("LOG_TO_FILE", True))
    console_level: str = field(default_factory=lambda: _env("LOG_CONSOLE_LEVEL", "INFO"))
    file_level: str = field(default_factory=lambda: _env("LOG_FILE_LEVEL", "DEBUG"))
    max_size_mb: int = field(default_factory=lambda: _env_int("LOG_MAX_SIZE_MB", 5))
    backup_count: int = field(default_factory=lambda: _env_int("LOG_BACKUP_COUNT", 5))
    enable_all_log: bool = field(default_factory=lambda: _env_bool("LOG_ENABLE_ALL_LOG", True))

    def __post_init__(self):
        if isinstance(self.dir, str):
            self.dir = Path(self.dir)
        self.dir.mkdir(parents=True, exist_ok=True)

    @property
    def console_level_value(self) -> int:
        return getattr(__import__('logging'), self.console_level.upper(), 20)

    @property
    def file_level_value(self) -> int:
        return getattr(__import__('logging'), self.file_level.upper(), 10)


@dataclass
class Settings:
    """EmbView 全局配置（V6）"""
    llm: LLMConfig = field(default_factory=LLMConfig)
    embedding: EmbeddingConfig = field(default_factory=EmbeddingConfig)
    translation: TranslationConfig = field(default_factory=TranslationConfig)
    rerank: RerankConfig = field(default_factory=RerankConfig)
    chips: ChipsConfig = field(default_factory=ChipsConfig)
    server: ServerConfig = field(default_factory=ServerConfig)
    cache: CacheConfig = field(default_factory=CacheConfig)
    upload: UploadConfig = field(default_factory=UploadConfig)
    log: LogConfig = field(default_factory=LogConfig)
    root_dir: Path = ROOT_DIR
    backend_dir: Path = BACKEND_DIR


# 全局单例
settings = Settings()
