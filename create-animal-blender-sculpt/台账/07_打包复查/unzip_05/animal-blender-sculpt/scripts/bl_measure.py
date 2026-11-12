#!/usr/bin/env python3
"""bl_measure.py —— 测量工具箱（细则 07 §10.1）：AI 只调用，不估算；输出写入规格文件，不得手填。

在 Blender 内使用（依赖 bpy、bmesh、mathutils）：import bl_measure as bm
适用版本：Blender 3.0 及以上。运行验证范围见 references/blender-implementation.md §9。
“区域”用对象名加顶点组名表示：region = (object_name, vertex_group_name 或 None 表示整个对象)。
函数：region_bbox、section_centroid、limb_centerline、raycast_inward、geodesic_dist、min_distance、bvh_overlap、
      section_area、edge_stretch、footfall_events、roundtrip_diff，以及 mesh_arrays（取评估后网格的 numpy 数组）。
"""
import heapq
import math

import numpy as np

try:
    import bmesh
    import bpy
    from mathutils import Vector
    from mathutils.bvhtree import BVHTree
    HAVE_BPY = True
except ImportError:
    HAVE_BPY = False

import metrics_mesh as mm


def _obj(name):
    o = bpy.data.objects.get(name)
    if o is None:
        raise ValueError("REGION_NOT_FOUND: 对象 %r 不存在" % name)
    return o


def mesh_arrays(obj, world=True, evaluated=True):
    """返回 (V, F)：评估后（含修改器与当前姿态）网格的顶点 (N,3) 与三角面 (M,3)，世界坐标。"""
    obj = _obj(obj) if isinstance(obj, str) else obj
    deps = bpy.context.evaluated_depsgraph_get()
    eo = obj.evaluated_get(deps) if evaluated else obj
    me = eo.to_mesh()
    try:
        me.calc_loop_triangles()
        V = np.empty(len(me.vertices) * 3, dtype=np.float64)
        me.vertices.foreach_get("co", V)
        V = V.reshape(-1, 3)
        F = np.empty(len(me.loop_triangles) * 3, dtype=np.int64)
        me.loop_triangles.foreach_get("vertices", F)
        F = F.reshape(-1, 3)
    finally:
        eo.to_mesh_clear()
    if world:
        M = np.array(obj.matrix_world)
        V = V @ M[:3, :3].T + M[:3, 3]
    return V, F


def region_vertex_indices(region):
    """区域内的顶点索引。顶点组不存在时报 REGION_NOT_FOUND，不做静默替换。"""
    name, group = region
    obj = _obj(name)
    if group is None:
        return np.arange(len(obj.data.vertices))
    vg = obj.vertex_groups.get(group)
    if vg is None:
        raise ValueError("REGION_NOT_FOUND: 对象 %r 没有顶点组 %r" % (name, group))
    gi = vg.index
    return np.array([v.index for v in obj.data.vertices if any(g.group == gi and g.weight > 0.5 for g in v.groups)], dtype=np.int64)


def _region_mesh(region):
    V, F = mesh_arrays(region[0])
    idx = region_vertex_indices(region)
    if region[1] is not None and len(V) != len(_obj(region[0]).data.vertices):
        raise ValueError("INPUT_ERROR: 对象 %r 的修改器改变了顶点数，顶点组索引与评估后网格不对应；先应用这些修改器或在其副本上测量" % region[0])
    keep = np.zeros(len(V), dtype=bool)
    keep[idx] = True
    return V, F[keep[F].all(axis=1)], idx


def region_bbox(region):
    """区域包围盒 → 体长、肩高、肢长。返回 {"min": [...], "max": [...], "size": [...]}（世界坐标）。"""
    V, _, idx = _region_mesh(region)
    if len(idx) == 0:
        raise ValueError("REGION_NOT_FOUND: 区域 %r 为空" % (region,))
    lo, hi = V[idx].min(axis=0), V[idx].max(axis=0)
    return {"min": lo.tolist(), "max": hi.tolist(), "size": (hi - lo).tolist()}


def section_centroid(region, plane_origin, plane_normal):
    """横截面质心 → 肢体中线、关节中心。无截面返回 None。"""
    V, F, _ = _region_mesh(region)
    loops = mm.section_loops(V, F, plane_origin, plane_normal)
    if not loops:
        return None
    loop = min(loops, key=lambda p: np.linalg.norm(p.mean(0) - np.asarray(plane_origin, dtype=float)))
    seg = np.linalg.norm(np.roll(loop, -1, axis=0) - loop, axis=1)
    mid = (np.roll(loop, -1, axis=0) + loop) / 2.0
    return (mid * seg[:, None]).sum(axis=0) / max(seg.sum(), 1e-20)


def limb_centerline(region, start, end, step):
    """肢体中线折线：沿 start→end 每隔 step 做垂直截面取质心。返回 (K,3) 数组。"""
    a, b = np.asarray(start, dtype=float), np.asarray(end, dtype=float)
    axis = b - a
    length = float(np.linalg.norm(axis))
    if length <= 0 or step <= 0:
        raise ValueError("INPUT_ERROR: start 与 end 重合或 step 非正")
    n = axis / length
    pts = []
    for t in np.arange(0.0, length + 1e-9, step):
        c = section_centroid(region, a + n * t, n)
        if c is not None:
            pts.append(c)
    return np.array(pts)


def _bvh(obj):
    obj = _obj(obj) if isinstance(obj, str) else obj
    deps = bpy.context.evaluated_depsgraph_get()
    return BVHTree.FromObject(obj, deps), obj


def raycast_inward(obj_name, point, direction, max_dist=1e9):
    """体表到体内的偏移；检查骨在体内。从世界点 point 沿 direction 投射，返回 (命中点, 距离) 或 (None, None)。"""
    tree, obj = _bvh(obj_name)
    inv = obj.matrix_world.inverted()
    o = inv @ Vector(point)
    d = (inv.to_3x3() @ Vector(direction)).normalized()
    loc, _nor, _idx, dist = tree.ray_cast(o, d, max_dist)
    if loc is None:
        return None, None
    return np.array(obj.matrix_world @ loc), float((obj.matrix_world @ loc - Vector(point)).length)


def point_inside(obj_name, point):
    """点是否在闭合网格内部：沿三个方向射线求交次数的奇偶多数表决。"""
    tree, obj = _bvh(obj_name)
    o = obj.matrix_world.inverted() @ Vector(point)
    votes = 0
    for d in (Vector((1, 0.013, 0.007)), Vector((0.011, 1, 0.017)), Vector((0.019, 0.005, 1))):
        hits, origin = 0, o.copy()
        for _ in range(256):
            loc, _n, _i, _dist = tree.ray_cast(origin, d.normalized())
            if loc is None:
                break
            hits += 1
            origin = loc + d.normalized() * 1e-6
        votes += hits % 2
    return votes >= 2


def signed_distance(obj_name, point):
    """点到网格表面的有符号距离：内部为负（用于 02 §16.1 零悬空判据 −δ_max ≤ Φ_host ≤ 0）。"""
    tree, obj = _bvh(obj_name)
    p_local = obj.matrix_world.inverted() @ Vector(point)
    loc, _nor, _idx, dist = tree.find_nearest(p_local)
    if loc is None:
        raise ValueError("REGION_NOT_FOUND: 宿主 %r 没有可查询的面" % obj_name)
    d = float((obj.matrix_world @ loc - Vector(point)).length)
    return -d if point_inside(obj_name, point) else d


def geodesic_dist(obj_name, v_a, v_b):
    """沿网格边的最短路径长度（Dijkstra）：过渡带宽度；散件判定（不连通返回 inf）。"""
    obj = _obj(obj_name)
    me = obj.data
    co = [obj.matrix_world @ v.co for v in me.vertices]
    adj = [[] for _ in me.vertices]
    for e in me.edges:
        a, b = e.vertices
        w = (co[a] - co[b]).length
        adj[a].append((b, w))
        adj[b].append((a, w))
    dist = {v_a: 0.0}
    heap = [(0.0, v_a)]
    while heap:
        d, u = heapq.heappop(heap)
        if u == v_b:
            return d
        if d > dist.get(u, math.inf):
            continue
        for v, w in adj[u]:
            nd = d + w
            if nd < dist.get(v, math.inf):
                dist[v] = nd
                heapq.heappush(heap, (nd, v))
    return math.inf


def min_distance(region_a, region_b):
    """两区域顶点之间的最小距离：间隙检测（07 §4.1）。"""
    Va, _, ia = _region_mesh(region_a)
    Vb, _, ib = _region_mesh(region_b)
    if len(ia) == 0 or len(ib) == 0:
        raise ValueError("REGION_NOT_FOUND: 区域为空")
    A, B = Va[ia], Vb[ib]
    best = math.inf
    for i in range(0, len(A), 1024):
        d = np.linalg.norm(A[i:i + 1024, None, :] - B[None, :, :], axis=2)
        best = min(best, float(d.min()))
    return best


def _bvh_from_arrays(V, F):
    return BVHTree.FromPolygons([Vector(v) for v in V], [tuple(int(i) for i in f) for f in F], all_triangles=True)


def bvh_overlap(region_a, region_b, exclude_a=None, exclude_b=None):
    """自穿插：两区域的 BVH 重叠三角对数。exclude_* 为登记过的根部焊接区顶点索引集合，先剔除再检测（02 §7.5）。"""
    Va, Fa, _ = _region_mesh(region_a)
    Vb, Fb, _ = _region_mesh(region_b)
    if exclude_a is not None:
        ex = np.zeros(len(Va), dtype=bool); ex[list(exclude_a)] = True
        Fa = Fa[~ex[Fa].any(axis=1)]
    if exclude_b is not None:
        ex = np.zeros(len(Vb), dtype=bool); ex[list(exclude_b)] = True
        Fb = Fb[~ex[Fb].any(axis=1)]
    if len(Fa) == 0 or len(Fb) == 0:
        return 0
    pairs = _bvh_from_arrays(Va, Fa).overlap(_bvh_from_arrays(Vb, Fb))
    if region_a == region_b:
        # 同一区域自检：剔除共享顶点的相邻三角对
        pairs = [(i, j) for i, j in pairs if i < j and not set(Fa[i]) & set(Fb[j])]
    return len(pairs)


def section_area(obj_name, origin, normal):
    """垂直骨轴切片的面积（截面面积比的分子或分母）。"""
    V, F = mesh_arrays(obj_name)
    return mm.section_area(V, F, origin, normal)


def edge_stretch(obj_name, rest_frame, posed_frame):
    """边拉伸比 = 变形后 ÷ 静止边长：在 rest_frame 与 posed_frame 两帧取评估网格比较。返回 (min, max)。"""
    scene = bpy.context.scene
    cur = scene.frame_current
    scene.frame_set(rest_frame)
    V0, F = mesh_arrays(obj_name)
    scene.frame_set(posed_frame)
    V1, _ = mesh_arrays(obj_name)
    scene.frame_set(cur)
    lo, hi, _ = mm.edge_stretch(V0, V1, F)
    return lo, hi


def footfall_events(armature_name, foot_bones, frame_start, frame_end, ground_z=0.0, height_tol=None, speed_tol=None, L=1.0, body_velocity=None):
    """触地时刻、相位、占空比：按足端骨尾端的高度与速度检测支撑相。返回每足的支撑帧区间、占空比与触地相位。
    body_velocity：原地循环（不带根运动）片段的身体世界速度向量（长度单位每帧）；给出时先把它累加到足端位置上再检测，
    使支撑相的足在世界中静止。带根运动的片段不给。"""
    arm = _obj(armature_name)
    scene = bpy.context.scene
    n = frame_end - frame_start + 1
    if n < 2:
        raise ValueError("INPUT_ERROR: 帧区间过短")
    height_tol = 0.005 * L if height_tol is None else height_tol
    cur = scene.frame_current
    pos = {b: [] for b in foot_bones}
    for f in range(frame_start, frame_end + 1):
        scene.frame_set(f)
        for b in foot_bones:
            pb = arm.pose.bones.get(b)
            if pb is None:
                raise ValueError("REGION_NOT_FOUND: 骨 %r 不存在" % b)
            p_w = np.array(arm.matrix_world @ pb.tail)
            if body_velocity is not None:
                p_w = p_w + np.asarray(body_velocity, dtype=float) * (f - frame_start)
            pos[b].append(p_w)
    scene.frame_set(cur)
    out = {}
    for b, p in pos.items():
        p = np.array(p)
        speed = np.linalg.norm(np.diff(p, axis=0, append=p[-1:]), axis=1)
        st = speed_tol if speed_tol is not None else max(0.1 * float(speed.max()), 1e-6 * L)   # 缺省：摆动相最大速度的十分之一
        stance = (p[:, 2] - ground_z <= height_tol) & (speed <= st)
        starts = [i for i in range(n) if stance[i] and not stance[i - 1]]
        slide, anchor = 0.0, None  # 足滑：每个支撑区间内相对该区间首帧的最大位移
        for i in range(n):
            if stance[i]:
                if anchor is None:
                    anchor = p[i]
                slide = max(slide, float(np.linalg.norm(p[i] - anchor)))
            else:
                anchor = None
        out[b] = {"duty_factor": float(stance.mean()), "touchdown_phase": [float(i / n) for i in starts],
                  "stance_frames": [int(frame_start + i) for i in np.nonzero(stance)[0]],
                  "max_slide": slide if stance.any() else None}
    return out


def roundtrip_diff(names_a, names_b, pos_a, pos_b, L):
    """导出往返误差：骨数与命名是否一致、对应位置的最大偏差（除以体长）。pos_* 为 {名称: (K,3) 数组}。"""
    missing = sorted(set(names_a) - set(names_b))
    extra = sorted(set(names_b) - set(names_a))
    worst = 0.0
    for k in set(pos_a) & set(pos_b):
        a, b = np.asarray(pos_a[k]), np.asarray(pos_b[k])
        if a.shape != b.shape:
            return {"same_names": False, "missing": missing, "extra": extra, "max_err_L": math.inf, "shape_mismatch": k}
        worst = max(worst, float(np.abs(a - b).max() / L))
    return {"same_names": not missing and not extra, "missing": missing, "extra": extra, "max_err_L": worst}
