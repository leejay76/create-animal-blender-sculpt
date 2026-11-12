from common import *
bpy.ops.wm.read_factory_settings(use_empty=True)
import bl_blockout, bl_rig, bl_fusion, bl_sculpt, bl_parts, bl_util as bu, bl_checks, bl_measure as bm, metrics_mesh as mm
OUT = sys.argv[sys.argv.index("--") + 1]
step("blockout.build_from_spec", lambda: bl_blockout.build_from_spec(SPEC))
step("rig.build_armature", lambda: bl_rig.build_armature("RIG_test", BONES))
step("fusion.fuse", lambda: bl_fusion.fuse(BODY_PARTS, "BODY_skin_high", voxel_size=0.012))
step("fusion.smooth_band", lambda: bl_fusion.smooth_band("BODY_skin_high", [[0.11, -0.3, 0.58], [-0.11, -0.3, 0.58]], 0.08, 5))
step("fusion.retopo_quads", lambda: bl_fusion.retopo_quads("BODY_skin_high", "BODY_skin", target_faces=3000))
step("fusion.shrinkwrap_to", lambda: bl_fusion.shrinkwrap_to("BODY_skin", "BODY_skin_high"))
def sculpt():
    o = bu.obj("BODY_skin")
    V = bu.get_vertices(o, world=True)
    bu.set_group_weights(o, "shoulder", (np.linalg.norm(V - np.array([0.13, -0.3, 0.62]), axis=1) < 0.15).astype(float))
    ops = [{"id": "scap", "target": "BODY_skin", "type": "landmark", "center": [0.15, -0.3, 0.66], "radius": 0.08, "amount": 0.01},
           {"id": "groove", "target": "BODY_skin", "type": "polyline", "points": [[0.16, -0.1, 0.62], [0.16, 0.2, 0.62]], "width": 0.03, "amount": -0.004},
           {"id": "pores", "target": "BODY_skin", "type": "noise", "texture": "CLOUDS", "feature_size": 0.02, "strength": 0.003, "mask_group": "shoulder"},
           {"id": "sm", "target": "BODY_skin", "type": "smooth", "iterations": 3, "mask_group": "shoulder"}]
    return bl_sculpt.apply_ops(ops)
step("sculpt.apply_ops(4 types)", sculpt)
step("sculpt.save_baseline", lambda: bl_sculpt.save_baseline("BODY_skin", os.path.join(OUT, "baseline.npy")))
step("checks.selfproof", lambda: {k: v["ok"] for k, v in bl_checks.selfproof().items()} )
step("checks.watertight(skin)", lambda: bl_checks.check_watertight("BODY_skin"))
def frozen():
    V0 = np.load(os.path.join(OUT, "baseline.npy"))
    return bl_checks.check_frozen_unchanged("BODY_skin", V0, np.zeros(len(V0), bool), 1.0, {"form.freeze_vertex_drift_max": 1e-5}) if False else {"baseline_vertices": int(len(V0))}
step("baseline readable", frozen)
step("fusion.add_multires", lambda: bl_fusion.add_multires("BODY_skin", 1))
eye = {"id": "eye_l", "kind": "eye", "frame": {"origin": [0.06, -0.7, 0.9], "y": [0.6, -0.8, 0], "z": [0, 0, 1]}, "radius": 0.02, "iris_radius": 0.009, "cornea_radius": 0.013, "pupil_w": 0.002, "pupil_h": 0.006}
step("parts.build_eye", lambda: bl_parts.build_eye(eye))
lids = dict(eye, kind="eyelids", thickness=0.003, half_width_deg=55, open_upper_deg=18, open_lower_deg=12, outer_deg=60)
step("parts.build_eyelids", lambda: bl_parts.build_eyelids(lids, 0.05))
def lidcheck():
    bl_checks._PROVING[0] = True
    try: return bl_checks.check_eyelid_concentric(["BODY_eye_l_lid_upper", "lid_inner"], [0.06, -0.7, 0.9], 0.02, {"seam.eyelid_shell_delta": 0.05})
    finally: bl_checks._PROVING[0] = False
r = step("checks.eyelid_concentric on built lids", lidcheck)
step("parts.build_leaf(ear)", lambda: bl_parts.build_leaf({"id": "ear_l", "frame": {"origin": [0.05, -0.62, 0.94], "y": [0.3, 0, 1], "z": [0.2, -1, 0]}, "length": 0.09, "width_profile": [[0, 0.02], [0.4, 0.03], [1, 0.003]], "thickness_root": 0.008, "thickness_tip": 0.002, "cup": 0.3, "curl": 0.3}))
step("parts.build_membrane", lambda: bl_parts.build_membrane({"id": "web", "edge_a": [[0.5, 0, 0.5], [0.6, -0.3, 0.5], [0.65, -0.6, 0.5]], "edge_b": [[0.5, 0, 0.5], [0.8, -0.25, 0.5], [1.0, -0.45, 0.5]], "sag": 0.2}))
step("parts.build_feather_fan", lambda: bl_parts.build_feather_fan({"id": "tailfeather", "feather": {"length": 0.2, "vane_lead": 0.012, "vane_trail": 0.025}, "roots": [[x, 0.75, 0.5] for x in np.linspace(-0.03, 0.03, 5)], "dir_first": [-0.5, 1, 0], "dir_last": [0.5, 1, 0], "normal": [0, 0, 1]}))
step("parts.build_teeth", lambda: bl_parts.build_teeth({"id": "upper", "frame": {"origin": [0, -0.8, 0.82], "y": [0, -1, 0], "z": [0, 0, 1]}, "arch_width": 0.05, "arch_depth": 0.06, "upper": True,
     "formula": [{"kind": "incisor", "count": 3, "width": 0.004, "height": 0.006, "depth": 0.003}, {"kind": "canine", "count": 1, "width": 0.005, "height": 0.012, "depth": 0.005}, {"kind": "molar", "count": 3, "width": 0.007, "height": 0.005, "depth": 0.006}]}))
def cavity():
    o = bu.obj("BODY_skin")
    for m in list(o.modifiers): o.modifiers.remove(m)
    return bl_parts.cut_cavity("BODY_skin", {"id": "mouth", "stations": [st([0, -0.95, 0.82], 0.015, 0.008), st([0, -0.86, 0.82], 0.02, 0.01), st([0, -0.78, 0.83], 0.03, 0.015), st([0, -0.72, 0.84], 0.02, 0.012)], "up_hint": [0, 0, 1]})
step("parts.cut_cavity", cavity)
step("checks.watertight after cavity", lambda: bl_checks.check_watertight("BODY_skin"))
step("parts.topology_report", lambda: bl_parts.topology_report("BODY_skin", [{"name": "elbow_l", "center": [0.11, -0.28, 0.4], "axis": [0, 0, 1], "half_width": 0.05, "radius": 0.09}], [{"name": "elbow_l", "center": [0.11, -0.28, 0.4], "radius": 0.04}]))
step("parts.add_joint_loops", lambda: bl_parts.add_joint_loops("BODY_skin", [0.11, -0.28, 0.4], [0, 0, 1], [-0.012, 0.012], 0.09))
step("checks.watertight after loops", lambda: bl_checks.check_watertight("BODY_skin"))
step("measure.section_area", lambda: {"area": bm.section_area("BODY_skin", [0, 0, 0.62], [0, 1, 0])})
step("measure.signed_distance", lambda: {"inside": bm.signed_distance("BODY_skin", [0, 0, 0.62]), "outside": bm.signed_distance("BODY_skin", [0, 0, 1.5])})
bpy.ops.wm.save_as_mainfile(filepath=os.path.join(OUT, "t1.blend"))
finish(os.path.join(OUT, "t1_geometry.json"))
