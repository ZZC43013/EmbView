"""本地离线翻译器（基于 Helsinki-NLP/opus-mt）

特性：
- 零新增依赖：复用已安装的 transformers + torch（CUDA 加速）
- 中英双向翻译：opus-mt-en-zh / opus-mt-zh-en
- 模块级模型缓存：首次加载约 3-5 秒，后续走缓存
- 鸭子类型兼容 ReliableLLM：实现 chat_json() 接口，可直接传入 translate_descriptions()

模型路径：
    data/models/opus-mt-en-zh/   英→中模型（~300MB）
    data/models/opus-mt-zh-en/   中→英模型（~300MB）

首次使用会自动从 HuggingFace 下载（建议用 hf-mirror.com 镜像）。
下载完成后完全离线可用。
"""
from __future__ import annotations

import os
from pathlib import Path
from typing import List, Optional

# 日志（懒导入）
_log = None
def _get_log():
    global _log
    if _log is None:
        try:
            from logger import get_logger
            _log = get_logger('llm', 'local_translator')
        except Exception:
            import logging
            _log = logging.getLogger('embview.llm.local_translator')
    return _log


# 默认模型名
DEFAULT_MODELS = {
    ("en", "zh"): "Helsinki-NLP/opus-mt-en-zh",
    ("zh", "en"): "Helsinki-NLP/opus-mt-zh-en",
}

# 本地模型根目录：data/models/{model_name}/
def _get_local_models_root() -> Path:
    try:
        from config import settings
        return settings.root_dir / "data" / "models"
    except Exception:
        return Path(__file__).resolve().parent.parent.parent / "data" / "models"


def _resolve_model_path(model_name: str) -> str:
    """解析模型路径：本地存在则用本地路径，否则用模型名（让 transformers 自动下载）"""
    local_root = _get_local_models_root()
    local_dir = local_root / model_name.split("/")[-1]
    # 检查本地是否存在（至少有 config.json）
    if (local_dir / "config.json").exists():
        return str(local_dir)
    return model_name


def _download_model_files(model_name: str, local_dir: Path,
                          mirror: str = "https://hf-mirror.com") -> bool:
    """用 requests 直接下载模型文件到本地目录

    绕过 huggingface_hub 的缓存机制（1.23+ 版本在 hf-mirror.com 上 HEAD 请求验证失败）。
    参考项目已有的 bge-small-zh-v1.5 下载方式。

    Args:
        model_name: HF 模型名（如 Helsinki-NLP/opus-mt-en-zh）
        local_dir: 本地保存目录
        mirror: HF 镜像站

    Returns:
        True 成功
    """
    import requests

    local_dir.mkdir(parents=True, exist_ok=True)

    # opus-mt 模型所需文件列表
    files_to_download = [
        "config.json",
        "source.spm",
        "target.spm",
        "tokenizer_config.json",
        "vocab.json",
        "pytorch_model.bin",  # 主模型权重（~300MB）
    ]

    base_url = f"{mirror}/{model_name}/resolve/main"

    for filename in files_to_download:
        url = f"{base_url}/{filename}"
        dest = local_dir / filename

        # V6.1: 检查文件大小完整性（之前下载可能被中断导致文件损坏）
        expected_size = 0
        try:
            head_r = requests.head(url, timeout=30, allow_redirects=True)
            expected_size = int(head_r.headers.get('Content-Length', 0))
        except Exception:
            pass

        if dest.exists() and dest.stat().st_size > 0:
            actual_size = dest.stat().st_size
            if expected_size > 0 and actual_size != expected_size:
                _get_log().warning("%s 大小不匹配 (期望 %d, 实际 %d)，重新下载",
                                   filename, expected_size, actual_size)
                dest.unlink()
            else:
                _get_log().info("已存在且完整，跳过: %s (%d bytes)", filename, actual_size)
                continue

        _get_log().info("下载 %s (期望 %.1f MB)...", filename, expected_size / 1024 / 1024)
        # V6.1: 添加重试机制（大文件下载可能因网络波动失败）
        max_retries = 3
        for attempt in range(max_retries):
            try:
                r = requests.get(url, stream=True, timeout=120)
                r.raise_for_status()
                with open(dest, 'wb') as f:
                    for chunk in r.iter_content(chunk_size=65536):  # 64KB chunks
                        if chunk:
                            f.write(chunk)
                # 校验大小
                actual_size = dest.stat().st_size
                if expected_size > 0 and actual_size != expected_size:
                    raise IOError(f"大小不匹配 (期望 {expected_size}, 实际 {actual_size})")
                _get_log().info("下载完成: %s (%.1f MB)",
                                filename, actual_size / 1024 / 1024)
                break
            except Exception as e:
                _get_log().warning("下载 %s 第 %d 次失败: %s", filename, attempt + 1, e)
                if dest.exists():
                    dest.unlink()
                if attempt == max_retries - 1:
                    if filename in ("config.json", "pytorch_model.bin", "source.spm", "target.spm"):
                        return False
                    _get_log().warning("非关键文件 %s 下载失败，跳过", filename)

    _get_log().info("模型 %s 下载完成 → %s", model_name, local_dir)
    return True


def _auto_device() -> str:
    """自动检测设备：有 CUDA 用 CUDA，否则 CPU"""
    try:
        import torch
        if torch.cuda.is_available():
            return "cuda"
    except ImportError:
        pass
    return "cpu"


# 模型缓存：{(src, tgt): (tokenizer, model, device)}
_model_cache: dict = {}


def _load_model(src_lang: str, tgt_lang: str):
    """加载翻译模型（带缓存）

    Returns:
        (tokenizer, model, device)
    """
    key = (src_lang, tgt_lang)
    if key in _model_cache:
        return _model_cache[key]

    model_name = DEFAULT_MODELS.get(key)
    if not model_name:
        raise ValueError(f"不支持的语言对: {src_lang} → {tgt_lang}（仅支持 en↔zh）")

    model_path = _resolve_model_path(model_name)
    device = _auto_device()

    _get_log().info("加载本地翻译模型 %s (%s → %s, device=%s)...",
                    model_path, src_lang, tgt_lang, device)

    # V6.1: Windows 中文路径兼容
    # sentencepiece 的 C++ 库不支持 Unicode 路径（如 d:\桌面\...），
    # 会报 "NOT_FOUND: source.spm: No such file or directory"。
    # 解决方案：如果路径含非 ASCII 字符，复制到 %TEMP% 下的 ASCII 路径。
    actual_path = model_path
    try:
        model_path.encode('ascii')
    except UnicodeEncodeError:
        # 路径含非 ASCII 字符，复制到临时目录
        import tempfile
        import shutil
        tmp_root = Path(tempfile.gettempdir()) / "embview_models"
        tmp_dir = tmp_root / Path(model_path).name

        # V6.1: 检查临时目录文件是否完整（与源目录大小对比），不完整则重新复制
        src_dir = Path(model_path)
        need_copy = False
        if not tmp_dir.exists():
            need_copy = True
        else:
            for src_file in src_dir.iterdir():
                if src_file.is_file():
                    tmp_file = tmp_dir / src_file.name
                    if not tmp_file.exists() or tmp_file.stat().st_size != src_file.stat().st_size:
                        need_copy = True
                        break

        if need_copy:
            tmp_dir.mkdir(parents=True, exist_ok=True)
            # 清空旧文件
            for old in tmp_dir.iterdir():
                if old.is_file():
                    old.unlink()
            for f in src_dir.iterdir():
                if f.is_file():
                    shutil.copy2(str(f), str(tmp_dir / f.name))
            _get_log().info("模型已复制到 ASCII 临时路径: %s", tmp_dir)
        actual_path = str(tmp_dir)

    # opus-mt 基于 Marian 架构，必须用 MarianTokenizer（AutoTokenizer 不识别 MarianConfig）
    from transformers import MarianTokenizer, MarianMTModel
    tokenizer = MarianTokenizer.from_pretrained(actual_path)
    model = MarianMTModel.from_pretrained(actual_path)
    model.to(device)
    model.eval()

    _get_log().info("翻译模型加载完成: %s", model_name)
    _model_cache[key] = (tokenizer, model, device)
    return _model_cache[key]


def translate_batch(
    texts: List[str],
    src_lang: str = "en",
    tgt_lang: str = "zh",
    batch_size: int = 32,
) -> List[str]:
    """批量翻译文本

    Args:
        texts: 待翻译文本列表
        src_lang: 源语言代码（en/zh）
        tgt_lang: 目标语言代码（en/zh）
        batch_size: 每批大小（4060 GPU 建议 32）

    Returns:
        翻译结果列表（与输入等长）
    """
    if not texts:
        return []

    tokenizer, model, device = _load_model(src_lang, tgt_lang)

    results: List[str] = []
    import torch

    for i in range(0, len(texts), batch_size):
        batch = texts[i:i + batch_size]
        # 跳过空字符串
        non_empty_idx = [j for j, t in enumerate(batch) if t and t.strip()]
        if not non_empty_idx:
            results.extend([""] * len(batch))
            continue

        non_empty_texts = [batch[j] for j in non_empty_idx]

        try:
            inputs = tokenizer(
                non_empty_texts,
                return_tensors="pt",
                padding=True,
                truncation=True,
                max_length=512,
            ).to(device)

            with torch.no_grad():
                # opus-mt 不需要 forced_bos_token_id（单语言对模型）
                outputs = model.generate(
                    **inputs,
                    max_length=512,
                    num_beams=4,
                    early_stopping=True,
                )

            translated = tokenizer.batch_decode(
                outputs, skip_special_tokens=True
            )
        except Exception as e:
            _get_log().error("翻译批次 %d 失败: %s，回退原文", i // batch_size, e, exc_info=True)
            translated = list(non_empty_texts)

        # 重建完整批次（空字符串位置保留空）
        batch_results = [""] * len(batch)
        for k, idx in enumerate(non_empty_idx):
            batch_results[idx] = translated[k] if k < len(translated) else ""
        results.extend(batch_results)

    return results


def is_available() -> bool:
    """检查本地翻译是否可用（transformers + torch 已安装）"""
    try:
        import transformers  # noqa: F401
        import torch  # noqa: F401
        return True
    except ImportError:
        return False


def get_model_status() -> dict:
    """获取模型下载状态（供前端显示）"""
    root = _get_local_models_root()
    status = {}
    for (src, tgt), model_name in DEFAULT_MODELS.items():
        local_dir = root / model_name.split("/")[-1]
        config_exists = (local_dir / "config.json").exists()
        # 检查是否有模型权重文件
        weights_exist = (
            (local_dir / "pytorch_model.bin").exists() or
            (local_dir / "model.safetensors").exists()
        )
        status[f"{src}->{tgt}"] = {
            "model_name": model_name,
            "local_path": str(local_dir),
            "downloaded": config_exists and weights_exist,
            "config_exists": config_exists,
            "weights_exist": weights_exist,
        }
    return status


class LocalTranslator:
    """本地翻译器（鸭子类型兼容 ReliableLLM）

    实现 chat_json() 接口，可直接传入 svd_converter.translate_descriptions()。
    内部将 LLM 的 JSON 翻译协议转换为本地 opus-mt 批量翻译。

    用法：
        translator = LocalTranslator(target_lang="zh")
        translate_descriptions(doc, llm=translator)
    """

    def __init__(self, target_lang: str = "zh", src_lang: str = "en"):
        self.target_lang = target_lang
        self.src_lang = src_lang

    def chat_json(
        self,
        system_prompt: str = "",
        user_prompt: str = "",
        temperature: float = 0.1,
        **kwargs,
    ) -> dict:
        """模拟 ReliableLLM.chat_json 接口

        从 user_prompt 中解析编号的英文文本，调用 opus-mt 批量翻译，
        返回 {"translations": [...]} 格式（与 _llm_batch_translate 期望一致）。
        """
        import re

        # 从 user_prompt 提取编号文本（格式：'1. xxx\n2. xxx'）
        # 兼容 _llm_batch_translate 的 prompt 格式
        lines = user_prompt.split("\n")
        en_texts: List[str] = []
        pattern = re.compile(r'^\s*(\d+)\s*[.、]\s*(.+)$')
        for line in lines:
            m = pattern.match(line.strip())
            if m:
                en_texts.append(m.group(2).strip())

        if not en_texts:
            return {"translations": []}

        # 检查目标语言方向
        if self.target_lang == "zh":
            src, tgt = "en", "zh"
        elif self.target_lang == "en":
            src, tgt = "zh", "en"
        else:
            # 其他语言对暂不支持，回退返回原文
            _get_log().warning("本地翻译不支持目标语言 %s，仅支持 zh/en", self.target_lang)
            return {"translations": en_texts}

        try:
            zh_texts = translate_batch(en_texts, src_lang=src, tgt_lang=tgt)
            return {"translations": zh_texts}
        except Exception as e:
            _get_log().error("本地翻译失败: %s，回退原文", e, exc_info=True)
            return {"translations": en_texts}

    def is_available(self) -> bool:
        return is_available()
