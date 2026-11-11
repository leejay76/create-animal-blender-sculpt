#!/usr/bin/env python3
"""bl_util.py —— Blender 侧生成脚本的公共读写函数（依赖 bpy；被 bl_blockout、bl_fusion、bl_sculpt、bl_coverings、bl_rig、bl_anim、
bl_materials、bl_lod 导入，不单独运行）。

适用版本：Blender 3.0 及以上。未在 Blender 中运行验证。只使用网格数据块的批量读写接口与对象、集合的基本接口。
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
