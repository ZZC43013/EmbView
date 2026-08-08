"""验证硅基流动嵌入 API 可用性"""
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT / "backend"))

from config import settings

print("=== 嵌入配置加载验证 ===")
emb = settings.embedding
print(f"  mode: {emb.mode}")
print(f"  provider: {emb.provider}")
print(f"  model: {emb.model}")
print(f"  base_url: {emb.effective_base_url}")
print(f"  api_key: {emb.effective_api_key[:12]}...{emb.effective_api_key[-4:]}")
print(f"  is_local: {emb.is_local}")
print(f"  available: {emb.available}")

if not emb.available:
    print("\n[FAIL] 嵌入服务不可用")
    sys.exit(1)

print("\n=== 创建嵌入函数 ===")
from rag.chroma_retriever import create_embedding_function

ef = create_embedding_function()
print(f"  类型: {type(ef).__name__}")

if emb.is_local:
    print("\n[SKIP] 当前为本地模式，跳过 API 调用验证")
    print("  （如需测试云端 API，请在 .env.local 设置 EMBEDDING_MODE=api）")
    sys.exit(0)

print("\n=== 调用硅基流动嵌入 API ===")
test_texts = [
    "GPIOA 端口配置寄存器",
    "USART1 波特率配置",
    "ADC 模数转换器采样时间",
]

try:
    result = ef(test_texts)
    print(f"  输入: {len(test_texts)} 条文本")
    print(f"  输出: {len(result)} 个向量")
    print(f"  维度: {len(result[0])}")

    import numpy as np
    v1 = np.array(result[0])
    v2 = np.array(result[1])
    sim = float(np.dot(v1, v2) / (np.linalg.norm(v1) * np.linalg.norm(v2)))
    print(f"  GPIOA vs USART1 相似度: {sim:.4f}")

    v3 = np.array(result[2])
    sim2 = float(np.dot(v1, v3) / (np.linalg.norm(v1) * np.linalg.norm(v3)))
    print(f"  GPIOA vs ADC 相似度: {sim2:.4f}")

    print("\n[PASS] 硅基流动嵌入 API 调用成功")
except Exception as e:
    print(f"\n[FAIL] API 调用失败: {e}")
    import traceback
    traceback.print_exc()
    sys.exit(1)
