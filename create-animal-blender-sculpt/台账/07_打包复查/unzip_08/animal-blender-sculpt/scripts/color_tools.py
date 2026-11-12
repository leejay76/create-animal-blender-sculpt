#!/usr/bin/env python3
"""color_tools.py —— 色彩换算、色差、颜色角色先验投影与色彩标尺评估（细则 08 §5.2、§5.3、§5.5、§6）。

纯 Python + numpy，不依赖 Blender。
命令行：
  python color_tools.py project --hex "#RRGGBB" --role fur_melanin [--anchor-hex "#RRGGBB"]
  python color_tools.py deltae --a "#RRGGBB" --b "#RRGGBB"
  python color_tools.py ruler --cards cards.json        # 评估色彩标尺渲染读数
退出码：0 通过，1 不通过，2 输入错误。
"""
import argparse
import json
import math
import sys

import numpy as np

from abs_common import FAIL, PASS, P, checker_result, load_config, log_line

D65 = np.array([0.95047, 1.0, 1.08883])
M_RGB2XYZ = np.array([[0.4124564, 0.3575761, 0.1804375],
                      [0.2126729, 0.7151522, 0.0721750],
                      [0.0193339, 0.1191920, 0.9503041]])
M_XYZ2RGB = np.linalg.inv(M_RGB2XYZ)


def srgb_to_linear(c):
    """IEC 61966-2-1 分段公式（不是 gamma 2.2）。输入输出 [0,1]。全链只调用一次。"""
    c = np.asarray(c, dtype=np.float64)
    return np.where(c <= 0.04045, c / 12.92, ((c + 0.055) / 1.055) ** 2.4)


def linear_to_srgb(c):
    c = np.asarray(c, dtype=np.float64)
    c = np.clip(c, 0.0, None)
    return np.where(c <= 0.0031308, c * 12.92, 1.055 * np.power(c, 1 / 2.4) - 0.055)


def hex_to_srgb(h):
    h = h.strip().lstrip("#")
    if len(h) != 6:
        raise ValueError("INPUT_ERROR: 十六进制色值须为 #RRGGBB: %r" % h)
    return np.array([int(h[i:i + 2], 16) for i in (0, 2, 4)], dtype=np.float64) / 255.0


def srgb_to_hex(c):
    v = np.clip(np.round(np.asarray(c, dtype=np.float64) * 255.0), 0, 255).astype(int)
    return "#%02X%02X%02X" % tuple(v)


def linear_to_lab(rgb_lin):
    xyz = np.asarray(rgb_lin, dtype=np.float64) @ M_RGB2XYZ.T / D65
    e, k = 216 / 24389, 24389 / 27
    f = np.where(xyz > e, np.cbrt(xyz), (k * xyz + 16) / 116)
    return np.stack([116 * f[..., 1] - 16, 500 * (f[..., 0] - f[..., 1]), 200 * (f[..., 1] - f[..., 2])], axis=-1)


def lab_to_linear(lab):
    lab = np.asarray(lab, dtype=np.float64)
    fy = (lab[..., 0] + 16) / 116
    fx = fy + lab[..., 1] / 500
    fz = fy - lab[..., 2] / 200
    e, k = 216 / 24389, 24389 / 27

    def inv(f):
        return np.where(f ** 3 > e, f ** 3, (116 * f - 16) / k)

    xyz = np.stack([inv(fx), np.where(lab[..., 0] > k * e, fy ** 3, lab[..., 0] / k), inv(fz)], axis=-1) * D65
    return xyz @ M_XYZ2RGB.T


def srgb_to_lab(c):
    return linear_to_lab(srgb_to_linear(c))


def hex_to_lab(h):
    return srgb_to_lab(hex_to_srgb(h))


def lab_to_hex(lab):
    return srgb_to_hex(linear_to_srgb(lab_to_linear(lab)))


def lab_to_lch(lab):
    lab = np.asarray(lab, dtype=np.float64)
    c = np.hypot(lab[..., 1], lab[..., 2])
    h = np.degrees(np.arctan2(lab[..., 2], lab[..., 1])) % 360.0
    return np.stack([lab[..., 0], c, h], axis=-1)


def lch_to_lab(lch):
    lch = np.asarray(lch, dtype=np.float64)
    h = np.radians(lch[..., 2])
    return np.stack([lch[..., 0], lch[..., 1] * np.cos(h), lch[..., 1] * np.sin(h)], axis=-1)


def delta_e2000(lab1, lab2):
    """CIEDE2000（ΔE00）。支持广播。"""
    l1, a1, b1 = [np.asarray(lab1, dtype=np.float64)[..., i] for i in range(3)]
    l2, a2, b2 = [np.asarray(lab2, dtype=np.float64)[..., i] for i in range(3)]
    c1, c2 = np.hypot(a1, b1), np.hypot(a2, b2)
    cb = (c1 + c2) / 2
    g = 0.5 * (1 - np.sqrt(cb ** 7 / (cb ** 7 + 25.0 ** 7)))
    a1p, a2p = (1 + g) * a1, (1 + g) * a2
    c1p, c2p = np.hypot(a1p, b1), np.hypot(a2p, b2)
    h1p = np.degrees(np.arctan2(b1, a1p)) % 360
    h2p = np.degrees(np.arctan2(b2, a2p)) % 360
    dlp = l2 - l1
    dcp = c2p - c1p
    dh = h2p - h1p
    dh = np.where(dh > 180, dh - 360, np.where(dh < -180, dh + 360, dh))
    dh = np.where((c1p * c2p) == 0, 0.0, dh)
    dhp = 2 * np.sqrt(c1p * c2p) * np.sin(np.radians(dh) / 2)
    lbp = (l1 + l2) / 2
    cbp = (c1p + c2p) / 2
    hsum = h1p + h2p
    hbp = np.where(np.abs(h1p - h2p) > 180, np.where(hsum < 360, hsum + 360, hsum - 360), hsum) / 2
    hbp = np.where((c1p * c2p) == 0, hsum, hbp)
    t = (1 - 0.17 * np.cos(np.radians(hbp - 30)) + 0.24 * np.cos(np.radians(2 * hbp))
         + 0.32 * np.cos(np.radians(3 * hbp + 6)) - 0.20 * np.cos(np.radians(4 * hbp - 63)))
    dth = 30 * np.exp(-(((hbp - 275) / 25) ** 2))
    rc = 2 * np.sqrt(cbp ** 7 / (cbp ** 7 + 25.0 ** 7))
    sl = 1 + 0.015 * (lbp - 50) ** 2 / np.sqrt(20 + (lbp - 50) ** 2)
    sc = 1 + 0.045 * cbp
    sh = 1 + 0.015 * cbp * t
    rt = -np.sin(np.radians(2 * dth)) * rc
    return np.sqrt((dlp / sl) ** 2 + (dcp / sc) ** 2 + (dhp / sh) ** 2 + rt * (dcp / sc) * (dhp / sh))


def metric_hue_diff(lab1, lab2):
    """度量色相差 ΔH* = 2√(C·C′)·sin(Δh/2)（08 §5.5），返回绝对值。"""
    l1, l2 = lab_to_lch(lab1), lab_to_lch(lab2)
    dh = np.radians(((l2[..., 2] - l1[..., 2] + 180) % 360) - 180)
    return np.abs(2 * np.sqrt(l1[..., 1] * l2[..., 1]) * np.sin(dh / 2))


def _clamp_hue(h, lo, hi):
    """把色相角夹进区间 [lo, hi]（区间不跨 0°），夹到较近的一端。"""
    if lo <= h <= hi:
        return h
    d_lo = min(abs(h - lo), 360 - abs(h - lo))
    d_hi = min(abs(h - hi), 360 - abs(h - hi))
    return lo if d_lo <= d_hi else hi


def project_to_prior(hex_color, role, anchor_hex=None, cfg=None):
    """把估计色投影进“锚点邻域 ∩ 角色先验 ∩ 物理边界”（08 §5.2 合并规则）。

    在 Lab 中夹明度、彩度与色相；留安全余量并检验 8 位十六进制取整后仍在框内。
    返回 dict：final_hex、prior_clamped、lab、role。
    """
    cfg = cfg or load_config()
    roles = cfg["color_roles"]
    if role not in roles or role.startswith("_"):
        raise ValueError("INPUT_ERROR: 未登记的颜色角色 %r；新角色按 08 §5.2 建表规程追加，不放宽已有范围" % role)
    pr = roles[role]
    phys = P("material", "albedo_Lstar_range", cfg)
    metal = bool(pr.get("metal"))
    l_lo, l_hi = pr["L"]
    if not metal:
        l_lo, l_hi = max(l_lo, phys[0]), min(l_hi, phys[1])
    c_lo, c_hi = pr["C"]
    lch = lab_to_lch(hex_to_lab(hex_color)).astype(float)
    orig = lch.copy()
    hrange = pr.get("h")
    anchor = lab_to_lch(hex_to_lab(anchor_hex)) if anchor_hex else None
    margin_lc, margin_h = 0.8, 1.5
    for _ in range(12):
        l = min(max(orig[0], l_lo + margin_lc), l_hi - margin_lc)
        c = min(max(orig[1], c_lo + (margin_lc if c_lo > 0 else 0.0)), c_hi - margin_lc)
        h = orig[2]
        if isinstance(hrange, list):
            if orig[1] < 8 and c_lo == 0:
                pass  # 近中性估计只按彩度判断
            elif orig[1] < 8:
                h = (hrange[0] + hrange[1]) / 2.0  # 近中性估计落到有色角色：取区间中心色相
            else:
                h = _clamp_hue(h, hrange[0] + margin_h, hrange[1] - margin_h)
        if anchor is not None:
            tol = P("color_pipeline", "anchor_hue_tol_deg", cfg)
            if anchor[1] >= 8:
                dh = ((h - anchor[2] + 180) % 360) - 180
                h = (anchor[2] + max(-tol, min(tol, dh))) % 360
                c = min(max(c, 0.6 * anchor[1]), 1.5 * anchor[1] + 4)
            else:
                c = min(c, anchor[1] + 3)
            c = min(max(c, c_lo), c_hi)
        cand = np.array([l, max(c, 0.0), h % 360])
        hx = lab_to_hex(lch_to_lab(cand))
        back = lab_to_lch(hex_to_lab(hx))
        ok = (l_lo <= back[0] <= l_hi) and (c_lo - 1e-6 <= back[1] <= c_hi)
        if ok and isinstance(hrange, list) and back[1] >= 8:
            ok = hrange[0] <= back[2] <= hrange[1]
        if ok:
            clamped = bool(delta_e2000(lch_to_lab(orig), lch_to_lab(back)) > 1.0)
            return {"role": role, "final_hex": hx, "prior_clamped": clamped,
                    "lab": [round(float(x), 3) for x in lch_to_lab(back)],
                    "input_hex": hex_color.upper(), "evidence_required": bool(pr.get("evidence_required"))}
        margin_lc += 0.6
        margin_h += 1.0
    raise RuntimeError("先验投影未收敛：角色 %s 的框过窄，核对角色表" % role)


def equivalent_color_linear(hex_bright, hex_base, alpha):
    """等效色兜底（08 §5.4）：C_eff = α·C_亮 + (1 − α)·C_底，在线性空间混合。"""
    if not (0.0 <= alpha <= 1.0):
        raise ValueError("INPUT_ERROR: alpha 须在 [0,1]")
    lin = alpha * srgb_to_linear(hex_to_srgb(hex_bright)) + (1 - alpha) * srgb_to_linear(hex_to_srgb(hex_base))
    return srgb_to_hex(linear_to_srgb(lin))


def evaluate_ruler(cards, cfg=None):
    """评估色彩标尺（08 §5.5）。

    cards: {"view_transform": "Standard", "orientations": {"key|up|shade": {
              "gray": [{"albedo_srgb": 51|118|230, "rendered_srgb": [r,g,b]}...],
              "palette": [{"albedo_hex": "#..", "rendered_srgb": [r,g,b]}...]}},
            "texture_vs_slot": [{"tex_srgb": [..], "slot_srgb": [..]}...]}
    rendered_srgb 为显示编码值 [0,1]。按每个朝向的中灰卡求辐照度系数 k，把每张卡预测为“反照率 × k”。
    """
    cfg = cfg or load_config()
    cp = cfg["color_pipeline"]
    recs = []
    vt_ok = cards.get("view_transform") == cp["view_transform"]["v"]
    recs.append(checker_result("RULER.view_transform", PASS if vt_ok else FAIL, cards.get("view_transform"),
                               cp["view_transform"]["v"], fail_code=None if vt_ok else "BELOW_THRESHOLD"))
    for name, o in cards.get("orientations", {}).items():
        grays = sorted(o["gray"], key=lambda g: g["albedo_srgb"])
        if len(grays) != 3:
            raise ValueError("INPUT_ERROR: 每个朝向须有 3 块灰卡")
        alb = [float(srgb_to_linear(g["albedo_srgb"] / 255.0)) for g in grays]
        ren = [srgb_to_linear(np.array(g["rendered_srgb"], dtype=float)) for g in grays]
        k = float(ren[1].mean() / alb[1])
        worst_ab = 0.0
        for g, r in zip(grays, ren):
            lab = linear_to_lab(r)
            if lab[0] >= 10:
                worst_ab = max(worst_ab, abs(lab[1]), abs(lab[2]))
        lim = cp["ruler_gray_ab_max"]["v"]
        recs.append(checker_result("RULER.%s.gray_cast" % name, PASS if worst_ab <= lim else FAIL, worst_ab, "<= %s" % lim,
                                   fail_code=None if worst_ab <= lim else "BELOW_THRESHOLD", note="光不中性则修白平衡，不改调色板"))
        ratio = (ren[0].mean() / ren[2].mean()) / (alb[0] / alb[2])
        tol = cp["ruler_gray_linearity_tol"]["v"]
        ok = abs(ratio - 1) <= tol
        recs.append(checker_result("RULER.%s.gray_linearity" % name, PASS if ok else FAIL, float(ratio), "1 ± %s" % tol,
                                   fail_code=None if ok else "BELOW_THRESHOLD", note="有胶片曲线或暗部压缩"))
        for i, c in enumerate(o.get("palette", [])):
            a_lin = srgb_to_linear(hex_to_srgb(c["albedo_hex"]))
            pred = linear_to_lab(a_lin * k)
            r_srgb = np.array(c["rendered_srgb"], dtype=float)
            got = linear_to_lab(srgb_to_linear(r_srgb))
            clip_lim = cp["ruler_clip_max"]["v"]
            clipped = float(r_srgb.max()) >= clip_lim
            if name != "shade":
                recs.append(checker_result("RULER.%s.clip[%d]" % (name, i), FAIL if clipped else PASS, float(r_srgb.max()),
                                           "< %s" % clip_lim, fail_code="BELOW_THRESHOLD" if clipped else None, note="溢出则降曝光"))
            pc, gc = lab_to_lch(pred), lab_to_lch(got)
            a_c = lab_to_lch(linear_to_lab(a_lin))[1]
            if a_c >= 10 and pc[0] >= 12 and not clipped:
                cr = float(gc[1] / max(pc[1], 1e-9))
                lo, hi = cp["ruler_chroma_ratio"]["v"]
                ok = lo <= cr <= hi
                recs.append(checker_result("RULER.%s.chroma_ratio[%d]" % (name, i), PASS if ok else FAIL, cr, [lo, hi],
                                           fail_code=None if ok else "BELOW_THRESHOLD"))
                dh = float(metric_hue_diff(pred, got))
                lim = cp["ruler_hue_dH_max"]["v"]
                recs.append(checker_result("RULER.%s.hue_dH[%d]" % (name, i), PASS if dh <= lim else FAIL, dh, "<= %s" % lim,
                                           fail_code=None if dh <= lim else "BELOW_THRESHOLD"))
    for i, t in enumerate(cards.get("texture_vs_slot", [])):
        de = float(delta_e2000(srgb_to_lab(np.array(t["tex_srgb"], dtype=float)), srgb_to_lab(np.array(t["slot_srgb"], dtype=float))))
        lim = cp["ruler_tex_slot_deltaE_max"]["v"]
        recs.append(checker_result("RULER.tex_vs_slot[%d]" % i, PASS if de <= lim else FAIL, de, "<= %s" % lim,
                                   fail_code=None if de <= lim else "BELOW_THRESHOLD", note="转换次数错了"))
    return recs


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd")
    a = sub.add_parser("project"); a.add_argument("--hex", required=True); a.add_argument("--role", required=True); a.add_argument("--anchor-hex")
    a = sub.add_parser("deltae"); a.add_argument("--a", required=True); a.add_argument("--b", required=True)
    a = sub.add_parser("ruler"); a.add_argument("--cards", required=True); a.add_argument("--out")
    args = ap.parse_args(argv)
    try:
        if args.cmd == "project":
            print(json.dumps(project_to_prior(args.hex, args.role, args.anchor_hex), ensure_ascii=False))
            return 0
        if args.cmd == "deltae":
            print(json.dumps({"deltaE00": float(delta_e2000(hex_to_lab(args.a), hex_to_lab(args.b)))}))
            return 0
        if args.cmd == "ruler":
            with open(args.cards, encoding="utf-8") as f:
                recs = evaluate_ruler(json.load(f))
            for r in recs:
                log_line(r)
            if args.out:
                with open(args.out, "w", encoding="utf-8") as f:
                    json.dump(recs, f, ensure_ascii=False, indent=1)
            return 0 if all(r["status"] == PASS for r in recs) else 1
    except (ValueError, KeyError, OSError) as e:
        print("INPUT_ERROR: %s" % e)
        return 2
    ap.print_help()
    return 2


if __name__ == "__main__":
    sys.exit(main())
