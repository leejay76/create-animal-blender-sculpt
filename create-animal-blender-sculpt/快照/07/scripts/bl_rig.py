#!/usr/bin/env python3
"""bl_rig.py —— 阶段 S5a–S5c 与 S7：按体制模板与规格文件建骨架、限位、IK，生成并清理蒙皮权重，刚性件绑单骨，施加压力姿势（依赖 bpy）。

规格文件字段 rig.bones：[{"name","head":[x,y,z],"tail":[x,y,z],"parent":父骨名或 null,"deform":true,"connect":false,
  "bend_vec":[…]（铰链关节必填，决定 roll；07 §5.3）,"joint":"hinge|ball|chain|rigid",
  "limits":{"flex":[min,max]（铰链骨：屈曲为正，即远端骨朝 bend_vec 摆动）或 "x":[min,max],"y":[…],"z":[…]}（度；来源按 07 §5.5 写在规格文件，不由本脚本给出）}]
  正负号约定：铰链骨的局部 X 对齐转轴 bend_vec × 骨轴，屈曲是绕局部 X 的负向旋转；flex 区间由 gen_math.limits_to_local 换算为 x 区间。
骨名带 DEF-、CTRL-、MCH- 前缀（templates/rig_templates.json 的命名规则）；关节中心由体表标志点按 07 §5.2 推导后写入 head、tail。
函数：build_armature、add_ik、bind_auto_weights、cleanup_weights、bind_rigid、transfer_cover_weights、apply_pose、key_stress_poses。
多段腿（趾行、蹄行后肢）的 IK 不在本脚本：用 bl_rig_ext.add_three_segment_leg 或经过验证的绑定生成器的肢体模块（07 §7.2）；add_ik 只用于两段链。
适用版本：Blender 3.0 及以上。运行验证范围见 references/blender-implementation.md §9；roll 与权重合并的计算在 gen_math.py（已在无 Blender 环境自检）。
"""
import math

import numpy as np

import bl_util as bu
import gen_math as gm
from abs_common import P

bpy = bu.bpy
PREFIXES = ("DEF-", "CTRL-", "MCH-")


def build_armature(name, bones, collection="RIG"):
    """按规格建骨架。铰链骨的 roll 由 bend_vec 决定（局部 X 轴对齐铰链转轴）；左右成对骨须由规格以镜像坐标给出。
    返回记录：骨数、DEF 骨数、每根铰链骨的转轴与 bend_vec 垂直误差（度）。父骨不存在、骨名前缀不合规时报错。"""
    bu.need_bpy()
    names = [b["name"] for b in bones]
    if len(set(names)) != len(names):
        raise ValueError("INPUT_ERROR: 骨名重复")
    for b in bones:
        if not b["name"].startswith(PREFIXES):
            raise ValueError("INPUT_ERROR: 骨 %r 缺少 DEF-、CTRL- 或 MCH- 前缀" % b["name"])
        if b.get("parent") and b["parent"] not in names:
            raise ValueError("REGION_NOT_FOUND: 骨 %r 的父骨 %r 不存在" % (b["name"], b["parent"]))
        if b.get("joint") == "hinge" and b.get("bend_vec") is None:
            raise ValueError("INPUT_ERROR: 铰链骨 %r 缺少 bend_vec" % b["name"])
    old = bpy.data.objects.get(name)
    if old is not None:
        bpy.data.objects.remove(old, do_unlink=True)
    arm = bpy.data.armatures.new(name)
    o = bpy.data.objects.new(name, arm)
    bu.collection(collection).objects.link(o)
    bu.activate(o)
    bpy.ops.object.mode_set(mode="EDIT")
    errs = {}
    try:
        for b in bones:
            eb = arm.edit_bones.new(b["name"])
            eb.head, eb.tail = b["head"], b["tail"]
            eb.use_deform = bool(b.get("deform", b["name"].startswith("DEF-")))
        for b in bones:
            eb = arm.edit_bones[b["name"]]
            if b.get("parent"):
                eb.parent = arm.edit_bones[b["parent"]]
                eb.use_connect = bool(b.get("connect", False))
            if b.get("bend_vec") is not None:
                axis, bend, err = gm.roll_from_bend(b["head"], b["tail"], b["bend_vec"])
                eb.align_roll(tuple(np.cross(axis, np.asarray(eb.tail) - np.asarray(eb.head))))  # 局部 Z = X × Y：使局部 X 轴落在铰链转轴上
                errs[b["name"]] = {"axis": axis.tolist(), "perp_err_deg": err}
    finally:
        bpy.ops.object.mode_set(mode="OBJECT")
    for b in bones:
        pb = o.pose.bones[b["name"]]
        pb.rotation_mode = "XYZ" if b.get("joint") == "hinge" else "QUATERNION"
        lim = gm.limits_to_local(b.get("limits"))
        if lim:
            c = pb.constraints.new("LIMIT_ROTATION")
            c.owner_space = "LOCAL"
            for ax in "xyz":
                if ax in lim:
                    setattr(c, "use_limit_" + ax, True)
                    setattr(c, "min_" + ax, math.radians(lim[ax][0]))
                    setattr(c, "max_" + ax, math.radians(lim[ax][1]))
    measured = {}
    for n, e in errs.items():  # 回读骨的实际局部 X 轴，与要求的转轴比较（align_roll 的参数含义须按版本核对，此处以结果为准）
        xa = np.array(o.data.bones[n].matrix_local.to_3x3().col[0])
        measured[n] = float(math.degrees(math.acos(max(-1.0, min(1.0, float(np.dot(xa, e["axis"])))))))  # 带符号比较：方向相反即约 180°
    worst = max(measured.values(), default=0.0)
    tol = P("rig_anim", "hinge_axis_perp_tol_deg")
    return {"op": "build", "step": "armature", "object": o.name, "bones": len(bones), "def_bones": sum(1 for b in o.data.bones if b.use_deform),
            "hinge_axis_error_deg": measured, "worst_axis_error_deg": worst, "ok": worst <= tol,
            "note": "转轴误差超出容差时：align_roll 在所用版本的行为与预期不符，按 references/blender-implementation.md §9 核对后修正"}


def add_ik(arm_name, end_bone, target_bone, chain_count=2, pole_bone=None, pole_angle_deg=0.0):
    """两段链 IK 约束。目标与极向骨须为 CTRL- 或 MCH- 骨。"""
    bu.need_bpy()
    o = bu.obj(arm_name)
    for b in (end_bone, target_bone) + ((pole_bone,) if pole_bone else ()):
        if b not in o.pose.bones:
            raise ValueError("REGION_NOT_FOUND: 骨 %r 不存在" % b)
    if chain_count != 2:
        raise ValueError("INPUT_ERROR: 本函数只用于两段链；多段腿复用经过验证的绑定生成器（07 §7.2）")
    c = o.pose.bones[end_bone].constraints.new("IK")
    c.target, c.subtarget, c.chain_count = o, target_bone, 2
    if pole_bone:
        c.pole_target, c.pole_subtarget, c.pole_angle = o, pole_bone, math.radians(pole_angle_deg)
    return {"op": "build", "step": "ik", "end": end_bone, "target": target_bone, "pole": pole_bone}


def bind_auto_weights(mesh_names, arm_name):
    """初始权重：以骨架为父并生成自动权重（热扩散）。随后必须运行 cleanup_weights 与 bl_checks.check_weights。"""
    bu.need_bpy()
    arm = bu.obj(arm_name)
    bu.object_mode()
    bpy.ops.object.select_all(action="DESELECT")
    for n in mesh_names:
        bu.obj(n).select_set(True)
    arm.select_set(True)
    bpy.context.view_layer.objects.active = arm
    result = bpy.ops.object.parent_set(type="ARMATURE_AUTO")
    empty = [n for n in mesh_names if not any(vg.name.startswith("DEF-") for vg in bu.obj(n).vertex_groups)]
    return {"op": "build", "step": "auto_weights", "meshes": list(mesh_names), "operator_result": sorted(result), "meshes_without_groups": empty,
            "ok": not empty, "note": "热扩散失败（网格不封闭或有内部面）时该网格没有权重组：先修网格健康再重做"}


def cleanup_weights(mesh_name, whitelist=None, remove_bones=None, parent_of=None):
    """权重清理（07 §6.2、§9）：体区白名单之外清零 → 删减骨的权重并入保留祖先 → 每顶点保留最大的若干个影响并归一。
    whitelist：{体区顶点组: [允许的 DEF 骨…]}；remove_bones 与 parent_of 用于低交付级的骨删减。影响数上限取配置 delivery.max_influences。"""
    bu.need_bpy()
    o = bu.obj(mesh_name)
    arm = o.find_armature()
    if arm is None:
        raise ValueError("INPUT_ERROR: 对象 %r 没有骨架修改器" % mesh_name)
    names = [vg.name for vg in o.vertex_groups if vg.name in arm.data.bones and arm.data.bones[vg.name].use_deform]
    if not names:
        raise ValueError("INPUT_ERROR: 对象 %r 没有 DEF 骨权重组" % mesh_name)
    W = np.stack([bu.group_weights(o, n) for n in names], axis=1)
    zeroed = 0
    if whitelist:
        allow = np.ones_like(W, dtype=bool)
        for region, bones in whitelist.items():
            rw = bu.group_weights(o, region) > 0.5
            col = np.array([n in set(bones) for n in names])
            allow[np.ix_(rw, ~col)] = False
        zeroed = int(((W > 0) & ~allow).sum())
        W = np.where(allow, W, 0.0)
    if remove_bones:
        po = parent_of or {b.name: (b.parent.name if b.parent else None) for b in arm.data.bones}
        W, names2 = gm.merge_bone_weights(W, names, po, [b for b in remove_bones if b in names])
        for b in set(names) - set(names2):
            o.vertex_groups.remove(o.vertex_groups[b])
        names = names2
    W = gm.limit_influences(W, int(P("delivery", "max_influences")))
    unweighted = int((W.sum(axis=1) <= 0).sum())
    for j, n in enumerate(names):
        bu.set_group_weights(o, n, W[:, j])
    return {"op": "repair", "step": "cleanup_weights", "object": o.name, "bones": len(names), "crosstalk_entries_zeroed": zeroed,
            "unweighted_vertices": unweighted, "ok": unweighted == 0}


def bind_rigid(obj_name, arm_name, bone_name):
    """刚性角质件与外骨骼：整件绑到单一骨（权重 1.0），随骨刚体运动（02 §15、07 §6.1）。"""
    bu.need_bpy()
    o, arm = bu.obj(obj_name), bu.obj(arm_name)
    if bone_name not in arm.data.bones:
        raise ValueError("REGION_NOT_FOUND: 骨 %r 不存在" % bone_name)
    for vg in list(o.vertex_groups):
        if vg.name in arm.data.bones:
            o.vertex_groups.remove(vg)
    bu.set_group_weights(o, bone_name, np.ones(len(o.data.vertices)))
    mod = next((m for m in o.modifiers if m.type == "ARMATURE"), None) or o.modifiers.new("Armature", "ARMATURE")
    mod.object = arm
    return {"op": "build", "step": "bind_rigid", "object": o.name, "bone": bone_name}


def transfer_cover_weights(cover_name, body_name, arm_name, max_root_dist=None):
    """覆盖层权重转移（07 §6.6）：毛羽鳞卡片与小片的每个单元（连通分量）取根点，从最近的主体皮肤面插值权重，整片同权重，避免撕裂。
    根点取单元中离皮肤表面最近的顶点；面内插值按到该面各顶点距离的倒数加权。max_root_dist 给出时，根点离皮肤超过此距离的单元计入
    far_units 并使 ok 为假（单元悬空或宿主选错）。主体皮肤须已完成权重清理。"""
    bu.need_bpy()
    from mathutils import Vector
    from mathutils.bvhtree import BVHTree
    cover, body, arm = bu.obj(cover_name), bu.obj(body_name), bu.obj(arm_name)
    bones = [vg.name for vg in body.vertex_groups if vg.name in arm.data.bones and arm.data.bones[vg.name].use_deform]
    if not bones:
        raise ValueError("INPUT_ERROR: 主体皮肤 %r 没有变形骨的顶点组；先绑定并清理权重" % body_name)
    Wb = np.stack([bu.group_weights(body, b) for b in bones], axis=1)
    Vb = bu.get_vertices(body, world=True)
    polys = [tuple(p.vertices) for p in body.data.polygons]
    tree = BVHTree.FromPolygons([Vector(v) for v in Vb], polys)
    Vc = bu.get_vertices(cover, world=True)
    n = len(Vc)
    if n == 0:
        raise ValueError("INPUT_ERROR: 覆盖层 %r 没有顶点" % cover_name)
    E = np.empty(len(cover.data.edges) * 2, dtype=np.int64)
    cover.data.edges.foreach_get("vertices", E)
    labels = gm.vertex_components(n, E.reshape(-1, 2))
    dist = np.empty(n)
    S = np.zeros((n, len(bones)))
    for i, v in enumerate(Vc):
        loc, _nrm, fi, d = tree.find_nearest(Vector(v))
        if fi is None:
            raise ValueError("NUMERIC_ERROR: 覆盖层顶点 %d 找不到最近的皮肤面" % i)
        dist[i] = d
        idx = list(polys[fi])
        w = 1.0 / np.maximum(np.linalg.norm(Vb[idx] - np.array(loc), axis=1), 1e-9)
        S[i] = (w[:, None] * Wb[idx]).sum(axis=0) / w.sum()
    max_inf = int(P("delivery", "max_influences"))
    W, roots = gm.unit_root_weights(labels, dist, S, max_inf)
    unbound = int((W.sum(axis=1) < 1e-9).sum())
    for vg in list(cover.vertex_groups):
        if vg.name in arm.data.bones:
            cover.vertex_groups.remove(vg)
    used = [j for j in range(len(bones)) if W[:, j].max() > 0]
    for j in used:
        bu.set_group_weights(cover, bones[j], W[:, j])
    mod = next((m for m in cover.modifiers if m.type == "ARMATURE"), None) or cover.modifiers.new("Armature", "ARMATURE")
    mod.object = arm
    root_d = dist[roots]
    far = int((root_d > max_root_dist).sum()) if max_root_dist is not None else 0
    return {"op": "build", "step": "transfer_cover_weights", "object": cover.name, "host": body.name, "units": int(len(roots)), "bones_used": len(used),
            "max_influences": int((W > 0).sum(axis=1).max()), "weight_sum_min": float(W.sum(axis=1).min()), "root_dist_max": float(root_d.max()),
            "far_units": far, "unbound_vertices": unbound, "ok": unbound == 0 and far == 0}


def apply_pose(arm_name, pose, frame=None):
    """施加一个姿势：pose = {骨名: [rx, ry, rz]（度，局部欧拉 XYZ）}。给出 frame 时在该帧打关键帧。未列出的骨归零。"""
    bu.need_bpy()
    from mathutils import Euler
    o = bu.obj(arm_name)
    unknown = [b for b in pose if b not in o.pose.bones]
    if unknown:
        raise ValueError("REGION_NOT_FOUND: 骨不存在 %s" % unknown)
    for pb in o.pose.bones:
        e = Euler([math.radians(a) for a in pose.get(pb.name, (0.0, 0.0, 0.0))], "XYZ")
        if pb.rotation_mode == "QUATERNION":
            pb.rotation_quaternion = e.to_quaternion()
            path = "rotation_quaternion"
        else:
            pb.rotation_euler = e
            path = "rotation_euler"
        if frame is not None:
            pb.keyframe_insert(data_path=path, frame=frame)
    bpy.context.view_layer.update()
    return {"op": "build", "step": "pose", "bones": len(pose), "frame": frame}


def key_stress_poses(arm_name, poses, start_frame=1, hold=1):
    """把压力姿势集（07 §6.9；规格文件 rig.stress_poses：[{"name", "pose"}…]）逐个打到连续帧上，第 start_frame 帧为绑定姿势。
    返回 {姿势名: 帧号}，供 bl_measure.edge_stretch、bvh_overlap、section_area 与审查渲染逐帧取用。"""
    frames = {"bind": start_frame}
    apply_pose(arm_name, {}, start_frame)
    f = start_frame
    for p in poses:
        f += hold
        apply_pose(arm_name, p["pose"], f)
        frames[p["name"]] = f
    return {"op": "build", "step": "stress_poses", "frames": frames}
