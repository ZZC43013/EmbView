"""运行时环境检测公共函数。"""
from __future__ import annotations


def auto_torch_device() -> str:
    """优先选择 CUDA，不可用时回退 CPU。"""
    try:
        import torch
        return "cuda" if torch.cuda.is_available() else "cpu"
    except ImportError:
        return "cpu"
