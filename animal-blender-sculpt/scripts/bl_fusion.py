#!/usr/bin/env python3
"""bl_fusion.py —— 阶段 S4F 融合与焊接：把有机肌肉体积的制作单元融合为单一皮肤流形，并做四边形重拓扑与细节回贴（依赖 bpy）。

流程（细则 02 §7.6、§15）：fuse 合并副本、体素重网格并清理退化面（clean_mesh）→ smooth_band 在登记的交界带内做不缩体积的平滑 → retopo_quads 四边形重网格（算子未完成、四边面占比不足或不闭合时 ok 为假）
→ shrinkwrap_to 把重拓扑网格贴回融合高模 → add_multires 建立雕刻用的多级细分。每一步返回操作记录；水密性按多边形的边统计（bl_util.polygon_health）。
体素尺寸、目标面数、细分级别来自规格文件（由最小特征尺寸与面数预算推出），本脚本不设资产数值，也不提供比规格更粗的缺省。
刚性角质件、薄壳张力膜、簇状与样条构件不参与融合（细则 02 §4.4），不要传入。原制作单元保留不动，融合在其副本上进行。
适用版本：Blender 3.0 及以上。运行验证范围见 references/blender-implementation.md §9。算子参数按所用版本检测，被忽略的参数写入记录。
用法（Blender 内）：
  import bl_fusion as bf
  bf.fuse(["BODY_head", "BODY_neck", …], "BODY_skin_high", voxel_size=规格值)
  bf.smooth_band("BODY_skin_high", centers=[…], radius=…, iterations=…)
  bf.retopo_quads("BODY_skin_high", "BODY_skin", target_faces=规格值)
  bf.shrinkwrap_to("BODY_skin", "BODY_skin_high"); bf.add_multires("BODY_skin", levels=规格值)
"""
import numpy as np

import bl_util as bu
import gen_math as gm
import metrics_mesh as mm

bpy = bu.bpy


def _health(o):
    return bu.polygon_health(o)


def clean_mesh(o, merge_dist=None):
    """清理退化面与重合顶点（体素重网格与布尔之后常见），使网格满足水密与四边形重网格的前提。merge_dist 缺省取包围盒对角线的百万分之一。"""
    import bmesh
    V = bu.get_vertices(o)
    d = float(np.linalg.norm(V.max(axis=0) - V.min(axis=0))) * 1e-6 if merge_dist is None else float(merge_dist)
    bm = bmesh.new()
    bm.from_mesh(o.data)
    n0 = len(bm.faces)
    bmesh.ops.remove_doubles(bm, verts=bm.verts[:], dist=d)
    bmesh.ops.dissolve_degenerate(bm, edges=bm.edges[:], dist=d)
    bmesh.ops.recalc_face_normals(bm, faces=bm.faces[:])
    bm.to_mesh(o.data)
    n1 = len(bm.faces)
    bm.free()
    o.data.update()
    return {"faces_before": n0, "faces_after": n1, "merge_dist": d}


def fuse(part_names, out_name, voxel_size, collection="FUSED"):
    """合并各制作单元的副本并做体素重网格，得到单一封闭表面。voxel_size 为世界长度，必须显式给出。"""
    bu.need_bpy()
    if not part_names:
        raise ValueError("INPUT_ERROR: 没有要融合的制作单元")
    if voxel_size is None or voxel_size <= 0:
        raise ValueError("INPUT_ERROR: 须给出正的 voxel_size（由规格的最小特征尺寸决定）")
    Vs, Fs, off = [], [], 0
    for n in part_names:
        o = bu.obj(n)
        if not n.startswith("BODY_"):
            raise ValueError("INPUT_ERROR: %r 不是有机皮肤制作单元（BODY_ 前缀），不参与融合" % n)
        V = bu.get_vertices(o, world=True)
        F = bu.get_triangles(o)
        Vs.append(V); Fs.append(F + off); off += len(V)
    o = bu.new_mesh_object(out_name, np.vstack(Vs), [tuple(f) for f in np.vstack(Fs)], collection)
    mod = o.modifiers.new("fuse_voxel", "REMESH")
    mod.mode = "VOXEL"
    mod.voxel_size = float(voxel_size)
    if hasattr(mod, "use_smooth_shade"):
        mod.use_smooth_shade = True
    bu.apply_modifier(o, mod.name)
    cleaned = clean_mesh(o)
    h = _health(o)
    return {"op": "fit", "step": "fuse", "object": o.name, "parts": list(part_names), "voxel_size": float(voxel_size), "cleanup": cleaned,
            "triangles": int(len(bu.get_triangles(o))), "health": h,
            "ok": bool(h["watertight"] and h["components"] == 1)}


def smooth_band(obj_name, centers, radius, iterations, lamb=0.5, nu=0.5):
    """只在交界带内做 Taubin 平滑（不缩体积）：centers 为交界处的世界坐标点列，radius 为带半宽。带外顶点逐位不变。"""
    bu.need_bpy()
    o = bu.obj(obj_name)
    V, F, _ = bu.base_arrays(o)
    M = np.array(o.matrix_world)
    Vw = V @ M[:3, :3].T + M[:3, 3]
    w = np.zeros(len(V))
    for c in centers:
        w = np.maximum(w, gm.falloff(np.linalg.norm(Vw - np.asarray(c, dtype=float), axis=1), radius))
    S = mm.taubin_smooth(V, F, int(iterations), lamb, nu)
    out = V.copy()
    sel = w > 0
    out[sel] = V[sel] + w[sel][:, None] * (S[sel] - V[sel])
    bu.set_vertices(o, out)
    return {"op": "repair", "step": "smooth_band", "object": o.name, "affected_vertices": int(sel.sum()),
            "max_move": float(np.linalg.norm(out - V, axis=1).max()), "outside_unchanged": bool(np.array_equal(out[~sel], V[~sel]))}


def retopo_quads(high_name, out_name, target_faces, use_symmetry=True, collection="FUSED"):
    """四边形重网格作为拓扑初稿（副本上进行）。关节边环、眼口环线、极点位置随后按细则 02 §6、07 §4.4 修正并用 bl_checks.check_topology_numbers 验收。"""
    bu.need_bpy()
    if not target_faces or target_faces <= 0:
        raise ValueError("INPUT_ERROR: 须给出正的 target_faces（由面数预算决定）")
    src = bu.obj(high_name)
    o = bu.new_mesh_object(out_name, bu.get_vertices(src, world=True), [tuple(f) for f in bu.get_triangles(src)], collection)
    bu.activate(o)
    kw, ignored = bu.supported_kwargs(bpy.ops.object.quadriflow_remesh, dict(
        mode="FACES", target_faces=int(target_faces), use_mesh_symmetry=bool(use_symmetry), use_preserve_sharp=False,
        use_preserve_boundary=False, smooth_normals=True))
    result = bpy.ops.object.quadriflow_remesh(**kw)
    me = o.data
    quads = sum(1 for p in me.polygons if len(p.vertices) == 4)
    ratio = quads / max(len(me.polygons), 1)
    h = _health(o)
    ok = bool("FINISHED" in result and ratio > 0.9 and h["boundary_edges"] == 0 and h["nonmanifold_edges"] == 0 and h["components"] == 1)
    rec = {"op": "fit", "step": "retopo_quads", "object": o.name, "operator_result": sorted(result), "ignored_params": ignored,
           "faces": len(me.polygons), "target_faces": int(target_faces), "quad_ratio": ratio, "health": h, "ok": ok}
    if not ok:
        rec["note"] = "重网格未完成或结果不是封闭四边形网格：输入须为流形且法向一致（先对高模运行 clean_mesh 并确认水密），再重做"
    return rec


def shrinkwrap_to(low_name, high_name, apply=True):
    """把重拓扑网格贴回高模表面（最近表面点）。"""
    bu.need_bpy()
    o, hi = bu.obj(low_name), bu.obj(high_name)
    before = bu.get_vertices(o)
    mod = o.modifiers.new("fit_shrinkwrap", "SHRINKWRAP")
    mod.target = hi
    mod.wrap_method = "NEAREST_SURFACEPOINT"
    if apply:
        bu.apply_modifier(o, mod.name)
    after = bu.get_vertices(o)
    return {"op": "fit", "step": "shrinkwrap", "object": o.name, "target": hi.name, "applied": bool(apply),
            "max_move": float(np.linalg.norm(after - before, axis=1).max()) if apply else None}


def add_multires(obj_name, levels):
    """建立多级细分载体。levels 来自规格文件（由最小细节尺寸推出），不得低于规格。返回实际达到的级别。"""
    bu.need_bpy()
    if levels is None or int(levels) < 1:
        raise ValueError("INPUT_ERROR: 须给出不小于 1 的细分级别")
    o = bu.obj(obj_name)
    mod = o.modifiers.get("Multires") or o.modifiers.new("Multires", "MULTIRES")
    bu.activate(o)
    for _ in range(int(levels) - mod.total_levels):
        bpy.ops.object.multires_subdivide(modifier=mod.name, mode="CATMULL_CLARK")
    reached = mod.total_levels
    rec = {"op": "sculpt", "step": "add_multires", "object": o.name, "requested_levels": int(levels), "total_levels": int(reached)}
    if reached < int(levels):
        rec["warning"] = "未达到规格的细分级别：按 references/gpu-plugins-environment.md §4 处理内存后重试，不得以较低级别继续"
    return rec
