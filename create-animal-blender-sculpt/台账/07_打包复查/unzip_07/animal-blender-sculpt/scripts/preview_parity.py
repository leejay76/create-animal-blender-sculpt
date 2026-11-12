#!/usr/bin/env python3
"""preview_parity.py —— 预览器与 Blender 离线渲染的一致性（references/previewer.md §5；08 §6）。纯 Python，不依赖 Blender。

做法：两侧用同一个导出的 .glb、同一份对照参数（机位、一盏平行光、均匀环境光、曝光、线性色调映射）各出一张带透明通道的图，
按材质掩膜比较颜色。对照光照只含一盏平行光与均匀环境光，使两个渲染器可以逐项对应；它不是审查光照。
命令：
  python preview_parity.py spec --pivot x,y,z --L 体长 --out parity.json [--views front_left:-35:15,side:90:5] [--width 960 --height 720]
      生成对照参数。Blender 侧：bl_render_review.render_parity_set(glb, parity, out_dir)；预览器侧：build_preview.py --parity parity.json，
      在页面上点“导出对照图”，或由自动化工具调用页面的 window.__parityCapture(spec, view)。
  python preview_parity.py compare --blender b.png --viewer v.png --index idx.png [--out result.json]
      idx.png 为 Blender 侧同机位的材质序号图（bl_light.render_index_map）。输出检查器记录：
        PARITY.registration   两张图的剪影交并比（机位或模型不一致时其余各项为“不可判断”）
        PARITY.delta_e_mean   掩膜内逐像素 ΔE2000 的平均值
        PARITY.delta_e_unit   各材质的平均色 ΔE2000 的最大值
        PARITY.dark_pixels    预览器比 Blender 暗 10 L* 以上的像素占比
      门限取配置 color_pipeline 段。退出码：0 全部通过，1 有不通过，3 不可判断，2 输入错误。
  python preview_parity.py selfcheck
"""
import argparse
import json
import sys

import numpy as np

import color_tools as ct
import metrics_image as mi
from abs_common import FAIL, P, PASS, UNDECIDABLE, atomic_write_text, checker_result, read_png

sys.dont_write_bytecode = True

REG_IOU_MIN = 0.97          # 剪影交并比低于此值说明机位、模型或姿势不一致，颜色比较没有意义


def make_spec(pivot, L, views=None, width=960, height=720, fov_v_deg=None, sun=None, ambient=0.3, exposure=1.0):
    """对照参数。相机距离取使体长约占画面宽度 70% 的值；views：[{"id","az","el"}]，缺省左前与右后两个斜视。"""
    fov = float(fov_v_deg or P("metrology", "default_fov_v_deg"))
    fov_h = 2.0 * np.arctan(np.tan(np.radians(fov) / 2.0) * width / float(height))
    d = float(L) / 0.7 / (2.0 * np.tan(fov_h / 2.0))
    return {"pivot": [float(x) for x in pivot], "L": float(L), "distance": float(d), "fov_v_deg": fov, "width": int(width), "height": int(height),
            "sun": sun or {"az": -35.0, "el": 45.0, "strength": 2.2}, "ambient": float(ambient), "exposure": float(exposure),
            "views": views or [{"id": "parity_front_left", "az": -35.0, "el": 15.0}, {"id": "parity_back_right", "az": 145.0, "el": 15.0}]}


def _lin(img):
    a = np.asarray(img)
    full = 65535.0 if a.dtype == np.uint16 else 255.0
    a = a.astype(np.float64) / full
    alpha = a[..., 3] if a.shape[2] == 4 else np.ones(a.shape[:2])
    rgb = a[..., :3]
    # 浏览器导出的 PNG 是非预乘的；Blender 透明胶片存盘也是非预乘。只在 alpha 足够大的像素上比较
    return ct.srgb_to_linear(rgb), alpha


def compare(blender_img, viewer_img, index_map, cfg=None):
    """比较两张同机位的图。index_map：(H, W) 整数材质序号，背景为负。返回检查器记录列表。"""
    B, ab = _lin(blender_img); V, av = _lin(viewer_img)
    if B.shape != V.shape:
        raise ValueError("INPUT_ERROR: 两张图尺寸不同 %s 与 %s" % (B.shape[:2], V.shape[:2]))
    idx = np.asarray(index_map)
    if idx.shape != B.shape[:2]:
        raise ValueError("INPUT_ERROR: 序号图尺寸与渲染图不同")
    mb, mv = ab > 0.5, av > 0.5
    union = (mb | mv).sum()
    iou = float((mb & mv).sum() / union) if union else 0.0
    recs = [checker_result("PARITY.registration", PASS if iou >= REG_IOU_MIN else FAIL, iou, ">= %s（剪影交并比）" % REG_IOU_MIN,
                           fail_code=None if iou >= REG_IOU_MIN else "BELOW_THRESHOLD", note="不通过时核对两侧是否同一个 .glb、同一份对照参数、静止姿势")]
    if iou < REG_IOU_MIN:
        for cid in ("PARITY.delta_e_mean", "PARITY.delta_e_unit", "PARITY.dark_pixels"):
            recs.append(checker_result(cid, UNDECIDABLE, note="机位未对齐，颜色比较无意义"))
        return recs
    inner = mi.erode(mb & mv & (idx >= 0), 2)                      # 去掉边缘两像素，避免抗锯齿与亚像素错位
    if inner.sum() < 100:
        raise ValueError("INPUT_ERROR: 可比较的像素过少")
    Bs = np.dstack([mi.gaussian_blur(B[..., c], 1.0) for c in range(3)]); Vs = np.dstack([mi.gaussian_blur(V[..., c], 1.0) for c in range(3)])
    lb, lv = ct.linear_to_lab(np.clip(Bs[inner], 0, None)), ct.linear_to_lab(np.clip(Vs[inner], 0, None))
    de = ct.delta_e2000(lb, lv)
    mean = float(np.mean(de))
    units = {}
    for u in np.unique(idx[inner]):
        m = inner & (idx == u)
        if m.sum() >= 50:
            units[int(u)] = float(ct.delta_e2000(ct.linear_to_lab(B[m].mean(axis=0)), ct.linear_to_lab(V[m].mean(axis=0))))
    dark = float(np.mean(lv[:, 0] < lb[:, 0] - 10.0))
    lim_m, lim_u, lim_d = P("color_pipeline", "preview_offline_deltaE_mean_max"), P("color_pipeline", "preview_offline_deltaE_unit_max"), P("color_pipeline", "preview_dark_pixel_frac_max")
    worst = max(units.values()) if units else None
    recs.append(checker_result("PARITY.delta_e_mean", PASS if mean <= lim_m else FAIL, mean, "<= %s" % lim_m, fail_code=None if mean <= lim_m else "BELOW_THRESHOLD"))
    recs.append(checker_result("PARITY.delta_e_unit", PASS if worst is not None and worst <= lim_u else FAIL, units, "各材质 <= %s" % lim_u,
                               fail_code=None if worst is not None and worst <= lim_u else "BELOW_THRESHOLD"))
    recs.append(checker_result("PARITY.dark_pixels", PASS if dark <= lim_d else FAIL, dark, "<= %s" % lim_d, fail_code=None if dark <= lim_d else "BELOW_THRESHOLD",
                               note="不达标时按 08 §6 排查环境、遮蔽与色调映射，不通过修改底色来凑一致"))
    return recs


def load_index(path):
    """读材质序号图（bl_light.render_index_map 的输出：序号以灰度编码，背景透明）。"""
    import bl_light
    return bl_light.load_index_map(path)


def selfcheck():
    res = {}
    H, W = 120, 160
    yy, xx = np.mgrid[0:H, 0:W]
    m = (xx - 80) ** 2 + (yy - 60) ** 2 < 45 ** 2
    idx = np.where(m, np.where(xx < 80, 0, 1), -1)
    def img(c0, c1, mask=m):
        lin = np.zeros((H, W, 3)); lin[mask & (xx < 80)] = c0; lin[mask & (xx >= 80)] = c1
        return np.dstack([np.round(ct.linear_to_srgb(lin) * 255), mask * 255]).astype(np.uint8)
    a = img([0.30, 0.20, 0.10], [0.60, 0.60, 0.55])
    st = lambda recs: {r["checker_id"]: r["status"] for r in recs}
    res["identical_passes"] = bool(all(v == PASS for v in st(compare(a, a, idx)).values()))
    b = img([0.31, 0.205, 0.10], [0.60, 0.61, 0.55])
    res["small_difference_passes"] = bool(all(v == PASS for v in st(compare(a, b, idx)).values()))
    c = img([0.12, 0.08, 0.04], [0.60, 0.60, 0.55])
    s = st(compare(a, c, idx))
    res["dark_unit_fails"] = bool(s["PARITY.registration"] == PASS and s["PARITY.delta_e_unit"] == FAIL and s["PARITY.dark_pixels"] == FAIL)
    d = img([0.30, 0.20, 0.10], [0.60, 0.60, 0.55], mask=(xx - 105) ** 2 + (yy - 60) ** 2 < 45 ** 2)
    s = st(compare(a, d, idx))
    res["misregistration_undecidable"] = bool(s["PARITY.registration"] == FAIL and s["PARITY.delta_e_mean"] == UNDECIDABLE)
    sp = make_spec([0, 0, 0.5], 1.6)
    res["spec"] = bool(len(sp["views"]) == 2 and sp["distance"] > 1.6 and sp["width"] == 960)
    try:
        compare(a, a[:60], idx); res["bad_inputs_rejected"] = False
    except ValueError:
        res["bad_inputs_rejected"] = True
    return res


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    if argv[:1] == ["selfcheck"]:
        r = selfcheck()
        print(json.dumps(r, ensure_ascii=False, indent=1))
        return 0 if all(r.values()) else 1
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd")
    a = sub.add_parser("spec"); a.add_argument("--pivot", required=True); a.add_argument("--L", type=float, required=True); a.add_argument("--out", required=True)
    a.add_argument("--views"); a.add_argument("--width", type=int, default=960); a.add_argument("--height", type=int, default=720)
    a = sub.add_parser("compare"); a.add_argument("--blender", required=True); a.add_argument("--viewer", required=True); a.add_argument("--index", required=True); a.add_argument("--out")
    args = ap.parse_args(argv)
    try:
        if args.cmd == "spec":
            views = None
            if args.views:
                views = [{"id": "parity_" + v.split(":")[0], "az": float(v.split(":")[1]), "el": float(v.split(":")[2])} for v in args.views.split(",")]
            sp = make_spec([float(x) for x in args.pivot.split(",")], args.L, views, args.width, args.height)
            atomic_write_text(args.out, json.dumps(sp, ensure_ascii=False, indent=1))
            print(json.dumps({"out": args.out, "views": [v["id"] for v in sp["views"]]}, ensure_ascii=False))
            return 0
        if args.cmd == "compare":
            recs = compare(read_png(args.blender), read_png(args.viewer), load_index(args.index))
            text = json.dumps({"records": recs}, ensure_ascii=False, indent=1)
            if args.out:
                atomic_write_text(args.out, text)
            print(text)
            s = [r["status"] for r in recs]
            return 1 if FAIL in s else (3 if UNDECIDABLE in s else 0)
    except (ValueError, OSError, KeyError, IndexError) as e:
        print("INPUT_ERROR: %s" % e)
        return 2
    ap.print_help()
    return 2


if __name__ == "__main__":
    sys.exit(main())
