#!/usr/bin/env python3
"""ref_mask.py —— 参考图前景掩膜提取与颜色分区统计（细则 09 §1.4、05 §4.1、01 §2.6）。纯 Python + numpy，不依赖 Blender。

掩膜与分区只用于测量、取色与比对：不得用来生成任何几何或贴图（SKILL.md 硬性规则 1、2）。
  extract_mask     前景掩膜：有透明通道用透明通道；否则由图像四边估计背景色模型，按到背景的 Lab 色差取阈值（阈值由背景自身离散度决定），
                   取最大连通域并填洞。返回掩膜与质量指标（背景均匀度、边界贴边比例、前景占比），质量不足时 ok=False，不静默给出掩膜。
  color_regions    前景内的 Lab 颜色聚类（k-means，确定性初始化）：每类的面积占比、中位色、连通域数、质心。聚类只是分区的数据支撑，
                   部件划分仍须经解剖常理审查（references/review-protocol.md RP01）。
  region_table     给定部件标注图（每个部件一个整数标号）时，输出各部件面积占比、包围盒、质心与受光区中位色。
命令行：
  python ref_mask.py mask --image ref.png --out mask.png [--report mask.json]
  python ref_mask.py regions --image ref.png --mask mask.png --k 6 [--out labels.png] [--report regions.json]
  python ref_mask.py selfcheck
退出码：0 成功，1 质量不足或自检失败，2 输入错误。
"""
import argparse
import json
import sys

import numpy as np

import color_tools as ct
import metrics_image as mi
from abs_common import read_image, read_png, write_png


def _lab(img):
    rgb = np.asarray(img, dtype=np.float64)[..., :3]
    return ct.linear_to_lab(ct.srgb_to_linear(rgb.reshape(-1, 3))).reshape(rgb.shape[0], rgb.shape[1], 3)


def _otsu(x, bins=256):
    h, edges = np.histogram(x, bins=bins)
    p = h.astype(np.float64) / max(h.sum(), 1)
    w0 = np.cumsum(p); mu = np.cumsum(p * np.arange(bins)); mt = mu[-1]
    w1 = 1.0 - w0
    with np.errstate(divide="ignore", invalid="ignore"):
        var = (mt * w0 - mu) ** 2 / (w0 * w1)
    var[~np.isfinite(var)] = -1
    k = int(np.argmax(var))
    return float(edges[k + 1]), float(var[k] / max(((np.arange(bins) - mt) ** 2 * p).sum(), 1e-12))


def extract_mask(img, border_frac=0.03, min_separation=0.6, alpha_threshold=0.5):
    """img：(H, W, 3 或 4) 的 [0,1] 显示编码图。返回 (mask, info)。info["ok"] 为假的情形：背景不均匀、前景贴边过多、
    阈值的类间可分度不足、前景占比不合理。此时改用带透明通道的参考图或人工给出背景色，不得凭印象描边。"""
    a = np.asarray(img)
    if a.ndim != 3 or a.shape[2] not in (3, 4):
        raise ValueError("INPUT_ERROR: 图像须为 (H, W, 3) 或 (H, W, 4)")
    H, W = a.shape[:2]
    if min(H, W) < 16:
        raise ValueError("INPUT_ERROR: 图像过小")
    info = {"method": None, "ok": True, "reasons": []}
    if a.shape[2] == 4 and float(a[..., 3].min()) < alpha_threshold < float(a[..., 3].max()):
        mask = a[..., 3] > alpha_threshold
        info["method"] = "alpha"
    else:
        lab = _lab(a)
        b = max(2, int(round(border_frac * min(H, W))))
        border = np.concatenate([lab[:b].reshape(-1, 3), lab[-b:].reshape(-1, 3), lab[:, :b].reshape(-1, 3), lab[:, -b:].reshape(-1, 3)])
        med = np.median(border, axis=0)
        spread = float(np.percentile(np.linalg.norm(border - med, axis=1), 95))
        d = np.linalg.norm(lab - med, axis=2)
        _, sep = _otsu(d.reshape(-1))  # 最大类间方差只用来衡量可分度；阈值由背景模型决定，避免把与背景接近的浅色体区划出前景
        thr = max(3.0 * spread, 6.0)
        mask = d > thr
        info.update(method="border_background_otsu", background_lab=med.tolist(), background_spread_p95=spread, threshold_dE=thr, separability=sep)
        if spread > 12.0:
            info["ok"] = False; info["reasons"].append("背景不均匀（四边色差 P95 = %.1f）" % spread)
        if sep < min_separation:
            info["ok"] = False; info["reasons"].append("前景与背景的可分度不足（%.2f）" % sep)
    mask = mi.fill_holes(mi.largest_component(mask))
    if info["method"] != "alpha":
        near = float((d[mask] < 2.0 * thr).mean()) if mask.any() else 0.0
        info["near_background_fraction"] = near
        if near > 0.25:
            info["ok"] = False; info["reasons"].append("前景中有 %.0f%% 的像素与背景色接近，掩膜边界不可靠" % (100 * near))
    frac = float(mask.mean())
    edge = np.concatenate([mask[0], mask[-1], mask[:, 0], mask[:, -1]])
    info.update(foreground_fraction=frac, border_touch_fraction=float(edge.mean()))
    if not (0.02 <= frac <= 0.9):
        info["ok"] = False; info["reasons"].append("前景占比不合理（%.3f）" % frac)
    if info["border_touch_fraction"] > 0.02:
        info["ok"] = False; info["reasons"].append("主体被画面边缘裁切或背景误判（贴边比例 %.3f）；被裁切的视图只能作“仅局部”视图" % info["border_touch_fraction"])
    return mask, info


def color_regions(img, mask, k=6, iterations=30, lit_only=True):
    """前景内按 Lab 聚类。lit_only 为真时先剔除最暗与最亮各 5% 的像素（阴影与高光）再求类中心，随后把全部前景像素归入最近的类。
    返回 (标号图：背景 0、类别 1..k, 表)。表按面积占比降序，含每类中位色的十六进制、占比、连通域数、质心（像素）。"""
    if k < 2 or k > 32:
        raise ValueError("INPUT_ERROR: k 须在 2–32 之间")
    mask = np.asarray(mask, dtype=bool)
    if mask.sum() < 50 * k:
        raise ValueError("INPUT_ERROR: 前景像素过少")
    lab = _lab(img)
    X = lab[mask]
    core = X
    if lit_only:
        lo, hi = np.percentile(X[:, 0], [5, 95])
        core = X[(X[:, 0] >= lo) & (X[:, 0] <= hi)]
    order = np.argsort(core[:, 0], kind="stable")  # 确定性初始化：按明度分位取种子
    C = core[order[(np.linspace(0.5 / k, 1 - 0.5 / k, k) * len(core)).astype(int)]].copy()
    for _ in range(int(iterations)):
        lbl = np.argmin(((core[:, None, :] - C[None]) ** 2).sum(axis=2), axis=1)
        newC = np.array([core[lbl == j].mean(axis=0) if (lbl == j).any() else C[j] for j in range(k)])
        if np.allclose(newC, C, atol=1e-4):
            break
        C = newC
    full = np.zeros(mask.shape, dtype=np.int32)
    lbl_all = np.zeros(len(X), dtype=np.int64)
    for i in range(0, len(X), 200000):
        lbl_all[i:i + 200000] = np.argmin(((X[i:i + 200000, None, :] - C[None]) ** 2).sum(axis=2), axis=1)
    full[mask] = lbl_all + 1
    table = []
    ys, xs = np.nonzero(mask)
    for j in range(k):
        sel = lbl_all == j
        if not sel.any():
            continue
        comp, n = mi.label_components(full == j + 1)
        table.append({"label": j + 1, "area_fraction": float(sel.mean()), "median_lab": np.median(X[sel], axis=0).tolist(),
                      "median_hex": ct.lab_to_hex(np.median(X[sel], axis=0)), "components": int(n),
                      "centroid_px": [float(xs[sel].mean()), float(ys[sel].mean())]})
    table.sort(key=lambda r: -r["area_fraction"])
    return full, table


def region_table(img, labels):
    """labels：部件标注图（0 为背景）。返回每个部件的面积占比（相对全部前景）、包围盒、质心与受光区中位色。"""
    labels = np.asarray(labels)
    fg = labels > 0
    if not fg.any():
        raise ValueError("INPUT_ERROR: 标注图没有前景")
    lab = _lab(img)
    out = []
    for v in np.unique(labels[fg]):
        m = labels == v
        ys, xs = np.nonzero(m)
        Lm = lab[m]
        lo, hi = np.percentile(Lm[:, 0], [25, 95])
        lit = Lm[(Lm[:, 0] >= lo) & (Lm[:, 0] <= hi)]
        med = np.median(lit if len(lit) else Lm, axis=0)
        out.append({"label": int(v), "area_fraction": float(m.sum() / fg.sum()), "bbox": [int(xs.min()), int(ys.min()), int(xs.max()), int(ys.max())],
                    "centroid_px": [float(xs.mean()), float(ys.mean())], "lit_median_lab": med.tolist(), "lit_median_hex": ct.lab_to_hex(med)})
    total = sum(r["area_fraction"] for r in out)
    return {"parts": out, "area_fraction_sum": total, "covers_foreground": abs(total - 1.0) < 1e-9}


def selfcheck():
    res = {}
    H, W = 160, 240
    yy, xx = np.mgrid[0:H, 0:W]
    body = ((xx - 120) / 80.0) ** 2 + ((yy - 80) / 45.0) ** 2 < 1
    img = np.zeros((H, W, 3)); img[...] = (0.82, 0.84, 0.86)
    img[body] = (0.45, 0.30, 0.18)
    img[body & (yy > 95)] = (0.85, 0.80, 0.70)
    img[body & (((xx - 150) // 12 + (yy // 12)) % 4 == 0) & (yy <= 95)] = (0.12, 0.09, 0.07)
    m, info = extract_mask(img)
    res["mask_iou"] = bool(mi.silhouette_iou(m, body) > 0.98 and info["ok"])
    noisy = img.copy(); rng = np.random.default_rng(0)
    noisy[~body] = rng.random((int((~body).sum()), 3))
    res["noisy_background_flagged"] = bool(not extract_mask(noisy)[1]["ok"])
    cut = img.copy(); cut[:, :60] = (0.45, 0.30, 0.18)
    res["cropped_subject_flagged"] = bool(not extract_mask(cut)[1]["ok"])
    rgba = np.dstack([img, body.astype(float)])
    m2, info2 = extract_mask(rgba)
    res["alpha_used"] = bool(info2["method"] == "alpha" and np.array_equal(m2, body))
    lbl, tab = color_regions(img, body, 3)
    true = [float((body & (yy > 95)).sum()), float((body & (((xx - 150) // 12 + (yy // 12)) % 4 == 0) & (yy <= 95)).sum())]
    fr = sorted(r["area_fraction"] for r in tab)
    exp = sorted([true[0] / body.sum(), true[1] / body.sum(), 1 - sum(true) / body.sum()])
    res["regions_fractions"] = bool(len(tab) == 3 and np.allclose(fr, exp, atol=0.01) and abs(sum(fr) - 1) < 1e-9)
    res["regions_background_zero"] = bool((lbl[~body] == 0).all() and (lbl[body] > 0).all())
    rt = region_table(img, lbl)
    res["region_table_covers"] = bool(rt["covers_foreground"])
    bad = 0
    for fn, args in ((extract_mask, (np.zeros((4, 4, 3)),)), (color_regions, (img, body, 1)), (region_table, (img, np.zeros((H, W), int))), (extract_mask, (np.zeros((40, 40)),))):
        try:
            fn(*args)
        except ValueError:
            bad += 1
    res["bad_inputs_rejected"] = bad == 4
    return res


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd")
    a = sub.add_parser("mask"); a.add_argument("--image", required=True); a.add_argument("--out", required=True); a.add_argument("--report")
    a = sub.add_parser("regions"); a.add_argument("--image", required=True); a.add_argument("--mask", required=True); a.add_argument("--k", type=int, default=6)
    a.add_argument("--out"); a.add_argument("--report")
    sub.add_parser("selfcheck")
    args = ap.parse_args(argv)
    try:
        if args.cmd == "selfcheck":
            r = selfcheck()
            print(json.dumps(r, ensure_ascii=False, indent=1))
            return 0 if all(r.values()) else 1
        if args.cmd == "mask":
            m, info = extract_mask(read_image(args.image))
            write_png(args.out, (m * 255).astype(np.uint8))
            if args.report:
                json.dump(info, open(args.report, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
            print(json.dumps(info, ensure_ascii=False))
            return 0 if info["ok"] else 1
        if args.cmd == "regions":
            mk = read_png(args.mask)
            mk = (mk[..., 0] if mk.ndim == 3 else mk) > 0
            lbl, tab = color_regions(read_image(args.image), mk, args.k)
            if args.out:
                write_png(args.out, lbl.astype(np.uint8))
            if args.report:
                json.dump(tab, open(args.report, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
            print(json.dumps(tab, ensure_ascii=False))
            return 0
    except (ValueError, OSError) as e:
        print("INPUT_ERROR: %s" % str(e).replace("INPUT_ERROR: ", ""))
        return 2
    ap.print_help()
    return 2


if __name__ == "__main__":
    sys.exit(main())
