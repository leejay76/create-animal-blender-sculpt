"""第九组：用一份完整的规格文件，从空场景起经 bl_pipeline 逐步跑完 S2 到 SX（通用四足测试体，不是任何真实资产）。"""
from common import *
import shutil, time
OUT = sys.argv[sys.argv.index("--") + 1]
W = os.path.join(OUT, "e2e"); shutil.rmtree(W, ignore_errors=True); os.makedirs(W)
bpy.ops.wm.read_factory_settings(use_empty=True)
import bl_pipeline, contract as contract_mod, ledger as ledger_mod, report, bl_util as bu, bl_rig_checks
J = []
for s, x in (("l", 0.11), ("r", -0.11)):
    J += [{"name": "stifle_" + s, "center": [x, 0.26, 0.4], "axis": [0, 0.1, -1], "half_width": 0.03, "radius": 0.09},
          {"name": "elbow_" + s, "center": [x, -0.25, 0.4], "axis": [0, 0, -1], "half_width": 0.03, "radius": 0.09}]
legs = []
for s in (".L", ".R"):
    legs += [{"thigh": "DEF-thigh" + s, "shin": "DEF-shin" + s, "distal": "DEF-metatarsus" + s, "bend_dir": [0, -1, 0]},
             {"thigh": "DEF-upperarm" + s, "shin": "DEF-forearm" + s, "distal": "DEF-metacarpus" + s, "bend_dir": [0, 1, 0]}]
feet = [{"ik_bone": "CTRL-metatarsus.L_ik", "def_bone": "DEF-metatarsus.L", "phase": 0.0, "rest_height": 0.02}, {"ik_bone": "CTRL-metacarpus.L_ik", "def_bone": "DEF-metacarpus.L", "phase": 0.25, "rest_height": 0.02},
        {"ik_bone": "CTRL-metatarsus.R_ik", "def_bone": "DEF-metatarsus.R", "phase": 0.5, "rest_height": 0.02}, {"ik_bone": "CTRL-metacarpus.R_ik", "def_bone": "DEF-metacarpus.R", "phase": 0.75, "rest_height": 0.02}]
spec = {
 "asset": "test_quad", "reference_views": [], "body_object": "BODY_skin", "metrology": {"body_length_L": {"value": 1.6, "basis": "测试体"}},
 "target": {"levels": ["L0", "L1", "L2"], "fbx_levels": ["L1"], "budget_overrides": {"tri_budget_body": {"L2": 4000}, "tri_budget_cards": {"L2": 400}}},
 "blockout": SPEC["blockout"],
 "rig": {"needed": True, "bones": BONES, "legs": legs, "tip_bones": ["DEF-head", "DEF-tail_03", "DEF-metacarpus.L", "DEF-metacarpus.R", "DEF-metatarsus.L", "DEF-metatarsus.R"],
         "weight_whitelist": {}, "rigid_objects": [], "soft_contact_regions": ["reg_axilla", "reg_groin"]},
 "parts": [],
 "fusion": {"parts": BODY_PARTS, "voxel_size": 0.012, "band_centers": [], "retopo_target_faces": 6000, "multires_levels": None},
 "topology": {"joints": J, "pole_zones": []},
 "sculpt_ops": [{"id": "withers", "target": "BODY_skin", "type": "landmark", "center": [0, -0.3, 0.84], "radius": 0.08, "amount": 0.008, "falloff": "smooth"}],
 "regions": [{"name": "reg_back", "object": "BODY_skin", "all_of": [{"box": [[-0.2, -0.3, 0.7], [0.2, 0.3, 1.0]]}]},
             {"name": "reg_axilla", "object": "BODY_skin", "any_of": [{"sphere": {"center": [0.07, -0.25, 0.46], "radius": 0.06}}, {"sphere": {"center": [-0.07, -0.25, 0.46], "radius": 0.06}}]},
             {"name": "reg_groin", "object": "BODY_skin", "any_of": [{"sphere": {"center": [0.07, 0.21, 0.46], "radius": 0.06}}, {"sphere": {"center": [-0.07, 0.21, 0.46], "radius": 0.06}}]}],
 "coverings": {"direction_guides": {"BODY_skin": [{"point": [0, -0.6, 0.95], "dir": [0, 1, 0]}, {"point": [0, 0, 0.82], "dir": [0, 1, 0]}, {"point": [0, 0.4, 0.75], "dir": [0, 1, -0.3]},
                                                  {"point": [0.16, 0, 0.6], "dir": [0, 0.5, -1]}, {"point": [-0.16, 0, 0.6], "dir": [0, 0.5, -1]}]},
               "layers": [{"id": "back_cards", "host": "BODY_skin", "region_group": "reg_back", "kind": "cards", "spacing": 0.03, "length": 0.06, "width": 0.02, "embed": 0.002, "droop": 0.1, "max_root_dist": 0.01}]},
 "material_units": [{"unit_id": "COAT-BODY", "role": "fur_melanin", "color": {"final_hex": "#8C6A44"}, "material": {"metallic": 0, "roughness": {"value": 0.6, "source": "default"}},
                     "pattern": {"base": {"type": "gradient", "axis": [0, 0, 1], "from_hex": "#D8CDB8", "to_hex": "#8C6A44", "center": 0.6, "width": 0.2},
                                 "layers": [{"id": "spots", "type": "spots", "hex": "#2A2018", "coverage": 0.2, "feature_size": 0.08, "seed": 3, "roughness": 0.7}]}},
                    {"unit_id": "COAT-CARDS", "role": "fur_melanin", "color": {"final_hex": "#6E5234"}, "material": {"metallic": 0, "roughness": {"value": 0.7, "source": "default"}}}],
 "material_groups": {"COAT-BODY": ["BODY_skin"], "COAT-CARDS": ["COVER_back_cards"]},
 "animations": [{"clip": "walk", "fps": 30, "cycle_frames": 24, "loop": True, "root_motion": False, "speed": 0.16 / 0.8, "ground_z": 0.0,
                 "locomotion": {"stride": 0.16, "lift": 0.03, "duty": 0.65, "forward": [0, -1, 0], "feet": feet}},
                {"clip": "look_l", "fps": 30, "cycle_frames": 23, "loop": False, "poses": [{"frame": 1, "pose": {}}, {"frame": 12, "pose": {"DEF-head": [0, 0, 30]}}, {"frame": 24, "pose": {}}]}],
 "lod": {"protect_group": None, "remove_bones": {"L2": ["DEF-tail_03"]}},
}
json.dump(spec, open(os.path.join(W, "test_quad_spec.json"), "w"), ensure_ascii=False, indent=1)
class A: pass
a = A(); a.spec, a.out, a.ledger = os.path.join(W, "test_quad_spec.json"), os.path.join(W, "test_quad_contract"), None
step("contract init", lambda: {"rc": contract_mod.cmd_init(a), "ok": True})
CD, LG = a.out, os.path.join(W, "ledger.jsonl")
state = {}
def run(steps):
    def f():
        t0 = time.time()
        r = bl_pipeline.run(spec, steps, W, CD, LG)
        state[steps[-1]] = r
        return {"ran": r["ran"], "stopped_at": r["stopped_at"], "problems": r["problems"][:6], "n_records": {k: len(v) for k, v in r["records"].items()}, "seconds": round(time.time() - t0, 1), "ok": r["stopped_at"] is None}
    return f
# S5b.bind 含 R1 校验：测试骨架没有按细则逐关节拟合，R1 的骨在体内与关节居中两项预期不通过；这里核对流程会因此停下并写入台账
def bind():
    r = bl_pipeline.run(spec, ["S5b.bind"], W, CD, LG)
    st = {x.get("checker_id", x.get("step")): x.get("status", x.get("ok")) for x in r["records"]["S5b.bind"]}
    return {"stopped_at": r["stopped_at"], "records": st, "ok": r["stopped_at"] == "S5b.bind" and st.get("R1.hierarchy_naming") == bl_rig_checks.PASS and st.get("R1.bone_symmetry") == bl_rig_checks.PASS}
for group in (["S2.armature", "S2.blockout", "S3.parts"], ["S4F.fuse", "S4F.retopo", "S3.cavities", "S4.sculpt", "S5.topology"]):
    step("pipeline " + ",".join(group), run(group))
step("pipeline S5b.bind stops on failed R1 checks of the unfitted test rig, with records in ledger", bind)
for group in (["S5c.controls"], ["S6.regions", "S6.coverings", "S7.rigid"], ["S8.materials"]):
    step("pipeline " + ",".join(group), run(group))
def anim_strict():
    import copy
    sp = copy.deepcopy(spec); sp["rig"]["soft_contact_regions"] = []
    r = bl_pipeline.run(sp, ["S8a.animations"], W, CD, LG)
    bad = [x for x in r["records"]["S8a.animations"] if x.get("checker_id") == "A1.self_intersection" and x["status"] == "不通过"]
    others = [x["checker_id"] for x in r["records"]["S8a.animations"] if x.get("status") == "不通过" and x.get("checker_id") != "A1.self_intersection"]
    return {"stopped_at": r["stopped_at"], "self_intersection_measured": [x["measured"] for x in bad], "other_failures": others,
            "ok": r["stopped_at"] == "S8a.animations" and len(bad) >= 1 and not others}
step("pipeline S8a.animations without registered soft-contact regions: stops on A1.self_intersection (skin folds at limb roots of the test body)", anim_strict)
def anim():
    r = bl_pipeline.run(spec, ["S8a.animations"], W, CD, LG)
    st = [(x.get("checker_id") or x.get("step"), x.get("status", x.get("ok"))) for x in r["records"]["S8a.animations"]]
    soft = [x["measured"] for x in r["records"]["S8a.animations"] if x.get("checker_id") == "A1.self_intersection"]
    return {"stopped_at": r["stopped_at"], "records": st, "self_intersection": soft, "problems": r["problems"][:6],
            "ok": r["stopped_at"] is None and any(sum(m["soft_contact_pairs"].values()) > 0 for m in soft)}
step("pipeline S8a.animations with axilla/groin registered as soft-contact regions (generate, bake, A1 checks; soft-contact pairs reported)", anim)
def export():
    r = bl_pipeline.run(spec, ["SX.export"], W, CD, LG)
    recs = r["records"]["SX.export"]
    ex = [x for x in recs if x.get("exported")]
    dl = {x["checker_id"]: (x["status"], x["measured"]) for x in recs if x.get("checker_id", "").startswith("DELIVERY")}
    files = sorted(os.listdir(os.path.join(W, "delivery")))
    lv = dl["DELIVERY.level_specs"][1]
    return {"files": files, "exports_ok": [x.get("ok") for x in ex], "textures_resized": {x["level"]: [(t["from"], t["to"]) for t in x.get("textures_resized", [])] for x in ex},
            "level_specs": dl["DELIVERY.level_specs"][0], "violations": lv["violations"], "levels": {k: {q: v[q] for q in ("tri_body", "tri_cards", "joints", "texture_sizes", "animations")} for k, v in lv["levels"].items()},
            "files_present": dl["DELIVERY.files_present"], "clip_names": dl["DELIVERY.clip_names"][0], "problems": r["problems"][:5],
            "ok": all(x.get("ok") for x in ex) and len(ex) == 3 and dl["DELIVERY.level_specs"][0] == report.PASS and dl["DELIVERY.clip_names"][0] == report.PASS and dl["DELIVERY.glb_magic"][0] == report.PASS}
t0 = time.time(); step("pipeline SX.export (L0, L1, L2 + manifest + delivery checks)", export); print("export seconds", round(time.time() - t0, 1))
def ledger():
    problems = ledger_mod.verify_chain(LG)
    recs = ledger_mod.read_ledger(LG)
    return {"records": len(recs), "chain_problems": problems, "tags": sorted({r["tag"] for r in recs}), "ok": not problems and len(recs) > 30}
step("ledger chain verifies and holds every step", ledger)
def unknown():
    try: bl_pipeline.run(spec, ["S99.nope"], W); return {"ok": False}
    except ValueError as e: return {"msg": str(e)[:60], "ok": True}
step("pipeline rejects unknown step", unknown)
bpy.ops.wm.save_as_mainfile(filepath=os.path.join(W, "test_quad.blend"))
finish(os.path.join(OUT, "t9.json"))
