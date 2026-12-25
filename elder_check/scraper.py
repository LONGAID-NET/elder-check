"""DOM/CSS 采集器（playwright + Chromium，headless）。

对被测 URL 渲染后，抽取 6 项自动可测项所需的原始度量值，不判分。
判分在 `rules.py`，报告在 `report.py`。

诚实口径：
- 只测机器人能程序化判分的项；
- 语义类项标「本版未覆盖」，不标「待人工复核」；
- 报告不给总分、不出评级，不对整页/整站下「达标」结论；逐项只写该项 2/1/0 与对照阈值。
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field


@dataclass
class RawMetrics:
    """从页面抽取的原始度量值，供 rules 判分。"""

    url: str
    title: str = ""
    fetched_at: str = ""

    # 第 1 项 · 字号：正文（body/主文区）计算后 font-size（px）
    body_font_px: float | None = None
    main_font_px: float | None = None
    # 第 1 项 · 字号：正文叶子文本样本的 font-size（判分取中位数）
    text_font_samples: list[float] = field(default_factory=list)

    # 第 2 项 · 对比度：正文文字色与背景色的对比度（取样本中最低的一处，保守）
    contrast_min: float | None = None
    contrast_text_color: str = ""
    contrast_bg_color: str = ""
    # 第 2 项补充：对比度问题元素（≤3，文字+选择器+实测比值）；因底图背景跳过的样本数
    contrast_problems: list[dict] = field(default_factory=list)
    skipped_bg_image: int = 0

    # 第 3 项 · 触控目标：同一元素的最小宽/高（px）
    touch_min_w: float | None = None
    touch_min_h: float | None = None
    touch_n: int = 0
    # 第 3 项补充：小于 44×44 的触控目标数 + 问题元素明细（≤3，选择器+宽×高）
    touch_small_n: int = 0
    touch_problems: list[dict] = field(default_factory=list)

    # 第 4 项 · 触控目标间距：相邻可点击元素的最小间距（px）
    gap_min: float | None = None
    gap_applicable: bool = False  # 是否有 ≥2 个可点击目标可测间距（<2 时本项不适用，不判 0）

    # 第 5 项 · viewport 缩放：<meta name="viewport"> content 原文
    viewport_meta: str | None = None

    # 第 6 项 · 图片/按钮文字标签
    n_imgs: int = 0
    n_imgs_labeled: int = 0
    n_buttons: int = 0
    n_buttons_labeled: int = 0

    # 采集层信息（非判分项）
    errors: list[str] = field(default_factory=list)
    render_failed: bool = False  # 页面渲染/加载失败，无有效采集
    click_failed: bool = False  # --click 指定了入口但没点到：不按普通版出报告
    click_used: str = ""       # 点了哪个入口（--click 选择器原文）
    final_url: str = ""        # 最终被测的网址（点击后可能切到新标签页/跳转）
    page_unchanged: bool = False  # 点到了入口但页面没变化：不出报告（同 click_failed 语义）


_JS = r"""
() => {
  const out = {
    title: document.title || "",
    viewport_meta: null,
    body_font_px: null,
    main_font_px: null,
    text_samples: [],
    font_samples: [],
    touch: [],
    skipped_bg_image: 0,
    imgs: 0, imgs_labeled: 0,
    buttons: 0, buttons_labeled: 0,
  };

  // ---- 颜色解析 ----
  // 用 canvas 让浏览器把任意 CSS 颜色串（lab()/oklab()/rgb()/rgba()/#hex/命名色）
  // 换算成具体 RGBA；rules.py 不用动。
  function resolveColor(str) {
    if (!str) return null;
    try {
      if (typeof CSS !== 'undefined' && CSS.supports && !CSS.supports('color', str)) return null;
      const c = document.createElement('canvas');
      c.width = 1; c.height = 1;
      const ctx = c.getContext('2d');
      ctx.fillStyle = str;
      ctx.fillRect(0, 0, 1, 1);
      const d = ctx.getImageData(0, 0, 1, 1).data;
      return { r: d[0], g: d[1], b: d[2], a: d[3] / 255 };
    } catch (e) {
      return null;
    }
  }

  // 半透明前景按 alpha 叠加到不透明底色上，返回不透明 rgb
  function composite(fg, bg) {
    const a = fg.a;
    if (a >= 1) return { r: fg.r, g: fg.g, b: fg.b };
    return {
      r: Math.round(fg.r * a + bg.r * (1 - a)),
      g: Math.round(fg.g * a + bg.g * (1 - a)),
      b: Math.round(fg.b * a + bg.b * (1 - a)),
    };
  }

  // 有效背景：从元素向上收集非透明背景，半透明的与下层叠加，取到不透明底为止。
  // 在找到不透明底色之前，若元素或祖先带 background-image（底图），背景色无法可靠确定 →
  // 返回 {image:true}，采集层跳过该样本（不硬套白底）。
  function effectiveBg(el) {
    const layers = []; // 半透明层，最近→最远
    let p = el;
    let base = null;
    while (p) {
      const cs = getComputedStyle(p);
      const bi = cs.backgroundImage;
      if (bi && bi !== 'none') return { image: true };
      const pb = cs.backgroundColor;
      if (pb && pb !== 'rgba(0, 0, 0, 0)' && pb !== 'transparent') {
        const res = resolveColor(pb);
        if (res) {
          if (res.a >= 1) { base = res; break; }
          layers.push(res);
        }
      }
      p = p.parentElement;
    }
    if (!base) return null; // 叠不出不透明底：未判定
    let bg = base;
    for (let i = layers.length - 1; i >= 0; i--) bg = composite(layers[i], bg);
    return bg;
  }

  // 可见性：自身 + 祖先链的 display:none / visibility:hidden / opacity:0、
  // 折叠菜单（祖先 overflow hidden/clip 且高或宽为 0）、无尺寸、
  // 文字被移到屏幕外（left/top:-9999px 视觉隐藏）→ 不可见，不采样
  function isVisible(el) {
    let node = el;
    while (node && node.nodeType === 1) {
      const cs = getComputedStyle(node);
      if (cs.display === 'none' || cs.visibility === 'hidden') return false;
      const op = parseFloat(cs.opacity);
      if (!isNaN(op) && op === 0) return false;
      // 折叠菜单：祖先 overflow hidden/clip 且自身高或宽为 0 → 内容被裁掉，不可见
      const ov = cs.overflow;
      if (ov === 'hidden' || ov === 'clip') {
        const rr = node.getBoundingClientRect();
        if (rr.height === 0 || rr.width === 0) return false;
      }
      node = node.parentElement;
    }
    const r = el.getBoundingClientRect();
    if (r.width === 0 && r.height === 0) return false;
    // 文字移到屏幕外（position:absolute; left/top:-9999px 等视觉隐藏）→ 不可见
    if (r.x + r.width < 0 || r.y + r.height < 0) return false;
    // 文字移到右侧屏幕外（position:absolute; left:3000px 等把元素推出视口右边界）→ 不可见。
    // 只判横向完全出界（r.x 越过右边界）；横向可滚动容器（overflow-x auto/scroll 且可滚）
    // 里可滑到的轮播内容不误删。
    if (r.x >= window.innerWidth) {
      let hs = false;
      let a = el.parentElement;
      while (a && a.nodeType === 1) {
        const ox = getComputedStyle(a).overflowX;
        if ((ox === 'auto' || ox === 'scroll') && a.scrollWidth > a.clientWidth) { hs = true; break; }
        a = a.parentElement;
      }
      if (!hs) return false;
    }
    return true;
  }

  // 文字中心点下方是否压着 <img>（轮播标题白字压在图上常见）→ 背景无法可靠确定
  function hasImageUnder(el) {
    const r = el.getBoundingClientRect();
    if (r.width <= 0 || r.height <= 0) return false;
    // elementsFromPoint 只对当前窗口内的点有效；首屏以下的点会取到空/错结果。
    // 先把元素滚到视口中间再查，查完滚回原位（滚动位置还原，不影响后续采样）。
    const prevX = window.scrollX, prevY = window.scrollY;
    try {
      el.scrollIntoView({ block: 'center', inline: 'center' });
      const r2 = el.getBoundingClientRect();
      const cx = r2.x + r2.width / 2;
      const cy = r2.y + r2.height / 2;
      let stack = [];
      try { stack = document.elementsFromPoint(cx, cy); } catch (e) { return false; }
      const idx = stack.indexOf(el);
      const start = idx >= 0 ? idx + 1 : 0;
      for (let i = start; i < stack.length; i++) {
        const n = stack[i];
        if (n && n.tagName && n.tagName.toLowerCase() === 'img') return true;
      }
      return false;
    } finally {
      window.scrollTo(prevX, prevY);
    }
  }

  // 生成简短 CSS 选择器（tag#id / tag.class1.class2），供报告定位问题元素
  function selectorFor(el) {
    if (el.id) return el.tagName.toLowerCase() + '#' + el.id;
    let sel = el.tagName.toLowerCase();
    if (el.className && typeof el.className === 'string') {
      const cls = el.className.trim().split(/\s+/).filter(Boolean).slice(0, 2).join('.');
      if (cls) sel += '.' + cls;
    }
    return sel;
  }

  // 第 5 项 viewport meta
  const vp = document.querySelector('meta[name="viewport"]');
  if (vp) out.viewport_meta = vp.getAttribute('content') || "";

  // 第 1 项字号：body 与主文区（article/main/[role=main]）
  const bodyFs = getComputedStyle(document.body).fontSize;
  if (bodyFs) out.body_font_px = parseFloat(bodyFs);
  const mainEl = document.querySelector('main, article, [role="main"]');
  if (mainEl) {
    const fs = getComputedStyle(mainEl).fontSize;
    if (fs) out.main_font_px = parseFloat(fs);
  }

  // 第 2 项对比度 + 字号：取正文段落/文本节点样本（最多 40 个）
  const textEls = document.querySelectorAll(
    'p, li, span, div, a, h1, h2, h3, h4, label, td, th, button'
  );
  const seen = new Set();
  for (const el of textEls) {
    if (seen.size >= 40) break;
    const t = (el.innerText || "").trim();
    if (t.length < 2) continue;
    if (el.children.length > 0) continue; // 只取叶子文本元素
    if (!isVisible(el)) continue; // 隐藏文字不采样
    if (hasImageUnder(el)) { out.skipped_bg_image++; continue; } // 白字压在 <img> 上：背景无法可靠确定 → 跳过对比度
    const cs = getComputedStyle(el);
    const fs = parseFloat(cs.fontSize);
    const fgRes = resolveColor(cs.color);
    const bgRes = effectiveBg(el);
    seen.add(el);
    const meta = { text: t.slice(0, 40), selector: selectorFor(el) };
    if (bgRes && bgRes.image) {
      out.skipped_bg_image++; // 底图背景无法确定 → 跳过该样本，不计入对比度
      continue;
    }
    if (fgRes && bgRes) {
      const fg = composite(fgRes, bgRes);
      out.text_samples.push({
        fs,
        color: 'rgb(' + fg.r + ',' + fg.g + ',' + fg.b + ')',
        bg: 'rgb(' + bgRes.r + ',' + bgRes.g + ',' + bgRes.b + ')',
        text: meta.text,
        selector: meta.selector,
      });
    } else {
      // 颜色解析不了或叠不出底色：bg 置 null，采集层跳过（同旧版，避免误报 1:1）
      out.text_samples.push({ fs, color: null, bg: null, text: meta.text, selector: meta.selector });
    }
  }

  // 第 1 项字号样本：正文叶子文本元素（文本长度 ≥10 字）的 font-size
  // body/main 不设字号时样式常写在 p/span/div 上，只取容器字号会误判达标，
  // 故改取正文叶子文本样本中位数。
  {
    const fontSeen = new Set();
    for (const el of textEls) {
      if (fontSeen.size >= 40) break;
      const t = (el.innerText || "").trim();
      if (t.length < 10) continue;
      if (el.children.length > 0) continue; // 只取叶子文本元素
      if (!isVisible(el)) continue; // 隐藏文字不采样
      const fs = parseFloat(getComputedStyle(el).fontSize);
      if (fs && !isNaN(fs)) { out.font_samples.push(fs); fontSeen.add(el); }
    }
  }

  // 第 3/4 项触控目标：可点击元素 rect
  // 语义可点元素（a/button/input/[role=button]/[onclick]） + 用 cursor:pointer 做成的伪可点元素（div/span 等）
  const clickable = new Set();
  document.querySelectorAll(
    'a, button, input[type="button"], input[type="submit"], [role="button"], [onclick]'
  ).forEach(el => clickable.add(el));
  // 扩展：
  // 识别 computed cursor === 'pointer' 的元素，补上「div 加 cursor:pointer」这类非语义可点元素。
  // 只取每个 pointer 区域的「最外层」元素（父级 cursor 非 pointer），避免把继承 cursor 的子元素全部计入。
  for (const el of document.querySelectorAll('*')) {
    try {
      const cs = getComputedStyle(el);
      if (cs.cursor !== 'pointer') continue;
      const p = el.parentElement;
      if (p && getComputedStyle(p).cursor === 'pointer') continue; // 继承来的，跳过
      clickable.add(el);
    } catch (e) { /* 跨 shadow/异常元素忽略 */ }
  }
  const rects = [];
  for (const el of clickable) {
    if (!isVisible(el)) continue; // 隐藏/不可见可点元素不计入
    const r = el.getBoundingClientRect();
    if (r.width > 0 && r.height > 0) rects.push({ x: r.x, y: r.y, w: r.width, h: r.height, selector: selectorFor(el) });
  }
  out.touch = rects;

  // 第 6 项图片/按钮标签
  const imgs = document.querySelectorAll('img');
  out.imgs = imgs.length;
  for (const img of imgs) {
    const alt = img.getAttribute('alt');
    if (alt && alt.trim()) out.imgs_labeled++;
  }
  const btns = document.querySelectorAll('button, [role="button"], input[type="submit"], input[type="button"]');
  out.buttons = btns.length;
  for (const b of btns) {
    const has = (b.innerText && b.innerText.trim()) ||
      b.getAttribute('aria-label') || b.getAttribute('aria-labelledby') ||
      (b.getAttribute('value') || "");
    if (has) out.buttons_labeled++;
  }

  return out;
}
"""


def _px_gap(a: dict, b: dict) -> float:
    """两矩形最小间隙（dx 或 dy 的负值，不重叠时 ≥0）。"""
    dx = max(a["x"] - (b["x"] + b["w"]), b["x"] - (a["x"] + a["w"]))
    dy = max(a["y"] - (b["y"] + b["h"]), b["y"] - (a["y"] + a["h"]))
    return max(dx, dy)


# --click 前后页面指纹（URL + 标题 + 正文文本），用于识别「新标签页打开 / 点击后页面无变化」
_FP_JS = r"""
() => ({
  url: location.href,
  title: document.title || "",
  text: (document.body ? document.body.innerText : "").slice(0, 20000),
})
"""


def _same_page(a: dict, b: dict) -> bool:
    """点击前后页面指纹是否完全一致（URL、标题、正文文本都相同 → 页面没变化）。"""
    return (
        a.get("url") == b.get("url")
        and a.get("title") == b.get("title")
        and a.get("text") == b.get("text")
    )


def collect(url: str, timeout_ms: int = 30000, wait_ms: int = 3000, click: str | None = None, desktop: bool = False) -> RawMetrics:
    """用 playwright 打开 URL 并抽取 RawMetrics。

    click：可选，先点页面里的某个入口（CSS 或 playwright 选择器，如 `text=关怀版`）
    等它切换/展开后再测。用于「先点进适老版/关怀版再测」这类 JS 触发的入口。
    desktop：默认手机视口 390×844（触控尺寸/间距按手机手指）；置 True 用桌面视口
    1280×800 + 桌面 UA（部分站点的适老/关怀版入口只在桌面头部可见）。
    """
    from datetime import datetime, timezone, timedelta

    m = RawMetrics(url=url)
    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        m.errors.append("playwright 未安装（请运行 pip install -e . && python -m playwright install chromium）")
        m.render_failed = True
        return m

    tz = timezone(timedelta(hours=8))
    m.fetched_at = datetime.now(tz).strftime("%Y-%m-%d %H:%M")

    # 若本机 playwright 版本与已装 chromium 不匹配，可用环境变量 PLAYWRIGHT_CHROMIUM_EXEC
    # 指向已安装的 chromium 可执行文件路径（可选，缺省用 playwright 自带定位）。
    _chromium_exec = os.environ.get("PLAYWRIGHT_CHROMIUM_EXEC") or None

    with sync_playwright() as p:
        browser = None
        try:
            browser = p.chromium.launch(headless=True, executable_path=_chromium_exec)
            # 手机窗口打开：触控目标尺寸/间距是手机手指点击，
            # 用手机视口 390×844 测，不用 1280×800 电脑窗口。
            if desktop:
                _vp = {"width": 1280, "height": 800}
                _ua = None  # playwright 默认桌面 UA
                _is_mobile = False
                _has_touch = False
                _dsf = 1
            else:
                _vp = {"width": 390, "height": 844}
                _ua = (
                    "Mozilla/5.0 (iPhone; CPU iPhone OS 16_0 like Mac OS X) "
                    "AppleWebKit/605.1.15 (KHTML, like Gecko) Version/16.0 Mobile/15E148 Safari/604.1"
                )
                _is_mobile = True
                _has_touch = True
                _dsf = 3
            page = browser.new_page(
                viewport=_vp,
                user_agent=_ua,
                device_scale_factor=_dsf,
                is_mobile=_is_mobile,
                has_touch=_has_touch,
                ignore_https_errors=True,
            )
        except Exception as e:  # noqa: BLE001
            # 浏览器启动失败：不再抛裸 traceback，给一句人话 + 装法
            m.errors.append(f"浏览器启动失败：{e}")
            m.errors.append("请运行 python -m playwright install chromium")
            m.render_failed = True
            data = None
        else:
            try:
                page.goto(url, timeout=timeout_ms, wait_until="domcontentloaded")
                page.wait_for_timeout(wait_ms)
                if click:
                    m.click_used = click
                    try:
                        loc = page.locator(click)
                        # 点击前抓页面指纹 + 记录当前页数，用于识别「新标签页打开 / 点击后无变化」
                        before_fp = page.evaluate(_FP_JS)
                        pages_before = len(page.context.pages)
                        clicked = False
                        for i in range(loc.count()):
                            el = loc.nth(i)
                            try:
                                if el.is_visible():
                                    el.click(timeout=8000)
                                    clicked = True
                                    break
                            except Exception:  # noqa: BLE001
                                continue
                        if not clicked:
                            raise RuntimeError("没有可见的匹配元素")
                        page.wait_for_timeout(wait_ms)
                        # 点击后先看有没有新标签页（target=_blank / window.open 打开关怀版）
                        new_pages = page.context.pages[pages_before:]
                        if new_pages:
                            target = new_pages[-1]
                            try:
                                target.wait_for_load_state("domcontentloaded", timeout=timeout_ms)
                            except Exception:  # noqa: BLE001
                                pass
                            target.wait_for_timeout(wait_ms)
                            page = target  # 切到新标签页测，不测原来的普通版
                        else:
                            # 没新标签页：比指纹，识别「点到了入口但页面没变化」
                            after_fp = page.evaluate(_FP_JS)
                            if _same_page(before_fp, after_fp):
                                m.page_unchanged = True
                    except Exception as e:  # noqa: BLE001
                        # 点击入口失败：不按普通版出报告（普通版 ≠ 关怀版，发了会误导），
                        # 记 click_failed，由 __main__ 退出码 2、不写报告。
                        m.click_failed = True
                        m.errors.append(f"点击入口失败（{click}）：{e}")
                if m.click_failed or m.page_unchanged:
                    data = None
                else:
                    m.final_url = page.url
                    data = page.evaluate(_JS)
            except Exception as e:  # noqa: BLE001
                m.errors.append(f"渲染/采集失败: {e}")
                m.render_failed = True
                data = None
        finally:
            if browser is not None:
                browser.close()

    if data is None:
        return m

    m.title = data.get("title") or ""
    m.viewport_meta = data.get("viewport_meta")

    m.body_font_px = data.get("body_font_px")
    m.main_font_px = data.get("main_font_px")
    m.text_font_samples = [float(x) for x in (data.get("font_samples") or [])]

    # 第 1 项字号：正文文本样本中位数优先，样本空回退 main/body
    # （判分在 report.py）

    # 第 2 项对比度：取文本样本中最低的一处（保守）
    from . import rules as R
    samples = data.get("text_samples") or []
    ratios = []
    for s in samples:
        fg = R.parse_color(s.get("color"))
        bg = R.parse_color(s.get("bg"))
        if fg and bg:
            ratios.append((R.contrast_ratio(fg, bg), s))
    if ratios:
        mn = min(ratios, key=lambda t: t[0])
        m.contrast_min = round(mn[0], 2)
        m.contrast_text_color = mn[1].get("color") or ""
        m.contrast_bg_color = mn[1].get("bg") or ""
        # 问题元素：对比度 < AA 阈值，取最差 3 处（文字 + 选择器 + 实测比值）
        m.contrast_problems = [
            {
                "text": s.get("text") or "",
                "selector": s.get("selector") or "",
                "ratio": round(r, 2),
            }
            for r, s in sorted(ratios, key=lambda t: t[0])
            if r < R.CONTRAST_AA
        ][:3]
    m.skipped_bg_image = data.get("skipped_bg_image") or 0

    # 第 3 项触控目标尺寸：同一元素的宽×高（取 min(w,h) 最小的那个元素）
    touch = data.get("touch") or []
    m.touch_n = len(touch)
    if touch:
        worst = min(touch, key=lambda t: min(t["w"], t["h"]))
        m.touch_min_w = worst["w"]
        m.touch_min_h = worst["h"]
        small = [t for t in touch if min(t["w"], t["h"]) < R.TOUCH_MIN_PT]
        m.touch_small_n = len(small)
        m.touch_problems = [
            {"selector": t.get("selector") or "", "w": round(t["w"], 1), "h": round(t["h"], 1)}
            for t in sorted(small, key=lambda t: min(t["w"], t["h"]))
        ][:3]
        # 第 4 项间距：仅当 ≥2 个可点击目标才可测；<2 个时本项不适用（不得判 0）
        if len(touch) >= 2:
            m.gap_applicable = True
            gaps = []
            for i in range(len(touch)):
                for j in range(i + 1, len(touch)):
                    g = _px_gap(touch[i], touch[j])
                    if g >= 0:
                        gaps.append(g)
                    if len(gaps) >= 2000:
                        break
                if len(gaps) >= 2000:
                    break
            if gaps:
                m.gap_min = round(min(gaps), 2)

    # 第 6 项标签
    m.n_imgs = data.get("imgs") or 0
    m.n_imgs_labeled = data.get("imgs_labeled") or 0
    m.n_buttons = data.get("buttons") or 0
    m.n_buttons_labeled = data.get("buttons_labeled") or 0

    return m
