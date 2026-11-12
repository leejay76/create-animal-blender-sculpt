#!/usr/bin/env python3
"""bl_secondary.py —— 次级运动：把弹簧骨链模拟烘焙为 DEF 骨关键帧，或输出引擎侧弹簧骨配置（依赖 bpy；模拟在 spring_sim.py，已在无 Blender 环境自检）。

两种方案二选一并写入交付说明（细则 07 §6.7、references/deliverables.md §4）：
  bake_chain            Blender 内模拟后烘焙：逐帧读取链根的父骨变换 → spring_sim 模拟 → 逐帧把各段骨对准模拟方向并打旋转关键帧。
                        循环片段先预热到首尾闭合。必须在主体动画（bl_anim）已烘焙到 DEF 骨之后执行。
  write_engine_config   引擎侧弹簧骨：输出配置数据文件，随交付说明提供。
规格文件 rig.secondary_motion.items：[{"chain":[骨名，由根到梢], "stiffness","damping","gravity_scale","substeps","limit_deg","collision":[…]}]。
适用版本：Blender 3.0 及以上。运行验证范围见 references/blender-implementation.md §9。逐骨设置姿态矩阵后须刷新依赖图再处理子骨；本脚本按链的顺序逐骨刷新，并在结尾回读段方向与模拟方向的夹角。
"""
import json
import math

import numpy as np

import bl_util as bu
import spring_sim as ss

bpy = bu.bpy
GRAVITY = 9.81


def bake_chain(arm_name, item, frame_start, frame_end, loop=False, unit_scale=1.0):
    """item：规格中的一条骨链。unit_scale：场景 1 单位对应的米数（重力换算用）。返回记录：闭合误差（循环时）、回读的最大方向偏差（度）。"""
    bu.need_bpy()
    from mathutils import Matrix, Vector
    arm = bu.obj(arm_name)
    chain = item["chain"]
    if len(chain) < 2:
        raise ValueError("INPUT_ERROR: 骨链至少 2 根骨")
    miss = [b for b in chain if b not in arm.pose.bones]
    if miss:
        raise ValueError("REGION_NOT_FOUND: 骨不存在 %s" % miss)
    for a, b in zip(chain, chain[1:]):
        if arm.data.bones[b].parent is None or arm.data.bones[b].parent.name != a:
            raise ValueError("INPUT_ERROR: 骨 %r 的父骨不是 %r；骨链须由根到梢依次相连" % (b, a))
    parent = arm.data.bones[chain[0]].parent
    if parent is None:
        raise ValueError("INPUT_ERROR: 链根 %r 没有父骨（次级骨链须挂在主体骨上）" % chain[0])
    scene = bpy.context.scene
    fps = scene.render.fps
    MW = np.array(arm.matrix_world)
    # 链各关节在父骨静止坐标系中的位置
    Pm = np.array(parent.matrix_local)
    Pi = np.linalg.inv(Pm)
    joints = [np.array(arm.data.bones[chain[0]].head_local)] + [np.array(arm.data.bones[b].tail_local) for b in chain]
    rest_local = np.array([Pi[:3, :3] @ j + Pi[:3, 3] for j in joints])
    frames = list(range(int(frame_start), int(frame_end) + 1))
    cur = scene.frame_current
    roots = []
    with bu.def_constraints_muted(arm):          # 读取已烘焙片段中父骨的运动
        for f in frames:
            scene.frame_set(f)
            M = MW @ np.array(arm.pose.bones[parent.name].matrix)
            roots.append((M[:3, :3].copy(), M[:3, 3].copy()))
    g = (0.0, 0.0, -GRAVITY / unit_scale * float(item.get("gravity_scale", 1.0)))
    sub = int(item.get("substeps", 4))
    if loop:
        base_t = roots[0][1]
        loop_roots = roots[:-1] if np.allclose(roots[0][0], roots[-1][0], atol=1e-4) else roots
        pos, info = ss.simulate_loop(rest_local, loop_roots, float(item["stiffness"]), float(item["damping"]), g, fps, sub)
        if len(loop_roots) != len(roots):
            pos = np.vstack([pos, pos[:1] + (roots[-1][1] - base_t)])       # 末帧 = 首帧（带根运动时加上根位移）
    else:
        pos, _ = ss.simulate_chain(rest_local, roots, float(item["stiffness"]), float(item["damping"]), g, fps, sub)
        info = {"converged": True, "closure_error": None, "cycles": 1}
    MWi = np.linalg.inv(MW)
    worst = 0.0
    for fi, f in enumerate(frames):
        scene.frame_set(f)
        for bi, b in enumerate(chain):
            pb = arm.pose.bones[b]
            head = MWi[:3, :3] @ pos[fi, bi] + MWi[:3, 3]
            tail = MWi[:3, :3] @ pos[fi, bi + 1] + MWi[:3, 3]
            y = Vector(tail - head).normalized()
            cur_m = pb.matrix.copy()
            q = Vector(cur_m.col[1][:3]).rotation_difference(y)          # 从当前骨轴到目标方向的最小旋转，保留扭转
            R = (q.to_matrix() @ cur_m.to_3x3())
            new = R.to_4x4()
            new.translation = cur_m.translation
            pb.matrix = new
            bpy.context.view_layer.update()                             # 子骨依赖父骨的新姿态：逐骨刷新
            path = "rotation_quaternion" if pb.rotation_mode == "QUATERNION" else "rotation_euler"
            pb.keyframe_insert(data_path=path, frame=f)
            got = Vector(pb.matrix.col[1][:3]).normalized()
            worst = max(worst, math.degrees(got.angle(y)) if got.length > 0 else 180.0)
    scene.frame_set(cur)
    return {"op": "build", "step": "secondary_bake", "chain": list(chain), "frames": [frames[0], frames[-1]], "loop": bool(loop),
            "sim": info, "max_direction_error_deg": worst, "ok": worst < 1.0 and info["converged"],
            "note": "方向偏差偏大说明限位约束或其他约束在覆盖烘焙结果；未收敛时加大阻尼或刚度后重做。烘焙后重跑 A1 校验与压力姿势穿插检查"}


def write_engine_config(items, path):
    """引擎侧弹簧骨方案：把配置数据写成 JSON 文件。"""
    cfg = ss.engine_config(items)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(cfg, f, ensure_ascii=False, indent=1)
    return {"op": "export", "step": "engine_spring_config", "file": path, "chains": len(cfg["chains"])}
