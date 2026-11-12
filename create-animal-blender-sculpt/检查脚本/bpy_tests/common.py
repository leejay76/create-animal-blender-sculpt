"""在 bpy 模块（无界面 Blender）里实跑 skill 的 Blender 侧脚本所用的公共部分：通用测试体的规格（不是任何真实资产）。"""
import json, os, sys, traceback
import numpy as np
SK = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", "..", "animal-blender-sculpt", "scripts"))
sys.path.insert(0, SK)
sys.dont_write_bytecode = True
import bpy

RES = []
def step(name, fn):
    try:
        r = fn()
        ok = True
        if isinstance(r, dict) and r.get("ok") is False: ok = False
        if isinstance(r, list) and any(isinstance(x, dict) and x.get("ok") is False for x in r): ok = False
        RES.append({"step": name, "ran": True, "ok": ok, "result": r})
        print(("PASS " if ok else "NOTOK"), name, json.dumps(r, ensure_ascii=False, default=str)[:300])
        return r
    except Exception as e:
        RES.append({"step": name, "ran": False, "ok": False, "error": "%s: %s" % (type(e).__name__, e), "trace": traceback.format_exc()[-1500:]})
        print("ERROR", name, "%s: %s" % (type(e).__name__, e)); print(traceback.format_exc()[-900:])
        return None

def st(c, w, h, eps=1.0): return {"center": c, "half_width": w, "half_height": h, "eps": eps}
# 通用四足测试体：头朝 −Y，长度单位米
L = 1.0
SPEC = {"asset": "test_quad",
 "blockout": [
  {"id": "trunk", "stations": [st([0, 0.45, 0.62], 0.10, 0.12), st([0, 0.3, 0.62], 0.15, 0.17), st([0, 0.0, 0.62], 0.16, 0.19, 0.9), st([0, -0.3, 0.64], 0.15, 0.2, 0.9), st([0, -0.45, 0.66], 0.10, 0.13)], "up_hint": [0, 0, 1]},
  {"id": "neck", "stations": [st([0, -0.4, 0.68], 0.08, 0.11), st([0, -0.52, 0.78], 0.07, 0.09), st([0, -0.62, 0.86], 0.06, 0.08)]},
  {"id": "head", "stations": [st([0, -0.58, 0.87], 0.07, 0.08), st([0, -0.68, 0.87], 0.075, 0.08), st([0, -0.8, 0.84], 0.05, 0.055), st([0, -0.88, 0.82], 0.03, 0.035)]},
  {"id": "foreleg", "mirror": True, "up_hint": [0, 1, 0], "stations": [st([0.11, -0.3, 0.6], 0.06, 0.07), st([0.11, -0.28, 0.4], 0.04, 0.05), st([0.11, -0.3, 0.2], 0.03, 0.035), st([0.11, -0.3, 0.02], 0.035, 0.04)]},
  {"id": "hindleg", "mirror": True, "up_hint": [0, 1, 0], "stations": [st([0.11, 0.32, 0.6], 0.07, 0.09), st([0.11, 0.26, 0.4], 0.045, 0.06), st([0.11, 0.36, 0.22], 0.03, 0.035), st([0.11, 0.33, 0.02], 0.035, 0.04)]},
  {"id": "tail", "stations": [st([0, 0.44, 0.66], 0.04, 0.04), st([0, 0.6, 0.6], 0.03, 0.03), st([0, 0.75, 0.5], 0.015, 0.015)]}],
}
BODY_PARTS = ["BODY_trunk", "BODY_neck", "BODY_head", "BODY_foreleg_l", "BODY_foreleg_r", "BODY_hindleg_l", "BODY_hindleg_r", "BODY_tail"]
def bone(n, h, t, p=None, **k): return dict({"name": n, "head": h, "tail": t, "parent": p}, **k)
BONES = [bone("DEF-root", [0, 0.3, 0.62], [0, 0.4, 0.62]),
 bone("DEF-spine_01", [0, 0.3, 0.62], [0, 0.0, 0.62], "DEF-root"), bone("DEF-spine_02", [0, 0.0, 0.62], [0, -0.35, 0.64], "DEF-spine_01"),
 bone("DEF-neck", [0, -0.35, 0.66], [0, -0.6, 0.86], "DEF-spine_02"), bone("DEF-head", [0, -0.6, 0.86], [0, -0.85, 0.83], "DEF-neck"),
 bone("DEF-tail_01", [0, 0.44, 0.66], [0, 0.55, 0.62], "DEF-root"), bone("DEF-tail_02", [0, 0.55, 0.62], [0, 0.65, 0.57], "DEF-tail_01"), bone("DEF-tail_03", [0, 0.65, 0.57], [0, 0.75, 0.5], "DEF-tail_02")]
for s, x in ((".L", 0.11), (".R", -0.11)):
    BONES += [bone("DEF-upperarm" + s, [x, -0.3, 0.6], [x, -0.25, 0.4], "DEF-spine_02", joint="ball"),
              bone("DEF-forearm" + s, [x, -0.25, 0.4], [x, -0.3, 0.2], "DEF-upperarm" + s, joint="hinge", bend_vec=[0, -1, 0], limits={"flex": [-10, 140]}),
              bone("DEF-metacarpus" + s, [x, -0.3, 0.2], [x, -0.3, 0.02], "DEF-forearm" + s, joint="hinge", bend_vec=[0, 1, 0]),
              bone("DEF-thigh" + s, [x, 0.32, 0.6], [x, 0.26, 0.4], "DEF-root", joint="ball"),
              bone("DEF-shin" + s, [x, 0.26, 0.4], [x, 0.36, 0.22], "DEF-thigh" + s, joint="hinge", bend_vec=[0, 1, 0]),
              bone("DEF-metatarsus" + s, [x, 0.36, 0.22], [x, 0.33, 0.02], "DEF-shin" + s, joint="hinge", bend_vec=[0, -1, 0])]

def finish(path):
    n_ok = sum(1 for r in RES if r["ok"]); n_err = sum(1 for r in RES if not r["ran"]); n_not = sum(1 for r in RES if r["ran"] and not r["ok"])
    out = {"blender": bpy.app.version_string, "steps": len(RES), "pass": n_ok, "error": n_err, "not_ok": n_not, "results": RES}
    json.dump(out, open(path, "w", encoding="utf-8"), ensure_ascii=False, indent=1, default=str)
    print("SUMMARY steps=%d pass=%d error=%d not_ok=%d" % (len(RES), n_ok, n_err, n_not))
