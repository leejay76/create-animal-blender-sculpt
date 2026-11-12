#!/usr/bin/env python3
"""bl_groom.py —— 离线版毛发曲线的生成与梳理、毛发卡片贴图的写出（依赖 bpy；曲线与贴图合成在 hair_synth.py，已在无 Blender 环境自检）。

  build_strands        在体区内按方向场取根点（bl_coverings 的方向场与点阵），用 hair_synth.groom_strands 生成导向曲线，
                       建为曲线对象：所用版本提供毛发曲线数据块（hair_curves）时用它，否则用多段线曲线对象（各版本都有）。
                       曲线对象保留在 .blend 的离线版本里，不进入实时交付级；实时版用 bl_coverings.build_hair_cards。
  write_card_textures  按毛束统计值合成卡片贴图（颜色带透明、根梢渐变、毛束 ID）并登记生成链（script）。
规格文件 coverings.layers 中 kind 为 "strands" 的层：{"id","host","region_group","spacing","length","segments","lift_deg","droop",
  "gravity_weight","clump_size","clump_strength","curl_amp","curl_turns","noise","length_jitter","seed"}；
卡片贴图参数：{"id","width","height","strand_count","root_width_px","tip_width_px","band_hex","band_stops","seed"}。
适用版本：Blender 3.0 及以上。运行验证范围见 references/blender-implementation.md §9。毛发曲线数据块的接口按版本检测，建成后回读点数核对。
"""
import os

import numpy as np

import bl_coverings as bc
import bl_util as bu
import hair_synth as hs
from abs_common import require_safe_name, write_png

bpy = bu.bpy


def _hair_curves_object(name, strands, collection):
    """用毛发曲线数据块建对象；接口不可用或回读点数不符时返回 None，由调用方改用多段线曲线。"""
    if not hasattr(bpy.data, "hair_curves"):
        return None
    n, k = strands.shape[0], strands.shape[1]
    try:
        data = bpy.data.hair_curves.new(name)
        data.add_curves([k] * n)
        data.points.foreach_set("position", strands.reshape(-1).astype(np.float32))
        if len(data.points) != n * k:
            bpy.data.hair_curves.remove(data)
            return None
        o = bpy.data.objects.new(name, data)
        bu.collection(collection).objects.link(o)
        return o
    except Exception:
        return None


def _poly_curve_object(name, strands, collection):
    cu = bpy.data.curves.new(name, "CURVE")
    cu.dimensions = "3D"
    for s in strands:
        sp = cu.splines.new("POLY")
        sp.points.add(len(s) - 1)
        flat = np.hstack([s, np.ones((len(s), 1))]).reshape(-1)
        sp.points.foreach_set("co", flat)
    o = bpy.data.objects.new(name, cu)
    bu.collection(collection).objects.link(o)
    return o


def build_strands(layer, collection="GROOM"):
    """返回记录：根数、长度均值、最小离面高度（不得为负）、所用数据类型。宿主须已有方向场（bl_coverings.build_direction_field）。"""
    bu.need_bpy()
    host = bu.obj(layer["host"])
    P, N, D, S, dropped = bc._region_samples(host, layer)
    strands = hs.groom_strands(P, N, D, float(layer["length"]) * S, int(layer.get("segments", 8)), float(layer.get("lift_deg", 25.0)),
                               float(layer.get("droop", 0.04)), layer.get("gravity", (0.0, 0.0, -1.0)), float(layer.get("gravity_weight", 0.0)),
                               int(layer.get("clump_size", 0)), float(layer.get("clump_strength", 0.0)), float(layer.get("curl_amp", 0.0)),
                               float(layer.get("curl_turns", 0.0)), float(layer.get("noise", 0.0)), float(layer.get("length_jitter", 0.0)), int(layer.get("seed", 0)))
    name = "COVER_%s_strands" % layer["id"]
    old = bpy.data.objects.get(name)
    if old is not None:
        bpy.data.objects.remove(old, do_unlink=True)
    o = _hair_curves_object(name, strands, collection)
    kind = "hair_curves"
    if o is None:
        o = _poly_curve_object(name, strands, collection)
        kind = "poly_curve"
    st = hs.strand_stats(strands, N)
    return {"op": "build", "step": "strands", "object": o.name, "data_type": kind, "strands": int(len(strands)), "dropped_no_direction": dropped,
            "stats": st, "ok": st["min_height"] >= -1e-9,
            "note": "曲线对象属离线版本，不随 glTF 导出；毛流、长度、成簇在 RP08 的方向场可视化与渲染上验收"}


def write_card_textures(card, out_dir, asset, level):
    """写出卡片贴图：颜色加透明度（RGBA，sRGB）、根梢渐变与毛束 ID（数据贴图）。返回文件、覆盖率统计与生成链登记。"""
    require_safe_name(asset)
    require_safe_name(card["id"])
    t = hs.hair_card_texture(int(card["width"]), int(card["height"]), int(card["strand_count"]), float(card["root_width_px"]), float(card["tip_width_px"]),
                             card["band_hex"], card.get("band_stops"), float(card.get("wave", 0.04)), int(card.get("seed", 0)), float(card.get("tip_fade", 0.25)))
    os.makedirs(out_dir, exist_ok=True)
    stem = "%s_%s" % (asset, card["id"])
    files = {"basecolor_alpha": os.path.join(out_dir, "%s_basecolor_%s.png" % (stem, level.lower())),
             "root_tip": os.path.join(out_dir, "%s_roottip_%s.png" % (stem, level.lower())),
             "strand_id": os.path.join(out_dir, "%s_id_%s.png" % (stem, level.lower()))}
    write_png(files["basecolor_alpha"], np.dstack([t["color"], t["alpha"]]))
    write_png(files["root_tip"], t["root_tip"])
    write_png(files["strand_id"], t["strand_id"])
    return {"op": "bake", "step": "card_textures", "files": files, "stats": t["stats"],
            "lineage": {os.path.basename(v): {"chain": "script", "inputs": []} for v in files.values()},
            "data_images": [os.path.basename(files["root_tip"]), os.path.basename(files["strand_id"])]}
