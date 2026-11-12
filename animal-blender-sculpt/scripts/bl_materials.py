#!/usr/bin/env python3
"""bl_materials.py —— 阶段 S8 材质：按机器可读材质规格建材质、UV 展开与纹素密度检查、色彩标尺场景与读数、通道打包（依赖 bpy）。

  build_material(mss)        由材质规格（细则 08 §5.9 的 JSON；规格文件 material_units 的每一项）建一个 Principled 材质，材质名等于材质单元 ID。
                             底色先过颜色角色先验投影（color_tools.project_to_prior），十六进制色值只做一次 sRGB→线性转换；金属度只取 0 或 1。
  assign_material            把材质赋给对象的指定材质槽（材质组隔离：每个材质单元独立材质）。
  seams_from_rig             按骨架给已绑定的主体皮肤标记缝线：按骨链分片，并在每个分片的隐蔽侧（肢内侧、腹侧）切一条纵向切线。
  unwrap_and_check           按缝线展开（或对硬表面件按法线夹角自动分岛）、排布，并计算纹素密度及均匀性（门限取配置）；有面缩成近零面积时 ok 为假。
  build_color_ruler / build_ruler_cameras / read_color_ruler   色彩标尺场景（三个朝向各一排朗伯卡）、两台读数相机与渲染读数（08 §5.5），
                             读数交 color_tools.evaluate_ruler 判定。
  pack_orm_png               把遮蔽、粗糙度、金属度三张数据贴图打包为 glTF 约定的一张图。
花纹、分带、微表面等程序化图层按细则 03 §7、§8 在该材质的节点树里继续搭建；本脚本负责受控的基础层与检查，不生成任何来自参考图像素的贴图。
适用版本：Blender 3.0 及以上。运行验证范围见 references/blender-implementation.md §9。Principled 插口名随版本变化：_socket 按候选名查找，找不到时在记录里列出实际插口名，不按旧名硬写。
"""
import math
import os

import numpy as np

import bl_util as bu
import color_tools as ct
import gen_math as gm
from abs_common import P, read_png, require_safe_name, write_png

bpy = bu.bpy
# 插口候选名：各版本用过的名称都列出，按顺序取第一个存在的
SOCKETS = {
    "base_color": ("Base Color",), "metallic": ("Metallic",), "roughness": ("Roughness",), "normal": ("Normal",),
    "anisotropy": ("Anisotropic", "Anisotropy"), "transmission": ("Transmission Weight", "Transmission"),
    "subsurface": ("Subsurface Weight", "Subsurface"), "subsurface_radius": ("Subsurface Radius",),
    "sheen": ("Sheen Weight", "Sheen"), "coat": ("Coat Weight", "Clearcoat"), "coat_roughness": ("Coat Roughness", "Clearcoat Roughness"),
    "emission_color": ("Emission Color", "Emission"), "emission_strength": ("Emission Strength",), "ior": ("IOR",),
    "thin_film_thickness": ("Thin Film Thickness",), "thin_film_ior": ("Thin Film IOR",), "alpha": ("Alpha",),
}


def _socket(node, key):
    for name in SOCKETS[key]:
        s = node.inputs.get(name)
        if s is not None:
            return s
    return None


def _val(x):
    return x["value"] if isinstance(x, dict) and "value" in x else x


def build_material(mss):
    """返回操作记录：实际写入的插口、未找到的插口（须按版本核对）、先验投影是否夹取。"""
    bu.need_bpy()
    name = mss["unit_id"]
    proj = ct.project_to_prior(mss["color"]["final_hex"], mss["role"], mss["color"].get("anchor_hex"))
    m = bpy.data.materials.get(name) or bpy.data.materials.new(name)
    m.use_nodes = True
    nt = m.node_tree
    bsdf = next((n for n in nt.nodes if n.type == "BSDF_PRINCIPLED"), None)
    if bsdf is None:
        bsdf = nt.nodes.new("ShaderNodeBsdfPrincipled")
        out = next((n for n in nt.nodes if n.type == "OUTPUT_MATERIAL"), None) or nt.nodes.new("ShaderNodeOutputMaterial")
        nt.links.new(bsdf.outputs[0], out.inputs["Surface"])
    lin = [float(x) for x in ct.srgb_to_linear(np.array(ct.hex_to_srgb(proj["final_hex"])))]
    mat = mss.get("material", {})
    metallic = float(_val(mat.get("metallic", 0)))
    if metallic not in (0.0, 1.0):
        raise ValueError("INPUT_ERROR: 金属度只能为 0 或 1（08 §5.3）；结构色用薄膜或色移表达")
    wanted = {"base_color": (lin[0], lin[1], lin[2], 1.0), "metallic": metallic}
    for key in ("roughness", "anisotropy", "transmission", "subsurface", "sheen", "coat", "coat_roughness", "ior",
                "emission_strength", "thin_film_thickness", "thin_film_ior"):
        if key in mat and _val(mat[key]) is not None:
            wanted[key] = float(_val(mat[key]))
    if "subsurface_radius" in mat:
        wanted["subsurface_radius"] = tuple(float(x) for x in _val(mat["subsurface_radius"]))
    if "emission_hex" in mat:
        e = [float(x) for x in ct.srgb_to_linear(np.array(ct.hex_to_srgb(_val(mat["emission_hex"]))))]
        wanted["emission_color"] = (e[0], e[1], e[2], 1.0)
    written, missing = {}, []
    for key, v in wanted.items():
        s = _socket(bsdf, key)
        if s is None:
            missing.append(key)
            continue
        s.default_value = v
        written[key] = s.name
    rec = {"op": "build", "step": "material", "material": m.name, "role": mss["role"], "final_hex": proj["final_hex"],
           "prior_clamped": proj["prior_clamped"], "sockets_written": written, "sockets_missing": missing}
    if missing:
        rec["available_sockets"] = list(bsdf.inputs.keys())
        rec["warning"] = "部分参数在所用版本没有对应插口：按 references/blender-implementation.md §5、§9 核对后用等效方式实现，并在报告中写明"
    return rec


def assign_material(obj_name, material_name, slot_index=None, face_group=None):
    """把材质放进材质槽并指定使用它的面。slot_index 缺省：优先填入空材质槽（布尔等操作会留下空槽），没有空槽则追加。
    face_group：顶点组名，全部顶点都在组内的面改用该材质；缺省时，若对象还没有任何有效材质则全部面使用该材质，否则不改动面的归属。
    返回使用该材质的面数；为 0 时 ok=False（材质没有赋给任何面）。"""
    bu.need_bpy()
    o = bu.obj(obj_name)
    m = bpy.data.materials.get(material_name)
    if m is None:
        raise ValueError("REGION_NOT_FOUND: 材质 %r 不存在" % material_name)
    had_material = any(s.material is not None for s in o.material_slots)
    if slot_index is None:
        slot_index = next((i for i, s in enumerate(o.material_slots) if s.material is None or s.material == m), None)
        if slot_index is None:
            o.data.materials.append(m)
            slot_index = len(o.material_slots) - 1
    o.material_slots[slot_index].material = m
    me = o.data
    if face_group is not None:
        w = bu.group_weights(o, face_group) > 0.5
        for p in me.polygons:
            if all(w[i] for i in p.vertices):
                p.material_index = slot_index
    elif not had_material:
        for p in me.polygons:
            p.material_index = slot_index
    n = sum(1 for p in me.polygons if p.material_index == slot_index)
    return {"op": "build", "step": "assign_material", "object": o.name, "material": m.name, "slot": slot_index, "faces": n, "ok": n > 0}


def _auto_charts(arm, split_at=()):
    """由骨架自动分片：沿骨链走，子骨与父骨方向大致一致（夹角余弦 > 0.5）且是同父子骨中最一致的那个时并入父骨的分片，
    骨头落在父骨线段内部的子骨（扭转段）也并入；其余子骨各开一个新分片；split_at 列出的骨即使与父骨同向也另开分片（如头骨，使头部单独成片）。只考虑变形骨。返回 {分片名: [骨名…]}（分片名取该片的首骨名）。"""
    bones = [b for b in arm.data.bones if b.use_deform]
    names = {b.name for b in bones}
    chart = {}

    def dirv(b):
        d = np.array(b.tail_local) - np.array(b.head_local)
        return d / max(np.linalg.norm(d), 1e-12)

    def deform_parent(b):
        p = b.parent
        while p is not None and p.name not in names:
            p = p.parent
        return p

    kids = {}
    for b in bones:
        p = deform_parent(b)
        kids.setdefault(p.name if p else None, []).append(b)
    order = []
    stack = list(kids.get(None, []))
    while stack:
        b = stack.pop(0); order.append(b); stack += kids.get(b.name, [])
    for b in order:
        p = deform_parent(b)
        if p is None:
            chart[b.name] = b.name
            continue
        sib = kids[p.name]
        dots = {c.name: float(dirv(c) @ dirv(p)) for c in sib}
        pl = np.array(p.tail_local) - np.array(p.head_local)
        u = float((np.array(b.head_local) - np.array(p.head_local)) @ pl) / max(float(pl @ pl), 1e-12)
        off = float(np.linalg.norm(np.array(b.head_local) - (np.array(p.head_local) + u * pl)))
        inside = 0.02 < u < 0.98 and off < 0.05 * float(np.linalg.norm(pl)) and dots[b.name] > 0.9
        best = max(dots, key=dots.get)
        chart[b.name] = chart[p.name] if (b.name not in split_at and (inside or (b.name == best and dots[best] > 0.5))) else b.name
    out = {}
    for b in order:
        out.setdefault(chart[b.name], []).append(b.name)
    return out


def seams_from_rig(obj_name, arm_name, charts=None, hidden_dir=(0.0, 0.0, -1.0), side_axis=0, min_faces=8, split_at=()):
    """按骨架给已绑定的主体皮肤标记 UV 缝线（04 §3.2：缝线放在腹中线、肢内侧等隐蔽处）：
    1) 分片：每个面按顶点权重归到一条骨链（charts：{分片名: [骨名…]}；缺省由骨架自动分片，见 _auto_charts），分片之间的边界标为缝线；
    2) 纵向切线：每个分片沿隐蔽侧从近端边界切到远端——偏离身体正中面的分片（肢体）取朝向正中面的一侧（内侧），
       正中面上的分片（躯干、颈、头、尾）取 hidden_dir（缺省 −Z，腹侧）。
    只标缝线，不展开；随后调用 unwrap_and_check(method="seams")。封闭的末端（鼻端、足端、尾端）在保角展开里纹素密度偏低：
    展开记录的 texel_rel_spread_area 偏大时，用 split_at 把末端骨另开分片（如头骨）后重做。返回分片与切线的记录；任一分片没有切出纵向切线时 ok 为假。
    眼周、口周等需要更高纹素密度或特殊走向的局部缝线不在本函数内，按规格另行标记。"""
    bu.need_bpy()
    o, arm = bu.obj(obj_name), bu.obj(arm_name)
    me = o.data
    charts = charts or _auto_charts(arm, split_at)
    cnames = list(charts)
    bone_chart = {b: i for i, n in enumerate(cnames) for b in charts[n]}
    cols = [vg.name for vg in o.vertex_groups if vg.name in bone_chart]
    if not cols:
        raise ValueError("INPUT_ERROR: 对象 %r 没有分片所列骨的顶点组；先绑定并清理权重" % obj_name)
    W = np.stack([bu.group_weights(o, c) for c in cols], axis=1)
    faces = [list(p.vertices) for p in me.polygons]
    lab = gm.face_chart_labels(faces, W, [bone_chart[c] for c in cols], min_faces=int(min_faces))
    V = bu.get_vertices(o, world=True)
    E = np.empty(len(me.edges) * 2, dtype=np.int64); me.edges.foreach_get("vertices", E); E = E.reshape(-1, 2)
    ekey = {(min(a, b), max(a, b)): i for i, (a, b) in enumerate(E.tolist())}
    seam = set(gm.chart_boundary_edges(faces, lab))
    bverts = {}
    em = {}
    for fi, f in enumerate(faces):
        for a, b in zip(f, f[1:] + f[:1]):
            em.setdefault((min(a, b), max(a, b)), []).append(fi)
    for k in seam:
        for fi in em[k]:
            bverts.setdefault(int(lab[fi]), set()).update(k)
    M = np.array(arm.matrix_world)
    mid = 0.5 * (V[:, side_axis].min() + V[:, side_axis].max())
    width = max(float(V[:, side_axis].max() - V[:, side_axis].min()), 1e-12)
    recs, ok = [], True
    for ci, cn in enumerate(cnames):
        fsel = np.where(lab == ci)[0]
        if len(fsel) == 0:
            recs.append({"chart": cn, "faces": 0, "note": "没有面归入该分片（已并入相邻分片）"})
            continue
        mask = np.zeros(len(V), dtype=bool)
        mask[np.unique(np.concatenate([faces[f] for f in fsel]))] = True
        pts = []
        for bn in charts[cn]:
            b = arm.data.bones[bn]
            for q in (b.head_local, b.tail_local):
                w = M[:3, :3] @ np.array(q) + M[:3, 3]
                if not pts or np.linalg.norm(pts[-1] - w) > 1e-9:
                    pts.append(w)
        if len(pts) < 2:
            ok = False
            recs.append({"chart": cn, "faces": int(len(fsel)), "error": "骨链长度为零"}); continue
        cen = float(V[mask][:, side_axis].mean())
        if abs(cen - mid) > 0.05 * width:
            h = np.zeros(3); h[side_axis] = -1.0 if cen > mid else 1.0
            side = "inner"
        else:
            h = np.asarray(hidden_dir, dtype=float); side = "hidden_dir"
        r = gm.hidden_side_path(V, E, mask, np.array(pts), h, boundary_vertices=sorted(bverts.get(ci, ())))
        if not r["path"]:
            ok = False
        seam.update(r["edges"])
        recs.append({"chart": cn, "faces": int(len(fsel)), "side": side, "path_edges": len(r["edges"]), "path_length": r["length"], "mean_deviation": r["mean_deviation"]})
    for e in me.edges:
        e.use_seam = False
    missing = 0
    for k in seam:
        i = ekey.get(k)
        if i is None:
            missing += 1
        else:
            me.edges[i].use_seam = True
    me.update()
    return {"op": "build", "step": "seams_from_rig", "object": o.name, "charts": recs, "chart_count": int(len(set(lab.tolist()))), "seam_edges": len(seam) - missing,
            "ok": bool(ok and missing == 0)}


def unwrap_and_check(obj_name, level, seam_edges=None, margin=None, method="seams", angle_limit_deg=66.0):
    """展开、排布并计算纹素密度。贴图边长取该交付级的固定规格，均匀性门限取配置 delivery.uv_texel_uniformity_tol。
    method="seams"：按缝线展开。seam_edges 为缝线的边索引列表（放在腹中线、肢内侧等隐蔽处，04 §3.2）；不给则使用网格上已标记的缝线。
    缝线须延伸到每条肢体、尾与头部：只切躯干中线时，远离缝线的末端在保角展开中会缩成近零面积（zero_uv_faces 大于 0，ok 为假）。
    method="smart"：按面法线夹角自动分岛（angle_limit_deg），并把岛边界写回为缝线；岛数多、缝线位置不受控，
    只用于硬表面件、低交付级或作为检查缝线方案的对照，生物主体皮肤仍以手工指定的缝线为准。"""
    bu.need_bpy()
    if method not in ("seams", "smart"):
        raise ValueError("INPUT_ERROR: method 只能是 seams 或 smart")
    o = bu.obj(obj_name)
    me = o.data
    if method == "seams":
        if seam_edges is not None:
            for e in me.edges:
                e.use_seam = False
            for i in seam_edges:
                me.edges[i].use_seam = True
        if not any(e.use_seam for e in me.edges):
            raise ValueError("INPUT_ERROR: 对象 %r 没有缝线；先按规格标记缝线，或改用 method=\"smart\"" % obj_name)
    size = int(P("delivery", "texture_px")[level])
    margin = float(margin) if margin is not None else float(P("delivery", "bake_margin_px")[str(size)]) / size
    if not me.uv_layers:
        me.uv_layers.new(name="UVMap")
    bu.activate(o)
    bpy.ops.object.mode_set(mode="EDIT")
    try:
        bpy.ops.mesh.select_all(action="SELECT")
        if method == "seams":
            kw, ign1 = bu.supported_kwargs(bpy.ops.uv.unwrap, dict(method="ANGLE_BASED", margin=margin))
            bpy.ops.uv.unwrap(**kw)
        else:
            kw, ign1 = bu.supported_kwargs(bpy.ops.uv.smart_project, dict(angle_limit=math.radians(angle_limit_deg), island_margin=margin))
            bpy.ops.uv.smart_project(**kw)
            bpy.ops.mesh.mark_seam(clear=True)
            bpy.ops.uv.select_all(action="SELECT")
            bpy.ops.uv.seams_from_islands(mark_seams=True, mark_sharp=False)
        bpy.ops.uv.select_all(action="SELECT")
        bpy.ops.uv.average_islands_scale()          # 各岛按三维面积统一缩放，使岛与岛之间的纹素密度一致
        kw2, ign2 = bu.supported_kwargs(bpy.ops.uv.pack_islands, dict(margin=margin, rotate=True))
        bpy.ops.uv.pack_islands(**kw2)
    finally:
        bpy.ops.object.mode_set(mode="OBJECT")
    me.calc_loop_triangles()
    lt = me.loop_triangles
    F = np.empty(len(lt) * 3, dtype=np.int64); lt.foreach_get("vertices", F)
    Lp = np.empty(len(lt) * 3, dtype=np.int64); lt.foreach_get("loops", Lp)
    uv = np.empty(len(me.loops) * 2, dtype=np.float64); me.uv_layers.active.data.foreach_get("uv", uv)
    td = gm.texel_density(bu.get_vertices(o, world=True), F.reshape(-1, 3), uv.reshape(-1, 2)[Lp].reshape(-1, 3, 2), size)
    tol = P("delivery", "uv_texel_uniformity_tol")
    out_of_unit = bool((uv.min() < -1e-6) or (uv.max() > 1 + 1e-6))
    return {"op": "build", "step": "unwrap", "object": o.name, "level": level, "method": method, "texture_px": size,
            "seam_edges": int(sum(1 for e in me.edges if e.use_seam)), "texel_density_median": td["median"],
            "texel_rel_spread": td["rel_spread"], "texel_rel_spread_area": td["rel_spread_area"], "zero_uv_faces": td["zero_uv_faces"], "uv_out_of_unit_square": out_of_unit,
            "ignored_params": ign1 + ign2, "uniformity_tol": tol,
            "note": "rel_spread 是全对象按面数统计的 P5–P95 相对跨度，rel_spread_area 是按三维面积加权的同一跨度（末端的小面不会主导）；同类部件之间的偏差按 uniformity_tol 判定，头、眼周、足的密度不低于身体平均的 2 倍（04 §3.2）。"
                    "zero_uv_faces 大于 0 表示有面在展开中缩成近零面积：把缝线延伸到该处所在的肢体或末端后重新展开",
            "ok": td["zero_uv_faces"] == 0 and not out_of_unit}


def _lambert(name, rgb_lin):
    m = bpy.data.materials.get(name) or bpy.data.materials.new(name)
    m.use_nodes = True
    nt = m.node_tree
    for n in list(nt.nodes):
        nt.nodes.remove(n)
    d = nt.nodes.new("ShaderNodeBsdfDiffuse")
    d.inputs["Color"].default_value = (rgb_lin[0], rgb_lin[1], rgb_lin[2], 1.0)
    d.inputs["Roughness"].default_value = 0.0
    out = nt.nodes.new("ShaderNodeOutputMaterial")
    nt.links.new(d.outputs[0], out.inputs["Surface"])
    return m


def build_color_ruler(palette_hex, key_dir, origin=(0.0, 0.0, 0.0), card=0.1, collection="RULER"):
    """建立色彩标尺：三块灰卡加调色板每个颜色，按三个朝向各排一排——朝主光的竖直面（key）、朝上的水平面（up）、背阴的竖直面（shade）。
    卡片为纯朗伯漫反射。key_dir 为指向主光的水平方向。返回 {"cards": [{id, orientation, kind, albedo, center, normal}]}，供 read_color_ruler 使用。
    标尺单独渲染，不含模型；世界光照、曝光、显示变换与评测渲染相同。"""
    bu.need_bpy()
    k = np.asarray(key_dir, dtype=float); k[2] = 0.0
    if np.linalg.norm(k) < 1e-9:
        raise ValueError("INPUT_ERROR: key_dir 须有水平分量")
    k /= np.linalg.norm(k)
    side = np.cross([0.0, 0.0, 1.0], k)
    grays = list(P("color_pipeline", "ruler_gray_srgb"))
    items = [("gray", g, [float(ct.srgb_to_linear(g / 255.0))] * 3) for g in grays]
    items += [("palette", h, [float(x) for x in ct.srgb_to_linear(np.array(ct.hex_to_srgb(h)))]) for h in palette_hex]
    # 三排卡片沿主光方向前后错开 2.5 倍卡片边长：朝主光的一排在最前，其投影落不到后两排上
    orient = {"key": (k, np.array([0.0, 0.0, 1.0]), 2.5), "up": (np.array([0.0, 0.0, 1.0]), -k, 0.0), "shade": (-k, np.array([0.0, 0.0, 1.0]), -2.5)}
    cards = []
    o0 = np.asarray(origin, dtype=float)
    h = card / 2.0
    for oname, (nrm, upv, row) in orient.items():
        for j, (kind, alb, lin) in enumerate(items):
            c = o0 + side * (j - (len(items) - 1) / 2.0) * card * 1.3 + k * row * card
            c = c + (np.array([0.0, 0.0, 0.6 * card]) if oname != "up" else np.array([0.0, 0.0, 0.01 * card]))
            x = np.cross(upv, nrm); x /= np.linalg.norm(x)
            V = [c + (-h) * x + (-h) * upv, c + h * x + (-h) * upv, c + h * x + h * upv, c + (-h) * x + h * upv]
            cid = "RULER_%s_%s_%d" % (oname, kind, j)
            ob = bu.new_mesh_object(cid, np.array(V), [(0, 1, 2, 3)], collection)
            ob.data.materials.append(_lambert("RULER_mat_%s_%d" % (kind, j), lin))
            cards.append({"id": cid, "orientation": oname, "kind": kind, "albedo": alb, "center": c.tolist(), "normal": nrm.tolist(),
                          "x_axis": x.tolist(), "y_axis": np.asarray(upv, dtype=float).tolist(), "half": h})
    extent = card * max(1.3 * len(items), 6.5)
    return {"op": "build", "step": "color_ruler", "cards": cards, "center": o0.tolist(), "extent": extent,
            "note": "用 build_ruler_cameras 建两台相机各渲染一张，再交 read_color_ruler；每张卡在画面中不小于 12 像素"}


def build_ruler_cameras(ruler, key_dir, elevation_deg=50.0, side_deg=40.0):
    """为标尺建两台正交相机：A 在主光一侧（看得到朝主光的一排与朝上的一排的正面），B 在背光一侧（看得到背阴一排与朝上一排的正面）。
    卡片是单面片，从背面看到的是另一侧的受光情况，所以背阴一排必须由 B 读取。返回 {"A": 相机名, "B": 相机名}。"""
    bu.need_bpy()
    import bl_render_review as rr
    import camera_registration as cr
    k = np.asarray(key_dir, dtype=float); k[2] = 0.0; k /= np.linalg.norm(k)
    az_key = float(np.degrees(np.arctan2(k[0], -k[1])))
    c = np.asarray(ruler["center"], dtype=float)
    out = {}
    for name, az in (("A", az_key + side_deg), ("B", az_key + 180.0 - side_deg)):
        cam = rr._new_camera("CAM_ruler_" + name)
        cam.data.type = "ORTHO"
        cam.data.ortho_scale = 1.2 * ruler["extent"]
        pos, right, fwd, up = cr.camera_frame(az, elevation_deg, c, 6.0 * ruler["extent"])
        rr._orient(cam, pos, right, fwd, up)
        out[name] = cam.name
    return out


def read_color_ruler(renders, cards):
    """renders：[(渲染图路径, 相机名)…]（build_ruler_cameras 的两台相机各一张，Standard 显示变换的 PNG）。每张卡由“看到其正面且最正对”的那台相机读取：
    在卡片中部 50% 区域内取 7×7 个采样点的显示编码中位值，组装成 color_tools.evaluate_ruler 的输入并返回其判定记录。
    卡片不在画面内、在画面中小于 12 像素、或没有任何相机看到其正面时报错，不做静默跳过。"""
    bu.need_bpy()
    from bpy_extras.object_utils import world_to_camera_view
    from mathutils import Vector
    scene = bpy.context.scene
    views = []
    for path, cam_name in renders:
        img = read_png(path)
        cam = bu.obj(cam_name)
        toward = np.array(cam.matrix_world.to_3x3().col[2])          # 相机局部 +Z：由场景指向相机
        views.append((img, cam, toward, 65535.0 if img.dtype == np.uint16 else 255.0))
    data = {"view_transform": scene.view_settings.view_transform, "orientations": {}}
    used = {}
    for c in cards:
        nrm = np.asarray(c["normal"], dtype=float)
        facing = [float(nrm @ v[2]) for v in views]
        vi = int(np.argmax(facing))
        if facing[vi] < 0.2:
            raise ValueError("INPUT_ERROR: 没有相机看到卡片 %s 的正面" % c["id"])
        img, cam, _t, full = views[vi]
        H, W = img.shape[0], img.shape[1]
        ctr, xa, ya, hh = np.asarray(c["center"]), np.asarray(c["x_axis"]), np.asarray(c["y_axis"]), float(c["half"])
        px = set()
        for a in np.linspace(-0.5, 0.5, 7):
            for b in np.linspace(-0.5, 0.5, 7):
                co = world_to_camera_view(scene, cam, Vector(tuple(ctr + a * hh * xa + b * hh * ya)))
                u, v = int(co.x * W), int((1.0 - co.y) * H)
                if not (0 <= u < W and 0 <= v < H) or co.z <= 0:
                    raise ValueError("INPUT_ERROR: 卡片 %s 不在画面内" % c["id"])
                px.add((v, u))
        cn = [world_to_camera_view(scene, cam, Vector(tuple(ctr + sx * hh * xa + sy * hh * ya))) for sx, sy in ((-1, -1), (1, -1), (1, 1), (-1, 1))]
        span = min(max(abs(cn[i].x - cn[j].x) * W, abs(cn[i].y - cn[j].y) * H) for i, j in ((0, 2), (1, 3)))
        if span < 12:
            raise ValueError("INPUT_ERROR: 卡片 %s 在画面中小于 12 像素：提高分辨率后重渲" % c["id"])
        rgb = np.median(np.array([img[v, u, :3] for v, u in px], dtype=np.float64) / full, axis=0).tolist()
        used[c["id"]] = cam.name
        o = data["orientations"].setdefault(c["orientation"], {"gray": [], "palette": []})
        if c["kind"] == "gray":
            o["gray"].append({"albedo_srgb": c["albedo"], "rendered_srgb": rgb})
        else:
            o["palette"].append({"albedo_hex": c["albedo"], "rendered_srgb": rgb})
    return {"op": "gate_eval", "step": "color_ruler", "cards": data, "camera_used": used, "records": ct.evaluate_ruler(data)}


def pack_orm_png(occlusion_png, roughness_png, metallic_png, out_dir, name):
    """三张单通道数据贴图 → 一张 ORM 图（R 遮蔽、G 粗糙度、B 金属度）。输入为模型自身烘焙或程序生成的数据贴图。"""
    require_safe_name(name)
    chans = []
    for p in (occlusion_png, roughness_png, metallic_png):
        raw = read_png(p)
        a = raw.astype(np.float64) / (65535.0 if raw.dtype == np.uint16 else 255.0)
        chans.append(a[..., 0] if a.ndim == 3 else a)
    out = os.path.join(out_dir, name + ".png")
    write_png(out, (gm.pack_orm(*chans) * 255.0 + 0.5).astype(np.uint8))
    return {"op": "bake", "step": "pack_orm", "file": out, "lineage": {"chain": "script", "inputs": [occlusion_png, roughness_png, metallic_png]}}
