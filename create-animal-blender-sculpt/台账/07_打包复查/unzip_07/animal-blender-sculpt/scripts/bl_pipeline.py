#!/usr/bin/env python3
"""bl_pipeline.py —— 建造步骤的驱动：按规格文件逐步调用各建造脚本，把每条操作记录写入生产台账，记录中 ok 为假即停（依赖 bpy）。

它只做“规格文件字段 → 函数调用”的固定映射（references/pipeline.md §9 的入口表），不替代闸口：每个阶段之后的数据审查、渲染、
视觉审查与独立语义检查仍按 references/review-protocol.md 执行并通过后，才运行下一阶段的步骤。需要现场判断的内容（pipeline.md §9 末尾）不在这里。
步骤（按生产顺序；括号内为读取的规格文件字段）：
  S2.armature      骨架（rig.bones）
  S2.blockout      基础体块（blockout）
  S3.parts         专用部件：眼、眼睑、叶状薄壳、薄膜、羽扇、齿列（parts，开口除外）
  S4F.fuse         融合为高模并做交界带平滑（fusion.parts、voxel_size、band_*）
  S4F.retopo       顺肢体走向的重拓扑并建立多级细分（blockout、topology.joints、fusion.retopo_target_faces、multires_levels、body_object）
  S3.cavities      口腔、鼻孔、耳道开口（parts 中 kind 为 cavity 的项；在重拓扑后的主体皮肤上切）
  S4.sculpt        程序化雕刻（sculpt_ops）
  S5.topology      拓扑报告（topology）
  S5b.bind         自动权重、权重清理与 R1 校验（rig.weight_whitelist、rig.limb_ratios、rig.tip_bones）
  S5c.controls     三段腿、扭转骨、扇形骨（rig.legs、rig.twist、rig.fans）
  S6.regions       体区顶点组（regions）
  S6.coverings     方向场、覆盖层铺设与权重转移（coverings）
  S7.rigid         刚性件绑单骨（rig.rigid_objects：[{"object", "bone"}]）
  S8.materials     材质基础层与赋材质（material_units、material_groups）、主体缝线与展开、其余对象自动分岛、花纹贴图
  S8a.animations   逐片段生成、烘焙到 DEF 骨并做 A1 校验（animations、rig.soft_contact_regions）
  SX.export        汇集 L0 集合、派生各交付级、导出、交付清单与核对（target.levels、target.fbx_levels、lod）
体长 L 取 metrology.body_length_L.value。门限来自验收契约：没有给出契约目录时，需要门限的检查不执行并在记录中写“未执行”。
适用版本：Blender 3.0 及以上。运行验证范围见 references/blender-implementation.md §9。
用法：
  blender --background file.blend --python bl_pipeline.py -- --spec XX_spec.json --out 工作目录 --steps S2.armature,S2.blockout [--contract DIR] [--ledger FILE]
  或在 Blender 内：import bl_pipeline; bl_pipeline.run(spec, ["S2.armature"], out_dir, contract_dir, ledger_path)
"""
import json
import os
import sys

sys.dont_write_bytecode = True

import bl_util as bu
import ledger as ledger_mod
from abs_common import FAIL, PASS, UNDECIDABLE

try:
    import bpy
except ImportError:
    bpy = None

COVER_KINDS = ("units", "cards", "strands")
EXPORT_PREFIXES = ("RIGID_", "EYE_", "TEETH_", "TONGUE_", "MEMB_", "COVER_", "PROP_")


class Ctx:
    def __init__(self, spec, out_dir, contract_dir):
        self.spec, self.out, self.contract = spec, out_dir, contract_dir
        self.asset = spec["asset"]
        self.arm = "RIG_" + self.asset
        self.body = spec.get("body_object") or "BODY_skin"
        L = ((spec.get("metrology") or {}).get("body_length_L") or {}).get("value")
        if not L:
            raise ValueError("INPUT_ERROR: 规格文件缺少 metrology.body_length_L.value（体长）")
        self.L = float(L)


def _not_run(what):
    return {"op": "gate_eval", "step": what, "status": "未执行", "note": "没有给出验收契约目录：门限必须来自契约，该检查未执行、未验证"}


def s2_armature(c):
    import bl_rig
    return [bl_rig.build_armature(c.arm, c.spec["rig"]["bones"])]


def s2_blockout(c):
    import bl_blockout
    return bl_blockout.build_from_spec(c.spec)


def s3_parts(c):
    import bl_parts
    import contract as contract_mod
    out = []
    for p in c.spec.get("parts", []):
        k = p["kind"]
        if k == "eye":
            out.append(bl_parts.build_eye(p))
        elif k == "eyelids":
            if not c.contract:
                out.append(_not_run("eyelids:%s" % p["id"])); continue
            out.append(bl_parts.build_eyelids(p, contract_mod.threshold(c.contract, "seam.eyelid_shell_delta")))
        elif k == "leaf":
            out.append(bl_parts.build_leaf(p, prefix=p.get("prefix", "BODY_")))
        elif k == "membrane":
            out.append(bl_parts.build_membrane(p))
        elif k == "feather_fan":
            out.append(bl_parts.build_feather_fan(p))
        elif k == "teeth":
            out.append(bl_parts.build_teeth(p))
        elif k != "cavity":
            raise ValueError("INPUT_ERROR: 未知的部件类型 %r" % k)
    return out


def s4f_fuse(c):
    import bl_fusion
    f = c.spec["fusion"]
    out = [bl_fusion.fuse(f["parts"], c.body + "_high", f["voxel_size"])]
    if f.get("band_centers"):
        out.append(bl_fusion.smooth_band(c.body + "_high", f["band_centers"], f["band_radius"], f["band_iterations"]))
        bl_fusion.clean_mesh(bu.obj(c.body + "_high"))
    return out


def s4f_retopo(c):
    import bl_fusion
    f = c.spec["fusion"]
    out = [bl_fusion.retopo_from_stations(c.spec["blockout"], c.body + "_high", c.body, f["retopo_target_faces"], joints=(c.spec.get("topology") or {}).get("joints"))]
    if out[0].get("ok") and f.get("multires_levels"):
        out.append(bl_fusion.add_multires(c.body, f["multires_levels"]))
    return out


def s3_cavities(c):
    import bl_parts
    return [bl_parts.cut_cavity(p.get("skin", c.body), p) for p in c.spec.get("parts", []) if p["kind"] == "cavity"]


def s4_sculpt(c):
    import bl_sculpt
    ops = c.spec.get("sculpt_ops", [])
    return bl_sculpt.apply_ops(ops) if ops else []


def s5_topology(c):
    import bl_parts
    t = c.spec.get("topology") or {}
    return [bl_parts.topology_report(c.body, t.get("joints", []), t.get("pole_zones", []))]


def s5b_bind(c):
    import bl_rig
    import bl_rig_checks as rc
    r = c.spec["rig"]
    out = [bl_rig.bind_auto_weights([c.body], c.arm), bl_rig.cleanup_weights(c.body, r.get("weight_whitelist") or None)]
    if not c.contract:
        return out + [_not_run("R1")]
    rc.selfproof()
    out.append(rc.check_hierarchy_naming(c.arm, r["bones"]))
    out.append(rc.check_bone_symmetry(c.arm, c.L, c.contract))
    out.append(rc.check_bones_inside(c.arm, c.body, c.contract, exempt_tails=r.get("tip_bones", [])))
    if r.get("centered_joints"):
        out.append(rc.check_joints_centered(c.arm, c.body, c.contract, joints=r["centered_joints"]))
    if r.get("limb_ratios"):
        out.append(rc.check_limb_ratios(c.arm, r["limb_ratios"], c.contract))
    return out


def s5c_controls(c):
    import bl_rig
    import bl_rig_ext
    r, out = c.spec["rig"], []
    for g in r.get("legs", []):
        out.append(bl_rig_ext.add_three_segment_leg(c.arm, g["thigh"], g["shin"], g["distal"], g["bend_dir"], g.get("root_bone")))
    for t in r.get("twist", []):
        out.append(bl_rig_ext.add_twist_bones(c.arm, t["bone"], t["segments"], [c.body], t.get("source_bone")))
    for f in r.get("fans", []):
        out.append(bl_rig_ext.add_fan_bones(c.arm, f["parent_bone"], f["roots"], f["tips"], f["name_stem"], f.get("side_suffix", "")))
    if r.get("twist"):
        out.append(bl_rig.cleanup_weights(c.body, r.get("weight_whitelist") or None))
    return out


def s6_regions(c):
    return [bu.define_regions(c.spec["regions"])] if c.spec.get("regions") else []


def s6_coverings(c):
    import bl_coverings
    import bl_groom
    import bl_rig
    cv, out = c.spec.get("coverings") or {}, []
    for host, guides in (cv.get("direction_guides") or {}).items():
        out.append(bl_coverings.build_direction_field(host, guides))
    for layer in cv.get("layers", []):
        k = layer.get("kind")
        if k not in COVER_KINDS:
            raise ValueError("INPUT_ERROR: 覆盖层 %r 的 kind 须为 %s" % (layer.get("id"), "、".join(COVER_KINDS)))
        if k == "strands":
            out.append(bl_groom.build_strands(layer)); continue
        rec = bl_coverings.scatter_units(layer) if k == "units" else bl_coverings.build_hair_cards(layer)
        out.append(rec)
        name = rec.get("object")
        if name and c.spec["rig"].get("needed", True) and bpy.data.objects.get(c.arm) is not None:
            out.append(bl_rig.transfer_cover_weights(name, layer["host"], c.arm, max_root_dist=layer.get("max_root_dist")))
    return out


def s7_rigid(c):
    import bl_rig
    return [bl_rig.bind_rigid(r["object"], c.arm, r["bone"]) for r in c.spec["rig"].get("rigid_objects", [])]


def s8_materials(c):
    import bl_materials
    import bl_patterns
    out = []
    groups = c.spec.get("material_groups") or {}
    for mss in c.spec.get("material_units", []):
        out.append(bl_materials.build_material(mss))
        for on in groups.get(mss["unit_id"], []):
            out.append(bl_materials.assign_material(on, mss["unit_id"], face_group=(mss.get("face_groups") or {}).get(on)))
    if bpy.data.objects.get(c.arm) is not None and bu.obj(c.body).find_armature() is not None:
        out.append(bl_materials.seams_from_rig(c.body, c.arm, split_at=tuple((c.spec.get("uv") or {}).get("split_at", []))))
        out.append(bl_materials.unwrap_and_check(c.body, "L0"))
    else:
        out.append(bl_materials.unwrap_and_check(c.body, "L0", method="smart"))
    for names in groups.values():
        for on in names:
            o = bu.obj(on)
            if on != c.body and o.type == "MESH" and not o.data.uv_layers:
                out.append(bl_materials.unwrap_and_check(on, "L0", method="smart"))
    for mss in c.spec.get("material_units", []):
        if mss.get("pattern"):
            for on in groups.get(mss["unit_id"], []):
                out.append(bl_patterns.synth_pattern_maps(on, mss, "L0", os.path.join(c.out, "textures"), c.asset))
    return out


def s8a_animations(c):
    import bl_anim
    import bl_rig_checks as rc
    out = []
    import gen_math as gm
    limits = {b["name"]: gm.limits_to_local(b["limits"]) for b in c.spec["rig"]["bones"] if b.get("limits")}
    if c.contract:
        rc.selfproof()
    for card in c.spec.get("animations", []):
        if not card.get("clip"):
            continue
        n = int(card["cycle_frames"])
        out.append(bl_anim.make_locomotion(c.arm, card) if card.get("locomotion") else bl_anim.key_poses(c.arm, card))
        out.append(bl_anim.bake_to_def(c.arm, card["clip"], 1, 1 + n, L=c.L))
        out.append(bl_anim.use_baked(c.arm, card["clip"]))
        if c.contract:
            out += rc.check_animation(c.arm, card, c.L, c.contract, body_name=c.body, limits=limits, ground_z=float(card.get("ground_z", 0.0)),
                                      head_bone=card.get("head_bone"), chest_bone=card.get("chest_bone"),
                                      soft_contact_groups=tuple(c.spec["rig"].get("soft_contact_regions", [])))
        else:
            out.append(_not_run("A1:%s" % card["clip"]))
    return out


def sx_export(c):
    import bl_export
    import bl_lod
    import report
    out = []
    tgt = c.spec.get("target") or {}
    levels = tgt.get("levels") or ["L0", "L1", "L2", "L3"]
    coll = bu.collection("%s_L0" % c.asset)
    members = [bu.obj(c.body)]
    for o in bpy.data.objects:
        if o.type == "MESH" and o.name.startswith(EXPORT_PREFIXES) and o.data.materials and not any(uc.name in ("TEMPLATES", "HELPERS") for uc in o.users_collection) \
                and not any(o.name.endswith(sfx) for sfx in ("_high",)) and "_LOD" not in o.name and not any(o.name.startswith("%s_L%d" % (c.asset, i)) for i in range(4)):
            members.append(o)
    arm = bpy.data.objects.get(c.arm)
    if arm is not None:
        members.append(arm)
    for o in members:
        for uc in list(o.users_collection):
            uc.objects.unlink(o)
        coll.objects.link(o)
    out.append({"op": "build", "step": "collect_L0", "collection": coll.name, "objects": [o.name for o in members]})
    lod = c.spec.get("lod") or {}
    ov = tgt.get("budget_overrides") or None
    clips = [a["clip"] for a in c.spec.get("animations", []) if a.get("clip")] or None
    exp_dir = os.path.join(c.out, "delivery")
    bpy.context.scene.frame_set(1)
    for lv in levels:
        cname = "%s_%s" % (c.asset, lv)
        if lv != "L0":
            out.append(bl_lod.derive_level(coll.name, cname, lv, protect_group=lod.get("protect_group"), budget_overrides=ov))
            rm = (lod.get("remove_bones") or {}).get(lv)
            if rm and arm is not None:
                out.append(bl_lod.reduce_bones(cname, c.arm, rm, lv, budget_overrides=ov))
        lv_clips = [a["clip"] for a in c.spec.get("animations", []) if a.get("clip") and (not a.get("levels") or lv in a["levels"])] or None
        out.append(bl_export.export_level(c.asset, lv, exp_dir, cname, with_fbx=(lv in (tgt.get("fbx_levels") or ["L1"])), clips=lv_clips if clips else None))
    man = report.manifest(exp_dir, c.asset)
    with open(os.path.join(c.out, "%s_manifest.json" % c.asset), "w", encoding="utf-8") as f:
        json.dump(man, f, ensure_ascii=False, indent=1)
    out += report.check_delivery(man, c.spec)
    return out


STEPS = [("S2.armature", s2_armature), ("S2.blockout", s2_blockout), ("S3.parts", s3_parts), ("S4F.fuse", s4f_fuse), ("S4F.retopo", s4f_retopo), ("S3.cavities", s3_cavities),
         ("S4.sculpt", s4_sculpt), ("S5.topology", s5_topology), ("S5b.bind", s5b_bind), ("S5c.controls", s5c_controls), ("S6.regions", s6_regions), ("S6.coverings", s6_coverings),
         ("S7.rigid", s7_rigid), ("S8.materials", s8_materials), ("S8a.animations", s8a_animations), ("SX.export", sx_export)]


def _bad(rec):
    if not isinstance(rec, dict):
        return False
    if rec.get("ok") is False or rec.get("error"):
        return True
    return rec.get("status") in (FAIL, UNDECIDABLE)


def run(spec, steps, out_dir, contract_dir=None, ledger_path=None, stop_on_fail=True):
    """依次执行 steps 列出的步骤。每条操作记录写入台账（给出 ledger_path 时）；某一步出现 ok 为假、error 或检查器“不通过”“不可判断”时，
    该步执行完后停止（stop_on_fail 为真）。返回 {"ran": […], "stopped_at": 步骤名或 None, "problems": [(步骤, 记录摘要)…], "records": {步骤: 记录列表}}。
    “SX.export” 的交付核对里，缺少报告、规格与契约等后续才生成的文件属于预期的不通过，按 references/deliverables.md §6 在归档时复核。"""
    bu.need_bpy()
    table = dict(STEPS)
    unknown = [s for s in steps if s not in table]
    if unknown:
        raise ValueError("INPUT_ERROR: 未知步骤 %s（可用：%s）" % (unknown, "、".join(n for n, _ in STEPS)))
    os.makedirs(out_dir, exist_ok=True)
    c = Ctx(spec, out_dir, contract_dir)
    res = {"ran": [], "stopped_at": None, "problems": [], "records": {}}
    for name in steps:
        try:
            recs = table[name](c) or []
        except Exception as e:  # 建造函数抛出的输入错误、区域缺失等：记入台账后停止
            recs = [{"op": "build", "step": name, "error": "%s: %s" % (type(e).__name__, e), "ok": False}]
        res["ran"].append(name); res["records"][name] = recs
        bad = [r for r in recs if _bad(r)]
        if ledger_path:
            for r in recs:
                op = r.get("op") if r.get("op") in ledger_mod.OPS else "gate_eval"
                ledger_mod.append(ledger_path, op, name.replace(".", "_").lower(), metrics=json.loads(json.dumps(r, ensure_ascii=False, default=str)))
        for r in bad:
            res["problems"].append((name, {k: r[k] for k in ("step", "checker_id", "status", "error", "note", "object") if k in r}))
        if bad and stop_on_fail:
            res["stopped_at"] = name
            break
    return res


def main(argv):
    if bpy is None:
        print("本脚本须在 Blender 内运行")
        return 2
    args = argv[argv.index("--") + 1:] if "--" in argv else []
    opt = dict(zip(args[::2], args[1::2]))
    for k in ("--spec", "--out", "--steps"):
        if k not in opt:
            print("INPUT_ERROR: 需要 --spec XX_spec.json --out 工作目录 --steps 步骤1,步骤2 [--contract DIR] [--ledger FILE]；可用步骤：%s" % "、".join(n for n, _ in STEPS))
            return 2
    with open(opt["--spec"], encoding="utf-8") as f:
        spec = json.load(f)
    try:
        r = run(spec, opt["--steps"].split(","), opt["--out"], opt.get("--contract"), opt.get("--ledger"))
    except ValueError as e:
        print(e)
        return 2
    print(json.dumps({k: r[k] for k in ("ran", "stopped_at", "problems")}, ensure_ascii=False, default=str))
    return 1 if r["stopped_at"] else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
