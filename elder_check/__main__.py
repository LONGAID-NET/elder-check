"""elder_check 命令行入口。

用法（在 tools/elder-check/ 目录下，或已 pip install 本包）：

    python -m elder_check "https://example.com" [--no TJ-001] [--json]

产出：一份 Markdown（或 JSON）报告，打印到 stdout，并写
`./output/适老化体检报告/{编号}.md`（相对当前工作目录，不依赖本机绝对路径）。
"""

from __future__ import annotations

import argparse
import datetime
import os
import sys

from .scraper import collect
from .report import render, render_json

# 报告输出目录：相对当前工作目录，不写任何本机绝对路径。
OUT_DIR = os.path.join("output", "适老化体检报告")


def _build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(
        prog="elder_check",
        description="适老化自查命令行工具：URL -> 体检报告（只测 6 项 DOM/CSS 可自动判分项）",
    )
    ap.add_argument("url", help="被测页面 URL，须以 http:// 或 https:// 开头")
    ap.add_argument("--no", default=None, help="报告编号（如 TJ-001），缺省按时间自动生成")
    ap.add_argument("--timeout", type=int, default=30000, help="页面加载超时 ms（默认 30000）")
    ap.add_argument("--wait", type=int, default=3000, help="渲染后等待 ms（默认 3000）")
    ap.add_argument("--json", action="store_true", help="以 JSON 输出，供 CI/脚本解析")
    return ap


def main(argv: list[str] | None = None) -> int:
    args = _build_parser().parse_args(argv)

    if not args.url.startswith(("http://", "https://")):
        print("错误：URL 需以 http:// 或 https:// 开头", file=sys.stderr)
        return 2

    report_no = args.no
    if not report_no:
        report_no = "TJ-" + datetime.datetime.now().strftime("%Y%m%d%H%M")

    m = collect(args.url, timeout_ms=args.timeout, wait_ms=args.wait)

    # 采集层出错（未拿到页面：playwright 未装 / 浏览器起不来 / 页面超时）→
    # 不写报告、不判分，stderr 说明原因与装法，退出码 2（CI 里应显示红而非假分）。
    if m.render_failed:
        print("错误：采集失败，未生成报告（未写文件、不给判分）。原因：", file=sys.stderr)
        for e in m.errors:
            print(f"  - {e}", file=sys.stderr)
        print("修复后重试（装法）：", file=sys.stderr)
        print("  pip install -e .", file=sys.stderr)
        print("  python -m playwright install chromium", file=sys.stderr)
        return 2

    if args.json:
        out = render_json(m, report_no)
        ext = "json"
    else:
        out = render(m, report_no)
        ext = "md"

    os.makedirs(OUT_DIR, exist_ok=True)
    out_path = os.path.join(OUT_DIR, f"{report_no}.{ext}")
    with open(out_path, "w", encoding="utf-8") as f:
        f.write(out + "\n")

    print(out)
    print(f"\n[已写文件] {out_path}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
