#!/usr/bin/env python3
"""camera_registration.py —— 轨道相机模型、投影与反投影、相机配准（细则 09 §1.2、§2）。

纯 numpy，不依赖 Blender。配准把参考掩膜当作比较目标：反解某张参考视图的真实相机参数。
掩膜只做比较目标，不得用来生成任何几何（通则 1）。
世界系：右手系，Z 向上；az=0、el=0 时相机位于枢轴 −Y 侧朝 +Y 看，X 为参考图右方。
命令行：
  python camera_registration.py selfcheck
  python camera_registration.py register --points pts.npy --mask ref_mask.png --L 1.0 --pivot 0,0,0 \
         [--prior-az 90 --prior-el 0] [--ortho] [--out cam.json]
退出码：0 成功，1 自检或配准不达标，2 输入错误。
"""
import argparse
import json
import math
import sys

import numpy as np

from abs_common import P, mask_from_image, read_image
from metrics_image import dilate, erode, fill_holes, keep_components, resize_area, silhouette_iou

Z = np.array([0.0, 0.0, 1.0])


def _unit(v):
    return v / (np.linalg.norm(v) + 1e-20)


def camera_frame(az_deg, el_deg, pivot, d):
    """返回 (pos, right, fwd, up)。|el| 须在配置的范围内；近垂直视角按 09 §2.7 另行处理。"""
    lo, hi = P("metrology", "el_range_deg")
    if not (lo <= el_deg <= hi):
        raise ValueError("INPUT_ERROR: el=%.2f 超出 [%s, %s]，按 09 §2.7 处理" % (el_deg, lo, hi))
    az, el = math.radians(az_deg), math.radians(el_deg)
    c = np.asarray(pivot, dtype=np.float64)
    pos = c + d * np.array([math.sin(az) * math.cos(el), -math.cos(az) * math.cos(el), math.sin(el)])
    fwd = _unit(c - pos)
    right = _unit(np.cross(fwd, Z))
    up = np.cross(right, fwd)
    return pos, right, fwd, up


def focal_px(height_px, fov_v_deg=None):
    """基准像素焦距 f：由竖直视场角换算。"""
    if fov_v_deg is None:
        fov_v_deg = P("metrology", "default_fov_v_deg")
    return 0.5 * height_px / math.tan(math.radians(fov_v_deg) / 2.0)


def make_camera(az, el, s, du, dv, pivot, L, width, height, d_L=None, fov_v_deg=None, ortho=False, res_long=None):
    """组装相机参数字典。du、dv 为像素偏移，只对应 res_long 标注的分辨率（09 §1.5）。"""
    if d_L is None:
        d_L = P("metrology", "default_cam_dist")
    return {"az": float(az), "el": float(el), "s": float(s), "du": float(du), "dv": float(dv),
            "pivot": [float(x) for x in pivot], "L": float(L), "d_L": float(d_L),
            "width": int(width), "height": int(height), "res_long": int(res_long or max(width, height)),
            "fov_v_deg": float(fov_v_deg if fov_v_deg is not None else P("metrology", "default_fov_v_deg")),
            "ortho": bool(ortho)}


def project(X, cam):
    """投影世界点 X (N,3) → (u, v, depth)。深度取相机轴方向 q.fwd，不是欧氏距离。"""
    pos, right, fwd, up = camera_frame(cam["az"], cam["el"], cam["pivot"], cam["d_L"] * cam["L"])
    q = np.asarray(X, dtype=np.float64) - pos
    qr, qf, qu = q @ right, q @ fwd, q @ up
    f = focal_px(cam["height"], cam["fov_v_deg"])
    cx, cy = cam["width"] / 2.0, cam["height"] / 2.0
    if cam["ortho"]:
        k = cam["s"] * f / (cam["d_L"] * cam["L"])  # s·f 当作像素每单位长度的比例（按枢轴处的透视比例归一）
        u = cx + cam["du"] + k * qr
        v = cy + cam["dv"] - k * qu
    else:
        u = cx + cam["du"] + cam["s"] * f * qr / qf
        v = cy + cam["dv"] - cam["s"] * f * qu / qf
    return u, v, qf


def unproject(u, v, z, cam):
    """反投影：给定像素 (u, v) 与沿 fwd 方向的深度 z，返回世界点。"""
    pos, right, fwd, up = camera_frame(cam["az"], cam["el"], cam["pivot"], cam["d_L"] * cam["L"])
    f = focal_px(cam["height"], cam["fov_v_deg"])
    cx, cy = cam["width"] / 2.0, cam["height"] / 2.0
    u, v, z = np.asarray(u, dtype=np.float64), np.asarray(v, dtype=np.float64), np.asarray(z, dtype=np.float64)
    if cam["ortho"]:
        k = cam["s"] * f / (cam["d_L"] * cam["L"])
        a, b = (u - cx - cam["du"]) / k, -(v - cy - cam["dv"]) / k
        return pos + a[:, None] * right + z[:, None] * fwd + b[:, None] * up
    a = (u - cx - cam["du"]) / (cam["s"] * f)
    b = -(v - cy - cam["dv"]) / (cam["s"] * f)
    return pos + z[:, None] * (a[:, None] * right + fwd + b[:, None] * up)


def rescale_camera(cam, new_long):
    """把相机换算到另一工作分辨率：du、dv 按分辨率比例换算（09 §1.5、§2.3 第 5 步）。"""
    k = new_long / float(max(cam["width"], cam["height"]))
    out = dict(cam)
    out["width"], out["height"] = int(round(cam["width"] * k)), int(round(cam["height"] * k))
    out["du"], out["dv"], out["res_long"] = cam["du"] * k, cam["dv"] * k, int(new_long)
    return out


def self_check(seed=0):
    """工具适配与自检第 1、2 项（09 §1.2）：投影往返误差与轨道不变量。第 3 项由 bl_render_review.adapter_check 完成。"""
    rng = np.random.default_rng(seed)
    tol = P("metrology", "proj_roundtrip_tol")
    worst_rt, worst_orbit = 0.0, 0.0
    pivot, L = np.array([0.3, -0.2, 0.5]), 1.7
    piv_px = None
    for ortho in (False, True):
        for _ in range(24):
            cam = make_camera(rng.uniform(-180, 180), rng.uniform(-80, 80), rng.uniform(0.6, 1.6), rng.uniform(-20, 20),
                              rng.uniform(-20, 20), pivot, L, 640, 480, ortho=ortho)
            X = pivot + rng.normal(0, 0.3 * L, (64, 3))
            u, v, z = project(X, cam)
            X2 = unproject(u, v, z, cam)
            worst_rt = max(worst_rt, float(np.abs(X2 - X).max() / L))
            pos, right, fwd, up = camera_frame(cam["az"], cam["el"], pivot, cam["d_L"] * L)
            R = np.stack([right, fwd, up])
            worst_orbit = max(worst_orbit, abs(np.linalg.norm(pos - pivot) / (cam["d_L"] * L) - 1.0),
                              float(np.abs(R @ R.T - np.eye(3)).max()), abs(np.linalg.det(R) - 1.0))
            c0 = dict(cam); c0["du"] = c0["dv"] = 0.0
            pu, pv, _ = project(pivot[None, :], c0)
            piv = np.array([pu[0], pv[0]])
            worst_orbit = max(worst_orbit, float(np.abs(piv - np.array([320.0, 240.0])).max()))
    ok = worst_rt <= tol and worst_orbit <= 1e-6
    return {"roundtrip_rel_err": worst_rt, "orbit_invariant_err": worst_orbit, "tol": tol, "ok": bool(ok)}


def rasterize_points(u, v, width, height, close_px=None, fill=False):
    """由投影点得到模型剪影：点溅射后做闭合（09 §2.2）。

    close_px 为空时按点密度自适应：闭合半径约为投影点平均间距的 2.5 倍，保证表面采样点之间的空隙被闭合，
    而肢体之间的真实负空间保留。fill=True 时再做孔洞填充；配准评分不填充，以免抹掉参考中真实存在的负空间。
    """
    m = np.zeros((height, width), dtype=bool)
    ui, vi = np.floor(u).astype(int), np.floor(v).astype(int)  # 像素 i 覆盖 [i, i+1)，图像中心为 (W/2, H/2)
    ok = (ui >= 0) & (ui < width) & (vi >= 0) & (vi < height)
    m[vi[ok], ui[ok]] = True
    if close_px is None:
        n_ok = int(ok.sum())
        if n_ok < 2:
            close_px = 2
        else:
            # 平均点间距 ≈ sqrt(剪影面积估计 / 点数)；面积估计取投影包围盒面积的一半
            area = 0.5 * float(np.ptp(ui[ok]) + 1) * float(np.ptp(vi[ok]) + 1)
            close_px = int(min(12, max(2, math.ceil(2.5 * math.sqrt(area / n_ok)))))
    if close_px > 0:
        m = erode(dilate(m, close_px), close_px)
    return fill_holes(m) if fill else m


def _closed_form(points, ref_mask, cam):
    """闭式初值（09 §2.3 第 1 步）：s 取分位数跨度之比（限幅），du、dv 取包围盒中心对齐量。"""
    qlo, qhi = P("metrology", "closed_form_quantiles")
    c = dict(cam); c["s"], c["du"], c["dv"] = 1.0, 0.0, 0.0
    u, v, _ = project(points, c)
    ys, xs = np.nonzero(ref_mask)
    if len(xs) == 0:
        raise ValueError("INPUT_ERROR: 参考掩膜为空")
    mu = np.percentile(xs + 0.5, [qlo, qhi]); mv = np.percentile(ys + 0.5, [qlo, qhi])
    pu = np.percentile(u, [qlo, qhi]); pv = np.percentile(v, [qlo, qhi])
    if (mu[1] - mu[0]) >= (mv[1] - mv[0]):
        s = (mu[1] - mu[0]) / max(pu[1] - pu[0], 1e-9)
    else:
        s = (mv[1] - mv[0]) / max(pv[1] - pv[0], 1e-9)
    lo, hi = P("metrology", "s_clamp")
    s = float(min(max(s, lo), hi))
    cx, cy = cam["width"] / 2.0, cam["height"] / 2.0
    # s 作用于以主点为中心的坐标，先缩放再对齐中心
    pcu = cx + s * ((pu[0] + pu[1]) / 2 - cx)
    pcv = cy + s * ((pv[0] + pv[1]) / 2 - cy)
    return s, float((mu[0] + mu[1]) / 2 - pcu), float((mv[0] + mv[1]) / 2 - pcv)


def angle_prior_deviation(az, el, prior_az, prior_el, allow_lr_flip=True):
    """角度偏离先验 = max(|Δaz|/方位带, |Δel|/仰角带)，取值 0 至 1。允许左右翻转时比较方位的绝对值。"""
    if prior_az is None:
        return 0.0
    band_az, band_el = P("metrology", "prior_band_az_deg"), P("metrology", "prior_band_el_deg")
    wrap = lambda a: ((a + 180.0) % 360.0) - 180.0
    daz = abs(abs(wrap(az)) - abs(wrap(prior_az))) if allow_lr_flip else abs(wrap(az - prior_az))
    dele = abs(el - (prior_el or 0.0))
    return float(min(1.0, max(daz / band_az, dele / band_el)))


def score_camera(points, ref_mask, cam, prior_az=None, prior_el=None, fill=False):
    """score = IoU(模型剪影, 参考掩膜) − λ_prior · 角度偏离先验（09 §2.2）。返回 (score, iou)。"""
    u, v, z = project(points, cam)
    if not cam["ortho"] and (z <= 1e-9).any():
        return -1.0, 0.0
    m = rasterize_points(u, v, cam["width"], cam["height"], fill=fill)
    iou = silhouette_iou(m, ref_mask)
    lam = P("metrology", "prior_penalty") if prior_az is not None else 0.0
    return iou - lam * angle_prior_deviation(cam["az"], cam["el"], prior_az, prior_el), iou


def _descend(points, ref_mask, cam, rounds, prior_az, prior_el, step_scale=1.0, free=("az", "el", "s", "du", "dv")):
    st = P("metrology", "cd_init_step")
    step = {"az": st["az_deg"] * step_scale, "el": st["el_deg"] * step_scale, "s": st["s"] * step_scale,
            "du": st["du_px"] * step_scale, "dv": st["dv_px"] * step_scale}
    lo_el, hi_el = P("metrology", "el_range_deg")
    best = dict(cam)
    best_score, best_iou = score_camera(points, ref_mask, best, prior_az, prior_el)
    for _ in range(int(rounds)):
        improved = True
        guard = 0
        while improved and guard < 50:
            improved = False
            guard += 1
            for k in free:
                for sign in (+1, -1):
                    c = dict(best)
                    c[k] = c[k] + sign * step[k]
                    if k == "el" and not (lo_el <= c["el"] <= hi_el):
                        continue
                    if k == "s" and c["s"] <= 0.05:
                        continue
                    sc, io = score_camera(points, ref_mask, c, prior_az, prior_el)
                    if sc > best_score + 1e-6:
                        best, best_score, best_iou, improved = c, sc, io, True
        step = {k: v / 2.0 for k, v in step.items()}  # 整轮无改善则步长减半
    return best, best_score, best_iou


def register(points, ref_mask, L, pivot, prior_az=None, prior_el=None, extra_el=(), ortho=False, fov_v_deg=None,
             d_L=None, discernible_feature_check=None, points_refine=None):
    """相机配准（09 §2.3）：闭式初值 → 全周粗搜 → 局部优化 → 消歧 → 细化 → 记录。

    points：模型表面按面积采样的点 (N,3)；ref_mask：参考掩膜（任意分辨率，内部缩放到工作分辨率）。
    points_refine：细化阶段使用的更密采样点（配置 surface_samples_refine）；为空时沿用 points。细化分辨率下点间距
    大于约 1 像素时，剪影的采样噪声会淹没 2° 量级的角度差异，返回字段 refine_point_spacing_px 供判断。
    discernible_feature_check：可选回调 f(cam) → True/False/None，用规格给出的前后可辨特征核对候选相机（09 §2.4 第 3 步）。
    返回 09 §2.9 的配准输出字段。配准结果取代标注参数；标注只当弱先验（09 §2.5）。
    """
    ref_mask = np.asarray(ref_mask, dtype=bool)
    ref_mask, dropped = keep_components(ref_mask)
    work, refine = P("metrology", "work_res_long_px"), P("metrology", "refine_res_long_px")
    h0, w0 = ref_mask.shape

    def at_res(long_px):
        k = long_px / float(max(h0, w0))
        m = resize_area(ref_mask.astype(np.float32), k, k) > 0.5
        return m

    m_work = at_res(work)
    hh, ww = m_work.shape
    base = make_camera(0, 0, 1, 0, 0, pivot, L, ww, hh, d_L=d_L, fov_v_deg=fov_v_deg, ortho=ortho, res_long=work)
    els = sorted(set(list(P("metrology", "el_candidates_deg")) + [float(e) for e in extra_el]
                     + ([float(prior_el)] if prior_el is not None else [])))
    lo_el, hi_el = P("metrology", "el_range_deg")
    els = [e for e in els if lo_el <= e <= hi_el]
    step = P("metrology", "az_coarse_step_deg")
    cands = []
    for az in np.arange(-180.0, 180.0, step):
        for el in els:
            c = dict(base); c["az"], c["el"] = float(az), float(el)
            try:
                c["s"], c["du"], c["dv"] = _closed_form(points, m_work, c)
            except ValueError:
                raise
            sc, io = score_camera(points, m_work, c, prior_az, prior_el)
            cands.append((sc, io, c))
    cands.sort(key=lambda t: -t[0])
    top = cands[:int(P("metrology", "local_opt_top_k"))]
    refined = [_descend(points, m_work, c, P("metrology", "cd_rounds_coarse"), prior_az, prior_el) for _, _, c in top]
    refined.sort(key=lambda t: -t[1])
    best, best_score, best_iou = refined[0]
    gaps = [float(best_score - r[1]) for r in refined[1:]]

    # 消歧（09 §2.4）：前后翻转伙伴为 (180° − az, −el)
    disamb = "未提供先验，未做伙伴比较"
    ambiguous = False
    partner = dict(best)
    partner["az"] = ((180.0 - best["az"] + 180.0) % 360.0) - 180.0
    partner["el"] = -best["el"]
    if lo_el <= partner["el"] <= hi_el:
        partner["s"], partner["du"], partner["dv"] = _closed_form(points, m_work, partner)
        p_cam, p_score, p_iou = _descend(points, m_work, partner, P("metrology", "cd_rounds_coarse"), prior_az, prior_el)
        tol = P("metrology", "front_back_partner_tol")
        if abs(best_score - p_score) <= tol:
            verdict = None
            if discernible_feature_check is not None:
                a, b = discernible_feature_check(best), discernible_feature_check(p_cam)
                if a is True and b is not True:
                    verdict = "main"
                elif b is True and a is not True:
                    verdict = "partner"
            if verdict is None and prior_az is not None:
                da = angle_prior_deviation(best["az"], best["el"], prior_az, prior_el, allow_lr_flip=True)
                db = angle_prior_deviation(p_cam["az"], p_cam["el"], prior_az, prior_el, allow_lr_flip=True)
                if abs(da - db) > 1e-6:
                    verdict = "main" if da < db else "partner"
            if verdict == "partner":
                best, best_score, best_iou = p_cam, p_score, p_iou
                disamb = "伙伴得分差在容差内，按前后可辨特征或先验取伙伴解"
            elif verdict == "main":
                disamb = "伙伴得分差在容差内，按前后可辨特征或先验保留主解"
            else:
                disamb = "前后未定"
                ambiguous = True
        else:
            disamb = "主解与前后翻转伙伴得分差超过容差，取得分高者"
            if p_score > best_score:
                best, best_score, best_iou = p_cam, p_score, p_iou

    # 细化：提高工作分辨率，更小步长再做一轮；du、dv 按分辨率比例换算后存回
    m_ref = at_res(refine)
    cam_r = rescale_camera(best, refine)
    cam_r["height"], cam_r["width"] = m_ref.shape
    pts_r = points if points_refine is None else points_refine
    cam_r, sc_r, iou_r = _descend(pts_r, m_ref, cam_r, P("metrology", "cd_rounds_refine"), prior_az, prior_el, step_scale=0.25)
    u, v, _ = project(pts_r, cam_r)
    spacing = float(math.sqrt(max(float(m_ref.sum()), 1.0) / max(len(pts_r), 1)))
    final_mask = rasterize_points(u, v, cam_r["width"], cam_r["height"])
    final_iou = silhouette_iou(final_mask, m_ref)
    return {
        "prior": {"az": prior_az, "el": prior_el},
        "camera": cam_r,
        "score": float(sc_r),
        "silhouette_iou": float(final_iou),
        "top_candidate_score_gaps": gaps,
        "disambiguation": disamb,
        "front_back_ambiguous": bool(ambiguous),
        "work_resolution_long_px": int(refine),
        "refine_point_spacing_px": spacing,
        "dropped_small_components": int(dropped),
        "frozen": False,
    }


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd")
    sub.add_parser("selfcheck")
    a = sub.add_parser("register")
    a.add_argument("--points", required=True); a.add_argument("--mask", required=True)
    a.add_argument("--L", type=float, required=True); a.add_argument("--pivot", required=True)
    a.add_argument("--prior-az", type=float); a.add_argument("--prior-el", type=float)
    a.add_argument("--ortho", action="store_true"); a.add_argument("--out")
    args = ap.parse_args(argv)
    try:
        if args.cmd == "selfcheck":
            r = self_check()
            print(json.dumps(r, ensure_ascii=False))
            return 0 if r["ok"] else 1
        if args.cmd == "register":
            pts = np.load(args.points)
            pivot = [float(x) for x in args.pivot.split(",")]
            if len(pivot) != 3 or args.L <= 0:
                raise ValueError("pivot 须为 x,y,z；L 须为正")
            res = register(pts, mask_from_image(read_image(args.mask)), args.L, pivot, args.prior_az, args.prior_el, ortho=args.ortho)
            txt = json.dumps(res, ensure_ascii=False, indent=1)
            if args.out:
                with open(args.out, "w", encoding="utf-8") as f:
                    f.write(txt)
            print(txt)
            return 0
    except (ValueError, OSError) as e:
        print("INPUT_ERROR: %s" % e)
        return 2
    ap.print_help()
    return 2


if __name__ == "__main__":
    sys.exit(main())
