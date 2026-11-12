#!/usr/bin/env python3
"""bl_light.py —— 比较光照求解与校色所需的测量渲染（依赖 bpy；求解在 light_color_solve.py，已在无 Blender 环境自检）。

流程（细则 08 §5.5、§6；顺序：色彩标尺 → 光照 → 校色）：
  render_normal_map     在冻结的匹配相机下渲染相机空间法线图（覆盖材质：法线经世界到相机的变换后以自发光输出，不受光照影响）
  render_index_map      同机位渲染材质序号图（覆盖材质输出材质序号），用于按材质单元分组像素
  measure_view          读入某次渲染与法线图、序号图，计算每个材质的明暗比（方位、高度）与受光像素的中位色
  solve_view            用参考图在同一组像素上的明暗比求主光方位、仰角与主光环境光比；结果换算成世界方位后交 bl_render_review.setup_lighting("LF", …)
  correction_round      把各材质单元“渲染中位色、参考共识色、当前设计色”组织成 light_color_solve.color_round 的输入并返回一轮修正
相机必须是配准后冻结的相机（bl_render_review.camera_from_registration）；参考图与渲染图分辨率一致。相机变动后光照须重新求解。
适用版本：Blender 3.0 及以上。运行验证范围见 references/blender-implementation.md §9。覆盖材质的节点按类型创建并检测插口；渲染结果回读后核对法线图的模长（应约为 1），不满足时 ok=False。
"""
import math
import os

import numpy as np

import bl_util as bu
import color_tools as ct
import light_color_solve as lcs
from abs_common import read_png

bpy = bu.bpy


def _override_material(name, build):
    m = bpy.data.materials.get(name) or bpy.data.materials.new(name)
    m.use_nodes = True
    nt = m.node_tree
    for n in list(nt.nodes):
        nt.nodes.remove(n)
    out = nt.nodes.new("ShaderNodeOutputMaterial")
    em = nt.nodes.new("ShaderNodeEmission")
    em.inputs["Strength"].default_value = 1.0
    nt.links.new(em.outputs[0], out.inputs["Surface"])
    build(nt, em)
    return m


def _render_override(scene, cam_name, material, path):
    """用覆盖材质渲染一帧：Standard 显示变换、无降噪、关闭色彩后处理，16 位 PNG。恢复原设置后返回路径。"""
    vl = bpy.context.view_layer
    keep = (vl.material_override, scene.camera, scene.render.filepath, scene.view_settings.view_transform, scene.render.image_settings.color_depth,
            scene.render.image_settings.file_format, scene.render.image_settings.color_mode, getattr(scene.cycles, "use_denoising", None), scene.render.film_transparent)
    try:
        vl.material_override = material
        scene.camera = bu.obj(cam_name)
        scene.view_settings.view_transform = "Standard"
        st = scene.render.image_settings
        st.file_format, st.color_mode, st.color_depth = "PNG", "RGBA", "16"
        scene.render.film_transparent = True
        if keep[7] is not None:
            scene.cycles.use_denoising = False
        scene.render.filepath = path
        bpy.ops.render.render(write_still=True)
    finally:
        vl.material_override, scene.camera, scene.render.filepath = keep[0], keep[1], keep[2]
        scene.view_settings.view_transform = keep[3]
        scene.render.image_settings.file_format, scene.render.image_settings.color_mode, scene.render.image_settings.color_depth = keep[5], keep[6], keep[4]
        if keep[7] is not None:
            scene.cycles.use_denoising = keep[7]
        scene.render.film_transparent = keep[8]
    return path


def render_normal_map(cam_name, out_dir, image_id):
    """输出 PNG 的 RGB = 相机空间法线 × 0.5 + 0.5（线性值；读回时须先把显示编码转回线性）。返回记录含回读的法线模长中位数。"""
    bu.need_bpy()

    def build(nt, em):
        geo = nt.nodes.new("ShaderNodeNewGeometry")
        vt = nt.nodes.new("ShaderNodeVectorTransform")
        vt.vector_type, vt.convert_from, vt.convert_to = "NORMAL", "WORLD", "CAMERA"
        mul = nt.nodes.new("ShaderNodeVectorMath"); mul.operation = "MULTIPLY_ADD"
        mul.inputs[1].default_value = (0.5, 0.5, -0.5)      # 假定渲染器的相机空间以视线方向为 +Z：取反后朝向相机为正；假定不成立时由回读的 facing_camera_fraction 判出
        mul.inputs[2].default_value = (0.5, 0.5, 0.5)
        nt.links.new(geo.outputs["Normal"], vt.inputs["Vector"])
        nt.links.new(vt.outputs["Vector"], mul.inputs[0])
        nt.links.new(mul.outputs["Vector"], em.inputs["Color"])
    m = _override_material("HELPER_normal_override", build)
    path = _render_override(bpy.context.scene, cam_name, m, os.path.join(out_dir, image_id + "_normal.png"))
    N, mask = load_normal_map(path)
    med = float(np.median(np.linalg.norm(N[mask], axis=1))) if mask.any() else 0.0
    facing = float((N[mask][:, 2] > 0).mean()) if mask.any() else 0.0
    return {"op": "render", "step": "normal_map", "file": path, "normal_length_median": med, "facing_camera_fraction": facing,
            "ok": abs(med - 1.0) < 0.05 and facing > 0.95,
            "note": "模长偏离 1 或朝向相机的比例过低：覆盖材质的向量变换在所用版本与预期不符（相机空间 Z 轴符号、显示编码），核对后修正再用"}


def load_normal_map(path):
    """读回法线图：显示编码 → 线性 → [−1, 1]。返回 (N (H, W, 3), 前景掩膜)。"""
    a = read_png(path)
    full = 65535.0 if a.dtype == np.uint16 else 255.0
    rgb = np.asarray(ct.srgb_to_linear(a[..., :3] / full), dtype=np.float64)
    mask = (a[..., 3] > 0.5 * full) if a.shape[2] == 4 else np.ones(a.shape[:2], dtype=bool)
    return rgb * 2.0 - 1.0, mask


def render_index_map(cam_name, out_dir, image_id):
    """材质序号图：RGB 的 R 通道线性值 = (材质槽序号 + 1) ÷ 64。每个对象的材质槽序号独立，对象间用对象序号区分时另行设置 pass_index。"""
    bu.need_bpy()

    def build(nt, em):
        info = nt.nodes.new("ShaderNodeObjectInfo")
        sock = info.outputs.get("Material Index")
        if sock is None:
            raise ValueError("本版本的 Object Info 节点没有 Material Index 输出，按该版本文档核对")
        add = nt.nodes.new("ShaderNodeMath"); add.operation = "ADD"; add.inputs[1].default_value = 1.0
        div = nt.nodes.new("ShaderNodeMath"); div.operation = "DIVIDE"; div.inputs[1].default_value = 64.0
        nt.links.new(sock, add.inputs[0]); nt.links.new(add.outputs[0], div.inputs[0])
        nt.links.new(div.outputs[0], em.inputs["Color"])
    m = _override_material("HELPER_index_override", build)
    path = _render_override(bpy.context.scene, cam_name, m, os.path.join(out_dir, image_id + "_index.png"))
    return {"op": "render", "step": "index_map", "file": path}


def load_index_map(path):
    """读回序号图：返回 (整数序号图，背景与边缘混合像素为 −1)。边缘抗锯齿产生的非整数值被剔除。"""
    a = read_png(path)
    full = 65535.0 if a.dtype == np.uint16 else 255.0
    v = np.asarray(ct.srgb_to_linear(a[..., 0] / full), dtype=np.float64) * 64.0 - 1.0
    idx = np.rint(v).astype(np.int64)
    ok = (np.abs(v - idx) < 0.08) & ((a[..., 3] > 0.98 * full) if a.shape[2] == 4 else True)
    idx[~ok] = -1
    return idx


def _linear_image(path):
    a = read_png(path)
    full = 65535.0 if a.dtype == np.uint16 else 255.0
    return np.asarray(ct.srgb_to_linear(a[..., :3] / full), dtype=np.float64)


def measure_view(image_png, normal_png, index_png, slots):
    """slots：{材质单元 ID: 材质槽序号}。image_png 可以是渲染图，也可以是同分辨率、同相机的参考图（参考图只做比较目标）。
    返回每个材质单元的明暗比与受光像素（法线与视线夹角小、亮度在中上分位）的显示编码中位色。"""
    img = _linear_image(image_png)
    N, mask = load_normal_map(normal_png)
    idx = load_index_map(index_png)
    if img.shape[:2] != N.shape[:2] or idx.shape != N.shape[:2]:
        raise ValueError("INPUT_ERROR: 图像、法线图与序号图的分辨率不一致")
    lum = lcs._lum(img)
    out = {}
    for unit, s in slots.items():
        m = (idx == int(s)) & mask
        if m.sum() < 200:
            out[unit] = {"pixels": int(m.sum()), "ratios": None, "lit_median_srgb": None, "note": "像素不足，不参与求解"}
            continue
        lit = m & (lum >= np.percentile(lum[m], 40)) & (lum <= np.percentile(lum[m], 95))
        med = np.median(img[lit], axis=0)
        out[unit] = {"pixels": int(m.sum()), "ratios": lcs.lighting_ratios(lum, N, m),
                     "lit_median_srgb": np.clip(ct.linear_to_srgb(np.clip(med, 0, 1)), 0, 1).tolist()}
    return out


def solve_view(reference_png, normal_png, index_png, slots, cam_name):
    """对面积最大的材质单元求解比较光照；返回相机空间解与换算后的世界方位、仰角（供 setup_lighting 的 LF 使用）。"""
    bu.need_bpy()
    ref = measure_view(reference_png, normal_png, index_png, slots)
    cand = [(v["pixels"], k) for k, v in ref.items() if v["ratios"] and (v["ratios"]["azimuth"] or v["ratios"]["height"])]
    if not cand:
        raise ValueError("INPUT_ERROR: 没有可用于求解的材质单元")
    unit = max(cand)[1]
    N, mask = load_normal_map(normal_png)
    idx = load_index_map(index_png)
    sol = lcs.solve_lighting(ref[unit]["ratios"], N, (idx == int(slots[unit])) & mask)
    d_cam = lcs._key_dir(sol["best"]["az"], sol["best"]["el"])
    cam = bu.obj(cam_name)
    R = np.array(cam.matrix_world.to_3x3())
    d_world = R @ np.array([d_cam[0], d_cam[1], d_cam[2]])       # 相机局部 +Z 指向相机后方，即朝向观察者一侧
    el_w = math.degrees(math.asin(float(np.clip(d_world[2], -1, 1))))
    az_w = math.degrees(math.atan2(float(d_world[0]), float(-d_world[1])))   # 与 camera_registration 的方位约定一致：0 为 −Y 侧，正值转向 +X
    return {"op": "fit", "step": "lighting_solve", "unit": unit, "camera_space": sol, "world": {"az": az_w, "el": el_w},
            "lf_params": {"az": az_w, "el": el_w, "key_strength": None, "env_strength": None, "key_env_ratio": sol["best"]["key_env_ratio"]},
            "ok": sol["ok"], "note": "key_strength 与 env_strength 的绝对值由色彩标尺与全局曝光确定，二者之比取 key_env_ratio；渲染后用 measure_view 实测复核明暗比"}


def correction_round(render_measure, reference_measure, units):
    """units：[{"id","hex","role","anchor_hex","area_frac","neutral"}]（取自材质规格表）。返回 light_color_solve.color_round 的结果。"""
    parts = []
    for u in units:
        a, b = render_measure.get(u["id"]), reference_measure.get(u["id"])
        if not a or not b or a["lit_median_srgb"] is None or b["lit_median_srgb"] is None:
            continue
        parts.append(dict(u, render_srgb=a["lit_median_srgb"], ref_srgb=b["lit_median_srgb"]))
    if not parts:
        raise ValueError("INPUT_ERROR: 没有同时在渲染与参考中可测的材质单元")
    return dict(lcs.color_round(parts), op="repair", step="color_round", measured_units=[p["id"] for p in parts])
