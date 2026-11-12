#!/usr/bin/env python3
"""bl_render_review.py —— 审查渲染：固定机位、固定光照、固定通道，GPU 逐次确认（依赖 bpy）。

功能：
  - apply_review_settings：Cycles + GPU、显示变换 Standard、验收采样与分辨率（取自 config/defaults.json，等于交付规格）
  - panorama_cameras：10 个全景机位（前、后、左、右、俯视、仰视、左前、右前、左后、右后）
  - camera_from_registration：把 camera_registration 的冻结相机转成 Blender 相机；adapter_check 做 09 §1.2 自检第 3 项
  - setup_lighting：LA 中性柔光、LB 掠射硬光、LC 逆光、LD 白模、LF 参考匹配光（参数由比较光照求解给出）
  - render_view：渲染并返回带稳定图 ID 的记录；非验收预览必须带“非验收预览”标注，不得作为验收证据
  - render_panorama_set：按审查点渲染图像集
  - render_parity_set：预览器一致性的对照渲染（导入导出的 .glb，对照参数与预览器共用）
适用版本：Blender 3.0 及以上。运行验证范围见 references/blender-implementation.md §9。属性按版本差异先检测再使用。
用法：blender --background file.blend --python bl_render_review.py -- --out DIR --review-point rp02 --L 体长 [--pivot x,y,z] [--lights LA,LB,LC,LD] [--preview 1]
"""
import json
import math
import os
import sys

import numpy as np

try:
    import bpy
    from bpy_extras.object_utils import world_to_camera_view
    from mathutils import Matrix, Vector
    HAVE_BPY = True
except ImportError:
    HAVE_BPY = False

import camera_registration as cr
import gpu_setup
from abs_common import P, require_safe_name

PANORAMA = [  # (名称, az, el)；az=0 为正面（相机在 −Y 侧），与 camera_registration 的约定一致
    ("front", 0, 0), ("back", 180, 0), ("left", -90, 0), ("right", 90, 0), ("top", 0, 85), ("bottom", 0, -85),
    ("front_left", -45, 15), ("front_right", 45, 15), ("back_left", -135, 15), ("back_right", 135, 15)]


def apply_review_settings(scene, acceptance=True, long_edge=None, aspect=(4, 3)):
    """设置验收渲染规格。acceptance=False 仅用于迭代中的快速查看：输出标注为“非验收预览”，不得作为验收证据或最终产物。"""
    gpu = gpu_setup.configure(scene)
    scene.view_settings.view_transform = "Standard"
    scene.view_settings.look = "None"
    scene.view_settings.exposure = scene.view_settings.exposure  # 曝光在验收期间固定，由色彩标尺确定后记录
    scene.view_settings.gamma = 1.0
    c = scene.cycles
    if acceptance:
        c.samples = P("render", "accept_samples")
        if hasattr(c, "use_adaptive_sampling"):
            c.use_adaptive_sampling = True
            c.adaptive_threshold = P("render", "accept_adaptive_threshold")
        le = long_edge or P("render", "accept_long_edge_px")
        scene.render.resolution_percentage = 100
    else:
        c.samples = max(16, P("render", "accept_samples") // 16)
        le = (long_edge or P("render", "accept_long_edge_px")) // 2
        scene.render.resolution_percentage = 100
    w, h = (le, int(round(le * aspect[1] / aspect[0]))) if aspect[0] >= aspect[1] else (int(round(le * aspect[0] / aspect[1])), le)
    scene.render.resolution_x, scene.render.resolution_y = w, h
    scene.render.film_transparent = True
    scene.render.image_settings.file_format = "PNG"
    scene.render.image_settings.color_mode = "RGBA"
    scene.render.image_settings.color_depth = "16"
    # 不遮丑：审查渲染禁用景深虚化、暗角、雾、后期锐化与噪点（04 §9.1）
    scene.render.use_motion_blur = False
    if hasattr(scene.render, "use_compositing"):
        scene.render.use_compositing = False
    if hasattr(scene.render, "use_sequencer"):
        scene.render.use_sequencer = False
    return {"gpu": gpu, "acceptance": bool(acceptance), "samples": c.samples, "resolution": [w, h],
            "label": None if acceptance else P("render", "preview_label")}


def enable_aux_passes(view_layer):
    """辅助通道：法线、深度、对象与材质 ID、AO、alpha（04 §9.1、07 §10.7）。属性按版本检测。"""
    on = {}
    for attr in ("use_pass_normal", "use_pass_z", "use_pass_object_index", "use_pass_material_index", "use_pass_ambient_occlusion",
                 "use_pass_diffuse_color"):
        if hasattr(view_layer, attr):
            setattr(view_layer, attr, True)
            on[attr] = True
    return on


def _new_camera(name):
    cam_data = bpy.data.cameras.new(name)
    cam = bpy.data.objects.new(name, cam_data)
    bpy.context.scene.collection.objects.link(cam)
    cam_data.dof.use_dof = False
    return cam


def _orient(cam_obj, pos, right, fwd, up):
    """Blender 相机局部轴：+X 右、+Y 上、−Z 视线方向。"""
    R = Matrix((Vector(right), Vector(up), -Vector(fwd))).transposed()
    cam_obj.matrix_world = Matrix.Translation(Vector(pos)) @ R.to_4x4()


def panorama_cameras(pivot, L, body_focal_mm=None):
    """建立 10 个全景机位。相机距离取使主体外接尺寸充满画面约 80% 的值；焦距取配置的全身等效焦距。"""
    f = body_focal_mm or P("render", "focal_body_mm")
    for o in [o for o in bpy.data.objects if o.name.startswith("CAM_pano_")]:  # 重建前清除上一组全景相机
        bpy.data.objects.remove(o, do_unlink=True)
    cams = []
    for name, az, el in PANORAMA:
        cam = _new_camera("CAM_pano_" + name)
        cam.data.sensor_fit = "VERTICAL"
        cam.data.sensor_height = 24.0
        cam.data.lens = f
        fov = 2 * math.atan(12.0 / f)
        d = 1.25 * L / (2 * math.tan(fov / 2)) / 0.8
        pos, right, fwd, up = cr.camera_frame(az, el, pivot, d)
        _orient(cam, pos, right, fwd, up)
        cams.append({"id": "pano_" + name, "object": cam.name, "az": az, "el": el, "distance": d})
    return cams


def camera_from_registration(view_id, cam, shift_sign=(-1.0, 1.0), shift_unit="H"):
    """把冻结相机转成 Blender 相机。主点偏移换算成 shift_x/shift_y。

    Blender 的 shift 的符号与所参照的边（高、宽或较长边）须按所用版本核对；本函数按 shift_sign 与 shift_unit（"H"、"W"、"MAX"）设置，
    随后必须调用 adapter_check；不通过时用 adapter_autofix 逐一试验符号与参照边的组合，仍不通过则全部配准与度量作废。
    """
    require_safe_name(view_id)
    o = _new_camera("CAM_ref_" + view_id)
    W, H = cam["width"], cam["height"]
    d = cam["d_L"] * cam["L"]
    pos, right, fwd, up = cr.camera_frame(cam["az"], cam["el"], cam["pivot"], d)
    _orient(o, pos, right, fwd, up)
    f_px = cam["s"] * cr.focal_px(H, cam["fov_v_deg"])
    o.data.sensor_fit = "VERTICAL"
    o.data.sensor_height = 24.0
    if cam["ortho"]:
        o.data.type = "ORTHO"
        o.data.ortho_scale = H / (f_px / d)  # 竖直方向可见的世界长度
    else:
        o.data.lens = f_px * 24.0 / H
    unit = {"H": H, "W": W, "MAX": max(W, H)}[shift_unit]
    o.data.shift_x = shift_sign[0] * cam["du"] / unit
    o.data.shift_y = shift_sign[1] * cam["dv"] / unit
    return o


def adapter_check(cam_obj, cam, markers, scene=None):
    """09 §1.2 自检第 3 项：对一组标记点，脚本投影像素与 Blender 相机投影像素之差不超过适配像素容差。
    返回 {"max_px_err", "ok"}。scene 的渲染分辨率须与 cam 的 width、height 一致。"""
    scene = scene or bpy.context.scene
    W, H = cam["width"], cam["height"]
    if (scene.render.resolution_x, scene.render.resolution_y) != (W, H) or scene.render.resolution_percentage != 100:
        raise ValueError("INPUT_ERROR: 渲染分辨率须与相机参数的工作分辨率一致后再做适配检验")
    u, v, _ = cr.project(np.asarray(markers, dtype=float), cam)
    worst = 0.0
    for (x, y, z), uu, vv in zip(markers, u, v):
        co = world_to_camera_view(scene, cam_obj, Vector((x, y, z)))
        bu, bv = co.x * W, (1.0 - co.y) * H
        worst = max(worst, math.hypot(bu - uu, bv - vv))
    tol = P("metrology", "adapter_pixel_tol")
    return {"max_px_err": worst, "tol": tol, "ok": worst <= tol}


def adapter_autofix(view_id, cam, markers):
    """逐一试验 shift 的符号与参照边组合，返回第一个通过适配检验的相机对象与试验记录；全部不通过返回 (None, 记录)。"""
    tried = []
    for unit in ("H", "W", "MAX"):
        for sx in (-1.0, 1.0):
            for sy in (1.0, -1.0):
                o = camera_from_registration(view_id, cam, (sx, sy), unit)
                bpy.context.view_layer.update()
                r = adapter_check(o, cam, markers)
                tried.append({"shift_sign": [sx, sy], "shift_unit": unit, **r})
                if r["ok"]:
                    return o, tried
                bpy.data.objects.remove(o, do_unlink=True)
    return None, tried


def _set_world(strength):
    """中性白环境光（已白平衡）。返回实际设置的强度；节点按类型查找，找不到时返回 None 并由调用方记录。"""
    scene = bpy.context.scene
    world = scene.world or bpy.data.worlds.new("HELPER_review_world")
    scene.world = world
    world.use_nodes = True
    bg = next((n for n in world.node_tree.nodes if n.type == "BACKGROUND"), None)
    if bg is None:
        return None
    bg.inputs[0].default_value = (1.0, 1.0, 1.0, 1.0)
    bg.inputs[1].default_value = float(strength)
    return float(strength)


def setup_lighting(kind, pivot, L, params=None):
    """建立一种审查光照并返回灯光对象名列表。调用前删除上一种光照（clear_lighting）。
    LA 中性柔光：真实尺寸面光源主光 + 补光 + 环境；LB 掠射硬光：仰角取配置区间；LC 逆光；LD 白模：中性灰漫反射覆盖材质 + 顶光；
    LF 参考匹配光：params 由比较光照求解给出 {"az","el","key_strength","env_strength"}。环境光须已白平衡（08 §5.5）。"""
    params = params or {}
    made = []

    def light(name, ltype, az, el, strength, size=None, dist=3.0):
        ld = bpy.data.lights.new(name, ltype)
        ld.energy = strength
        if size is not None and ltype == "AREA":
            ld.size = size
        if ltype == "SUN" and size is not None:
            ld.angle = size
        o = bpy.data.objects.new(name, ld)
        bpy.context.scene.collection.objects.link(o)
        pos, right, fwd, up = cr.camera_frame(az, el, pivot, dist * L)
        _orient(o, pos, right, fwd, up)
        made.append(o.name)

    # 面光源功率随尺度平方缩放，使不同体量的资产曝光一致。各光照的系数由实测标定：朝主光的白色朗伯卡在 Standard 显示变换下
    # 线性读数约为其反照率的 0.8–0.9 倍（反照率 0.9 的白卡不溢出）。最终曝光仍由色彩标尺确定（08 §5.5）
    area_w = 100.0 * L * L
    if kind == "LA":
        light("LIGHT_LA_key", "AREA", params.get("az", -35), params.get("el", 40), 0.78 * area_w, size=1.5 * L)
        light("LIGHT_LA_fill", "AREA", params.get("az", -35) + 100, 15, 0.12 * area_w, size=2.0 * L)
    elif kind == "LB":
        lo, hi = P("render", "grazing_light_el_deg")
        light("LIGHT_LB_graze", "SUN", params.get("az", -80), params.get("el", (lo + hi) / 2), 2.5, size=math.radians(1.0))
    elif kind == "LC":
        light("LIGHT_LC_back", "AREA", params.get("az", 165), params.get("el", 20), 0.7 * area_w, size=1.0 * L)
        light("LIGHT_LC_fill", "AREA", 0, 10, 0.3 * area_w, size=2.0 * L)
    elif kind == "LD":
        light("LIGHT_LD_top", "AREA", 0, 80, 0.65 * area_w, size=2.5 * L)
    elif kind == "LF":
        for k in ("az", "el", "key_strength"):
            if k not in params:
                raise ValueError("INPUT_ERROR: LF 参考匹配光须给出比较光照求解结果 %s" % k)
        light("LIGHT_LF_key", "SUN", params["az"], params["el"], params["key_strength"], size=math.radians(params.get("sun_angle_deg", 2.0)))
    else:
        raise ValueError("INPUT_ERROR: 未知光照 %r（可用 LA、LB、LC、LD、LF）" % kind)
    # 环境光强度：各光照的固定缺省；LF 取比较光照求解结果。最终曝光由色彩标尺确定（08 §5.5）
    env_default = {"LA": 0.05, "LB": 0.02, "LC": 0.05, "LD": 0.25, "LF": 0.0}[kind]
    _set_world(params.get("env_strength", env_default))
    return made


def clear_lighting():
    for o in [o for o in bpy.data.objects if o.name.startswith("LIGHT_")]:
        bpy.data.objects.remove(o, do_unlink=True)


def set_clay_override(view_layer, enable=True):
    """LD 白模：中性灰漫反射覆盖材质。"""
    if not enable:
        view_layer.material_override = None
        return None
    m = bpy.data.materials.get("HELPER_clay") or bpy.data.materials.new("HELPER_clay")
    m.use_nodes = True
    bsdf = next((n for n in m.node_tree.nodes if n.type == "BSDF_PRINCIPLED"), None)
    if bsdf is not None:
        for sock, val in (("Base Color", (0.18, 0.18, 0.18, 1.0)), ("Roughness", 0.6)):
            if bsdf.inputs.get(sock) is not None:
                bsdf.inputs[sock].default_value = val
    view_layer.material_override = m
    return m.name


def render_view(scene, cam_obj_name, out_dir, image_id, settings_record, purpose="验收渲染"):
    """渲染一张图。image_id 为稳定图 ID（审查点_机位_光照_轮次）；返回记录含设备确认。"""
    require_safe_name(image_id)
    scene.camera = bpy.data.objects[cam_obj_name]
    conf = gpu_setup.confirm_before(scene, purpose)
    label = settings_record.get("label")
    fname = image_id + ("__%s" % "preview_not_for_acceptance" if label else "") + ".png"
    path = os.path.join(out_dir, fname)
    scene.render.filepath = path
    bpy.ops.render.render(write_still=True)
    return {"image_id": image_id, "file": path, "camera": cam_obj_name, "device": conf, "acceptance": label is None,
            "label": label, "samples": scene.cycles.samples, "resolution": settings_record["resolution"]}


def render_panorama_set(scene, pivot, L, out_dir, review_point, round_no=1, lights=("LA",), acceptance=True, light_params=None):
    """按审查点渲染 10 个全景机位 × 指定光照，返回 {"settings": 渲染设置记录, "images": 图像记录列表}。始终使用完整的验收或预览规格，不接受降低分辨率的参数。"""
    require_safe_name(review_point)
    os.makedirs(out_dir, exist_ok=True)
    rec = apply_review_settings(scene, acceptance)
    cams = panorama_cameras(pivot, L)
    out = []
    for lk in lights:
        clear_lighting()
        setup_lighting(lk, pivot, L, (light_params or {}).get(lk))
        set_clay_override(bpy.context.view_layer, lk == "LD")
        for c in cams:
            out.append(render_view(scene, c["object"], out_dir, "%s_%s_%s_r%d" % (review_point, c["id"], lk.lower(), round_no), rec))
    set_clay_override(bpy.context.view_layer, False)
    return {"settings": rec, "images": out}


def render_parity_set(glb_path, parity, out_dir):
    """预览器一致性的 Blender 侧对照渲染（references/previewer.md §5）：在一个临时场景里导入导出的 .glb（静止姿势），
    按对照参数 parity（scripts/preview_parity.py spec 的输出）设置一盏平行光、均匀白色环境光、曝光与机位，
    每个机位渲染一张带透明通道的图与一张材质序号图。验收采样与 Standard 显示变换；分辨率取 parity 的 width、height。
    结束后删除临时场景与导入的数据，当前场景不变。返回 {"images": [{"view", "file", "index_file", "device"}…]}。"""
    if not HAVE_BPY:
        raise RuntimeError("本函数须在 Blender 内运行")
    import bl_light
    os.makedirs(out_dir, exist_ok=True)
    win = bpy.context.window
    prev_scene = win.scene if win else bpy.context.scene
    before = {k: set(getattr(bpy.data, k)) for k in ("objects", "meshes", "materials", "images", "armatures", "actions", "cameras", "lights", "worlds", "collections", "textures")}
    sc = bpy.data.scenes.new("HELPER_parity")
    out = []
    try:
        if win:
            win.scene = sc
        with bpy.context.temp_override(scene=sc, collection=sc.collection, view_layer=sc.view_layers[0]):
            bpy.ops.import_scene.gltf(filepath=glb_path)
            for o in sc.objects:
                if o.type == "ARMATURE":
                    o.data.pose_position = "REST"
            rec = apply_review_settings(sc, True)
            sc.render.resolution_x, sc.render.resolution_y, sc.render.resolution_percentage = int(parity["width"]), int(parity["height"]), 100
            sc.render.film_transparent = True
            sc.view_settings.exposure = math.log2(float(parity.get("exposure", 1.0)))
            world = bpy.data.worlds.new("HELPER_parity_world")
            world.use_nodes = True
            bg = next(n for n in world.node_tree.nodes if n.type == "BACKGROUND")
            bg.inputs[0].default_value = (1.0, 1.0, 1.0, 1.0)
            bg.inputs[1].default_value = float(parity["ambient"])
            sc.world = world
            pivot, d = parity["pivot"], float(parity["distance"])
            sun = parity["sun"]
            ld = bpy.data.lights.new("LIGHT_parity_sun", "SUN")
            ld.energy = float(sun["strength"])
            ld.angle = math.radians(0.5)
            lo = bpy.data.objects.new("LIGHT_parity_sun", ld)
            sc.collection.objects.link(lo)
            _orient(lo, *cr.camera_frame(float(sun["az"]), float(sun["el"]), pivot, 4.0 * d))
            fov = math.radians(float(parity["fov_v_deg"]))
            for v in parity["views"]:
                cd = bpy.data.cameras.new("CAM_" + v["id"])
                cd.sensor_fit = "VERTICAL"; cd.sensor_height = 24.0; cd.lens = 12.0 / math.tan(fov / 2.0)
                cd.clip_start, cd.clip_end = d / 100.0, d * 100.0
                co = bpy.data.objects.new("CAM_" + v["id"], cd)
                sc.collection.objects.link(co)
                _orient(co, *cr.camera_frame(float(v["az"]), float(v["el"]), pivot, d))
                bpy.context.view_layer.update()
                r = render_view(sc, co.name, out_dir, v["id"] + "_blender", rec)
                ix = bl_light.render_index_map(co.name, out_dir, v["id"])
                out.append({"view": v["id"], "file": r["file"], "index_file": ix["file"], "device": r["device"], "samples": r["samples"]})
    finally:
        if win:
            win.scene = prev_scene
        bpy.data.scenes.remove(sc)
        for k, old in before.items():
            coll = getattr(bpy.data, k)
            for x in [x for x in coll if x not in old]:
                try:
                    coll.remove(x)
                except (RuntimeError, ReferenceError):
                    pass
    return {"op": "render", "step": "parity_set", "glb": glb_path, "images": out}


def main(argv):
    if not HAVE_BPY:
        print("本脚本须在 Blender 内运行")
        return 2
    args = argv[argv.index("--") + 1:] if "--" in argv else []
    opt = dict(zip(args[::2], args[1::2]))
    for k in ("--out", "--review-point", "--L"):
        if k not in opt:
            print("INPUT_ERROR: 需要 --out DIR --review-point ID --L 体长 [--pivot x,y,z] [--lights LA,LB,LC,LD] [--preview 1]")
            return 2
    pivot = [float(x) for x in opt.get("--pivot", "0,0,0").split(",")]
    res = render_panorama_set(bpy.context.scene, pivot, float(opt["--L"]), opt["--out"], opt["--review-point"],
                              lights=tuple(opt.get("--lights", "LA").split(",")), acceptance=opt.get("--preview", "0") != "1")
    with open(os.path.join(opt["--out"], opt["--review-point"] + "_images.json"), "w", encoding="utf-8") as f:
        json.dump(res, f, ensure_ascii=False, indent=1)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
