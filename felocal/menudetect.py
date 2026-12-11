# -*- coding: utf-8 -*-
"""
题型识别 —— 只 OCR 左侧菜单，判断高亮项。

实测可行的前提：
    必须先让 E听说 可见（最小化遮挡它的浏览器）。
    这一步由 winshot.ensure_visible() 负责。

左侧菜单是固定四行文字，字号大、位置固定，
按「高亮行」定位后取最接近的菜单文字，识别率极高。
"""
from __future__ import annotations

import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))

# 菜单项 → structure_type
MENU_MAP = (
    ("朗读句子", "collector.read"),
    ("交际应答", "collector.dialogue"),
    ("复述", "collector.picture"),
    ("表达", "collector.picture"),
)


def _capture_menu(rect):
    """截左侧菜单区"""
    from PIL import ImageGrab
    l, t, r, b = rect
    w, h = r - l, b - t
    return ImageGrab.grab(bbox=(
        l + int(w * 0.005), t + int(h * 0.04),
        l + int(w * 0.21), t + int(h * 0.42)))


def _highlight_rows(img) -> list[float]:
    """
    逐行统计浅绿像素比例，返回每行的比例。
    E听说 高亮项底色是浅绿（约 #eaf8f2）。
    """
    img = img.convert("RGB")
    w, h = img.size
    px = img.load()
    rows = []
    for y in range(h):
        green = 0
        total = 0
        for x in range(0, w, 2):
            r, g, b = px[x, y]
            total += 1
            if g > r + 4 and g > b + 3 and g > 195:
                green += 1
        rows.append(green / total if total else 0)
    return rows


def _find_highlight_band(rows: list[float], thresh: float = 0.30):
    """找连续的高亮带，返回 (start, end) 或 (-1, -1)"""
    best = (-1, -1)
    cur = -1
    for y, ratio in enumerate(rows):
        if ratio >= thresh:
            if cur < 0:
                cur = y
        else:
            if cur >= 0:
                if best[0] < 0 or (y - cur) > (best[1] - best[0]):
                    best = (cur, y)
                cur = -1
    if cur >= 0:
        if best[0] < 0 or (len(rows) - cur) > (best[1] - best[0]):
            best = (cur, len(rows))
    return best


def _ocr_lines(img) -> list[tuple[str, int]]:
    """OCR 菜单区，返回 [(文字, 中心Y_原图坐标)]"""
    import pytesseract
    from PIL import ImageOps

    SCALE = 1.6
    w, h = img.size
    big = img.resize((int(w * SCALE), int(h * SCALE)), 3)
    g = ImageOps.autocontrast(ImageOps.grayscale(big), cutoff=1)

    data = pytesseract.image_to_data(
        g, lang="chi_sim", config="--psm 6 --oem 3",
        output_type=pytesseract.Output.DICT)

    rows: dict[int, list] = {}
    for i in range(len(data["text"])):
        txt = (data["text"][i] or "").strip()
        if not txt:
            continue
        try:
            conf = float(data["conf"][i])
        except (TypeError, ValueError):
            continue
        if conf < 25:
            continue
        key = data["top"][i] // 24
        rows.setdefault(key, []).append(
            (data["left"][i], txt, data["top"][i], data["height"][i]))

    out = []
    for key in sorted(rows):
        items = sorted(rows[key])
        text = "".join(t for _, t, _, _ in items)
        top = min(t for _, _, t, _ in items)
        hh = max(x for _, _, _, x in items)
        cy = int((top + hh / 2) / SCALE)
        out.append((text, cy))
    return out


def detect() -> dict:
    """
    识别当前题型。

    优化：先用「纯像素」判断高亮在第几行（不用 OCR，约 30ms），
    菜单顺序固定为 朗读句子/交际应答/复述/表达，
    所以高亮行的序号直接对应题型。OCR 只在像素法失败时兜底。

    返回 {ok, menu, type, band, items, method, error}
    """
    from felocal import screen_ocr, winshot

    w = screen_ocr.find_ets_window()
    if not w:
        return {"ok": False, "error": "没找到 E听说 窗口"}

    if not winshot.ensure_visible(w["hwnd"]):
        return {"ok": False, "error": "无法让 E听说 显示到前台"}

    rect = winshot.current_rect(w["hwnd"]) or w["rect"]
    try:
        img = winshot.safe_grab(rect)
    except Exception as e:
        return {"ok": False, "error": f"截图失败: {e}"}
    if img is None:
        return {"ok": False, "error": "截图返回空"}

    # 裁菜单区（左侧窄条，纵向 4%~42%）
    W, H = img.size
    menu_img = img.crop((int(W * 0.005), int(H * 0.04),
                         int(W * 0.21), int(H * 0.42)))

    # ── 快速路径：纯像素判断高亮是第几行 ──
    rows = _highlight_rows(menu_img)
    bands = _find_all_bands(rows, thresh=0.30)

    if len(bands) == 1:
        # 单个高亮带 → 按纵向位置推算行号
        idx = _band_to_index(bands[0], menu_img.size[1], 4)
        if 0 <= idx < len(MENU_MAP):
            kw, stype = MENU_MAP[idx]
            return {
                "ok": True, "menu": kw, "type": stype,
                "band": list(bands[0]), "bandIndex": idx,
                "method": "pixel", "items": [],
            }

    # ── 兜底：OCR 定位 ──
    items = _ocr_lines(menu_img)
    if not items:
        return {"ok": False, "error": "菜单识别失败",
                "band": list(bands[0]) if bands else [-1, -1]}

    band = bands[0] if bands else (-1, -1)
    band_cy = (band[0] + band[1]) // 2 if band[0] >= 0 else -1

    target = None
    if band_cy >= 0:
        nearest = min(items, key=lambda x: abs(x[1] - band_cy))
        if abs(nearest[1] - band_cy) < menu_img.size[1] * 0.3:
            target = nearest[0]
    if not target:
        target = items[0][0]

    stype = ""
    for kw, st in MENU_MAP:
        if kw in target or target in kw:
            stype = st
            break

    return {
        "ok": bool(stype), "menu": target, "type": stype,
        "band": list(band), "method": "ocr", "items": items,
        "error": "" if stype else f"菜单 {target!r} 未映射",
    }


def _find_all_bands(rows: list[float], thresh: float = 0.30):
    """找所有连续高亮带"""
    bands = []
    cur = -1
    for y, ratio in enumerate(rows):
        if ratio >= thresh:
            if cur < 0:
                cur = y
        else:
            if cur >= 0:
                if y - cur >= 8:        # 至少 8px 高
                    bands.append((cur, y))
                cur = -1
    if cur >= 0 and len(rows) - cur >= 8:
        bands.append((cur, len(rows)))
    return bands


def _band_to_index(band, total_h: int, n_items: int) -> int:
    """
    按高亮带的纵向位置推算它是第几项。

    菜单是等距排列的：把可用高度分成 n_items 段，
    高亮带中心落在第几段就是第几项。
    """
    if band[0] < 0 or total_h <= 0:
        return -1
    cy = (band[0] + band[1]) / 2
    seg = total_h / n_items
    idx = int(cy / seg)
    return max(0, min(idx, n_items - 1))


if __name__ == "__main__":
    r = detect()
    print("=" * 58)
    if r.get("ok"):
        print(f"✓ 当前题型: {r['menu']}  →  {r['type']}")
    else:
        print(f"✗ {r.get('error')}")
    print(f"  高亮带: {r.get('band')}")
    print("  菜单项:")
    for text, cy in (r.get("items") or []):
        print(f"     y={cy:4d}  {text!r}")
