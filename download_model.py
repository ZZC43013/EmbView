"""
手动下载 BAAI/bge-small-zh-v1.5 模型到本地目录

原因：huggingface_hub 1.23 的 HEAD 请求严格检查 X-Linked-Etag 头，
hf-mirror.com 不返回该头，导致 FileMetadataError。
解决方案：用 requests 直接下载文件，绕过 huggingface_hub 的元数据检查。
"""
import os
import sys
import requests
from pathlib import Path

# 模型文件列表（bge-small-zh-v1.5）
FILES = [
    "config.json",
    "config_sentence_transformers.json",
    "sentence_bert_config.json",
    "special_tokens_map.json",
    "tokenizer.json",
    "tokenizer_config.json",
    "vocab.txt",
    "1_Pooling/config.json",
    "modules.json",
    "pytorch_model.bin",  # ~95MB 主模型文件
]

# 镜像源（优先 hf-mirror，失败回退 huggingface）
MIRRORS = [
    "https://hf-mirror.com",
    "https://huggingface.co",
]

REPO = "BAAI/bge-small-zh-v1.5"
DEST = Path(__file__).parent / "backend" / "hf_models" / "bge-small-zh-v1.5"


def download_file(url: str, dest: Path, timeout: int = 60) -> bool:
    """下载单个文件"""
    dest.parent.mkdir(parents=True, exist_ok=True)
    try:
        with requests.get(url, stream=True, timeout=timeout, allow_redirects=True) as r:
            r.raise_for_status()
            total = int(r.headers.get("content-length", 0))
            written = 0
            with open(dest, "wb") as f:
                for chunk in r.iter_content(chunk_size=64 * 1024):
                    if chunk:
                        f.write(chunk)
                        written += len(chunk)
            size_mb = written / 1024 / 1024
            print(f"  OK: {dest.name} ({size_mb:.1f}MB)")
            return True
    except Exception as e:
        print(f"  FAIL: {dest.name} -> {type(e).__name__}: {str(e)[:100]}")
        return False


def main():
    print(f"下载 {REPO} 到 {DEST}")
    DEST.mkdir(parents=True, exist_ok=True)

    success = 0
    failed = []
    for fname in FILES:
        dest = DEST / fname
        if dest.exists() and dest.stat().st_size > 0:
            print(f"  SKIP (已存在): {fname} ({dest.stat().st_size / 1024:.1f}KB)")
            success += 1
            continue

        print(f"\n下载: {fname}")
        downloaded = False
        for mirror in MIRRORS:
            url = f"{mirror}/{REPO}/resolve/main/{fname}"
            print(f"  尝试: {mirror}")
            if download_file(url, dest):
                downloaded = True
                success += 1
                break
        if not downloaded:
            failed.append(fname)

    print("\n" + "=" * 50)
    print(f"完成: {success}/{len(FILES)} 成功")
    if failed:
        print(f"失败文件: {failed}")
        sys.exit(1)
    else:
        print(f"模型已保存到: {DEST}")
        print(f"\n使用方法：")
        print(f"  SentenceTransformer('{DEST}')  # 用本地路径加载")


if __name__ == "__main__":
    main()
