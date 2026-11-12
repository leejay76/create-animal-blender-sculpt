#!/usr/bin/env python3
"""offline_selftest.py —— 全链路离线自测（细则 09 §6.7）。

用合成资产加合成参考视图跑完整流程直到度量报告：契约 → 预配准与留出选择 → 体量建造 → 正式配准 →
一致性核验 → 相机冻结 → 并列指标三行对照 → 真值对比。合成参考视图中含一张角度标注错误的视图与一张状态不同的视图。
不访问网络，不依赖外部服务，不依赖 Blender；依赖建模与渲染工具的步骤被跳过并如实标注。
判据：配准还原到配置的配准还原容差内；异常视图被标为待裁定；真值距离随流程下降。
“真值对比”段只出现在合成案例中，真实资产没有真值。
用法：python offline_selftest.py --workdir DIR [--out report.json]
退出码：0 全部判据通过，1 存在未通过，2 输入错误。
"""
import argparse
import json
import os
import sys

import numpy as np

import camera_registration as cr
import checker_selfproof as sp
import contract
import ledger
import metrics_image as mi
import metrics_mesh as mm
from abs_common import P, atomic_write_json, now_iso, write_png

L, PIVOT = sp.L_SYN, sp.PIVOT


def _mask(points, cam):
    u, v, _ = cr.project(points, cam)
    return cr.rasterize_points(u, v, cam["width"], cam["height"])


def _surface_distance(a, b, n=3000, seed=0):
    """表面平均距离与 95 分位（双向），以特征尺寸 L 的比例表示。"""
    rng = np.random.default_rng(seed)
    a = a[rng.choice(len(a), min(n, len(a)), replace=False)]
    b = b[rng.choice(len(b), min(n, len(b)), replace=False)]
    d = np.concatenate([mi._nearest_dist(a.astype(np.float32), b.astype(np.float32)),
                        mi._nearest_dist(b.astype(np.float32), a.astype(np.float32))])
    return {"mean_L": float(d.mean() / L), "p95_L": float(np.percentile(d, 95) / L)}


def _coarse_volume(seed=0):
    """只由一张主视图的测量值构造的粗略体量：单个躯干胶囊（参数化构造，不由掩膜生成）。"""
    V, F = mm.make_capsule(0.18, 0.45, axis=1)
    return mm.sample_surface(V, F, 12000, seed)


def _wrap(a):
    return abs(((a + 180.0) % 360.0) - 180.0)


def run(workdir):
    os.makedirs(workdir, exist_ok=True)
    report = {"time": now_iso(), "steps": [], "skipped": [
        "建模工具内的体量建造（以参数化合成体代替）", "渲染工具适配像素检验（09 §1.2 自检 3，须在 Blender 内由 bl_render_review.adapter_check 完成）",
        "Cycles 渲染与视觉审查图版"], "criteria": {}}
    # 参考视图由高密度采样生成，模拟真实参考掩膜的连续边界；模型侧用配置的配准采样点数
    dense = 4 * P("metrology", "surface_samples")
    truth = sp.synth_points(seed=1, n=dense)
    posed = sp.synth_points(pose_lift=1.3, seed=2, n=dense)
    # 合成参考视图：标注角度（弱先验）与真实角度
    views = {
        "view_side": {"true": (88.0, 3.0), "label": (90.0, 0.0), "points": truth},
        "view_mislabeled": {"true": (58.0, 8.0), "label": (0.0, 0.0), "points": truth},   # 角度标注错误
        "view_high": {"true": (151.0, 38.0), "label": (150.0, 45.0), "points": truth},
        "view_state": {"true": (-84.0, 6.0), "label": (-90.0, 0.0), "points": posed},     # 状态不同（一条前肢抬起）
        "view_rear": {"true": (-128.0, 12.0), "label": (-135.0, 15.0), "points": truth},
    }
    spec_views = []
    for vid, v in views.items():
        cam = cr.make_camera(v["true"][0], v["true"][1], 1.05, 4.0, -3.0, PIVOT, L, 512, 384)
        v["mask"] = _mask(v["points"], cam)
        v["true_cam"] = cam
        write_png(os.path.join(workdir, vid + ".png"), (v["mask"] * 255).astype(np.uint8))
        spec_views.append({"id": vid, "file": vid + ".png", "role": "建造", "generated": True, "source": "合成"})
    led = os.path.join(workdir, "ledger.jsonl")
    cdir = os.path.join(workdir, "contract")
    for f in (led, os.path.join(workdir, "state.json")):
        if os.path.exists(f):
            raise ValueError("工作目录中已有台账或状态文件，换一个空目录（已存在的产物不覆盖）")
    # 步骤 1：预配准（只取方位）与留出选择——在看到任何建造结果之前完成
    coarse = _coarse_volume()
    pre = {vid: cr.register(coarse, v["mask"], L, PIVOT, v["label"][0], v["label"][1]) for vid, v in views.items()}
    az = {vid: r["camera"]["az"] for vid, r in pre.items()}
    need = P("metrology", "min_views_for_holdout")
    holdout = None
    if len(views) >= need:
        spread = {vid: min(_wrap(az[vid] - az[o]) for o in az if o != vid) for vid in az}
        holdout = max(sorted(spread), key=lambda k: spread[k])
    for sv in spec_views:
        if sv["id"] == holdout:
            sv["role"] = "留出"
            sv["holdout_rule"] = "预配准方位与其余视图最小方位差最大者；选择先于建造"
    spec = {"asset": "selftest_asset", "reference_views": spec_views,
            "free_choices": {"holdout_selection": {"value": holdout, "reason": "按 09 §3.2 的固定顺序选择"},
                             "scale": {"value": L, "reason": "合成体真值"}}}
    spec_path = os.path.join(workdir, "asset_spec.json")
    atomic_write_json(spec_path, spec)

    class A:  # 以与命令行相同的入口调用契约脚本
        pass
    a = A(); a.spec, a.out, a.ledger = spec_path, cdir, led
    if contract.cmd_init(a) != 0:
        raise ValueError("契约初始化失败")
    ledger.append(led, "contract", "contract_static", contract_version=1)
    ledger.append(led, "register", "preregister_azimuth_only", metrics={"az": az, "holdout": holdout})
    report["steps"].append({"step": "预配准与留出选择", "holdout": holdout, "pre_az": az})

    # 步骤 2：只用建造视图重建体量（此处以参数化合成体代表“按测量值建造”的结果），再正式配准全部视图
    ledger.append(led, "build", "volume_v0_coarse")
    d0 = _surface_distance(coarse, truth)
    model = sp.synth_points(seed=9)
    model_dense = sp.synth_points(seed=9, n=P("metrology", "surface_samples_refine"))
    ledger.append(led, "build", "volume_v1_measured")
    d1 = _surface_distance(model, truth)
    reg = {vid: cr.register(model, v["mask"], L, PIVOT, v["label"][0], v["label"][1], points_refine=model_dense) for vid, v in views.items()}
    tol = P("metrology", "reg_recover_tol")
    rec = {}
    for vid, r in reg.items():
        c, t = r["camera"], views[vid]["true_cam"]
        k = t["width"] / float(c["width"])
        rec[vid] = {"az_err": _wrap(c["az"] - t["az"]), "el_err": abs(c["el"] - t["el"]), "s_rel": abs(c["s"] / t["s"] - 1),
                    "du_err": abs(c["du"] * k - t["du"]), "dv_err": abs(c["dv"] * k - t["dv"]), "iou": r["silhouette_iou"]}
        rec[vid]["within_tol"] = bool(rec[vid]["az_err"] <= tol["az_deg"] and rec[vid]["el_err"] <= tol["el_deg"]
                                      and rec[vid]["s_rel"] <= tol["s_rel"] and rec[vid]["du_err"] <= tol["du_px"] and rec[vid]["dv_err"] <= tol["dv_px"])
    normal = [vid for vid in views if vid != "view_state"]
    report["steps"].append({"step": "正式配准", "recover": rec})
    report["criteria"]["registration_recovered"] = bool(all(rec[v]["within_tol"] for v in normal))
    report["criteria"]["mislabeled_view_recovered"] = bool(rec["view_mislabeled"]["within_tol"])

    # 步骤 3：剪影一致性核验（建造视图数不少于配置下限时才做），偏离中位数者标为待裁定
    build = [vid for vid in views if vid != holdout]
    ious = {vid: reg[vid]["silhouette_iou"] for vid in build}
    med = float(np.median(list(ious.values())))
    dev = {vid: med - x for vid, x in ious.items()}
    pending = []
    if len(build) >= P("metrology", "min_build_views_for_silhouette_consistency"):
        good = [dev[v] for v in build if v != "view_state"]
        bad = [dev["view_state"]] if "view_state" in dev else []
        thr = sp.calibrate_threshold(good, bad, higher_is_better=False) if bad else None
        report["steps"].append({"step": "剪影一致性", "iou": ious, "median": med, "calibrated_tol": thr})
        if thr is not None:
            pending = [v for v in build if dev[v] > thr]
    report["criteria"]["state_view_flagged_pending"] = bool(pending == ["view_state"]) if "view_state" in build else None
    for v in pending:
        ledger.append(led, "view_role_change", "pending_" + v, note="剪影一致性偏离中位数，标为待裁定，按“参考图错误 / 真实特征”判据裁定")

    # 步骤 4：相机冻结写入契约相机段并校验
    cams_path = os.path.join(workdir, "cameras.json")
    atomic_write_json(cams_path, {vid: {k: r[k] for k in ("camera", "score", "silhouette_iou", "disambiguation")} for vid, r in reg.items()})
    f = A(); f.contract, f.cameras, f.reason = cdir, cams_path, None
    if contract.cmd_freeze(f) != 0:
        raise ValueError("相机冻结失败")
    ledger.append(led, "freeze_camera", "freeze_all_views", contract_version=1)
    ok, problems = contract.verify(cdir)
    report["criteria"]["contract_verified"] = bool(ok)

    # 步骤 5：并列指标三行对照（a 建造视图逐一与最差值；b 留出视图冻结相机；c 留出视图诊断性重配准）
    row_a = {vid: ious[vid] for vid in build if vid not in pending}
    rows = {"a_build_views": row_a, "a_worst": min(row_a.values()) if row_a else None}
    if holdout:
        cam_h = reg[holdout]["camera"]
        m_ref = mi.resize_area(views[holdout]["mask"].astype(np.float32), cam_h["width"] / 512.0) > 0.5
        rows["b_holdout_frozen"] = mi.silhouette_iou(_mask(model_dense, cam_h), m_ref)
        diag = cr.register(model, views[holdout]["mask"], L, PIVOT, cam_h["az"], cam_h["el"], points_refine=model_dense)
        rows["c_holdout_reregistered_diagnostic_only"] = diag["silhouette_iou"]
        ledger.append(led, "holdout_eval", "gate_volume_holdout", metrics={"iou": rows["b_holdout_frozen"]})
    else:
        rows["note"] = "无留出视图，泛化未检验"
    report["steps"].append({"step": "三行对照", "rows": rows})
    report["truth_comparison"] = {"coarse_volume": d0, "measured_volume": d1}
    report["criteria"]["truth_distance_decreasing"] = bool(d1["mean_L"] < d0["mean_L"] and d1["p95_L"] < d0["p95_L"])
    report["criteria"]["ledger_chain_ok"] = not ledger.verify_chain(led)
    report["status"] = ledger.status(led, None, cdir)
    report["passed"] = all(v for v in report["criteria"].values() if v is not None)
    return report


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--workdir", required=True); ap.add_argument("--out")
    args = ap.parse_args(argv)
    try:
        rep = run(args.workdir)
    except (ValueError, OSError) as e:
        print("INPUT_ERROR: %s" % e)
        return 2
    print(json.dumps({"criteria": rep["criteria"], "truth_comparison": rep["truth_comparison"], "skipped": rep["skipped"],
                      "passed": rep["passed"]}, ensure_ascii=False, indent=1))
    if args.out:
        atomic_write_json(args.out, rep)
    return 0 if rep["passed"] else 1


if __name__ == "__main__":
    sys.exit(main())
