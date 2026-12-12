"""elder_check · 适老化自查命令行工具。

把「适老化体检机」打包成别人自己能装、自己能跑的命令行工具：
对网页/H5 出一份有条款依据、可重跑的适老化检查报告（Markdown，后续补 JSON）。

定位：给老年产品团队自查自改。不是官方评测、不出合格证、不出总分/评级/「达标」结论。
语义类 17 子项本版未覆盖，一律标「本版未覆盖」。

用法：
    python -m elder_check "https://example.com" [--no TJ-001] [--timeout 30000] [--wait 3000]

判分核心：rules.py（6 项 2/1/0 三级 + WCAG 对比度/一票否决标记）
采集：scraper.py（playwright + Chromium，只测 DOM/CSS）
报告：report.py（诚实口径）
"""

__version__ = "0.1.0"

__all__ = ["__version__"]
