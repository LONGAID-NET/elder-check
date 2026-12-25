"""报告生成器。

按「报告模板」骨架输出 Markdown 报告。
诚实口径：只列「测了什么 / 对应规范条款 / 实测值 / 2/1/0 判分」；
不给总分、不出评级，不对整页/整站下「达标」结论；逐项只写该项 2/1/0 与对照阈值；语义类 17 子项标「本版未覆盖」。

口径修正：
- 采集失败（页面未渲染）→ 全报告标「采集失败，无有效检测结果」，6 项均「不适用/无法采集」。
- 空集（无触控目标 / 无图片且无按钮）→ 标「无该元素，本项不适用」，不给 2/1/0。
- 对比度 1.00:1（文字色≈背景色的保守取值）→ 单元格标注「采集层保守取值，非页面真实对比度」，判「不适用」。
"""

from __future__ import annotations

import json

from . import rules as R
from .scraper import RawMetrics

# 本版未覆盖 17 子项（按维度合并 6 行；D1×1+D2×3+D3×3+D4×4+D5×3+D6×3=17）
UNCOVERED = [
    ("D1 基础门槛", "1.4 关键任务可达性（步骤数）", "需理解任务流语义，无法纯 DOM 判定核心功能几步"),
    ("D2 状态可见性", "2.1 录音状态指示 / 2.2 即时反馈 / 2.3 进度提示", "需触发交互观察动态反馈"),
    ("D3 文案一致性", "3.1 承诺=能力 / 3.2 术语一致 / 3.3 无歧义", "纯语义判断"),
    ("D4 后悔路径", "4.1 可撤销 / 4.2 二次确认 / 4.3 软删 / 4.4 重试", "需走完操作流程观察"),
    ("D5 首次体验", "5.1 新手引导 / 5.2 可跳过 / 5.3 失败安慰", "需首次交互流程"),
    ("D6 数据权利", "6.1 撤回/删除分设 / 6.2 明示 / 6.3 确认", "需账号+隐私流程"),
]

N_AUTO = 6      # 本版自动可测项数
N_TOTAL = 23    # 规范总项 M = 可测 6 + 未覆盖 17


def _fmt_px(v: float | None) -> str:
    return "—" if v is None else f"{v:.1f}px"


def _median(vals: list[float]) -> float | None:
    """样本中位数（偶数取中间两数平均）。空列表返回 None。"""
    if not vals:
        return None
    s = sorted(vals)
    n = len(s)
    if n % 2:
        return s[n // 2]
    return (s[n // 2 - 1] + s[n // 2]) / 2.0


def _fmt_ratio(v: float | None) -> str:
    return "—" if v is None else f"{v:.2f}:1"


def _score_text(s: int | None) -> str:
    return "不适用" if s is None else str(s)


def render(m: RawMetrics, report_no: str) -> str:
    """生成报告 Markdown 全文。"""
    render_failed = m.render_failed

    lines: list[str] = []
    lines.append(f"# 适老化规则体检报告 · 编号 {report_no}")
    lines.append("")
    lines.append(f"- 对象 URL：{m.url}")
    lines.append(f"- 页面标题：{m.title or '（无标题）'}")
    if m.click_used:
        lines.append(f"- 入口点击：`{m.click_used}`")
    if m.final_url and m.final_url != m.url:
        lines.append(f"- 最终被测 URL：{m.final_url}")
    lines.append(f"- 被测时间：{m.fetched_at}（北京时间）")
    lines.append(f"- 可测项：{N_AUTO} / 规范总项 {N_TOTAL}")
    lines.append("- 声明：本报告只列「测了什么、每项对应哪条规范、实测值、2/1/0 判分」。")
    lines.append("  **不给总分、不出评级，不对整页/整站下「达标」结论；逐项只写该项 2/1/0 与对照阈值**。语义类 17 子项本版未覆盖，不代表达标或未达标。")
    lines.append("")

    if render_failed:
        lines.append("> ⚠️ **采集失败**：本页面未能成功渲染/加载，本报告**无有效检测结果**。")
        lines.append("> 以下 6 项自动检测均标「不适用/无法采集」，不给 2/1/0 判分。")
        lines.append("")
        lines.append("## 一、自动检测结果（6 项）")
        lines.append("")
        lines.append("| # | 体检项 | 规范条款 | 实测值 | 判分 |")
        lines.append("|---|---|---|---|---|")
        for i, (name, clause) in enumerate([
            ("字号", "P1 正文≥16sp"),
            ("对比度", "P1 正文≥4.5:1"),
            ("触控目标尺寸", "P1 ≥44×44pt"),
            ("触控目标间距", "P1 间距≥8dp"),
            ("viewport 缩放", "P1 可放大"),
            ("图片/按钮文字标签", "P1 可读性"),
        ], start=1):
            lines.append(f"| {i} | {name} | {clause} | —（无法采集） | 不适用 |")
        lines.append("")
    else:
        # 第 1 项字号：优先取正文文本样本中位数，样本为空再回退 main/body。
        font_px = _median(m.text_font_samples)
        if font_px is None:
            font_px = m.main_font_px if m.main_font_px is not None else m.body_font_px
        if font_px is None:
            # 未测到（不是 0 分、不达标）
            s1 = None
            v1 = "未测到"
        else:
            s1 = R.score_font_size(font_px)
            if m.text_font_samples:
                v1 = f"正文中位 {font_px:.1f}px（样本 n={len(m.text_font_samples)}）"
            else:
                v1 = _fmt_px(font_px)

        # 第 2 项对比度：1.00:1 系采集层保守取值（文字色≈背景色/背景无法可靠确定），非真实对比度，不判分
        if m.contrast_min is None:
            # 未测到（不判 0、不进一票否决）
            s2 = None
            v2 = "未测到"
            contrast_conservative = False
        else:
            contrast_conservative = m.contrast_min <= 1.01
            if contrast_conservative:
                s2 = None  # 不适用
                v2 = f"{m.contrast_min:.2f}:1（采集层保守取值，非页面真实对比度）"
            else:
                s2 = R.score_contrast(m.contrast_min)
                v2 = f"样本最低 {_fmt_ratio(m.contrast_min)}"

        # 第 3 项触控目标：空集（页面无可点击目标元素）→ 不适用
        if m.touch_n == 0:
            s3 = None
            v3 = "无该元素（无触控目标），本项不适用"
        else:
            s3 = R.score_touch_size(m.touch_min_w, m.touch_min_h)
            v3 = f"{_fmt_px(m.touch_min_w)}×{_fmt_px(m.touch_min_h)}（<44×44 有 {m.touch_small_n} 个／共 {m.touch_n} 个）"

        # 第 4 项间距：无相邻可点击目标（或目标相互嵌套无可测间距）时「不适用」，不得判 0
        s4: int | None
        if m.gap_min is None:
            s4 = None  # 不适用
        else:
            s4 = R.score_touch_gap(m.gap_min)
        s5 = R.score_viewport_zoom(m.viewport_meta)

        # 第 6 项图片/按钮标签：空集（无图且无按钮）→ 不适用；单侧空集标「无该元素」，仅按非空侧判分
        img_txt = "无该元素（无图片）" if m.n_imgs == 0 else f"{m.n_imgs_labeled}/{m.n_imgs} 图有 alt"
        btn_txt = "无该元素（无按钮）" if m.n_buttons == 0 else f"{m.n_buttons_labeled}/{m.n_buttons} 按钮有文字"
        if m.n_imgs == 0 and m.n_buttons == 0:
            s6 = None
            v6 = "无该元素（无图片/按钮），本项不适用"
        else:
            s6 = R.score_text_labels(m.n_imgs, m.n_imgs_labeled, m.n_buttons, m.n_buttons_labeled)
            v6 = f"{img_txt}，{btn_txt}"

        veto = R.is_veto_contrast(m.contrast_min) and not contrast_conservative

        # 实测值文案（v1 已在字号块内赋值，此处不再覆盖）
        if m.gap_min is None:
            if not m.gap_applicable:
                v4 = "无相邻目标，本项不适用"
            else:
                v4 = "目标相互嵌套，无独立间距可测，本项不适用"
        elif m.gap_min < 0.01:
            v4 = "0.0px（相邻触控目标边缘相接）"
        else:
            v4 = _fmt_px(m.gap_min)
        v5 = {
            2: "可缩放", 1: "部分限制", 0: "禁止缩放",
        }.get(s5, "—")

        lines.append("## 一、自动检测结果（6 项）")
        lines.append("")
        lines.append("| # | 体检项 | 规范条款 | 实测值 | 判分 |")
        lines.append("|---|---|---|---|---|")
        lines.append(f"| 1 | 字号 | P1 正文≥16sp | {v1} | {_score_text(s1)} |")
        lines.append(f"| 2 | 对比度 | P1 正文≥4.5:1 | {v2} | {_score_text(s2)} |")
        lines.append(f"| 3 | 触控目标尺寸 | P1 ≥44×44pt | {v3} | {_score_text(s3)} |")
        lines.append(f"| 4 | 触控目标间距 | P1 间距≥8dp | {v4} | {_score_text(s4)} |")
        lines.append(f"| 5 | viewport 缩放 | P1 可放大 | {v5} | {_score_text(s5)} |")
        lines.append(f"| 6 | 图片/按钮文字标签 | P1 可读性 | {v6} | {_score_text(s6)} |")
        lines.append("")
        if m.skipped_bg_image:
            lines.append(f"> ℹ️ 有 {m.skipped_bg_image} 个文字样本因背景为图片（background-image 或压在 <img> 图上）无法确定背景色，已跳过、不计入对比度。")
            lines.append("")
        if m.contrast_problems or m.touch_problems:
            lines.append("**问题元素明细（供截图核对，最多 3 处）**：")
            if m.contrast_problems:
                lines.append("- 对比度（样本中最低，阈值 4.5:1）：")
                for p in m.contrast_problems:
                    lines.append(f"  - `{p.get('selector')}` ·「{p.get('text')}」· {p.get('ratio'):.2f}:1")
            if m.touch_problems:
                lines.append("- 触控目标（<44×44）：")
                for p in m.touch_problems:
                    lines.append(f"  - `{p.get('selector')}` · {p.get('w'):.1f}×{p.get('h'):.1f}px")
            lines.append("")
        if contrast_conservative:
            lines.append("> ℹ️ 第 2 项对比度为 1.00:1，系采集层保守取值（文字色≈背景色、或背景无法可靠确定时的下限值），")
            lines.append("> 非页面真实对比度，本项判「不适用」，不据此判「不达标」。")
            lines.append("")
        elif veto:
            lines.append("> ⚠️ 第 2 项对比度 <3:1（一票否决标记）。本版不给总分/评级，仅在「该项」标注不达标，"
                         "不据此判整体合格与否。")
            lines.append("")

    lines.append("## 二、本版未覆盖项（17 子项）")
    lines.append("")
    lines.append("| 维度 | 子项 | 未覆盖原因 |")
    lines.append("|---|---|---|")
    for dim, item, why in UNCOVERED:
        lines.append(f"| {dim} | {item} | {why} |")
    lines.append("")
    lines.append("> 合计：17 子项（D1×1 + D2×3 + D3×3 + D4×4 + D5×3 + D6×3）。"
                 "规范总项 M = 可测 6 + 未覆盖 17 = 23。")
    lines.append("")
    lines.append("## 三、免责声明")
    lines.append("")
    lines.append("- 本报告由机器人程序化检测生成，仅覆盖可自动测的 DOM/CSS 项，不构成任何认证、评级或合规结论。")
    lines.append("- 检测结果基于被测页面在检测时刻的渲染快照，可能受网络、设备视口、动态加载影响。")
    lines.append("- 引用本报告不得转写为「已验证达标」结论。")
    lines.append("")
    if m.errors:
        lines.append("## 附：采集层提示")
        lines.append("")
        for e in m.errors:
            lines.append(f"- {e}")
        lines.append("")
    return "\n".join(lines)


def _score_status(s: int | None) -> str:
    """判分 → 人类可读状态（JSON 用）。"""
    return {2: "达标", 1: "部分达标", 0: "不达标", None: "不适用"}[s]


def render_json(m: RawMetrics, report_no: str) -> str:
    """生成 JSON 结构化结果（与 Markdown 同源、同判分，供 CI/脚本解析）。

    与 render() 的判分逻辑完全一致：None = 未测到/不适用（不判 0、不进一票否决），
    采集失败（render_failed）时所有项标「无法采集」。
    """
    veto = False
    items: list[dict] = []

    if m.render_failed:
        for i, (name, clause) in enumerate([
            ("字号", "P1 正文≥16sp"),
            ("对比度", "P1 正文≥4.5:1"),
            ("触控目标尺寸", "P1 ≥44×44pt"),
            ("触控目标间距", "P1 间距≥8dp"),
            ("viewport 缩放", "P1 可放大"),
            ("图片/按钮文字标签", "P1 可读性"),
        ], start=1):
            items.append({
                "index": i, "name": name, "clause": clause,
                "raw": None, "value": "无法采集", "score": None, "status": "无法采集",
            })
    else:
        # 第 1 项字号：正文文本样本中位数优先，样本空回退 main/body
        font_px = _median(m.text_font_samples)
        if font_px is None:
            font_px = m.main_font_px if m.main_font_px is not None else m.body_font_px
        if font_px is None:
            s1, v1, raw1 = None, "未测到", None
        else:
            s1 = R.score_font_size(font_px)
            if m.text_font_samples:
                v1 = f"正文中位 {font_px:.1f}px（样本 n={len(m.text_font_samples)}）"
            else:
                v1 = _fmt_px(font_px)
            raw1 = font_px

        # 第 2 项对比度：1.00:1 系采集层保守取值，不判分
        contrast_conservative = False
        if m.contrast_min is None:
            s2, v2, raw2 = None, "未测到", None
        else:
            contrast_conservative = m.contrast_min <= 1.01
            raw2 = m.contrast_min
            if contrast_conservative:
                s2, v2 = None, f"{m.contrast_min:.2f}:1（采集层保守取值，非页面真实对比度）"
            else:
                s2 = R.score_contrast(m.contrast_min)
                v2 = f"样本最低 {_fmt_ratio(m.contrast_min)}"

        # 第 3 项触控目标：空集不适用
        if m.touch_n == 0:
            s3, v3, raw3 = None, "无该元素（无触控目标），本项不适用", None
        else:
            s3 = R.score_touch_size(m.touch_min_w, m.touch_min_h)
            v3 = f"{_fmt_px(m.touch_min_w)}×{_fmt_px(m.touch_min_h)}（<44×44 有 {m.touch_small_n} 个／共 {m.touch_n} 个）"
            raw3 = {"w": m.touch_min_w, "h": m.touch_min_h, "n": m.touch_n,
                    "small_n": m.touch_small_n, "problems": m.touch_problems}

        # 第 4 项间距：无相邻目标不适用
        if m.gap_min is None:
            s4, raw4 = None, None
            if not m.gap_applicable:
                v4 = "无相邻目标，本项不适用"
            else:
                v4 = "目标相互嵌套，无独立间距可测，本项不适用"
        else:
            s4 = R.score_touch_gap(m.gap_min)
            raw4 = m.gap_min
            v4 = "0.0px（相邻触控目标边缘相接）" if m.gap_min < 0.01 else _fmt_px(m.gap_min)

        # 第 5 项 viewport
        s5 = R.score_viewport_zoom(m.viewport_meta)
        v5 = {2: "可缩放", 1: "部分限制", 0: "禁止缩放"}.get(s5, "—")
        raw5 = m.viewport_meta

        # 第 6 项标签：空集不适用
        img_txt = "无该元素（无图片）" if m.n_imgs == 0 else f"{m.n_imgs_labeled}/{m.n_imgs} 图有 alt"
        btn_txt = "无该元素（无按钮）" if m.n_buttons == 0 else f"{m.n_buttons_labeled}/{m.n_buttons} 按钮有文字"
        if m.n_imgs == 0 and m.n_buttons == 0:
            s6, v6, raw6 = None, "无该元素（无图片/按钮），本项不适用", None
        else:
            s6 = R.score_text_labels(m.n_imgs, m.n_imgs_labeled, m.n_buttons, m.n_buttons_labeled)
            v6 = f"{img_txt}，{btn_txt}"
            raw6 = {"imgs_labeled": m.n_imgs_labeled, "imgs": m.n_imgs,
                    "buttons_labeled": m.n_buttons_labeled, "buttons": m.n_buttons}

        veto = R.is_veto_contrast(m.contrast_min) and not contrast_conservative

        for i, (name, clause, s, v, raw) in enumerate([
            ("字号", "P1 正文≥16sp", s1, v1, raw1),
            ("对比度", "P1 正文≥4.5:1", s2, v2, raw2),
            ("触控目标尺寸", "P1 ≥44×44pt", s3, v3, raw3),
            ("触控目标间距", "P1 间距≥8dp", s4, v4, raw4),
            ("viewport 缩放", "P1 可放大", s5, v5, raw5),
            ("图片/按钮文字标签", "P1 可读性", s6, v6, raw6),
        ], start=1):
            items.append({
                "index": i, "name": name, "clause": clause,
                "raw": raw, "value": v, "score": s, "status": _score_status(s),
            })

    payload = {
        "report_no": report_no,
        "url": m.url,
        "title": m.title,
        "click_used": m.click_used,
        "final_url": m.final_url,
        "fetched_at": m.fetched_at,
        "render_failed": m.render_failed,
        "auto_checked": N_AUTO,
        "total_items": N_TOTAL,
        "uncovered": 17,
        "veto_contrast": veto,
        "skipped_bg_image": m.skipped_bg_image,
        "contrast_problems": m.contrast_problems,
        "touch_problems": m.touch_problems,
        "items": items,
        "errors": m.errors,
    }
    return json.dumps(payload, ensure_ascii=False, indent=2)
