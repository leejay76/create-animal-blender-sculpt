"""第八组：预览器一致性的 Blender 侧对照渲染；交付清单；审查包（图版、问卷、判定）在真实渲染图上的运行。"""
from common import *
OUT = sys.argv[sys.argv.index("--") + 1]
import subprocess
import bl_render_review as rr, bl_util as bu, preview_parity as pp, build_preview, review_pack, report
bpy.ops.wm.open_mainfile(filepath=os.path.join(OUT, "t3.blend"))
GLB = os.path.join(OUT, "exp", "test_quad_L1_engine.glb")
PD = os.path.join(OUT, "parity"); os.makedirs(PD, exist_ok=True)
spec = pp.make_spec([0, 0, 0.45], 1.65, width=640, height=480)
json.dump(spec, open(os.path.join(PD, "parity.json"), "w"), indent=1)
n_before = len(bpy.data.objects)
r = step("render_review.render_parity_set", lambda: (lambda x: dict(x, ok=all(os.path.exists(i["file"]) and os.path.exists(i["index_file"]) for i in x["images"]) and len(x["images"]) == 2))(rr.render_parity_set(GLB, spec, PD)))
step("parity scene cleaned up", lambda: {"objects_before": n_before, "objects_after": len(bpy.data.objects), "scenes": [s.name for s in bpy.data.scenes], "ok": len(bpy.data.objects) == n_before and "HELPER_parity" not in [s.name for s in bpy.data.scenes]})
def prev():
    parts = [{"node": "BODY_skin", "name_zh": "主体皮肤", "group": "skin", "order": 0}, {"node": "RIGID_tailfeather_01", "name_zh": "尾羽", "group": "keratin", "order": 1}]
    rc, msg = build_preview.build("test_quad", GLB, parts, None, os.path.join(PD, "test_quad_preview.html"), parity=spec)
    return {"rc": rc, "ok": rc == 0}
step("build_preview with parity spec", prev)
import bl_export
def writeback():
    rec = {"asset": "test_quad", "changes": [
        {"key": "tail_len", "kind": "dimension", "target": "RIGID_tailfeather_01", "property": "y", "original": 1.0, "value": 1.2},
        {"key": "coat_rough", "kind": "material", "target": "COAT-BODY", "property": "roughness", "original": 0.6, "value": 0.7},
        {"key": "irid_rough", "kind": "material", "target": "SHELL-IRID", "property": "roughness", "original": 0.5, "value": 0.35},
        {"key": "irid_metal", "kind": "material", "target": "SHELL-IRID", "property": "metalness", "original": 0.0, "value": 0.4},
        {"key": "ghost", "kind": "dimension", "target": "NO_SUCH", "property": "x", "original": 1.0, "value": 2.0}]}
    mm_ = bpy.data.materials.new("SHELL-IRID"); mm_.use_nodes = True
    o = bu.obj("RIGID_tailfeather_01"); z0 = o.scale[2]
    plan = bl_export.apply_param_changes(rec, apply=False)
    unchanged = abs(o.scale[2] - z0) < 1e-12
    done = bl_export.apply_param_changes(rec, apply=True)
    st = {c["key"]: c["status"] for c in done["changes"]}
    m = bpy.data.materials["SHELL-IRID"]; bsdf = next(n for n in m.node_tree.nodes if n.type == "BSDF_PRINCIPLED")
    r_ok = bsdf.inputs["Roughness"].is_linked or abs(bsdf.inputs["Roughness"].default_value - 0.35) < 1e-6
    return {"plan": {c["key"]: c["status"] for c in plan["changes"]}, "done": st, "dry_run_left_scene_unchanged": unchanged, "scale_z_after": o.scale[2] / z0, "unfreeze": done["unfreeze"],
            "ok": unchanged and abs(o.scale[2] / z0 - 1.2) < 1e-6 and st["ghost"] == "unresolved" and st["irid_metal"] in ("rejected", "linked") and st["coat_rough"] in ("linked", "applied") and r_ok and not done["ok"]}
step("export.apply_param_changes (dry run, apply, linked, rejected, unresolved)", writeback)
finish(os.path.join(OUT, "t8a.json"))
