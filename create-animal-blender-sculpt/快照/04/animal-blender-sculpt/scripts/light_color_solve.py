#!/usr/bin/env python3
"""light_color_solve.py —— 比较光照求解与校色闭环（细则 08 §5.5、§6）。纯 Python + numpy，不依赖 Blender，可单独运行自检。

顺序固定：色彩标尺 → 光照 → 校色。光照、天空模型、显示变换任一改动，旧调色板作废，从锚点重新校。禁止用反照率补光照。
  lighting_ratios   在冻结的匹配相机上，由亮度图与相机空间法线图计算同一材质内部的明暗比：方位（法线朝右 ÷ 朝左）、
                    高度（法线朝上 ÷ 侧向）、投影（主光照不到 ÷ 照得到，需主光可见度图）。同材质内反照率相消，只反映光照。
  solve_lighting    对主光方位、仰角、主光与环境光强度比做粗网格搜索，使模型预测的明暗比与参考的对数差最小；
                    返回最优解、各项对数差与是否在门限内。预测用朗伯模型在法线图上直接计算，不需要重新渲染；
                    求得的参数交 bl_render_review.setup_lighting("LF", …) 渲染后，再用 lighting_ratios 实测复核。
  color_round       一轮校色：先求全局曝光差（只用大面积部件，不回写底色）与中性材质同向偏色（属管线问题，不回写底色），
                    再对每个部件按“线性 RGB 比值、阻尼、夹取”修正并投影回“锚点邻域 ∩ 角色先验 ∩ 物理边界”。
                    返回新色值、修正前色差、门限内部件数；调用方保留门限内部件最多的那一轮（08 §6）。
命令行：python light_color_solve.py selfcheck   退出码 0 通过，1 不通过
"""
import json
import math
import sys

import numpy as np

import color_tools as ct
from abs_common import P


def _lum(rgb_lin):
    rgb = np.asarray(rgb_lin, dtype=np.float64)
    return 0.2126 * rgb[..., 0] + 0.7152 * rgb[..., 1] + 0.0722 * rgb[..., 2]


def lighting_ratios(lum, normals_cam, mask, key_visible=None, min_pixels=50):
    """lum：线性亮度图；normals_cam：相机空间单位法线图（x 朝画面右、y 朝画面上、z 朝相机）；mask：同一材质的像素。
    key_visible：主光可见度图（0–1，可由只含主光的渲染或阴影通道得到）。像素不足的项返回 None，不凑数。"""
    lum = np.asarray(lum, dtype=np.float64); n = np.asarray(normals_cam, dtype=np.float64); m = np.asarray(mask, dtype=bool)

    def med(sel):
        sel = sel & m & (lum > 1e-6)
        return float(np.median(lum[sel])) if sel.sum() >= min_pixels else None

    def ratio(a, b):
        return (a / b) if (a is not None and b is not None and b > 0) else None
    out = {"azimuth": ratio(med(n[..., 0] > 0.35), med(n[..., 0] < -0.35)),
           "height": ratio(med(n[..., 1] > 0.6), med((np.abs(n[..., 1]) < 0.3) & (np.abs(n[..., 0]) > 0.3))),
           "shadow": None}
    if key_visible is not None:
        kv = np.asarray(key_visible, dtype=np.float64)
        out["shadow"] = ratio(med(kv < 0.2), med(kv > 0.8))
    return out


def _key_dir(az_deg, el_deg):
    """相机空间主光方向：az 为绕画面竖直轴的方位（0 为从相机方向照来，正值偏画面右），el 为仰角。"""
    a, e = math.radians(az_deg), math.radians(el_deg)
    return np.array([math.sin(a) * math.cos(e), math.sin(e), math.cos(a) * math.cos(e)])


def shade(normals_cam, az_deg, el_deg, key_env_ratio, sky_up=0.5):
    """朗伯预测：环境光（半球，朝上表面多 sky_up 倍）+ 主光。返回与 normals_cam 同形状的相对辐照度。"""
    n = np.asarray(normals_cam, dtype=np.float64)
    env = 1.0 + sky_up * n[..., 1]
    return env + key_env_ratio * np.clip(n @ _key_dir(az_deg, el_deg), 0.0, None)


def solve_lighting(ref_ratios, normals_cam, mask, az_grid=None, el_grid=None, ratio_grid=None):
    """ref_ratios：参考图在同一相机、同一材质像素上的 lighting_ratios 结果。返回 {"best": {az, el, key_env_ratio}, "log_errors", "ok", "table_top"}。
    某项参考比为 None 时不参与求解并在结果中注明。全部为 None 时报错。"""
    terms = [k for k in ("azimuth", "height") if ref_ratios.get(k)]
    if not terms:
        raise ValueError("INPUT_ERROR: 参考的方位比与高度比都不可用，无法求解光照")
    az_grid = az_grid if az_grid is not None else np.arange(-165, 181, 15)
    el_grid = el_grid if el_grid is not None else np.arange(10, 81, 10)
    ratio_grid = ratio_grid if ratio_grid is not None else np.geomspace(0.25, 16.0, 13)
    rows = []
    for az in az_grid:
        for el in el_grid:
            for kr in ratio_grid:
                pr = lighting_ratios(shade(normals_cam, float(az), float(el), float(kr)), normals_cam, mask)
                errs = {}
                for k in terms:
                    if pr[k] is None:
                        errs = None
                        break
                    errs[k] = math.log(pr[k]) - math.log(ref_ratios[k])
                if errs is None:
                    continue
                rows.append((sum(abs(v) for v in errs.values()), float(az), float(el), float(kr), errs))
    if not rows:
        raise ValueError("INPUT_ERROR: 候选网格内没有可计算的解（材质像素的法线分布不足）")
    rows.sort(key=lambda r: r[0])
    lim = math.log(P("color_pipeline", "light_log_ratio_max"))
    best = rows[0]
    return {"best": {"az": best[1], "el": best[2], "key_env_ratio": best[3]}, "log_errors": best[4], "limit_log": lim,
            "ok": all(abs(v) <= lim for v in best[4].values()), "terms_used": terms,
            "table_top": [{"score": r[0], "az": r[1], "el": r[2], "key_env_ratio": r[3]} for r in rows[:5]],
            "note": "某视图在候选网格内无满足门限的解时，写明理由与可达到的最好值，不用反照率补偿"}


def color_round(parts, large_area_frac=0.05):
    """parts：[{"id","hex"（当前设计色）,"role","anchor_hex","render_srgb"（渲染中该部件受光像素的显示编码中位色）,
                "ref_srgb"（参考跨视图共识色，显示编码）,"area_frac","neutral": 参考 C* < 8 的中性材质}]。
    返回 {"global_exposure", "neutral_cast", "parts": [{id, deltaE_before, ratio_applied, new_hex, prior_clamped, within}], "within_count"}。"""
    if not parts:
        raise ValueError("INPUT_ERROR: 没有部件")
    damp = P("color_pipeline", "repair_damping"); lo, hi = P("color_pipeline", "repair_ratio_clamp")
    de_max = P("color_pipeline", "part_deltaE_max"); cast_max = P("color_pipeline", "neutral_cast_ab_max")
    R = {p["id"]: np.asarray(ct.srgb_to_linear(np.asarray(p["render_srgb"], dtype=float)), dtype=float) for p in parts}
    T = {p["id"]: np.asarray(ct.srgb_to_linear(np.asarray(p["ref_srgb"], dtype=float)), dtype=float) for p in parts}
    big = [p for p in parts if p.get("area_frac", 0) >= large_area_frac] or parts
    g = float(np.exp(np.median([math.log(max(_lum(T[p["id"]]), 1e-6) / max(_lum(R[p["id"]]), 1e-6)) for p in big])))
    neutral = [p for p in parts if p.get("neutral")]
    cast = None
    if neutral:
        w = np.array([p.get("area_frac", 1.0) for p in neutral])
        ab = np.array([ct.linear_to_lab(R[p["id"]] * g)[1:] - ct.linear_to_lab(T[p["id"]])[1:] for p in neutral])
        order = np.argsort(ab[:, 0]); cw = np.cumsum(w[order]) / w.sum()
        ma = float(ab[order][np.searchsorted(cw, 0.5), 0])
        order = np.argsort(ab[:, 1]); cw = np.cumsum(w[order]) / w.sum()
        mb = float(ab[order][np.searchsorted(cw, 0.5), 1])
        same_sign = bool((np.sign(ab[:, 0]) == np.sign(ma)).all() and (np.sign(ab[:, 1]) == np.sign(mb)).all())
        cast = {"a": ma, "b": mb, "exceeds": max(abs(ma), abs(mb)) > cast_max, "all_same_direction": same_sign}
    pipeline_problem = bool(cast and cast["exceeds"] and cast["all_same_direction"])
    out, within = [], 0
    for p in parts:
        r_lin, t_lin = R[p["id"]] * g, T[p["id"]]
        de = float(ct.delta_e2000(ct.linear_to_lab(r_lin), ct.linear_to_lab(t_lin)))
        ok = de <= de_max
        within += int(ok)
        rec = {"id": p["id"], "deltaE_before": de, "within": ok, "new_hex": p["hex"], "ratio_applied": [1.0, 1.0, 1.0], "prior_clamped": False}
        if not ok and not pipeline_problem:
            ratio = np.clip(t_lin / np.maximum(r_lin, 1e-6), lo, hi) ** damp
            cur = np.asarray(ct.srgb_to_linear(ct.hex_to_srgb(p["hex"])), dtype=float)
            new_hex = ct.srgb_to_hex(np.clip(ct.linear_to_srgb(np.clip(cur * ratio, 0.0, 1.0)), 0.0, 1.0))
            proj = ct.project_to_prior(new_hex, p["role"], p.get("anchor_hex"))
            rec.update(new_hex=proj["final_hex"], ratio_applied=ratio.tolist(), prior_clamped=proj["prior_clamped"])
        out.append(rec)
    return {"global_exposure": g, "neutral_cast": cast, "pipeline_problem": pipeline_problem, "parts": out, "within_count": within,
            "note": ("中性材质同向偏色超出门限：属光或显示变换问题，回到色彩标尺排查，本轮不改调色板" if pipeline_problem else
                     "全局曝光差单独求解并作用于曝光，不回写底色")}


# ---------------- 自检 ----------------

def _sphere_normals(n=160):
    yy, xx = np.mgrid[0:n, 0:n]
    x = (xx - n / 2 + 0.5) / (n / 2); y = -(yy - n / 2 + 0.5) / (n / 2)
    r2 = x * x + y * y
    m = r2 < 0.98
    z = np.sqrt(np.clip(1 - r2, 0, None))
    return np.stack([x, y, z], axis=-1), m


def selfcheck():
    res = {}
    N, m = _sphere_normals()
    true = (45.0, 40.0, 4.0)
    ref = lighting_ratios(0.3 * shade(N, *true), N, m)
    res["ratios_albedo_invariant"] = bool(abs(ref["azimuth"] - lighting_ratios(0.7 * shade(N, *true), N, m)["azimuth"]) < 1e-9)
    res["ratios_direction"] = bool(ref["azimuth"] > 1.2 and ref["height"] > 1.2 and lighting_ratios(shade(N, -45, 40, 4), N, m)["azimuth"] < 0.85)
    sol = solve_lighting(ref, N, m)
    res["solve_within_limit"] = bool(sol["ok"])
    res["solve_side_correct"] = bool(sol["best"]["az"] > 0 and sol["best"]["el"] > 0)
    relit = lighting_ratios(shade(N, sol["best"]["az"], sol["best"]["el"], sol["best"]["key_env_ratio"]), N, m)
    res["solve_reproduces_ratios"] = bool(abs(math.log(relit["azimuth"] / ref["azimuth"])) < math.log(1.2) and abs(math.log(relit["height"] / ref["height"])) < math.log(1.2))
    res["few_pixels_none"] = bool(lighting_ratios(shade(N, *true), N, np.zeros_like(m))["azimuth"] is None)
    kv = np.clip(N @ _key_dir(45, 40), 0, 1)
    res["shadow_ratio"] = bool(lighting_ratios(shade(N, *true), N, m, kv)["shadow"] < 0.6)
    lin = lambda h: np.asarray(ct.srgb_to_linear(ct.hex_to_srgb(h)), dtype=float)
    enc = lambda v: np.clip(ct.linear_to_srgb(np.clip(v, 0, 1)), 0, 1).tolist()
    target = {"a": "#8C6A44", "b": "#C9B79A", "c": "#4A3A2C"}
    cur = {"a": "#5A4630", "b": "#C9B79A", "c": "#4A3A2C"}
    k = 0.8   # 渲染整体偏暗 20%：属全局曝光，不应回写
    parts = [{"id": i, "hex": cur[i], "role": "fur_melanin", "render_srgb": enc(lin(cur[i]) * 0.5 * k), "ref_srgb": enc(lin(target[i]) * 0.5),
              "area_frac": 0.3} for i in "abc"]
    r1 = color_round(parts)
    res["global_exposure_isolated"] = bool(abs(r1["global_exposure"] - 1 / k) < 0.02)
    pa = {p["id"]: p for p in r1["parts"]}
    res["matched_parts_untouched"] = bool(pa["b"]["within"] and pa["c"]["within"] and pa["b"]["new_hex"] == cur["b"])
    d0 = ct.delta_e2000(ct.hex_to_lab(cur["a"]), ct.hex_to_lab(target["a"]))
    d1 = ct.delta_e2000(ct.hex_to_lab(pa["a"]["new_hex"]), ct.hex_to_lab(target["a"]))
    res["correction_moves_toward_target"] = bool(not pa["a"]["within"] and d1 < d0)
    res["damped_not_overshoot"] = bool(all(0.55 ** 0.7 - 1e-9 <= x <= 1.8 ** 0.7 + 1e-9 for x in pa["a"]["ratio_applied"]))
    hexv = cur["a"]
    for _ in range(5):
        pp = [dict(parts[0], hex=hexv, render_srgb=enc(lin(hexv) * 0.5 * k))] + parts[1:]
        rr = color_round(pp)
        hexv = {p["id"]: p for p in rr["parts"]}["a"]["new_hex"]
    res["converges_within_rounds"] = bool(rr["within_count"] == 3 or ct.delta_e2000(ct.hex_to_lab(hexv), ct.hex_to_lab(target["a"])) < 8)
    cast = np.array([1.12, 1.0, 0.86])
    np_parts = [{"id": i, "hex": h, "role": "fur_pheomelanin_pale" if False else "fur_melanin", "render_srgb": enc(lin(h) * 0.5 * cast), "ref_srgb": enc(lin(h) * 0.5),
                 "area_frac": 0.3, "neutral": True} for i, h in (("n1", "#B0B0B0"), ("n2", "#8A8A8A"), ("n3", "#D0D0D0"))]
    r2 = color_round(np_parts)
    res["neutral_cast_blocks_palette_change"] = bool(r2["pipeline_problem"] and all(p["new_hex"] == q["hex"] for p, q in zip(r2["parts"], np_parts)))
    bad = 0
    for fn, args in ((solve_lighting, ({"azimuth": None, "height": None}, N, m)), (color_round, ([],))):
        try:
            fn(*args)
        except ValueError:
            bad += 1
    res["bad_inputs_rejected"] = bad == 2
    return res


if __name__ == "__main__":
    if len(sys.argv) > 1 and sys.argv[1] == "selfcheck":
        r = selfcheck()
        print(json.dumps(r, ensure_ascii=False, indent=1))
        sys.exit(0 if all(r.values()) else 1)
    print(__doc__)
    sys.exit(2)
