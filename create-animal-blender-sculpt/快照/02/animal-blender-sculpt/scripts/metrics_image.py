#!/usr/bin/env python3
"""metrics_image.py —— 图像类度量算子（纯 numpy，不依赖 Blender、渲染器或图形界面；09 §6.9）。

输入是渲染结果数组或掩膜，输出是数值。包含：
  - 09 §5.1 度量项 1–4：silhouette_iou、contour_distance、detail_ratio 及其区域版本；09 §5.7 symmetry_iou
  - 04 附录 A：norm_scale、silhouette_stats、band_energy、spectrum_slope、coherence、albedo_check、highlight_shift
  - 04 附录 B：flat_normal_fraction（V17）、bandpass_ncc（V18）、edge_roughness（V19）、cross_unit_ratio（V19）
  - 04 §3.4 width_profile（W(s) 剖面）、03 §9.1 mirror_correlation（花纹不镜像）、04 §9.2 autocorr_secondary_peak（V13）
所有产生通过或不通过结论的用法，使用前必须先通过 checker_selfproof.py 的自证。
命令行：python metrics_image.py iou --render a.png --ref b.png
        python metrics_image.py stats --mask m.png --lpx 2000
"""
import argparse
import json
import math
import sys

import numpy as np

from abs_common import P, mask_from_image, read_image


# ---------------- 基础算子 ----------------

def gaussian_blur(img, sigma):
    """可分离高斯模糊，边界反射。sigma 以像素计；sigma<=0 原样返回。"""
    a = np.asarray(img, dtype=np.float32)
    if sigma <= 0:
        return a.copy()
    r = max(1, int(math.ceil(3.0 * sigma)))
    x = np.arange(-r, r + 1, dtype=np.float32)
    k = np.exp(-(x * x) / (2.0 * sigma * sigma))
    k /= k.sum()

    def conv(arr, axis):
        pad = [(0, 0)] * arr.ndim
        pad[axis] = (r, r)
        p = np.pad(arr, pad, mode="reflect" if arr.shape[axis] > r else "edge")
        out = np.zeros_like(arr)
        for i, w in enumerate(k):
            sl = [slice(None)] * arr.ndim
            sl[axis] = slice(i, i + arr.shape[axis])
            out += w * p[tuple(sl)]
        return out

    return conv(conv(a, 0), 1)


def resize_area(img, fx, fy=None):
    """缩放（缩小用面积平均的近似：先按缩放比做高斯预滤波，再双线性取样）。"""
    a = np.asarray(img, dtype=np.float32)
    fy = fx if fy is None else fy
    h, w = a.shape[:2]
    nh, nw = max(1, int(round(h * fy))), max(1, int(round(w * fx)))
    if fx < 1 or fy < 1:
        a = gaussian_blur(a, 0.5 / min(fx, fy) - 0.5) if min(fx, fy) < 1 else a
    ys = (np.arange(nh) + 0.5) / fy - 0.5
    xs = (np.arange(nw) + 0.5) / fx - 0.5
    y0 = np.clip(np.floor(ys).astype(int), 0, h - 1); y1 = np.clip(y0 + 1, 0, h - 1)
    x0 = np.clip(np.floor(xs).astype(int), 0, w - 1); x1 = np.clip(x0 + 1, 0, w - 1)
    wy = np.clip(ys - y0, 0, 1)[:, None]; wx = np.clip(xs - x0, 0, 1)[None, :]
    if a.ndim == 3:
        wy, wx = wy[..., None], wx[..., None]
    top = a[y0][:, x0] * (1 - wx) + a[y0][:, x1] * wx
    bot = a[y1][:, x0] * (1 - wx) + a[y1][:, x1] * wx
    return top * (1 - wy) + bot * wy


def norm_scale(img, L_px_now, L_px_to=2000):
    """把图像缩放到统一的体长像素数（04 附录 A）。"""
    f = L_px_to / float(L_px_now)
    return resize_area(img, f, f)


def to_gray(img):
    a = np.asarray(img, dtype=np.float32)
    return a if a.ndim == 2 else a[..., :3].mean(axis=2)


def sobel(g):
    p = np.pad(np.asarray(g, dtype=np.float32), 1, mode="edge")
    gx = (p[:-2, 2:] + 2 * p[1:-1, 2:] + p[2:, 2:]) - (p[:-2, :-2] + 2 * p[1:-1, :-2] + p[2:, :-2])
    gy = (p[2:, :-2] + 2 * p[2:, 1:-1] + p[2:, 2:]) - (p[:-2, :-2] + 2 * p[:-2, 1:-1] + p[:-2, 2:])
    return gx, gy


def erode(mask, r):
    """方形结构元腐蚀 r 像素。"""
    m = np.asarray(mask, dtype=bool)
    if r <= 0:
        return m.copy()
    out = m.copy()
    for _ in range(int(r)):
        p = np.pad(out, 1, mode="constant", constant_values=False)
        out = p[1:-1, 1:-1] & p[:-2, 1:-1] & p[2:, 1:-1] & p[1:-1, :-2] & p[1:-1, 2:]
    return out


def dilate(mask, r):
    return ~erode(~np.asarray(mask, dtype=bool), r)


def fill_holes(mask):
    """孔洞填充：从边界向内泛洪背景，未被淹到的背景即孔洞。"""
    m = np.asarray(mask, dtype=bool)
    bg = ~m
    seed = np.zeros_like(m)
    seed[0, :], seed[-1, :], seed[:, 0], seed[:, -1] = bg[0, :], bg[-1, :], bg[:, 0], bg[:, -1]
    while True:
        p = np.pad(seed, 1, mode="constant", constant_values=False)
        grown = (p[1:-1, 1:-1] | p[:-2, 1:-1] | p[2:, 1:-1] | p[1:-1, :-2] | p[1:-1, 2:]) & bg
        if (grown == seed).all():
            break
        seed = grown
    return m | (bg & ~seed)


def label_components(mask):
    """4 邻域连通域标记。返回 (labels, n)，背景为 0。"""
    m = np.asarray(mask, dtype=bool)
    lab = np.where(m, np.arange(1, m.size + 1, dtype=np.int64).reshape(m.shape), 0)
    while True:
        p = np.pad(lab, 1, mode="constant", constant_values=0)
        nb = np.maximum.reduce([p[1:-1, 1:-1], p[:-2, 1:-1], p[2:, 1:-1], p[1:-1, :-2], p[1:-1, 2:]])
        new = np.where(m, nb, 0)
        if (new == lab).all():
            break
        lab = new
    ids = np.unique(lab[lab > 0])
    remap = np.zeros(int(lab.max()) + 1, dtype=np.int64)
    remap[ids] = np.arange(1, len(ids) + 1)
    return remap[lab], len(ids)


def keep_components(mask, min_area_frac=None):
    """保留面积不小于下限的全部连通块，不静默丢弃分离部件（09 §1.4）。返回 (mask, 丢弃块数)。"""
    if min_area_frac is None:
        min_area_frac = P("metrology", "min_component_area_frac")
    lab, n = label_components(mask)
    if n == 0:
        return np.zeros_like(lab, dtype=bool), 0
    areas = np.bincount(lab.ravel())[1:]
    keep = np.nonzero(areas >= min_area_frac * areas.sum())[0] + 1
    return np.isin(lab, keep), int(n - len(keep))


def boundary_points(mask):
    """前景中与背景 4 邻接的像素坐标 (N, 2)，列为 (x, y)。"""
    m = np.asarray(mask, dtype=bool)
    ys, xs = np.nonzero(m & ~erode(m, 1))
    return np.stack([xs, ys], axis=1).astype(np.float32)


def perimeter(mask):
    """周长估计：前景/背景裂缝边数 × π/4（各向同性修正）。只用于同一估计器下的比值。"""
    m = np.pad(np.asarray(mask, dtype=bool), 1, mode="constant", constant_values=False)
    edges = (m[1:, :] != m[:-1, :]).sum() + (m[:, 1:] != m[:, :-1]).sum()
    return float(edges) * math.pi / 4.0


def convex_hull(points):
    """单调链凸包。points: (N, 2)。返回逆时针顶点 (M, 2)。"""
    pts = np.unique(np.asarray(points, dtype=np.float64), axis=0)
    if len(pts) < 3:
        return pts
    pts = pts[np.lexsort((pts[:, 1], pts[:, 0]))]

    def half(seq):
        out = []
        for p in seq:
            while len(out) >= 2 and ((out[-1][0] - out[-2][0]) * (p[1] - out[-2][1]) - (out[-1][1] - out[-2][1]) * (p[0] - out[-2][0])) <= 0:
                out.pop()
            out.append(p)
        return out

    lo, up = half(pts), half(pts[::-1])
    return np.array(lo[:-1] + up[:-1])


def polygon_area(poly):
    x, y = poly[:, 0], poly[:, 1]
    return 0.5 * abs(float(np.dot(x, np.roll(y, -1)) - np.dot(y, np.roll(x, -1))))


def largest_component(mask):
    lab, n = label_components(mask)
    if n == 0:
        return np.zeros_like(lab, dtype=bool)
    areas = np.bincount(lab.ravel())[1:]
    return lab == (int(np.argmax(areas)) + 1)


# ---------------- 09 §5.1 度量项 ----------------

def silhouette_iou(mask_a, mask_b):
    """度量项 1：剪影 IoU。两掩膜须同尺寸、同一冻结相机。"""
    a, b = np.asarray(mask_a, dtype=bool), np.asarray(mask_b, dtype=bool)
    if a.shape != b.shape:
        raise ValueError("INPUT_ERROR: 掩膜尺寸不一致 %s vs %s" % (a.shape, b.shape))
    u = (a | b).sum()
    return float((a & b).sum() / u) if u else 0.0


def _nearest_dist(src, dst, chunk=2048):
    out = np.empty(len(src), dtype=np.float32)
    for i in range(0, len(src), chunk):
        d = src[i:i + chunk, None, :] - dst[None, :, :]
        out[i:i + chunk] = np.sqrt((d * d).sum(axis=2)).min(axis=1)
    return out


def contour_distance(mask_render, mask_ref, L_px):
    """度量项 2：渲染轮廓与参考轮廓的双向距离，返回中位数与 95 分位，以特征尺寸 L 的比例表示。"""
    a, b = boundary_points(mask_render), boundary_points(mask_ref)
    if len(a) == 0 or len(b) == 0:
        return {"median_L": float("inf"), "p95_L": float("inf")}
    d = np.concatenate([_nearest_dist(a, b), _nearest_dist(b, a)])
    return {"median_L": float(np.median(d) / L_px), "p95_L": float(np.percentile(d, 95) / L_px)}


def detail_stat(gray, region_mask, blur_px=None):
    """细节量统计 S：同一区域掩膜内，局部梯度幅值的中位数（先以 blur_px 模糊，区域向内侵蚀 2×尺度+2 像素）。"""
    if blur_px is None:
        blur_px = P("metrology", "detail_blur_px")
    g = gaussian_blur(to_gray(gray), blur_px)
    gx, gy = sobel(g)
    mag = np.hypot(gx, gy)
    inner = erode(region_mask, int(2 * blur_px + 2))
    if inner.sum() < 16:
        return None
    return float(np.median(mag[inner]))


def detail_ratio(render_gray, ref_gray, region_mask, blur_px=None):
    """度量项 3：r = S(渲染)/S(参考)。只是审计统计，不得用来产生任何几何或贴图（09 §5.2）。
    返回 None 表示区域过小、不可测。"""
    sr = detail_stat(render_gray, region_mask, blur_px)
    sf = detail_stat(ref_gray, region_mask, blur_px)
    if sr is None or sf is None or sf <= 1e-9:
        return None
    return float(sr / sf)


def region_metrics(render_mask, ref_mask, render_gray, ref_gray, region_mask, L_px):
    """度量项 4：度量项 1–3 在区域掩膜内的值。"""
    rm = np.asarray(region_mask, dtype=bool)
    return {
        "iou": silhouette_iou(np.asarray(render_mask, dtype=bool) & rm, np.asarray(ref_mask, dtype=bool) & rm),
        "contour": contour_distance(np.asarray(render_mask, dtype=bool) & rm, np.asarray(ref_mask, dtype=bool) & rm, L_px),
        "detail_ratio": detail_ratio(render_gray, ref_gray, rm & np.asarray(ref_mask, dtype=bool)),
    }


def symmetry_iou(mask, axis_x=None):
    """09 §5.7 对称度：把掩膜绕竖直对称轴镜像后与原掩膜求 IoU。axis_x 未声明时取掩膜质心列并返回估计方式。"""
    m = np.asarray(mask, dtype=bool)
    how = "declared"
    if axis_x is None:
        xs = np.nonzero(m)[1]
        if len(xs) == 0:
            return {"symmetry": 0.0, "axis_x": None, "axis_source": "empty"}
        axis_x = float(xs.mean())
        how = "centroid"
    w = m.shape[1]
    src = np.round(2 * axis_x - np.arange(w)).astype(int)
    valid = (src >= 0) & (src < w)
    mir = np.zeros_like(m)
    mir[:, valid] = m[:, src[valid]]
    return {"symmetry": silhouette_iou(m, mir), "axis_x": float(axis_x), "axis_source": how}


def xor_image(mask_a, mask_b):
    """剪影异或图（图版用）：uint8，a 独有=1，b 独有=2，共有=3。"""
    a, b = np.asarray(mask_a, dtype=bool), np.asarray(mask_b, dtype=bool)
    return (a.astype(np.uint8) + 2 * b.astype(np.uint8))


def outside_change(before, after, influence_mask):
    """修复局部性核验（09 §8.2）：影响域之外的差异面积占比与差异像素的最大 ΔE00。before/after 为 sRGB [0,1]。"""
    from color_tools import delta_e2000, srgb_to_lab
    b, a = np.asarray(before, dtype=np.float32)[..., :3], np.asarray(after, dtype=np.float32)[..., :3]
    out = ~np.asarray(influence_mask, dtype=bool)
    de = delta_e2000(srgb_to_lab(b), srgb_to_lab(a))
    changed = (de > 1.0) & out
    return {"area_frac": float(changed.sum() / de.size), "max_deltaE00": float(de[out].max()) if out.any() else 0.0}


# ---------------- 04 附录 A ----------------

def silhouette_stats(mask, L_px):
    """V1：solidity、轮廓粗糙比 R_c、凸缺陷深度（除以 L_px）。mask 为主体掩膜，取最大连通域。"""
    m = largest_component(mask)
    pts = boundary_points(m)
    if len(pts) < 3:
        raise ValueError("INPUT_ERROR: 掩膜为空或过小")
    hull = convex_hull(pts)
    solidity = float(m.sum() / max(polygon_area(hull) + 0.5 * len(hull), 1.0))
    sm = gaussian_blur(m.astype(np.float32), 0.004 * L_px) > 0.5
    R_c = perimeter(m) / max(perimeter(largest_component(sm)), 1e-9)
    # 凸缺陷：轮廓点到所属凸包边的距离，按凸包边分组取最大
    depths = []
    n = len(hull)
    for i in range(n):
        p, q = hull[i], hull[(i + 1) % n]
        e = q - p
        ln = float(np.hypot(*e))
        if ln < 2:
            continue
        t = ((pts - p) @ e) / (ln * ln)
        sel = (t > 0) & (t < 1)
        if not sel.any():
            continue
        d = np.abs((pts[sel, 0] - p[0]) * e[1] - (pts[sel, 1] - p[1]) * e[0]) / ln
        near = d[d < 0.5 * ln]
        if len(near) and near.max() > 1.0:
            depths.append(float(near.max() / L_px))
    return dict(solidity=min(solidity, 1.0), R_c=float(R_c), defect_depths=depths)


def band_energy(gray, L_px=2000):
    """V6：三个频带能量（DoG 带通）：宏观 L/12~L/4，中观 L/60~L/12，微观 L/300~L/60。"""
    g = to_gray(gray)
    bands = [(L_px / 12, L_px / 4), (L_px / 60, L_px / 12), (L_px / 300, L_px / 60)]
    return [float(np.mean((gaussian_blur(g, max(lo / 2, 0.5)) - gaussian_blur(g, max(hi / 2, 0.5))) ** 2)) for lo, hi in bands]


def spectrum_slope(gray, f_lo=0.01, f_hi=0.25, nbins=16):
    """V7：径向功率谱斜率（对数坐标线性拟合）。"""
    g = to_gray(gray).astype(np.float64)
    g = g - g.mean()
    win = np.outer(np.hanning(g.shape[0]), np.hanning(g.shape[1]))
    Pw = np.abs(np.fft.fftshift(np.fft.fft2(g * win))) ** 2
    h, w = Pw.shape
    y, x = np.indices(Pw.shape)
    r = np.hypot((y - h / 2) / h, (x - w / 2) / w)
    bins = np.logspace(np.log10(f_lo), np.log10(f_hi), nbins + 1)
    idx = np.digitize(r.ravel(), bins) - 1
    ok = (idx >= 0) & (idx < nbins)
    s = np.bincount(idx[ok], Pw.ravel()[ok], nbins)
    n = np.bincount(idx[ok], minlength=nbins)
    good = (n > 0) & (s > 0)
    if good.sum() < 3:
        raise ValueError("INPUT_ERROR: 图像过小，无法估计谱斜率")
    fc = np.sqrt(bins[:-1] * bins[1:])[good]
    return float(np.polyfit(np.log(fc), np.log(s[good] / n[good]), 1)[0])


def coherence(gray, sg=1.0, sw=8.0):
    """V8：结构张量相干度；theta 为梯度主方向，毛羽走向 = theta + 90 度。返回 (平均相干度, theta 图)。"""
    g = gaussian_blur(to_gray(gray), sg)
    gx, gy = sobel(g)
    jxx, jyy, jxy = gaussian_blur(gx * gx, sw), gaussian_blur(gy * gy, sw), gaussian_blur(gx * gy, sw)
    coh = np.sqrt((jxx - jyy) ** 2 + 4 * jxy ** 2) / (jxx + jyy + 1e-9)
    theta = 0.5 * np.arctan2(2 * jxy, jxx - jyy)
    return float(coh.mean()), theta


def albedo_check(img_rgb, mask):
    """V9（04 §6.1）：albedo 明度 L* 应在物理边界内；返回分位数与越界像素占比。img_rgb 为 sRGB，uint8 或 [0,1]。"""
    a = np.asarray(img_rgb)
    v = a[np.asarray(mask) > 0][..., :3].astype(np.float32)
    if a.dtype == np.uint8:
        v = v / 255.0
    if len(v) == 0:
        raise ValueError("INPUT_ERROR: 掩膜为空")
    lo, hi = P("material", "albedo_Lstar_range")
    lin = np.where(v <= 0.04045, v / 12.92, ((v + 0.055) / 1.055) ** 2.4)
    Y = 0.2126 * lin[:, 0] + 0.7152 * lin[:, 1] + 0.0722 * lin[:, 2]
    L = np.where(Y > 216 / 24389, 116 * np.cbrt(Y) - 16, Y * 24389 / 27)
    return dict(L_p01=float(np.percentile(L, 1)), L_p99=float(np.percentile(L, 99)),
                frac_lt11=float((L < lo).mean()), frac_gt95=float((L > hi).mean()))


def highlight_shift(img_a, img_b, eye_mask, eye_d_px, thr=0.95):
    """EY-4：键光转 90 度前后的眼内高光质心位移 / 眼径；返回 None 表示无高光，判失败。"""
    def cen(img):
        a = np.asarray(img, dtype=np.float32)
        lum = a[..., :3].mean(axis=2)
        if lum.max() > 1.5:
            lum = lum / 255.0
        ys, xs = np.nonzero((lum > thr) & (np.asarray(eye_mask) > 0))
        return None if len(xs) == 0 else np.array([xs.mean(), ys.mean()])
    a, b = cen(img_a), cen(img_b)
    return None if a is None or b is None else float(np.linalg.norm(a - b) / eye_d_px)


# ---------------- 04 附录 B ----------------

def flat_normal_fraction(normal_rgb, mask, deg=2.0):
    """V17：切线空间法线图中偏离平坦方向 (0,0,1) 小于 deg 度的像素占比。normal_rgb 为 uint8/uint16 或 [0,1]。"""
    a = np.asarray(normal_rgb)
    scale = 255.0 if a.dtype == np.uint8 else (65535.0 if a.dtype == np.uint16 else 1.0)
    n = a[..., :3].astype(np.float32) / scale * 2.0 - 1.0
    n /= np.linalg.norm(n, axis=2, keepdims=True) + 1e-9
    ang = np.degrees(np.arccos(np.clip(n[..., 2], -1, 1)))
    sel = np.asarray(mask) > 0
    if not sel.any():
        raise ValueError("INPUT_ERROR: 掩膜为空")
    return float((ang[sel] < deg).mean())


def bandpass_ncc(a_gray, b_gray, L_px=2000):
    """V18：带通后的归一化互相关最大值，用于发现参考照片被贴入；两图须已对齐并缩放到同一 L_px。
    在 ±1% L_px 的平移范围内搜索最大值。"""
    def bp(g):
        g = to_gray(g)
        return gaussian_blur(g, L_px / 600.0) - gaussian_blur(g, L_px / 120.0)
    a, b = bp(a_gray), bp(b_gray)
    if a.shape != b.shape:
        raise ValueError("INPUT_ERROR: 两图尺寸不一致")
    m = max(1, int(0.01 * L_px))
    if min(a.shape) <= 2 * m + 4:
        raise ValueError("INPUT_ERROR: 图像过小")
    t = b[m:-m, m:-m]
    t = (t - t.mean()) / (t.std() + 1e-9)
    best = -1.0
    step = max(1, m // 8)
    for dy in range(0, 2 * m + 1, step):
        for dx in range(0, 2 * m + 1, step):
            w = a[dy:dy + t.shape[0], dx:dx + t.shape[1]]
            w = (w - w.mean()) / (w.std() + 1e-9)
            best = max(best, float((w * t).mean()))
    return best


def edge_roughness(mask, unit_px):
    """V19：图案边界（二值掩膜）的轮廓粗糙比 = 原周长 / 以 unit_px 一半平滑后的周长。"""
    m = np.asarray(mask) > 0
    sm = gaussian_blur(m.astype(np.float32), unit_px / 2.0) > 0.5
    return float(perimeter(m) / max(perimeter(sm), 1e-9))


def cross_unit_ratio(pattern_mask, unit_labels):
    """V19：被图案边界穿过的鳞或羽单元占比；unit_labels 为 ID 通道中的单元编号（0 为背景）。"""
    lab = np.asarray(unit_labels)
    pm = (np.asarray(pattern_mask) > 0).astype(np.float64)
    n_lab = int(lab.max()) + 1
    cnt = np.bincount(lab.ravel(), minlength=n_lab).astype(np.float64)
    s = np.bincount(lab.ravel(), weights=pm.ravel(), minlength=n_lab)
    ids = np.nonzero(cnt[1:] > 0)[0] + 1
    if len(ids) == 0:
        return 0.0
    f = s[ids] / cnt[ids]
    return float(((f > 0.15) & (f < 0.85)).sum() / len(ids))


# ---------------- 其他闸口度量 ----------------

def width_profile(mask, n_stations=8, axis="x"):
    """04 §3.4 W(s)：沿主轴等分 n_stations 个站位，返回每站位的垂直方向宽度（像素）。调用方除以 L_px。"""
    if n_stations < 2:
        raise ValueError("INPUT_ERROR: 站位数须 >= 2")
    m = np.asarray(mask, dtype=bool)
    if axis == "y":
        m = m.T
    cols = np.nonzero(m.any(axis=0))[0]
    if len(cols) == 0:
        raise ValueError("INPUT_ERROR: 掩膜为空")
    xs = np.linspace(cols[0], cols[-1], n_stations + 2)[1:-1]
    return [float(m[:, int(round(x))].sum()) for x in xs]


def mirror_correlation(left, right):
    """03 §9.1 花纹不镜像：把右侧图水平翻转后与左侧求皮尔逊相关系数。两图须同尺寸、同体区展开。"""
    a = to_gray(left).astype(np.float64)
    b = to_gray(right)[:, ::-1].astype(np.float64)
    if a.shape != b.shape:
        raise ValueError("INPUT_ERROR: 左右图尺寸不一致")
    a, b = a - a.mean(), b - b.mean()
    den = math.sqrt(float((a * a).sum() * (b * b).sum()))
    return float((a * b).sum() / den) if den > 0 else 0.0


def autocorr_secondary_peak(gray, exclude_px=None):
    """V13 重复性：归一化自相关除原点邻域外的次峰（发现重复贴图）。exclude_px 为原点邻域半径，默认取短边的 1/16。"""
    g = to_gray(gray).astype(np.float64)
    g = g - g.mean()
    F = np.fft.fft2(g)
    ac = np.fft.fftshift(np.real(np.fft.ifft2(F * np.conj(F))))
    ac /= ac.max() + 1e-12
    h, w = ac.shape
    r = exclude_px if exclude_px is not None else max(2, min(h, w) // 16)
    y, x = np.indices(ac.shape)
    ac[np.hypot(y - h // 2, x - w // 2) <= r] = -1.0
    return float(ac.max())


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd")
    a = sub.add_parser("iou"); a.add_argument("--render", required=True); a.add_argument("--ref", required=True); a.add_argument("--lpx", type=float)
    a = sub.add_parser("stats"); a.add_argument("--mask", required=True); a.add_argument("--lpx", type=float, required=True)
    args = ap.parse_args(argv)
    try:
        if args.cmd == "iou":
            ma, mb = mask_from_image(read_image(args.render)), mask_from_image(read_image(args.ref))
            out = {"iou": silhouette_iou(ma, mb)}
            if args.lpx:
                out["contour"] = contour_distance(ma, mb, args.lpx)
            print(json.dumps(out, ensure_ascii=False))
            return 0
        if args.cmd == "stats":
            print(json.dumps(silhouette_stats(mask_from_image(read_image(args.mask)), args.lpx), ensure_ascii=False))
            return 0
    except (ValueError, OSError) as e:
        print("INPUT_ERROR: %s" % e)
        return 2
    ap.print_help()
    return 2


if __name__ == "__main__":
    sys.exit(main())
