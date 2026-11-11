#!/usr/bin/env python3
"""bl_materials.py —— 阶段 S8 材质：按机器可读材质规格建材质、UV 展开与纹素密度检查、色彩标尺场景与读数、通道打包（依赖 bpy）。

  build_material(mss)        由材质规格（细则 08 §5.9 的 JSON；规格文件 material_units 的每一项）建一个 Principled 材质，材质名等于材质单元 ID。
                             底色先过颜色角色先验投影（color_tools.project_to_prior），十六进制色值只做一次 sRGB→线性转换；金属度只取 0 或 1。
  assign_material            把材质赋给对象的指定材质槽（材质组隔离：每个材质单元独立材质）。
  unwrap_and_check           按缝线展开、排布，并计算纹素密度及均匀性（门限取配置）。
  build_color_ruler / read_color_ruler   色彩标尺场景（三个朝向各一排朗伯卡）与渲染读数（08 §5.5），读数交 color_tools.evaluate_ruler 判定。
  pack_orm_png               把遮蔽、粗糙度、金属度三张数据贴图打包为 glTF 约定的一张图。
花纹、分带、微表面等程序化图层按细则 03 §7、§8 在该材质的节点树里继续搭建；本脚本负责受控的基础层与检查，不生成任何来自参考图像素的贴图。
适用版本：Blender 3.0 及以上。未在 Blender 中运行验证。Principled 插口名随版本变化：_socket 按候选名查找，找不到时在记录里列出实际插口名，不按旧名硬写。
"""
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


def assign_material(obj_name, material_name, slot_index=None):
    bu.need_bpy()
    o = bu.obj(obj_name)
    m = bpy.data.materials.get(material_name)
    if m is None:
        raise ValueError("REGION_NOT_FOUND: 材质 %r 不存在" % material_name)
    if slot_index is None:
        o.data.materials.append(m)
        slot_index = len(o.material_slots) - 1
    else:
        o.material_slots[slot_index].material = m
    return {"op": "build", "step": "assign_material", "object": o.name, "material": m.name, "slot": slot_index}


def unwrap_and_check(obj_name, level, seam_edges=None, margin=None):
    """seam_edges：缝线的边索引列表（放在腹中线、肢内侧等隐蔽处，04 §3.2）；不给则使用网格上已标记的缝线。
    展开与排布后计算纹素密度：贴图边长取该交付级的固定规格，均匀性门限取配置 delivery.uv_texel_uniformity_tol。"""
    bu.need_bpy()
    o = bu.obj(obj_name)
    me = o.data
    if seam_edges is not None:
        for e in me.edges:
            e.use_seam = False
        for i in seam_edges:
            me.edges[i].use_seam = True
    if not any(e.use_seam for e in me.edges):
        raise ValueError("INPUT_ERROR: 对象 %r 没有缝线；先按规格标记缝线" % obj_name)
    size = int(P("delivery", "texture_px")[level])
    margin = float(margin) if margin is not None else float(P("delivery", "bake_margin_px")[str(size)]) / size
    bu.activate(o)
    bpy.ops.object.mode_set(mode="EDIT")
    try:
        bpy.ops.mesh.select_all(action="SELECT")
        kw, ign1 = bu.supported_kwargs(bpy.ops.uv.unwrap, dict(method="ANGLE_BASED", margin=margin))
        bpy.ops.uv.unwrap(**kw)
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
    return {"op": "build", "step": "unwrap", "object": o.name, "level": level, "texture_px": size, "texel_density_median": td["median"],
            "texel_rel_spread": td["rel_spread"], "zero_uv_faces": td["zero_uv_faces"], "uv_out_of_unit_square": out_of_unit,
            "ignored_params": ign1 + ign2, "uniformity_tol": tol,
            "note": "rel_spread 是全对象的 P5–P95 相对跨度；同类部件之间的偏差按 uniformity_tol 判定，头、眼周、足的密度不低于身体平均的 2 倍（04 §3.2）",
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
    orient = {"key": (k, np.array([0.0, 0.0, 1.0]), 0.0), "up": (np.array([0.0, 0.0, 1.0]), -k, 1.0), "shade": (-k, np.array([0.0, 0.0, 1.0]), 2.0)}
    cards = []
    o0 = np.asarray(origin, dtype=float)
    for oname, (nrm, upv, row) in orient.items():
        for j, (kind, alb, lin) in enumerate(items):
            c = o0 + side * (j - (len(items) - 1) / 2.0) * card * 1.2 + np.array([0.0, 0.0, card * 0.6]) + k * (1.0 - row) * card * 1.5
            if oname == "up":
                c = o0 + side * (j - (len(items) - 1) / 2.0) * card * 1.2
            x = np.cross(upv, nrm); x /= np.linalg.norm(x)
            h = card / 2.0
            V = [c + (-h) * x + (-h) * upv, c + h * x + (-h) * upv, c + h * x + h * upv, c + (-h) * x + h * upv]
            cid = "RULER_%s_%s_%d" % (oname, kind, j)
            ob = bu.new_mesh_object(cid, np.array(V), [(0, 1, 2, 3)], collection)
            ob.data.materials.append(_lambert("RULER_mat_%s_%d" % (kind, j), lin))
            cards.append({"id": cid, "orientation": oname, "kind": kind, "albedo": alb, "center": c.tolist(), "normal": nrm.tolist()})
    return {"op": "build", "step": "color_ruler", "cards": cards}


def read_color_ruler(render_png, cards, camera_name, patch_px=5):
    """从标尺渲染图读出每张卡中心小块的显示编码均值，组装成 color_tools.evaluate_ruler 的输入并返回其判定记录。
    渲染须为 Standard 显示变换的 PNG。卡片中心投影到画面之外时报错，不做静默跳过。"""
    bu.need_bpy()
    from bpy_extras.object_utils import world_to_camera_view
    from mathutils import Vector
    img = read_png(render_png)
    H, W = img.shape[0], img.shape[1]
    full = 65535.0 if img.dtype == np.uint16 else 255.0
    scene = bpy.context.scene
    cam = bu.obj(camera_name)
    data = {"view_transform": scene.view_settings.view_transform, "orientations": {}}
    for c in cards:
        co = world_to_camera_view(scene, cam, Vector(c["center"]))
        u, v = int(co.x * W), int((1.0 - co.y) * H)
        if not (patch_px <= u < W - patch_px and patch_px <= v < H - patch_px) or co.z <= 0:
            raise ValueError("INPUT_ERROR: 卡片 %s 不在画面内" % c["id"])
        rgb = (img[v - patch_px:v + patch_px + 1, u - patch_px:u + patch_px + 1, :3].reshape(-1, 3).mean(axis=0) / full).tolist()
        o = data["orientations"].setdefault(c["orientation"], {"gray": [], "palette": []})
        if c["kind"] == "gray":
            o["gray"].append({"albedo_srgb": c["albedo"], "rendered_srgb": rgb})
        else:
            o["palette"].append({"albedo_hex": c["albedo"], "rendered_srgb": rgb})
    return {"op": "gate_eval", "step": "color_ruler", "cards": data, "records": ct.evaluate_ruler(data)}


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
