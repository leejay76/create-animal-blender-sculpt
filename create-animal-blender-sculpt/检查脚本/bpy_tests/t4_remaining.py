"""第四组：前三组没有直接调用到的函数。载入 t3.blend。"""
from common import *
OUT = sys.argv[sys.argv.index("--") + 1]
bpy.ops.wm.open_mainfile(filepath=os.path.join(OUT, "t3.blend"))
import subprocess, time
import bl_util as bu, bl_checks, bl_measure as bm, bl_blockout, bl_bake, bl_coverings, bl_export, bl_groom, bl_light, bl_materials, bl_parts, bl_render_review as rr, bl_rig, bl_sculpt, bl_fusion, gpu_setup, camera_registration as cr
from abs_common import read_png, write_png
scene = bpy.context.scene
CD = os.path.join(OUT, "contract")
skin = bu.obj("BODY_skin")
print("objects", sorted(o.name for o in bpy.data.objects)[:60])

# ---- gpu_setup（本机无 GPU：验证回退 CPU 的如实记录）
step("gpu.detect", lambda: (lambda d: {"version": d.get("blender_version"), "keys": sorted(d.keys()), "ok": True})(gpu_setup.detect()))
def gpu_conf():
    r = gpu_setup.configure(scene)
    c = gpu_setup.confirm_before(scene, "实跑测试", expect_gpu=True)
    return {"configure": r, "confirm": c, "ok": scene.cycles.device == "CPU" and bool(r.get("fallback") or r.get("fallback_cpu") or "CPU" in json.dumps(r))}
step("gpu.configure + confirm_before (no GPU -> CPU fallback recorded)", gpu_conf)
step("gpu.reduce_memory_without_quality_loss", lambda: {"changes": gpu_setup.reduce_memory_without_quality_loss(scene), "ok": True})
def gpu_timed():
    s = rr.apply_review_settings(scene, False, long_edge=48)
    cams = rr.panorama_cameras([0, 0, 0.5], 1.5); scene.camera = bpy.data.objects[cams[0]["object"]]
    r = gpu_setup.timed_render(scene, os.path.join(OUT, "gpu", "timed.png"), "实跑测试")
    return dict(r, ok=os.path.exists(os.path.join(OUT, "gpu", "timed.png")))
step("gpu.timed_render", gpu_timed)
step("gpu.compare_gpu_cpu (no GPU)", lambda: dict(gpu_setup.compare_gpu_cpu(scene, os.path.join(OUT, "gpu")), ok=True))

# ---- bl_measure
REG = ("BODY_skin", None)
def measure():
    V, F = bm.mesh_arrays("BODY_skin")
    bb = bm.region_bbox(REG)
    head = bm.region_vertex_indices(("BODY_skin", "reg_head"))
    sc = bm.section_centroid(REG, [0, 0, 0.62], [0, 1, 0])
    cl = bm.limb_centerline(REG, [0, 0.3, 0.62], [0, -0.3, 0.62], 0.1)
    hit, dist = bm.raycast_inward("BODY_skin", [0, 0, 2.0], [0, 0, -1])
    inside = bm.point_inside("BODY_skin", [0, 0, 0.62]); outside = bm.point_inside("BODY_skin", [0, 0, 2.0])
    gd = bm.geodesic_dist("BODY_skin", int(head[0]), int(np.argmax(V[:, 1])))
    md = bm.min_distance(("BODY_skin", "reg_head"), ("BODY_skin", "reg_back"))
    rd = bm.roundtrip_diff(["a", "b"], ["a", "b"], {"a": np.zeros((2, 3)), "b": np.ones((2, 3))}, {"a": np.zeros((2, 3)), "b": np.ones((2, 3)) + 0.001}, 1.0)
    ok = (len(V) > 0 and bb["size"][1] > 1.2 and len(head) > 0 and sc is not None and abs(sc[0]) < 0.02 and len(cl) >= 5 and hit is not None
          and 1.0 < dist < 1.3 and inside and not outside and np.isfinite(gd) and gd > 1.0 and md > 0)
    return {"V": len(V), "F": len(F), "bbox_size": bb["size"], "head_n": len(head), "section_centroid": list(map(float, sc)), "centerline_pts": len(cl),
            "ray_dist": dist, "inside": inside, "outside": outside, "geodesic": gd, "min_dist": md, "roundtrip_diff": rd, "ok": bool(ok)}
step("measure: arrays/bbox/region/section/centerline/raycast/inside/geodesic/min_distance/roundtrip_diff", measure)
def region_missing():
    try: bm.region_vertex_indices(("BODY_skin", "no_such_group")); return {"ok": False}
    except ValueError as e: return {"msg": str(e)[:80], "ok": "REGION_NOT_FOUND" in str(e)}
step("measure.region_vertex_indices(missing group -> REGION_NOT_FOUND)", region_missing)

# ---- bl_checks 其余检查器
def checks_rest():
    bl_checks.selfproof()
    V = bu.get_vertices(skin, world=True)
    recs = {}
    recs["naming"] = bl_checks.check_object_naming()
    recs["intersect_none"] = bl_checks.check_no_unexpected_intersection([{"a": ("BODY_skin", "reg_head"), "b": ("BODY_skin", "reg_back")}])
    recs["limb_root_spacing"] = bl_checks.check_limb_root_spacing([0.11, -0.3, 0.6], 0.07, [-0.11, -0.3, 0.6], 0.07)
    recs["limb_root_spacing_bad"] = bl_checks.check_limb_root_spacing([0.05, -0.3, 0.6], 0.07, [-0.05, -0.3, 0.6], 0.07)
    recs["ground"] = bl_checks.check_ground_contact([[0.11, -0.3, float(V[:, 2].min())]], 1.0, CD, ground_z=float(V[:, 2].min()))
    recs["ground_bad"] = bl_checks.check_ground_contact([[0.11, -0.3, 0.2]], 1.0, CD)
    recs["transforms"] = bl_checks.check_transforms_applied(["BODY_skin"])
    recs["topology"] = bl_checks.check_topology_numbers("BODY_skin", CD)
    recs["symmetry"] = bl_checks.check_symmetry("BODY_skin", 1.0, CD)
    # 口腔包络：一个小球放进一个大球
    a = bu.new_mesh_object("HELPER_cav", *_ico(0.2, (5, 0, 0))); b = bu.new_mesh_object("TONGUE_t", *_ico(0.05, (5, 0, 0))); c = bu.new_mesh_object("TONGUE_out", *_ico(0.05, (5.3, 0, 0)))
    recs["inside_cavity"] = bl_checks.check_inside_cavity("TONGUE_t", "HELPER_cav")
    recs["inside_cavity_bad"] = bl_checks.check_inside_cavity("TONGUE_out", "HELPER_cav")
    for o in (a, b, c): bpy.data.objects.remove(o, do_unlink=True)
    out = {k: {"status": r["status"], "m": str(r["measured"])[:100]} for k, r in recs.items()}
    P_, F_ = bl_checks.PASS, bl_checks.FAIL
    exp = {"limb_root_spacing": P_, "limb_root_spacing_bad": F_, "ground": P_, "ground_bad": F_, "transforms": P_, "inside_cavity": P_, "inside_cavity_bad": F_, "intersect_none": P_, "naming": P_}
    out["ok"] = all(out[k]["status"] == v for k, v in exp.items()); out["expected"] = exp
    return out
def _ico(r, c):
    import bmesh
    bmx = bmesh.new(); bmesh.ops.create_icosphere(bmx, subdivisions=2, radius=r)
    V = np.array([v.co[:] for v in bmx.verts]) + np.array(c); F = [[v.index for v in f.verts] for f in bmx.faces]; bmx.free()
    return V, F
step("checks: naming/intersection/limb spacing/ground/transforms/topology/symmetry/inside_cavity (with negative cases)", checks_rest)

# ---- bl_checks.main 命令行入口
def checks_main():
    spec = {"body_object": "BODY_skin", "material_groups": {"COAT-BODY": ["BODY_skin"]}, "metal_materials": [], "data_images": [], "texture_lineage": {}, "registered_opening_loops": 0, "intersection_pairs": [], "anchors": []}
    sp = os.path.join(OUT, "checks_spec.json"); json.dump(spec, open(sp, "w"))
    rc = bl_checks.main(["x", "--", "--contract", CD, "--spec", sp, "--out", os.path.join(OUT, "checks_main.json")])
    d = json.load(open(os.path.join(OUT, "checks_main.json"), encoding="utf-8"))
    return {"rc": rc, "records": [(r["checker_id"], r["status"]) for r in d["records"]], "watertight_with_particle_modifier": dict(d["records"] and [(r["checker_id"], r["status"]) for r in d["records"]]).get("SEAM.watertight"),
            "ok": rc in (0, 1) and len(d["records"]) >= 8 and dict((r["checker_id"], r["status"]) for r in d["records"]).get("SEAM.watertight") == bl_checks.PASS}
step("checks.main (contract + spec -> records file)", checks_main)

# ---- blockout / parts / fusion 小件
def blockout_small():
    sts = [st([2, 0, 0.5], 0.05, 0.05), st([2, 0.2, 0.5], 0.08, 0.06), st([2, 0.4, 0.5], 0.03, 0.03)]
    r = bl_blockout.build_part("extra_l", sts, collection="BLOCKOUT_T4")
    m = bl_blockout.mirror_stations(sts)
    r2 = bl_blockout.build_part("extra_r", m, collection="BLOCKOUT_T4")
    c = bl_fusion.clean_mesh(bu.obj("BODY_extra_l"))
    return {"l": {k: r.get(k) for k in ("watertight", "volume", "ok")}, "r_center_x": m[0]["center"][0], "r_ok": r2.get("ok"), "clean": c, "ok": r.get("ok") is not False and r2.get("ok") is not False and m[0]["center"][0] == -2}
step("blockout.build_part + mirror_stations + fusion.clean_mesh", blockout_small)
def parts_small():
    M = np.array(bl_parts.frame_matrix({"origin": [1, 2, 3], "y": [0, 1, 0.2], "z": [0, 0, 1]}))
    R = np.array(bl_parts.tooth_rotation([0, -1, 0], -1.0))
    R3 = R[:3, :3] if R.shape[0] >= 3 else R
    orth = float(np.abs(M[:3, :3].T @ M[:3, :3] - np.eye(3)).max()); det = float(np.linalg.det(M[:3, :3])); detR = float(np.linalg.det(R3))
    return {"orth_err": orth, "det": det, "origin": M[:3, 3].tolist(), "tooth_det": detR, "tooth_y": R3[:, 1].tolist(), "tooth_z": R3[:, 2].tolist(), "tooth_z_ok": bool(np.allclose(R3[:, 2], [0, 0, -1])),
            "ok": orth < 1e-9 and abs(det - 1) < 1e-9 and abs(detR - 1) < 1e-9 and np.allclose(M[:3, 3], [1, 2, 3]) and np.allclose(R3[:, 1], [0, -1, 0], atol=1e-9)}
step("parts.frame_matrix + tooth_rotation", parts_small)

# ---- sculpt 四类操作逐个（在副本上）
def sculpt_each():
    o = skin.copy(); o.data = skin.data.copy(); o.name = "BODY_sculptcopy"; scene.collection.objects.link(o)
    for m in list(o.modifiers): o.modifiers.remove(m)
    if o.data.shape_keys: 
        bu.activate(o); bpy.ops.object.shape_key_remove(all=True)
    out = {}
    V0 = bu.get_vertices(o).copy()
    out["landmark"] = bl_sculpt.op_landmark(o, {"type": "landmark", "center": [0, 0, 0.8], "radius": 0.08, "amount": 0.01, "falloff": "smooth"})
    V1 = bu.get_vertices(o).copy()
    out["polyline"] = bl_sculpt.op_polyline(o, {"type": "polyline", "points": [[0, -0.2, 0.83], [0, 0.2, 0.8]], "width": 0.04, "amount": -0.005, "falloff": "smooth"})
    V2 = bu.get_vertices(o).copy()
    out["smooth"] = bl_sculpt.op_smooth(o, {"type": "smooth", "iterations": 3, "mask_group": "reg_back"})
    V3 = bu.get_vertices(o).copy()
    out["noise"] = bl_sculpt.op_noise(o, {"type": "noise", "texture": "CLOUDS", "feature_size": 0.03, "strength": 0.004, "mask_group": "reg_back", "apply": True})
    V4 = bu.get_vertices(o).copy()
    back = bm.region_vertex_indices(("BODY_sculptcopy", "reg_back")); nb = np.setdiff1d(np.arange(len(V0)), back)
    d = [float(np.abs(b - a).max()) for a, b in ((V0, V1), (V1, V2), (V2, V3), (V3, V4))]
    outside_smooth = float(np.abs(V3 - V2)[nb].max()); outside_noise = float(np.abs(V4 - V3)[nb].max())
    bpy.data.objects.remove(o, do_unlink=True)
    return {"max_move": d, "outside_smooth": outside_smooth, "outside_noise": outside_noise, "recs": {k: str(v)[:160] for k, v in out.items()},
            "ok": all(x > 1e-6 for x in d) and d[0] <= 0.0101 and outside_smooth < 1e-9 and outside_noise < 1e-9}
step("sculpt: op_landmark/op_polyline/op_smooth/op_noise each, effect inside range, none outside mask", sculpt_each)

# ---- rig: add_ik / apply_pose
def rig_small():
    r = bl_rig.build_armature("RIG_t4", [bone("DEF-a", [3, 0, 1], [3, 0, 0.6]), bone("DEF-b", [3, 0.02, 0.6], [3, 0, 0.2], "DEF-a"),
                                       bone("CTRL-ik", [3, 0, 0.2], [3, 0, 0.1]), bone("CTRL-pole", [3, 0.5, 0.6], [3, 0.6, 0.6])])
    ik = bl_rig.add_ik("RIG_t4", "DEF-b", "CTRL-ik", chain_count=2, pole_bone="CTRL-pole", pole_angle_deg=-90.0)
    arm = bu.obj("RIG_t4")
    p = bl_rig.apply_pose("RIG_t4", {"CTRL-ik": [0, 0, 0]}, frame=1)
    arm.pose.bones["CTRL-ik"].location = (0, -0.15, 0); bpy.context.view_layer.update()
    tail = np.array(arm.matrix_world @ arm.pose.bones["DEF-b"].tail); tgt = np.array(arm.matrix_world @ arm.pose.bones["CTRL-ik"].head)
    return {"build": str(r)[:120], "ik": ik, "pose": str(p)[:120], "reach_err": float(np.linalg.norm(tail - tgt)), "ok": float(np.linalg.norm(tail - tgt)) < 1e-3}
step("rig.add_ik + apply_pose (IK reaches moved target)", rig_small)

# ---- coverings.read_direction_field / groom.write_card_textures / materials.pack_orm_png / bake.texture_size / export 命名与导出前检查
def misc():
    df = bl_coverings.read_direction_field(skin)
    card = {"id": "back_card", "width": 128, "height": 256, "strand_count": 24, "root_width_px": 3.0, "tip_width_px": 0.8, "band_hex": ["#3A2A1A", "#8C6A44", "#D8C8A0"], "seed": 3}
    ct_ = bl_groom.write_card_textures(card, os.path.join(OUT, "cards"), "test_quad", "L1")
    for n in ("ao", "ro", "me"): write_png(os.path.join(OUT, "orm_%s.png" % n), np.round(np.ones((32, 32, 1)) * 255 * {"ao": 1.0, "ro": 0.5, "me": 0.0}[n]).astype(np.uint8))
    orm = bl_materials.pack_orm_png(os.path.join(OUT, "orm_ao.png"), os.path.join(OUT, "orm_ro.png"), os.path.join(OUT, "orm_me.png"), OUT, "test_quad_coat_body_orm_l1")
    a = read_png(orm["file"] if isinstance(orm, dict) else orm)
    names = [bl_export.deliverable_name("test_quad", lv, e) for lv, e in (("L0", "glb"), ("L1", "glb"), ("L1", "fbx"), ("L2", "glb"), ("L3", "glb"))]
    try: bl_export.deliverable_name("Test Quad", "L1", "glb"); unsafe = False
    except ValueError: unsafe = True
    pre = bl_export.pre_export_checks([skin, bu.obj("RIG_test")])
    full = float(np.iinfo(a.dtype).max) if a.dtype.kind == "u" else 1.0
    px = (a[16, 31, :3] / full).round(3).tolist()
    return {"dir_field": (None if df is None else list(np.shape(df))), "card_files": sorted(ct_["files"].keys()), "card_exists": all(os.path.exists(p) for p in ct_["files"].values()), "card_cov": ct_.get("coverage"),
            "orm_px_right": px, "names": names, "unsafe_rejected": unsafe, "pre_export_problems": pre, "tex": [bl_bake.texture_size(l) for l in ("L0", "L1", "L2", "L3")],
            "ok": df is not None and unsafe and names == ["test_quad_L0.glb", "test_quad_L1_engine.glb", "test_quad_L1_engine.fbx", "test_quad_L2.glb", "test_quad_L3.glb"] and abs(px[0] - 1) < 0.02 and abs(px[1] - 0.5) < 0.02 and px[2] < 0.02}
step("coverings.read_direction_field / groom.write_card_textures / materials.pack_orm_png / bake.texture_size / export.deliverable_name + pre_export_checks", misc)

# ---- render_review 其余
def rr_rest():
    s = rr.apply_review_settings(scene, True, long_edge=64)
    rr.clear_lighting()
    # 只为缩短本机 CPU 渲染时间：隐藏高模、毛发曲线、鳞片实例与 LOD 副本（不改脚本的验收采样设置）
    for o in bpy.data.objects:
        if o.name.startswith("COVER_") or o.name.endswith("_high") or "_LOD" in o.name or o.name.startswith("RULER_"):
            o.hide_render = True
    recs = rr.render_panorama_set(scene, [0, 0, 0.5], 1.5, os.path.join(OUT, "pano"), "rp02", round_no=1, lights=("LA", "LD"), acceptance=False)   # 验收规格在本机 CPU 上每张约 80 秒；此处用非验收预览规格跑满 20 张，并核对文件名带预览标注
    settings, recs = recs["settings"], recs["images"]
    files = [r["file"] for r in recs]
    vl = bpy.context.view_layer
    aux = rr.enable_aux_passes(vl)
    clay_on = rr.set_clay_override(vl, True); has = vl.material_override is not None; rr.set_clay_override(vl, False)
    cams = rr.panorama_cameras([0, 0, 0.5], 1.5)
    return {"n": len(recs), "all_exist": all(os.path.exists(f) for f in files), "first": os.path.basename(files[0]), "aux": aux, "clay": clay_on, "clay_set": has, "clay_cleared": vl.material_override is None,
            "cam_keys": sorted(cams[0].keys()), "labelled_preview": all("preview_not_for_acceptance" in os.path.basename(f) for f in files),
            "ok": len(recs) == 20 and all(os.path.exists(f) for f in files) and all("preview_not_for_acceptance" in os.path.basename(f) for f in files) and has and vl.material_override is None}
t0 = time.time(); step("render_review.render_panorama_set(10 cams x LA, LD) + enable_aux_passes + set_clay_override", rr_rest); print("pano seconds", round(time.time() - t0, 1))
# adapter_check 由第三组的 adapter_autofix（透视与正交两种冻结相机）调用并通过，这里不重复
# ---- bl_light: 法线图与序号图读回
def light_maps():
    import glob
    nf = sorted(glob.glob(os.path.join(OUT, "light", "*normal*.png"))); xf = sorted(glob.glob(os.path.join(OUT, "light", "*index*.png")))
    if not nf or not xf: return {"files": sorted(os.listdir(os.path.join(OUT, "light"))), "ok": False}
    N, mask = bl_light.load_normal_map(nf[0]); I = bl_light.load_index_map(xf[0])
    nl = np.linalg.norm(N[mask], axis=1)
    return {"normal_shape": list(N.shape), "fg_frac": float(mask.mean()), "norm_len_p5_p95": [float(np.percentile(nl, 5)), float(np.percentile(nl, 95))], "index_values": sorted(set(int(v) for v in np.unique(I))),
            "ok": mask.mean() > 0.02 and abs(float(np.median(nl)) - 1) < 0.05 and (I >= 0).any()}
step("light.load_normal_map + load_index_map (read back t3 renders)", light_maps)
finish(os.path.join(OUT, "t4.json"))
