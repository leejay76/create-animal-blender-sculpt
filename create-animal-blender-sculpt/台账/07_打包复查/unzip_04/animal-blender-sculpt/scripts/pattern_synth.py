#!/usr/bin/env python3
"""pattern_synth.py —— 程序化花纹与分带贴图合成（仅依赖 numpy，可单独运行自检）：按参考图测得的统计值在模型表面生成花纹，
输出反照率、粗糙度与花纹遮罩贴图。属于“按测得的统计值由脚本生成”的贴图生成链（chain = script），输入不含任何参考图像素。

做法：先把网格按 UV 光栅化成位置图（每个纹素对应的表面三维位置），再在三维空间里计算花纹场。这样花纹跨 UV 缝连续、不随 UV 拉伸变形，
左右两侧由不同的三维位置得到不同的花纹（不镜像；细则 03 §5.6、§7.11）。
  rasterize_uv        (V, F, UV) → 位置图、法线图、覆盖掩膜，并按边缘扩张像素数向外填充
  noise3 / fbm3 / worley3   三维值噪声、分形噪声、胞元距离（确定性，随种子变化）
  field_*             花纹场：spots 斑点、rosettes 环斑、stripes 条纹、reticulate 网纹、mottle 斑驳、bands 环带、gradient 渐变（背腹反荫蔽等）
  threshold_for_coverage  解出使花纹面积占比等于测得占比的阈值（占比是规格文件中的实测值）
  compose             由底色渐变与若干花纹层合成线性 RGB 反照率与粗糙度；返回每层实际占比、左右镜像相关度
规格字段（材质单元的 pattern 段，全部数值来自参考图实测与材质规格表）：
  {"base": {"type":"gradient","axis":[x,y,z],"from_hex","to_hex","center","width"} 或 {"type":"flat","hex"},
   "layers": [{"type","hex","coverage","feature_size","edge","warp","axis","seed","roughness","opacity","ring_width","region":[min,max] 沿 axis 的作用范围}]}
颜色须先经颜色角色先验投影（color_tools.project_to_prior）；本文件只做合成，不改颜色。
命令行：python pattern_synth.py selfcheck   退出码 0 通过，1 不通过
"""
import json
import sys

import numpy as np

import color_tools as ct

TYPES = ("spots", "rosettes", "stripes", "reticulate", "mottle", "bands")


# ---------------- UV 光栅化 ----------------

def rasterize_uv(V, F, UV_per_corner, size, margin_px=0):
    """返回 (pos (size,size,3), nrm (size,size,3), mask (size,size))。图像行 0 对应 V = 1（与图像文件的自上而下一致）。
    纹素中心落在三角形内即着色；重叠的 UV 以后写入者为准并在返回的 overlap 计数中报告（第四个返回值）。"""
    V = np.asarray(V, dtype=np.float64); F = np.asarray(F, dtype=np.int64); UV = np.asarray(UV_per_corner, dtype=np.float64)
    if UV.shape != (len(F), 3, 2):
        raise ValueError("INPUT_ERROR: UV_per_corner 须为 (三角面数, 3, 2)")
    if size < 8:
        raise ValueError("INPUT_ERROR: 贴图边长过小")
    pos = np.zeros((size, size, 3)); nrm = np.zeros((size, size, 3)); mask = np.zeros((size, size), dtype=bool)
    overlap = 0
    P = UV.copy()
    P[..., 0] = UV[..., 0] * size - 0.5
    P[..., 1] = (1.0 - UV[..., 1]) * size - 0.5
    fn = np.cross(V[F[:, 1]] - V[F[:, 0]], V[F[:, 2]] - V[F[:, 0]])
    fn /= np.maximum(np.linalg.norm(fn, axis=1), 1e-20)[:, None]
    for t in range(len(F)):
        (x0, y0), (x1, y1), (x2, y2) = P[t]
        den = (y1 - y2) * (x0 - x2) + (x2 - x1) * (y0 - y2)
        if abs(den) < 1e-12:
            continue
        xa, xb = max(int(np.floor(min(x0, x1, x2))), 0), min(int(np.ceil(max(x0, x1, x2))), size - 1)
        ya, yb = max(int(np.floor(min(y0, y1, y2))), 0), min(int(np.ceil(max(y0, y1, y2))), size - 1)
        if xa > xb or ya > yb:
            continue
        xs, ys = np.meshgrid(np.arange(xa, xb + 1), np.arange(ya, yb + 1))
        w0 = ((y1 - y2) * (xs - x2) + (x2 - x1) * (ys - y2)) / den
        w1 = ((y2 - y0) * (xs - x2) + (x0 - x2) * (ys - y2)) / den
        w2 = 1.0 - w0 - w1
        inside = (w0 >= -1e-9) & (w1 >= -1e-9) & (w2 >= -1e-9)
        if not inside.any():
            continue
        yy, xx = ys[inside], xs[inside]
        overlap += int(mask[yy, xx].sum())
        a, b, c = V[F[t]]
        pos[yy, xx] = w0[inside][:, None] * a + w1[inside][:, None] * b + w2[inside][:, None] * c
        nrm[yy, xx] = fn[t]
        mask[yy, xx] = True
    filled = mask.copy()
    for _ in range(int(margin_px)):   # 边缘扩张：把已填充纹素的值向外复制一圈
        grow = np.zeros_like(filled)
        for dy, dx in ((0, 1), (0, -1), (1, 0), (-1, 0)):
            src = np.roll(filled, (dy, dx), axis=(0, 1))
            if dy == 1: src[0] = False
            if dy == -1: src[-1] = False
            if dx == 1: src[:, 0] = False
            if dx == -1: src[:, -1] = False
            new = src & ~filled & ~grow
            if new.any():
                pos[new] = np.roll(pos, (dy, dx), axis=(0, 1))[new]
                nrm[new] = np.roll(nrm, (dy, dx), axis=(0, 1))[new]
                grow |= new
        if not grow.any():
            break
        filled |= grow
    return pos, nrm, mask, {"overlap_texels": overlap, "covered_fraction": float(mask.mean()), "filled_fraction": float(filled.mean())}


# ---------------- 噪声 ----------------

def _hash(ix, iy, iz, seed):
    h = (ix.astype(np.int64) * 374761393 + iy.astype(np.int64) * 668265263 + iz.astype(np.int64) * 2147483647 + int(seed) * 1274126177) & 0xFFFFFFFF
    h = (h ^ (h >> 13)) * 1274126177 & 0xFFFFFFFF
    h = h ^ (h >> 16)
    return h.astype(np.float64) / 4294967295.0


def noise3(P, seed=0):
    """三维值噪声，范围 [0, 1]。P：(…, 3)，单位为“特征尺寸”。"""
    P = np.asarray(P, dtype=np.float64)
    i = np.floor(P).astype(np.int64)
    f = P - i
    u = f * f * (3.0 - 2.0 * f)
    out = 0.0
    for dx in (0, 1):
        for dy in (0, 1):
            for dz in (0, 1):
                w = (u[..., 0] if dx else 1 - u[..., 0]) * (u[..., 1] if dy else 1 - u[..., 1]) * (u[..., 2] if dz else 1 - u[..., 2])
                out = out + w * _hash(i[..., 0] + dx, i[..., 1] + dy, i[..., 2] + dz, seed)
    return out


def fbm3(P, seed=0, octaves=4, gain=0.5):
    amp, tot, out = 1.0, 0.0, 0.0
    P = np.asarray(P, dtype=np.float64)
    for o in range(int(octaves)):
        out = out + amp * noise3(P * (2.0 ** o), seed + 101 * o)
        tot += amp
        amp *= gain
    return out / tot


def worley3(P, seed=0, jitter=0.9):
    """胞元噪声：返回 (F1 最近特征点距离, F2 次近距离, 最近胞元的随机数)。"""
    P = np.asarray(P, dtype=np.float64)
    shape = P.shape[:-1]
    Q = P.reshape(-1, 3)
    c = np.floor(Q).astype(np.int64)
    f1 = np.full(len(Q), np.inf); f2 = np.full(len(Q), np.inf); cid = np.zeros(len(Q))
    for dx in (-1, 0, 1):
        for dy in (-1, 0, 1):
            for dz in (-1, 0, 1):
                ix, iy, iz = c[:, 0] + dx, c[:, 1] + dy, c[:, 2] + dz
                fp = np.stack([ix + 0.5 + jitter * (_hash(ix, iy, iz, seed) - 0.5), iy + 0.5 + jitter * (_hash(ix, iy, iz, seed + 7) - 0.5),
                               iz + 0.5 + jitter * (_hash(ix, iy, iz, seed + 13) - 0.5)], axis=1)
                d = np.linalg.norm(Q - fp, axis=1)
                closer = d < f1
                f2 = np.where(closer, f1, np.minimum(f2, d))
                cid = np.where(closer, _hash(ix, iy, iz, seed + 29), cid)
                f1 = np.where(closer, d, f1)
    return f1.reshape(shape), f2.reshape(shape), cid.reshape(shape)


# ---------------- 花纹场（值越大越属于花纹色） ----------------

def _warp(P, layer):
    w = float(layer.get("warp", 0.0))
    if not w:
        return P
    s = float(layer["feature_size"])
    seed = int(layer.get("seed", 0))
    off = np.stack([fbm3(P / (2.5 * s), seed + 1000), fbm3(P / (2.5 * s), seed + 2000), fbm3(P / (2.5 * s), seed + 3000)], axis=-1) - 0.5
    return P + w * s * 2.0 * off


def field(P, layer):
    """按层类型计算花纹场。feature_size 是该花纹的特征尺度（斑点间距、条纹波长、网眼间距），取自参考图实测并换算到世界长度。"""
    t = layer.get("type")
    if t not in TYPES:
        raise ValueError("INPUT_ERROR: 未知花纹类型 %r（可用 %s）" % (t, "、".join(TYPES)))
    s = float(layer["feature_size"])
    if s <= 0:
        raise ValueError("INPUT_ERROR: feature_size 须为正")
    seed = int(layer.get("seed", 0))
    Q = _warp(np.asarray(P, dtype=np.float64), layer)
    if t == "spots":
        f1, _, _ = worley3(Q / s, seed)
        return 1.0 - f1
    if t == "rosettes":
        f1, _, cid = worley3(Q / s, seed)
        r0 = 0.34 + 0.08 * cid
        ring = 1.0 - np.abs(f1 - r0) / max(float(layer.get("ring_width", 0.12)), 1e-6)
        return ring - 0.6 * (fbm3(Q / (0.35 * s), seed + 55) > 0.62)        # 环被噪声打断成不闭合的弧
    if t == "reticulate":
        f1, f2, _ = worley3(Q / s, seed)
        return 1.0 - (f2 - f1)
    if t == "mottle":
        return fbm3(Q / s, seed)
    a = np.asarray(layer.get("axis", (0.0, 1.0, 0.0)), dtype=np.float64)
    a = a / np.linalg.norm(a)
    return 0.5 + 0.5 * np.cos(2.0 * np.pi * (Q @ a) / s)      # stripes 与 bands：bands 不加扰动，用于尾环、腿环


def threshold_for_coverage(f, mask, coverage):
    """解出阈值，使掩膜内 f > 阈值的面积占比等于 coverage。"""
    if not (0.0 < coverage < 1.0):
        raise ValueError("INPUT_ERROR: coverage 须在 (0, 1) 内")
    v = f[mask]
    if v.size == 0:
        raise ValueError("INPUT_ERROR: 掩膜为空")
    return float(np.quantile(v, 1.0 - coverage))


def _smooth(x):
    x = np.clip(x, 0.0, 1.0)
    return x * x * (3.0 - 2.0 * x)


def _lin(hex_color):
    return np.asarray(ct.srgb_to_linear(np.array(ct.hex_to_srgb(hex_color))), dtype=np.float64)


def compose(pos, mask, spec, base_roughness=0.5):
    """返回 {"albedo_linear","roughness","layer_masks","stats"}。stats 含每层的目标占比与实际占比（硬阈值下的面积比）、
    左右镜像相关度（把位置图的 X 取反后重算花纹，与原花纹的相关系数；应接近 0，说明花纹没有镜像）。"""
    pos = np.asarray(pos, dtype=np.float64); mask = np.asarray(mask, dtype=bool)
    if not mask.any():
        raise ValueError("INPUT_ERROR: 掩膜为空")
    base = spec.get("base")
    if not base:
        raise ValueError("INPUT_ERROR: 花纹规格缺少 base")
    H, W = mask.shape
    alb = np.zeros((H, W, 3)); rough = np.full((H, W), float(base.get("roughness", base_roughness)))
    if base["type"] == "flat":
        alb[...] = _lin(base["hex"])
    elif base["type"] == "gradient":
        a = np.asarray(base["axis"], dtype=np.float64); a /= np.linalg.norm(a)
        t = _smooth(((pos @ a) - (float(base["center"]) - 0.5 * float(base["width"]))) / max(float(base["width"]), 1e-12))
        alb = (1 - t)[..., None] * _lin(base["from_hex"]) + t[..., None] * _lin(base["to_hex"])
    else:
        raise ValueError("INPUT_ERROR: base.type 须为 flat 或 gradient")
    stats, masks = [], []
    for layer in spec.get("layers", []):
        region = mask
        if layer.get("region") is not None:
            a = np.asarray(layer.get("axis", (0.0, 1.0, 0.0)), dtype=np.float64); a /= np.linalg.norm(a)
            c = pos @ a
            region = mask & (c >= layer["region"][0]) & (c <= layer["region"][1])
            if not region.any():
                raise ValueError("REGION_NOT_FOUND: 花纹层 %r 的作用范围内没有纹素" % layer.get("id", layer["type"]))
        f = field(pos, layer)
        thr = threshold_for_coverage(f, region, float(layer["coverage"]))
        edge = max(float(layer.get("edge", 0.05)), 1e-6) * float(np.ptp(f[region]) + 1e-12)
        m = _smooth((f - thr) / edge + 0.5) * region * float(layer.get("opacity", 1.0))
        alb = alb * (1 - m[..., None]) + m[..., None] * _lin(layer["hex"])
        if layer.get("roughness") is not None:
            rough = rough * (1 - m) + m * float(layer["roughness"])
        mp = pos.copy(); mp[..., 0] *= -1.0
        fm = field(mp, layer)
        a0, b0 = (f[region] > thr).astype(float), (fm[region] > thr).astype(float)
        corr = float(np.corrcoef(a0, b0)[0, 1]) if a0.std() > 0 and b0.std() > 0 else 0.0
        stats.append({"id": layer.get("id"), "type": layer["type"], "target_coverage": float(layer["coverage"]),
                      "actual_coverage": float((f[region] > thr).mean()), "threshold": thr, "mirror_correlation": corr})
        masks.append(m)
    alb[~mask] = 0.0
    return {"albedo_linear": alb, "roughness": np.where(mask, rough, 0.0), "layer_masks": masks, "stats": stats}


def fill_margin(img, mask, margin_px):
    """把掩膜外 margin_px 像素内的值用最近的掩膜内值填充（避免贴图边缘出现黑边）。"""
    out = np.asarray(img, dtype=np.float64).copy()
    filled = np.asarray(mask, dtype=bool).copy()
    for _ in range(int(margin_px)):
        grow = np.zeros_like(filled)
        for dy, dx in ((0, 1), (0, -1), (1, 0), (-1, 0)):
            src = np.roll(filled, (dy, dx), axis=(0, 1))
            if dy == 1: src[0] = False
            if dy == -1: src[-1] = False
            if dx == 1: src[:, 0] = False
            if dx == -1: src[:, -1] = False
            new = src & ~filled & ~grow
            if new.any():
                out[new] = np.roll(out, (dy, dx), axis=(0, 1))[new]
                grow |= new
        if not grow.any():
            break
        filled |= grow
    return out


def to_srgb8(albedo_linear):
    return (np.clip(ct.linear_to_srgb(np.clip(albedo_linear, 0.0, 1.0)), 0.0, 1.0) * 255.0 + 0.5).astype(np.uint8)


# ---------------- 自检 ----------------

def selfcheck():
    res = {}
    V = np.array([[-1, 0, 0], [1, 0, 0], [1, 2, 0], [-1, 2, 0]], dtype=float)
    F = np.array([[0, 1, 2], [0, 2, 3]])
    UV = np.array([[[0.1, 0.1], [0.9, 0.1], [0.9, 0.9]], [[0.1, 0.1], [0.9, 0.9], [0.1, 0.9]]])
    pos, nrm, mask, info = rasterize_uv(V, F, UV, 128, margin_px=4)
    res["raster_coverage"] = bool(abs(info["covered_fraction"] - 0.64) < 0.02 and info["overlap_texels"] <= 2 * 128)
    yy, xx = 64, 64
    res["raster_position"] = bool(np.allclose(pos[yy, xx], [-1 + 2 * ((xx + 0.5) / 128 - 0.1) / 0.8, 2 * ((1 - (yy + 0.5) / 128) - 0.1) / 0.8, 0], atol=1e-9))
    res["raster_margin_filled"] = bool(info["filled_fraction"] > info["covered_fraction"] + 0.03 and np.allclose(nrm[mask], [0, 0, 1]))
    n = noise3(pos / 0.2, 1)
    res["noise_range_deterministic"] = bool(n.min() >= 0 and n.max() <= 1 and np.array_equal(n, noise3(pos / 0.2, 1)) and not np.array_equal(n, noise3(pos / 0.2, 2)))
    f1, f2, cid = worley3(pos / 0.2, 3)
    res["worley_order"] = bool((f2 >= f1).all() and f1[mask].max() < 1.5)
    spec = {"base": {"type": "gradient", "axis": [0, 1, 0], "from_hex": "#3A2A1C", "to_hex": "#D8CDB8", "center": 1.0, "width": 0.8},
            "layers": [{"id": "spots", "type": "spots", "hex": "#1A1410", "coverage": 0.22, "feature_size": 0.25, "seed": 5, "roughness": 0.7},
                       {"id": "stripes", "type": "stripes", "hex": "#101010", "coverage": 0.3, "feature_size": 0.3, "axis": [0, 1, 0], "warp": 0.3, "seed": 9,
                        "region": [0.0, 1.0]}]}
    out = compose(pos, mask, spec)
    st = out["stats"]
    res["coverage_matches"] = bool(all(abs(s["actual_coverage"] - s["target_coverage"]) < 0.01 for s in st))
    res["not_mirrored"] = bool(abs(st[0]["mirror_correlation"]) < 0.3)
    res["gradient_endpoints"] = bool(np.allclose(compose(pos, mask, {"base": spec["base"]})["albedo_linear"][120 - 16, 64], ct.srgb_to_linear(ct.hex_to_srgb("#3A2A1C")), atol=1e-6))
    res["region_respected"] = bool(out["layer_masks"][1][(pos[..., 1] > 1.05) & mask].max() == 0.0)
    res["roughness_layer"] = bool(out["roughness"][mask].max() > 0.6 and out["roughness"][~mask].max() == 0.0)
    b = compose(pos, mask, {"base": {"type": "flat", "hex": "#808080"}, "layers": [{"type": "bands", "hex": "#000000", "coverage": 0.5, "feature_size": 0.5, "axis": [0, 1, 0], "edge": 0.01}]})
    col = b["layer_masks"][0][:, 64][mask[:, 64]] > 0.5
    res["bands_wavelength"] = bool(abs(int(np.abs(np.diff(col.astype(int))).sum()) - 8) <= 1)
    for t in ("rosettes", "reticulate", "mottle"):
        o = compose(pos, mask, {"base": {"type": "flat", "hex": "#808080"}, "layers": [{"type": t, "hex": "#202020", "coverage": 0.25, "feature_size": 0.3, "seed": 2}]})
        res["type_%s" % t] = bool(abs(o["stats"][0]["actual_coverage"] - 0.25) < 0.01)
    img8 = to_srgb8(fill_margin(out["albedo_linear"], mask, 4))
    res["srgb8_output"] = bool(img8.dtype == np.uint8 and img8[mask].max() > 150 and img8[0, 0].max() == 0)
    bad = 0
    for fn, args in ((rasterize_uv, (V, F, UV[:1], 64)), (threshold_for_coverage, (n, mask, 1.5)), (field, (pos, {"type": "zigzag", "feature_size": 1})),
                     (compose, (pos, mask, {"layers": []})), (field, (pos, {"type": "spots", "feature_size": 0})),
                     (compose, (pos, mask, {"base": {"type": "flat", "hex": "#808080"}, "layers": [{"type": "spots", "hex": "#000000", "coverage": 0.2, "feature_size": 0.2, "region": [9, 10]}]}))):
        try:
            fn(*args)
        except ValueError:
            bad += 1
    res["bad_inputs_rejected"] = bad == 6
    return res


if __name__ == "__main__":
    if len(sys.argv) > 1 and sys.argv[1] == "selfcheck":
        r = selfcheck()
        print(json.dumps(r, ensure_ascii=False, indent=1))
        sys.exit(0 if all(r.values()) else 1)
    print(__doc__)
    sys.exit(2)
