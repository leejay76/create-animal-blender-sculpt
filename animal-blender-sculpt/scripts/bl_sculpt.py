#!/usr/bin/env python3
"""bl_sculpt.py —— 程序化雕刻：按规格文件登记的操作序列对网格施加位移，逐条记录并核验作用范围外不变（依赖 bpy）。

后台模式下不能驱动交互式雕刻笔刷，本脚本以可重放的参数化位移实现一级形、二级形与三级形（references/sculpt-methods-by-taxon-and-part.md §1）：
  landmark  以标志点为中心沿法线或指定方向外推、内收（肌腹、骨点、脂肪垫）
  polyline  沿折线的沟或嵴（肌间沟、皮褶、腱、浅表血管）
  noise     程序化纹理驱动的细碎起伏（毛孔、皱纹、细鳞）；尺度取自参考图实测，不由参考图像素生成
  smooth    限定范围内的 Taubin 平滑
操作参数写在规格文件 sculpt_ops：[{"target": 对象名, "type": …, "mask_group": 顶点组或 null, …}]，长度量以世界单位给出。
每条操作的返回记录含受影响顶点数、最大位移、范围外是否逐位不变（09 §8.2）；save_baseline 保存冻结基线供 bl_checks.check_frozen_unchanged 使用。
禁止：以参考图为位移源、笔刷纹理或模板（SKILL.md 硬性规则 2）。本脚本不接受任何图像文件输入。
适用版本：Blender 3.0 及以上。运行验证范围见 references/blender-implementation.md §9；位移计算在 gen_math.py（已在无 Blender 环境自检）。
"""
import json
import sys

import numpy as np

import bl_util as bu
import gen_math as gm
import metrics_mesh as mm

bpy = bu.bpy
NOISE_TYPES = ("CLOUDS", "VORONOI", "MUSGRAVE", "STUCCI", "WOOD", "MARBLE", "DISTORTED_NOISE")


def _to_local(o, pts):
    Mi = np.array(o.matrix_world.inverted())
    P = np.asarray(pts, dtype=np.float64).reshape(-1, 3)
    return P @ Mi[:3, :3].T + Mi[:3, 3]


def _scale(o):
    s = [abs(x) for x in o.scale]
    if max(s) - min(s) > 1e-6:
        raise ValueError("INPUT_ERROR: 对象 %r 有非均匀缩放，先应用变换再雕刻" % o.name)
    return s[0]


def _finish(o, V, out, w, op):
    bu.set_vertices(o, out)
    sel = w > 0
    return {"op": "sculpt", "type": op["type"], "object": o.name, "id": op.get("id"), "affected_vertices": int(sel.sum()),
            "max_move": float(np.linalg.norm(out - V, axis=1).max()) if len(V) else 0.0,
            "outside_unchanged": bool(np.array_equal(out[~sel], V[~sel]))}


def op_landmark(o, op):
    """{"type":"landmark","center":[x,y,z],"radius":r,"amount":a,"falloff":"smooth|sphere|linear","direction":[…]或缺省沿法线}"""
    V, F, N = bu.base_arrays(o)
    k = _scale(o)
    c = _to_local(o, op["center"])[0]
    d = None
    if op.get("direction") is not None:
        d = np.array(o.matrix_world.inverted().to_3x3()) @ np.asarray(op["direction"], dtype=float)
    out, w = gm.landmark_displacement(V, N, c, op["radius"] / k, op["amount"] / k, op.get("falloff", "smooth"), d,
                                      bu.group_weights(o, op.get("mask_group")))
    return _finish(o, V, out, w, op)


def op_polyline(o, op):
    """{"type":"polyline","points":[[x,y,z]…],"width":半宽,"amount":正为嵴负为沟,"falloff":…}"""
    V, F, N = bu.base_arrays(o)
    k = _scale(o)
    out, w = gm.polyline_displacement(V, N, _to_local(o, op["points"]), op["width"] / k, op["amount"] / k, op.get("falloff", "smooth"),
                                      bu.group_weights(o, op.get("mask_group")))
    return _finish(o, V, out, w, op)


def op_smooth(o, op):
    """{"type":"smooth","iterations":n,"mask_group":顶点组}：只在顶点组范围内平滑，范围外不变。"""
    V, F, N = bu.base_arrays(o)
    w = bu.group_weights(o, op.get("mask_group"))
    S = mm.taubin_smooth(V, F, int(op["iterations"]))
    out = V.copy()
    sel = w > 0
    out[sel] = V[sel] + w[sel][:, None] * (S[sel] - V[sel])
    return _finish(o, V, out, w, op)


def op_noise(o, op):
    """{"type":"noise","texture":"CLOUDS|VORONOI|…","feature_size":特征尺度,"strength":位移幅度,"mask_group":顶点组,"apply":true}
    用 Displace 修改器与程序化纹理实现；mask_group 必填（细碎起伏必须限定体区）。apply 为假时保留为修改器（用于烘焙到法线）。"""
    tex_type = op.get("texture", "CLOUDS")
    types = [i.identifier for i in bpy.types.Texture.bl_rna.properties["type"].enum_items]
    if tex_type not in types or tex_type not in NOISE_TYPES:
        raise ValueError("INPUT_ERROR: 本版本不支持程序化纹理类型 %r；可用：%s" % (tex_type, "、".join(t for t in types if t in NOISE_TYPES)))
    if not op.get("mask_group"):
        raise ValueError("INPUT_ERROR: noise 操作须给出 mask_group")
    if o.vertex_groups.get(op["mask_group"]) is None:
        raise ValueError("REGION_NOT_FOUND: 对象 %r 没有顶点组 %r" % (o.name, op["mask_group"]))
    V = bu.get_vertices(o)
    w = bu.group_weights(o, op["mask_group"])
    tex = bpy.data.textures.new("HELPER_sculpt_%s" % (op.get("id") or tex_type.lower()), tex_type)
    if hasattr(tex, "noise_scale"):
        tex.noise_scale = float(op["feature_size"])
    mod = o.modifiers.new("sculpt_noise_%s" % (op.get("id") or "x"), "DISPLACE")
    mod.texture = tex
    mod.texture_coords = "GLOBAL"
    mod.strength = float(op["strength"])
    mod.mid_level = 0.5
    mod.vertex_group = op["mask_group"]
    if not op.get("apply", True):
        return {"op": "sculpt", "type": "noise", "object": o.name, "id": op.get("id"), "modifier": mod.name, "applied": False}
    bu.apply_modifier(o, mod.name)
    bpy.data.textures.remove(tex)
    return _finish(o, V, bu.get_vertices(o), w, op)


OPS = {"landmark": op_landmark, "polyline": op_polyline, "smooth": op_smooth, "noise": op_noise}


def apply_ops(ops, only_target=None):
    """按顺序执行规格文件的 sculpt_ops。任一操作的范围外发生变化即停止并返回已执行的记录（最后一条带 error）。"""
    bu.need_bpy()
    recs = []
    for op in ops:
        if only_target and op["target"] != only_target:
            continue
        fn = OPS.get(op.get("type"))
        if fn is None:
            raise ValueError("INPUT_ERROR: 未知雕刻操作 %r（可用 %s）" % (op.get("type"), "、".join(sorted(OPS))))
        o = bu.obj(op["target"])
        if o.data.shape_keys is not None:
            raise ValueError("INPUT_ERROR: 对象 %r 带形态键，位移须在基础形上进行并另行处理形态键" % o.name)
        r = fn(o, op)
        recs.append(r)
        if r.get("outside_unchanged") is False:
            r["error"] = "作用范围外的顶点发生变化：回退本步并缩小作用范围（09 §8.2）"
            break
    return recs


def save_baseline(obj_name, path):
    """保存冻结基线（世界坐标顶点），供 bl_checks.check_frozen_unchanged 使用。"""
    bu.need_bpy()
    import bl_measure as bm
    V, _ = bm.mesh_arrays(obj_name)
    np.save(path, V)
    return {"op": "snapshot", "object": obj_name, "file": path, "vertices": int(len(V))}


def main(argv):
    if not bu.HAVE_BPY:
        print("本脚本须在 Blender 内运行")
        return 2
    args = argv[argv.index("--") + 1:] if "--" in argv else []
    if "--spec" not in args:
        print("INPUT_ERROR: 需要 --spec asset_spec.json [--target 对象名]")
        return 2
    with open(args[args.index("--spec") + 1], encoding="utf-8") as f:
        spec = json.load(f)
    target = args[args.index("--target") + 1] if "--target" in args else None
    try:
        recs = apply_ops(spec.get("sculpt_ops", []), target)
    except ValueError as e:
        print(e)
        return 2
    print(json.dumps(recs, ensure_ascii=False))
    return 1 if any("error" in r for r in recs) else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
