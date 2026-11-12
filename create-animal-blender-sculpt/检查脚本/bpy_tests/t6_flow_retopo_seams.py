"""第六组：顺肢体走向的重拓扑（由体块站位）与按骨架标记 UV 缝线。载入 t1.blend（融合高模、骨架）。"""
from common import *
OUT = sys.argv[sys.argv.index("--") + 1]
bpy.ops.wm.open_mainfile(filepath=os.path.join(OUT, "t1.blend"))
import bl_fusion, bl_parts, bl_rig, bl_materials, bl_checks, bl_util as bu, bl_measure as bm, bl_render_review as rr, gen_math as gm
bl_checks.selfproof()
J = []
for s, x in (("l", 0.11), ("r", -0.11)):
    J += [{"name": "stifle_" + s, "center": [x, 0.26, 0.4], "axis": [0, 0.1, -1], "half_width": 0.03, "radius": 0.09},
          {"name": "hock_" + s, "center": [x, 0.36, 0.22], "axis": [0, 0, -1], "half_width": 0.03, "radius": 0.07},
          {"name": "elbow_" + s, "center": [x, -0.28, 0.4], "axis": [0, 0, -1], "half_width": 0.03, "radius": 0.09},
          {"name": "carpus_" + s, "center": [x, -0.3, 0.2], "axis": [0, 0, -1], "half_width": 0.03, "radius": 0.07}]
J.append({"name": "neck_mid", "center": [0, -0.52, 0.78], "axis": [0, -0.77, 0.63], "half_width": 0.04, "radius": 0.13})
r = step("fusion.retopo_from_stations", lambda: bl_fusion.retopo_from_stations(SPEC["blockout"], "BODY_skin_high", "BODY_skin_flow", 6000, joints=J))
def budget_small():
    r2 = bl_fusion.retopo_from_stations(SPEC["blockout"], "BODY_skin_high", "BODY_skin_tmp", 300, joints=J)
    o = bpy.data.objects.get("BODY_skin_tmp")
    if o: bpy.data.objects.remove(o, do_unlink=True)
    return {"reported_not_ok": not r2["ok"], "note": r2.get("note"), "ok": not r2["ok"]}
step("fusion.retopo_from_stations(budget too small -> must report failure)", budget_small)
def wt():
    bl_checks._PROVING[0] = True
    try: return bl_checks.check_watertight("BODY_skin_flow")
    finally: bl_checks._PROVING[0] = False
step("checks.watertight(flow retopo)", wt)
def topo():
    t = bl_parts.topology_report("BODY_skin_flow", J, [])
    jr = t["joint_rings"]
    return {"rings": {k: v["rings"] for k, v in jr.items()}, "alignment": {k: round(v["alignment"], 3) for k, v in jr.items()}, "aligned_all": all(v["aligned"] for v in jr.values()),
            "rings_min": min(v["rings"] for v in jr.values()), "pole_count": t["pole_count"], "ok": all(v["aligned"] for v in jr.values()) and min(v["rings"] for v in jr.values()) >= 3}
step("parts.topology_report on flow retopo: every joint band aligned with >= 3 rings", topo)
def compare_quadriflow():
    t = bl_parts.topology_report("BODY_skin", J, [])
    return {"quadriflow_aligned": {k: v["aligned"] for k, v in t["joint_rings"].items()}, "ok": True}
step("reference: same report on QuadriFlow retopo (BODY_skin from t1)", compare_quadriflow)
def selfhit():
    h = bm.bvh_overlap(("BODY_skin_flow", None), ("BODY_skin_flow", None)) if False else None
    V, F = bm.mesh_arrays("BODY_skin_flow")
    import metrics_mesh as mm
    return {"signed_volume": mm.mesh_health(V, F)["signed_volume"], "high_volume": mm.mesh_health(*bm.mesh_arrays("BODY_skin_high"))["signed_volume"], "ok": True}
step("volume low vs high", selfhit)
step("rig.bind_auto_weights(flow)", lambda: bl_rig.bind_auto_weights(["BODY_skin_flow"], "RIG_test"))
step("rig.cleanup_weights(flow)", lambda: bl_rig.cleanup_weights("BODY_skin_flow"))
def charts():
    c = bl_materials._auto_charts(bu.obj("RIG_test"))
    return {"charts": c, "ok": len(c) >= 6}
step("materials auto charts from rig", charts)
s = step("materials.seams_from_rig", lambda: bl_materials.seams_from_rig("BODY_skin_flow", "RIG_test"))
u = step("materials.unwrap_and_check(seams from rig)", lambda: bl_materials.unwrap_and_check("BODY_skin_flow", "L3"))
def split_head():
    s2 = bl_materials.seams_from_rig("BODY_skin_flow", "RIG_test", split_at=["DEF-head", "DEF-neck"])
    u2 = bl_materials.unwrap_and_check("BODY_skin_flow", "L3")
    return {"charts": s2["chart_count"], "seams_ok": s2["ok"], "spread_faces": u2["texel_rel_spread"], "spread_area": u2["texel_rel_spread_area"], "zero": u2["zero_uv_faces"],
            "before_area": u["texel_rel_spread_area"], "ok": s2["ok"] and u2["ok"] and s2["chart_count"] > s["chart_count"]}
step("materials.seams_from_rig(split_at head, neck) + unwrap", split_head)
def seams_hidden():
    o = bu.obj("BODY_skin_flow"); V = bu.get_vertices(o, world=True); me = o.data
    # 外侧可见面上的缝线长度占比：肢体外侧（|x| 大于肢体中心的一侧）与背侧（z 高于躯干中心）
    tot = out = 0.0
    for e in me.edges:
        if e.use_seam:
            a, b = V[e.vertices[0]], V[e.vertices[1]]; l = float(np.linalg.norm(a - b)); m = 0.5 * (a + b); tot += l
            if (abs(m[0]) > 0.125 and m[2] < 0.45) or (m[2] > 0.75 and abs(m[1]) < 0.3): out += l
    isl = bl_materials.unwrap_and_check.__doc__ and None
    return {"seam_length": tot, "on_limb_outer_or_back": out, "frac": out / tot, "ok": out / tot < 0.05}
step("seam placement: share of seam length on limb outer side or on the back", seams_hidden)
def pose_ok():
    arm = bu.obj("RIG_test"); import math
    V0, F = bm.mesh_arrays("BODY_skin_flow")
    for bn, rot in (("DEF-shin.L", (40, 0, 0)), ("DEF-forearm.L", (-40, 0, 0)), ("DEF-neck", (20, 0, 15))):
        pb = arm.pose.bones[bn]; pb.rotation_mode = "XYZ"; pb.rotation_euler = tuple(math.radians(a) for a in rot)
    bpy.context.view_layer.update()
    V1, _ = bm.mesh_arrays("BODY_skin_flow")
    es = bm.edge_stretch(("BODY_skin_flow", None)) if False else None
    E = np.array([e.vertices[:] for e in bu.obj("BODY_skin_flow").data.edges])
    l0 = np.linalg.norm(V0[E[:, 0]] - V0[E[:, 1]], axis=1); l1 = np.linalg.norm(V1[E[:, 0]] - V1[E[:, 1]], axis=1)
    import metrics_mesh as mm
    vol0, vol1 = mm.mesh_health(V0, F)["signed_volume"], mm.mesh_health(V1, F)["signed_volume"]
    for bn in ("DEF-shin.L", "DEF-forearm.L", "DEF-neck"): arm.pose.bones[bn].rotation_euler = (0, 0, 0)
    bpy.context.view_layer.update()
    return {"moved": float(np.linalg.norm(V1 - V0, axis=1).max()), "edge_stretch_p99": float(np.percentile(np.abs(l1 / l0 - 1), 99)), "edge_stretch_max": float(np.abs(l1 / l0 - 1).max()),
            "volume_ratio": vol1 / vol0, "ok": float(np.linalg.norm(V1 - V0, axis=1).max()) > 0.02 and 0.9 < vol1 / vol0 < 1.1}
step("posed deformation on flow retopo (40 deg knee and elbow, neck turn)", pose_ok)
def render():
    o = bu.obj("BODY_skin_flow")
    for ob in bpy.data.objects:
        if ob.type in ("MESH", "CURVES", "CURVE") and ob is not o: ob.hide_render = True
    arm = bu.obj("RIG_test"); arm.hide_render = True
    w = o.modifiers.new("w", "WIREFRAME"); w.thickness = 0.0025; w.use_replace = False
    sc = bpy.context.scene; st = rr.apply_review_settings(sc, False, long_edge=2000)
    cams = rr.panorama_cameras([0, 0, 0.45], 1.05); rr.setup_lighting("LD", [0, 0, 0.45], 1.05)
    files = [rr.render_view(sc, c["object"], os.path.join(OUT, "flow"), c["id"] + "_flow6", st)["file"] for c in cams if c["id"] in ("pano_front_left", "pano_bottom", "pano_left")]
    o.modifiers.remove(w)
    # UV 版图
    me = o.data; uv = np.array([l.uv[:] for l in me.uv_layers.active.data]); img = np.full((768, 768, 3), 255, dtype=np.uint8)
    for p in me.polygons:
        li = list(p.loop_indices)
        for a, b in zip(li, li[1:] + li[:1]):
            n = 60
            for t in np.linspace(0, 1, n):
                q = uv[a] * (1 - t) + uv[b] * t; x, y = int(q[0] * 767), int((1 - q[1]) * 767)
                if 0 <= x < 768 and 0 <= y < 768: img[y, x] = (40, 40, 40)
    from abs_common import write_png
    write_png(os.path.join(OUT, "flow", "uv_layout.png"), img)
    return {"files": [os.path.basename(f) for f in files], "ok": True}
step("render wireframe views + UV layout image", render)
bpy.ops.wm.save_as_mainfile(filepath=os.path.join(OUT, "t6.blend"))
finish(os.path.join(OUT, "t6.json"))
