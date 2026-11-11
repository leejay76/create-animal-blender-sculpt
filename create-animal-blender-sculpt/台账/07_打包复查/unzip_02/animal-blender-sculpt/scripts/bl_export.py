#!/usr/bin/env python3
"""bl_export.py —— 按交付级导出 glTF 2.0 二进制（.glb）与 FBX，并做往返测试（细则 07 §9；命名见 references/deliverables.md）。

适用版本：Blender 3.0 及以上（自带 glTF 2.0 与 FBX 导入导出插件）。未在 Blender 中运行验证。
导出算子的参数名随版本变化：本脚本先读取算子实际支持的属性，只传入存在的参数，并把被忽略的参数写入记录；
被忽略的参数若影响交付内容（动画、蒙皮、形态键、切线），须按所用版本的官方文档核对等效设置后再导出。
用法（在 Blender 内）：
  import bl_export
  bl_export.export_level("asset_name", "L1", out_dir, collection_name, with_fbx=True)
  bl_export.roundtrip_check(glb_path, armature_name, body_name, L, contract_dir)
"""
import os

import numpy as np

try:
    import bpy
    HAVE_BPY = True
except ImportError:
    HAVE_BPY = False

import bl_measure as bm
import contract as contract_mod
from abs_common import FAIL, PASS, checker_result, require_safe_name

LEVELS = ("L0", "L1", "L2", "L3")


def deliverable_name(asset, level, ext):
    """固定命名：XX_L0.glb、XX_L1_engine.glb、XX_L1_engine.fbx、XX_L2.glb、XX_L3.glb。"""
    require_safe_name(asset)
    if level not in LEVELS:
        raise ValueError("INPUT_ERROR: 交付级须为 %s" % "、".join(LEVELS))
    if ext not in ("glb", "fbx"):
        raise ValueError("INPUT_ERROR: 扩展名须为 glb 或 fbx")
    stem = "%s_%s%s" % (asset, level, "_engine" if level == "L1" else "")
    return "%s.%s" % (stem, ext)


def _supported(op, kwargs):
    props = set(op.get_rna_type().properties.keys())
    return {k: v for k, v in kwargs.items() if k in props}, sorted(k for k in kwargs if k not in props)


def _select_collection(collection_name):
    col = bpy.data.collections.get(collection_name)
    if col is None:
        raise ValueError("REGION_NOT_FOUND: 集合 %r 不存在" % collection_name)
    bpy.ops.object.select_all(action="DESELECT")
    objs = [o for o in col.all_objects]
    for o in objs:
        o.select_set(True)
    if objs:
        bpy.context.view_layer.objects.active = objs[0]
    return objs


def pre_export_checks(objs, max_influences=4):
    """导出前：变换已应用；每顶点影响数不超过上限；只烘焙并导出 DEF 骨（CTRL 与 MCH 骨不导出）。返回问题列表。"""
    problems = []
    for o in objs:
        if o.type == "MESH":
            if any(abs(s - 1.0) > 1e-6 for s in o.scale):
                problems.append("%s 缩放未应用" % o.name)
            arm = o.find_armature()
            if arm:
                deform = {b.name for b in arm.data.bones if b.use_deform}
                names = {g.index: g.name for g in o.vertex_groups}
                over = sum(1 for v in o.data.vertices if len([g for g in v.groups if names.get(g.group) in deform and g.weight > 0]) > max_influences)
                if over:
                    problems.append("%s 有 %d 个顶点影响数超过 %d" % (o.name, over, max_influences))
        if o.type == "ARMATURE":
            bad = [b.name for b in o.data.bones if b.use_deform and not b.name.startswith("DEF")]
            if bad:
                problems.append("%s 的变形骨未使用 DEF 前缀: %s" % (o.name, ", ".join(bad[:8])))
    return problems


def export_level(asset, level, out_dir, collection_name, with_fbx=None, animations=True, draco=False):
    """导出一个交付级。with_fbx 缺省规则：仅交付级 L1 另出 FBX。draco 只在确认目标引擎导入器支持后开启，并同时保留未压缩版本。"""
    os.makedirs(out_dir, exist_ok=True)
    objs = _select_collection(collection_name)
    problems = pre_export_checks(objs)
    if problems:
        return {"exported": False, "problems": problems}
    rec = {"exported": True, "level": level, "files": [], "ignored_params": {}}
    glb = os.path.join(out_dir, deliverable_name(asset, level, "glb"))
    want = dict(filepath=glb, export_format="GLB", use_selection=True, export_apply=False, export_yup=True,
                export_texcoords=True, export_normals=True, export_tangents=True, export_materials="EXPORT",
                export_image_format="AUTO", export_skins=True, export_all_influences=False, export_morph=True,
                export_morph_normal=True, export_animations=bool(animations and level != "L3"), export_frame_range=False,
                export_force_sampling=True, export_def_bones=True, export_optimize_animation_size=False,
                export_animation_mode="ACTIONS", export_nla_strips=True, export_extras=True, export_cameras=False, export_lights=False,
                export_draco_mesh_compression_enable=bool(draco))
    kw, ignored = _supported(bpy.ops.export_scene.gltf, want)
    rec["ignored_params"]["gltf"] = ignored
    bpy.ops.export_scene.gltf(**kw)
    rec["files"].append(glb)
    if draco:
        plain = dict(kw, filepath=glb[:-4] + "_uncompressed.glb")
        if "export_draco_mesh_compression_enable" in plain:
            plain["export_draco_mesh_compression_enable"] = False
        bpy.ops.export_scene.gltf(**plain)
        rec["files"].append(plain["filepath"])
    if with_fbx is None:
        with_fbx = (level == "L1")
    if with_fbx:
        fbx = os.path.join(out_dir, deliverable_name(asset, level, "fbx"))
        wantf = dict(filepath=fbx, use_selection=True, apply_unit_scale=True, apply_scale_options="FBX_SCALE_ALL",
                     axis_forward="-Z", axis_up="Y", use_mesh_modifiers=True, mesh_smooth_type="FACE", use_tspace=True,
                     add_leaf_bones=False, use_armature_deform_only=True, bake_anim=bool(animations),
                     bake_anim_use_all_actions=True, bake_anim_use_nla_strips=False, bake_anim_simplify_factor=0.0,
                     path_mode="COPY", embed_textures=True, object_types={"MESH", "ARMATURE", "EMPTY"})
        kwf, ignoredf = _supported(bpy.ops.export_scene.fbx, wantf)
        rec["ignored_params"]["fbx"] = ignoredf
        bpy.ops.export_scene.fbx(**kwf)
        rec["files"].append(fbx)
    return rec


def _snapshot(armature_name, body_name, frames):
    arm = bpy.data.objects[armature_name]
    scene = bpy.context.scene
    cur = scene.frame_current
    bones = sorted(b.name for b in arm.data.bones if b.use_deform)
    pos = {}
    verts = []
    for f in frames:
        scene.frame_set(f)
        for b in bones:
            pos.setdefault(b, []).append(np.array(arm.matrix_world @ arm.pose.bones[b].head))
        V, _ = bm.mesh_arrays(body_name)
        verts.append(V)
    scene.frame_set(cur)
    return bones, {k: np.array(v) for k, v in pos.items()}, verts


def roundtrip_check(glb_path, armature_name, body_name, L, contract_dir, frames=None):
    """往返测试（硬）：导出后重新导入，(1) 骨数、层级、命名一致；(2) 抽 ≥ 5 帧，骨世界位置与顶点位置误差在门限内；
    (3) 顶点数一致（权重数据一致性的必要条件，逐顶点权重比对由 bl_checks.check_weights 在导入对象上再跑一次）。
    导入对象带后缀进入当前场景，检查后删除。再在目标引擎里导入并对比压力姿势截图，该步不在本脚本内。"""
    lim = contract_mod.threshold(contract_dir, "rig_anim.roundtrip_err_max")
    scene = bpy.context.scene
    if frames is None:
        frames = [int(round(x)) for x in np.linspace(scene.frame_start, scene.frame_end, 5)]
    if len(frames) < 5:
        raise ValueError("INPUT_ERROR: 往返测试须抽不少于 5 帧")
    bones_a, pos_a, verts_a = _snapshot(armature_name, body_name, frames)
    before = set(bpy.data.objects)
    kw, _ = _supported(bpy.ops.import_scene.gltf, dict(filepath=glb_path))
    bpy.ops.import_scene.gltf(**kw)
    new = [o for o in bpy.data.objects if o not in before]
    try:
        arm_b = next((o for o in new if o.type == "ARMATURE"), None)
        body_b = next((o for o in new if o.type == "MESH" and o.name.split(".")[0] == body_name), None)
        if arm_b is None or body_b is None:
            return checker_result("X1.roundtrip", FAIL, "导入结果中找不到骨架或主体网格", "骨架与主体网格存在", fail_code="BELOW_THRESHOLD")
        bones_b, pos_b, verts_b = _snapshot(arm_b.name, body_b.name, frames)
        diff = bm.roundtrip_diff(bones_a, bones_b, pos_a, pos_b, L)
        hier_a = {b.name: (b.parent.name if b.parent else None) for b in bpy.data.objects[armature_name].data.bones if b.use_deform}
        hier_b = {b.name: (b.parent.name if b.parent else None) for b in arm_b.data.bones if b.name in hier_a}
        same_count = all(a.shape == b.shape for a, b in zip(verts_a, verts_b))
        vert_err = max(float(np.abs(a - b).max() / L) for a, b in zip(verts_a, verts_b)) if same_count else float("inf")
        m = {"bones": diff, "hierarchy_same": hier_a == hier_b, "vertex_count_same": same_count, "vertex_max_err_L": vert_err}
        ok = diff["same_names"] and diff["max_err_L"] <= lim and hier_a == hier_b and same_count and vert_err <= lim
        return checker_result("X1.roundtrip", PASS if ok else FAIL, m, "命名与层级一致；误差 <= %s L" % lim,
                              fail_code=None if ok else "BELOW_THRESHOLD",
                              note="顶点数不一致通常来自导出时的顶点拆分（UV 缝、硬边），此时改用最近点距离比较并记录")
    finally:
        for o in new:
            bpy.data.objects.remove(o, do_unlink=True)
