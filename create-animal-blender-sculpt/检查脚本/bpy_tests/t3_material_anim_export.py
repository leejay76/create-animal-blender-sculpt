from common import *
import math, time
OUT = sys.argv[sys.argv.index("--") + 1]
bpy.ops.wm.open_mainfile(filepath=os.path.join(OUT, "t2.blend"))
import bl_materials, bl_patterns, bl_light, bl_render_review as rr, bl_bake, bl_anim, bl_secondary, bl_lod, bl_export, bl_util as bu, bl_checks, bl_measure as bm, gpu_setup, camera_registration as cr, post_export, contract as contract_mod, color_tools as ct
scene = bpy.context.scene
scene.frame_set(1)
arm = bu.obj("RIG_test")
arm.animation_data_clear()
for pb in arm.pose.bones:
    pb.rotation_euler = (0, 0, 0); pb.rotation_quaternion = (1, 0, 0, 0); pb.location = (0, 0, 0)
skin = bu.obj("BODY_skin")
mss = {"unit_id": "COAT-BODY", "role": "fur_melanin", "color": {"final_hex": "#8C6A44"}, "material": {"metallic": 0, "roughness": {"value": 0.6, "source": "default"}, "anisotropy": {"value": 0.3}},
       "pattern": {"base": {"type": "gradient", "axis": [0, 0, 1], "from_hex": "#D8CDB8", "to_hex": "#8C6A44", "center": 0.6, "width": 0.2},
                   "layers": [{"id": "spots", "type": "spots", "hex": "#2A2018", "coverage": 0.2, "feature_size": 0.08, "seed": 3, "roughness": 0.7}]}}
step("materials.build_material", lambda: bl_materials.build_material(mss))
step("materials.assign_material", lambda: bl_materials.assign_material("BODY_skin", "COAT-BODY"))
def seams():
    V = bu.get_vertices(skin); me = skin.data
    idx = [e.index for e in me.edges if abs(V[e.vertices[0]][0]) < 0.012 and abs(V[e.vertices[1]][0]) < 0.012 and V[e.vertices[0]][2] < 0.62 and V[e.vertices[1]][2] < 0.62]
    return idx
def unwrap_midline_only():
    r = bl_materials.unwrap_and_check("BODY_skin", "L3", seams())
    # 只切躯干中线：四肢末端应被报告为近零面积（脚本须如实判不通过）
    return {"reported_not_ok": not r["ok"], "zero_uv_faces": r["zero_uv_faces"], "ok": (not r["ok"]) and r["zero_uv_faces"] > 0}
step("materials.unwrap_and_check(midline only -> must report failure)", unwrap_midline_only)
step("materials.unwrap_and_check(smart)", lambda: bl_materials.unwrap_and_check("BODY_skin", "L3", method="smart"))
t0 = time.time()
step("patterns.synth_pattern_maps", lambda: bl_patterns.synth_pattern_maps("BODY_skin", mss, "L3", os.path.join(OUT, "tex"), "test_quad"))
print("pattern seconds", round(time.time() - t0, 1))
step("patterns.add_view_color_shift", lambda: (bl_materials.build_material(dict(mss, unit_id="SHELL-IRID")), bl_patterns.add_view_color_shift("SHELL-IRID", ["#204060", "#208040", "#806020"]))[1])
step("patterns.add_view_color_shift(thin film)", lambda: bl_patterns.add_view_color_shift("SHELL-IRID", ["#204060", "#208040"], thickness_nm=400, film_ior=1.4))
def checks_hard():
    bl_checks.selfproof()
    recs = [bl_checks.check_metallic_binary(()), bl_checks.check_material_isolation({"COAT-BODY": ["BODY_skin"]}), bl_checks.check_no_background_image_in_materials()]
    lin = [r for r in RES if r["step"] == "patterns.synth_pattern_maps"][0]["result"]
    recs.append(bl_checks.check_texture_lineage(set(), lin["lineage"]))
    recs.append(bl_checks.check_colorspaces(set(lin["data_images"])))
    return [{"id": r["checker_id"], "status": r["status"], "m": str(r["measured"])[:120]} for r in recs]
step("checks.hard rules on built scene", checks_hard)
# 审查渲染（小分辨率，验收采样）
def review():
    s = rr.apply_review_settings(scene, True, long_edge=96)
    cams = rr.panorama_cameras([0, 0, 0.5], 1.5)
    rr.setup_lighting("LA", [0, 0, 0.5], 1.5)
    rec = rr.render_view(scene, cams[6]["object"], os.path.join(OUT, "rev"), "rp02_pano_front_left_la_r1", s)
    return {"cams": len(cams), "file_exists": os.path.exists(rec["file"]), "device": rec["device"]["scene_device"], "samples": rec["samples"], "res": rec["resolution"]}
t0 = time.time(); step("render_review: settings+panorama+lighting+render", review); print("render seconds", round(time.time() - t0, 1))
def regcam():
    cam = {"az": 60.0, "el": 10.0, "s": 1.0, "du": 3.0, "dv": -2.0, "width": 128, "height": 96, "pivot": [0, 0, 0.5], "L": 1.5, "d_L": 4.0, "fov_v_deg": 20.0, "ortho": False}
    scene.render.resolution_x, scene.render.resolution_y, scene.render.resolution_percentage = 128, 96, 100
    markers = [[0, -0.8, 0.85], [0, 0.7, 0.5], [0.15, 0, 0.6], [-0.11, 0.33, 0.02], [0, 0, 0.8]]
    o, tried = rr.adapter_autofix("ref_a", cam, markers)
    return {"found": o is not None, "tried": [(t["shift_sign"], t["shift_unit"], round(t["max_px_err"], 3), t["ok"]) for t in tried], "ok": o is not None}
r = step("render_review.camera_from_registration + adapter_autofix", regcam)
def ortho():
    cam = {"az": -90.0, "el": 0.0, "s": 1.0, "du": 0.0, "dv": 0.0, "width": 128, "height": 96, "pivot": [0, 0, 0.5], "L": 1.5, "d_L": 4.0, "fov_v_deg": 20.0, "ortho": True}
    o, tried = rr.adapter_autofix("ref_o", cam, [[0, -0.8, 0.85], [0, 0.7, 0.5], [0.15, 0, 0.6]])
    return {"found": o is not None, "tried": [(t["shift_sign"], t["shift_unit"], round(t["max_px_err"], 3)) for t in tried][:2], "ok": o is not None}
step("render_review ortho camera adapter", ortho)
# 光照测量渲染
def light():
    rr.apply_review_settings(scene, True, long_edge=384)
    camname = [o.name for o in bpy.data.objects if o.name.startswith("CAM_ref_ref_a")][0]
    scene.render.resolution_x, scene.render.resolution_y = 384, 288
    n = bl_light.render_normal_map(camname, os.path.join(OUT, "light"), "v1")
    i = bl_light.render_index_map(camname, os.path.join(OUT, "light"), "v1")
    s = rr.apply_review_settings(scene, True, long_edge=384); scene.render.resolution_x, scene.render.resolution_y = 384, 288
    img = rr.render_view(scene, camname, os.path.join(OUT, "light"), "v1_beauty", s)
    slot = [k for k, sl in enumerate(skin.material_slots) if sl.material and sl.material.name == "COAT-BODY"][0]
    m = bl_light.measure_view(img["file"], n["file"], i["file"], {"COAT-BODY": slot})
    out = {"normal": {k: n[k] for k in ("normal_length_median", "facing_camera_fraction", "ok")}, "measure": m, "ok": n["ok"] and m["COAT-BODY"]["ratios"] is not None}
    if out["ok"]:
        sol = bl_light.solve_view(img["file"], n["file"], i["file"], {"COAT-BODY": slot}, camname)
        out["solve_world"] = sol["world"]; out["solve_ok"] = sol["ok"]
        out["round"] = bl_light.correction_round(m, m, [{"id": "COAT-BODY", "hex": "#8C6A44", "role": "fur_melanin", "area_frac": 1.0}])["within_count"]
    return out
t0 = time.time(); step("light: normal map + index map + measure + solve + round", light); print("light seconds", round(time.time() - t0, 1))
def ruler():
    rr.clear_lighting(); rr.setup_lighting("LA", [3, 0, 0], 1.5)
    key = [o for o in bpy.data.objects if o.name.startswith("LIGHT_LA_key")][0]
    kd = np.array(key.location) - np.array([3, 0, 0])
    r = bl_materials.build_color_ruler(["#8C6A44", "#C9B79A"], kd, origin=(3, 0, 0))
    cams = bl_materials.build_ruler_cameras(r, kd)
    s = rr.apply_review_settings(scene, True, long_edge=512); scene.render.resolution_x, scene.render.resolution_y = 512, 512
    scene.render.film_transparent = False
    imgs = [(rr.render_view(scene, cams[k], os.path.join(OUT, "ruler"), "ruler_%s_r1" % k.lower(), s)["file"], cams[k]) for k in ("A", "B")]
    rd = bl_materials.read_color_ruler(imgs, r["cards"])
    fails = [(x["checker_id"], str(x["measured"])[:30]) for x in rd["records"] if x["status"] != "通过"]
    return {"cards": len(r["cards"]), "checks": len(rd["records"]), "cameras": sorted(set(rd["camera_used"].values())), "failed": fails, "ok": not fails}
step("materials.build_color_ruler + read_color_ruler", ruler)
# 烘焙（L3：512）
def bake():
    types = bl_bake.available_bake_types()
    a = bl_bake.bake_map(skin, "AO", "L3", os.path.join(OUT, "bake"))
    n = bl_bake.bake_map(skin, "NORMAL", "L3", os.path.join(OUT, "bake"))
    d = bl_bake.bake_derived(skin, "CURVATURE", "L3", os.path.join(OUT, "bake"))
    return {"types": types, "ao": {k: a[k] for k in ("size", "samples", "margin_px", "saved_check", "is_data")}, "normal_saved": n["saved_check"], "curv_saved": d["saved_check"],
            "ok": all(x["saved_check"].get("ok") for x in (a, n, d))}
t0 = time.time(); step("bake: AO + NORMAL + CURVATURE with saved-value readback", bake); print("bake seconds", round(time.time() - t0, 1))
# 动画
card = {"clip": "walk", "fps": 30, "cycle_frames": 24, "loop": True, "root_motion": False,
        "locomotion": {"stride": 0.16, "lift": 0.03, "duty": 0.65, "forward": [0, -1, 0],
                       "feet": [{"ik_bone": "CTRL-metatarsus.L_ik", "phase": 0.0}, {"ik_bone": "CTRL-metacarpus.L_ik", "phase": 0.25}, {"ik_bone": "CTRL-metatarsus.R_ik", "phase": 0.5}, {"ik_bone": "CTRL-metacarpus.R_ik", "phase": 0.75}],
                       "body_bob": {"bone": "DEF-root", "amplitude": 0.01, "cycles_per_stride": 2}}}
step("anim.make_locomotion", lambda: bl_anim.make_locomotion("RIG_test", card))
def foot():
    ev = bm.footfall_events("RIG_test", ["DEF-metatarsus.L", "DEF-metacarpus.L"], 1, 24, ground_z=0.02, height_tol=0.004, L=1.0, body_velocity=[0, -0.16 / 24, 0])
    return {k: {"duty": round(v["duty_factor"], 3), "touchdown": [round(x, 3) for x in v["touchdown_phase"]], "max_slide": v["max_slide"]} for k, v in ev.items()}
step("measure.footfall_events on generated walk", foot)
step("anim.bake_to_def", lambda: bl_anim.bake_to_def("RIG_test", "walk", 1, 25))
step("anim.use_baked", lambda: bl_anim.use_baked("RIG_test", "walk"))
step("anim.check_loop", lambda: bl_anim.check_loop("RIG_test", 1, 25, 1.0))
step("secondary.bake_chain(tail, loop)", lambda: bl_secondary.bake_chain("RIG_test", {"chain": ["DEF-tail_01", "DEF-tail_02", "DEF-tail_03"], "stiffness": 0.3, "damping": 0.3, "gravity_scale": 0.0}, 1, 25, loop=True))
step("anim.check_loop after secondary", lambda: bl_anim.check_loop("RIG_test", 1, 25, 1.0))
step("secondary.write_engine_config", lambda: bl_secondary.write_engine_config([{"chain": ["DEF-tail_01", "DEF-tail_02", "DEF-tail_03"], "stiffness": 0.3, "damping": 0.3}], os.path.join(OUT, "spring.json")))
def poses():
    r = bl_anim.key_poses("RIG_test", {"clip": "look_l", "poses": [{"frame": 1, "pose": {}}, {"frame": 12, "pose": {"DEF-head": [0, 0, 30]}}, {"frame": 24, "pose": {}}]})
    return [r, bl_anim.bake_to_def("RIG_test", "look_l", 1, 24)]
step("anim.key_poses + bake_to_def", poses)
# 分级与导出
def collect():
    c = bu.collection("test_quad_L0")
    for n in ["BODY_skin", "COVER_back_cards", "RIGID_tailfeather_01"]:
        o = bu.obj(n)
        for uc in list(o.users_collection): uc.objects.unlink(o)
        c.objects.link(o)
    for uc in list(arm.users_collection): uc.objects.unlink(arm)
    c.objects.link(arm)
    return {"objects": [o.name for o in c.objects]}
step("collect L0 collection", collect)
step("lod.derive_level(L2)", lambda: bl_lod.derive_level("test_quad_L0", "test_quad_L2", "L2", budget_overrides={"tri_budget_body": {"L2": 2500}, "tri_budget_cards": {"L2": 600}}))
step("lod.reduce_bones", lambda: bl_lod.reduce_bones("test_quad_L2", "RIG_test", ["DEF-tail_03"], "L2"))
step("lod.build_lod_chain", lambda: bl_lod.build_lod_chain("test_quad_L2", "L2"))
def impostor():
    r = bl_lod.render_impostor_atlas("test_quad_L0", [0, 0, 0.5], 1.5, os.path.join(OUT, "imp"), "test_impostor", azimuths=2, elevations=(0.0,))
    json.dump(r["images"], open(os.path.join(OUT, "imp", "images.json"), "w"), default=str)
    rc = post_export.main(["atlas", "--images", os.path.join(OUT, "imp", "images.json"), "--out", os.path.join(OUT, "imp", "atlas.png"), "--frames", os.path.join(OUT, "imp", "frames.json")])
    return {"views": r["views"], "tile_px": r["tile_px"], "atlas_rc": rc, "ok": rc == 0}
t0 = time.time(); step("lod.render_impostor_atlas + post_export atlas", impostor); print("impostor seconds", round(time.time() - t0, 1))
def export_below_spec():
    # 贴图是按 L3 边长生成的：按 L1 导出时须被判为低于规格（不得放大充数）
    scene.frame_set(1)
    r = bl_export.export_level("test_quad", "L1", os.path.join(OUT, "exp_below"), "test_quad_L0", clips=["walk", "look_l"])
    return {"export_ok": r["ok"], "textures_below_spec": r["textures_below_spec"], "ok": r["ok"] is False and len(r["textures_below_spec"]) >= 1}
step("export.export_level(L1) with L3-size textures is flagged below spec", export_below_spec)
t0 = time.time()
step("patterns.synth_pattern_maps at L1 size", lambda: bl_patterns.synth_pattern_maps("BODY_skin", mss, "L1", os.path.join(OUT, "tex"), "test_quad"))
print("pattern L1 seconds", round(time.time() - t0, 1))
def export():
    scene.frame_set(1)
    r = bl_export.export_level("test_quad", "L1", os.path.join(OUT, "exp"), "test_quad_L0", clips=["walk", "look_l"])
    return r
r = step("export.export_level(L1 glb+fbx)", export)
def contract():
    spec = {"asset": "test_quad", "reference_views": []}
    json.dump(spec, open(os.path.join(OUT, "spec.json"), "w"))
    class A: pass
    a = A(); a.spec, a.out, a.ledger = os.path.join(OUT, "spec.json"), os.path.join(OUT, "contract"), None
    import shutil; shutil.rmtree(a.out, ignore_errors=True)
    return {"rc": contract_mod.cmd_init(a)}
step("contract init for roundtrip threshold", contract)
step("export.roundtrip_check", lambda: bl_export.roundtrip_check(os.path.join(OUT, "exp", "test_quad_L1_engine.glb"), "RIG_test", "BODY_skin", 1.0, os.path.join(OUT, "contract"), clip="walk", frames=[1, 7, 13, 19, 25]))
def preview():
    import build_preview
    parts = [{"node": "BODY_skin", "name_zh": "主体皮肤", "group": "skin", "order": 0}, {"node": "RIGID_tailfeather_01", "name_zh": "尾羽", "group": "keratin", "order": 1}]
    rc, msg = build_preview.build("test_quad", os.path.join(OUT, "exp", "test_quad_L1_engine.glb"), parts, None, os.path.join(OUT, "exp", "test_quad_preview.html"))
    return {"rc": rc, "ok": rc == 0, "size": os.path.getsize(msg) if rc == 0 else msg}
step("build_preview from real exported glb", preview)
bpy.ops.wm.save_as_mainfile(filepath=os.path.join(OUT, "t3.blend"))
finish(os.path.join(OUT, "t3_material_anim_export.json"))
