#!/usr/bin/env python3
"""post_export.py —— 导出之后的派生处理：Impostor 图集拼合与帧表、Impostor 面片数据、网格与纹理压缩的探测与执行记录、
目标引擎导入设置清单（references/deliverables.md §3、§5）。纯 Python + numpy，不依赖 Blender，可单独运行自检。

  stitch_atlas       把 bl_lod.render_impostor_atlas 的分视角渲染按方位 × 仰角网格拼成一张图集，并输出每帧的 UV 矩形与视角
  impostor_quad      面向相机的 Impostor 面片（顶点、UV、尺寸），供目标引擎的 Impostor 着色方案使用
  plan_compression / run_compression   探测系统中可用的 glTF 压缩工具（gltfpack、gltf-transform、toktx），按目标引擎导入器是否支持
                     生成命令并执行；工具不存在或引擎不支持时不执行并如实记录，始终保留未压缩版本。压缩不改变贴图边长、面数与骨数。
  engine_import_checklist   Unity、Unreal、Godot 导入时须核对的设置清单（以目标引擎当前文档为准）
命令行：
  python post_export.py atlas --images images.json --out atlas.png [--frames frames.json]
  python post_export.py compress --glb in.glb --out-dir DIR --engine-supports draco,meshopt,ktx2 [--dry-run]
  python post_export.py selfcheck
退出码：0 成功，1 自检失败或压缩命令失败，2 输入错误。
"""
import argparse
import json
import os
import shutil
import subprocess
import sys

import numpy as np

from abs_common import read_png, write_png

TOOLS = {"gltfpack": "gltfpack", "gltf-transform": "gltf-transform", "toktx": "toktx"}


def stitch_atlas(tiles, columns=None):
    """tiles：[{"image": (H, W, C) 数组, "az": 方位, "el": 仰角}]，尺寸与通道须一致。按仰角分行、方位升序分列拼合。
    返回 (图集数组, 帧表 [{"az","el","uv_rect":[u0,v0,u1,v1]}])，UV 原点在左下。"""
    if not tiles:
        raise ValueError("INPUT_ERROR: 没有图块")
    shp = tiles[0]["image"].shape
    if any(t["image"].shape != shp or t["image"].dtype != tiles[0]["image"].dtype for t in tiles):
        raise ValueError("INPUT_ERROR: 图块尺寸、通道或位深不一致")
    els = sorted({float(t["el"]) for t in tiles})
    rows = [sorted((t for t in tiles if float(t["el"]) == e), key=lambda t: float(t["az"])) for e in els]
    columns = columns or max(len(r) for r in rows)
    if any(len(r) > columns for r in rows):
        raise ValueError("INPUT_ERROR: columns 小于某一仰角的图块数")
    h, w = shp[0], shp[1]
    atlas = np.zeros((h * len(rows), w * columns) + shp[2:], dtype=tiles[0]["image"].dtype)
    frames = []
    H, W = atlas.shape[0], atlas.shape[1]
    for ri, r in enumerate(rows):
        for ci, t in enumerate(r):
            atlas[ri * h:(ri + 1) * h, ci * w:(ci + 1) * w] = t["image"]
            frames.append({"az": float(t["az"]), "el": float(t["el"]), "row": ri, "col": ci,
                           "uv_rect": [ci * w / W, 1.0 - (ri + 1) * h / H, (ci + 1) * w / W, 1.0 - ri * h / H]})
    return atlas, frames


def impostor_quad(size, pivot=(0.0, 0.0, 0.0), up=(0.0, 0.0, 1.0)):
    """正方形面片（边长 size，取渲染时的正交视野），中心在 pivot。朝向由引擎着色器按相机方向旋转；这里给出朝 −Y 的初始朝向。"""
    if size <= 0:
        raise ValueError("INPUT_ERROR: size 须为正")
    u = np.asarray(up, dtype=np.float64); u /= np.linalg.norm(u)
    r = np.cross(u, [0.0, -1.0, 0.0]); r /= np.linalg.norm(r)
    c = np.asarray(pivot, dtype=np.float64); h = size / 2.0
    V = [c - h * r - h * u, c + h * r - h * u, c + h * r + h * u, c - h * r + h * u]
    return {"vertices": [v.tolist() for v in V], "faces": [[0, 1, 2, 3]], "uv": [[0, 0], [1, 0], [1, 1], [0, 1]], "size": float(size)}


def plan_compression(glb_path, out_dir, engine_supports, which=shutil.which):
    """engine_supports：目标引擎导入器已确认支持的项的集合（"draco"、"meshopt"、"ktx2"），未确认的不要写入。
    返回 {"uncompressed": 原文件, "steps": [{"kind","tool","cmd","output"} 或 {"kind","skipped": 原因}]}。"""
    if not os.path.basename(glb_path).lower().endswith(".glb"):
        raise ValueError("INPUT_ERROR: 输入须为 .glb")
    bad = set(engine_supports) - {"draco", "meshopt", "ktx2"}
    if bad:
        raise ValueError("INPUT_ERROR: 未知压缩项 %s" % sorted(bad))
    stem = os.path.splitext(os.path.basename(glb_path))[0]
    steps = []
    have = {k: which(v) for k, v in TOOLS.items()}
    if "meshopt" in engine_supports:
        if have["gltfpack"]:
            out = os.path.join(out_dir, stem + "_meshopt.glb")
            steps.append({"kind": "meshopt", "tool": "gltfpack", "cmd": [have["gltfpack"], "-i", glb_path, "-o", out, "-cc", "-kn", "-km", "-ke"], "output": out})
        elif have["gltf-transform"]:
            out = os.path.join(out_dir, stem + "_meshopt.glb")
            steps.append({"kind": "meshopt", "tool": "gltf-transform", "cmd": [have["gltf-transform"], "meshopt", glb_path, out], "output": out})
        else:
            steps.append({"kind": "meshopt", "skipped": "系统中没有 gltfpack 或 gltf-transform：未执行，交付未压缩版本"})
    else:
        steps.append({"kind": "meshopt", "skipped": "目标引擎导入器未确认支持"})
    if "draco" in engine_supports:
        if have["gltf-transform"]:
            out = os.path.join(out_dir, stem + "_draco.glb")
            steps.append({"kind": "draco", "tool": "gltf-transform", "cmd": [have["gltf-transform"], "draco", glb_path, out], "output": out})
        else:
            steps.append({"kind": "draco", "skipped": "系统中没有 gltf-transform：改用导出器的 Draco 选项（bl_export.export_level 的 draco 参数）或交付未压缩版本"})
    else:
        steps.append({"kind": "draco", "skipped": "目标引擎导入器未确认支持"})
    if "ktx2" in engine_supports:
        if have["gltf-transform"] and have["toktx"]:
            out = os.path.join(out_dir, stem + "_ktx2.glb")
            steps.append({"kind": "ktx2", "tool": "gltf-transform", "cmd": [have["gltf-transform"], "uastc", glb_path, out], "output": out,
                          "note": "法线与数据贴图用 UASTC；颜色贴图是否改用 ETC1S 按目标平台决定，压缩前后在掠射光下各渲染一次比对"})
        else:
            steps.append({"kind": "ktx2", "skipped": "系统中没有 gltf-transform 与 toktx：未执行，交付未压缩纹理"})
    else:
        steps.append({"kind": "ktx2", "skipped": "目标引擎导入器未确认支持"})
    return {"uncompressed": glb_path, "steps": steps,
            "note": "命令行参数以所装工具当前版本的帮助为准（先运行该工具的 --help 核对）；压缩后重跑往返测试与预览器一致性指标"}


def run_compression(plan, dry_run=False, runner=subprocess.run):
    """逐步执行计划中的命令。返回带执行结果的记录；任何一步失败都保留并报告，不影响未压缩版本。"""
    recs, ok = [], True
    for s in plan["steps"]:
        r = dict(s)
        if "cmd" in s and not dry_run:
            os.makedirs(os.path.dirname(s["output"]) or ".", exist_ok=True)
            try:
                p = runner(s["cmd"], capture_output=True, text=True, timeout=1800)
                r.update(returncode=p.returncode, stderr=(p.stderr or "")[-1000:], produced=os.path.exists(s["output"]))
                if p.returncode != 0 or not r["produced"]:
                    ok = False
            except (OSError, subprocess.TimeoutExpired) as e:
                r.update(returncode=None, error=str(e), produced=False)
                ok = False
        elif "cmd" in s:
            r["dry_run"] = True
        recs.append(r)
    return {"uncompressed": plan["uncompressed"], "steps": recs, "ok": ok}


def engine_import_checklist():
    """导入目标引擎时逐项核对的清单。条目是须核对的事项，不是设置值；设置值以目标引擎当前版本的文档为准，并把实际取值写入验收报告。"""
    common = ["单位与缩放：1 单位 = 1 米，导入后体长与规格一致", "轴向：朝向与上方向正确，根骨朝向未被导入器额外旋转",
              "法线与切线：使用文件自带的法线与切线，不让导入器重新计算", "法线贴图：标为法线贴图且绿色通道方向与 glTF 约定一致",
              "颜色空间：BaseColor 与 Emissive 为 sRGB，其余贴图为线性", "ORM 通道：R 遮蔽、G 粗糙度、B 金属度的通道对应正确",
              "透明：卡片与羽缘为 Alpha 裁切，裁切阈值与排序正确，无白边黑边", "骨架：骨数、层级、命名与导出一致；每顶点影响数未被导入器截断到更低",
              "动画：片段名、帧率、循环与根运动设置与规格一致", "LOD：各级网格与切换阈值按规格设置", "碰撞体：COL_ 节点按引擎约定识别或改名",
              "材质扩展：透射、绒光、清漆、各向异性、虹彩等逐项确认是否被导入；未导入的按 03 §7.13 近似并复检"]
    return {"Unity": common + ["骨架类型用 Generic，不用 Humanoid（07 §9）", "次级运动：按引擎侧弹簧骨方案配置（spring_sim.engine_config 的数据）"],
            "Unreal": common + ["使用自建 Skeleton；需要重定向时配 IK Retargeter（07 §9）", "物理骨或弹簧骨按引擎侧方案配置"],
            "Godot": common + ["骨架与动画库导入后片段名一致", "弹簧骨按引擎侧方案配置"],
            "note": "不具备某引擎时该引擎的核对写“未执行、未验证”"}


# ---------------- 自检 ----------------

def selfcheck():
    res = {}
    tiles = [{"image": np.full((8, 8, 3), 10 * (i + 1) + 100 * e, dtype=np.uint8), "az": 90.0 * i, "el": 30.0 * e} for e in (0, 1) for i in (3, 0, 2, 1)]
    atlas, frames = stitch_atlas(tiles)
    res["atlas_shape"] = bool(atlas.shape == (16, 32, 3))
    f = next(x for x in frames if x["az"] == 180.0 and x["el"] == 30.0)
    x0, y0 = int(f["uv_rect"][0] * 32), int((1 - f["uv_rect"][3]) * 16)
    res["atlas_frame_lookup"] = bool(atlas[y0, x0, 0] == 130 and f["row"] == 1 and f["col"] == 2 and abs(f["uv_rect"][2] - f["uv_rect"][0] - 0.25) < 1e-12)
    q = impostor_quad(2.0, (0, 0, 1))
    V = np.array(q["vertices"])
    res["impostor_quad"] = bool(np.allclose(V.mean(axis=0), [0, 0, 1]) and abs(np.ptp(V[:, 2]) - 2.0) < 1e-12 and np.allclose(V[:, 1], 0))
    none = plan_compression("/x/a_L2.glb", "/x/out", {"draco", "meshopt", "ktx2"}, which=lambda t: None)
    res["no_tools_all_skipped"] = bool(all("skipped" in s for s in none["steps"]) and none["uncompressed"] == "/x/a_L2.glb")
    some = plan_compression("/x/a_L2.glb", "/x/out", {"meshopt"}, which=lambda t: "/bin/" + t if t == "gltfpack" else None)
    res["supported_tool_planned"] = bool(some["steps"][0]["cmd"][0] == "/bin/gltfpack" and some["steps"][0]["output"].endswith("a_L2_meshopt.glb")
                                         and "skipped" in some["steps"][1] and "未确认支持" in some["steps"][1]["skipped"])
    class Fail:
        returncode = 3; stderr = "boom"
    rr = run_compression(some, runner=lambda *a, **k: Fail())
    res["failed_step_reported"] = bool(not rr["ok"] and rr["steps"][0]["returncode"] == 3 and rr["uncompressed"] == "/x/a_L2.glb")
    res["dry_run"] = bool(run_compression(some, dry_run=True)["steps"][0].get("dry_run") is True)
    cl = engine_import_checklist()
    res["checklist"] = bool(len(cl["Unity"]) > 10 and any("Generic" in x for x in cl["Unity"]) and any("Skeleton" in x for x in cl["Unreal"]))
    bad = 0
    for fn, args in ((stitch_atlas, ([],)), (stitch_atlas, ([tiles[0], {"image": np.zeros((4, 4, 3), np.uint8), "az": 0, "el": 0}],)),
                     (plan_compression, ("/x/a.gltf", "/o", set())), (plan_compression, ("/x/a.glb", "/o", {"zip"})), (impostor_quad, (0,))):
        try:
            fn(*args)
        except ValueError:
            bad += 1
    res["bad_inputs_rejected"] = bad == 5
    return res


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd")
    a = sub.add_parser("atlas"); a.add_argument("--images", required=True); a.add_argument("--out", required=True); a.add_argument("--frames")
    a = sub.add_parser("compress"); a.add_argument("--glb", required=True); a.add_argument("--out-dir", required=True)
    a.add_argument("--engine-supports", default=""); a.add_argument("--dry-run", action="store_true")
    sub.add_parser("selfcheck")
    args = ap.parse_args(argv)
    try:
        if args.cmd == "selfcheck":
            r = selfcheck()
            print(json.dumps(r, ensure_ascii=False, indent=1))
            return 0 if all(r.values()) else 1
        if args.cmd == "atlas":
            with open(args.images, encoding="utf-8") as f:
                recs = json.load(f)
            recs = recs.get("images", recs) if isinstance(recs, dict) else recs
            tiles = [{"image": read_png(r["file"]), "az": r["az"], "el": r["el"]} for r in recs]
            atlas, frames = stitch_atlas(tiles)
            write_png(args.out, atlas)
            if args.frames:
                json.dump(frames, open(args.frames, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
            print(json.dumps({"atlas": args.out, "frames": len(frames), "size": list(atlas.shape[:2])}, ensure_ascii=False))
            return 0
        if args.cmd == "compress":
            if not os.path.exists(args.glb):
                raise ValueError("文件不存在: %s" % args.glb)
            sup = {x for x in args.engine_supports.split(",") if x}
            rec = run_compression(plan_compression(args.glb, args.out_dir, sup), args.dry_run)
            print(json.dumps(rec, ensure_ascii=False, indent=1))
            return 0 if rec["ok"] else 1
    except (ValueError, OSError, KeyError) as e:
        print("INPUT_ERROR: %s" % str(e).replace("INPUT_ERROR: ", ""))
        return 2
    ap.print_help()
    return 2


if __name__ == "__main__":
    sys.exit(main())
