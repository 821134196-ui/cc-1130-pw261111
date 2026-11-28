"""命令行入口。

用法：
    python -m maintenance.cli                # 扰动场景，文本报告
    python -m maintenance.cli --scenario nominal
    python -m maintenance.cli --json
"""

from __future__ import annotations

import argparse

from .analyze import analyze, render_json, render_text
from .dataset import disturbed_scenario, nominal_scenario


def main() -> None:
    parser = argparse.ArgumentParser(description="当晚维护重排与穷举对照")
    parser.add_argument(
        "--scenario",
        choices=("disturbed", "nominal"),
        default="disturbed",
        help="disturbed=窗口缩短+人员不可用+关键设备下线；nominal=无扰动基线",
    )
    parser.add_argument("--json", action="store_true", help="输出机器可读 JSON")
    args = parser.parse_args()

    scenario = nominal_scenario() if args.scenario == "nominal" \
        else disturbed_scenario()
    result = analyze(scenario)
    print(render_json(result) if args.json else render_text(result))


if __name__ == "__main__":
    main()
