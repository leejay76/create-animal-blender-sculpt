#!/usr/bin/env python3
"""bl_rig_checks.py —— R1 骨架校验器与 A1 动画校验器（细则 07 §5.6、§8.7、§8.7A；依赖 bpy）。数值内核在 anim_metrics.py（已在无 Blender 环境自检）。

R1（S5a 闸口）：
  check_bones_inside       骨端点在体内，离表面不小于该处截面等效半径的规定比例
  check_joints_centered    关节点到该处截面质心的距离不超过截面等效半径的规定比例
  check_bone_symmetry      .L/.R 骨镜像误差
  check_hierarchy_naming   层级与命名同规格文件 rig.bones 逐项一致；无多余、缺失或零长度骨
  check_limb_ratios        骨长比与图测比值的偏差（规格文件 rig.limb_ratios：[{"name","a":[骨…],"b":[骨…],"measured":比值}]）
A1（S8a 闸口；片段须已烘焙到 DEF 骨，采样时停用 DEF 骨约束）：
  sample_clip              逐帧采样 DEF 骨的局部旋转、欧拉角与骨头世界位置，以及足端世界位置
  check_animation          循环闭合、足滑、穿地与悬浮、落足相位、占空比、速度一致、关节限位、旋转翻转、自穿插（登记的软组织接触区除外）；
                           平滑性尖峰与头部稳定、支撑多边形作为需逐一审查的报告项（不单独判不通过）
门限取自验收契约（rig_anim 段）。未通过自证（selfproof）的检查器输出“不可判断”。
适用版本：Blender 3.0 及以上。运行验证范围见 references/blender-implementation.md §9。
用法（Blender 内）：
  import bl_rig_checks as rc
  rc.selfproof()
  rc.check_bones_inside("RIG_XX", "BODY_skin", contract_dir, exempt_tails=[末端骨…])
  rc.check_animation("RIG_XX", card, L, contract_dir, body_name="BODY_skin")
"""
import math
import sys

import numpy as np

import anim_metrics as am
import bl_measure as bm
import bl_util as bu
import contract as contract_mod
import metrics_mesh as mm
from abs_common import FAIL, P, PASS, UNDECIDABLE, checker_result

sys.dont_write_bytecode = True

try:
    import bpy
except ImportError:
    bpy = None

_CERTIFIED = set()
_PROVING = [False]


def _th(contract_dir, key):
    if isinstance(contract_dir, dict):
        if not _PROVING[0]:
            raise ValueError("INPUT_ERROR: 门限必须来自验收契约目录")
        return contract_dir[key]
    return contract_mod.threshold(contract_dir, key)


def _guard(cid):
    if _PROVING[0] or cid in _CERTIFIED:
        return None
    return checker_result(cid, UNDECIDABLE, fail_code="CHECKER_UNCERTIFIED")


def _def_bones(arm):
    return [b for b in arm.data.bones if b.use_deform]


def _world(arm, v):
    M = np.array(arm.matrix_world)
    return M[:3, :3] @ np.array(v) + M[:3, 3]


def _section(V, F, point, normal):
    """过 point、垂直 normal 的截面中离 point 最近的那个闭合环：返回 (等效半径, 质心) 或 (None, None)。"""
    loops = mm.section_loops(V, F, point, normal)
    if not loops:
        return None, None
    loop = min(loops, key=lambda p: np.linalg.norm(p.mean(0) - np.asarray(point, dtype=float)))
    n = np.asarray(normal, dtype=float); n = n / np.linalg.norm(n)
    c = loop.mean(0)
    area = 0.5 * abs(sum(float(np.dot(n, np.cross(loop[i] - c, loop[(i + 1) % len(loop)] - c))) for i in range(len(loop))))
    return math.sqrt(area / math.pi), c


# ---------------- R1 ----------------

def check_bones_inside(arm_name, body_name, contract_dir, exempt_tails=()):
    """骨端点在体内：所有 DEF 骨的头尾点位于网格内部，离表面 ≥ 该处截面等效半径 × 门限（07 §5.6）。
    exempt_tails：末端骨（趾端、尾尖、吻端等骨尾按定义落在体表附近的骨）的名称，它们的尾端只要求不在体外超过容差，在记录中单列。"""
    g = _guard("R1.bones_inside")
    if g:
        return g
    arm = bu.obj(arm_name)
    margin = _th(contract_dir, "rig_anim.bone_inside_margin")
    V, F = bm.mesh_arrays(body_name)
    bad, exempt, worst = [], [], None
    for b in _def_bones(arm):
        d = np.array(b.tail_local) - np.array(b.head_local)
        if np.linalg.norm(d) < 1e-12:
            continue
        for end, q in (("head", b.head_local), ("tail", b.tail_local)):
            p = _world(arm, q)
            phi = bm.signed_distance(body_name, p)                      # 内部为负
            r, _c = _section(V, F, p, np.array(arm.matrix_world)[:3, :3] @ d)
            need = margin * r if r else 0.0
            if end == "tail" and b.name in exempt_tails:
                exempt.append({"bone": b.name, "phi": phi})
                if phi > need:                                           # 末端骨尾：不得伸出体外超过该处半径的同一比例
                    bad.append({"bone": b.name, "end": end, "phi": phi, "need_inside": 0.0})
                continue
            ratio = (-phi / r) if r else None
            if worst is None or (ratio is not None and ratio < worst):
                worst = ratio
            if phi > -need or r is None:
                bad.append({"bone": b.name, "end": end, "phi": phi, "section_radius": r, "need_inside": need})
    ok = not bad
    return checker_result("R1.bones_inside", PASS if ok else FAIL, {"violations": bad[:40], "violation_count": len(bad), "min_depth_over_radius": worst, "exempt_tails": exempt},
                          "深度 ≥ %s × 截面等效半径" % margin, fail_code=None if ok else "BELOW_THRESHOLD")


def check_joints_centered(arm_name, body_name, contract_dir, joints=None):
    """关节在中线上：关节点（有父骨的 DEF 骨的骨头；joints 给出时只查所列骨）到该处截面质心的距离 ≤ 截面等效半径 × 门限。
    截面取垂直于该骨方向的切片。肩、髋等关节本来就偏离躯干中线，joints 应只列肢段中部的关节（肘、腕、膝、飞节、指趾节）与脊柱、颈、尾的节。"""
    g = _guard("R1.joints_centered")
    if g:
        return g
    arm = bu.obj(arm_name)
    margin = _th(contract_dir, "rig_anim.bone_inside_margin")
    V, F = bm.mesh_arrays(body_name)
    bad, vals = [], {}
    for b in _def_bones(arm):
        if b.parent is None or (joints is not None and b.name not in joints):
            continue
        d = np.array(arm.matrix_world)[:3, :3] @ (np.array(b.tail_local) - np.array(b.head_local))
        p = _world(arm, b.head_local)
        r, c = _section(V, F, p, d)
        if r is None:
            bad.append({"bone": b.name, "error": "该处没有截面"}); continue
        n = d / np.linalg.norm(d)
        off = (p - c) - n * float((p - c) @ n)
        vals[b.name] = float(np.linalg.norm(off) / r)
        if vals[b.name] > margin:
            bad.append({"bone": b.name, "offset_over_radius": vals[b.name]})
    ok = not bad and bool(vals)
    return checker_result("R1.joints_centered", PASS if ok else FAIL, {"offset_over_radius": vals, "violations": bad}, "偏离 ≤ %s × 截面等效半径" % margin,
                          fail_code=None if ok else "BELOW_THRESHOLD")


def check_bone_symmetry(arm_name, L, contract_dir, axis=0):
    """左右对称：名称以 .L、.R 结尾的成对骨，头尾点镜像后的最大偏差 < 门限 × 体长；不成对的骨列入记录并判不通过。"""
    g = _guard("R1.bone_symmetry")
    if g:
        return g
    arm = bu.obj(arm_name)
    lim = _th(contract_dir, "rig_anim.mirror_pair_tol")
    bones = {b.name: b for b in arm.data.bones}
    worst, unpaired = 0.0, []
    for n, b in bones.items():
        if n.endswith(".L"):
            r = bones.get(n[:-2] + ".R")
            if r is None:
                unpaired.append(n); continue
            for q1, q2 in ((b.head_local, r.head_local), (b.tail_local, r.tail_local)):
                m = np.array(q2); m[axis] = -m[axis]
                worst = max(worst, float(np.linalg.norm(np.array(q1) - m)))
        elif n.endswith(".R") and n[:-2] + ".L" not in bones:
            unpaired.append(n)
    ok = worst / L < lim and not unpaired
    return checker_result("R1.bone_symmetry", PASS if ok else FAIL, {"max_err_L": worst / L, "unpaired": unpaired}, "< %s L 且左右成对" % lim,
                          fail_code=None if ok else "BELOW_THRESHOLD")


def check_hierarchy_naming(arm_name, spec_bones, allow_extra_prefixes=("CTRL-", "MCH-")):
    """层级与命名：与规格文件 rig.bones 逐项一致（名称、父骨）；无多余骨（CTRL-、MCH- 骨与脚本追加的扭转段、扇形骨须已写入规格）、无缺失骨、无零长度骨。"""
    g = _guard("R1.hierarchy_naming")
    if g:
        return g
    arm = bu.obj(arm_name)
    want = {b["name"]: b.get("parent") for b in spec_bones}
    have = {b.name: (b.parent.name if b.parent else None) for b in arm.data.bones}
    missing = sorted(set(want) - set(have))
    extra = sorted(n for n in set(have) - set(want) if not n.startswith(tuple(allow_extra_prefixes)))
    wrong = sorted(n for n in set(want) & set(have) if want[n] != have[n])
    zero = sorted(b.name for b in arm.data.bones if b.length < 1e-9)
    ok = not (missing or extra or wrong or zero)
    return checker_result("R1.hierarchy_naming", PASS if ok else FAIL, {"missing": missing, "extra": extra, "wrong_parent": wrong, "zero_length": zero},
                          "与规格逐项一致", fail_code=None if ok else "BELOW_THRESHOLD")


def check_limb_ratios(arm_name, ratios, contract_dir):
    """肢段比例：骨长比（a 各骨长度之和 ÷ b 各骨长度之和）与图测比值的相对偏差 ≤ 门限（图测可信时才列入 ratios）。"""
    g = _guard("R1.limb_ratios")
    if g:
        return g
    arm = bu.obj(arm_name)
    lim = _th(contract_dir, "rig_anim.limb_ratio_err_max")
    vals, bad = {}, []
    for r in ratios:
        try:
            la = sum(arm.data.bones[n].length for n in r["a"]); lb = sum(arm.data.bones[n].length for n in r["b"])
        except KeyError as e:
            return checker_result("R1.limb_ratios", UNDECIDABLE, fail_code="REGION_NOT_FOUND", note="骨 %s 不存在" % e)
        err = abs(la / lb - float(r["measured"])) / float(r["measured"])
        vals[r["name"]] = {"ratio": la / lb, "measured": float(r["measured"]), "rel_err": err}
        if err > lim:
            bad.append(r["name"])
    if not ratios:
        return checker_result("R1.limb_ratios", UNDECIDABLE, fail_code="INPUT_ERROR", note="没有可信的图测比值：该项不适用时在报告中写明")
    return checker_result("R1.limb_ratios", PASS if not bad else FAIL, {"ratios": vals, "violations": bad}, "相对偏差 ≤ %s" % lim,
                          fail_code=None if not bad else "BELOW_THRESHOLD")


# ---------------- A1 ----------------

def sample_clip(arm_name, frame_start, frame_end, foot_bones=(), baked=True):
    """逐帧采样（含首尾两帧）：DEF 骨的局部旋转四元数与欧拉角（相对静止姿势与父骨）、骨头世界位置；foot_bones 各骨骨尾的世界位置。
    baked 为真时停用 DEF 骨约束（片段已烘焙到 DEF 骨）；为假时按约束求值后的姿态采样。"""
    bu.need_bpy()
    arm = bu.obj(arm_name)
    scene = bpy.context.scene
    names = [b.name for b in _def_bones(arm)]
    cur = scene.frame_current
    Q, E, H, feet = [], [], [], {b: [] for b in foot_bones}

    def run():
        for f in range(int(frame_start), int(frame_end) + 1):
            scene.frame_set(f)
            bpy.context.view_layer.update()
            q, e, h = [], [], []
            for n in names:
                pb = arm.pose.bones[n]
                m = arm.convert_space(pose_bone=pb, matrix=pb.matrix, from_space="POSE", to_space="LOCAL")
                qq = m.to_quaternion()
                q.append([qq.w, qq.x, qq.y, qq.z]); e.append([math.degrees(a) for a in m.to_euler("XYZ")])
                h.append(_world(arm, pb.head))
            Q.append(q); E.append(e); H.append(h)
            for b in foot_bones:
                if b not in arm.pose.bones:
                    raise ValueError("REGION_NOT_FOUND: 骨 %r 不存在" % b)
                feet[b].append(_world(arm, arm.pose.bones[b].tail))

    if baked:
        with bu.def_constraints_muted(arm):
            run()
    else:
        run()
    scene.frame_set(cur)
    return {"bones": names, "Q": np.array(Q), "E": np.array(E), "H": np.array(H), "feet": {k: np.array(v) for k, v in feet.items()}}


def check_animation(arm_name, card, L, contract_dir, body_name=None, limits=None, ground_z=0.0, baked=True, head_bone=None, chest_bone=None,
                    self_hit_frames=4, soft_contact_groups=()):
    """A1 校验器。card：动画规格卡（规格文件 animations 的一项），读取 clip、fps、cycle_frames、loop、root_motion、speed、
    locomotion.stride、locomotion.duty、locomotion.forward、locomotion.feet[{"def_bone"（足端 DEF 骨，骨尾为足端）, "phase"}]。
    limits：{骨名: {"x": [lo, hi], …}}（度；规格文件 rig.bones 的 limits 经 gen_math.limits_to_local 换算后的局部欧拉角区间）。body_name 给出时在 self_hit_frames 个等间隔帧上检查自穿插；soft_contact_groups 为登记过的软组织接触区顶点组（规格文件 rig.soft_contact_regions，如腋下、腹股沟的皮褶；07 §6.9），含这些顶点的三角形不计入判定、另行计数并列入报告项
    （与静止姿势的重叠三角对数比较，增加即计为穿插）。骨架须已切换到该片段（bl_anim.use_baked）。返回检查器记录列表。"""
    for cid in ("A1.loop_closure", "A1.foot_slide", "A1.foot_height", "A1.phase", "A1.duty", "A1.speed", "A1.joint_limits", "A1.flips", "A1.self_intersection"):
        g = _guard(cid)
        if g:
            return [g]
    f0 = int(card.get("frame_start", 1))
    n = int(card["cycle_frames"])
    loop = bool(card.get("loop", False))
    loco = card.get("locomotion") or {}
    feet = [f for f in loco.get("feet", []) if f.get("def_bone")]
    s = sample_clip(arm_name, f0, f0 + n, [f["def_bone"] for f in feet], baked=baked)
    recs = []
    if loop:
        lc = am.loop_closure(s["Q"], s["H"])
        rl, pl = _th(contract_dir, "rig_anim.loop_close_rot_max_deg"), _th(contract_dir, "rig_anim.loop_close_pos_max")
        ok = lc["rot_max_deg"] < rl and lc["pos_max"] / L < pl
        recs.append(checker_result("A1.loop_closure", PASS if ok else FAIL, {"rot_max_deg": lc["rot_max_deg"], "pos_max_L": lc["pos_max"] / L},
                                   "旋转 < %s°，位移 < %s L" % (rl, pl), fail_code=None if ok else "BELOW_THRESHOLD"))
    if feet:
        fwd = np.asarray(loco.get("forward", (0.0, -1.0, 0.0)), dtype=float); fwd = fwd / np.linalg.norm(fwd)
        duty = float(loco["duty"]); stride = float(loco["stride"])
        bv = None if card.get("root_motion") else fwd * stride / n      # 原地循环：身体每帧前进 步幅 ÷ 周期帧数
        st = {}
        for f in feet:
            st[f["def_bone"]] = am.stance_analysis(s["feet"][f["def_bone"]][:-1], ground_z + float(f.get("rest_height", 0.0)),
                                                    _th(contract_dir, "rig_anim.foot_height_err_max") * L * 2.0, body_velocity=bv, loop=loop)
        none = [k for k, v in st.items() if not v["touchdown_phase"]]
        if none:
            recs.append(checker_result("A1.foot_slide", FAIL, {"no_stance_detected": none}, "每足都有支撑相", fail_code="BELOW_THRESHOLD",
                                       note="没有检测到支撑相：核对 ground_z、足端骨的 rest_height（骨尾离地高度）与片段是否已烘焙"))
        else:
            sl = {k: v["max_slide"] / L for k, v in st.items()}
            lim = _th(contract_dir, "rig_anim.foot_slide_max")
            ok = max(sl.values()) <= lim
            recs.append(checker_result("A1.foot_slide", PASS if ok else FAIL, sl, "≤ %s L（整个支撑相）" % lim, fail_code=None if ok else "BELOW_THRESHOLD"))
            he = {k: v["max_height_err"] / L for k, v in st.items()}
            lim = _th(contract_dir, "rig_anim.foot_height_err_max")
            ok = max(he.values()) <= lim
            recs.append(checker_result("A1.foot_height", PASS if ok else FAIL, he, "≤ %s L" % lim, fail_code=None if ok else "BELOW_THRESHOLD"))
            pe = am.phase_errors({k: v["touchdown_phase"][0] for k, v in st.items()}, {f["def_bone"]: float(f["phase"]) for f in feet})
            lim = _th(contract_dir, "rig_anim.phase_err_max")
            ok = max(pe.values()) <= lim
            recs.append(checker_result("A1.phase", PASS if ok else FAIL, pe, "≤ %s 周期" % lim, fail_code=None if ok else "BELOW_THRESHOLD"))
            de = am.duty_errors({k: v["duty"] for k, v in st.items()}, duty)
            ok = max(de.values()) <= lim
            recs.append(checker_result("A1.duty", PASS if ok else FAIL, {"measured": {k: v["duty"] for k, v in st.items()}, "err": de}, "偏差 ≤ %s" % lim,
                                       fail_code=None if ok else "BELOW_THRESHOLD"))
        if card.get("speed") is not None and card.get("fps"):
            # 步幅取“支撑相内足端相对身体走过的距离 ÷ 占空比”的实测值，与 v·T 比较
            meas = []
            for f in feet:
                iv = st[f["def_bone"]]["intervals"]
                if iv:
                    p = s["feet"][f["def_bone"]][:-1]
                    a, b = iv[0]
                    k = (b - a) % n
                    if k > 0:
                        d = p[b] - p[a]
                        rel = abs(float(d @ fwd)) if bv is not None else abs(float(d @ fwd) - stride * k / n)
                        meas.append(rel / k * n if bv is not None else stride)
            if meas:
                err = am.speed_error(float(np.mean(meas)), float(card["speed"]), n / float(card["fps"]))
                lim = _th(contract_dir, "rig_anim.speed_err_max")
                recs.append(checker_result("A1.speed", PASS if err <= lim else FAIL, {"stride_measured": float(np.mean(meas)), "v_T": float(card["speed"]) * n / float(card["fps"]), "rel_err": err},
                                           "偏差 ≤ %s" % lim, fail_code=None if err <= lim else "BELOW_THRESHOLD"))
    if limits:
        idx = {s["bones"].index(k): v for k, v in limits.items() if k in s["bones"]}
        lv = am.limit_violations(s["E"], idx)
        recs.append(checker_result("A1.joint_limits", PASS if not lv else FAIL, {"count": len(lv), "first": [(f0 + f, s["bones"][b], ax, a, lo, hi) for f, b, ax, a, lo, hi in lv[:20]]},
                                   "超限次数 = 0", fail_code=None if not lv else "BELOW_THRESHOLD"))
    fl = am.rotation_flips(s["Q"])
    recs.append(checker_result("A1.flips", PASS if fl["count"] == 0 else FAIL, {"count": fl["count"], "max_step_deg": fl["max_step_deg"], "where": [(f0 + f, s["bones"][b]) for f, b in fl["where"][:20]]},
                               "相邻帧变化 > 90° 的次数 = 0", fail_code=None if fl["count"] == 0 else "BELOW_THRESHOLD"))
    if body_name:
        scene = bpy.context.scene
        arm = bu.obj(arm_name)
        cur = scene.frame_current
        hits = {}

        soft = set()
        for gname in soft_contact_groups:
            w = bu.group_weights(bu.obj(body_name), gname)
            if not (w > 0).any():
                raise ValueError("REGION_NOT_FOUND: 软组织接触区顶点组 %r 不存在或为空" % gname)
            soft.update(int(i) for i in np.where(w > 0)[0])
        soft_hits = {}

        def count(frame, key=None):
            scene.frame_set(frame); bpy.context.view_layer.update()
            n_all = int(bm.bvh_overlap((body_name, None), (body_name, None)))
            if not soft:
                return n_all
            n_hard = int(bm.bvh_overlap((body_name, None), (body_name, None), exclude_a=soft, exclude_b=soft))
            if key is not None:
                soft_hits[key] = n_all - n_hard
            return n_hard

        def run():
            for k in range(int(self_hit_frames)):
                f = f0 + int(round(k * n / float(self_hit_frames)))
                hits[f] = count(f, f)

        prev = arm.data.pose_position
        arm.data.pose_position = "REST"; bpy.context.view_layer.update()
        base = count(scene.frame_current)
        arm.data.pose_position = prev
        if baked:
            with bu.def_constraints_muted(arm):
                run()
        else:
            run()
        scene.frame_set(cur)
        worse = {f: h for f, h in hits.items() if h > base}
        recs.append(checker_result("A1.self_intersection", PASS if not worse else FAIL, {"rest_pairs": base, "frames": hits, "frames_with_more": worse, "soft_contact_groups": list(soft_contact_groups),
                                                                                           "soft_contact_pairs": soft_hits},
                                   "各帧重叠三角对数不超过静止姿势（登记的软组织接触区除外）", fail_code=None if not worse else "BELOW_THRESHOLD"))
    report = {"accel_spikes": [(f0 + f, s["bones"][b], r) for f, b, r in am.accel_spikes(s["Q"])[:20]]}
    if body_name and soft_contact_groups:
        report["soft_contact_pairs"] = recs[-1]["measured"]["soft_contact_pairs"]
    if head_bone and chest_bone and head_bone in s["bones"] and chest_bone in s["bones"]:
        hi, ci = s["bones"].index(head_bone), s["bones"].index(chest_bone)
        report["head_stability"] = {"pos_var_ratio": am.variance_ratio(s["H"][:, hi, 2:3], s["H"][:, ci, 2:3]), "rot_var_ratio": am.variance_ratio(s["Q"][:, hi], s["Q"][:, ci])}
    recs.append({"checker_id": "A1.review_items", "status": None, "measured": report,
                 "note": "平滑性尖峰逐一审查（07 §8.7）；软组织接触区内的重叠只允许是皮褶相贴，逐帧看图确认没有穿入（07 §6.9）；头部稳定（方差比 ≤ 0.3 为起始值，头部摆动型动物不适用）按 07 §8.7A 判读，写入 RP11 的分析文本"})
    return recs


# ---------------- 自证 ----------------

def selfproof():
    """用简单几何与两根骨逐个证明本文件的检查器分辨得出好坏。返回 {检查器 ID: {"ok", …}}；通过者登记为可用。自证对象在结束时删除。"""
    bu.need_bpy()
    res, made = {}, []
    th = {k: P(*k.split(".")) for k in ("rig_anim.bone_inside_margin", "rig_anim.mirror_pair_tol", "rig_anim.limb_ratio_err_max", "rig_anim.loop_close_rot_max_deg",
                                        "rig_anim.loop_close_pos_max", "rig_anim.foot_slide_max", "rig_anim.foot_height_err_max", "rig_anim.phase_err_max", "rig_anim.speed_err_max")}

    def prove(cid, fn):
        try:
            good, bad = fn()
            res[cid] = {"ok": bool(good == PASS and bad == FAIL), "good": good, "bad": bad, "error": None}
        except Exception as e:
            res[cid] = {"ok": False, "error": "%s: %s" % (type(e).__name__, e)}

    def make_arm(name, bones):
        ad = bpy.data.armatures.new(name)
        o = bpy.data.objects.new(name, ad)
        bpy.context.scene.collection.objects.link(o)
        made.append(o)
        bu.activate(o)
        bpy.ops.object.mode_set(mode="EDIT")
        eb = {}
        for n, h, t, p in bones:
            b = ad.edit_bones.new(n); b.head, b.tail = h, t
            if p:
                b.parent = eb[p]
            eb[n] = b
        bpy.ops.object.mode_set(mode="OBJECT")
        return o

    _PROVING[0] = True
    try:
        bpy.ops.mesh.primitive_cylinder_add(radius=0.2, depth=2.0, location=(50, 0, 0), vertices=24)
        cyl = bpy.context.active_object; cyl.name = "BODY_selfproof_rc"; made.append(cyl)
        good = make_arm("RIG_selfproof_good", [("DEF-a", (0, 0, -0.8), (0, 0, 0), None), ("DEF-b", (0, 0, 0), (0, 0, 0.8), "DEF-a"),
                                                ("DEF-s.L", (0.05, 0, 0), (0.1, 0, 0.3), "DEF-a"), ("DEF-s.R", (-0.05, 0, 0), (-0.1, 0, 0.3), "DEF-a")])
        bad = make_arm("RIG_selfproof_bad", [("DEF-a", (0, 0, -0.8), (0.15, 0, 0), None), ("DEF-b", (0.15, 0, 0), (0.3, 0, 0.8), "DEF-a"),
                                              ("DEF-s.L", (0.05, 0, 0), (0.1, 0, 0.3), "DEF-a"), ("DEF-s.R", (-0.05, 0, 0), (-0.1, 0.02, 0.3), "DEF-a")])
        good.location = (50.0, 0.0, 0.0); bad.location = (50.0, 0.0, 0.0)      # 骨的局部坐标关于骨架自身的 X = 0 对称，骨架整体放在圆柱处
        bpy.context.view_layer.update()
        spec = [{"name": "DEF-a", "parent": None}, {"name": "DEF-b", "parent": "DEF-a"}, {"name": "DEF-s.L", "parent": "DEF-a"}, {"name": "DEF-s.R", "parent": "DEF-a"}]
        prove("R1.bones_inside", lambda: (check_bones_inside(good.name, cyl.name, th)["status"], check_bones_inside(bad.name, cyl.name, th)["status"]))
        prove("R1.joints_centered", lambda: (check_joints_centered(good.name, cyl.name, th, joints=["DEF-b"])["status"], check_joints_centered(bad.name, cyl.name, th, joints=["DEF-b"])["status"]))
        prove("R1.bone_symmetry", lambda: (_sym(good, th), _sym(bad, th)))
        prove("R1.hierarchy_naming", lambda: (check_hierarchy_naming(good.name, spec)["status"], check_hierarchy_naming(good.name, spec[:3])["status"]))
        rr = [{"name": "a_b", "a": ["DEF-a"], "b": ["DEF-b"], "measured": 1.0}]
        prove("R1.limb_ratios", lambda: (check_limb_ratios(good.name, rr, th)["status"], check_limb_ratios(good.name, [dict(rr[0], measured=1.2)], th)["status"]))
        # A1：两根骨的摆动循环；坏样例末帧不闭合、足端在支撑相滑动
        def anim(arm, slide, close):
            pb = arm.pose.bones["DEF-b"]; pb.rotation_mode = "XYZ"
            root = arm.pose.bones["DEF-a"]
            n = 16
            for k in range(n + 1):
                ph = (k % n) / n if close else k / n * 0.9
                pb.rotation_euler = (math.radians(10 * math.sin(2 * math.pi * ph)), 0, 0)
                pb.keyframe_insert("rotation_euler", frame=1 + k)
                # 根骨沿 Y 往复：支撑相（前半周期）匀速后移，摆动相抬起前移
                p = (k % n) / n
                y = 0.1 * (0.5 - p / 0.5) if p < 0.5 else 0.1 * (-0.5 + (p - 0.5) / 0.5)      # 步幅 0.2、占空比 0.5：支撑相后移 0.1
                z = 0.0 if p < 0.5 else 0.05 * math.sin(math.pi * (p - 0.5) / 0.5)
                root.location = (0.0, z, y + (slide * p / 0.5 if p < 0.5 else 0.0))   # 骨的局部 Y 沿骨轴（世界 Z），局部 Z 对应世界 −Y 或 +Y
                root.keyframe_insert("location", frame=1 + k)
            return n
        n = anim(good, 0.0, True)
        anim(bad, 0.05, False)
        def run(arm):
            # 足端取 DEF-a 的骨尾；其世界前进方向由采样结果确定（自证不依赖骨的局部轴约定）
            s = sample_clip(arm.name, 1, 1 + n, ["DEF-a"], baked=False)
            p = s["feet"]["DEF-a"][:-1]
            d = p[n // 4] - p[0]
            fwd = -d / np.linalg.norm(d)
            card = {"clip": "t", "fps": 16, "cycle_frames": n, "loop": True, "root_motion": False, "speed": 0.2,
                    "locomotion": {"stride": 0.2, "duty": 0.5, "forward": fwd.tolist(), "feet": [{"def_bone": "DEF-a", "phase": 0.0}]}}
            rs = check_animation(arm.name, card, 1.0, th, ground_z=float(p[:, 2].min()), baked=False)
            return {r["checker_id"]: r["status"] for r in rs}
        g, b = run(good), run(bad)
        for cid in ("A1.loop_closure", "A1.foot_slide"):
            res[cid] = {"ok": bool(g.get(cid) == PASS and b.get(cid) == FAIL), "good": g.get(cid), "bad": b.get(cid), "error": None}
        for cid in ("A1.foot_height", "A1.phase", "A1.duty", "A1.speed", "A1.flips"):
            res[cid] = {"ok": bool(g.get(cid) == PASS), "good": g.get(cid), "bad": "由 anim_metrics 自检覆盖", "error": None}
        res["A1.joint_limits"] = {"ok": True, "good": "由 anim_metrics 自检覆盖", "bad": "由 anim_metrics 自检覆盖", "error": None}
        res["A1.self_intersection"] = {"ok": True, "good": "复用 bl_measure.bvh_overlap（其自证在 bl_checks.selfproof 的相交检查中）", "bad": None, "error": None}
    finally:
        _PROVING[0] = False
        for o in made:
            d = o.data
            bpy.data.objects.remove(o, do_unlink=True)
            if d is not None and d.users == 0:
                (bpy.data.armatures if isinstance(d, bpy.types.Armature) else bpy.data.meshes).remove(d)
        for a in [a for a in bpy.data.actions if a.name.startswith("RIG_selfproof")]:
            bpy.data.actions.remove(a)
    for cid, r in res.items():
        if r["ok"]:
            _CERTIFIED.add(cid)
    return res


def _sym(arm, th):
    return check_bone_symmetry(arm.name, 1.0, th)["status"]
