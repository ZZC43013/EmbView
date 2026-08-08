from __future__ import annotations

import sys
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
BACKEND = ROOT / "backend"
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

from chip_file_manager import _sanitize_chip_name
from chip_naming import sanitize_chip_name


class CodeCleanupTests(unittest.TestCase):
    def test_legacy_chip_sanitizer_alias_uses_shared_implementation(self):
        samples = ["STM32F103xx", "STM32 F103/测试", "", "___"]
        for sample in samples:
            self.assertEqual(_sanitize_chip_name(sample), sanitize_chip_name(sample))


if __name__ == "__main__":
    unittest.main()
