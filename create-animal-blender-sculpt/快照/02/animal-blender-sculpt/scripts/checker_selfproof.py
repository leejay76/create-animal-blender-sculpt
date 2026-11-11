#!/usr/bin/env python3
"""checker_selfproof.py —— 检查器自证与门限标定（细则 09 §6.1–§6.6、§6.8、附录 B）。

每个检查器配好样例（应通过）与坏样例（应不通过，每个只种入一种已知缺陷），样例由简单参数化几何与程序化纹理构成，
真值已知，不使用任何外部素材。自证判据（09 §6.3）：好样例判通过；每个坏样例被判不通过；配准类把故意偏离的先验还原到容差内；
好、坏样例的归一化度量间隔不小于配置的间隔余量。未通过自证的检查器输出“不可判断”，不得作为通过依据。
运行时机：首次使用、检查器或其依赖变更后、运行环境变更后各一次；结果写入报告与台账。
用法：
  python checker_selfproof.py [--out selfproof.json] [--only 名称片段] [--slow] [--L-px 400]
  自动发现本文件中全部 proof_ 开头的函数并汇总；失败给出回溯；带 slow 标记的默认跳过。
退出码：0 全部通过自证，1 存在未通过，2 输入错误。
纯 numpy，不访问网络，不依赖 Blender。依赖 Blender 的检查器（BVH 相交、渲染适配）由 bl_checks.selfproof() 在 Blender 内自证。
"""
import argparse
import json
import sys
import traceback

import numpy as np

import camera_registration as cr
import color_tools as ct
import metrics_image as mi
import metrics_mesh as mm
from abs_common import P, atomic_write_json, now_iso

SLOW = set()


def slow(fn):
    SLOW.add(fn.__name__)
    return fn


def calibrate_threshold(good, bad, higher_is_better=True):
    """门限标定（09 §6.4）：取在坏样例最优值与好样例最差值之间，向严格一侧留出配置比例的余量。"""
    frac = P("metrology", "calib_margin_frac")
    if higher_is_better:
        wg, bb = min(good), max(bad)
        return wg - frac * (wg - bb) if wg > bb else None
    wg, bb = max(good), min(bad)
    return wg + frac * (bb - wg) if bb > wg else None


def _verdict(name, good, bad, extra_ok=True, detail=None, higher_is_better=True):
    """good、bad 为归一化到 0–1 的度量（higher_is_better 时越大越好）。"""
    margin = P("metrology", "sep_margin")
    gap = (min(good) - max(bad)) if higher_is_better else (min(bad) - max(good))
    ok = bool(gap >= margin and extra_ok)
    return {"checker": name, "certified": ok, "good": [float(x) for x in good], "bad": [float(x) for x in bad],
            "gap": float(gap), "margin_required": margin,
            "calibrated_threshold": calibrate_threshold(good, bad, higher_is_better), "detail": detail or {}}


# ---------------- 合成对照体 ----------------

def synth_points(pose_lift=0.0, asym=True, seed=0, n=None):
    """合成四足样体的表面点：胶囊躯干 + 头 + 尾 + 四肢；pose_lift 抬起一条前肢（姿态改变难例）。
    asym=False 时头尾不上抬，正面与背面的正交剪影相同（前后翻转难例）。"""
    n = n or P("metrology", "surface_samples")
    parts = []
    V, F = mm.make_capsule(0.18, 0.45)
    V = V * np.array([1.0, 0.8, 1.3])  # 躯干截面为侧扁深胸（非正圆），与真实动物相近；正圆躯干在纯侧视下仰角不可观测
    parts.append((V, F, 0.42))
    V, F = mm.make_capsule(0.10, 0.08); parts.append((V + np.array([0.75, 0, 0.18 if asym else 0.0]), F, 0.14))
    V, F = mm.make_capsule(0.03, 0.2); parts.append((V + np.array([-0.85, 0, 0.1 if asym else 0.0]), F, 0.08))
    for i, (x, y) in enumerate([(0.35, 0.12), (0.35, -0.12), (-0.35, 0.12), (-0.35, -0.12)]):
        V, F = mm.make_capsule(0.05, 0.2, axis=2)
        off = np.array([x, y, -0.35])
        if i == 0 and pose_lift:
            V = V @ np.array([[np.cos(pose_lift), 0, np.sin(pose_lift)], [0, 1, 0], [-np.sin(pose_lift), 0, np.cos(pose_lift)]]).T
            off = off + np.array([0.12 * np.sin(pose_lift), 0, 0.1 * (1 - np.cos(pose_lift))])
        parts.append((V + off, F, 0.09))
    tot = sum(w for _, _, w in parts)
    pts = np.concatenate([mm.sample_surface(V, F, int(n * w / tot), seed + i) for i, (V, F, w) in enumerate(parts)])
    # 资产坐标约定：头朝 −Y、左右为 X、Z 向上；az=0 为正面视图，az=±90 为侧面视图
    return np.stack([pts[:, 1], -pts[:, 0], pts[:, 2]], axis=1)


L_SYN, PIVOT = 1.9, [0.0, 0.0, 0.0]


def _render_mask(points, cam):
    u, v, _ = cr.project(points, cam)
    return cr.rasterize_points(u, v, cam["width"], cam["height"])


def _reg_err(res, true):
    c = res["camera"]
    k = true["width"] / float(c["width"])
    wrap = lambda a: abs(((a + 180) % 360) - 180)
    return {"az": wrap(c["az"] - true["az"]), "el": abs(c["el"] - true["el"]), "s_rel": abs(c["s"] / true["s"] - 1),
            "du": abs(c["du"] * k - true["du"]), "dv": abs(c["dv"] * k - true["dv"])}


def _reg_ok(err):
    t = P("metrology", "reg_recover_tol")
    return err["az"] <= t["az_deg"] and err["el"] <= t["el_deg"] and err["s_rel"] <= t["s_rel"] and err["du"] <= t["du_px"] and err["dv"] <= t["dv_px"]


# ---------------- 自证项 ----------------

def proof_camera_model():
    """相机模型：投影往返与轨道不变量（09 §1.2 自检 1、2）。"""
    r = cr.self_check()
    bad_cam = cr.make_camera(30, 10, 1, 0, 0, PIVOT, L_SYN, 512, 384)
    X = np.random.default_rng(1).normal(0, 0.3, (32, 3))
    u, v, z = cr.project(X, bad_cam)
    wrong = cr.unproject(u, v, np.linalg.norm(X - cr.camera_frame(30, 10, PIVOT, bad_cam["d_L"] * L_SYN)[0], axis=1), bad_cam)  # 种入缺陷：把欧氏距离当深度
    bad_err = float(np.abs(wrong - X).max() / L_SYN)
    good = [1.0 if r["ok"] else 0.0]
    bad = [0.0 if bad_err > r["tol"] else 1.0]
    return _verdict("camera_model", good, bad, detail={"selfcheck": r, "euclid_depth_defect_err": bad_err})


def proof_registration_prior_offset():
    """配准：先验角度大幅偏离真值、整体尺寸漂移、主点偏移仍能还原（难例：先验偏离、尺寸漂移、主点偏移、非对称）。"""
    pts = synth_points()
    dense = synth_points(n=P("metrology", "surface_samples_refine"))
    ref_pts = synth_points(seed=21, n=P("metrology", "surface_samples_refine"))  # 参考掩膜用独立的高密度采样生成
    cases, errs = [(37.3, 12.4, 1.15, 9.0, -6.0, 80.0), (-64.6, 21.7, 0.82, -11.0, 7.0, -20.0), (118.7, -8.3, 1.3, 4.0, 12.0, 150.0)], []
    for az, el, s, du, dv, prior in cases:
        true = cr.make_camera(az, el, s, du, dv, PIVOT, L_SYN, 512, 384)
        res = cr.register(pts, _render_mask(ref_pts, true), L_SYN, PIVOT, prior_az=prior, prior_el=0.0, points_refine=dense)
        errs.append(_reg_err(res, true))
    ok = [_reg_ok(e) for e in errs]
    # 坏样例：体量错误的白模（缺头与尾）应得到明显更低的 IoU
    true = cr.make_camera(*cases[0][:5], PIVOT, L_SYN, 512, 384)
    V, F = mm.make_capsule(0.18, 0.45, axis=1)
    bad_res = cr.register(mm.sample_surface(V, F, 20000, 5), _render_mask(pts, true), L_SYN, PIVOT, prior_az=80.0, prior_el=0.0)
    good_res = cr.register(pts, _render_mask(pts, true), L_SYN, PIVOT, prior_az=80.0, prior_el=0.0)
    return _verdict("registration", [good_res["silhouette_iou"]], [bad_res["silhouette_iou"]], extra_ok=all(ok),
                    detail={"recover_errors": errs, "recovered_within_tol": ok})


@slow
def proof_registration_front_back():
    """配准：前后翻转样例被正确消歧或标“前后未定”（难例：前后翻转、近对称剪影）。"""
    pts = synth_points(asym=False)
    true = cr.make_camera(0.0, 0.0, 1.0, 0.0, 0.0, PIVOT, L_SYN, 512, 384, ortho=True)
    mask = _render_mask(pts, true)
    wrap = lambda a: abs(((a + 180) % 360) - 180)
    res = cr.register(pts, mask, L_SYN, PIVOT, prior_az=None, ortho=True)
    amb_ok = res["front_back_ambiguous"]
    # 规格给出的前后可辨特征：头在近侧（相机位于头的一侧，|az| < 90°）
    res2 = cr.register(pts, mask, L_SYN, PIVOT, prior_az=None, ortho=True,
                       discernible_feature_check=lambda c: wrap(c["az"]) < 90)
    solved = wrap(res2["camera"]["az"]) <= 2.0 and not res2["front_back_ambiguous"]
    return _verdict("registration_front_back", [1.0 if (amb_ok and solved) else 0.0], [0.0],
                    detail={"no_prior": res["disambiguation"], "with_feature": res2["disambiguation"], "az": res2["camera"]["az"]})


def proof_silhouette_iou_contour():
    """剪影 IoU 与轮廓距离：好样例为同形小扰动；坏样例各种入一种缺陷（比例错、缺部件、被裁切、阴影粘连、多连通块丢失）。"""
    pts = synth_points()
    cam = cr.make_camera(90, 5, 1, 0, 0, PIVOT, L_SYN, 512, 384)  # 侧面视图
    ref = _render_mask(pts, cam)
    lpx = float(np.ptp(np.nonzero(ref)[1]))
    good = [mi.silhouette_iou(_render_mask(synth_points(seed=s), cam), ref) for s in (11, 12)]
    stretched = pts * np.array([1.0, 1.12, 1.0])
    V, F = mm.make_capsule(0.18, 0.45, axis=1)
    cropped = ref.copy(); cropped[:, :int(ref.shape[1] * 0.42)] = False
    shadow = ref.copy(); ys, xs = np.nonzero(ref); shadow[ys.max() - 2:ys.max() + 14, xs.min():xs.max()] = True
    bads = {"比例错": _render_mask(stretched, cam), "缺部件": _render_mask(mm.sample_surface(V, F, 20000, 3), cam),
            "被裁切的视图": cropped, "阴影与主体粘连": shadow}
    bad = [mi.silhouette_iou(m, ref) for m in bads.values()]
    cd_good = mi.contour_distance(_render_mask(synth_points(seed=11), cam), ref, lpx)["p95_L"]
    cd_bad = [mi.contour_distance(m, ref, lpx)["p95_L"] for m in bads.values()]
    multi = ref.copy(); multi[5:25, 5:60] = True
    kept, dropped = mi.keep_components(multi)
    return _verdict("silhouette_iou", good, bad, extra_ok=(cd_good < min(cd_bad) and dropped == 0),
                    detail={"bad_cases": dict(zip(bads, bad)), "contour_p95_good": cd_good, "contour_p95_bad": cd_bad,
                            "multi_component_dropped": dropped})


def proof_detail_ratio(L_px=400):
    """细节量比：双侧区间，过平滑落在下限之外、过噪声落在上限之外（难例：过平滑、过噪声）。"""
    rng = np.random.default_rng(7)
    y, x = np.indices((L_px, L_px))
    region = ((x - L_px / 2) ** 2 + (y - L_px / 2) ** 2) < (0.4 * L_px) ** 2
    base = mi.gaussian_blur(rng.random((L_px, L_px)).astype(np.float32), 2.0)
    amp = float(base.std())
    ref = base
    good = [mi.detail_ratio(mi.gaussian_blur(rng.random((L_px, L_px)).astype(np.float32), 2.0) * 1.0, ref, region),
            mi.detail_ratio(base * 1.1, ref, region)]
    smooth = mi.detail_ratio(mi.gaussian_blur(base, 6.0), ref, region)
    extra = mi.gaussian_blur(rng.random((L_px, L_px)).astype(np.float32), 2.0)
    noisy = mi.detail_ratio(base + 3.0 * (extra - extra.mean()), ref, region)  # 种入同尺度、3 倍幅度的伪细节
    lo, hi = P("metrology", "detail_ratio_interval")
    in_band = all(lo <= g <= hi for g in good)
    out_band = smooth < lo and noisy > hi
    score = lambda r: 1.0 - min(1.0, abs(np.log(r)) / np.log(4.0))
    return _verdict("detail_ratio", [score(g) for g in good], [score(smooth), score(noisy)], extra_ok=(in_band and out_band),
                    detail={"good_r": good, "oversmooth_r": smooth, "overnoise_r": noisy, "interval": [lo, hi],
                            "texture_amplitude": amp})


def proof_symmetry():
    """对称度：近对称剪影得高分，非对称得低分（难例：近对称、非对称）。"""
    y, x = np.indices((300, 400))
    sym = (((x - 200) / 150.0) ** 2 + ((y - 150) / 90.0) ** 2) < 1
    near = sym.copy(); near[140:150, 345:352] = True
    asym = sym.copy(); asym[60:150, 300:398] = True; asym[150:, :120] = False
    good = [mi.symmetry_iou(sym, 200.0)["symmetry"], mi.symmetry_iou(near, 200.0)["symmetry"]]
    bad = [mi.symmetry_iou(asym, 200.0)["symmetry"]]
    return _verdict("symmetry", good, bad)


def proof_mesh_health():
    """网格健康：洞、翻转法线、重合顶点各种入一例；另含薄件（好样例）。"""
    V, F = mm.make_capsule(0.2, 0.5)
    thinV, thinF = mm.make_capsule(0.004, 0.5)
    good = [1.0 if mm.mesh_health(V, F)["watertight"] else 0.0, 1.0 if mm.mesh_health(thinV, thinF)["watertight"] else 0.0]
    Ff = F.copy(); Ff[5] = Ff[5][::-1]
    Vd = np.concatenate([V, V[:1]]); Fd = F.copy(); Fd[0, 0] = len(V)
    bads = {"洞": mm.mesh_health(V, F[:-3]), "翻转法线": mm.mesh_health(V, Ff), "重合顶点": mm.mesh_health(Vd, Fd)}
    bad = [1.0 if h["watertight"] else 0.0 for h in bads.values()]
    V2 = np.concatenate([V, V + np.array([3.0, 0, 0])]); F2 = np.concatenate([F, F + len(V)])
    comps_ok = mm.mesh_health(V2, F2)["components"] == 2
    return _verdict("mesh_health", good, bad, extra_ok=comps_ok, detail={k: {a: b for a, b in h.items() if a != "signed_volume"} for k, h in bads.items()})


def proof_section_ar():
    """截面纵横比：圆管截面（玩具感）与实测扁截面可分；闭式解核对。"""
    V, F = mm.make_capsule(0.2, 0.5)
    target = 0.6
    Vt = V.copy(); Vt[:, 2] *= target
    err = lambda v: abs(mm.section_ar(v, F, [0, 0, 0], [1, 0, 0], [0, 1, 0]) / target - 1)
    good = [1 - err(Vt)]
    bad = [1 - err(V)]
    area = mm.section_area(Vt, F, [0, 0, 0], [1, 0, 0])
    closed = abs(area / (np.pi * 0.2 * 0.2 * target) - 1) < 0.02
    return _verdict("section_ar", good, bad, extra_ok=closed, detail={"area": area})


def proof_root_anchor():
    """附件根部符号距离判据（零悬空）：穿插过深、悬空、间隙超限逐种各一例（难例）。宿主为解析胶囊距离场。"""
    def sdf_capsule(p, r=0.2, h=0.5):
        q = np.asarray(p, dtype=np.float64).copy()
        q[..., 0] = np.abs(q[..., 0]) - np.minimum(np.abs(q[..., 0]), h)
        return np.linalg.norm(q, axis=-1) - r

    dmax = 0.3 * 0.03
    cases_good = [np.array([0.1, 0.2 - 0.004, 0.0]), np.array([0.0, 0.0, 0.2 - 0.008])]
    cases_bad = {"悬空": np.array([0.1, 0.2 + 0.01, 0.0]), "间隙超限": np.array([0.0, 0.2 + 0.002, 0.0]),
                 "深植过深": np.array([0.1, 0.2 - 0.05, 0.0])}
    good = [1.0 if mm.root_anchor_ok(float(sdf_capsule(p)), dmax) else 0.0 for p in cases_good]
    bad = [1.0 if mm.root_anchor_ok(float(sdf_capsule(p)), dmax) else 0.0 for p in cases_bad.values()]
    return _verdict("root_anchor", good, bad, detail={k: float(sdf_capsule(p)) for k, p in cases_bad.items()})


def proof_mirror_pattern():
    """花纹不镜像：左右独立生成（好）与镜像复制（坏）。"""
    rng = np.random.default_rng(3)
    a = mi.gaussian_blur(rng.random((128, 256)).astype(np.float32), 5) > 0.5
    b = mi.gaussian_blur(rng.random((128, 256)).astype(np.float32), 5) > 0.5
    lim = P("material", "mirror_corr_max")
    good_c = mi.mirror_correlation(a, b[:, ::-1])
    bad_c = mi.mirror_correlation(a, a[:, ::-1])
    return _verdict("mirror_pattern", [1 - max(good_c, 0)], [1 - bad_c], extra_ok=(good_c < lim <= bad_c),
                    detail={"corr_independent": good_c, "corr_mirrored": bad_c, "limit": lim})


def proof_albedo_and_reference_paste():
    """材质隔离扫描：albedo 物理边界、参考照片被贴入（V18）、重复贴图（V13）。"""
    rng = np.random.default_rng(5)
    ref = mi.gaussian_blur(rng.random((256, 256)).astype(np.float32), 1.5)
    proc = mi.gaussian_blur(rng.random((256, 256)).astype(np.float32), 1.5)
    lim = P("material", "albedo_ref_ncc_max")
    ncc_good, ncc_bad = mi.bandpass_ncc(proc, ref, 256), mi.bandpass_ncc(ref * 0.8 + 0.05, ref, 256)
    m = np.ones((16, 16))
    ok_alb = mi.albedo_check((np.ones((16, 16, 3)) * 120).astype(np.uint8), m)
    bad_alb = mi.albedo_check((np.ones((16, 16, 3)) * 8).astype(np.uint8), m)
    tile = np.tile(rng.random((32, 32)), (8, 8))
    rep_good, rep_bad = mi.autocorr_secondary_peak(proc), mi.autocorr_secondary_peak(tile)
    rep_lim = P("material", "autocorr_secondary_peak_max")
    frac = P("material", "albedo_out_of_range_frac_max")
    extra = (ncc_good < lim <= ncc_bad) and ok_alb["frac_lt11"] <= frac < bad_alb["frac_lt11"] and (rep_good < rep_lim <= rep_bad)
    return _verdict("material_isolation_scan", [1 - max(ncc_good, 0)], [1 - ncc_bad], extra_ok=extra,
                    detail={"ncc_procedural": ncc_good, "ncc_pasted": ncc_bad, "repeat_procedural": rep_good, "repeat_tiled": rep_bad})


def proof_color_cast_and_ruler():
    """色彩与偏色检测：中性光标尺（好）与带色光、胶片曲线压缩（坏）。"""
    grays = [51, 118, 230]

    def cards(tint=(1, 1, 1), curve=lambda x: x):
        o = {}
        for name, k in (("key", 0.9), ("up", 0.7), ("shade", 0.25)):
            g = [{"albedo_srgb": a, "rendered_srgb": [float(ct.linear_to_srgb(curve(ct.srgb_to_linear(a / 255.0) * k * t))) for t in tint]} for a in grays]
            pal = []
            for hx in ("#8C6A44", "#B0452C"):
                lin = ct.srgb_to_linear(ct.hex_to_srgb(hx)) * k * np.array(tint)
                pal.append({"albedo_hex": hx, "rendered_srgb": [float(x) for x in ct.linear_to_srgb(curve(lin))]})
            o[name] = {"gray": g, "palette": pal}
        return {"view_transform": "Standard", "orientations": o, "texture_vs_slot": [{"tex_srgb": [0.5, 0.4, 0.3], "slot_srgb": [0.5, 0.4, 0.3]}]}

    passed = lambda c: float(all(r["status"] == "通过" for r in ct.evaluate_ruler(c)))
    good = [passed(cards())]
    bad = [passed(cards(tint=(0.9, 1.0, 1.15))), passed(cards(curve=lambda x: x ** 1.3 * 0.9))]
    de = float(ct.delta_e2000([50, 2.6772, -79.7751], [50, 0, -82.7485]))
    return _verdict("color_cast_ruler", good, bad, extra_ok=abs(de - 2.0425) < 1e-3, detail={"ciede2000_reference_pair": de})


def proof_count_components():
    """计数：可数项按连通域计数，好样例数对，坏样例多一个或粘连少一个。"""
    def comb(n, gap):
        m = np.zeros((60, 400), bool)
        for i in range(n):
            m[10:50, 20 + i * 40:20 + i * 40 + (40 - gap)] = True
        return m

    target = 5
    cnt = lambda m: mi.label_components(m)[1]
    good = [1.0 if cnt(comb(5, 12)) == target else 0.0]
    bad = [1.0 if cnt(comb(6, 12)) == target else 0.0, 1.0 if cnt(comb(5, 0)) == target else 0.0]
    return _verdict("count", good, bad)


def discover():
    g = globals()
    return sorted(k for k in g if k.startswith("proof_") and callable(g[k]))


def run(only=None, include_slow=False):
    results, failed = {}, []
    for name in discover():
        if only and only not in name:
            continue
        if name in SLOW and not include_slow:
            results[name] = {"checker": name[6:], "certified": None, "skipped": "slow"}
            continue
        try:
            r = globals()[name]()
            results[name] = r
            if not r["certified"]:
                failed.append(name)
        except Exception:  # 失败给出回溯
            results[name] = {"checker": name[6:], "certified": False, "traceback": traceback.format_exc()}
            failed.append(name)
    return results, failed


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--out"); ap.add_argument("--only"); ap.add_argument("--slow", action="store_true")
    args = ap.parse_args(argv)
    results, failed = run(args.only, args.slow)
    if not results:
        print("INPUT_ERROR: 没有匹配的自证项")
        return 2
    report = {"time": now_iso(), "numpy": np.__version__, "python": sys.version.split()[0],
              "checkers": {r["checker"]: r for r in results.values()},
              "summary": {"total": len(results), "certified": sum(1 for r in results.values() if r.get("certified")),
                          "failed": failed, "skipped_slow": [k for k, r in results.items() if r.get("skipped")]}}
    for k, r in results.items():
        st = "跳过(slow)" if r.get("skipped") else ("通过自证" if r["certified"] else "未通过自证 → 输出一律为“不可判断”")
        print("%-38s %s%s" % (k, st, "" if r.get("skipped") or "gap" not in r else "  间隔=%.3f" % r["gap"]))
        if r.get("traceback"):
            print(r["traceback"])
    if args.out:
        atomic_write_json(args.out, report)
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
