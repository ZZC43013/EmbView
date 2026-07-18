"""
芯片文件管理器（V6）

统一管理 data/chips/{chip_name}/ 目录结构，提供：
- 文件 CRUD（RM/DS PDF、寄存器/引脚/电气 JSON）
- manifest.json 读写（记录文件状态、向量库状态、构建时间）
- 芯片列表、芯片完备性检查
- 向量库目录管理（每芯片独立 vectors/ 子目录）
- 旧路径兼容（data/samples/、data/datasheets/、backend/uploads/）

目录结构：
    data/chips/{STM32F103xx}/
        manifest.json      芯片清单（元数据中枢）
        rm.pdf             参考手册
        ds.pdf             数据手册
        registers.json     寄存器外设提取结果
        pins.json          引脚封装提取结果
        electrical.json    电气参数提取结果
        vectors/           ChromaDB 向量库（按芯片分库）
"""
from __future__ import annotations

import json
import time
from pathlib import Path
from typing import List, Dict, Any, Optional, Tuple

# 日志（懒导入）
_log = None
def _get_log():
    global _log
    if _log is None:
        try:
            from logger import get_logger
            _log = get_logger('system', 'chip_manager')
        except Exception:
            import logging
            _log = logging.getLogger('embview.chip_manager')
    return _log


# 芯片目录下各文件的标识与默认文件名
CHIP_FILES = {
    "rm_pdf":             {"filename": "rm.pdf",             "label": "参考手册 RM",   "required": False},
    "ds_pdf":             {"filename": "ds.pdf",             "label": "数据手册 DS",   "required": False},
    "registers_json":     {"filename": "registers.json",     "label": "寄存器外设",    "required": False},
    "registers_svd_json": {"filename": "registers_svd.json", "label": "寄存器外设(SVD)", "required": False},
    "registers_pdf_json": {"filename": "registers_pdf.json", "label": "寄存器外设(PDF)", "required": False},
    "pins_json":          {"filename": "pins.json",          "label": "引脚封装",      "required": False},
    "electrical_json":    {"filename": "electrical.json",    "label": "电气参数",      "required": False},
}

# 向量库子目录名
VECTORS_SUBDIR = "vectors"


class ChipFileManager:
    """芯片文件管理器"""

    def __init__(self, chips_root: Path):
        self.root = Path(chips_root)
        self.root.mkdir(parents=True, exist_ok=True)

    # ---------- 芯片目录 ----------

    def chip_dir(self, chip_name: str) -> Path:
        """获取芯片目录路径（不创建）"""
        return self.root / _sanitize_chip_name(chip_name)

    def ensure_chip_dir(self, chip_name: str) -> Path:
        """确保芯片目录存在并返回路径"""
        d = self.chip_dir(chip_name)
        d.mkdir(parents=True, exist_ok=True)
        return d

    def vectors_dir(self, chip_name: str) -> Path:
        """获取芯片向量库目录路径（不创建）"""
        return self.chip_dir(chip_name) / VECTORS_SUBDIR

    def ensure_vectors_dir(self, chip_name: str) -> Path:
        """确保芯片向量库目录存在"""
        d = self.vectors_dir(chip_name)
        d.mkdir(parents=True, exist_ok=True)
        return d

    def list_chips(self) -> List[str]:
        """列出所有芯片目录名（按字母排序）"""
        if not self.root.exists():
            return []
        return sorted([
            d.name for d in self.root.iterdir()
            if d.is_dir() and not d.name.startswith('.') and d.name != VECTORS_SUBDIR
        ])

    def chip_exists(self, chip_name: str) -> bool:
        return self.chip_dir(chip_name).exists()

    def delete_chip(self, chip_name: str) -> bool:
        """删除芯片整个目录（包括向量库）"""
        import shutil
        d = self.chip_dir(chip_name)
        if not d.exists():
            return False
        try:
            shutil.rmtree(d)
            _get_log().info("已删除芯片目录: %s", chip_name)
            return True
        except Exception as e:
            _get_log().error("删除芯片目录失败 %s: %s", chip_name, e, exc_info=True)
            return False

    # ---------- 文件 CRUD ----------

    def get_file_path(self, chip_name: str, file_key: str) -> Path:
        """获取芯片某文件的完整路径（不保证存在）"""
        info = CHIP_FILES.get(file_key)
        if not info:
            raise ValueError(f"未知文件类型: {file_key}")
        return self.chip_dir(chip_name) / info["filename"]

    def has_file(self, chip_name: str, file_key: str) -> bool:
        """检查芯片是否拥有某文件"""
        return self.get_file_path(chip_name, file_key).exists()

    def save_file(self, chip_name: str, file_key: str, source_path: Path, move: bool = False) -> Path:
        """保存文件到芯片目录

        Args:
            chip_name: 芯片名
            file_key: 文件标识（rm_pdf/ds_pdf/registers_json/...）
            source_path: 源文件路径
            move: True=移动, False=复制

        Returns:
            保存后的完整路径
        """
        import shutil
        self.ensure_chip_dir(chip_name)
        dest = self.get_file_path(chip_name, file_key)
        if move:
            shutil.move(str(source_path), str(dest))
        else:
            shutil.copy2(str(source_path), str(dest))
        _get_log().info("保存文件 %s → %s/%s", source_path.name, chip_name, dest.name)
        return dest

    def save_file_bytes(self, chip_name: str, file_key: str, data: bytes) -> Path:
        """保存字节数据到芯片目录"""
        self.ensure_chip_dir(chip_name)
        dest = self.get_file_path(chip_name, file_key)
        dest.write_bytes(data)
        _get_log().info("保存字节数据 → %s/%s", chip_name, dest.name)
        return dest

    def save_json(self, chip_name: str, file_key: str, data: Any) -> Path:
        """保存 JSON 数据到芯片目录"""
        self.ensure_chip_dir(chip_name)
        dest = self.get_file_path(chip_name, file_key)
        with open(dest, 'w', encoding='utf-8') as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
        _get_log().info("保存 JSON → %s/%s", chip_name, dest.name)
        return dest

    def load_json(self, chip_name: str, file_key: str) -> Optional[Any]:
        """加载芯片 JSON 文件"""
        p = self.get_file_path(chip_name, file_key)
        if not p.exists():
            return None
        try:
            with open(p, 'r', encoding='utf-8') as f:
                return json.load(f)
        except Exception as e:
            _get_log().error("加载 JSON 失败 %s: %s", p, e, exc_info=True)
            return None

    def delete_file(self, chip_name: str, file_key: str) -> bool:
        """删除芯片某文件"""
        p = self.get_file_path(chip_name, file_key)
        if not p.exists():
            return False
        try:
            p.unlink()
            return True
        except Exception:
            return False

    # ---------- 文件状态汇总 ----------

    def get_file_status(self, chip_name: str) -> Dict[str, Dict[str, Any]]:
        """获取芯片所有文件的状态"""
        status = {}
        for key, info in CHIP_FILES.items():
            p = self.get_file_path(chip_name, key)
            stat = {
                "exists": p.exists(),
                "filename": info["filename"],
                "label": info["label"],
                "required": info["required"],
                "size": 0,
                "modified": None,
            }
            if p.exists():
                st = p.stat()
                stat["size"] = st.st_size
                stat["modified"] = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(st.st_mtime))
            status[key] = stat
        return status

    def get_chip_completeness(self, chip_name: str) -> Dict[str, Any]:
        """获取芯片文件完备性

        Returns:
            {
                "rm_pdf": bool,
                "ds_pdf": bool,
                "registers_json": bool,
                "pins_json": bool,
                "electrical_json": bool,
                "vectors_built": bool,
                "completeness_score": float,  # 0-1
                "missing": [...],
            }
        """
        status = self.get_file_status(chip_name)
        vectors_dir = self.vectors_dir(chip_name)
        vectors_built = vectors_dir.exists() and any(vectors_dir.iterdir()) if vectors_dir.exists() else False

        present = {k: s["exists"] for k, s in status.items()}
        missing = [k for k, v in present.items() if not v]
        # 完备度 = 已有文件数 / 总文件数
        total = len(CHIP_FILES)
        score = (total - len(missing)) / total if total > 0 else 0.0

        return {
            **present,
            "vectors_built": vectors_built,
            "completeness_score": score,
            "missing": missing,
        }

    # ---------- manifest.json ----------

    def get_manifest_path(self, chip_name: str) -> Path:
        return self.chip_dir(chip_name) / "manifest.json"

    def load_manifest(self, chip_name: str) -> Dict[str, Any]:
        """加载芯片 manifest（不存在则返回空结构）"""
        p = self.get_manifest_path(chip_name)
        if not p.exists():
            return self._empty_manifest(chip_name)
        try:
            with open(p, 'r', encoding='utf-8') as f:
                return json.load(f)
        except Exception:
            return self._empty_manifest(chip_name)

    def save_manifest(self, chip_name: str, manifest: Dict[str, Any]) -> bool:
        """保存芯片 manifest"""
        self.ensure_chip_dir(chip_name)
        p = self.get_manifest_path(chip_name)
        try:
            manifest["chip_name"] = chip_name
            manifest["updated_at"] = time.strftime("%Y-%m-%d %H:%M:%S")
            with open(p, 'w', encoding='utf-8') as f:
                json.dump(manifest, f, ensure_ascii=False, indent=2)
            return True
        except Exception as e:
            _get_log().error("保存 manifest 失败 %s: %s", chip_name, e, exc_info=True)
            return False

    def update_manifest(self, chip_name: str, updates: Dict[str, Any]) -> bool:
        """增量更新 manifest（合并 updates）"""
        manifest = self.load_manifest(chip_name)
        manifest.update(updates)
        return self.save_manifest(chip_name, manifest)

    def _empty_manifest(self, chip_name: str) -> Dict[str, Any]:
        return {
            "chip_name": chip_name,
            "created_at": time.strftime("%Y-%m-%d %H:%M:%S"),
            "updated_at": time.strftime("%Y-%m-%d %H:%M:%S"),
            "device_info": {},
            "vectors": {
                "built": False,
                "pdf_chunks": 0,
                "json_chunks": 0,
                "embedding_model": "",
                "built_at": None,
            },
            "extraction_history": [],
        }

    # ---------- 向量库状态 ----------

    def mark_vectors_built(self, chip_name: str, pdf_chunks: int, json_chunks: int,
                           embedding_model: str):
        """标记向量库已构建"""
        self.update_manifest(chip_name, {
            "vectors": {
                "built": True,
                "pdf_chunks": pdf_chunks,
                "json_chunks": json_chunks,
                "embedding_model": embedding_model,
                "built_at": time.strftime("%Y-%m-%d %H:%M:%S"),
            }
        })

    def mark_vectors_cleared(self, chip_name: str):
        """标记向量库已清除"""
        self.update_manifest(chip_name, {
            "vectors": {
                "built": False,
                "pdf_chunks": 0,
                "json_chunks": 0,
                "embedding_model": "",
                "built_at": None,
            }
        })

    def clear_vectors(self, chip_name: str) -> bool:
        """清除芯片向量库"""
        import shutil
        d = self.vectors_dir(chip_name)
        if d.exists():
            try:
                shutil.rmtree(d)
                self.mark_vectors_cleared(chip_name)
                _get_log().info("已清除向量库: %s", chip_name)
                return True
            except Exception as e:
                _get_log().error("清除向量库失败 %s: %s", chip_name, e, exc_info=True)
                return False
        return True


def _sanitize_chip_name(name: str) -> str:
    """清理芯片名为安全的目录名（纯字符串操作，无正则）"""
    if not name:
        return "unknown"
    safe = []
    for ch in name:
        if ch.isalnum() or ch in '_.-':
            safe.append(ch)
        else:
            safe.append('_')
    return ''.join(safe).strip('_') or "unknown"
