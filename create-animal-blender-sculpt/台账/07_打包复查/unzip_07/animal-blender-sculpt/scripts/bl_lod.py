#!/usr/bin/env python3
"""bl_lod.py —— 阶段 SX 交付级派生：由交付级 L0 的集合派生 L1、L2、L3，减面到面数预算、按骨数预算删减骨、生成 LOD 链与 Impostor 图集（依赖 bpy）。

规则（references/deliverables.md §1、§4）：派生在副本上进行，源集合不动；各交付级共用骨名；预算取配置 delivery 段或规格文件的覆盖值；
减面保护关节环线、眼口环线与剪影关键边（protect_group 顶点组）；每派生一级必须重跑该级适用的全部闸口检查，本脚本只负责生成并报告是否达到预算。
减面修改器不能应用在带形态键的网格上：派生副本在减面前删除形态键并在记录中列出；需要保留修正形态的交付级须在减面后的网格上重新生成（bl_rig_ext.add_corrective_shape）。
预算是上限：减面后超出预算时返回 ok=False，由调用方调整保护范围或重拓扑，不得以超预算的结果交付，也不得为达预算去掉物种辨识特征。
适用版本：Blender 3.0 及以上。运行验证范围见 references/blender-implementation.md §9；权重合并计算在 gen_math.py（已在无 Blender 环境自检）。
用法（Blender 内）：
  import bl_lod
  bl_lod.derive_level("XX_L0", "XX_L1", "L1", protect_group="lod_protect")
  bl_lod.reduce_bones("XX_L2", "RIG_XX", remove=[…])        # 低交付级删减末端骨与次级骨链
  bl_lod.build_lod_chain("XX_L2", "L2")
  bl_lod.render_impostor_atlas("XX_L3", pivot, L, out_dir, "xx_impostor")
"""
import os

import bl_util as bu
from abs_common import P, require_safe_name

bpy = bu.bpy


def _duplicate_collection(src_name, dst_name, suffix=""):
    src = bpy.data.collections.get(src_name)
    if src is None:
        raise ValueError("REGION_NOT_FOUND: 集合 %r 不存在" % src_name)
    old = bpy.data.collections.get(dst_name)
    if old is not None:
        for o in list(old.objects):
            bpy.data.objects.remove(o, do_unlink=True)
        bpy.data.collections.remove(old)
    dst = bu.collection(dst_name)
    mapping = {}
    for o in src.objects:
        c = o.copy()
        if o.data is not None and o.type != "ARMATURE":
            c.data = o.data.copy()
        c.name = o.name + suffix
        dst.objects.link(c)
        mapping[o.name] = c
    for o in src.objects:  # 副本内部的父子与骨架修改器仍指向源集合外的骨架（各交付级共用同一骨架对象）
        c = mapping[o.name]
        if o.parent is not None and o.parent.name in mapping:
            c.parent = mapping[o.parent.name]
    return dst, mapping


def _drop_shape_keys(o):
    """减面会改变顶点数，形态键无法保留：移除全部形态键（网格保留基础形，不烘入形态键的当前值），并返回被移除的形态键名。
    需要保留形态键的交付级不得用减面修改器派生，须对该级单独重拓扑并重建形态键。"""
    if o.data.shape_keys is None:
        return []
    names = [k.name for k in o.data.shape_keys.key_blocks][1:]
    o.shape_key_clear()
    return names


def _budget(level, overrides, key):
    v = (overrides or {}).get(key, {}).get(level)
    if v is None:
        v = P("delivery", key).get(level)
    return v


def derive_level(src_collection, dst_collection, level, protect_group=None, budget_overrides=None, cover_prefix="COVER_"):
    """复制集合并把网格减面到该交付级的预算。主体与刚性件用 tri_budget_body，覆盖层卡片用 tri_budget_cards；预算为 None 的级别不减面。
    减面比例按各对象当前三角面数等比分配。返回每个对象的面数与是否达到预算。"""
    bu.need_bpy()
    if level not in ("L0", "L1", "L2", "L3"):
        raise ValueError("INPUT_ERROR: 交付级须为 L0、L1、L2、L3")
    dst, mapping = _duplicate_collection(src_collection, dst_collection, "_" + level)
    meshes = [o for o in dst.objects if o.type == "MESH" and not o.name.startswith(("HELPER_", "COL_"))]
    groups = {"body": [o for o in meshes if not o.name.startswith(cover_prefix)], "cards": [o for o in meshes if o.name.startswith(cover_prefix)]}
    rec = {"op": "build", "step": "derive_level", "level": level, "collection": dst.name, "objects": {}, "ok": True}
    for gname, objs in groups.items():
        budget = _budget(level, budget_overrides, "tri_budget_body" if gname == "body" else "tri_budget_cards")
        before = {o.name: bu.tri_count(o) for o in objs}
        total = sum(before.values())
        ratio = 1.0 if (budget is None or total <= budget or total == 0) else float(budget) / float(total)
        for o in objs:
            if budget == 0 and gname == "cards":  # 该级不含覆盖层卡片：覆盖层并入贴图或壳层（配置说明）
                rec["objects"][o.name] = {"before": before[o.name], "after": 0, "removed": True}
                bpy.data.objects.remove(o, do_unlink=True)
                continue
            dropped = _drop_shape_keys(o) if ratio < 1.0 else []
            if ratio < 1.0:
                mod = o.modifiers.new("lod_decimate", "DECIMATE")
                mod.decimate_type = "COLLAPSE"
                mod.ratio = ratio
                if hasattr(mod, "use_symmetry"):
                    mod.use_symmetry = False
                if protect_group and o.vertex_groups.get(protect_group) is not None:
                    mod.vertex_group = protect_group
                    mod.invert_vertex_group = True  # 顶点组内的顶点受保护
                first = next((m for m in o.modifiers if m.type == "ARMATURE"), None)
                if first is not None:  # 减面须在骨架修改器之前生效
                    bu.activate(o)
                    while o.modifiers.find(mod.name) > 0:
                        bpy.ops.object.modifier_move_up(modifier=mod.name)
                bu.apply_modifier(o, mod.name)
            rec["objects"][o.name] = {"before": before[o.name], "after": bu.tri_count(o), "shape_keys_removed": dropped}
        after = sum(v["after"] for k, v in rec["objects"].items() if k in before)
        rec[gname] = {"budget": budget, "before": total, "after": after}
        if budget is not None and after > budget:
            rec["ok"] = False
    rec["note"] = "派生后重跑：剪影与比例指标、R2 压力姿势、材质与色彩指标、近中远一致性（03 §7.14）、往返测试"
    return rec


def reduce_bones(collection_name, arm_name, remove, budget_level=None, budget_overrides=None):
    """低交付级删减末端骨与次级骨链：把被删骨的权重并入其保留祖先并归一（各网格调用 bl_rig.cleanup_weights）。
    骨架对象本身不删骨（各交付级共用同一骨架与骨名）；导出时只导出该级仍被网格使用的 DEF 骨须由导出设置或导出副本骨架保证。
    返回该级仍被使用的 DEF 骨数与是否在骨数预算内。"""
    bu.need_bpy()
    import bl_rig
    coll = bpy.data.collections.get(collection_name)
    if coll is None:
        raise ValueError("REGION_NOT_FOUND: 集合 %r 不存在" % collection_name)
    arm = bu.obj(arm_name)
    unknown = [b for b in remove if b not in arm.data.bones]
    if unknown:
        raise ValueError("REGION_NOT_FOUND: 骨不存在 %s" % unknown)
    parent_of = {b.name: (b.parent.name if b.parent else None) for b in arm.data.bones}
    used, recs = set(), []
    for o in coll.objects:
        if o.type != "MESH" or o.find_armature() is None:
            continue
        recs.append(bl_rig.cleanup_weights(o.name, None, remove, parent_of))
        used |= {vg.name for vg in o.vertex_groups if vg.name in arm.data.bones and arm.data.bones[vg.name].use_deform}
    budget = _budget(budget_level, budget_overrides, "def_bone_budget") if budget_level else None
    return {"op": "build", "step": "reduce_bones", "collection": collection_name, "removed": list(remove), "def_bones_in_use": len(used),
            "budget": budget, "ok": budget is None or len(used) <= budget, "meshes": recs,
            "note": "删减后把片段重新烘焙到精简骨架，并重跑 R2 压力姿势与 A1 校验（references/deliverables.md §4）"}


def build_lod_chain(collection_name, level="L2", protect_group=None):
    """在该交付级内生成 LOD 链：LOD0 为现有网格，其余按配置 delivery.lod_chain 的面数比减面，对象名加 _LOD1、_LOD2 后缀。"""
    bu.need_bpy()
    ratios = P("delivery", "lod_chain").get(level)
    if not ratios:
        raise ValueError("INPUT_ERROR: 配置没有登记交付级 %s 的 LOD 链" % level)
    coll = bpy.data.collections.get(collection_name)
    if coll is None:
        raise ValueError("REGION_NOT_FOUND: 集合 %r 不存在" % collection_name)
    base = [o for o in coll.objects if o.type == "MESH" and "_LOD" not in o.name and not o.name.startswith(("HELPER_", "COL_"))]
    out = {}
    for o in base:
        n0 = bu.tri_count(o)
        out[o.name] = {"LOD0": n0}
        for i, r in enumerate(ratios[1:], 1):
            c = o.copy(); c.data = o.data.copy(); c.name = "%s_LOD%d" % (o.name, i)
            coll.objects.link(c)
            _drop_shape_keys(c)
            mod = c.modifiers.new("lod_decimate", "DECIMATE")
            mod.decimate_type = "COLLAPSE"; mod.ratio = float(r)
            if protect_group and c.vertex_groups.get(protect_group) is not None:
                mod.vertex_group = protect_group; mod.invert_vertex_group = True
            bu.activate(c)
            while c.modifiers.find(mod.name) > 0:
                bpy.ops.object.modifier_move_up(modifier=mod.name)
            bu.apply_modifier(c, mod.name)
            out[o.name]["LOD%d" % i] = bu.tri_count(c)
        o.name = o.name + "_LOD0"
    return {"op": "build", "step": "lod_chain", "level": level, "ratios": ratios, "objects": out,
            "switch_screen_frac": P("delivery", "lod_switch_screen_frac")}


def render_impostor_atlas(collection_name, pivot, L, out_dir, name, azimuths=8, elevations=(0.0, 30.0)):
    """Impostor 图集的分视角渲染：按方位与仰角网格逐张渲染（验收规格、透明背景），返回图像记录。反照率、法线、遮蔽分通道输出由
    bl_render_review.enable_aux_passes 开启；烘焙光照只进独立遮蔽通道，不进 BaseColor（references/deliverables.md §1 第 4 条）。
    图集拼合与 Impostor 网格的 UV 排布按目标引擎的 Impostor 方案执行（以目标引擎文档为准）。"""
    bu.need_bpy()
    import bl_render_review as rr
    import camera_registration as cr
    require_safe_name(name)
    scene = bpy.context.scene
    side = int(P("delivery", "texture_px")["L3"])
    rec = rr.apply_review_settings(scene, True, long_edge=side, aspect=(1, 1))
    rr.enable_aux_passes(bpy.context.view_layer)
    os.makedirs(out_dir, exist_ok=True)
    coll = bpy.data.collections.get(collection_name)
    if coll is None:
        raise ValueError("REGION_NOT_FOUND: 集合 %r 不存在" % collection_name)
    images = []
    for ei, el in enumerate(elevations):
        for ai in range(int(azimuths)):
            az = 360.0 * ai / int(azimuths)
            cam = rr._new_camera("CAM_impostor_%d_%d" % (ei, ai))
            cam.data.type = "ORTHO"
            cam.data.ortho_scale = 1.25 * L
            pos, right, fwd, up = cr.camera_frame(az, el, pivot, 3.0 * L)
            rr._orient(cam, pos, right, fwd, up)
            images.append(dict(rr.render_view(scene, cam.name, out_dir, "%s_e%d_a%d" % (name, ei, ai), rec, purpose="Impostor 图集渲染"), az=az, el=el))
            bpy.data.objects.remove(cam, do_unlink=True)
    return {"op": "render", "step": "impostor_atlas", "views": len(images), "tile_px": side, "images": images}
