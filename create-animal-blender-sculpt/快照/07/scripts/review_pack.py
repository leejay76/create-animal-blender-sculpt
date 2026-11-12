#!/usr/bin/env python3
"""review_pack.py —— 审查包：对照图版、图像拼版、问卷骨架与审查记录的机器校验（references/review-protocol.md §1–§3）。纯 Python，不依赖 Blender。

问卷的权威位置是 references/review-protocol.md §4：本脚本从该文件解析各审查点的图像集、数据审查、问卷与通过标准，不另存一份问卷文本。
命令：
  python review_pack.py questionnaire --rp RP02 --out answers.json [--views side,front]
      生成作答骨架：每个问卷项一条（结论、证据图 ID 与画面区域、对应度量项 ID、偏差描述待填），每个视角一组“差异”待填。
  python review_pack.py board --ref ref.png --render render.png --out board.png [--ref-mask m.png] [--render-mask m.png]
      对照图版：参考图 | 渲染图 | 剪影叠合（参考轮廓红、渲染轮廓蓝、重合处白）| 灰度差。四栏等高并排，栏间留白。
      渲染图须是用冻结相机渲染的同机位图；不给掩膜时渲染图取透明通道、参考图用 ref_mask.extract_mask。
  python review_pack.py sheet --images a.png b.png … --out sheet.png [--cols 5]
      图像拼版（如 10 个全景机位）。
  python review_pack.py judge --answers answers.json --images images.json --records records.json [--out verdict.json]
      校验一份作答并给出该审查点的判定（review-protocol §2 第 5、6 条与 §3）：
        每项有结论；“通过”与“不通过”必须有证据图且图 ID 在图像清单中；偏差描述不得为空或笼统；
        每个视角列出的差异数不少于 render.review_min_differences_per_view；
        数值记录中有“不通过”时判不通过（数值优先）；有“不可判断”时判重审；“不适用”必须写理由。
      images.json：[{"image_id"…}] 或 {"images": […]}（bl_render_review 的输出）；records.json：检查器记录列表或 {"records": […]}。
      退出码：0 通过，1 不通过，3 须重审（存在不可判断），2 输入错误。
  python review_pack.py selfcheck
"""
import argparse
import json
import os
import re
import sys

import numpy as np

from abs_common import FAIL, P, PASS, UNDECIDABLE, atomic_write_text, read_png, write_png

sys.dont_write_bytecode = True

PROTOCOL = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "references", "review-protocol.md")
NOT_APPLICABLE = "不适用"
VAGUE = ("整体良好", "基本一致", "看起来自然", "看起来不错", "没有明显问题", "无明显问题", "大致相同", "效果良好", "符合预期", "还可以", "差不多")
MIN_FINDING_CHARS = 12


# ---------------- 问卷 ----------------

def parse_protocol(path=None):
    """解析 review-protocol.md §4：返回 {RP 编号: {"title", "image_set", "data_checks", "questions": [文本…], "pass_criteria"}}。"""
    with open(path or PROTOCOL, encoding="utf-8") as f:
        text = f.read()
    out = {}
    for m in re.finditer(r"^### (RP\d{2}) (.+?)\n(.*?)(?=^### |^## |\Z)", text, flags=re.S | re.M):
        rp, title, body = m.group(1), m.group(2).strip(), m.group(3)
        def field(name):
            mm = re.search(r"^- \*\*%s\*\*(?:（[^\n：]*?）)?：(.*?)(?=^- \*\*|\Z)" % name, body, flags=re.S | re.M)
            return mm.group(1).strip() if mm else ""
        q = field("问卷")
        items = [x.strip() for x in re.findall(r"^\s+\d+\.\s+(.*?)(?=^\s+\d+\.\s+|\Z)", q, flags=re.S | re.M)]
        if not items and q:                                           # 写成一行、用分号分隔的问卷
            items = [x.strip().rstrip("。") for x in q.split("；") if x.strip().rstrip("。")]
        out[rp] = {"title": title, "image_set": field("图像集"), "data_checks": field("数据审查"), "questions": items, "pass_criteria": field("通过标准")}
    return out


def questionnaire(rp, views=(), protocol_path=None):
    """作答骨架。views：本审查点渲染的视角名（每个视角须列出不少于规定数量的差异）。"""
    allp = parse_protocol(protocol_path)
    if rp not in allp:
        raise ValueError("REGION_NOT_FOUND: 审查点 %r 不存在（可用：%s）" % (rp, "、".join(sorted(allp))))
    p = allp[rp]
    if not p["questions"]:
        raise ValueError("INPUT_ERROR: 审查点 %s 没有解析出问卷条目" % rp)
    return {"rp": rp, "title": p["title"], "round": 1, "image_set": p["image_set"], "data_checks": p["data_checks"], "pass_criteria": p["pass_criteria"],
            "semantic_check": {"independent": None, "verdict": None, "note": ""},
            "items": [{"id": "%s.Q%d" % (rp, i + 1), "question": q, "verdict": None, "evidence": [], "metric_ids": [], "finding": ""} for i, q in enumerate(p["questions"])],
            "differences": {v: [] for v in views},
            "_fill": {"verdict": "通过 | 不通过 | 不可判断 | 不适用（须在 finding 写理由）", "evidence": [{"image_id": "图 ID", "region": "画面区域（如：左后肢飞节外侧）"}],
                      "differences": "每个视角一组：[{\"image_id\", \"region\", \"what\"（与参考或解剖常理的差异，可量）}]"}}


# ---------------- 图版 ----------------

def _rgb8(a):
    a = np.asarray(a)
    if a.dtype == np.uint16:
        a = (a >> 8).astype(np.uint8)
    if a.ndim == 2:
        a = np.dstack([a, a, a])
    return a


def _resize_nearest(img, h):
    H, W = img.shape[:2]
    w = max(1, int(round(W * h / float(H))))
    yi = np.minimum((np.arange(h) * H / float(h)).astype(int), H - 1)
    xi = np.minimum((np.arange(w) * W / float(w)).astype(int), W - 1)
    return img[yi][:, xi]


def _outline(mask):
    m = np.asarray(mask, dtype=bool)
    inner = m.copy()
    inner[1:] &= m[:-1]; inner[:-1] &= m[1:]; inner[:, 1:] &= m[:, :-1]; inner[:, :-1] &= m[:, 1:]
    edge = m & ~inner
    thick = edge.copy()
    thick[1:] |= edge[:-1]; thick[:-1] |= edge[1:]; thick[:, 1:] |= edge[:, :-1]; thick[:, :-1] |= edge[:, 1:]
    return thick


def board(ref, render, ref_mask=None, render_mask=None, height=None, gap=8):
    """对照图版数组。ref、render：图像数组（render 可带透明通道）；掩膜为布尔数组。两图须是同一冻结相机下的同机位图（尺寸可不同，按高度对齐）。
    返回 (图版 uint8 RGB, {"panels": [各栏名称与横向像素范围], "iou": 剪影交并比或 None})。"""
    ref = np.asarray(ref); render = np.asarray(render)
    if render_mask is None and render.ndim == 3 and render.shape[2] == 4:
        a = render[..., 3].astype(np.float64) / (65535.0 if render.dtype == np.uint16 else 255.0)
        render_mask = a > 0.5
    if ref_mask is None:
        import ref_mask as rmk
        ref_mask, minfo = rmk.extract_mask(_rgb8(ref[..., :3]).astype(np.float64) / 255.0)
        if not minfo.get("ok", True):
            raise ValueError("INPUT_ERROR: 参考图前景掩膜提取不可靠（%s）：改为显式给出 --ref-mask" % minfo.get("reason", minfo))
    h = int(height or min(ref.shape[0], render.shape[0]))
    R = _resize_nearest(_rgb8(ref[..., :3] if ref.ndim == 3 else ref), h)
    D = _resize_nearest(_rgb8(render[..., :3] if render.ndim == 3 else render), h)
    panels, iou = [("reference", R), ("render", D)], None
    if render_mask is not None and ref_mask is not None:
        mr = _resize_nearest(np.asarray(ref_mask, dtype=np.uint8), h).astype(bool)
        md = _resize_nearest(np.asarray(render_mask, dtype=np.uint8), h).astype(bool)
        w = min(mr.shape[1], md.shape[1])
        mr, md = mr[:, :w], md[:, :w]
        ov = np.full((h, w, 3), 96, dtype=np.uint8)
        ov[mr & md] = (150, 150, 150); ov[mr & ~md] = (120, 60, 60); ov[~mr & md] = (60, 60, 120)
        er, ed = _outline(mr), _outline(md)
        ov[er] = (255, 40, 40); ov[ed] = (60, 110, 255); ov[er & ed] = (255, 255, 255)
        panels.append(("silhouette_overlay", ov))
        union = (mr | md).sum()
        iou = float((mr & md).sum() / union) if union else None
        gr = R[:, :w].astype(np.float64).mean(axis=2); gd = D[:, :w].astype(np.float64).mean(axis=2)
        diff = np.abs(gr - gd) * (mr | md)
        dv = np.clip(diff * 2.0, 0, 255).astype(np.uint8)
        panels.append(("gray_abs_diff_x2", np.dstack([dv, dv, dv])))
    spacer = np.full((h, gap, 3), 255, dtype=np.uint8)
    cols, info, x = [], [], 0
    for i, (name, img) in enumerate(panels):
        if i:
            cols.append(spacer); x += gap
        cols.append(img); info.append({"panel": name, "x0": x, "x1": x + img.shape[1]}); x += img.shape[1]
    return np.hstack(cols), {"panels": info, "iou": iou}


def sheet(images, cols=5, cell_height=None, gap=6):
    """图像拼版：按给定顺序排成 cols 列，各图缩到同一高度。返回 (拼版, [各图的格位…])。"""
    if not images:
        raise ValueError("INPUT_ERROR: 没有图像")
    h = int(cell_height or min(im.shape[0] for im in images))
    cells = [_resize_nearest(_rgb8(np.asarray(im)[..., :3] if np.asarray(im).ndim == 3 else im), h) for im in images]
    w = max(c.shape[1] for c in cells)
    rows = (len(cells) + cols - 1) // cols
    out = np.full((rows * h + (rows - 1) * gap, cols * w + (cols - 1) * gap, 3), 255, dtype=np.uint8)
    pos = []
    for i, c in enumerate(cells):
        r, k = divmod(i, cols)
        y, x = r * (h + gap), k * (w + gap)
        out[y:y + h, x:x + c.shape[1]] = c
        pos.append({"index": i, "row": r, "col": k})
    return out, pos


# ---------------- 判定 ----------------

def judge(answers, image_ids, records, min_diff=None):
    """校验作答并判定。answers：questionnaire 的骨架填好后的内容；image_ids：本审查点渲染图的 ID 集合；records：数据审查的检查器记录列表。
    返回 {"verdict": 通过 | 不通过 | 不可判断, "problems": [作答不合规之处], "defects": [不通过项], "undecidable": […], "numeric_fail": […]}。
    作答不合规（缺结论、无证据、笼统表述、差异数不足）一律判“不可判断”并须重新作答，不得放行。"""
    min_diff = int(P("render", "review_min_differences_per_view")) if min_diff is None else int(min_diff)
    ids = set(image_ids)
    problems, defects, undec = [], [], []
    for it in answers.get("items", []):
        v, f = it.get("verdict"), (it.get("finding") or "").strip()
        if v not in (PASS, FAIL, UNDECIDABLE, NOT_APPLICABLE):
            problems.append({"id": it["id"], "problem": "没有结论"}); continue
        if v == NOT_APPLICABLE:
            if len(f) < MIN_FINDING_CHARS:
                problems.append({"id": it["id"], "problem": "“不适用”没有写理由"})
            continue
        if v == UNDECIDABLE:
            undec.append(it["id"]); continue
        ev = it.get("evidence") or []
        if not ev:
            problems.append({"id": it["id"], "problem": "没有证据图"})
        for e in ev:
            if e.get("image_id") not in ids:
                problems.append({"id": it["id"], "problem": "证据图 %r 不在本审查点的图像清单中" % e.get("image_id")})
            if not (e.get("region") or "").strip():
                problems.append({"id": it["id"], "problem": "证据没有写画面区域"})
        if len(f) < MIN_FINDING_CHARS:
            problems.append({"id": it["id"], "problem": "偏差描述为空或过短"})
        hit = [w for w in VAGUE if w in f]
        if hit and len(f) < 40:
            problems.append({"id": it["id"], "problem": "笼统表述：%s" % "、".join(hit)})
        if v == FAIL:
            defects.append({"id": it["id"], "finding": f, "evidence": ev, "metric_ids": it.get("metric_ids", [])})
    for view, ds in (answers.get("differences") or {}).items():
        good = [d for d in ds if d.get("image_id") in ids and (d.get("region") or "").strip() and len((d.get("what") or "").strip()) >= MIN_FINDING_CHARS]
        if len(good) < min_diff:
            problems.append({"id": "differences.%s" % view, "problem": "列出的有效差异 %d 处，少于规定的 %d 处" % (len(good), min_diff)})
    num_fail = [r.get("checker_id") for r in records if r.get("status") == FAIL]
    num_undec = [r.get("checker_id") for r in records if r.get("status") == UNDECIDABLE]
    sem = (answers.get("semantic_check") or {}).get("verdict")
    if num_fail or defects or sem == FAIL:
        verdict = FAIL                                               # 数值优先：数值不通过不得被视觉覆盖；视觉不通过同样判不通过
    elif problems or undec or num_undec or sem not in (PASS,):
        verdict = UNDECIDABLE
    else:
        verdict = PASS
    notes = []
    if sem not in (PASS, FAIL):
        notes.append("独立语义检查尚无结论：按 review-protocol §2 第 4 条执行后填入 semantic_check")
    if (answers.get("semantic_check") or {}).get("independent") is False:
        notes.append("语义检查非独立执行：在报告中写明，并把软保证项重复审查 3 次取多数")
    return {"rp": answers.get("rp"), "round": answers.get("round"), "verdict": verdict, "problems": problems, "defects": defects, "undecidable": undec,
            "numeric_fail": num_fail, "numeric_undecidable": num_undec, "notes": notes}


def _ids(obj):
    if isinstance(obj, dict):
        obj = obj.get("images", [])
    return [x.get("image_id") or os.path.splitext(os.path.basename(x.get("file", "")))[0].split("__")[0] for x in obj]


def _recs(obj):
    return obj.get("records", []) if isinstance(obj, dict) else obj


def selfcheck():
    res = {}
    allp = parse_protocol()
    res["protocol_has_rp01_to_rp14"] = bool(sorted(allp) == ["RP%02d" % i for i in range(1, 15)])
    res["every_rp_has_questions"] = bool(all(len(v["questions"]) >= 3 and v["pass_criteria"] and v["image_set"] for v in allp.values()))
    q = questionnaire("RP02", views=["side", "front"])
    res["questionnaire_skeleton"] = bool(len(q["items"]) == len(allp["RP02"]["questions"]) and q["items"][0]["id"] == "RP02.Q1" and set(q["differences"]) == {"side", "front"})
    try:
        questionnaire("RP99"); res["unknown_rp_rejected"] = False
    except ValueError:
        res["unknown_rp_rejected"] = True
    ids = ["rp02_pano_left_ld_r1", "rp02_pano_front_ld_r1"]
    def fill(v=PASS, finding="左视图背线在肩胛后缘比参考低约 4 像素，其余各段轮廓距离在门限内"):
        a = json.loads(json.dumps(q))
        for it in a["items"]:
            it.update(verdict=v, evidence=[{"image_id": ids[0], "region": "背线肩胛后缘"}], finding=finding)
        for view in a["differences"]:
            a["differences"][view] = [{"image_id": ids[1], "region": "腹线中段", "what": "腹线中段比参考略平，最大偏差约 3 像素（%d）" % k} for k in range(3)]
        a["semantic_check"] = {"independent": True, "verdict": PASS, "note": ""}
        return a
    ok_rec = [{"checker_id": "V1.silhouette_iou", "status": PASS}]
    res["judge_pass"] = bool(judge(fill(), ids, ok_rec, 3)["verdict"] == PASS)
    res["judge_numeric_priority"] = bool(judge(fill(), ids, [{"checker_id": "V1.silhouette_iou", "status": FAIL}], 3)["verdict"] == FAIL)
    a = fill(); a["items"][1]["verdict"] = FAIL
    j = judge(a, ids, ok_rec, 3)
    res["judge_visual_fail"] = bool(j["verdict"] == FAIL and j["defects"][0]["id"] == "RP02.Q2")
    res["judge_vague_rejected"] = bool(judge(fill(finding="整体良好，基本一致，没有明显问题"), ids, ok_rec, 3)["verdict"] == UNDECIDABLE)
    a = fill(); a["items"][0]["evidence"] = []
    res["judge_no_evidence_rejected"] = bool(judge(a, ids, ok_rec, 3)["verdict"] == UNDECIDABLE)
    a = fill(); a["items"][0]["evidence"] = [{"image_id": "not_rendered", "region": "x"}]
    res["judge_unknown_image_rejected"] = bool(judge(a, ids, ok_rec, 3)["verdict"] == UNDECIDABLE)
    a = fill(); a["differences"]["side"] = a["differences"]["side"][:2]
    res["judge_too_few_differences"] = bool(judge(a, ids, ok_rec, 3)["verdict"] == UNDECIDABLE)
    a = fill(); a["semantic_check"]["verdict"] = None
    res["judge_needs_semantic_check"] = bool(judge(a, ids, ok_rec, 3)["verdict"] == UNDECIDABLE)
    a = fill(); a["items"][2].update(verdict=NOT_APPLICABLE, finding="")
    res["judge_na_needs_reason"] = bool(judge(a, ids, ok_rec, 3)["verdict"] == UNDECIDABLE)
    res["judge_undecidable_record"] = bool(judge(fill(), ids, [{"checker_id": "X", "status": UNDECIDABLE}], 3)["verdict"] == UNDECIDABLE)
    # 图版：两个偏移的圆
    yy, xx = np.mgrid[0:120, 0:160]
    m1 = (xx - 70) ** 2 + (yy - 60) ** 2 < 40 ** 2; m2 = (xx - 80) ** 2 + (yy - 60) ** 2 < 40 ** 2
    ref = np.where(m1[..., None], 200, 30).astype(np.uint8).repeat(3, axis=2)
    ren = np.dstack([np.where(m2[..., None], 180, 0).astype(np.uint8).repeat(3, axis=2), (m2 * 255).astype(np.uint8)])
    b, info = board(ref, ren, ref_mask=m1)
    exp = (m1 & m2).sum() / float((m1 | m2).sum())
    res["board"] = bool(b.shape[0] == 120 and len(info["panels"]) == 4 and abs(info["iou"] - exp) < 1e-9 and b.shape[1] == 4 * 160 + 3 * 8)
    s, pos = sheet([ref, ref, ref], cols=2)
    res["sheet"] = bool(s.shape == (2 * 120 + 6, 2 * 160 + 6, 3) and pos[2] == {"index": 2, "row": 1, "col": 0})
    return res


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    if argv[:1] == ["selfcheck"]:
        r = selfcheck()
        print(json.dumps(r, ensure_ascii=False, indent=1))
        return 0 if all(r.values()) else 1
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd")
    a = sub.add_parser("questionnaire"); a.add_argument("--rp", required=True); a.add_argument("--out", required=True); a.add_argument("--views", default="")
    a = sub.add_parser("board"); a.add_argument("--ref", required=True); a.add_argument("--render", required=True); a.add_argument("--out", required=True)
    a.add_argument("--ref-mask"); a.add_argument("--render-mask")
    a = sub.add_parser("sheet"); a.add_argument("--images", nargs="+", required=True); a.add_argument("--out", required=True); a.add_argument("--cols", type=int, default=5)
    a = sub.add_parser("judge"); a.add_argument("--answers", required=True); a.add_argument("--images", required=True); a.add_argument("--records", required=True); a.add_argument("--out")
    args = ap.parse_args(argv)
    try:
        if args.cmd == "questionnaire":
            q = questionnaire(args.rp, [v for v in args.views.split(",") if v])
            atomic_write_text(args.out, json.dumps(q, ensure_ascii=False, indent=1))
            print(json.dumps({"rp": args.rp, "items": len(q["items"]), "out": args.out}, ensure_ascii=False))
            return 0
        if args.cmd == "board":
            rm = read_png(args.ref_mask) if args.ref_mask else None
            dm = read_png(args.render_mask) if args.render_mask else None
            mk = lambda m: None if m is None else ((m[..., 0] if m.ndim == 3 else m) > (m.max() / 2.0))
            b, info = board(read_png(args.ref), read_png(args.render), mk(rm), mk(dm))
            write_png(args.out, b)
            print(json.dumps(dict(info, out=args.out), ensure_ascii=False))
            return 0
        if args.cmd == "sheet":
            s, pos = sheet([read_png(p) for p in args.images], args.cols)
            write_png(args.out, s)
            print(json.dumps({"out": args.out, "cells": pos, "order": [os.path.basename(p) for p in args.images]}, ensure_ascii=False))
            return 0
        if args.cmd == "judge":
            with open(args.answers, encoding="utf-8") as f:
                ans = json.load(f)
            with open(args.images, encoding="utf-8") as f:
                ids = _ids(json.load(f))
            with open(args.records, encoding="utf-8") as f:
                recs = _recs(json.load(f))
            j = judge(ans, ids, recs)
            text = json.dumps(j, ensure_ascii=False, indent=1)
            if args.out:
                atomic_write_text(args.out, text)
            print(text)
            return {PASS: 0, FAIL: 1, UNDECIDABLE: 3}[j["verdict"]]
    except (ValueError, OSError, KeyError) as e:
        print("INPUT_ERROR: %s" % e if not str(e).startswith(("INPUT_ERROR", "REGION_NOT_FOUND")) else str(e))
        return 2
    ap.print_help()
    return 2


if __name__ == "__main__":
    sys.exit(main())
