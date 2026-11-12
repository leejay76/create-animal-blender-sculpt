#!/usr/bin/env python3
"""bl_blockout.py —— 阶段 S2 基础体块：按规格文件中的中心线与截面参数生成扫掠体白模（依赖 bpy）。

按去除毛羽鳞覆盖后的裸体表面建造（细则 01 §3.3）；截面用超二次曲线，不用正圆（04 §3.4、§3.9）。
规格文件字段 blockout：[{"id": 部件 ID, "stations": [{"center","half_width","half_height","eps","offset"}…], "segments": 24,
  "mirror": false, "up_hint": [0,0,1]}]。stations 的数值来自参考图测量与基准模数（细则 01 §2），不写在本脚本里。
适用版本：Blender 3.0 及以上。运行验证范围见 references/blender-implementation.md §9；几何计算在 gen_math.py（已在无 Blender 环境自检）。
用法（Blender 内）：
  import bl_blockout; recs = bl_blockout.build_from_spec(spec, collection="BLOCKOUT")
  blender --background file.blend --python bl_blockout.py -- --spec asset_spec.json [--save]
"""
import json
import sys

import numpy as np

import bl_util as bu
import gen_math as gm
import metrics_mesh as mm


def build_part(part_id, stations, segments=24, up_hint=(0.0, 0.0, 1.0), collection="BLOCKOUT", prefix="BODY_"):
    """生成一个制作单元的白模。返回操作记录（含水密性与体积）。站位少于 3 个时拒绝：两站位表达不了锥度变化。"""
    bu.need_bpy()
    if len(stations) < 3:
        raise ValueError("INPUT_ERROR: 部件 %r 的站位少于 3 个" % part_id)
    V, Q, T = gm.sweep_mesh(stations, segments, up_hint)
    o = bu.new_mesh_object(prefix + part_id, V, [tuple(q) for q in Q] + [tuple(t) for t in T], collection)
    h = mm.mesh_health(V, gm.triangulate(Q, T))
    return {"op": "build", "part": part_id, "object": o.name, "stations": len(stations), "segments": segments,
            "watertight": h["watertight"], "signed_volume": h["signed_volume"]}


def mirror_stations(stations, axis=0):
    """左右成对部件：把站位沿对称面镜像（缺省 X = 0）。"""
    out = []
    for s in stations:
        m = dict(s)
        c = list(s["center"]); c[axis] = -c[axis]
        m["center"] = c
        if "offset" in s:
            m["offset"] = [-s["offset"][0], s["offset"][1]]
        out.append(m)
    return out


def build_from_spec(spec, collection="BLOCKOUT"):
    """按规格文件生成全部制作单元。左右成对的部件 ID 追加 _l、_r 后缀（+X 为动物自身左侧）。"""
    parts = spec.get("blockout")
    if not parts:
        raise ValueError("INPUT_ERROR: 规格文件缺少 blockout 段")
    recs = []
    for p in parts:
        seg = int(p.get("segments", 24))
        up = p.get("up_hint", (0.0, 0.0, 1.0))
        if p.get("mirror"):
            recs.append(build_part(p["id"] + "_l", p["stations"], seg, up, collection))
            recs.append(build_part(p["id"] + "_r", mirror_stations(p["stations"]), seg, up, collection))
        else:
            recs.append(build_part(p["id"], p["stations"], seg, up, collection))
    return recs


def main(argv):
    if not bu.HAVE_BPY:
        print("本脚本须在 Blender 内运行")
        return 2
    args = argv[argv.index("--") + 1:] if "--" in argv else []
    if "--spec" not in args:
        print("INPUT_ERROR: 需要 --spec asset_spec.json")
        return 2
    with open(args[args.index("--spec") + 1], encoding="utf-8") as f:
        spec = json.load(f)
    try:
        recs = build_from_spec(spec)
    except ValueError as e:
        print(e)
        return 2
    print(json.dumps(recs, ensure_ascii=False))
    if "--save" in args:
        bu.bpy.ops.wm.save_mainfile()
    return 0 if all(r["watertight"] for r in recs) else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv))
