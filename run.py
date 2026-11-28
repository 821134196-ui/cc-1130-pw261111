#!/usr/bin/env python3
"""仓库根入口，兼容 `python3 -I run.py ...`（隔离模式不读 PYTHONPATH/cwd）。

    python3 -I run.py                 # 扰动场景文本报告
    python3 -I run.py --scenario nominal
    python3 -I run.py --json
    python3 -I run.py test            # 运行全部单元测试
"""

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))

from maintenance.cli import main as cli_main  # noqa: E402


def run_tests() -> int:
    loader = unittest.TestLoader()
    suite = loader.discover(str(ROOT / "tests"))
    result = unittest.TextTestRunner(verbosity=2).run(suite)
    return 0 if result.wasSuccessful() else 1


if __name__ == "__main__":
    if len(sys.argv) > 1 and sys.argv[1] == "test":
        sys.exit(run_tests())
    cli_main()
