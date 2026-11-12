#!/usr/bin/env python3
"""bl_checks.py —— Blender 场景的数据审查校验器（依赖 bpy）。每个函数返回 abs_common.checker_result 记录。

覆盖：
  - 硬性规则扫描：贴图谱系不得含参考图像素（04 §0.5、V18 谱系）、材质组隔离（01 §6、V10）、金属度二值（08 §5.3）、
    色彩空间（08 §5.5）、对象命名前缀与变形性质分离（07 §4.3）
  - 融合与衔接（02 §16.1）：体表水密与单一流形、零悬空、零非预期相交、硬构件深植、眼睑同心、口腔包络、肢根间距
  - R0（07 §4.2、§4.4）：变换已应用、对称、四边面占比、极点
  - R2（07 §6.9）：权重和、影响数、白名单串扰、刚性件单骨
  - 冻结回归（04 §0.3）：编辑区域外顶点位移
适用版本：Blender 3.0 及以上。运行验证范围见 references/blender-implementation.md §9；首次使用前在 Blender 内运行 selfproof() 完成本文件检查器的自证。
每个检查器先过自证（09 §6）：selfproof() 用带单一缺陷的对照几何逐个证明检查器分辨得出好坏，未通过者一律输出“不可判断”。
门限一律从验收契约读取（contract.threshold），没有契约时不得判定通过。
用法：blender --background file.blend --python bl_checks.py -- --contract DIR --spec asset_spec.json --out report.json
"""
import json
import sys

import numpy as np

try:
    import bmesh
    import bpy
    from mathutils import Vector
    HAVE_BPY = True
except ImportError:
    HAVE_BPY = False

import bl_measure as bm
import contract as contract_mod
import metrics_mesh as mm
from abs_common import FAIL, P, PASS, UNDECIDABLE, checker_result, exit_code, log_line, sha256_file

PREFIXES = ("BODY_", "RIGID_", "EYE_", "TEETH_", "TONGUE_", "MEMB_", "COVER_", "PROP_")
_CERTIFIED = set()


_PROVING = [False]


def _th(contract_dir, key):
    """门限取自验收契约。仅在自证过程中允许传入 {键: 值} 字典（自证用配置缺省值，不代表任何资产的门限）。"""
    if isinstance(contract_dir, dict):
        if not _PROVING[0]:
            raise ValueError("INPUT_ERROR: 门限必须来自验收契约目录")
        return contract_dir[key]
    return contract_mod.threshold(contract_dir, key)


def _guard(checker_id):
    """未通过自证的检查器一律输出“不可判断”（09 §6.5）。自证过程中放行被测函数本身。"""
    if _PROVING[0] or checker_id in _CERTIFIED:
        return None
    return checker_result(checker_id, UNDECIDABLE, fail_code="CHECKER_UNCERTIFIED")


def _sel(collection, names):
    return [x for x in collection if names is None or x.name in names]


# ---------------- 硬性规则扫描 ----------------

def check_texture_lineage(reference_hashes, lineage, names=None):
    """每张贴图登记生成链；输入中不得含参考图像素。reference_hashes：契约输入指纹的哈希集合；
    lineage：{图像名: {"chain": "procedural|script|self_bake", "inputs": [文件路径…]}}（来自规格文件的来源登记）。
    chain 含义：procedural 程序化节点或程序生成；script 按测得的统计值由脚本生成；self_bake 由模型自身烘焙。names 仅供自证限定范围。"""
    g = _guard("HARD.texture_lineage")
    if g:
        return g
    bad, missing = [], []
    for img in _sel(bpy.data.images, names):
        if img.type in ("RENDER_RESULT", "COMPOSITING") or img.name in ("Render Result", "Viewer Node"):
            continue
        entry = lineage.get(img.name)
        if entry is None:
            missing.append(img.name)
            continue
        if entry.get("chain") not in ("procedural", "script", "self_bake"):
            bad.append((img.name, "生成链非法"))
        path = bpy.path.abspath(img.filepath) if img.filepath else ""
        for p in [path] + list(entry.get("inputs", [])):
            try:
                if p and sha256_file(p) in reference_hashes:
                    bad.append((img.name, "与参考图哈希相同: %s" % p))
            except OSError:
                pass
    ok = not bad and not missing
    return checker_result("HARD.texture_lineage", PASS if ok else FAIL, {"violations": bad, "unregistered": missing},
                          "全部贴图已登记生成链且不含参考图", fail_code=None if ok else "BELOW_THRESHOLD",
                          note="同时运行 metrics_image.bandpass_ncc 对 albedo 与参考同区域做带通互相关（V18）")


def check_no_background_image_in_materials():
    """参考图只允许作视口背景或空物体图像：不得出现在任何材质节点、笔刷纹理或模板遮罩中。"""
    used = []
    for mat in bpy.data.materials:
        if mat.use_nodes and mat.node_tree:
            for n in mat.node_tree.nodes:
                if n.type == "TEX_IMAGE" and n.image is not None:
                    used.append((mat.name, n.image.name))
    brush_tex = [b.name for b in bpy.data.brushes if getattr(b, "texture", None) is not None and getattr(b.texture, "type", "") == "IMAGE"]
    return checker_result("HARD.image_usage_inventory", PASS, {"material_images": used, "brush_image_textures": brush_tex},
                          "清单交 check_texture_lineage 逐项核对；笔刷图像纹理须为空或为程序化产物",
                          note="本项只列清单，判定由谱系检查完成")


def check_material_isolation(required_groups, names=None):
    """材质组隔离：required_groups 为规格登记的材质组清单 {材质组名（等于材质名）: [对象名…]}；整只动物不得共用一个材质。"""
    g = _guard("V10.material_isolation")
    if g:
        return g
    slots = {}
    for o in _sel(bpy.data.objects, names):
        if o.type in ("MESH", "CURVES", "CURVE"):
            slots[o.name] = [s.material.name for s in o.material_slots if s.material]
    used = {m for v in slots.values() for m in v}
    missing = sorted(g for g in required_groups if g not in used)
    single = len(used) <= 1 and len(required_groups) > 1
    ok = not missing and not single
    return checker_result("V10.material_isolation", PASS if ok else FAIL, {"missing_groups": missing, "materials_in_use": sorted(used)},
                          "材质槽与登记清单一致，各材质组独立", fail_code=None if ok else "BELOW_THRESHOLD")


def check_metallic_binary(metal_materials=(), names=None):
    """金属度二值化：动物材质一律为 0；穿戴物金属件与设定为金属质的非生物部件为 1；不允许中间常数值。"""
    g = _guard("HARD.metallic_binary")
    if g:
        return g
    bad = []
    for mat in _sel(bpy.data.materials, names):
        if not (mat.use_nodes and mat.node_tree):
            continue
        for n in mat.node_tree.nodes:
            if n.type == "BSDF_PRINCIPLED":
                sock = n.inputs.get("Metallic")
                if sock is None or sock.is_linked:
                    continue  # 由遮罩驱动的金属/介电切换另由贴图检查
                v = float(sock.default_value)
                want = 1.0 if mat.name in metal_materials else 0.0
                if abs(v - want) > 1e-6:
                    bad.append((mat.name, v))
    return checker_result("HARD.metallic_binary", PASS if not bad else FAIL, bad, "动物材质 0；登记的金属件 1",
                          fail_code=None if not bad else "BELOW_THRESHOLD")


def check_colorspaces(data_image_names, names=None):
    """颜色贴图为 sRGB，数据贴图（法线、粗糙度、金属度、AO、高度、掩膜、方向）为 Non-Color。"""
    g = _guard("HARD.colorspace")
    if g:
        return g
    bad = []
    for img in _sel(bpy.data.images, names):
        if img.name in ("Render Result", "Viewer Node"):
            continue
        cs = img.colorspace_settings.name
        if img.name in data_image_names and cs != "Non-Color":
            bad.append((img.name, cs, "应为 Non-Color"))
        if img.name not in data_image_names and cs == "Non-Color":
            bad.append((img.name, cs, "颜色贴图应为 sRGB"))
    vt = bpy.context.scene.view_settings.view_transform
    if vt != "Standard":
        bad.append(("scene.view_settings.view_transform", vt, "应为 Standard"))
    return checker_result("HARD.colorspace", PASS if not bad else FAIL, bad, "颜色 sRGB，数据 Non-Color，显示变换 Standard",
                          fail_code=None if not bad else "BELOW_THRESHOLD")


def check_object_naming(names=None):
    """按变形性质分对象并加前缀（07 §4.3）；不同变形性质不得合并。辅助对象用 HELPER_、REF_、RULER_ 前缀，碰撞体用 COL_ 前缀。"""
    g = _guard("R0.object_naming")
    if g:
        return g
    bad = [o.name for o in _sel(bpy.data.objects, names) if o.type == "MESH" and not o.name.startswith(PREFIXES) and not o.name.startswith(("REF_", "RULER_", "HELPER_", "COL_"))]
    return checker_result("R0.object_naming", PASS if not bad else FAIL, bad, "网格对象以 %s 之一为前缀" % "、".join(PREFIXES),
                          fail_code=None if not bad else "BELOW_THRESHOLD")


# ---------------- 融合与衔接（02 §16.1） ----------------

def check_watertight(body_name, registered_opening_loops=0):
    """体表水密：主体皮肤为单一连通分量；除登记开口外无边界边；无非流形边、重合顶点、退化面、翻转法线。"""
    g = _guard("SEAM.watertight")
    if g:
        return g
    import bl_util
    obj = bpy.data.objects.get(body_name)
    if obj is None:
        return checker_result("SEAM.watertight", UNDECIDABLE, fail_code="REGION_NOT_FOUND", note="对象 %s 不存在" % body_name)
    # 按多边形的边检查流形性（三角化对角线不是网格边）；带修改器时检查评估后的网格
    h = bl_util.polygon_health(obj, evaluated=bool(obj.modifiers))
    ok = (h["components"] == 1 and h["nonmanifold_edges"] == 0 and h["degenerate_faces"] == 0 and h["duplicate_vertices"] == 0
          and h["inconsistent_edges"] == 0 and (h["boundary_edges"] == 0 or registered_opening_loops > 0))
    note = "存在登记开口时，边界边须全部属于登记开口并由下层结构封闭，另行逐环核对" if registered_opening_loops else ""
    return checker_result("SEAM.watertight", PASS if ok else FAIL, h, "单一连通分量、无边界边（登记开口除外）、无非流形",
                          fail_code=None if ok else "BELOW_THRESHOLD", note=note)


def check_root_anchors(anchors, delta_max_by_anchor):
    """零悬空：所有附件根部基准点相对宿主的有符号距离满足 −δ_max ≤ Φ_host ≤ 0。
    anchors：[{"id", "host": 宿主对象名, "point": [x,y,z]}]；delta_max_by_anchor：{id: δ_max}（由规格按根部半径与深植量给出）。"""
    g = _guard("SEAM.root_anchor")
    if g:
        return g
    bad, vals = [], {}
    for a in anchors:
        phi = bm.signed_distance(a["host"], a["point"])
        vals[a["id"]] = phi
        if not mm.root_anchor_ok(phi, delta_max_by_anchor[a["id"]]):
            bad.append(a["id"])
    return checker_result("SEAM.root_anchor", PASS if not bad else FAIL, {"phi": vals, "violations": bad}, "−δ_max ≤ Φ_host ≤ 0",
                          fail_code=None if not bad else "BELOW_THRESHOLD", note="不满足者沿宿主表面最近点法线逆向吸附后复检")


def check_no_unexpected_intersection(pairs):
    """零非预期相交：剔除登记的根部焊接区后，各对区域之间无三角面相交。
    pairs：[{"a": region, "b": region, "exclude_a": [...], "exclude_b": [...]}]。"""
    g = _guard("SEAM.intersection")
    if g:
        return g
    hits = {}
    for p in pairs:
        n = bm.bvh_overlap(tuple(p["a"]), tuple(p["b"]), p.get("exclude_a"), p.get("exclude_b"))
        if n:
            hits["%s × %s" % (p["a"], p["b"])] = n
    return checker_result("SEAM.intersection", PASS if not hits else FAIL, hits, "重叠三角对数 = 0",
                          fail_code=None if not hits else "BELOW_THRESHOLD")


def check_eyelid_concentric(lid_region, eye_center, eye_radius, contract_dir):
    """眼睑同心：眼睑内表面顶点到 C_eye 的距离 d 满足 R_eye ≤ d ≤ R_eye + δ_lid。睁、闭眼两种状态各调用一次。"""
    g = _guard("SEAM.eyelid_concentric")
    if g:
        return g
    V, _, idx = bm._region_mesh(tuple(lid_region))
    d = np.linalg.norm(V[idx] - np.asarray(eye_center, dtype=float), axis=1)
    delta = _th(contract_dir, "seam.eyelid_shell_delta") * eye_radius
    lo, hi = float(d.min()), float(d.max())
    ok = lo >= eye_radius - 1e-9 and hi <= eye_radius + delta + 1e-9
    return checker_result("SEAM.eyelid_concentric", PASS if ok else FAIL, [lo, hi], [eye_radius, eye_radius + delta],
                          fail_code=None if ok else "BELOW_THRESHOLD", note="不通过则以 C_eye 为球心重新生成同心壳")


def check_inside_cavity(part_name, cavity_name):
    """口腔包络：舌等部件的全部顶点位于口腔内部空间网格之内。"""
    g = _guard("SEAM.inside_cavity")
    if g:
        return g
    V, _ = bm.mesh_arrays(part_name)
    outside = int(sum(0 if bm.point_inside(cavity_name, v) else 1 for v in V))
    return checker_result("SEAM.inside_cavity", PASS if outside == 0 else FAIL, {"outside_vertices": outside}, "= 0",
                          fail_code=None if outside == 0 else "BELOW_THRESHOLD")


def check_limb_root_spacing(center_l, radius_l, center_r, radius_r):
    """肢根间距：左右肩、髋的肢根中心间距不得小于两肢根最大半径之和；具体以相交检测为准。"""
    g = _guard("SEAM.limb_root_spacing")
    if g:
        return g
    d = float(np.linalg.norm(np.asarray(center_l, dtype=float) - np.asarray(center_r, dtype=float)))
    ok = d >= radius_l + radius_r
    return checker_result("SEAM.limb_root_spacing", PASS if ok else FAIL, d, ">= %.6g" % (radius_l + radius_r),
                          fail_code=None if ok else "BELOW_THRESHOLD")


def check_ground_contact(foot_points, L, contract_dir, ground_z=0.0):
    """着地：足底接触点与地面的高度差在容差内，悬空与穿入均计。"""
    g = _guard("SEAM.ground_contact")
    if g:
        return g
    tol = _th(contract_dir, "seam.ground_contact_tol") * L
    worst = max(abs(float(p[2]) - ground_z) for p in foot_points)
    return checker_result("SEAM.ground_contact", PASS if worst <= tol else FAIL, worst / L, "<= %s L" % _th(contract_dir, "seam.ground_contact_tol"),
                          fail_code=None if worst <= tol else "BELOW_THRESHOLD")


# ---------------- R0 与 R2 ----------------

def check_transforms_applied(names):
    """变换已应用：缩放 = 1、旋转 = 0、无负缩放（07 §4.2）。"""
    g = _guard("R0.transforms_applied")
    if g:
        return g
    bad = []
    for n in names:
        o = bpy.data.objects[n]
        if any(abs(s - 1.0) > 1e-6 for s in o.scale) or any(abs(r) > 1e-6 for r in o.rotation_euler) or min(o.scale) < 0:
            bad.append(n)
    return checker_result("R0.transforms_applied", PASS if not bad else FAIL, bad, "缩放 = 1、旋转 = 0、无负缩放",
                          fail_code=None if not bad else "BELOW_THRESHOLD")


def check_topology_numbers(body_name, contract_dir):
    """拓扑数值化：四边面占比；极点清单交由规格登记的主变形区核对。"""
    g = _guard("R0.topology")
    if g:
        return g
    me = bpy.data.objects[body_name].data
    quads = sum(1 for p in me.polygons if len(p.vertices) == 4)
    ratio = quads / max(len(me.polygons), 1)
    lim = _th(contract_dir, "rig_anim.quad_ratio_min")
    bmh = bmesh.new()
    bmh.from_mesh(me)
    poles = [v.index for v in bmh.verts if len(v.link_edges) not in (4,) and not v.is_boundary]
    bmh.free()
    return checker_result("R0.topology", PASS if ratio >= lim else FAIL, {"quad_ratio": ratio, "pole_count": len(poles)}, ">= %s" % lim,
                          fail_code=None if ratio >= lim else "BELOW_THRESHOLD", note="极点不得位于关节、口角、眼周的主变形区，按顶点组核对")


def check_symmetry(body_name, L, contract_dir, axis=0):
    """绑定姿势下的镜像顶点配对误差（07 §4.2）。"""
    g = _guard("R0.symmetry")
    if g:
        return g
    V, _ = bm.mesh_arrays(body_name)
    err = mm.mirror_pair_error(V, axis) / L
    lim = _th(contract_dir, "rig_anim.mirror_pair_tol")
    return checker_result("R0.symmetry", PASS if err < lim else FAIL, err, "< %s L" % lim, fail_code=None if err < lim else "BELOW_THRESHOLD")


def check_weights(body_name, whitelist, rigid_objects, contract_dir):
    """权重：每顶点权重和 = 1 ± tol；影响数 ≤ 上限；白名单之外的权重 = 0；刚性件目标骨权重 = 1.0。
    whitelist：{区域顶点组名: [允许的骨名…]}；rigid_objects：{对象名: 骨名}。"""
    g = _guard("R2.weights")
    if g:
        return g
    obj = bpy.data.objects[body_name]
    tol = _th(contract_dir, "rig_anim.weight_sum_tol")
    max_inf = _th(contract_dir, "seam.skin_influences_max")
    arm = obj.find_armature()
    bones = {b.name for b in arm.data.bones if b.use_deform} if arm else set()
    names = {g.index: g.name for g in obj.vertex_groups}
    region_of = {}
    for region, allowed in whitelist.items():
        vg = obj.vertex_groups.get(region)
        if vg is None:
            return checker_result("R2.weights", UNDECIDABLE, fail_code="REGION_NOT_FOUND", note="缺少区域顶点组 %s" % region)
        region_of[vg.index] = set(allowed)
    bad_sum = bad_inf = crosstalk = unweighted = 0
    for v in obj.data.vertices:
        w = [(names[g.group], g.weight) for g in v.groups if names[g.group] in bones and g.weight > 0]
        allowed = set()
        for g in v.groups:
            if g.group in region_of and g.weight > 0.5:
                allowed |= region_of[g.group]
        if not w:
            unweighted += 1
            continue
        if abs(sum(x for _, x in w) - 1.0) > tol:
            bad_sum += 1
        if len(w) > max_inf:
            bad_inf += 1
        if allowed and any(n not in allowed for n, _ in w):
            crosstalk += 1
    rigid_bad = []
    for name, bone in rigid_objects.items():
        o = bpy.data.objects[name]
        if o.parent_type == "BONE" and o.parent_bone == bone:
            continue
        gi = o.vertex_groups.get(bone)
        if gi is None or any(abs(sum(g.weight for g in v.groups if g.group == gi.index) - 1.0) > 1e-6 or len([g for g in v.groups if g.weight > 0]) != 1 for v in o.data.vertices):
            rigid_bad.append(name)
    m = {"weight_sum_violations": bad_sum, "influence_violations": bad_inf, "crosstalk_vertices": crosstalk,
         "unweighted_vertices": unweighted, "rigid_violations": rigid_bad}
    ok = not (bad_sum or bad_inf or crosstalk or unweighted or rigid_bad)
    return checker_result("R2.weights", PASS if ok else FAIL, m, "全部为 0", fail_code=None if ok else "BELOW_THRESHOLD")


def check_frozen_unchanged(name, baseline_vertices, edit_mask, L, contract_dir):
    """冻结回归：编辑区域外顶点位移不超过门限。baseline_vertices 为冻结时保存的 (N,3) 数组；edit_mask 为本次声明的影响域布尔数组。"""
    g = _guard("FREEZE.unchanged")
    if g:
        return g
    V, _ = bm.mesh_arrays(name)
    if V.shape != np.asarray(baseline_vertices).shape:
        return checker_result("FREEZE.unchanged", FAIL, "顶点数变化", "拓扑不变", fail_code="BELOW_THRESHOLD")
    d = np.linalg.norm(V - np.asarray(baseline_vertices), axis=1)
    worst = float(d[~np.asarray(edit_mask, dtype=bool)].max()) / L if (~np.asarray(edit_mask, dtype=bool)).any() else 0.0
    lim = _th(contract_dir, "form.freeze_vertex_drift_max")
    return checker_result("FREEZE.unchanged", PASS if worst <= lim else FAIL, worst, "<= %s L" % lim,
                          fail_code=None if worst <= lim else "BELOW_THRESHOLD", note="超出则回退该步并缩小作用范围")


# ---------------- 自证（在 Blender 内运行） ----------------

def selfproof():
    """用简单参数化几何逐个证明本文件的检查器分辨得出好坏：好样例应通过，种入单一缺陷的坏样例应不通过。
    返回 {检查器 ID: {"ok": 是否通过自证, "error": 异常文本或 None}}，通过者登记为可用，其余在使用时输出“不可判断”。
    自证对象全部带 selfproof 标记并在结束时删除；自证用的门限取配置缺省值，只用于区分对照样例。"""
    res = {}
    made_obj, made_data = [], []
    th = {"seam.eyelid_shell_delta": P("seam", "eyelid_shell_delta"), "seam.ground_contact_tol": P("seam", "ground_contact_tol"),
          "rig_anim.quad_ratio_min": P("rig_anim", "quad_ratio_min"), "rig_anim.mirror_pair_tol": P("rig_anim", "mirror_pair_tol"),
          "rig_anim.weight_sum_tol": P("rig_anim", "weight_sum_tol"), "seam.skin_influences_max": P("seam", "skin_influences_max"),
          "form.freeze_vertex_drift_max": P("form", "freeze_vertex_drift_max")}

    def add(kind, name, loc=(0, 0, 0), r=1.0):
        if kind == "uv":
            bpy.ops.mesh.primitive_uv_sphere_add(radius=r, location=loc, segments=24, ring_count=12)
        elif kind == "ico":
            bpy.ops.mesh.primitive_ico_sphere_add(radius=r, location=loc, subdivisions=2)
        else:
            bpy.ops.mesh.primitive_cube_add(size=2.0 * r, location=loc)
        o = bpy.context.active_object
        o.name = name
        made_obj.append(o)
        return o

    def refresh(o=None):
        if o is not None:
            o.data.update()
        bpy.context.view_layer.update()

    def move_vertex(o, index, delta):
        o.data.vertices[index].co = o.data.vertices[index].co + Vector(delta)
        refresh(o)

    def prove(cid, fn):
        try:
            good, bad = fn()
            res[cid] = {"ok": bool(good == PASS and bad == FAIL), "good": good, "bad": bad, "error": None}
        except Exception as e:  # 自证出错等同未通过自证
            res[cid] = {"ok": False, "error": "%s: %s" % (type(e).__name__, e)}

    _PROVING[0] = True
    try:
        a = add("uv", "BODY_selfproof_a")
        far = add("uv", "BODY_selfproof_far", (5, 0, 0))
        add("uv", "BODY_selfproof_hit", (1.5, 0, 0))
        small = add("uv", "TONGUE_selfproof_small", (0, 0, 0), 0.3)
        cube = add("cube", "BODY_selfproof_cube", (10, 0, 0))
        add("ico", "BODY_selfproof_ico", (15, 0, 0))
        refresh()

        def p_intersection():
            good = check_no_unexpected_intersection([{"a": ["BODY_selfproof_a", None], "b": ["BODY_selfproof_far", None]}])["status"]
            bad = check_no_unexpected_intersection([{"a": ["BODY_selfproof_a", None], "b": ["BODY_selfproof_hit", None]}])["status"]
            return good, bad
        prove("SEAM.intersection", p_intersection)

        def p_anchor():
            good = check_root_anchors([{"id": "k", "host": "BODY_selfproof_a", "point": [0.95, 0, 0]}], {"k": 0.1})["status"]
            floating = check_root_anchors([{"id": "k", "host": "BODY_selfproof_a", "point": [1.05, 0, 0]}], {"k": 0.1})["status"]
            deep = check_root_anchors([{"id": "k", "host": "BODY_selfproof_a", "point": [0.5, 0, 0]}], {"k": 0.1})["status"]
            return good, (FAIL if floating == FAIL and deep == FAIL else PASS)
        prove("SEAM.root_anchor", p_anchor)

        def p_cavity():
            return check_inside_cavity("TONGUE_selfproof_small", "BODY_selfproof_a")["status"], check_inside_cavity("BODY_selfproof_hit", "BODY_selfproof_a")["status"]
        prove("SEAM.inside_cavity", p_cavity)

        def p_eyelid():
            d = th["seam.eyelid_shell_delta"]
            good = check_eyelid_concentric(["BODY_selfproof_a", None], (0, 0, 0), 1.0 / (1.0 + 0.5 * d), th)["status"]
            bad = check_eyelid_concentric(["BODY_selfproof_a", None], (0, 0, 0), 1.2, th)["status"]  # 眼睑穿入眼球
            return good, bad
        prove("SEAM.eyelid_concentric", p_eyelid)

        prove("SEAM.limb_root_spacing", lambda: (check_limb_root_spacing((1.5, 0, 0), 1.0, (-1.5, 0, 0), 1.0)["status"],
                                                 check_limb_root_spacing((0.5, 0, 0), 1.0, (-0.5, 0, 0), 1.0)["status"]))
        prove("SEAM.ground_contact", lambda: (check_ground_contact([(0, 0, 0.0), (1, 0, 0.0)], 1.0, th)["status"],
                                              check_ground_contact([(0, 0, 0.0), (1, 0, 0.05)], 1.0, th)["status"]))
        prove("R0.topology", lambda: (check_topology_numbers("BODY_selfproof_cube", th)["status"], check_topology_numbers("BODY_selfproof_ico", th)["status"]))

        def p_sym():
            good = check_symmetry("BODY_selfproof_a", 1.0, th)["status"]
            base = [v.co.copy() for v in a.data.vertices]
            i = max(range(len(base)), key=lambda k: base[k].x)
            move_vertex(a, i, (0.0, 0.2, 0.0))
            bad = check_symmetry("BODY_selfproof_a", 1.0, th)["status"]
            move_vertex(a, i, (0.0, -0.2, 0.0))
            return good, bad
        prove("R0.symmetry", p_sym)

        def p_freeze():
            V0, _ = bm.mesh_arrays("BODY_selfproof_a")
            mask = np.zeros(len(V0), dtype=bool)
            good = check_frozen_unchanged("BODY_selfproof_a", V0, mask, 1.0, th)["status"]
            move_vertex(a, 5, (0.0, 0.0, 0.01))
            bad = check_frozen_unchanged("BODY_selfproof_a", V0, mask, 1.0, th)["status"]
            move_vertex(a, 5, (0.0, 0.0, -0.01))
            return good, bad
        prove("FREEZE.unchanged", p_freeze)

        def p_transforms():
            good = check_transforms_applied(["BODY_selfproof_cube"])["status"]
            cube.scale = (2.0, 1.0, 1.0)
            refresh()
            bad = check_transforms_applied(["BODY_selfproof_cube"])["status"]
            cube.scale = (1.0, 1.0, 1.0)
            refresh()
            return good, bad
        prove("R0.transforms_applied", p_transforms)

        def p_naming():
            good = check_object_naming(names={"BODY_selfproof_cube"})["status"]
            cube.name = "selfproof_unprefixed"
            bad = check_object_naming(names={"selfproof_unprefixed"})["status"]
            cube.name = "BODY_selfproof_cube"
            return good, bad
        prove("R0.object_naming", p_naming)

        def p_metal_iso():
            m0 = bpy.data.materials.new("selfproof_mat_a"); m1 = bpy.data.materials.new("selfproof_mat_b")
            made_data.extend([(bpy.data.materials, m0), (bpy.data.materials, m1)])
            for m in (m0, m1):
                m.use_nodes = True
            bs = next(n for n in m1.node_tree.nodes if n.type == "BSDF_PRINCIPLED")
            bs.inputs["Metallic"].default_value = 0.0
            good_m = check_metallic_binary((), names={"selfproof_mat_b"})["status"]
            bs.inputs["Metallic"].default_value = 0.5
            bad_m = check_metallic_binary((), names={"selfproof_mat_b"})["status"]
            bs.inputs["Metallic"].default_value = 0.0
            res["HARD.metallic_binary"] = {"ok": good_m == PASS and bad_m == FAIL, "good": good_m, "bad": bad_m, "error": None}
            a.data.materials.append(m0); cube.data.materials.append(m1)
            objs = {"BODY_selfproof_a", "BODY_selfproof_cube"}
            good = check_material_isolation({"selfproof_mat_a": [], "selfproof_mat_b": []}, names=objs)["status"]
            cube.data.materials.clear(); cube.data.materials.append(m0)
            bad = check_material_isolation({"selfproof_mat_a": [], "selfproof_mat_b": []}, names=objs)["status"]
            return good, bad
        prove("V10.material_isolation", p_metal_iso)
        res.setdefault("HARD.metallic_binary", {"ok": False, "error": "材质对照样例未能建立"})

        def p_images():
            img = bpy.data.images.new("selfproof_img", 4, 4)
            made_data.append((bpy.data.images, img))
            img.colorspace_settings.name = "Non-Color"
            vt = bpy.context.scene.view_settings.view_transform
            bpy.context.scene.view_settings.view_transform = "Standard"
            try:
                good_c = check_colorspaces({"selfproof_img"}, names={"selfproof_img"})["status"]
                img.colorspace_settings.name = "sRGB"
                bad_c = check_colorspaces({"selfproof_img"}, names={"selfproof_img"})["status"]
            finally:
                bpy.context.scene.view_settings.view_transform = vt
            res["HARD.colorspace"] = {"ok": good_c == PASS and bad_c == FAIL, "good": good_c, "bad": bad_c, "error": None}
            good = check_texture_lineage(set(), {"selfproof_img": {"chain": "procedural", "inputs": []}}, names={"selfproof_img"})["status"]
            bad = check_texture_lineage(set(), {}, names={"selfproof_img"})["status"]  # 未登记生成链
            return good, bad
        prove("HARD.texture_lineage", p_images)
        res.setdefault("HARD.colorspace", {"ok": False, "error": "图像对照样例未能建立"})

        def p_weights():
            arm_data = bpy.data.armatures.new("selfproof_arm")
            arm = bpy.data.objects.new("HELPER_selfproof_arm", arm_data)
            bpy.context.scene.collection.objects.link(arm)
            made_obj.append(arm)
            bpy.context.view_layer.objects.active = arm
            bpy.ops.object.mode_set(mode="EDIT")
            for nm, z in (("DEF-selfproof_a", 0.0), ("DEF-selfproof_b", 1.0)):
                eb = arm_data.edit_bones.new(nm)
                eb.head = (0, 0, z); eb.tail = (0, 0, z + 1.0)
            bpy.ops.object.mode_set(mode="OBJECT")
            mod = far.modifiers.new("selfproof_armature", "ARMATURE")
            mod.object = arm
            idx = list(range(len(far.data.vertices)))
            far.vertex_groups.new(name="DEF-selfproof_a").add(idx, 1.0, "REPLACE")
            far.vertex_groups.new(name="DEF-selfproof_b")
            far.vertex_groups.new(name="selfproof_region").add(idx, 1.0, "REPLACE")
            refresh(far)
            good = check_weights("BODY_selfproof_far", {"selfproof_region": ["DEF-selfproof_a"]}, {}, th)["status"]
            bad = check_weights("BODY_selfproof_far", {"selfproof_region": ["DEF-selfproof_b"]}, {}, th)["status"]  # 白名单串扰
            far.modifiers.remove(mod)
            return good, bad
        prove("R2.weights", p_weights)

        def p_watertight():
            good = check_watertight("BODY_selfproof_a")["status"]
            bmh = bmesh.new(); bmh.from_mesh(far.data)
            bmh.faces.ensure_lookup_table()
            bmesh.ops.delete(bmh, geom=[bmh.faces[0]], context="FACES")
            bmh.to_mesh(far.data); bmh.free()
            refresh(far)
            return good, check_watertight("BODY_selfproof_far")["status"]
        prove("SEAM.watertight", p_watertight)
    finally:
        _PROVING[0] = False
        if bpy.context.mode != "OBJECT":
            bpy.ops.object.mode_set(mode="OBJECT")
        for o in made_obj:
            data = o.data
            bpy.data.objects.remove(o, do_unlink=True)
            if data is not None and data.users == 0:
                (bpy.data.armatures if isinstance(data, bpy.types.Armature) else bpy.data.meshes).remove(data)
        for coll, d in made_data:
            coll.remove(d)
    _CERTIFIED.clear()
    _CERTIFIED.update(k for k, v in res.items() if v.get("ok"))
    return res


def main(argv):
    if not HAVE_BPY:
        print("本脚本须在 Blender 内运行")
        return 2
    args = argv[argv.index("--") + 1:] if "--" in argv else []
    opt = dict(zip(args[::2], args[1::2]))
    if "--contract" not in opt or "--spec" not in opt:
        print("INPUT_ERROR: 需要 --contract DIR 与 --spec asset_spec.json")
        return 2
    ok, problems = contract_mod.verify(opt["--contract"])
    if not ok:
        print("CONTRACT_MISMATCH: %s" % "；".join(problems))
        return 1
    with open(opt["--spec"], encoding="utf-8") as f:
        spec = json.load(f)
    sp = selfproof()
    c = contract_mod._load(opt["--contract"])
    recs = [check_texture_lineage({x["sha256"] for x in c["input_fingerprint"]}, spec.get("texture_lineage", {})),
            check_no_background_image_in_materials(),
            check_material_isolation(spec.get("material_groups", {})),
            check_metallic_binary(spec.get("metal_materials", [])),
            check_colorspaces(set(spec.get("data_images", []))),
            check_object_naming()]
    body = spec.get("body_object")
    if body:
        recs.append(check_watertight(body, spec.get("registered_opening_loops", 0)))
        recs.append(check_no_unexpected_intersection(spec.get("intersection_pairs", [])))
        recs.append(check_root_anchors(spec.get("anchors", []), spec.get("anchor_delta_max", {})))
    for r in recs:
        log_line(r)
    out = {"selfproof": sp, "records": recs}
    if "--out" in opt:
        with open(opt["--out"], "w", encoding="utf-8") as f:
            json.dump(out, f, ensure_ascii=False, indent=1)
    return exit_code(recs)


if __name__ == "__main__":
    sys.exit(main(sys.argv))
