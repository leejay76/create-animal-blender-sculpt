#!/usr/bin/env python3
"""bl_bake.py —— 从模型自身烘焙贴图（法线、AO、曲率、ID、位置、厚度、反照率、粗糙度、自发光、高模到低模），GPU 逐次确认（依赖 bpy）。

烘焙结果是程序产物：输入只能是程序化材质与模型几何，不得含参考图像素。
分辨率、采样数、边缘扩张、位深取自 config/defaults.json，等于交付规格；回退到 CPU 时保持不变。
适用版本：Blender 3.0 及以上。运行验证范围见 references/blender-implementation.md §9。bake 类型枚举以所用版本为准：调用前用 available_bake_types() 检测。
用法（在 Blender 内）：
  import bl_bake
  bl_bake.bake_map(low_obj, "NORMAL", "L1", out_dir, high_objs=[high_obj])     # 高模到低模
  bl_bake.bake_map(obj, "AO", "L1", out_dir)
  bl_bake.bake_derived(obj, "CURVATURE" | "THICKNESS" | "ID", "L1", out_dir)   # 由节点经 EMIT 烘焙
"""
import os

try:
    import bpy
    HAVE_BPY = True
except ImportError:
    HAVE_BPY = False

import gpu_setup
from abs_common import P, require_safe_name

DATA_MAPS = {"NORMAL", "AO", "ROUGHNESS", "POSITION", "CURVATURE", "THICKNESS", "ID", "METALLIC", "HEIGHT"}


def available_bake_types():
    """检测本版本 Cycles 支持的烘焙类型。"""
    return [i.identifier for i in bpy.context.scene.cycles.bl_rna.properties["bake_type"].enum_items]


def texture_size(level):
    """交付级 → 贴图边长（固定规格）。"""
    sizes = P("delivery", "texture_px")
    if level not in sizes:
        raise ValueError("INPUT_ERROR: 交付级须为 %s" % "、".join(sorted(sizes)))
    return int(sizes[level])


def _target_image(name, size, is_data, float_buffer):
    img = bpy.data.images.get(name)
    if img is not None:
        bpy.data.images.remove(img)
    img = bpy.data.images.new(name, size, size, alpha=False, float_buffer=float_buffer, is_data=is_data)
    img.colorspace_settings.name = "Non-Color" if is_data else "sRGB"
    return img


def _ensure_bake_node(obj, img):
    """每个材质放一个被选中且激活的图像纹理节点作为烘焙目标。返回创建的节点以便事后清理。"""
    made = []
    for slot in obj.material_slots:
        m = slot.material
        if m is None:
            continue
        m.use_nodes = True
        n = m.node_tree.nodes.new("ShaderNodeTexImage")
        n.name = "HELPER_bake_target"
        n.image = img
        for other in m.node_tree.nodes:
            other.select = False
        n.select = True
        m.node_tree.nodes.active = n
        made.append((m, n))
    if not made:
        raise ValueError("INPUT_ERROR: 对象 %r 没有材质，无法烘焙" % obj.name)
    return made


def _cleanup(made):
    for m, n in made:
        m.node_tree.nodes.remove(n)


def _save(img, out_dir, name, is_data):
    os.makedirs(out_dir, exist_ok=True)
    path = os.path.join(out_dir, name + ".png")
    scene = bpy.context.scene
    st = scene.render.image_settings
    prev = (st.file_format, st.color_mode, st.color_depth)
    st.file_format, st.color_mode = "PNG", "RGB"
    st.color_depth = "16" if is_data else "8"   # 法线等数据贴图 16 位（8 位高度图会出现台阶带）
    try:
        img.save_render(path, scene=scene)
    finally:
        st.file_format, st.color_mode, st.color_depth = prev
    return path


def _verify_saved(img, path, tol=2.0 / 255.0):
    """数据贴图保存后回读，与内存缓冲逐像素比较，确认保存过程没有对数值做色彩变换。返回 {"checked", "max_abs_diff", "ok"}。
    颜色贴图的文件值按显示编码存储，不做此项比较。"""
    import numpy as np
    n = img.size[0] * img.size[1] * img.channels
    a = np.empty(n, dtype=np.float32)
    img.pixels.foreach_get(a)
    back = bpy.data.images.load(path, check_existing=False)
    try:
        back.colorspace_settings.name = "Non-Color"
        if back.size[0] != img.size[0] or back.size[1] != img.size[1]:
            return {"checked": True, "ok": False, "note": "回读尺寸与缓冲不一致"}
        b = np.empty(back.size[0] * back.size[1] * back.channels, dtype=np.float32)
        back.pixels.foreach_get(b)
        c = min(img.channels, back.channels, 3)
        a3 = a.reshape(-1, img.channels)[:, :c]
        b3 = b.reshape(-1, back.channels)[:, :c]
        d = float(np.abs(np.clip(a3, 0.0, 1.0) - b3).max())
        return {"checked": True, "max_abs_diff": d, "ok": d <= tol}
    finally:
        bpy.data.images.remove(back)


def bake_map(obj, bake_type, level, out_dir, high_objs=None, cage_extrusion_L=None, L=1.0, name=None, data=None, samples=None):
    """烘焙一张贴图并保存。high_objs 非空时为高模到低模烘焙（selected to active）。返回记录（含设备确认）。
    data：是否按数据贴图处理（Non-Color、16 位）；缺省按 bake_type 判定。samples：缺省按类型取配置中的交付规格，只允许传入更高的值。"""
    types = available_bake_types()
    if bake_type not in types:
        raise ValueError("INPUT_ERROR: 本版本不支持烘焙类型 %r；可用：%s" % (bake_type, "、".join(types)))
    scene = bpy.context.scene
    gpu = gpu_setup.configure(scene)
    size = texture_size(level)
    is_data = (bake_type in DATA_MAPS) if data is None else bool(data)
    name = require_safe_name(name or ("%s_%s_%s" % (obj.name.lower(), bake_type.lower(), level.lower())))
    img = _target_image(name, size, is_data, float_buffer=is_data)
    made = _ensure_bake_node(obj, img)
    spec_samples = P("render", "bake_samples_ao") if bake_type in ("AO", "COMBINED", "SHADOW") else P("render", "bake_samples_other")
    if samples is not None and samples < spec_samples:
        raise ValueError("INPUT_ERROR: 烘焙采样数不得低于交付规格 %d" % spec_samples)
    scene.cycles.samples = int(samples or spec_samples)
    bk = scene.render.bake
    bk.margin = int(P("delivery", "bake_margin_px")[str(size)])
    bk.use_selected_to_active = bool(high_objs)
    if high_objs:
        # 笼体外扩与射线距离按体长的比例给出；取值由规格登记，未登记时须先用穿插检测确定，不凭感觉
        if cage_extrusion_L is None:
            raise ValueError("INPUT_ERROR: 高模到低模烘焙须给出 cage_extrusion_L（体长的比例）")
        bk.cage_extrusion = cage_extrusion_L * L
        if hasattr(bk, "max_ray_distance"):
            bk.max_ray_distance = 2.0 * cage_extrusion_L * L
    if bake_type == "NORMAL":
        bk.normal_space = "TANGENT"
    if bake_type == "DIFFUSE":
        bk.use_pass_direct = False      # 反照率不含光影：只烘颜色通道
        bk.use_pass_indirect = False
        bk.use_pass_color = True
    bpy.ops.object.select_all(action="DESELECT")
    for h in (high_objs or []):
        h.select_set(True)
    obj.select_set(True)
    bpy.context.view_layer.objects.active = obj
    conf = gpu_setup.confirm_before(scene, "烘焙 %s" % bake_type)
    try:
        bpy.ops.object.bake(type=bake_type)
        path = _save(img, out_dir, name, is_data)
        saved = _verify_saved(img, path) if is_data else {"checked": False, "note": "颜色贴图不做回读比较"}
    finally:
        _cleanup(made)
    rec = {"map": bake_type, "level": level, "size": size, "samples": scene.cycles.samples, "margin_px": bk.margin,
           "file": path, "device": conf, "gpu": gpu, "is_data": is_data, "saved_check": saved,
           "lineage": {"chain": "self_bake", "inputs": []}}
    if saved.get("checked") and not saved.get("ok"):
        rec["warning"] = "数据贴图回读值与烘焙缓冲不一致：保存过程改变了数值。按所用版本文档核对图像保存方式后重新保存，本文件不得交付。"
    return rec


def bake_derived(obj, kind, level, out_dir, distance_L=0.05, L=1.0):
    """曲率、厚度、ID 这类非原生类型：临时把材质输出改接到自发光节点，用 EMIT 烘焙，再恢复原材质。
    CURVATURE：Geometry 节点的 Pointiness；THICKNESS：反向 AO（Ambient Occlusion 节点勾选 Inside）；ID：Object Info 的 Random。
    节点与插口名以所用版本为准：找不到时抛出错误并提示按该版本文档核对，不做猜测。"""
    if kind not in ("CURVATURE", "THICKNESS", "ID"):
        raise ValueError("INPUT_ERROR: kind 须为 CURVATURE、THICKNESS 或 ID")
    restore = []
    for slot in obj.material_slots:
        m = slot.material
        if m is None:
            continue
        nt = m.node_tree
        out = next((n for n in nt.nodes if n.type == "OUTPUT_MATERIAL" and n.is_active_output), None)
        if out is None:
            raise ValueError("INPUT_ERROR: 材质 %r 没有激活的输出节点" % m.name)
        old = out.inputs["Surface"].links[0].from_socket if out.inputs["Surface"].links else None
        emit = nt.nodes.new("ShaderNodeEmission")
        if kind == "CURVATURE":
            src = nt.nodes.new("ShaderNodeNewGeometry")
            sock = src.outputs.get("Pointiness")
        elif kind == "THICKNESS":
            src = nt.nodes.new("ShaderNodeAmbientOcclusion")
            src.inside = True
            src.inputs["Distance"].default_value = distance_L * L
            sock = src.outputs.get("AO")
        else:
            src = nt.nodes.new("ShaderNodeObjectInfo")
            sock = src.outputs.get("Random")
        if sock is None:
            raise ValueError("本版本节点 %s 没有预期的输出插口，按该版本文档核对后再用" % src.bl_idname)
        nt.links.new(sock, emit.inputs["Color"])
        nt.links.new(emit.outputs["Emission"], out.inputs["Surface"])
        restore.append((nt, out, old, [emit, src]))
    try:
        rec = bake_map(obj, "EMIT", level, out_dir, name="%s_%s_%s" % (obj.name.lower(), kind.lower(), level.lower()), data=True,
                       samples=P("render", "bake_samples_ao") if kind == "THICKNESS" else None)
    finally:
        for nt, out, old, nodes in restore:
            if old is not None:
                nt.links.new(old, out.inputs["Surface"])
            for n in nodes:
                nt.nodes.remove(n)
    rec["map"] = kind
    return rec
