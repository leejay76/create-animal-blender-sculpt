#!/usr/bin/env python3
"""bl_util.py —— Blender 侧生成脚本的公共读写函数（依赖 bpy；被 bl_blockout、bl_fusion、bl_sculpt、bl_coverings、bl_rig、bl_anim、
bl_materials、bl_lod、bl_rig_checks、bl_pipeline 等导入，不单独运行）。

适用版本：Blender 3.0 及以上。运行验证范围见 references/blender-implementation.md §9。只使用网格数据块的批量读写接口与对象、集合的基本接口。
define_regions 按规格文件的 regions 建体区顶点组。
约定：全部生成脚本的参数来自资产规格文件；每个生成函数返回一条操作记录（dict），由调用方写入生产台账（scripts/ledger.py）。
"""
import numpy as np

try:
    import bpy
    HAVE_BPY = True
except ImportError:
    bpy = None
    HAVE_BPY = False

import metrics_mesh as mm


def need_bpy():
    if not HAVE_BPY:
        raise RuntimeError("本函数须在 Blender 内运行")


def obj(name):
    o = bpy.data.objects.get(name)
    if o is None:
        raise ValueError("REGION_NOT_FOUND: 对象 %r 不存在" % name)
    return o


def object_mode():
    if bpy.context.mode != "OBJECT":
        bpy.ops.object.mode_set(mode="OBJECT")


def collection(name, parent=None):
    """取得或新建集合并链接到场景（或 parent）下。"""
    c = bpy.data.collections.get(name)
    if c is None:
        c = bpy.data.collections.new(name)
        (parent or bpy.context.scene.collection).children.link(c)
    return c


def activate(o, select_only=True):
    object_mode()
    if select_only:
        bpy.ops.object.select_all(action="DESELECT")
    o.select_set(True)
    bpy.context.view_layer.objects.active = o


def new_mesh_object(name, V, faces, coll_name=None, uvs=None, replace=True):
    """由顶点数组与面列表（每面为顶点索引序列，可混合三角与四边）建网格对象。uvs：与面角一一对应的 (角数, 2) 数组。"""
    old = bpy.data.objects.get(name)
    if old is not None:
        if not replace:
            raise ValueError("INPUT_ERROR: 对象 %r 已存在" % name)
        data = old.data
        bpy.data.objects.remove(old, do_unlink=True)
        if data is not None and data.users == 0:
            bpy.data.meshes.remove(data)
    me = bpy.data.meshes.new(name)
    me.from_pydata([tuple(map(float, v)) for v in np.asarray(V)], [], [tuple(int(i) for i in f) for f in faces])
    me.update(calc_edges=True)
    if uvs is not None:
        layer = me.uv_layers.new(name="UVMap")
        flat = np.asarray(uvs, dtype=np.float32).reshape(-1)
        if len(flat) != len(layer.data) * 2:
            raise ValueError("INPUT_ERROR: UV 数量与面角数量不一致")
        layer.data.foreach_set("uv", flat)
    o = bpy.data.objects.new(name, me)
    (collection(coll_name) if coll_name else bpy.context.scene.collection).objects.link(o)
    return o


def get_vertices(o, world=False):
    V = np.empty(len(o.data.vertices) * 3, dtype=np.float64)
    o.data.vertices.foreach_get("co", V)
    V = V.reshape(-1, 3)
    if world:
        M = np.array(o.matrix_world)
        V = V @ M[:3, :3].T + M[:3, 3]
    return V


def set_vertices(o, V):
    """写回局部坐标顶点并刷新。"""
    V = np.asarray(V, dtype=np.float64)
    if V.shape != (len(o.data.vertices), 3):
        raise ValueError("INPUT_ERROR: 顶点数组形状与网格不一致")
    o.data.vertices.foreach_set("co", V.reshape(-1))
    o.data.update()
    bpy.context.view_layer.update()


def get_triangles(o):
    me = o.data
    me.calc_loop_triangles()
    F = np.empty(len(me.loop_triangles) * 3, dtype=np.int64)
    me.loop_triangles.foreach_get("vertices", F)
    return F.reshape(-1, 3)


def base_arrays(o):
    """原始网格（不含修改器）的 (V 局部坐标, F 三角面, N 顶点法线)。"""
    V = get_vertices(o)
    F = get_triangles(o)
    return V, F, mm.vertex_normals(V, F)


def group_weights(o, group_name):
    """顶点组权重数组（不在组内的顶点为 0）。group_name 为 None 时返回全 1。顶点组不存在时报错，不静默替换。"""
    n = len(o.data.vertices)
    if group_name is None:
        return np.ones(n)
    vg = o.vertex_groups.get(group_name)
    if vg is None:
        raise ValueError("REGION_NOT_FOUND: 对象 %r 没有顶点组 %r" % (o.name, group_name))
    w = np.zeros(n)
    gi = vg.index
    for v in o.data.vertices:
        for g in v.groups:
            if g.group == gi:
                w[v.index] = g.weight
    return w


def set_group_weights(o, group_name, w, threshold=0.0):
    vg = o.vertex_groups.get(group_name) or o.vertex_groups.new(name=group_name)
    vg.remove(list(range(len(o.data.vertices))))
    for i, x in enumerate(np.asarray(w, dtype=np.float64)):
        if x > threshold:
            vg.add([i], float(x), "REPLACE")
    return vg


def define_regions(regions):
    """按规则建立体区顶点组（覆盖层铺设范围、雕刻掩膜、权重白名单、减面保护等都用它）。regions（规格文件 regions）：
    [{"name": 顶点组名, "object": 对象名, "all_of": [规则…], "any_of": [规则…], "none_of": [规则…]}]，三组规则分别按“全部满足”“满足其一”“都不满足”组合，
    至少给出 all_of 或 any_of 之一。规则（世界坐标）：
      {"box": [[xmin, ymin, zmin], [xmax, ymax, zmax]]}、{"sphere": {"center": […], "radius": r}}、
      {"halfspace": {"point": […], "normal": […]}}（位于 normal 一侧）、{"bones": [骨名…], "min_weight": 0.5}（这些骨的权重和不小于给定值；对象须已绑定）、
      {"group": 已有顶点组名}。
    返回每个体区的顶点数；顶点数为 0 的体区使 ok 为假（规则写错或坐标系不对）。"""
    need_bpy()

    def test(o, V, rule):
        if "box" in rule:
            lo, hi = np.asarray(rule["box"][0], dtype=float), np.asarray(rule["box"][1], dtype=float)
            return ((V >= lo) & (V <= hi)).all(axis=1)
        if "sphere" in rule:
            return np.linalg.norm(V - np.asarray(rule["sphere"]["center"], dtype=float), axis=1) <= float(rule["sphere"]["radius"])
        if "halfspace" in rule:
            return (V - np.asarray(rule["halfspace"]["point"], dtype=float)) @ np.asarray(rule["halfspace"]["normal"], dtype=float) >= 0.0
        if "bones" in rule:
            w = np.zeros(len(V))
            for b in rule["bones"]:
                w += group_weights(o, b)
            return w >= float(rule.get("min_weight", 0.5))
        if "group" in rule:
            return group_weights(o, rule["group"]) > 0.5
        raise ValueError("INPUT_ERROR: 未知的体区规则 %r" % sorted(rule))

    out, ok = [], True
    for r in regions:
        o = obj(r["object"])
        V = get_vertices(o, world=True)
        if not r.get("all_of") and not r.get("any_of"):
            raise ValueError("INPUT_ERROR: 体区 %r 须给出 all_of 或 any_of" % r.get("name"))
        m = np.ones(len(V), dtype=bool)
        for rule in r.get("all_of", []):
            m &= test(o, V, rule)
        if r.get("any_of"):
            a = np.zeros(len(V), dtype=bool)
            for rule in r["any_of"]:
                a |= test(o, V, rule)
            m &= a
        for rule in r.get("none_of", []):
            m &= ~test(o, V, rule)
        set_group_weights(o, r["name"], m.astype(float))
        out.append({"name": r["name"], "object": o.name, "vertices": int(m.sum()), "fraction": float(m.mean())})
        ok = ok and bool(m.any())
    return {"op": "build", "step": "define_regions", "regions": out, "ok": ok}


def polygon_health(o, evaluated=False):
    """多边形网格的健康检查：边的流形性与绕向一致性按多边形的边统计（四边面与多边面的三角化对角线不是网格边，不参与统计），
    体积、连通分量、退化面与重合顶点按三角化结果统计。返回与 metrics_mesh.mesh_health 同名的字段。
    evaluated 为真时检查评估后的网格（含修改器与当前姿态），用于带修改器的对象。"""
    eo = o.evaluated_get(bpy.context.evaluated_depsgraph_get()) if evaluated else None
    me = eo.to_mesh() if evaluated else o.data
    try:
        me.calc_loop_triangles()
        V = np.empty(len(me.vertices) * 3, dtype=np.float64)
        me.vertices.foreach_get("co", V)
        M = np.array(o.matrix_world)
        V = V.reshape(-1, 3) @ M[:3, :3].T + M[:3, 3]
        F = np.empty(len(me.loop_triangles) * 3, dtype=np.int64)
        me.loop_triangles.foreach_get("vertices", F)
        h = dict(mm.mesh_health(V, F.reshape(-1, 3)))
        count, directed = {}, {}
        ngons = 0
        for p in me.polygons:
            vs = list(p.vertices)
            ngons += 1 if len(vs) > 4 else 0
            for a, b in zip(vs, vs[1:] + vs[:1]):
                k = (min(a, b), max(a, b))
                count[k] = count.get(k, 0) + 1
                directed[(a, b)] = directed.get((a, b), 0) + 1
    finally:
        if evaluated:
            eo.to_mesh_clear()
    h["boundary_edges"] = sum(1 for c in count.values() if c == 1)
    h["nonmanifold_edges"] = sum(1 for c in count.values() if c > 2)
    h["inconsistent_edges"] = sum(1 for (a, b), c in directed.items() if c > 1 or (count[(min(a, b), max(a, b))] == 2 and (b, a) not in directed))
    h["ngons"] = ngons
    h["watertight"] = bool(h["boundary_edges"] == 0 and h["nonmanifold_edges"] == 0 and h["inconsistent_edges"] == 0
                           and h["degenerate_faces"] == 0 and h["duplicate_vertices"] == 0)
    return h


class def_constraints_muted:
    """上下文管理器：暂时停用 DEF 骨上的全部约束。播放、检查或导出“已烘焙到 DEF 骨”的动画时必须停用，
    否则 IK 等约束会覆盖烘焙出的关键帧，DEF 骨仍跟随（静止的）控制骨。"""

    def __init__(self, arm):
        self.arm, self.prev = arm, []

    def __enter__(self):
        for pb in self.arm.pose.bones:
            if self.arm.data.bones[pb.name].use_deform:
                for c in pb.constraints:
                    attr = "enabled" if hasattr(c, "enabled") else "mute"
                    self.prev.append((c, attr, getattr(c, attr)))
                    setattr(c, attr, False if attr == "enabled" else True)
        bpy.context.view_layer.update()
        return self

    def __exit__(self, *exc):
        for c, attr, v in self.prev:
            setattr(c, attr, v)
        bpy.context.view_layer.update()
        return False


def def_bone_positions(arm, frames):
    """各帧 DEF 骨头部的世界位置：{骨名: (帧数, 3)}。"""
    scene = bpy.context.scene
    cur = scene.frame_current
    names = [b.name for b in arm.data.bones if b.use_deform]
    out = {n: [] for n in names}
    for f in frames:
        scene.frame_set(int(f))
        for n in names:
            out[n].append(np.array(arm.matrix_world @ arm.pose.bones[n].head))
    scene.frame_set(cur)
    return {k: np.array(v) for k, v in out.items()}


def supported_kwargs(op, kwargs):
    """只保留算子在所用版本实际支持的参数；返回 (可用参数, 被忽略的参数名)。被忽略的参数必须写入记录并按该版本文档核对。"""
    props = set(op.get_rna_type().properties.keys())
    return {k: v for k, v in kwargs.items() if k in props}, sorted(k for k in kwargs if k not in props)


def apply_modifier(o, mod_name):
    activate(o)
    bpy.ops.object.modifier_apply(modifier=mod_name)


def tri_count(o, evaluated=True):
    deps = bpy.context.evaluated_depsgraph_get()
    eo = o.evaluated_get(deps) if evaluated else o
    me = eo.to_mesh()
    try:
        me.calc_loop_triangles()
        return len(me.loop_triangles)
    finally:
        eo.to_mesh_clear()
