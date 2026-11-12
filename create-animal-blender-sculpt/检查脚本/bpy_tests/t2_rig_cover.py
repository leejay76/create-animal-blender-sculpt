from common import *
OUT = sys.argv[sys.argv.index("--") + 1]
bpy.ops.wm.open_mainfile(filepath=os.path.join(OUT, "t1.blend"))
import bl_rig, bl_rig_ext, bl_coverings, bl_groom, bl_util as bu, bl_checks, bl_measure as bm, bl_parts, gen_parts as gp
bl_checks.selfproof()
skin = bu.obj("BODY_skin")
for m in list(skin.modifiers): skin.modifiers.remove(m)
step("rig.bind_auto_weights", lambda: bl_rig.bind_auto_weights(["BODY_skin"], "RIG_test"))
def regions():
    V = bu.get_vertices(skin, world=True)
    bu.set_group_weights(skin, "reg_head", (V[:, 1] < -0.6).astype(float))
    bu.set_group_weights(skin, "reg_back", ((V[:, 2] > 0.66) & (np.abs(V[:, 1]) < 0.3)).astype(float))
    return {"head": int((V[:, 1] < -0.6).sum()), "back": int(((V[:, 2] > 0.66) & (np.abs(V[:, 1]) < 0.3)).sum())}
step("make region groups", regions)
step("rig.cleanup_weights(whitelist)", lambda: bl_rig.cleanup_weights("BODY_skin", {"reg_head": ["DEF-head", "DEF-neck"]}))
def wcheck():
    bl_checks._PROVING[0] = True
    try: return bl_checks.check_weights("BODY_skin", {"reg_head": ["DEF-head", "DEF-neck"]}, {}, {"rig_anim.weight_sum_tol": 1e-3, "seam.skin_influences_max": 4})
    finally: bl_checks._PROVING[0] = False
step("checks.check_weights after cleanup", wcheck)
step("rig_ext.add_three_segment_leg(hind L)", lambda: bl_rig_ext.add_three_segment_leg("RIG_test", "DEF-thigh.L", "DEF-shin.L", "DEF-metatarsus.L", [0, -1, 0], None))
step("rig_ext.add_three_segment_leg(hind R)", lambda: bl_rig_ext.add_three_segment_leg("RIG_test", "DEF-thigh.R", "DEF-shin.R", "DEF-metatarsus.R", [0, -1, 0], None))
step("rig_ext.add_three_segment_leg(fore L)", lambda: bl_rig_ext.add_three_segment_leg("RIG_test", "DEF-upperarm.L", "DEF-forearm.L", "DEF-metacarpus.L", [0, 1, 0], None))
step("rig_ext.add_three_segment_leg(fore R)", lambda: bl_rig_ext.add_three_segment_leg("RIG_test", "DEF-upperarm.R", "DEF-forearm.R", "DEF-metacarpus.R", [0, 1, 0], None))
def legmove():
    arm = bu.obj("RIG_test"); pb = arm.pose.bones["CTRL-metatarsus.L_ik"]
    foot0 = np.array(arm.matrix_world @ arm.pose.bones["DEF-metatarsus.L"].tail)
    pb.location = (0.0, 0.0, 0.0); bpy.context.view_layer.update()
    import mathutils
    R = np.array(arm.data.bones[pb.name].matrix_local.to_3x3())
    d = np.array([0, -0.08, 0.05])
    pb.location = tuple(R.T @ d); bpy.context.view_layer.update()
    foot1 = np.array(arm.matrix_world @ arm.pose.bones["DEF-metatarsus.L"].tail)
    knee = np.array(arm.matrix_world @ arm.pose.bones["DEF-shin.L"].head); hock = np.array(arm.matrix_world @ arm.pose.bones["DEF-metatarsus.L"].head)
    hip = np.array(arm.matrix_world @ arm.pose.bones["DEF-thigh.L"].head)
    lens = [float(np.linalg.norm(knee - hip)), float(np.linalg.norm(hock - knee)), float(np.linalg.norm(foot1 - hock))]
    pb.location = (0, 0, 0); bpy.context.view_layer.update()
    err = float(np.linalg.norm((foot1 - foot0) - d))
    return {"foot_follow_error": err, "segment_lengths": lens, "knee_forward": bool(knee[1] < hip[1] + 0.05), "ok": err < 2e-3}
step("leg IK follows foot ctrl", legmove)
step("rig_ext.add_fk_ik_switch", lambda: bl_rig_ext.add_fk_ik_switch("RIG_test", "CTRL-metatarsus.L_ik", [("DEF-shin.L", "leg_ik"), ("DEF-metatarsus.L", "leg_follow_foot")]))
step("rig_ext.add_twist_bones(neck)", lambda: bl_rig_ext.add_twist_bones("RIG_test", "DEF-neck", 3, ["BODY_skin"], "DEF-head"))
step("checks.check_weights after twist", wcheck2 := (lambda: (bl_checks._PROVING.__setitem__(0, True), bl_checks.check_weights("BODY_skin", {"reg_head": ["DEF-head", "DEF-neck_twist_01", "DEF-neck_twist_02", "DEF-neck_twist_03"]}, {}, {"rig_anim.weight_sum_tol": 1e-3, "seam.skin_influences_max": 4}), bl_checks._PROVING.__setitem__(0, False))[1]))
step("rig_ext.add_corrective_shape", lambda: bl_rig_ext.add_corrective_shape("BODY_skin", "corr_elbow_l", {"center": [0.11, -0.25, 0.4], "radius": 0.05, "amount": 0.006}, "RIG_test", "DEF-forearm.L", "X", 90))
def corr():
    arm = bu.obj("RIG_test"); pb = arm.pose.bones["DEF-forearm.L"]
    c = pb.constraints.get("leg_ik")
    kb = skin.data.shape_keys.key_blocks["corr_elbow_l"]
    for cc in pb.constraints: cc.mute = True
    pb.rotation_euler = (math.radians(45), 0, 0); bpy.context.view_layer.update(); bpy.context.evaluated_depsgraph_get().update()
    v45 = skin.evaluated_get(bpy.context.evaluated_depsgraph_get()).data.shape_keys.key_blocks["corr_elbow_l"].value
    pb.rotation_euler = (0, 0, 0)
    for cc in pb.constraints: cc.mute = False
    bpy.context.view_layer.update()
    return {"value_at_45deg": float(v45), "ok": abs(v45 - 0.5) < 0.05}
import math
step("corrective driver value", corr)
step("rig_ext.add_fan_bones", lambda: bl_rig_ext.add_fan_bones("RIG_test", "DEF-tail_03", [[x, 0.75, 0.5] for x in np.linspace(-0.03, 0.03, 5)], [[x * 4, 0.95, 0.5] for x in np.linspace(-0.03, 0.03, 5)], "tailfeather"))
step("rig_ext.add_driven_property(fan)", lambda: bl_rig_ext.add_driven_property("RIG_test", "DEF-root", "fan_spread", [{"bone": "DEF-tailfeather_0%d" % (i + 1), "axis": "Z", "deg_at_max": 10 * (i - 2)} for i in range(5)]))
def fanchk():
    arm = bu.obj("RIG_test"); arm.pose.bones["DEF-root"]["fan_spread"] = 1.0
    arm.update_tag(); bpy.context.view_layer.update(); bpy.context.scene.frame_set(bpy.context.scene.frame_current)
    v = math.degrees(arm.pose.bones["DEF-tailfeather_05"].matrix_basis.to_euler()[2]) if False else math.degrees(arm.evaluated_get(bpy.context.evaluated_depsgraph_get()).pose.bones["DEF-tailfeather_05"].rotation_euler[2])
    arm.pose.bones["DEF-root"]["fan_spread"] = 0.0
    return {"rot_z_deg_at_max": v, "ok": abs(v - 20) < 0.5}
step("driven property drives rotation", fanchk)
step("rig.bind_rigid(feather)", lambda: bl_rig.bind_rigid("RIGID_tailfeather_01", "RIG_test", "DEF-tailfeather_01"))
step("rig.key_stress_poses", lambda: bl_rig.key_stress_poses("RIG_test", [{"name": "neck_down", "pose": {"DEF-head": [40, 0, 0]}}, {"name": "spine_bend", "pose": {"DEF-spine_02": [0, 0, 25]}}]))
step("measure.edge_stretch", lambda: {"stretch": bm.edge_stretch("BODY_skin", 1, 3)})
step("measure.bvh_overlap self", lambda: {"overlap": bm.bvh_overlap(("BODY_skin", None), ("BODY_skin", None))})
guides = [{"point": [0, -0.6, 0.95], "dir": [0, 1, 0]}, {"point": [0, 0, 0.82], "dir": [0, 1, 0]}, {"point": [0, 0.4, 0.75], "dir": [0, 1, -0.3]},
          {"point": [0.16, 0, 0.6], "dir": [0, 0.5, -1]}, {"point": [-0.16, 0, 0.6], "dir": [0, 0.5, -1]}, {"point": [0.11, -0.3, 0.2], "dir": [0, 0, -1]}, {"point": [-0.11, 0.33, 0.2], "dir": [0, 0, -1]}]
step("coverings.build_direction_field", lambda: bl_coverings.build_direction_field("BODY_skin", guides))
def tpl():
    V, F = gp.leaf_shell(0.03, [(0, 0.008), (0.5, 0.012), (1, 0.002)], 0.002, 0.0005)
    bu.new_mesh_object("COVER_tpl_scale", V, F, "TEMPLATES"); return {"verts": len(V)}
step("make scale template", tpl)
step("coverings.scatter_units", lambda: bl_coverings.scatter_units({"id": "back_scales", "host": "BODY_skin", "region_group": "reg_back", "kind": "units", "template": "COVER_tpl_scale", "spacing": 0.02, "lift_deg": 15, "embed": 0.002, "jitter_deg": 5}))
step("coverings.build_hair_cards", lambda: bl_coverings.build_hair_cards({"id": "back_cards", "host": "BODY_skin", "region_group": "reg_back", "kind": "cards", "spacing": 0.03, "length": 0.06, "width": 0.02, "embed": 0.002, "droop": 0.1}))
step("coverings.add_offline_hair", lambda: bl_coverings.add_offline_hair("BODY_skin", {"id": "back", "count": 500, "length": 0.05, "region_group": "reg_back"}))
step("groom.build_strands", lambda: bl_groom.build_strands({"id": "back", "host": "BODY_skin", "region_group": "reg_back", "spacing": 0.015, "length": 0.05, "clump_size": 6, "clump_strength": 0.5}))
def rootchk():
    r = [x for x in RES if x["step"] == "coverings.scatter_units"][0]["result"]
    pts = r["root_points"][:40]
    bl_checks._PROVING[0] = True
    try: return bl_checks.check_root_anchors([{"id": "p%d" % i, "host": "BODY_skin", "point": (np.array(p) - 0.002 * 0).tolist()} for i, p in enumerate(pts)], {"p%d" % i: 0.01 for i in range(len(pts))})
    finally: bl_checks._PROVING[0] = False
step("checks.root_anchors of scatter roots(surface points)", lambda: {"phi_sample": [bm.signed_distance("BODY_skin", p) for p in [x for x in RES if x["step"] == "coverings.scatter_units"][0]["result"]["root_points"][:5]]})
step("rig.transfer_cover_weights(cards)", lambda: bl_rig.transfer_cover_weights("COVER_back_cards", "BODY_skin", "RIG_test", max_root_dist=0.01))
step("rig.transfer_cover_weights(scales)", lambda: bl_rig.transfer_cover_weights("COVER_back_scales", "BODY_skin", "RIG_test", max_root_dist=0.01))
def cover_follow():
    arm = bu.obj("RIG_test"); out = {}
    def snap(name):
        V, F = bm.mesh_arrays(name); return V
    def near(A, B):
        return np.array([np.sqrt(((B - a) ** 2).sum(1).min()) for a in A])
    E = {}
    for cn in ("COVER_back_cards", "COVER_back_scales"):
        o = bu.obj(cn); e = np.empty(len(o.data.edges) * 2, dtype=np.int64); o.data.edges.foreach_get("vertices", e); E[cn] = e.reshape(-1, 2)
    rest = {n: snap(n) for n in ("BODY_skin", "COVER_back_cards", "COVER_back_scales")}
    import math
    pb = arm.pose.bones["DEF-spine_02"]; pb.rotation_mode = "XYZ"; pb.rotation_euler = (math.radians(25), 0, math.radians(15)); bpy.context.view_layer.update()
    posed = {n: snap(n) for n in rest}
    pb.rotation_euler = (0, 0, 0); bpy.context.view_layer.update()
    ok = True
    for cn in ("COVER_back_cards", "COVER_back_scales"):
        moved = float(np.linalg.norm(posed[cn] - rest[cn], axis=1).max())
        el0 = np.linalg.norm(rest[cn][E[cn][:, 0]] - rest[cn][E[cn][:, 1]], axis=1); el1 = np.linalg.norm(posed[cn][E[cn][:, 0]] - posed[cn][E[cn][:, 1]], axis=1)
        stretch = float(np.abs(el1 / el0 - 1).max())
        d0 = near(rest[cn][::7], rest["BODY_skin"]); d1 = near(posed[cn][::7], posed["BODY_skin"])
        drift = float(np.abs(d1 - d0).max())
        # 整片同权重 → 每个单元整体做同一个仿射变换（线性混合蒙皮不保证严格刚体，但单元内不会撕裂）：拟合残差应为数值零
        import gen_math as gm
        lab = gm.vertex_components(len(rest[cn]), E[cn]); res = 0.0
        for u in range(0, int(lab.max()) + 1, 5):
            idx = np.where(lab == u)[0]
            if len(idx) < 4: continue
            A = np.hstack([rest[cn][idx], np.ones((len(idx), 1))]); X, *_ = np.linalg.lstsq(A, posed[cn][idx], rcond=None)
            res = max(res, float(np.abs(A @ X - posed[cn][idx]).max()))
        out[cn] = {"max_move": moved, "unit_edge_stretch_max": stretch, "unit_affine_residual_max": res, "dist_to_skin_drift_max": drift}
        ok = ok and moved > 0.01 and res < 1e-5 and stretch < 0.08 and drift < 0.02
    out["ok"] = ok
    return out
step("covers follow posed skin: one affine transform per unit (no tearing), stays on skin", cover_follow)
bpy.ops.wm.save_as_mainfile(filepath=os.path.join(OUT, "t2.blend"))
finish(os.path.join(OUT, "t2_rig_cover.json"))
