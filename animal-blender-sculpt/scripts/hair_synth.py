#!/usr/bin/env python3
"""hair_synth.py —— 毛发导向曲线的梳理与毛发卡片贴图合成（仅依赖 numpy，可单独运行自检）。Blender 侧由 bl_groom.py 调用。

  groom_strands       由根点、表面法线与方向场生成毛发曲线：沿毛流伸出、按外翘角抬起、逐段向表面与重力方向回落，
                      并做成簇（梢端向簇心收拢）、卷曲与随机扰动。保证曲线不穿入根部切平面（细则 02 §8、04 §5.2、06 §4.6）。
  hair_card_texture   由毛束统计值合成卡片贴图：颜色（根到梢的分带色）、透明度、根梢渐变、毛束 ID。
                      输入是毛色分带、毛束数量与粗细等实测统计值，不含任何参考图像素（chain = script）。
长度、外翘角、成簇强度、卷曲、毛干分带色来自参考图实测与材质规格表；本文件不含资产数值。
命令行：python hair_synth.py selfcheck   退出码 0 通过，1 不通过
"""
import json
import math
import sys

import numpy as np

import color_tools as ct


def groom_strands(roots, normals, flow, length, segments=8, lift_deg=25.0, droop=0.04, gravity=(0.0, 0.0, -1.0), gravity_weight=0.0,
                  clump_size=0, clump_strength=0.0, curl_amp=0.0, curl_turns=0.0, noise=0.0, length_jitter=0.0, seed=0):
    """roots、normals、flow：(n, 3)，世界坐标；length：标量或 (n,)。返回 (n, segments + 1, 3)。
    droop：每段向表面回落的弧度；gravity_weight：0–1，每段向重力方向偏转的比例（长毛、鬃、尾毛取较大值）；
    clump_size：每簇的毛数（0 为不成簇），clump_strength：0–1，梢端向簇心毛收拢的比例（根部不动）；
    curl_amp：卷曲半径（相对毛长）；curl_turns：全长的卷曲圈数；noise：逐段方向扰动幅度（弧度）；length_jitter：长度随机变化比例。"""
    P = np.asarray(roots, dtype=np.float64); N = np.asarray(normals, dtype=np.float64); F = np.asarray(flow, dtype=np.float64)
    n = len(P)
    if n == 0 or segments < 2:
        raise ValueError("INPUT_ERROR: 至少 1 根毛、2 段")
    if not (0.0 <= clump_strength <= 1.0) or not (0.0 <= gravity_weight <= 1.0):
        raise ValueError("INPUT_ERROR: clump_strength 与 gravity_weight 须在 [0, 1]")
    rng = np.random.default_rng(seed)
    L = np.broadcast_to(np.asarray(length, dtype=np.float64), (n,)) * (1.0 + length_jitter * (rng.random(n) * 2 - 1))
    if (L <= 0).any():
        raise ValueError("INPUT_ERROR: 毛长须为正")
    Nn = N / np.maximum(np.linalg.norm(N, axis=1), 1e-12)[:, None]
    T = F - (F * Nn).sum(axis=1)[:, None] * Nn
    tn = np.linalg.norm(T, axis=1)
    if (tn < 1e-9).any():
        raise ValueError("INPUT_ERROR: 有 %d 根毛的方向与法线平行或为零" % int((tn < 1e-9).sum()))
    T /= tn[:, None]
    B = np.cross(Nn, T)
    g = np.asarray(gravity, dtype=np.float64); g = g / max(np.linalg.norm(g), 1e-12)
    out = np.zeros((n, segments + 1, 3))
    out[:, 0] = P
    ang = np.full(n, math.radians(lift_deg))
    for k in range(segments):
        d = np.cos(ang)[:, None] * T + np.sin(ang)[:, None] * Nn
        if gravity_weight:
            w = gravity_weight * (k + 1) / segments
            d = (1 - w) * d + w * g
        if noise:
            d = d + noise * (rng.random((n, 3)) - 0.5)
        d /= np.maximum(np.linalg.norm(d, axis=1), 1e-12)[:, None]
        out[:, k + 1] = out[:, k] + (L / segments)[:, None] * d
        ang = ang - droop
    if curl_amp and curl_turns:
        t = np.linspace(0, 1, segments + 1)
        ph = rng.random(n) * 2 * math.pi
        for k in range(1, segments + 1):
            a = 2 * math.pi * curl_turns * t[k] + ph
            out[:, k] += (curl_amp * L * t[k])[:, None] * (np.cos(a)[:, None] * B + np.sin(a)[:, None] * Nn * 0.5)
    if clump_size and clump_strength:
        m = max(1, int(round(n / float(clump_size))))
        leads = rng.choice(n, size=m, replace=False)             # 簇心毛；其余每根毛归入根部最近的簇心
        owner = np.zeros(n, dtype=np.int64)
        for i in range(0, n, 4096):
            owner[i:i + 4096] = np.argmin(np.linalg.norm(P[i:i + 4096, None, :] - P[leads][None, :, :], axis=2), axis=1)
        lead = leads[owner]
        for k in range(1, segments + 1):
            w = clump_strength * (k / segments) ** 1.5
            out[:, k] = (1 - w) * out[:, k] + w * (out[lead, k] + (out[:, 0] - out[lead, 0]) * (1 - k / segments))
        for k in range(segments):                                # 收拢后恢复每段长度
            d = out[:, k + 1] - out[:, k]
            dn = np.maximum(np.linalg.norm(d, axis=1), 1e-12)
            out[:, k + 1] = out[:, k] + d / dn[:, None] * (L / segments)[:, None]
    h = ((out - P[:, None, :]) * Nn[:, None, :]).sum(axis=2)       # 不穿入根部切平面
    below = h < 0
    if below.any():
        out = out - np.where(below, h, 0.0)[..., None] * Nn[:, None, :]
    return out


def strand_stats(strands, normals):
    S = np.asarray(strands, dtype=np.float64)
    seg = np.linalg.norm(np.diff(S, axis=1), axis=2)
    Nn = np.asarray(normals, dtype=np.float64); Nn = Nn / np.linalg.norm(Nn, axis=1)[:, None]
    h = ((S - S[:, :1]) * Nn[:, None, :]).sum(axis=2)
    return {"length_mean": float(seg.sum(axis=1).mean()), "min_height": float(h.min()), "tip_height_mean": float(h[:, -1].mean()),
            "tip_spread": float(np.linalg.norm(S[:, -1] - S[:, -1].mean(axis=0), axis=1).mean())}


def hair_card_texture(width, height, strand_count, root_width_px, tip_width_px, band_hex, band_stops=None, wave=0.04, seed=0, tip_fade=0.25):
    """合成一张毛发卡片贴图。图像行 0 为梢端、最后一行为根部（与卡片 UV 的 V = 0 在根部、图像自上而下存储一致）。
    band_hex：由根到梢的分带色（毛干分带，如根部深、中段浅、梢部深）；band_stops：各色的位置 0–1（缺省均匀）。
    返回 {"color": (H, W, 3) uint8 sRGB, "alpha": (H, W) uint8, "root_tip": (H, W) uint8（根 0 → 梢 255）, "strand_id": (H, W) uint8,
          "stats": {根部与梢部的透明度覆盖率}}。毛束之间留有透明间隙，梢端逐渐稀疏并变细。"""
    if width < 8 or height < 8 or strand_count < 1 or root_width_px <= 0 or tip_width_px <= 0 or not band_hex:
        raise ValueError("INPUT_ERROR: 贴图尺寸、毛束数量、粗细与分带色不合法")
    stops = np.linspace(0, 1, len(band_hex)) if band_stops is None else np.asarray(band_stops, dtype=np.float64)
    if len(stops) != len(band_hex) or (np.diff(stops) < 0).any():
        raise ValueError("INPUT_ERROR: band_stops 须与 band_hex 等长且递增")
    cols = np.array([ct.srgb_to_linear(ct.hex_to_srgb(h)) for h in band_hex])
    rng = np.random.default_rng(seed)
    alpha = np.zeros((height, width)); color = np.zeros((height, width, 3)); sid = np.zeros((height, width), dtype=np.uint8)
    ys = np.arange(height)
    t = 1.0 - (ys + 0.5) / height                                   # 0 根 → 1 梢
    xs = np.arange(width) + 0.5
    for s in range(int(strand_count)):
        x0 = (s + 0.5 + 0.6 * (rng.random() - 0.5)) / strand_count * width
        lean = (rng.random() - 0.5) * 0.15 * width
        ph, fr = rng.random() * 6.283, 1.0 + rng.random() * 2.0
        ln = 0.75 + 0.25 * rng.random()                            # 每束长度不同：梢端参差
        cx = x0 + lean * t + wave * width * np.sin(fr * 3.1416 * t + ph) * t
        hw = 0.5 * (root_width_px + (tip_width_px - root_width_px) * np.clip(t / ln, 0, 1))
        a_row = np.clip((ln - t) / max(tip_fade * ln, 1e-6), 0.0, 1.0)
        shade = 0.85 + 0.3 * rng.random()
        for y in range(height):
            if a_row[y] <= 0:
                continue
            xa, xb = int(max(0, math.floor(cx[y] - hw[y] - 1))), int(min(width, math.ceil(cx[y] + hw[y] + 1)))
            if xa >= xb:
                continue
            cov = np.clip(hw[y] + 0.5 - np.abs(xs[xa:xb] - cx[y]), 0.0, 1.0) * a_row[y]
            c = np.array([np.interp(t[y] / ln, stops, cols[:, k]) for k in range(3)]) * shade
            newa = cov * (1 - alpha[y, xa:xb])                     # 先画的在上层
            color[y, xa:xb] += newa[:, None] * c
            sid[y, xa:xb] = np.where(newa > 0.5 * cov, (s % 255) + 1, sid[y, xa:xb])
            alpha[y, xa:xb] += newa
    nz = alpha > 1e-6
    color[nz] /= alpha[nz][:, None]
    if nz.any():                                                    # 透明处填入邻近毛色，避免采样时出现黑边
        mean = color[nz].mean(axis=0)
        color[~nz] = mean
    out_c = (np.clip(ct.linear_to_srgb(np.clip(color, 0, 1)), 0, 1) * 255 + 0.5).astype(np.uint8)
    q = max(1, height // 8)
    return {"color": out_c, "alpha": (np.clip(alpha, 0, 1) * 255 + 0.5).astype(np.uint8),
            "root_tip": np.repeat((t * 255 + 0.5).astype(np.uint8)[:, None], width, axis=1), "strand_id": sid,
            "stats": {"root_coverage": float(alpha[-q:].mean()), "tip_coverage": float(alpha[:q].mean()), "overall_coverage": float(alpha.mean())}}


# ---------------- 自检 ----------------

def selfcheck():
    res = {}
    n = 400
    rng = np.random.default_rng(1)
    roots = np.stack([rng.random(n), rng.random(n), np.zeros(n)], axis=1)
    N = np.tile([0.0, 0.0, 1.0], (n, 1)); Fd = np.tile([0.0, -1.0, 0.0], (n, 1))
    S = groom_strands(roots, N, Fd, 0.1, segments=8, lift_deg=30, droop=0.1)
    st = strand_stats(S, N)
    res["length_exact"] = bool(abs(st["length_mean"] - 0.1) < 1e-9)
    res["roots_fixed_no_penetration"] = bool(np.array_equal(S[:, 0], roots) and st["min_height"] >= -1e-12)
    res["follows_flow"] = bool((S[:, -1, 1] - S[:, 0, 1]).max() < -0.03 and st["tip_height_mean"] > 0)
    flat = groom_strands(roots, N, Fd, 0.1, lift_deg=5, droop=0.2)
    res["droop_clamped_to_surface"] = bool(strand_stats(flat, N)["min_height"] >= -1e-12 and strand_stats(flat, N)["tip_height_mean"] < st["tip_height_mean"])
    C = groom_strands(roots, N, Fd, 0.1, lift_deg=30, droop=0.1, clump_size=8, clump_strength=0.8)
    def nn(T):   # 梢端到最近邻梢端的平均距离：成簇后应明显变小
        d = np.linalg.norm(T[:, None, :] - T[None, :, :], axis=2) + np.eye(len(T)) * 9.0
        return float(d.min(axis=1).mean())
    res["clump_converges_tips"] = bool(nn(C[:, -1]) < 0.7 * nn(S[:, -1]) and np.array_equal(C[:, 0], roots))
    cs = strand_stats(C, N)
    res["clump_keeps_length_and_locality"] = bool(abs(cs["length_mean"] - 0.1) < 1e-9 and cs["min_height"] >= -1e-12
                                                  and np.linalg.norm(C[:, -1, :2] - C[:, 0, :2], axis=1).max() < 0.2)
    G = groom_strands(roots, N, Fd, 0.3, lift_deg=60, droop=0.0, gravity_weight=0.9)
    res["gravity_pulls_down"] = bool(strand_stats(G, N)["tip_height_mean"] < strand_stats(groom_strands(roots, N, Fd, 0.3, lift_deg=60, droop=0.0), N)["tip_height_mean"])
    K = groom_strands(roots, N, Fd, 0.1, curl_amp=0.1, curl_turns=2, seed=3)
    res["curl_changes_shape_deterministic"] = bool(not np.allclose(K, S) and np.array_equal(K, groom_strands(roots, N, Fd, 0.1, curl_amp=0.1, curl_turns=2, seed=3)))
    tex = hair_card_texture(128, 256, 14, 6.0, 1.5, ["#2A2018", "#B89A6A", "#3A2C20"])
    res["card_root_denser_than_tip"] = bool(tex["stats"]["root_coverage"] > 0.5 and tex["stats"]["tip_coverage"] < 0.6 * tex["stats"]["root_coverage"])
    res["card_has_gaps"] = bool((tex["alpha"][128] == 0).any() and (tex["alpha"][-1] > 200).any())
    a = tex["alpha"] > 128
    mid = tex["color"][128][a[128]].mean(axis=0); root = tex["color"][-4][a[-4]].mean(axis=0)
    res["card_banding"] = bool(mid.mean() > root.mean() + 30)
    res["card_channels"] = bool(tex["root_tip"][0, 0] > 250 and tex["root_tip"][-1, 0] < 5 and tex["strand_id"].max() >= 10 and tex["color"].dtype == np.uint8)
    bad = 0
    for fn, args in ((groom_strands, (roots, N, N, 0.1)), (groom_strands, (roots[:0], N[:0], Fd[:0], 0.1)), (groom_strands, (roots, N, Fd, -1.0)),
                     (hair_card_texture, (128, 128, 0, 3, 1, ["#000000"])), (hair_card_texture, (128, 128, 5, 3, 1, ["#000000", "#FFFFFF"], [1, 0]))):
        try:
            fn(*args)
        except ValueError:
            bad += 1
    res["bad_inputs_rejected"] = bad == 5
    return res


if __name__ == "__main__":
    if len(sys.argv) > 1 and sys.argv[1] == "selfcheck":
        r = selfcheck()
        print(json.dumps(r, ensure_ascii=False, indent=1))
        sys.exit(0 if all(r.values()) else 1)
    print(__doc__)
    sys.exit(2)
