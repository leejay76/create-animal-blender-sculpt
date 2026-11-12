#!/usr/bin/env python3
"""bl_fusion.py —— 阶段 S4F 融合与焊接：把有机肌肉体积的制作单元融合为单一皮肤流形，并做四边形重拓扑与细节回贴（依赖 bpy）。

流程（细则 02 §7.6、§15）：fuse 合并副本、体素重网格并清理退化面（clean_mesh）→ smooth_band 在登记的交界带内做不缩体积的平滑 → retopo_quads 四边形重网格（算子未完成、四边面占比不足或不闭合时 ok 为假；布线不顺肢体走向），
或 retopo_from_stations 由体块站位生成环线垂直于肢体轴线的全四边形网格（主体皮肤优先用它；结果须封闭、流形且无自相交，否则 ok 为假）
→ shrinkwrap_to 把重拓扑网格贴回融合高模（两种重拓扑与回贴之后都检查自相交并用局部松弛消除，消不掉时 ok 为假）→ add_multires 建立雕刻用的多级细分。每一步返回操作记录；水密性按多边形的边统计（bl_util.polygon_health）。
体素尺寸、目标面数、细分级别来自规格文件（由最小特征尺寸与面数预算推出），本脚本不设资产数值，也不提供比规格更粗的缺省。
刚性角质件、薄壳张力膜、簇状与样条构件不参与融合（细则 02 §4.4），不要传入。原制作单元保留不动，融合在其副本上进行。
适用版本：Blender 3.0 及以上。运行验证范围见 references/blender-implementation.md §9。算子参数按所用版本检测，被忽略的参数写入记录。
用法（Blender 内）：
  import bl_fusion as bf
  bf.fuse(["BODY_head", "BODY_neck", …], "BODY_skin_high", voxel_size=规格值)
  bf.smooth_band("BODY_skin_high", centers=[…], radius=…, iterations=…)
  bf.retopo_from_stations(spec["blockout"], "BODY_skin_high", "BODY_skin", target_faces=规格值, joints=spec["topology"]["joints"])
  bf.retopo_quads("BODY_skin_high", "BODY_skin", target_faces=规格值)      # 没有站位的形体（如独立的硬表面件）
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
    """四边形重网格作为拓扑初稿（副本上进行）。结果有自相交时用局部松弛加贴回高模消除（_untangle），消不掉时 ok 为假。关节边环、眼口环线、极点位置随后按细则 02 §6、07 §4.4 修正并用 bl_checks.check_topology_numbers 验收。"""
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
    hits = _untangle(o, src) if ok else None
    if hits is not None and hits["before"] > 0:
        h = _health(o)
        ok = bool(hits["after"] == 0 and h["boundary_edges"] == 0 and h["nonmanifold_edges"] == 0 and h["components"] == 1)
    rec = {"op": "fit", "step": "retopo_quads", "object": o.name, "operator_result": sorted(result), "ignored_params": ignored,
           "faces": len(me.polygons), "target_faces": int(target_faces), "quad_ratio": ratio, "health": h, "self_intersections": hits, "ok": ok}
    if not ok:
        rec["note"] = ("重网格未完成或结果不是封闭四边形网格：输入须为流形且法向一致（先对高模运行 clean_mesh 并确认水密），再重做" if hits is None or hits["after"] == 0
                       else "重网格结果有消不掉的自相交：调整目标面数后重做，或改用 retopo_from_stations")
    return rec


def _wrap_and_fix(o, hi, rounds=3):
    """贴到高模表面；若投影把相邻顶点压到同一点（出现退化面或重合顶点），把这些顶点移到其邻点的平均位置后重新贴合。返回最后的健康检查。"""
    h = None
    for _ in range(rounds + 1):
        mod = o.modifiers.new("fit_shrinkwrap", "SHRINKWRAP")
        mod.target = hi
        mod.wrap_method = "NEAREST_SURFACEPOINT"
        bu.apply_modifier(o, mod.name)
        h = bu.polygon_health(o)
        if h["degenerate_faces"] == 0 and h["duplicate_vertices"] == 0:
            break
        V = bu.get_vertices(o)
        F = bu.get_triangles(o)
        area = np.linalg.norm(np.cross(V[F[:, 1]] - V[F[:, 0]], V[F[:, 2]] - V[F[:, 0]]), axis=1)
        bad = np.unique(F[area < 1e-12 * max(float(area.max()), 1e-30) + 1e-18])
        if len(bad) == 0:
            break
        nb = {}
        for e in o.data.edges:
            a, b = e.vertices
            nb.setdefault(a, []).append(b); nb.setdefault(b, []).append(a)
        out = V.copy()
        for v in bad:
            out[v] = V[nb[int(v)]].mean(axis=0)
        bu.set_vertices(o, out)
    return h


def _self_hits(o):
    """自相交的三角对（剔除共享顶点的相邻三角）：返回 (对数, 涉及的顶点索引集合)。"""
    from mathutils import Vector
    from mathutils.bvhtree import BVHTree
    V = bu.get_vertices(o)
    F = bu.get_triangles(o)
    tree = BVHTree.FromPolygons([Vector(v) for v in V], [tuple(int(x) for x in f) for f in F])
    verts, n = set(), 0
    for i, j in tree.overlap(tree):
        if i < j and not (set(F[i]) & set(F[j])):
            n += 1
            verts.update(int(x) for x in F[i]); verts.update(int(x) for x in F[j])
    return n, verts


def _untangle(o, hi, rounds=12, rings=2, smooth_iterations=4):
    """消除贴合后的自相交（多出现在肢根分叉处）：把相交三角的顶点连同其周围 rings 圈邻点做拉普拉斯松弛，再贴回高模；重复到没有自相交或用完轮数；仍有残留时改为只松弛不贴合。
    返回 {"before", "after", "rounds", "unwrapped_rounds"}。"""
    nb = {}
    for e in o.data.edges:
        a, b = e.vertices
        nb.setdefault(a, []).append(b); nb.setdefault(b, []).append(a)
    n0, verts = _self_hits(o)
    n, used = n0, 0
    while n > 0 and used < rounds:
        sel = set(verts)
        for _ in range(rings):
            sel |= {y for x in sel for y in nb.get(x, ())}
        idx = sorted(sel)
        V = bu.get_vertices(o)
        for _ in range(smooth_iterations):
            new = V.copy()
            for v in idx:
                new[v] = 0.5 * V[v] + 0.5 * V[nb[v]].mean(axis=0)
            V = new
        bu.set_vertices(o, V)
        _wrap_and_fix(o, hi)
        n, verts = _self_hits(o)
        used += 1
    # 贴回高模会把同一处褶皱重新压出来时：只松弛相交三角自身的顶点而不再贴合，局部偏离由贴合误差如实计量
    free = 0
    while n > 0 and free < rounds:
        idx = sorted(set(verts) | {y for x in verts for y in nb.get(x, ())})
        V = bu.get_vertices(o)
        for _ in range(smooth_iterations):
            new = V.copy()
            for v in idx:
                new[v] = 0.5 * V[v] + 0.5 * V[nb[v]].mean(axis=0)
            V = new
        bu.set_vertices(o, V)
        n, verts = _self_hits(o)
        free += 1
    return {"before": n0, "after": n, "rounds": used, "unwrapped_rounds": free}


def retopo_from_stations(blockout, high_name, out_name, target_faces, joints=None, collection="FUSED", mirror_axis=0):
    """顺肢体走向的重拓扑：由体块站位建“骨架图”（gen_math.station_graph），用 Skin 修改器沿每段中心线生成横截面环，
    细分成全四边形网格后贴到融合高模上。环线垂直于各部件的中心线（躯干、颈、四肢、尾各自成管），
    joints（[{"name","center","half_width"}]，同规格文件 topology.joints）处保证有环线。极点集中在肢根、颈根、尾根的分叉处。
    blockout：规格文件 blockout 段，第一项须为躯干。target_faces：面数上限（面数预算），细分级别取不超过上限的最大值。
    Skin 修改器对站位间距与半径敏感：本函数依次试几组（间距系数、半径系数），取第一组全程无退化面、无重合顶点、封闭且流形的结果，
    贴合后在肢根分叉处出现的自相交用局部松弛加重新贴合消除（_untangle），消不掉的组合视为不成立。试过的组合写入记录；全部不成立时 ok 为假。结果仍须经 bl_parts.topology_report 与 RP 审查；眼周、口周的环线不在本函数内。"""
    bu.need_bpy()
    if not target_faces or target_faces <= 0:
        raise ValueError("INPUT_ERROR: 须给出正的 target_faces（由面数预算决定）")
    hi = bu.obj(high_name)
    tried, best = [], None
    for spacing, scale in ((1.25, 0.9), (1.0, 0.9), (1.25, 0.75), (1.0, 0.75), (1.5, 0.9), (1.5, 0.75)):
        sg = gm.station_graph(blockout, joints, spacing_factor=spacing, mirror_axis=mirror_axis)
        Vg, Rg, Eg = sg["vertices"], sg["radii"], sg["edges"]
        old = bpy.data.objects.get(out_name)
        if old is not None:
            bpy.data.objects.remove(old, do_unlink=True)
        me = bpy.data.meshes.new(out_name)
        me.from_pydata([tuple(v) for v in Vg], [tuple(int(x) for x in e) for e in Eg], [])
        me.update()
        o = bpy.data.objects.new(out_name, me)
        bu.collection(collection).objects.link(o)
        bu.activate(o)
        mod = o.modifiers.new("flow_skin", "SKIN")
        sv = me.skin_vertices[0].data
        for i, r in enumerate(Rg):
            sv[i].radius = (float(r) * scale, float(r) * scale)
            sv[i].use_root = (i == int(sg["root"]))
        mod.use_x_symmetry = (mirror_axis == 0)
        mod.use_smooth_shade = True
        bu.apply_modifier(o, mod.name)
        clean_mesh(o)
        h = bu.polygon_health(o)
        rec = {"spacing_factor": spacing, "radius_scale": scale, "graph_vertices": int(len(Vg)), "base_faces": len(o.data.polygons)}
        good = h["watertight"] and h["components"] == 1
        levels = 0
        while good and len(o.data.polygons) * 4 <= int(target_faces):
            sub = o.modifiers.new("flow_subdiv", "SUBSURF")
            sub.levels = 1
            bu.apply_modifier(o, sub.name)
            levels += 1
            h = _wrap_and_fix(o, hi)
            good = h["watertight"] and h["components"] == 1
        untangle = _untangle(o, hi) if (good and levels >= 1) else None
        if untangle is not None:
            h = bu.polygon_health(o)
            good = h["watertight"] and h["components"] == 1 and untangle["after"] == 0
            rec["self_intersections"] = untangle
        rec.update({"levels": levels, "faces": len(o.data.polygons), "clean": bool(good)})
        tried.append(rec)
        if good and levels >= 1:
            best = (rec, sg, h)
            break
    if best is None:
        note = ("面数上限不足以细分一级（基础网格细分一级后才是全四边形）：提高面数预算" if any(t["clean"] and t["levels"] == 0 for t in tried)
                else "各组间距与半径都得不到封闭、流形且无自相交的结果：检查站位（相邻部件端部须相互重叠、半径为正、中心线不自交）后重做")
        return {"op": "fit", "step": "retopo_from_stations", "object": out_name, "tried": tried, "ok": False, "note": note}
    rec, sg, h = best
    o = bu.obj(out_name)
    me = o.data
    quads = sum(1 for p in me.polygons if len(p.vertices) == 4)
    # 贴合误差：高模顶点到低模表面的距离（低模顶点都在高模表面上，反方向才反映没有覆盖到的形体）
    from mathutils import Vector
    from mathutils.bvhtree import BVHTree
    Vl = bu.get_vertices(o, world=True)
    tree = BVHTree.FromPolygons([Vector(v) for v in Vl], [tuple(p.vertices) for p in me.polygons])
    Vh = bu.get_vertices(hi, world=True)
    step = max(1, len(Vh) // 20000)
    d = np.array([tree.find_nearest(Vector(v))[3] for v in Vh[::step]])
    size = float(np.linalg.norm(Vh.max(axis=0) - Vh.min(axis=0)))
    V2 = Vl.copy(); V2[:, mirror_axis] *= -1.0
    return {"op": "fit", "step": "retopo_from_stations", "object": o.name, "target": hi.name, "faces": len(me.polygons), "target_faces": int(target_faces),
            "quad_ratio": quads / max(len(me.polygons), 1), "levels": rec["levels"], "spacing_factor": rec["spacing_factor"], "radius_scale": rec["radius_scale"],
            "health": h, "fit_error_mean_rel": float(d.mean() / size), "fit_error_p99_rel": float(np.percentile(d, 99) / size), "fit_error_max_rel": float(d.max() / size),
            "mirror_error_rel": float(mm.mirror_pair_error(Vl, mirror_axis) / size), "self_intersections": rec.get("self_intersections"),
            "joint_vertices": {k: [float(x) for x in sg["vertices"][v]] for k, v in sg["joint_vertices"].items()}, "tried": tried,
            "note": "fit_error 是高模到低模的距离与包围盒对角线之比：低模面数有限，细小突起（耳、趾等未列入站位的形体）不会被覆盖，须加站位或在多级细分上回贴",
            "ok": bool(quads == len(me.polygons) and len(me.polygons) <= int(target_faces))}


def shrinkwrap_to(low_name, high_name, apply=True):
    """把重拓扑网格贴回高模表面（最近表面点）。贴合后检查自相交并用局部松弛消除（_untangle）；消不掉时 ok 为假。"""
    bu.need_bpy()
    o, hi = bu.obj(low_name), bu.obj(high_name)
    before = bu.get_vertices(o)
    mod = o.modifiers.new("fit_shrinkwrap", "SHRINKWRAP")
    mod.target = hi
    mod.wrap_method = "NEAREST_SURFACEPOINT"
    rec = {"op": "fit", "step": "shrinkwrap", "object": o.name, "target": hi.name, "applied": bool(apply)}
    if apply:
        bu.apply_modifier(o, mod.name)
        rec["self_intersections"] = _untangle(o, hi)
        rec["ok"] = rec["self_intersections"]["after"] == 0
        if not rec["ok"]:
            rec["note"] = "贴合后仍有自相交的三角对：在这些位置按 02 §6 局部重新布线或加密后重做，不得带着自相交进入绑定"
    after = bu.get_vertices(o)
    rec["max_move"] = float(np.linalg.norm(after - before, axis=1).max()) if apply else None
    return rec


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
