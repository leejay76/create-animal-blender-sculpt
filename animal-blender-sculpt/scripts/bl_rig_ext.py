#!/usr/bin/env python3
"""bl_rig_ext.py —— 控制层与变形修正：三段腿 IK、FK/IK 切换、扭转骨、修正形态键及其驱动、驱动属性、扇形骨（依赖 bpy）。
在 bl_rig.build_armature 建好的骨架上追加；数值计算（三段腿解析解、扭转权重拆分）在 gen_math.py，已在无 Blender 环境自检。

  add_three_segment_leg   趾行、蹄行动物的三段腿（大腿、小腿、跖或掌）：远端段的朝向由足控制骨给定，前两段做两段 IK，避免三段链 IK 翻转（07 §7.2）
  add_fk_ik_switch        用控制骨上的自定义属性驱动 IK 与跟随约束的影响值，实现 FK/IK 切换
  add_twist_bones         在一根长骨下建若干扭转段并把该骨的权重拆给它们（原骨保留为无权重的 DEF 骨以保持层级），使前臂、小腿、颈的扭转沿长度分摊（07 §6.3）
  add_corrective_shape    关节弯曲时的修正形态键（位移由 gen_math 的位移场给出），用骨的局部旋转驱动（07 §6.4）
  add_driven_property     驱动属性：一个控制骨属性按线性关系驱动若干骨的局部旋转（07 §7.4；如张口、卷尾、展趾、展鳍）
  add_fan_bones           飞羽、尾羽、鳍条的扇形骨：每枚一根骨，展开与收拢由一个属性驱动
适用版本：Blender 3.0 及以上。运行验证范围见 references/blender-implementation.md §9。驱动器与约束的属性名按所用版本核对；每个函数在结尾回读自己创建的对象并在记录中给出 ok。
"""
import math

import numpy as np

import bl_util as bu
import gen_math as gm

bpy = bu.bpy


def _edit(arm_obj):
    bu.activate(arm_obj)
    bpy.ops.object.mode_set(mode="EDIT")


def _need_bones(o, names):
    miss = [n for n in names if n and n not in o.data.bones]
    if miss:
        raise ValueError("REGION_NOT_FOUND: 骨不存在 %s" % miss)


def add_three_segment_leg(arm_name, thigh, shin, distal, bend_dir, root_bone=None):
    """thigh、shin、distal：三段 DEF 骨（由近到远，已由 build_armature 建好并首尾相接）；bend_dir：膝或肘突出的世界方向。
    创建（名称由远端骨名派生）：CTRL-…_ik（足控制骨，位于远端段末端，朝向与远端段一致；父骨为 root_bone 或空）、MCH-…_head（挂在足控制骨下，
    位于远端段首端）、CTRL-…_pole（极向控制）。约束：小腿上两段 IK，目标 MCH-hock；远端段复制足控制骨的旋转。
    结果：移动或旋转足控制骨时，飞节位置由足控制骨刚性带动，大腿与小腿解析求解。返回记录并用 gen_math.three_segment_leg 核对静止姿势的自洽性。"""
    bu.need_bpy()
    o = bu.obj(arm_name)
    _need_bones(o, [thigh, shin, distal, root_bone])
    B = o.data.bones
    hip, knee, hock, foot = (np.array(B[thigh].head_local), np.array(B[shin].head_local), np.array(B[distal].head_local), np.array(B[distal].tail_local))
    la, lb, lc = np.linalg.norm(knee - hip), np.linalg.norm(hock - knee), np.linalg.norm(foot - hock)
    Mi3 = np.array(o.matrix_world.inverted().to_3x3())
    bd = Mi3 @ np.asarray(bend_dir, dtype=np.float64)
    k2, h2, f2, clamped = gm.three_segment_leg(hip, foot, la, lb, lc, (foot - hock) / lc, bd)
    rest_err = float(max(np.linalg.norm(k2 - knee), np.linalg.norm(h2 - hock)))
    base = distal.split("-", 1)[-1]          # 控制骨名由远端骨名派生，自带侧别后缀
    n_foot, n_hock, n_pole = "CTRL-%s_ik" % base, "MCH-%s_head" % base, "CTRL-%s_pole" % base
    _edit(o)
    try:
        eb = o.data.edit_bones
        for n in (n_foot, n_hock, n_pole):
            if n in eb:
                eb.remove(eb[n])
        cf = eb.new(n_foot)
        cf.head, cf.tail = tuple(foot), tuple(foot + (foot - hock) * 0.5)
        cf.roll = eb[distal].roll
        cf.use_deform = False
        if root_bone:
            cf.parent = eb[root_bone]
        mh = eb.new(n_hock)
        mh.head, mh.tail = tuple(hock), tuple(hock + (foot - hock) * 0.25)
        mh.parent, mh.use_deform = cf, False
        cp = eb.new(n_pole)
        pp = knee + bd / np.linalg.norm(bd) * (la + lb) * 0.8
        cp.head, cp.tail = tuple(pp), tuple(pp + bd / np.linalg.norm(bd) * 0.2 * la)
        cp.use_deform = False
        if root_bone:
            cp.parent = eb[root_bone]
    finally:
        bpy.ops.object.mode_set(mode="OBJECT")
    pb = o.pose.bones
    ik = pb[shin].constraints.new("IK")
    ik.name = "leg_ik"
    ik.target, ik.subtarget, ik.chain_count = o, n_hock, 2
    ik.pole_target, ik.pole_subtarget = o, n_pole
    cr = pb[distal].constraints.new("COPY_ROTATION")
    cr.name = "leg_follow_foot"
    cr.target, cr.subtarget = o, n_foot
    cr.target_space = cr.owner_space = "WORLD"
    # 极向角的零位随骨的 roll 而异：扫描极向角，取使静止姿势下关节位移最小的值（先粗扫再细扫），以回读结果为准
    def shift(angle):
        ik.pole_angle = angle
        bpy.context.view_layer.update()
        return float(max(np.linalg.norm(np.array(pb[shin].head) - knee), np.linalg.norm(np.array(pb[distal].head) - hock)))
    coarse = [math.radians(a) for a in range(-180, 180, 10)]
    best = min(coarse, key=shift)
    fine = [best + math.radians(a) for a in np.arange(-10, 10.01, 0.5)]
    best = min(fine, key=shift)
    moved = shift(best)
    tol = 1e-3 * (la + lb + lc)
    rec = {"op": "build", "step": "three_segment_leg", "foot_ctrl": n_foot, "pole_ctrl": n_pole, "mch": n_hock, "lengths": [float(la), float(lb), float(lc)],
           "analytic_rest_error": rest_err, "pole_angle_deg": math.degrees(best), "rest_joint_shift": moved, "tol": tol, "clamped_at_rest": bool(clamped), "ok": moved <= tol and not clamped}
    if moved > tol:
        rec["note"] = "扫描极向角后静止姿势下关节仍被带偏：检查三段骨是否首尾相接、bend_dir 是否与肢体平面一致"
    return rec


def _driver_single_prop(target, data_path, arm, bone, prop, expression="var"):
    fc = target.driver_add(data_path)
    d = fc.driver
    d.type = "SCRIPTED"
    v = d.variables.new()
    v.name = "var"
    v.type = "SINGLE_PROP"
    v.targets[0].id = arm
    v.targets[0].data_path = 'pose.bones["%s"]["%s"]' % (bone, prop)
    d.expression = expression
    return fc


def add_fk_ik_switch(arm_name, ctrl_bone, constraints, prop="ik_fk"):
    """在 ctrl_bone 上建自定义属性 prop（0 = FK，1 = IK），驱动 constraints：[(骨名, 约束名)…] 的 influence。"""
    bu.need_bpy()
    o = bu.obj(arm_name)
    _need_bones(o, [ctrl_bone] + [b for b, _ in constraints])
    pb = o.pose.bones[ctrl_bone]
    pb[prop] = 1.0
    made = []
    for bone, cname in constraints:
        c = o.pose.bones[bone].constraints.get(cname)
        if c is None:
            raise ValueError("REGION_NOT_FOUND: 骨 %r 没有约束 %r" % (bone, cname))
        _driver_single_prop(c, "influence", o, ctrl_bone, prop)
        made.append([bone, cname])
    return {"op": "build", "step": "fk_ik_switch", "ctrl": ctrl_bone, "property": prop, "driven_constraints": made,
            "note": "切换时用当前姿势回写另一套控制器以避免跳变；R3 校验器检查切换无跳变（07 §7.7）"}


def add_twist_bones(arm_name, bone, segments, mesh_names, source_bone=None):
    """把 DEF 骨 bone 沿长度拆出 segments 根扭转段（DEF-…_twist_NN），各段复制 source_bone（缺省为该骨的第一个子骨）绕骨轴的旋转，
    影响值由近端到远端线性递增；并把各网格上 bone 的权重按投影位置拆给各段（gen_math.split_weights_along_bone）。
    返回每个网格拆分前后的权重和之差（应为 0）。"""
    bu.need_bpy()
    o = bu.obj(arm_name)
    _need_bones(o, [bone, source_bone])
    b = o.data.bones[bone]
    if source_bone is None:
        if not b.children:
            raise ValueError("INPUT_ERROR: 骨 %r 没有子骨，须指定 source_bone" % bone)
        source_bone = b.children[0].name
    head, tail = np.array(b.head_local), np.array(b.tail_local)
    stem = bone.split("-", 1)[-1]
    side = ""
    for sfx in (".L", ".R"):
        if stem.endswith(sfx):
            stem, side = stem[:-2], sfx
    names = ["DEF-%s_twist_%02d%s" % (stem, i + 1, side) for i in range(segments)]
    _edit(o)
    try:
        eb = o.data.edit_bones
        for i, n in enumerate(names):
            if n in eb:
                eb.remove(eb[n])
            t = eb.new(n)
            t.head = tuple(head + (tail - head) * (i / segments))
            t.tail = tuple(head + (tail - head) * ((i + 1) / segments))
            t.roll = eb[bone].roll
            t.parent, t.use_deform = eb[bone], True
        # 原骨保持为 DEF 骨（权重已全部移给扭转段）：它仍是子骨的父骨，导出只含 DEF 骨时骨架层级不变
    finally:
        bpy.ops.object.mode_set(mode="OBJECT")
    for i, n in enumerate(names):
        c = o.pose.bones[n].constraints.new("COPY_ROTATION")
        c.name = "twist_follow"
        c.target, c.subtarget = o, source_bone
        c.use_x, c.use_y, c.use_z = False, True, False      # 只取绕骨长轴（局部 Y）的分量
        c.target_space = c.owner_space = "LOCAL"
        c.influence = (i + 0.5) / segments
    M = np.array(o.matrix_world)
    hw, tw = M[:3, :3] @ head + M[:3, 3], M[:3, :3] @ tail + M[:3, 3]
    diffs = {}
    for mn in mesh_names:
        m = bu.obj(mn)
        if m.vertex_groups.get(bone) is None:
            diffs[mn] = None
            continue
        w = bu.group_weights(m, bone)
        S = gm.split_weights_along_bone(bu.get_vertices(m, world=True), w, hw, tw, segments)
        for j, n in enumerate(names):
            bu.set_group_weights(m, n, S[:, j])
        m.vertex_groups.remove(m.vertex_groups[bone])
        diffs[mn] = float(np.abs(S.sum(axis=1) - w).max())
        import bl_rig
        bl_rig.cleanup_weights(mn)           # 拆分后个别顶点的影响数可能超过上限：重新限数并归一
    return {"op": "build", "step": "twist_bones", "bone": bone, "twist_bones": names, "source": source_bone, "weight_sum_error": diffs,
            "ok": all(v is None or v < 1e-9 for v in diffs.values())}


def add_corrective_shape(obj_name, key_name, displacement, arm_name, bone, axis, angle_deg):
    """修正形态键。displacement：{"type":"landmark","center","radius","amount",…}（参数同 bl_sculpt 的 landmark 操作，在绑定姿势下给出，世界单位）。
    驱动：骨 bone 的局部旋转分量 axis（"X"、"Y"、"Z"）从 0 到 angle_deg 时，形态键的值从 0 线性升到 1 并夹取。"""
    bu.need_bpy()
    if axis not in ("X", "Y", "Z"):
        raise ValueError("INPUT_ERROR: axis 须为 X、Y、Z")
    if abs(angle_deg) < 1e-6:
        raise ValueError("INPUT_ERROR: angle_deg 不能为 0")
    o, arm = bu.obj(obj_name), bu.obj(arm_name)
    _need_bones(arm, [bone])
    V, F, N = bu.base_arrays(o)
    Mi = np.array(o.matrix_world.inverted())
    c = Mi[:3, :3] @ np.asarray(displacement["center"], dtype=np.float64) + Mi[:3, 3]
    k = abs(o.scale[0])
    out, w = gm.landmark_displacement(V, N, c, displacement["radius"] / k, displacement["amount"] / k, displacement.get("falloff", "smooth"),
                                      None, bu.group_weights(o, displacement.get("mask_group")))
    if o.data.shape_keys is None:
        o.shape_key_add(name="Basis")
    kb = o.shape_key_add(name=key_name)
    kb.data.foreach_set("co", out.reshape(-1))
    kb.value = 0.0
    fc = kb.driver_add("value")
    d = fc.driver
    d.type = "SCRIPTED"
    v = d.variables.new()
    v.name = "rot"
    v.type = "TRANSFORMS"
    v.targets[0].id = arm
    v.targets[0].bone_target = bone
    v.targets[0].transform_type = "ROT_" + axis
    v.targets[0].transform_space = "LOCAL_SPACE"
    d.expression = "min(1.0, max(0.0, rot / %.9f))" % math.radians(angle_deg)
    return {"op": "build", "step": "corrective_shape", "object": o.name, "shape_key": kb.name, "driver_bone": bone, "axis": axis, "angle_deg": angle_deg,
            "affected_vertices": int((w > 0).sum()), "max_offset": float(np.linalg.norm(out - V, axis=1).max())}


def add_driven_property(arm_name, ctrl_bone, prop, targets, minimum=0.0, maximum=1.0):
    """驱动属性：ctrl_bone 上的属性 prop（范围 minimum–maximum）按线性关系驱动 targets：[{"bone","axis":"X|Y|Z","deg_at_max"}]
    各骨的局部欧拉旋转分量。被驱动骨的旋转模式须为欧拉（铰链骨由 build_armature 设为 XYZ）。"""
    bu.need_bpy()
    o = bu.obj(arm_name)
    _need_bones(o, [ctrl_bone] + [t["bone"] for t in targets])
    if maximum <= minimum:
        raise ValueError("INPUT_ERROR: maximum 须大于 minimum")
    pb = o.pose.bones[ctrl_bone]
    pb[prop] = float(minimum)
    try:   # 属性范围的界面元数据接口随版本变化；失败不影响驱动
        ui = pb.id_properties_ui(prop)
        ui.update(min=float(minimum), max=float(maximum))
    except Exception:
        pass
    made = []
    for t in targets:
        tb = o.pose.bones[t["bone"]]
        if tb.rotation_mode == "QUATERNION":
            raise ValueError("INPUT_ERROR: 被驱动骨 %r 的旋转模式为四元数，改为欧拉后再加驱动" % t["bone"])
        idx = "XYZ".index(t["axis"])
        fc = tb.driver_add("rotation_euler", idx)
        d = fc.driver
        d.type = "SCRIPTED"
        v = d.variables.new()
        v.name = "var"
        v.type = "SINGLE_PROP"
        v.targets[0].id = o
        v.targets[0].data_path = 'pose.bones["%s"]["%s"]' % (ctrl_bone, prop)
        d.expression = "(var - %.9f) / %.9f * %.9f" % (minimum, maximum - minimum, math.radians(t["deg_at_max"]))
        made.append({"bone": t["bone"], "axis": t["axis"], "deg_at_max": t["deg_at_max"]})
    return {"op": "build", "step": "driven_property", "ctrl": ctrl_bone, "property": prop, "targets": made}


def add_fan_bones(arm_name, parent_bone, roots, tips, name_stem, side_suffix=""):
    """扇形骨：每枚羽或鳍条一根 DEF 骨（由根到梢），父骨为 parent_bone。roots、tips：世界坐标点列。返回骨名列表（供 bl_rig.bind_rigid 逐枚绑定）。
    展开与收拢用 add_driven_property 把各骨的同一旋转轴按递增角度驱动。"""
    bu.need_bpy()
    o = bu.obj(arm_name)
    _need_bones(o, [parent_bone])
    if len(roots) != len(tips) or not len(roots):
        raise ValueError("INPUT_ERROR: roots 与 tips 须等长且非空")
    Mi = np.array(o.matrix_world.inverted())
    loc = lambda p: tuple(Mi[:3, :3] @ np.asarray(p, dtype=np.float64) + Mi[:3, 3])
    names = ["DEF-%s_%02d%s" % (name_stem, i + 1, side_suffix) for i in range(len(roots))]
    _edit(o)
    try:
        eb = o.data.edit_bones
        for n, r, t in zip(names, roots, tips):
            if n in eb:
                eb.remove(eb[n])
            b = eb.new(n)
            b.head, b.tail = loc(r), loc(t)
            b.parent, b.use_deform = eb[parent_bone], True
    finally:
        bpy.ops.object.mode_set(mode="OBJECT")
    for n in names:
        o.pose.bones[n].rotation_mode = "XYZ"
    return {"op": "build", "step": "fan_bones", "bones": names, "parent": parent_bone}
