"""
芯片配置文件存储管理器
负责芯片配置文件的加载、保存、索引管理
与提取逻辑完全解耦，只做存储相关的事
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import List, Dict, Optional
from datetime import datetime

from app.models.chip_model import ChipDescription


class ChipStorage:
    def __init__(self, base_dir: str):
        self.base_dir = Path(base_dir)
        self.index_file = self.base_dir / ".index" / "chips.json"
        self.base_dir.mkdir(parents=True, exist_ok=True)
        self.index_file.parent.mkdir(parents=True, exist_ok=True)
        self._index = self._load_index()

    def _load_index(self) -> Dict:
        if self.index_file.exists():
            try:
                with open(self.index_file, "r", encoding="utf-8") as f:
                    return json.load(f)
            except Exception:
                return {}
        return {}

    def _save_index(self):
        with open(self.index_file, "w", encoding="utf-8") as f:
            json.dump(self._index, f, ensure_ascii=False, indent=2)

    def save(self, chip: ChipDescription) -> str:
        chip_id = self._make_chip_id(chip)
        chip_dir = self.base_dir / chip_id
        chip_dir.mkdir(parents=True, exist_ok=True)

        config_path = chip_dir / "chip.json"
        with open(config_path, "w", encoding="utf-8") as f:
            json.dump(chip.model_dump(), f, ensure_ascii=False, indent=2)

        self._index[chip_id] = {
            "name": chip.chip.name,
            "vendor": chip.chip.vendor,
            "family": chip.chip.family,
            "core": chip.chip.core,
            "peripheral_count": len(chip.peripherals),
            "register_count": sum(
                len(p.registers) for p in chip.peripherals.values()
            ),
            "confidence": chip.metadata.confidence,
            "source_file": chip.metadata.source_file,
            "extracted_at": datetime.now().isoformat(),
            "path": str(config_path.relative_to(self.base_dir)),
        }
        self._save_index()
        return chip_id

    def load(self, chip_id: str) -> Optional[ChipDescription]:
        chip_data = self._index.get(chip_id)
        if not chip_data:
            return None
        config_path = self.base_dir / chip_data["path"]
        if not config_path.exists():
            return None
        with open(config_path, "r", encoding="utf-8") as f:
            data = json.load(f)
        return ChipDescription(**data)

    def list_chips(self) -> List[Dict]:
        return list(self._index.values())

    def find_by_name(self, name: str) -> Optional[str]:
        for cid, info in self._index.items():
            if info.get("name", "").lower() == name.lower():
                return cid
        return None

    def delete(self, chip_id: str) -> bool:
        if chip_id not in self._index:
            return False
        import shutil
        chip_dir = self.base_dir / chip_id
        if chip_dir.exists():
            shutil.rmtree(chip_dir)
        del self._index[chip_id]
        self._save_index()
        return True

    def _make_chip_id(self, chip: ChipDescription) -> str:
        name = chip.chip.name.strip().lower().replace(" ", "_")
        ts = datetime.now().strftime("%Y%m%d_%H%M%S")
        return f"{name}_{ts}"

    def get_chip_dir(self, chip_id: str) -> Optional[Path]:
        if chip_id not in self._index:
            return None
        return self.base_dir / chip_id
