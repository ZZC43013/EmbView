"""
结构化测试结果记录器

每个测试用例独立记录，支持增量写入，保证测试中断也能保留已完成的记录。
"""
from __future__ import annotations

import json
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional


class TestLogger:
    """测试用例结果记录器

    用法：
        def test_something(test_logger):
            test_logger.start()
            # ... 测试逻辑 ...
            test_logger.record("actual", {"count": 5})
            test_logger.record("metrics", {"precision": 0.92})
            test_logger.passed()
    """

    def __init__(self, results_dir: Path, test_name: str, category: str = ""):
        self.results_dir = results_dir
        self.test_name = test_name
        self.category = category or self._infer_category(test_name)
        self.test_run_id = datetime.now().strftime("%Y%m%d_%H%M%S")
        self._data: Dict[str, Any] = {
            "test_run_id": self.test_run_id,
            "test_name": test_name,
            "category": self.category,
            "status": "running",
            "duration_ms": 0,
            "input": {},
            "expected": {},
            "actual": {},
            "metrics": {},
            "issues": [],
            "conclusion": "",
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "trace_id": str(uuid.uuid4())[:8],
        }
        self._start_time: Optional[float] = None
        self._flushed = False

    @staticmethod
    def _infer_category(test_name: str) -> str:
        """从测试名推断类别"""
        if "pdf" in test_name.lower() or "svd" in test_name.lower() or "extract" in test_name.lower():
            return "extraction"
        if "embed" in test_name.lower() or "retriev" in test_name.lower():
            return "embedding"
        if "rag" in test_name.lower() or "graph" in test_name.lower() or "kb" in test_name.lower():
            return "knowledge_base"
        return "unknown"

    def start(self) -> "TestLogger":
        """开始计时"""
        self._start_time = time.perf_counter()
        self._data["status"] = "running"
        return self

    def record(self, key: str, value: Any) -> "TestLogger":
        """记录任意字段"""
        if key in ("input", "expected", "actual", "metrics"):
            if isinstance(value, dict):
                self._data[key].update(value)
            else:
                self._data[key] = value
        elif key == "issues":
            if isinstance(value, list):
                self._data["issues"].extend(value)
            else:
                self._data["issues"].append(str(value))
        else:
            self._data[key] = value
        return self

    def set_input(self, **kwargs) -> "TestLogger":
        """记录输入参数"""
        self._data["input"].update(kwargs)
        return self

    def set_expected(self, **kwargs) -> "TestLogger":
        """记录期望输出"""
        self._data["expected"].update(kwargs)
        return self

    def set_actual(self, **kwargs) -> "TestLogger":
        """记录实际输出"""
        self._data["actual"].update(kwargs)
        return self

    def add_issue(self, issue: str) -> "TestLogger":
        """记录发现的问题"""
        self._data["issues"].append(issue)
        return self

    def set_conclusion(self, conclusion: str) -> "TestLogger":
        """设置测试结论"""
        self._data["conclusion"] = conclusion
        return self

    def _finalize_duration(self) -> None:
        if self._start_time is not None:
            self._data["duration_ms"] = int(
                (time.perf_counter() - self._start_time) * 1000
            )

    def passed(self, conclusion: str = "") -> None:
        """标记通过"""
        self._finalize_duration()
        self._data["status"] = "passed"
        if conclusion:
            self._data["conclusion"] = conclusion
        self.flush()

    def failed(self, conclusion: str = "", issues: Optional[List[str]] = None) -> None:
        """标记失败"""
        self._finalize_duration()
        self._data["status"] = "failed"
        if conclusion:
            self._data["conclusion"] = conclusion
        if issues:
            self._data["issues"].extend(issues)
        self.flush()

    def skipped(self, reason: str = "") -> None:
        """标记跳过"""
        self._finalize_duration()
        self._data["status"] = "skipped"
        self._data["conclusion"] = reason or "条件不满足，跳过"
        self.flush()

    def error(self, exception: Exception, conclusion: str = "") -> None:
        """标记错误（异常）"""
        self._finalize_duration()
        self._data["status"] = "error"
        self._data["issues"].append(f"异常: {type(exception).__name__}: {exception}")
        if conclusion:
            self._data["conclusion"] = conclusion
        self.flush()

    def flush(self) -> Path:
        """将结果写入磁盘，返回文件路径"""
        if self._flushed:
            return self._file_path

        date_dir = self.results_dir / datetime.now().strftime("%Y%m%d")
        date_dir.mkdir(parents=True, exist_ok=True)

        safe_name = self.test_name.replace("::", "_").replace("/", "_")
        self._file_path = date_dir / f"{safe_name}.json"

        with open(self._file_path, "w", encoding="utf-8") as f:
            json.dump(self._data, f, ensure_ascii=False, indent=2)

        self._flushed = True
        return self._file_path

    def to_dict(self) -> Dict[str, Any]:
        """获取当前数据字典（不写入磁盘）"""
        return dict(self._data)
