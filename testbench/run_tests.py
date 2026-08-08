#!/usr/bin/env python3
"""
EmbView 统一测试入口

支持按类别运行、生成报告、归档结果。

用法：
    python testbench/run_tests.py                          # 运行全部测试
    python testbench/run_tests.py --category extraction    # 仅提取测试
    python testbench/run_tests.py --with-llm               # 包含 LLM 测试
    python testbench/run_tests.py --report report.md       # 生成 Markdown 报告
"""
from __future__ import annotations

import argparse
import json
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path
from typing import List, Optional

TESTBENCH_DIR = Path(__file__).resolve().parent
RESULTS_DIR = TESTBENCH_DIR / "results"


def ensure_dir(path: Path) -> Path:
    path.mkdir(parents=True, exist_ok=True)
    return path


def run_pytest(
    category: Optional[str],
    with_llm: bool,
    verbose: bool,
    extra_args: List[str],
) -> subprocess.CompletedProcess:
    """调用 pytest 执行测试"""
    cmd = [sys.executable, "-m", "pytest"]

    if category:
        cmd += ["-m", category]
    else:
        cmd += [str(TESTBENCH_DIR)]

    if with_llm:
        cmd += ["--with-llm"]

    if verbose:
        cmd += ["-v", "--tb=short"]
    else:
        cmd += ["--tb=line"]

    cmd += extra_args

    print(f"执行: {' '.join(cmd)}")
    print("-" * 60)

    return subprocess.run(cmd, cwd=TESTBENCH_DIR.parent)


def collect_results(results_dir: Path) -> List[dict]:
    """收集最近一次测试的结果 JSON"""
    results = []
    if not results_dir.exists():
        return results

    # 找最新的日期目录
    date_dirs = sorted([d for d in results_dir.iterdir() if d.is_dir()], reverse=True)
    if not date_dirs:
        return results

    latest = date_dirs[0]
    for f in latest.glob("*.json"):
        try:
            with open(f, "r", encoding="utf-8") as fp:
                data = json.load(fp)
                if isinstance(data, list):
                    results.extend(data)
                elif isinstance(data, dict):
                    results.append(data)
        except Exception:
            continue

    return results


def generate_report(results: List[dict], output_path: Path) -> None:
    """生成 Markdown 测试报告"""
    lines = [
        "# EmbView 测试报告",
        f"",
        f"生成时间: {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}",
        f"测试用例数: {len(results)}",
        "",
        "## 汇总",
        "",
    ]

    status_counts = {"passed": 0, "failed": 0, "skipped": 0, "error": 0}
    for r in results:
        status_counts[r.get("status", "unknown")] = status_counts.get(r.get("status", "unknown"), 0) + 1

    lines.append(f"- 通过: {status_counts['passed']}")
    lines.append(f"- 失败: {status_counts['failed']}")
    lines.append(f"- 跳过: {status_counts['skipped']}")
    lines.append(f"- 错误: {status_counts['error']}")
    lines.append("")

    total = sum(status_counts.values())
    pass_rate = status_counts["passed"] / total * 100 if total else 0
    lines.append(f"**通过率: {pass_rate:.1f}%**")
    lines.append("")

    # 分类统计
    categories = {}
    for r in results:
        cat = r.get("category", "unknown")
        categories.setdefault(cat, []).append(r)

    lines.append("## 按类别统计")
    lines.append("")
    for cat, items in sorted(categories.items()):
        passed = sum(1 for i in items if i.get("status") == "passed")
        lines.append(f"- {cat}: {passed}/{len(items)} 通过")
    lines.append("")

    # 失败的用例详情
    failed = [r for r in results if r.get("status") in ("failed", "error")]
    if failed:
        lines.append("## 失败用例")
        lines.append("")
        for r in failed:
            lines.append(f"### {r.get('test_name', 'unknown')}")
            lines.append(f"- 类别: {r.get('category', 'unknown')}")
            lines.append(f"- 状态: {r.get('status', 'unknown')}")
            lines.append(f"- 耗时: {r.get('duration_ms', 0)}ms")
            if r.get("issues"):
                lines.append("- 问题:")
                for issue in r["issues"]:
                    lines.append(f"  - {issue}")
            if r.get("conclusion"):
                lines.append(f"- 结论: {r['conclusion']}")
            lines.append("")

    # 结论
    lines.append("## 总体结论")
    lines.append("")
    if pass_rate >= 95:
        lines.append("所有核心模块运行正常，未发现严重问题。")
    elif pass_rate >= 80:
        lines.append("大部分测试通过，存在少量已知问题需关注。")
    else:
        lines.append("大量测试失败，建议优先排查核心模块。")
    lines.append("")

    output_path.write_text("\n".join(lines), encoding="utf-8")
    print(f"报告已保存: {output_path}")


def main():
    parser = argparse.ArgumentParser(description="EmbView 测试台")
    parser.add_argument(
        "--category",
        choices=["extraction", "embedding", "knowledge_base"],
        help="仅运行指定类别的测试",
    )
    parser.add_argument(
        "--with-llm",
        action="store_true",
        help="包含需要 LLM 的测试",
    )
    parser.add_argument(
        "--report",
        metavar="PATH",
        help="生成 Markdown 报告到指定路径",
    )
    parser.add_argument(
        "-v", "--verbose",
        action="store_true",
        help="详细输出",
    )
    parser.add_argument(
        "pytest_args",
        nargs="*",
        help="额外传递给 pytest 的参数",
    )

    args = parser.parse_args()

    start = time.time()
    result = run_pytest(
        category=args.category,
        with_llm=args.with_llm,
        verbose=args.verbose,
        extra_args=args.pytest_args or [],
    )
    elapsed = time.time() - start

    print("-" * 60)
    print(f"测试完成，耗时: {elapsed:.1f}s，退出码: {result.returncode}")

    if args.report:
        results = collect_results(RESULTS_DIR)
        if results:
            generate_report(results, Path(args.report))
        else:
            print("未找到测试结果，跳过报告生成")

    sys.exit(result.returncode)


if __name__ == "__main__":
    main()
