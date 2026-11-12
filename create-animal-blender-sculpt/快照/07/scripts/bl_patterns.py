#!/usr/bin/env python3
"""bl_patterns.py —— 程序化花纹贴图的生成与赋值、结构色（视角色移）节点（依赖 bpy；花纹合成在 pattern_synth.py，已在无 Blender 环境自检）。

  synth_pattern_maps   读取网格的顶点、三角面与 UV → 按 UV 光栅化出位置图 → 在三维空间合成花纹 → 写出反照率（sRGB 8 位）与粗糙度（16 位）贴图
                       → 把贴图接到该材质单元的 Principled 节点。贴图生成链登记为 script；输入只有网格自身与规格中的实测统计值。
  add_view_color_shift 结构色与虹彩：按视角在给定的若干颜色之间过渡（Layer Weight → 色带 → 混入底色或接入薄膜插口）；
                       优先用 Principled 的薄膜插口，取不到时用色移近似并在记录中写明（03 §3.3、§8；04 §12）。
材质单元规格中的 pattern 段见 pattern_synth.py 文件头；花纹层的颜色先经 color_tools.project_to_prior 投影。
适用版本：Blender 3.0 及以上。运行验证范围见 references/blender-implementation.md §9。节点类型名按 hasattr(bpy.types, …) 检测；混合节点在不同版本的类型名不同，逐个尝试。
"""
import os

import numpy as np

import bl_util as bu
import color_tools as ct
import pattern_synth as ps
from abs_common import P, require_safe_name, write_png

bpy = bu.bpy


def _mesh_uv_arrays(o):
    me = o.data
    if me.uv_layers.active is None:
        raise ValueError("INPUT_ERROR: 对象 %r 没有 UV；先运行 bl_materials.unwrap_and_check" % o.name)
    me.calc_loop_triangles()
    lt = me.loop_triangles
    F = np.empty(len(lt) * 3, dtype=np.int64); lt.foreach_get("vertices", F)
    Lp = np.empty(len(lt) * 3, dtype=np.int64); lt.foreach_get("loops", Lp)
    uv = np.empty(len(me.loops) * 2, dtype=np.float64); me.uv_layers.active.data.foreach_get("uv", uv)
    mi = np.empty(len(lt), dtype=np.int64); lt.foreach_get("material_index", mi)
    return bu.get_vertices(o, world=True), F.reshape(-1, 3), uv.reshape(-1, 2)[Lp].reshape(-1, 3, 2), mi


def _principled(mat):
    n = next((n for n in mat.node_tree.nodes if n.type == "BSDF_PRINCIPLED"), None)
    if n is None:
        raise ValueError("INPUT_ERROR: 材质 %r 没有 Principled 节点；先运行 bl_materials.build_material" % mat.name)
    return n


def _image_node(mat, node_name, image_name, path, is_data):
    """在材质里放一个贴图节点。节点按用途命名（不含交付级），同名节点先删除：换一个交付级的边长重新生成时，材质里不留下指向旧贴图的节点。"""
    img = bpy.data.images.load(path, check_existing=False)
    img.name = image_name
    img.colorspace_settings.name = "Non-Color" if is_data else "sRGB"
    nt = mat.node_tree
    old = nt.nodes.get(node_name)
    if old is not None:
        nt.nodes.remove(old)
    n = nt.nodes.new("ShaderNodeTexImage")
    n.name = n.label = node_name
    n.image = img
    return n


def synth_pattern_maps(obj_name, mss, level, out_dir, asset):
    """mss：材质单元规格（含 unit_id、role、pattern）。只处理对象上使用该材质的面。返回记录：各层目标占比与实际占比、镜像相关度、文件与生成链。
    左右镜像相关度的绝对值超过 0.5 的层判为镜像花纹（ok=False），须更换种子或检查对称轴上的参数。"""
    bu.need_bpy()
    require_safe_name(asset)
    o = bu.obj(obj_name)
    mat = bpy.data.materials.get(mss["unit_id"])
    if mat is None:
        raise ValueError("REGION_NOT_FOUND: 材质 %r 不存在" % mss["unit_id"])
    slot = next((i for i, s in enumerate(o.material_slots) if s.material == mat), None)
    if slot is None:
        raise ValueError("INPUT_ERROR: 对象 %r 没有使用材质 %r" % (o.name, mat.name))
    spec = dict(mss["pattern"])
    for part in [spec.get("base", {})] + list(spec.get("layers", [])):      # 颜色先投影进角色先验
        for k in ("hex", "from_hex", "to_hex"):
            if k in part:
                part[k] = ct.project_to_prior(part[k], part.get("role", mss["role"]))["final_hex"]
    V, F, UV, mi = _mesh_uv_arrays(o)
    sel = mi == slot
    if not sel.any():
        raise ValueError("INPUT_ERROR: 材质 %r 没有赋给任何面" % mat.name)
    size = int(P("delivery", "texture_px")[level])
    margin = int(P("delivery", "bake_margin_px")[str(size)])
    pos, nrm, mask, info = ps.rasterize_uv(V, F[sel], UV[sel], size, margin)
    out = ps.compose(pos, mask, spec, float(mss.get("material", {}).get("roughness", {}).get("value", 0.5))
                     if isinstance(mss.get("material", {}).get("roughness"), dict) else float(mss.get("material", {}).get("roughness", 0.5)))
    os.makedirs(out_dir, exist_ok=True)
    unit = mss["unit_id"].lower().replace("-", "_")
    f_col = os.path.join(out_dir, "%s_%s_basecolor_%s.png" % (asset, unit, level.lower()))
    f_rgh = os.path.join(out_dir, "%s_%s_roughness_%s.png" % (asset, unit, level.lower()))
    write_png(f_col, ps.to_srgb8(ps.fill_margin(out["albedo_linear"], mask, margin)))
    write_png(f_rgh, (np.clip(ps.fill_margin(out["roughness"], mask, margin), 0, 1) * 65535.0 + 0.5).astype(np.uint16))
    bsdf = _principled(mat)
    nc = _image_node(mat, "pattern_basecolor", os.path.splitext(os.path.basename(f_col))[0], f_col, False)
    nr = _image_node(mat, "pattern_roughness", os.path.splitext(os.path.basename(f_rgh))[0], f_rgh, True)
    mat.node_tree.links.new(nc.outputs["Color"], bsdf.inputs["Base Color"])
    mat.node_tree.links.new(nr.outputs["Color"], bsdf.inputs["Roughness"])
    mirrored = [s["id"] or s["type"] for s in out["stats"] if abs(s["mirror_correlation"]) > 0.5]
    return {"op": "bake", "step": "pattern_maps", "object": o.name, "material": mat.name, "level": level, "size": size, "raster": info,
            "layers": out["stats"], "mirrored_layers": mirrored, "files": {"basecolor": f_col, "roughness": f_rgh},
            "lineage": {nc.image.name: {"chain": "script", "inputs": []}, nr.image.name: {"chain": "script", "inputs": []}},
            "data_images": [nr.image.name],
            "ok": not mirrored and info["overlap_texels"] <= 0.01 * mask.sum(),
            "note": "把 lineage 并入规格文件的 texture_lineage、把 data_images 并入 data_images；花纹占比与尺度随后按 03 §9.1 与 05 §10.2 在渲染图上复测"}


def _new_node(nt, candidates):
    for c in candidates:
        if hasattr(bpy.types, c):
            return nt.nodes.new(c)
    return None


def add_view_color_shift(material_name, colors_hex, thickness_nm=None, film_ior=None, strength=1.0):
    """结构色：colors_hex 为由正视到掠射依次出现的颜色（取自多视角参考的实测）。thickness_nm 与 film_ior 给出时优先写入薄膜插口。
    没有薄膜插口时：Layer Weight（Facing）→ 色带 → 与底色混合。返回所用方式；两种方式都要在结构色角度扫描渲染上复测（03 §9.2）。"""
    bu.need_bpy()
    import bl_materials as bmat
    mat = bpy.data.materials.get(material_name)
    if mat is None:
        raise ValueError("REGION_NOT_FOUND: 材质 %r 不存在" % material_name)
    if len(colors_hex) < 2:
        raise ValueError("INPUT_ERROR: 至少 2 个颜色")
    bsdf = _principled(mat)
    nt = mat.node_tree
    tf = bmat._socket(bsdf, "thin_film_thickness")
    if tf is not None and thickness_nm is not None:
        tf.default_value = float(thickness_nm)
        ti = bmat._socket(bsdf, "thin_film_ior")
        if ti is not None and film_ior is not None:
            ti.default_value = float(film_ior)
        return {"op": "build", "step": "view_color_shift", "material": mat.name, "method": "thin_film", "thickness_nm": float(thickness_nm)}
    lw = _new_node(nt, ("ShaderNodeLayerWeight",))
    ramp = _new_node(nt, ("ShaderNodeValToRGB",))
    mix = _new_node(nt, ("ShaderNodeMix", "ShaderNodeMixRGB"))
    if lw is None or ramp is None or mix is None:
        return {"op": "build", "step": "view_color_shift", "material": mat.name, "method": None, "ok": False,
                "note": "所用版本缺少所需节点类型：按 references/blender-implementation.md §9 核对后实现"}
    el = ramp.color_ramp.elements
    while len(el) < len(colors_hex):
        el.new(0.5)
    for i, h in enumerate(colors_hex):
        c = [float(x) for x in ct.srgb_to_linear(np.array(ct.hex_to_srgb(h)))]
        el[i].position = i / (len(colors_hex) - 1)
        el[i].color = (c[0], c[1], c[2], 1.0)
    nt.links.new(lw.outputs["Facing"], ramp.inputs["Fac"])
    base = bsdf.inputs["Base Color"]
    src = base.links[0].from_socket if base.links else None
    if mix.bl_idname == "ShaderNodeMix":
        mix.data_type = "RGBA"
        fac, a, b, out = mix.inputs["Factor"], mix.inputs["A"], mix.inputs["B"], mix.outputs["Result"]
    else:
        fac, a, b, out = mix.inputs["Fac"], mix.inputs["Color1"], mix.inputs["Color2"], mix.outputs["Color"]
    fac.default_value = float(strength)
    if src is not None:
        nt.links.new(src, a)
    else:
        a.default_value = base.default_value
    nt.links.new(ramp.outputs["Color"], b)
    nt.links.new(out, base)
    return {"op": "build", "step": "view_color_shift", "material": mat.name, "method": "layer_weight_ramp", "colors": list(colors_hex),
            "note": "色移近似不随 glTF 导出：导出时按 03 §7.13 降级为视角相关的色移贴图或渐变，并在报告中写明"}
