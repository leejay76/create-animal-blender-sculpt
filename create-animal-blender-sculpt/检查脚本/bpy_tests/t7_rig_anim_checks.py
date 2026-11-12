"""第七组：R1 骨架校验器与 A1 动画校验器。"""
from common import *
OUT = sys.argv[sys.argv.index("--") + 1]
import bl_rig_checks as rc, bl_util as bu, bl_anim, bl_measure as bm
CD = os.path.join(OUT, "contract")
bpy.ops.wm.open_mainfile(filepath=os.path.join(OUT, "t6.blend"))
sp = step("rig_checks.selfproof", lambda: (lambda r: dict(r, ok=all(v["ok"] for v in r.values())))(rc.selfproof()))
TIPS = ["DEF-head", "DEF-tail_03", "DEF-metacarpus.L", "DEF-metacarpus.R", "DEF-metatarsus.L", "DEF-metatarsus.R"]
def short(r): return {"status": r["status"], "m": json.loads(json.dumps(r["measured"], default=str))}
r1 = step("R1.bones_inside on test rig vs flow retopo", lambda: short(rc.check_bones_inside("RIG_test", "BODY_skin_flow", CD, exempt_tails=TIPS)))
step("R1.joints_centered (limb mid joints)", lambda: short(rc.check_joints_centered("RIG_test", "BODY_skin_flow", CD, joints=["DEF-forearm.L", "DEF-forearm.R", "DEF-shin.L", "DEF-shin.R", "DEF-metacarpus.L", "DEF-metatarsus.L"])))
step("R1.bone_symmetry", lambda: (lambda r: dict(short(r), ok=r["status"] == rc.PASS))(rc.check_bone_symmetry("RIG_test", 1.0, CD)))
step("R1.hierarchy_naming vs spec", lambda: (lambda r: dict(short(r), ok=r["status"] == rc.PASS))(rc.check_hierarchy_naming("RIG_test", BONES)))
def hier_bad():
    r = rc.check_hierarchy_naming("RIG_test", [b for b in BONES if b["name"] != "DEF-head"] + [{"name": "DEF-ghost", "parent": "DEF-root"}])
    return {"status": r["status"], "m": r["measured"], "ok": r["status"] == rc.FAIL and r["measured"]["missing"] == ["DEF-ghost"] and r["measured"]["extra"] == ["DEF-head"]}
step("R1.hierarchy_naming detects missing and extra", hier_bad)
def ratios():
    arm = bu.obj("RIG_test"); la, lb = arm.data.bones["DEF-thigh.L"].length, arm.data.bones["DEF-shin.L"].length
    g = rc.check_limb_ratios("RIG_test", [{"name": "thigh_shin", "a": ["DEF-thigh.L"], "b": ["DEF-shin.L"], "measured": la / lb * 1.02}], CD)
    b = rc.check_limb_ratios("RIG_test", [{"name": "thigh_shin", "a": ["DEF-thigh.L"], "b": ["DEF-shin.L"], "measured": la / lb * 1.2}], CD)
    return {"good": g["status"], "bad": b["status"], "ok": g["status"] == rc.PASS and b["status"] == rc.FAIL}
step("R1.limb_ratios (2% off passes, 20% off fails)", ratios)
# A1：t3.blend 里已烘焙的 walk
bpy.ops.wm.open_mainfile(filepath=os.path.join(OUT, "t3.blend"))
rc.selfproof()
card = {"clip": "walk", "fps": 30, "cycle_frames": 24, "loop": True, "root_motion": False, "speed": 0.16 / (24 / 30.0),
        "locomotion": {"stride": 0.16, "lift": 0.03, "duty": 0.65, "forward": [0, -1, 0],
                       "feet": [{"ik_bone": "CTRL-metatarsus.L_ik", "def_bone": "DEF-metatarsus.L", "phase": 0.0}, {"ik_bone": "CTRL-metacarpus.L_ik", "def_bone": "DEF-metacarpus.L", "phase": 0.25},
                                {"ik_bone": "CTRL-metatarsus.R_ik", "def_bone": "DEF-metatarsus.R", "phase": 0.5}, {"ik_bone": "CTRL-metacarpus.R_ik", "def_bone": "DEF-metacarpus.R", "phase": 0.75}]}}
step("anim.use_baked(walk)", lambda: bl_anim.use_baked("RIG_test", "walk"))
LIM = {"DEF-forearm.L": {"x": [-10, 140]}, "DEF-forearm.R": {"x": [-10, 140]}}
def a1():
    rs = rc.check_animation("RIG_test", card, 1.0, CD, body_name="BODY_skin", ground_z=0.02, head_bone="DEF-head", chest_bone="DEF-spine_02")
    out = {r["checker_id"]: {"status": r["status"], "m": json.loads(json.dumps(r["measured"], default=str))} for r in rs}
    out["ok"] = all(v["status"] in (rc.PASS, None) for k, v in out.items())
    return out
step("A1.check_animation on baked walk", a1)
def a1_bad():
    c2 = json.loads(json.dumps(card)); c2["locomotion"]["feet"][1]["phase"] = 0.5; c2["speed"] = card["speed"] * 1.3
    rs = rc.check_animation("RIG_test", c2, 1.0, CD, limits={"DEF-forearm.L": {"x": [-1, 1]}}, ground_z=0.02)
    st = {r["checker_id"]: r["status"] for r in rs}
    return {"status": st, "ok": st.get("A1.phase") == rc.FAIL and st.get("A1.speed") == rc.FAIL and st.get("A1.joint_limits") == rc.FAIL}
step("A1 detects wrong phase table, wrong speed, exceeded limits", a1_bad)
def uncert():
    rc._CERTIFIED.clear()
    r = rc.check_bone_symmetry("RIG_test", 1.0, CD)
    return {"status": r["status"], "code": r["fail_code"], "ok": r["status"] == rc.UNDECIDABLE}
step("uncertified checker returns undecidable", uncert)
finish(os.path.join(OUT, "t7.json"))
