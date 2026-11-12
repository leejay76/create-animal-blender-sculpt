#!/usr/bin/env python3
"""bl_export.py —— 按交付级导出 glTF 2.0 二进制（.glb）与 FBX，并做往返测试（细则 07 §9；命名见 references/deliverables.md）。

适用版本：Blender 3.0 及以上（自带 glTF 2.0 与 FBX 导入导出插件）。运行验证范围见 references/blender-implementation.md §9。
导出算子的参数名随版本变化：本脚本先读取算子实际支持的属性，只传入存在的参数，并把被忽略的参数写入记录；
被忽略的参数若影响交付内容（动画、蒙皮、形态键、切线），须按所用版本的官方文档核对等效设置后再导出。
贴图：导出期间把各材质的贴图缩到该交付级的固定边长（delivery.texture_px），导出后还原；边长低于规格的贴图不放大，列入记录的 textures_below_spec 并使 ok 为假。
用法（在 Blender 内）：
  import bl_export
  bl_export.export_level("asset_name", "L1", out_dir, collection_name, clips=["walk", "idle"])
  bl_export.roundtrip_check(glb_path, armature_name, body_name, L, contract_dir, clip="walk")
  bl_export.inspect_glb(glb_path)          # 纯 Python：核对片段名、关节、节点
  bl_export.apply_param_changes(record, apply=False)   # 预览器参数回写：先看计划，再写入
"""
import json
import os
import struct

import numpy as np

try:
    import bpy
    HAVE_BPY = True
except ImportError:
    HAVE_BPY = False

import bl_measure as bm
import contract as contract_mod
import color_tools as ct
import metrics_image as mi
from abs_common import FAIL, P, PASS, checker_result, require_safe_name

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


def inspect_glb(path):
    """直接解析 .glb 的 JSON 块（纯 Python，不依赖 Blender）：返回动画片段名、蒙皮关节数、节点名、网格数、材质名、贴图数、所用扩展。
    用于核对导出结果：片段名与规格一致、只含 DEF 骨、节点名与部件名称表一致。"""
    with open(path, "rb") as f:
        head = f.read(12)
        if len(head) < 12 or head[:4] != b"glTF":
            raise ValueError("INPUT_ERROR: 不是 glTF 二进制文件: %s" % path)
        (clen, ctype) = struct.unpack("<I4s", f.read(8))
        if ctype != b"JSON":
            raise ValueError("INPUT_ERROR: 第一个数据块不是 JSON")
        g = json.loads(f.read(clen).decode("utf-8"))
    nodes = g.get("nodes", [])
    joints = sorted({nodes[j].get("name", "") for sk in g.get("skins", []) for j in sk.get("joints", [])})
    return {"animations": [a.get("name", "") for a in g.get("animations", [])], "skins": len(g.get("skins", [])), "joint_names": joints,
            "non_def_joints": [n for n in joints if not n.startswith("DEF")], "mesh_nodes": [n.get("name", "") for n in nodes if "mesh" in n],
            "meshes": len(g.get("meshes", [])), "materials": [m.get("name", "") for m in g.get("materials", [])], "images": len(g.get("images", [])),
            "extensions_used": g.get("extensionsUsed", []), "max_influence_sets": max([sum(1 for k in p.get("attributes", {}) if k.startswith("JOINTS_"))
                                                                                       for m in g.get("meshes", []) for p in m.get("primitives", [])] or [0])}


def apply_param_changes(record, apply=False):
    """预览器参数回写（references/previewer.md §6）。record：预览器导出的 …_param_changes.json 的内容。
    尺寸参数：把对象在对应轴上的缩放乘以（新值 ÷ 原值）；glTF 的 Y（上）对应 Blender 的 Z，glTF 的 Z 对应 Blender 的 Y。
    材质参数：roughness、metalness、emissiveIntensity 写到同名材质的 Principled 输入；该输入接有贴图或节点时不改，
    标为 linked（改材质规格后重新生成贴图）。金属度只接受 0 或 1。
    apply 为假时只返回将要做的改动（缺省）；为真时写入。被改动的对象与材质单元列在 unfreeze 中：它们必须走
    “解冻 → 修改 → 重新验收 → 重新冻结 → 复验依赖它的部件”，尺寸改动还须应用缩放后重跑 R0 检查，再重新导出各交付级与预览器。"""
    if not HAVE_BPY:
        raise RuntimeError("本函数须在 Blender 内运行")
    axis_map = {"x": 0, "y": 2, "z": 1}
    prop_map = {"roughness": ("Roughness",), "metalness": ("Metallic",), "emissiveIntensity": ("Emission Strength",)}
    out, unfreeze = [], []
    for c in record.get("changes", []):
        r = {"key": c.get("key"), "kind": c.get("kind"), "target": c.get("target"), "property": c.get("property"), "original": c.get("original"), "value": c.get("value")}
        try:
            if c["kind"] == "dimension":
                o = bpy.data.objects.get(c["target"])
                if o is None:
                    r["status"] = "unresolved"; r["note"] = "没有名为 %r 的对象（预览器节点名与 Blender 对象名不一致时按部件名称表对应后手工写回）" % c["target"]
                elif not c["original"]:
                    r["status"] = "unresolved"; r["note"] = "原值为 0，无法换算比例"
                else:
                    k = float(c["value"]) / float(c["original"])
                    axes = [0, 1, 2] if c["property"] == "uniform" else [axis_map[c["property"]]]
                    r["scale_factor"], r["blender_axes"] = k, ["XYZ"[i] for i in axes]
                    if apply:
                        for i in axes:
                            o.scale[i] *= k
                    r["status"] = "applied" if apply else "planned"
                    unfreeze.append(o.name)
            elif c["kind"] == "material":
                m = bpy.data.materials.get(c["target"])
                names = prop_map.get(c["property"])
                bsdf = next((n for n in m.node_tree.nodes if n.type == "BSDF_PRINCIPLED"), None) if (m is not None and m.use_nodes) else None
                sock = next((bsdf.inputs[n] for n in (names or ()) if bsdf is not None and bsdf.inputs.get(n) is not None), None)
                if m is None or names is None or sock is None:
                    r["status"] = "unresolved"; r["note"] = "材质、属性或对应的 Principled 输入不存在"
                elif sock.is_linked:
                    r["status"] = "linked"; r["note"] = "该输入接有贴图或节点：修改材质规格后重新生成贴图，不直接改数值"
                    unfreeze.append(m.name)
                elif c["property"] == "metalness" and float(c["value"]) not in (0.0, 1.0):
                    r["status"] = "rejected"; r["note"] = "金属度只取 0 或 1"
                else:
                    if apply:
                        sock.default_value = float(c["value"])
                    r["status"] = "applied" if apply else "planned"
                    unfreeze.append(m.name)
            else:
                r["status"] = "unresolved"; r["note"] = "未知的修改类型"
        except (KeyError, TypeError, ValueError) as e:
            r["status"] = "unresolved"; r["note"] = "记录格式错误：%s" % e
        out.append(r)
    return {"op": "repair", "step": "apply_param_changes", "applied": bool(apply), "changes": out, "unfreeze": sorted(set(unfreeze)),
            "ok": all(r["status"] in ("applied", "planned") for r in out)}


def _find_armature(objs):
    arms = [o for o in objs if o.type == "ARMATURE"]
    if arms:
        return arms[0]
    for o in objs:
        a = o.find_armature() if o.type == "MESH" else None
        if a is not None:
            return a
    return None


def prepare_nla(arm, clips):
    """把要导出的（已烘焙到 DEF 骨的）片段各放进一条 NLA 轨道，轨道名即片段名；清空当前 Action。导出器按轨道导出，控制器动画不会被导出。
    返回轨道名列表。片段不存在时报错。"""
    ad = arm.animation_data or arm.animation_data_create()
    for t in list(ad.nla_tracks):
        ad.nla_tracks.remove(t)
    ad.action = None
    made = []
    for c in clips:
        act = bpy.data.actions.get(c)
        if act is None:
            raise ValueError("REGION_NOT_FOUND: 动画片段 %r 不存在" % c)
        tr = ad.nla_tracks.new()
        tr.name = c
        start = int(act.frame_range[0])
        st = tr.strips.new(c, start, act)
        if hasattr(st, "action_slot") and st.action_slot is None and len(getattr(act, "slots", [])):
            st.action_slot = act.slots[0]
        made.append(tr.name)
    return made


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


class level_textures:
    """上下文管理器：导出某一交付级期间，把该级对象的材质里边长大于该级固定规格（配置 delivery.texture_px）的贴图换成缩小后的副本，导出后换回。
    缩小用面积平均：颜色贴图（sRGB）先转线性再平均，法线贴图平均后重新归一，其余数据贴图直接平均。边长小于固定规格的贴图不放大，
    列入 below_spec（须按该级规格重新生成或烘焙）。副本命名“原名__边长”，保留在文件里供下次导出复用。swaps 与 below_spec 供记录使用。"""

    def __init__(self, objs, level):
        self.objs, self.level, self.prev, self.swaps, self.below_spec = objs, level, [], [], []

    def _resized(self, img, px):
        name = "%s__%d" % (img.name, px)
        got = bpy.data.images.get(name)
        if got is not None and tuple(got.size) == (px, px):
            return got
        w, h = img.size
        a = np.empty(w * h * 4, dtype=np.float32)
        img.pixels.foreach_get(a)
        a = a.reshape(h, w, 4).astype(np.float64)
        srgb = img.colorspace_settings.name == "sRGB"
        if srgb:
            a[..., :3] = ct.srgb_to_linear(a[..., :3])
        b = np.dstack([mi.resize_area(a[..., c], px / float(w), px / float(h)) for c in range(4)])
        if "normal" in img.name.lower() and not srgb:
            n = b[..., :3] * 2.0 - 1.0
            n /= np.maximum(np.linalg.norm(n, axis=2, keepdims=True), 1e-12)
            b[..., :3] = n * 0.5 + 0.5
        if srgb:
            b[..., :3] = ct.linear_to_srgb(np.clip(b[..., :3], 0.0, 1.0))
        new = bpy.data.images.new(name, px, px, alpha=True, float_buffer=img.is_float)
        new.colorspace_settings.name = img.colorspace_settings.name
        new.pixels.foreach_set(np.clip(b, 0.0, None).astype(np.float32).ravel())
        new.pack()
        return new

    def __enter__(self):
        px = int(P("delivery", "texture_px")[self.level])
        seen = set()
        for o in self.objs:
            for slot in getattr(o, "material_slots", []):
                m = slot.material
                if m is None or not m.use_nodes or m.name in seen:
                    continue
                seen.add(m.name)
                for n in m.node_tree.nodes:
                    if n.type != "TEX_IMAGE" or n.image is None or n.image.size[0] == 0:
                        continue
                    if not any(s.is_linked for s in n.outputs):
                        continue                                  # 没有接入着色网络的节点不会被导出
                    w, h = n.image.size
                    if (w, h) == (px, px):
                        continue
                    if w < px or h < px:
                        self.below_spec.append({"material": m.name, "image": n.image.name, "size": [w, h], "spec": px})
                        continue
                    new = self._resized(n.image, px)
                    self.prev.append((n, n.image))
                    self.swaps.append({"material": m.name, "image": n.image.name, "from": [w, h], "to": px})
                    n.image = new
        return self

    def __exit__(self, *exc):
        for n, img in self.prev:
            n.image = img
        return False


def export_level(asset, level, out_dir, collection_name, with_fbx=None, clips=None, draco=False):
    """导出一个交付级。with_fbx 缺省规则：仅交付级 L1 另出 FBX。draco 只在确认目标引擎导入器支持后开启，并同时保留未压缩版本。
    clips：要导出的动画片段名（已由 bl_anim.bake_to_def 烘焙到 DEF 骨的 Action）；为空或 None 时不导出动画（Impostor 与静态资产）。
    导出期间停用 DEF 骨上的约束，使导出器采样到的是烘焙出的关键帧；导出后恢复。导出期间贴图按该级的固定边长缩小（level_textures）。导出完成后用 inspect_glb 核对片段名与关节。"""
    import bl_util
    os.makedirs(out_dir, exist_ok=True)
    objs = _select_collection(collection_name)
    problems = pre_export_checks(objs)
    if problems:
        return {"exported": False, "problems": problems}
    rec = {"exported": True, "level": level, "files": [], "ignored_params": {}}
    arm = _find_armature(objs)
    animations = bool(clips) and arm is not None and level != "L3"
    if arm is not None and arm.name not in {o.name for o in objs}:
        arm.select_set(True)                       # 骨架不在该交付级集合里时一并选中导出
    if animations:
        rec["nla_tracks"] = prepare_nla(arm, clips)
    muted = bl_util.def_constraints_muted(arm) if arm is not None else None
    if muted is not None:
        muted.__enter__()
    try:
        with level_textures(objs, level) as lt:
            _do_export(asset, level, out_dir, with_fbx, animations, draco, rec)
        rec["textures_resized"], rec["textures_below_spec"] = lt.swaps, lt.below_spec
    finally:
        if muted is not None:
            muted.__exit__(None, None, None)
    info = inspect_glb(rec["files"][0])
    rec["glb"] = info
    want_clips = sorted(clips) if animations else []
    rec["ok"] = bool(sorted(info["animations"]) == want_clips and not info["non_def_joints"] and info["max_influence_sets"] <= 1 and not rec.get("textures_below_spec"))
    if not rec["ok"]:
        rec["note"] = ("导出的片段名与要求不一致、含非 DEF 关节或每顶点影响数超过 4：按所用版本的导出器文档核对参数（见 ignored_params）后重导；"
                       "textures_below_spec 非空时，这些贴图的边长低于该交付级的固定规格，须按规格重新生成或烘焙，不得放大充数")
    return rec


def _do_export(asset, level, out_dir, with_fbx, animations, draco, rec):
    glb = os.path.join(out_dir, deliverable_name(asset, level, "glb"))
    want = dict(filepath=glb, export_format="GLB", use_selection=True, export_apply=False, export_yup=True,
                export_texcoords=True, export_normals=True, export_tangents=True, export_materials="EXPORT",
                export_image_format="AUTO", export_skins=True, export_all_influences=False, export_morph=True,
                export_morph_normal=True, export_animations=bool(animations), export_frame_range=False,
                export_force_sampling=True, export_def_bones=True, export_optimize_animation_size=False,
                export_animation_mode="NLA_TRACKS", export_nla_strips=True, export_extras=True, export_cameras=False, export_lights=False,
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
                     bake_anim_use_all_actions=False, bake_anim_use_nla_strips=True, bake_anim_simplify_factor=0.0,
                     path_mode="COPY", embed_textures=True, object_types={"MESH", "ARMATURE", "EMPTY"})
        kwf, ignoredf = _supported(bpy.ops.export_scene.fbx, wantf)
        rec["ignored_params"]["fbx"] = ignoredf
        bpy.ops.export_scene.fbx(**kwf)
        rec["files"].append(fbx)


def _snapshot(arm, body_name, frames, track=None):
    """各帧 DEF 骨头部世界位置与主体网格顶点。track：要播放的 NLA 轨道名（其余轨道静音）；在停用 DEF 骨约束的状态下取样。"""
    import bl_util
    scene = bpy.context.scene
    cur = scene.frame_current
    ad = arm.animation_data
    prev = []
    if ad is not None and track is not None:
        for t in ad.nla_tracks:
            prev.append((t, t.mute, t.is_solo))
            t.mute = (t.name != track)
    verts = []
    with bl_util.def_constraints_muted(arm):
        pos = bl_util.def_bone_positions(arm, frames)
        for f in frames:
            scene.frame_set(int(f))
            V, _ = bm.mesh_arrays(body_name)
            verts.append(V)
    for t, m, _s in prev:
        t.mute = m
    scene.frame_set(cur)
    return sorted(pos), pos, verts


def _nearest_max(A, B):
    """B 中每个点到 A 的最近距离的最大值（分块计算）。"""
    worst = 0.0
    for i in range(0, len(B), 512):
        d = np.linalg.norm(B[i:i + 512, None, :] - A[None, :, :], axis=2).min(axis=1)
        worst = max(worst, float(d.max()))
    return worst


def roundtrip_check(glb_path, armature_name, body_name, L, contract_dir, clip=None, frames=None):
    """往返测试（硬）：导出后重新导入，(1) DEF 骨的数量、命名、层级一致；(2) 抽不少于 5 帧，骨世界位置与顶点位置误差在门限内。
    clip：要比对的动画片段（导出时放进 NLA 轨道的片段名）；没有动画的资产传 None，只比对静止姿势。
    导出会在 UV 缝与硬边处拆分顶点，顶点数通常不同：此时按“导入网格的每个顶点到原网格顶点的最近距离”比较，并在记录中写明。
    导入对象进入当前场景，检查后删除。在目标引擎里导入并对比压力姿势截图不在本脚本内。"""
    lim = contract_mod.threshold(contract_dir, "rig_anim.roundtrip_err_max")
    scene = bpy.context.scene
    arm_a = bpy.data.objects[armature_name]
    if frames is None:
        frames = [int(round(x)) for x in np.linspace(scene.frame_start, scene.frame_end, 5)]
    if len(frames) < 5:
        raise ValueError("INPUT_ERROR: 往返测试须抽不少于 5 帧")
    bones_a, pos_a, verts_a = _snapshot(arm_a, body_name, frames, clip)
    before = set(bpy.data.objects)
    before_actions = set(bpy.data.actions)
    kw, _ = _supported(bpy.ops.import_scene.gltf, dict(filepath=glb_path))
    bpy.ops.import_scene.gltf(**kw)
    new = [o for o in bpy.data.objects if o not in before]
    try:
        arm_b = next((o for o in new if o.type == "ARMATURE"), None)
        body_b = next((o for o in new if o.type == "MESH" and o.name.split(".")[0] == body_name), None)
        if arm_b is None or body_b is None:
            return checker_result("X1.roundtrip", FAIL, "导入结果中找不到骨架或主体网格", "骨架与主体网格存在", fail_code="BELOW_THRESHOLD")
        if clip is not None:      # 导入器把每个片段建成 Action（名称可能带对象名后缀）：按片段名匹配后设为当前 Action
            acts = [a for a in bpy.data.actions if a not in before_actions and (a.name == clip or a.name.startswith(clip + "_") or a.name.startswith(clip + "."))]
            if not acts:
                return checker_result("X1.roundtrip", FAIL, "导入结果中找不到片段 %s" % clip, "片段存在", fail_code="BELOW_THRESHOLD")
            ad = arm_b.animation_data or arm_b.animation_data_create()
            for t in ad.nla_tracks:
                t.mute = True
            ad.action = acts[0]
            if hasattr(ad, "action_slot") and ad.action_slot is None and len(getattr(acts[0], "slots", [])):
                ad.action_slot = acts[0].slots[0]
        bones_b, pos_b, verts_b = _snapshot(arm_b, body_b.name, frames, None)
        diff = bm.roundtrip_diff(bones_a, bones_b, pos_a, pos_b, L)
        hier_a = {b.name: (b.parent.name if b.parent else None) for b in arm_a.data.bones if b.use_deform}
        hier_b = {b.name: (b.parent.name if b.parent else None) for b in arm_b.data.bones if b.name in hier_a}
        hier_diff = sorted(k for k in hier_a if hier_a[k] != hier_b.get(k))
        same_count = all(a.shape == b.shape for a, b in zip(verts_a, verts_b))
        if same_count:
            vert_err = max(float(np.abs(a - b).max() / L) for a, b in zip(verts_a, verts_b))
        else:
            vert_err = max(_nearest_max(a, b) for a, b in zip(verts_a, verts_b)) / L
        m = {"bones": diff, "hierarchy_same": not hier_diff, "hierarchy_diff": hier_diff[:10], "vertex_count_same": same_count,
             "vertex_compare": "逐顶点" if same_count else "最近点（导出拆分了顶点）", "vertex_max_err_L": vert_err, "frames": list(frames), "clip": clip}
        ok = diff["same_names"] and diff["max_err_L"] <= lim and not hier_diff and vert_err <= lim
        return checker_result("X1.roundtrip", PASS if ok else FAIL, m, "DEF 骨命名与层级一致；误差 <= %s L" % lim,
                              fail_code=None if ok else "BELOW_THRESHOLD")
    finally:
        for o in new:
            bpy.data.objects.remove(o, do_unlink=True)
        for a in [a for a in bpy.data.actions if a not in before_actions]:
            bpy.data.actions.remove(a)
