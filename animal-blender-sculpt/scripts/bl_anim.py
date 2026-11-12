#!/usr/bin/env python3
"""bl_anim.py —— 阶段 S8a 动画：由动画规格卡的步态参数生成移动循环，烘焙到 DEF 骨，登记片段属性并检查循环连续性（依赖 bpy）。

不手写关键帧数值（细则 07 §8.1）：移动类动作 = 步态参数 + 足端轨迹 + IK + 烘焙；非移动类动作由关键姿势库加缓动生成（key_poses）。
动画规格卡（规格文件 animations 的每一项）中本脚本读取的字段：
  clip（片段名，命名规则见 references/deliverables.md §4）、fps、cycle_frames、loop、root_motion、
  locomotion：{"stride"（步幅 = 速度 × 周期）,"lift","duty","feet":[{"ik_bone":足端 IK 控制骨,"def_bone":足端 DEF 骨,"phase":相位偏移}],"forward":[x,y,z],
               "root_bone":根骨,"body_bob":{"bone","amplitude","cycles_per_stride"}}
  poses：[{"frame", "pose": {骨名: [rx,ry,rz]}}]（非移动动作）
步幅、占空比、相位表、抬足高度来自步态数据库初值与参考视频标定（07 §8.2–§8.3A、§5.7），没有参考视频的写“未标定”。
新建或切换片段前全部姿态骨先回到静止姿势（没有关键帧的骨不带入上一个片段的姿势）。生成后必须通过 A1 校验器（07 §8.7、§8.7A；bl_rig_checks.check_animation）与 RP11。
适用版本：Blender 3.0 及以上。运行验证范围见 references/blender-implementation.md §9；足端轨迹与相位计算在 gen_math.py（已在无 Blender 环境自检）。
Action 的数据结构随版本变化（4.4 起为分槽 Action）：本脚本只通过 animation_data.action 与 keyframe_insert 写入，并用 nla.bake 烘焙，
烘焙算子参数按版本检测，被忽略的参数写入记录。
烘焙出的片段只含 DEF 骨关键帧：回放、检查与导出它时须停用 DEF 骨上的约束（bl_util.def_constraints_muted），否则 IK 等约束会覆盖关键帧；
bake_to_def 在此条件下回放并与烘焙前的姿态比对，use_baked 把骨架切换到某个已烘焙片段。
"""
import numpy as np

import bl_util as bu
import gen_math as gm
from abs_common import P, require_safe_name

bpy = bu.bpy


def _select_bone(arm, name, value):
    """骨的选择状态：较早版本在 Bone.select，较新版本在 PoseBone.select；按实际存在的属性设置。"""
    b = arm.data.bones[name]
    if hasattr(b, "select"):
        b.select = bool(value)
    else:
        pb = arm.pose.bones[name]
        if not hasattr(pb, "select"):
            raise RuntimeError("本版本的骨与姿态骨都没有 select 属性，按该版本文档核对骨选择接口")
        pb.select = bool(value)


def _reset_pose(arm):
    """全部姿态骨回到静止姿势。新建或切换片段前调用：片段里没有关键帧的骨否则会留着上一个片段最后求值的姿势，并被烘焙进本片段。"""
    for pb in arm.pose.bones:
        pb.location = (0.0, 0.0, 0.0)
        pb.scale = (1.0, 1.0, 1.0)
        pb.rotation_quaternion = (1.0, 0.0, 0.0, 0.0)
        pb.rotation_euler = (0.0, 0.0, 0.0)
        pb.rotation_axis_angle = (0.0, 0.0, 1.0, 0.0)


def _new_action(arm, clip):
    require_safe_name(clip)
    _reset_pose(arm)
    act = bpy.data.actions.get(clip)
    if act is not None:
        bpy.data.actions.remove(act)
    act = bpy.data.actions.new(clip)
    arm.animation_data_create()
    arm.animation_data.action = act
    return act


def _tag(act, card):
    act["loop"] = bool(card.get("loop", False))
    act["root_motion"] = bool(card.get("root_motion", False))
    act["fps"] = int(card.get("fps") or P("delivery", "anim_fps"))
    act.use_fake_user = True


def make_locomotion(arm_name, card):
    """生成一个移动循环：逐帧把各足的 IK 控制骨放到足端轨迹上并打关键帧；root_motion 为真时根骨匀速前移，足在世界中的支撑相位置保持不动。
    循环片段写 cycle_frames + 1 帧（首尾同姿势），导出时去掉重复的末帧由导出设置决定。返回记录含身体速度（步幅 ÷ 周期）。"""
    bu.need_bpy()
    arm = bu.obj(arm_name)
    loc = card.get("locomotion")
    if not loc:
        raise ValueError("INPUT_ERROR: 动画规格卡缺少 locomotion 段")
    n = int(card["cycle_frames"])
    if n < 4:
        raise ValueError("INPUT_ERROR: cycle_frames 过小")
    fps = int(card.get("fps") or P("delivery", "anim_fps"))
    stride, lift, duty = float(loc["stride"]), float(loc["lift"]), float(loc["duty"])
    fwd = np.asarray(loc.get("forward", (0.0, -1.0, 0.0)), dtype=float)
    fwd /= np.linalg.norm(fwd)
    feet = loc["feet"]
    for ft in feet:
        if ft["ik_bone"] not in arm.pose.bones:
            raise ValueError("REGION_NOT_FOUND: 骨 %r 不存在" % ft["ik_bone"])
        par = arm.data.bones[ft["ik_bone"]].parent
        if par is not None and par.name != loc.get("root_bone"):
            raise ValueError("INPUT_ERROR: 足端 IK 控制骨 %r 的父骨只能为空或根骨（否则位移换算不成立）" % ft["ik_bone"])
    bpy.context.scene.render.fps = fps
    act = _new_action(arm, card["clip"])
    Mi = np.array(arm.matrix_world.inverted().to_3x3())
    rest = {ft["ik_bone"]: np.array(arm.pose.bones[ft["ik_bone"]].location) for ft in feet}
    speed = gm.stance_speed(stride, duty, n / float(fps))
    root = arm.pose.bones.get(loc.get("root_bone", "")) if card.get("root_motion") else None
    if card.get("root_motion") and root is None:
        raise ValueError("REGION_NOT_FOUND: root_motion 为真但根骨 %r 不存在" % loc.get("root_bone"))
    bob = loc.get("body_bob")
    for f in range(n + 1):
        ph0 = f / float(n)
        travel = speed * (f / float(fps)) * fwd if root is not None else np.zeros(3)
        for ft in feet:
            pb = arm.pose.bones[ft["ik_bone"]]
            d = gm.foot_trajectory(gm.gait_phase(f, n, ft["phase"]), duty, stride, lift, fwd)
            # 骨的 location 在其静止局部坐标系中：把世界位移转到骨架空间，再转到该骨的静止朝向
            R = np.array(arm.data.bones[ft["ik_bone"]].matrix_local.to_3x3())
            under_root = arm.data.bones[ft["ik_bone"]].parent is not None  # 挂在根骨下的足随根前移，不再叠加根位移
            pb.location = tuple(rest[ft["ik_bone"]] + R.T @ (Mi @ (d + (np.zeros(3) if under_root else travel))))
            pb.keyframe_insert(data_path="location", frame=f + 1)
        if root is not None:
            Rr = np.array(arm.data.bones[root.name].matrix_local.to_3x3())
            root.location = tuple(Rr.T @ (Mi @ travel))
            root.keyframe_insert(data_path="location", frame=f + 1)
        if bob:
            pb = arm.pose.bones.get(bob["bone"])
            if pb is None:
                raise ValueError("REGION_NOT_FOUND: 骨 %r 不存在" % bob["bone"])
            z = float(bob["amplitude"]) * np.cos(2.0 * np.pi * float(bob.get("cycles_per_stride", 2)) * ph0)
            Rb = np.array(arm.data.bones[pb.name].matrix_local.to_3x3())
            base = np.array(Rb.T @ (Mi @ travel)) if (root is not None and pb.name == root.name) else np.zeros(3)
            pb.location = tuple(base + Rb.T @ (Mi @ np.array([0.0, 0.0, z])))
            pb.keyframe_insert(data_path="location", frame=f + 1)
    _tag(act, card)
    bpy.context.scene.frame_start, bpy.context.scene.frame_end = 1, n + 1
    return {"op": "build", "step": "locomotion", "clip": act.name, "frames": n + 1, "fps": fps, "body_speed": speed,
            "feet": [ft["ik_bone"] for ft in feet], "root_motion": root is not None,
            "note": "支撑相足速 = 身体速度；生成后用 bl_measure.footfall_events 复测占空比、触地相位与足滑"}


def key_poses(arm_name, card):
    """非移动动作：把关键姿势库中的姿势打到指定帧，插值用缺省的贝塞尔缓动（07 §8.4、§8.5）。"""
    bu.need_bpy()
    import bl_rig
    arm = bu.obj(arm_name)
    poses = card.get("poses")
    if not poses:
        raise ValueError("INPUT_ERROR: 动画规格卡缺少 poses 段")
    act = _new_action(arm, card["clip"])
    for p in poses:
        bl_rig.apply_pose(arm_name, p["pose"], int(p["frame"]))
    _tag(act, card)
    fr = [int(p["frame"]) for p in poses]
    bpy.context.scene.frame_start, bpy.context.scene.frame_end = min(fr), max(fr)
    return {"op": "build", "step": "key_poses", "clip": act.name, "poses": len(poses), "frame_range": [min(fr), max(fr)]}


def use_baked(arm_name, clip):
    """切到“播放烘焙片段”的状态：全部姿态骨先回到静止姿势，再把片段设为当前 Action。之后凡是读取 DEF 骨姿态的操作（检查、次级运动烘焙、导出）
    都要在 bl_util.def_constraints_muted(arm) 之内进行。"""
    bu.need_bpy()
    arm = bu.obj(arm_name)
    act = bpy.data.actions.get(clip)
    if act is None:
        raise ValueError("REGION_NOT_FOUND: 动画片段 %r 不存在" % clip)
    arm.animation_data_create()
    _reset_pose(arm)
    arm.animation_data.action = act
    if hasattr(arm.animation_data, "action_slot") and arm.animation_data.action_slot is None and len(getattr(act, "slots", [])):
        arm.animation_data.action_slot = act.slots[0]
    bpy.context.scene.frame_set(bpy.context.scene.frame_current)
    bpy.context.view_layer.update()
    return {"op": "build", "step": "use_baked", "clip": clip}


def bake_to_def(arm_name, clip, frame_start, frame_end, L=1.0):
    """把约束、IK、驱动的结果烘焙为 DEF 骨关键帧（只烘 DEF 骨；07 §9）。控制器动画改名为“片段名_ctrl”保留，烘焙结果用片段名。
    烘焙后核对：在停用 DEF 骨约束的状态下播放烘焙片段，各 DEF 骨头部位置与烘焙前（控制器驱动）逐帧比较，最大偏差须不超过往返误差门限。"""
    bu.need_bpy()
    arm = bu.obj(arm_name)
    src = bpy.data.actions.get(clip)
    if src is None:
        raise ValueError("REGION_NOT_FOUND: 动画片段 %r 不存在" % clip)
    arm.animation_data_create()
    arm.animation_data.action = src
    frames = list(range(int(frame_start), int(frame_end) + 1))
    before = bu.def_bone_positions(arm, frames)
    bu.activate(arm)
    bpy.ops.object.mode_set(mode="POSE")
    try:
        bpy.ops.pose.select_all(action="DESELECT")
        n_def = 0
        for b in arm.data.bones:
            _select_bone(arm, b.name, b.use_deform)
            n_def += int(b.use_deform)
        kw, ignored = bu.supported_kwargs(bpy.ops.nla.bake, dict(frame_start=int(frame_start), frame_end=int(frame_end), step=1, only_selected=True,
                                                               visual_keying=True, clear_constraints=False, clear_parents=False,
                                                               use_current_action=False, bake_types={"POSE"}))
        result = bpy.ops.nla.bake(**kw)
    finally:
        bpy.ops.object.mode_set(mode="OBJECT")
    baked = arm.animation_data.action
    rec = {"op": "build", "step": "bake_to_def", "clip": clip, "def_bones": n_def, "operator_result": sorted(result), "ignored_params": ignored}
    if baked is None or baked == src:
        rec["warning"] = "烘焙没有生成新的 Action：按所用版本文档核对 nla.bake 的参数后重做"
        rec["ok"] = False
        return rec
    for k in ("loop", "root_motion", "fps"):
        if k in src.keys():
            baked[k] = src[k]
    src.name = clip + "_ctrl"
    baked.name = clip
    baked.use_fake_user = True
    with bu.def_constraints_muted(arm):
        after = bu.def_bone_positions(arm, frames)
    err = max(float(np.abs(after[n] - before[n]).max()) for n in before) / L
    tol = P("rig_anim", "roundtrip_err_max")
    rec.update(ok=err <= tol, baked_action=baked.name, control_action=src.name, bake_max_err_L=err, tol_L=tol,
               note="烘焙片段只在停用 DEF 骨约束时才按关键帧播放：检查、次级运动烘焙与导出都在 bl_util.def_constraints_muted 之内进行")
    return rec


def check_loop(arm_name, frame_start, frame_end, L, tol_L=None, baked=True):
    """循环连续性：首帧与末帧各 DEF 骨头部世界位置之差（扣除根运动位移后）不超过容差。返回 {"max_err_L", "motion_L", "ok"}。
    baked 为真（缺省）时在停用 DEF 骨约束的状态下检查当前（已烘焙的）片段；检查控制器动画时传 False。
    同时返回片段内的最大位移 motion_L：为 0 说明片段没有驱动 DEF 骨（常见原因是约束覆盖了关键帧），此时 ok=False。"""
    bu.need_bpy()
    arm = bu.obj(arm_name)
    frames = list(range(int(frame_start), int(frame_end) + 1))
    if baked:
        with bu.def_constraints_muted(arm):
            pos = bu.def_bone_positions(arm, frames)
    else:
        pos = bu.def_bone_positions(arm, frames)
    a = {n: v[0] for n, v in pos.items()}
    b = {n: v[-1] for n, v in pos.items()}
    motion = max(float(np.abs(v - v[0]).max()) for v in pos.values()) / L if pos else 0.0
    names = sorted(a)
    if not names:
        raise ValueError("INPUT_ERROR: 骨架没有 DEF 骨")
    roots = [n for n in names if arm.data.bones[n].parent is None]
    shift = b[roots[0]] - a[roots[0]] if roots else np.zeros(3)
    worst = max(float(np.linalg.norm(b[n] - a[n] - shift)) for n in names) / L
    tol = P("rig_anim", "loop_close_pos_max") if tol_L is None else tol_L
    return {"op": "gate_eval", "step": "loop_closure", "max_err_L": worst, "motion_L": motion, "tol_L": tol, "ok": worst <= tol and motion > 0}
