"""第五组：把导出的 FBX 与 GLB 各导回一个空场景，核对网格、骨架与动画片段确实在文件里。"""
from common import *
OUT = sys.argv[sys.argv.index("--") + 1]
import bl_export
def imp(kind):
    bpy.ops.wm.read_factory_settings(use_empty=True)
    f = os.path.join(OUT, "exp", "test_quad_L1_engine." + kind)
    if kind == "fbx": bpy.ops.import_scene.fbx(filepath=f)
    else: bpy.ops.import_scene.gltf(filepath=f)
    arms = [o for o in bpy.data.objects if o.type == "ARMATURE"]; meshes = [o for o in bpy.data.objects if o.type == "MESH"]
    skinned = [m.name for m in meshes if m.find_armature() is not None]
    acts = sorted(a.name for a in bpy.data.actions)
    bones = len(arms[0].data.bones) if arms else 0
    return {"file_bytes": os.path.getsize(f), "armatures": len(arms), "bones": bones, "meshes": sorted(m.name for m in meshes), "skinned": skinned, "actions": acts,
            "ok": len(arms) == 1 and bones > 0 and len(skinned) >= 1 and len(acts) >= 2}
step("import exported FBX back", lambda: imp("fbx"))
step("import exported GLB back", lambda: imp("glb"))
step("export.inspect_glb", lambda: (lambda g: dict(g, ok=bool(g.get("animations")) and bool(g.get("skins", 1))))(bl_export.inspect_glb(os.path.join(OUT, "exp", "test_quad_L1_engine.glb"))))
# 其余烘焙类型：高模到低模（选中到活动）、厚度、ID、反照率、位置
def bake_more():
    bpy.ops.wm.open_mainfile(filepath=os.path.join(OUT, "t3.blend"))
    import bl_bake, bl_util as bu
    low, high = bu.obj("BODY_skin"), bu.obj("BODY_skin_high")
    out = {"types": bl_bake.available_bake_types()}
    bd = os.path.join(OUT, "bake2")
    r = bl_bake.bake_map(low, "NORMAL", "L3", bd, high_objs=[high], cage_extrusion_L=0.02, L=1.6, name="body_skin_normal_hi2lo_l3")
    out["hi2lo_normal"] = {"saved": r["saved_check"], "device": r["device"]["scene_device"], "samples": r["samples"]}
    from abs_common import read_png
    a = read_png(r["file"]).astype(np.float64); a /= (65535.0 if a.max() > 255 else 255.0)
    cov = a[..., :3].reshape(-1, 3); nz = cov[(np.abs(cov - cov[0]) > 1e-3).any(axis=1)]
    out["hi2lo_normal"]["blue_mean_of_baked_texels"] = float(nz[:, 2].mean()) if len(nz) else None
    try:
        bl_bake.bake_map(low, "NORMAL", "L3", bd, high_objs=[high]); out["cage_required"] = False
    except ValueError as e: out["cage_required"] = "cage_extrusion_L" in str(e)
    try:
        bl_bake.bake_map(low, "AO", "L3", bd, samples=1); out["low_samples_rejected"] = False
    except ValueError as e: out["low_samples_rejected"] = "不得低于" in str(e)
    for kind in ("THICKNESS", "ID"):
        d = bl_bake.bake_derived(low, kind, "L3", bd, L=1.6); out[kind.lower()] = d["saved_check"]
    for bt in ("DIFFUSE", "POSITION", "ROUGHNESS"):
        if bt in out["types"]:
            d = bl_bake.bake_map(low, bt, "L3", bd); out[bt.lower()] = {"is_data": d["is_data"], "saved": d["saved_check"], "exists": os.path.exists(d["file"])}
        else: out[bt.lower()] = "本版本无此类型"
    out["ok"] = bool(out["hi2lo_normal"]["saved"].get("ok") and out["cage_required"] and out["low_samples_rejected"] and out["thickness"].get("ok") and out["id"].get("ok")
                     and (out["hi2lo_normal"]["blue_mean_of_baked_texels"] or 0) > 0.6)
    return out
import time; t0 = time.time(); step("bake: high-to-low NORMAL, THICKNESS, ID, DIFFUSE, POSITION, ROUGHNESS; guards", bake_more); print("bake2 seconds", round(time.time() - t0, 1))
finish(os.path.join(OUT, "t5.json"))
