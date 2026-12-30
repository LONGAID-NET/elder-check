"""判分规则（6 项自动可测项，2/1/0 三级）。

判分口径：2/1/0 三级；阈值与判分见 README「判分规则」表（设计值，规范正式值确认前暂用）。

落地口径：
- 第 1 项「字号」的「可放大」能力与第 5 项「viewport 缩放」语义重叠，合并处理：
  字号只判 ≥16px（2/0），「可放大」统一由第 5 项 viewport 判，避免 6 项重复计分。
- 阈值（设计值，待实测校准）：
  - 字号 ≥16px；对比度 ≥4.5:1，<3:1 触发一票否决
  - 触控目标 ≥44×44px；28–44px 偏小；<28px 明显偏小
  - 触控间距 ≥8dp；3–8dp 偏小；<3dp 明显偏小
"""

from __future__ import annotations

# ---- 常量 ----

# 字号阈值（sp≈px，web 端 CSS px 与 Android sp 在默认密度下近似等价）
FONT_MIN_PX = 16

# 对比度阈值（WCAG SC 1.4.3 AA 底线 4.5:1；<3:1 触发一票否决）
CONTRAST_AA = 4.5
CONTRAST_VETO = 3.0

# 触控目标尺寸阈值（SC 2.5.5 AAA 底线 44×44；28–44 偏小 🟡）
TOUCH_MIN_PT = 44
TOUCH_SMALL_PT = 28

# 触控间距阈值（规范 V0.1 经验值 🟡）
GAP_MIN_DP = 8
GAP_SMALL_DP = 3

# 判分
SCORE_PASS = 2      # 达标
SCORE_PARTIAL = 1   # 部分达标
SCORE_FAIL = 0      # 不达标


# ---- 官方指标阈值（WZA 修订版评价体系·技术评价部分）----
# 来源：中国互联网协会 wza.isc.org.cn 修订版评价体系（技术评价，公开 PDF，证据层级 T3）
OFFICIAL_FONT_PC = 28      # PC 基础字型 ≥28px（权重 1）
OFFICIAL_FONT_MOBILE = 18  # 移动基础字型 ≥18px（权重 3）
OFFICIAL_ZOOM = 2.0        # 页面缩放 200%（PC 权重 2、移动权重 1）


# ---- WCAG 对比度计算 ----

def _linearize(c: float) -> float:
    """把 0–1 的 sRGB 通道值线性化（WCAG 2.x）。"""
    c = c / 255.0
    if c <= 0.03928:
        return c / 12.92
    return ((c + 0.055) / 1.055) ** 2.4


def _relative_luminance(rgb: tuple[int, int, int]) -> float:
    r, g, b = rgb
    return 0.2126 * _linearize(r) + 0.7152 * _linearize(g) + 0.0722 * _linearize(b)


def contrast_ratio(rgb1: tuple[int, int, int], rgb2: tuple[int, int, int]) -> float:
    """返回 WCAG 对比度比值（1:1 ~ 21:1）。"""
    l1, l2 = _relative_luminance(rgb1), _relative_luminance(rgb2)
    lighter, darker = (l1, l2) if l1 > l2 else (l2, l1)
    return (lighter + 0.05) / (darker + 0.05)


# ---- 各单项判分 ----

def score_font_size(font_size_px: float | None) -> int | None:
    """第 1 项 · 字号：正文 ≥16px=2；<16px=0（「可放大」并入第 5 项）。

    值为 None 表示「未测到」→ 返回 None（不判 0；没测到 ≠ 不达标）。
    """
    if font_size_px is None:
        return None
    return SCORE_PASS if font_size_px >= FONT_MIN_PX else SCORE_FAIL


def score_contrast(ratio: float | None) -> int | None:
    """第 2 项 · 对比度：≥4.5:1=2；3:1–4.5:1=1；<3:1=0（<3:1 触发一票否决标记）。

    值为 None 表示「未测到」→ 返回 None（不判 0、不进一票否决）。
    """
    if ratio is None:
        return None
    if ratio >= CONTRAST_AA:
        return SCORE_PASS
    if ratio >= CONTRAST_VETO:
        return SCORE_PARTIAL
    return SCORE_FAIL


def score_touch_size(min_w: float | None, min_h: float | None) -> int | None:
    """第 3 项 · 触控目标尺寸：≥44×44=2；28–44=1；<28=0。None=未测到。"""
    if min_w is None or min_h is None:
        return None
    m = min(min_w, min_h)
    if m >= TOUCH_MIN_PT:
        return SCORE_PASS
    if m >= TOUCH_SMALL_PT:
        return SCORE_PARTIAL
    return SCORE_FAIL


def score_touch_gap(min_gap: float | None) -> int | None:
    """第 4 项 · 触控目标间距：≥8dp=2；3–8dp=1；<3dp=0。None=未测到。"""
    if min_gap is None:
        return None
    if min_gap >= GAP_MIN_DP:
        return SCORE_PASS
    if min_gap >= GAP_SMALL_DP:
        return SCORE_PARTIAL
    return SCORE_FAIL


def score_viewport_zoom(meta: str | None) -> int:
    """第 5 项 · viewport 缩放：可缩放=2；部分限制=1；禁止缩放=0。

    解析 <meta name="viewport" content=...> 的 user-scalable / maximum-scale。
    """
    if meta is None:
        # 无 viewport meta：默认可缩放（移动端浏览器通常可缩放）——保守记 2
        return SCORE_PASS
    low = meta.lower()
    # 显式禁止缩放
    if "user-scalable=no" in low or "user-scalable=0" in low:
        return SCORE_FAIL
    # maximum-scale=1 视为禁止（等同不可放大）
    if "maximum-scale=1" in low or "maximum-scale=1.0" in low:
        return SCORE_FAIL
    # 部分限制（设了上限但 >1）
    if "maximum-scale" in low:
        return SCORE_PARTIAL
    return SCORE_PASS


def score_text_labels(
    n_imgs: int, n_imgs_labeled: int, n_buttons: int, n_buttons_labeled: int,
) -> int:
    """第 6 项 · 图片/按钮文字标签。

    2=关键图/按钮均有文字标签；1=部分有；0=无。
    """
    total_imgs = n_imgs
    total_buttons = n_buttons
    total = total_imgs + total_buttons
    if total == 0:
        # 页面无图也无按钮：不适用，返回 2 视为「无缺陷」（避免空页被误判 0 分）
        return SCORE_PASS
    labeled = n_imgs_labeled + n_buttons_labeled
    ratio = labeled / total
    if ratio >= 1.0:
        return SCORE_PASS
    if ratio > 0.0:
        return SCORE_PARTIAL
    return SCORE_FAIL


# ---- 官方指标判分（达标/不达标，非 2/1/0）----

def official_font_pass(font_px: float | None, is_mobile: bool) -> bool | None:
    """官方指标·字体大小：PC ≥28px / 移动 ≥18px。True=达标，False=不达标，None=未测到。

    字号取正文文本样本中位数（与第 1 项同源）；PC/移动阈值分开。
    """
    if font_px is None:
        return None
    th = OFFICIAL_FONT_MOBILE if is_mobile else OFFICIAL_FONT_PC
    return font_px >= th


def official_nontext_pass(n_total: int, n_named: int) -> bool | None:
    """官方指标·非文本链接/控件名称：全部有替代文本/名称=达标。None=无该元素（不适用）。"""
    if n_total == 0:
        return None
    return n_named == n_total


def official_zoom_pass(zoom_ok: bool | None) -> bool | None:
    """官方指标·放大 200% 实测：无横向溢出=达标。None=未测到。"""
    return zoom_ok


# ---- 一票否决 ----

def is_veto_contrast(ratio: float | None) -> bool:
    """第 2 项对比度 <3:1 是否触发一票否决标记（本版不给总分/评级，仅标注）。"""
    return ratio is not None and ratio < CONTRAST_VETO


# ---- 颜色解析（getComputedStyle 返回 rgb()/rgba() 或 hex）----

def parse_color(css: str | None) -> tuple[int, int, int] | None:
    """把 CSS 颜色字符串解析为 (r,g,b)。支持 rgb()/rgba()/#hex。无法解析返回 None。"""
    if not css:
        return None
    s = css.strip().lower()
    if s.startswith("rgb"):
        # rgb(r,g,b) / rgba(r,g,b,a)
        inside = s[s.index("(") + 1: s.rindex(")")]
        parts = [p.strip() for p in inside.split(",")]
        if len(parts) >= 3:
            try:
                return (int(float(parts[0])), int(float(parts[1])), int(float(parts[2])))
            except ValueError:
                return None
        return None
    if s.startswith("#"):
        s = s.lstrip("#")
        if len(s) == 3:
            s = "".join(ch * 2 for ch in s)
        if len(s) == 6:
            try:
                return tuple(int(s[i:i + 2], 16) for i in (0, 2, 4))  # type: ignore[return-value]
            except ValueError:
                return None
    return None
