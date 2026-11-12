#!/usr/bin/env python3
"""report.py —— 交付清单、交付核对与验收报告（references/deliverables.md §2、§3、§6；09 §9）。纯 Python，不依赖 Blender。

命令：
  python report.py manifest --dir 交付目录 --asset XX --out XX_manifest.json
      列出交付目录全部文件的大小与 sha256；对每个 .glb 直接解析文件，给出三角面数（按节点前缀分为主体、卡片与其他）、
      蒙皮关节数与非 DEF 关节、动画片段名、内嵌贴图的边长、每顶点影响数上限、所用扩展。
  python report.py check --manifest XX_manifest.json --spec XX_spec.json [--contract DIR] [--out records.json]
      交付前核对（deliverables §6 第 1、2 项）：文件齐全且命名合规、glb 魔数、各交付级面数与骨数不超预算、贴图边长等于固定规格、
      每顶点影响数、只含 DEF 骨、各级片段名一致。输出检查器记录列表。退出码：0 全部通过，1 有不通过，2 输入错误。
  python report.py fill --asset XX --template acceptance_report.md --out XX_report.md [--contract DIR] [--ledger FILE] [--state FILE]
        [--records FILE …] [--selfproof FILE …] [--manifest FILE] [--reviews FILE …]
      把能由文件机械填写的段落填入报告：契约摘要、验收表、检查器自证结果、台账摘要、各交付级说明。
      需要判断的段落（终态、视图表、并列指标、证据与推断边界、未达标清单、骨骼与动画结论、预览器一致性、环境）保留模板文字并加“待填”标记。
  python report.py verify --report XX_report.md --template acceptance_report.md
      核对报告：带 ★ 的固定段齐全且顺序不变、三条固定声明逐字保留、没有残留的“待填”与占位符、终态已写明且只取一个。
  python report.py selfcheck
"""
import argparse
import hashlib
import json
import os
import re
import struct
import sys

from abs_common import FAIL, P, PASS, UNDECIDABLE, atomic_write_text, checker_result

sys.dont_write_bytecode = True

LEVELS = ("L0", "L1", "L2", "L3")
PENDING = "【待填】"
TERMINALS = ("PASSED_WITH_DEGRADATION", "PASSED", "FAILED", "UNSUPPORTED", "REJECT_INPUT")
BODY_PREFIXES = ("BODY_", "RIGID_", "EYE_", "TEETH_", "TONGUE_", "MEMB_", "PROP_")


def deliverable_names(asset, with_fbx_levels=("L1",)):
    """各交付级的文件名（deliverables §2）。"""
    out = {}
    for lv in LEVELS:
        stem = "%s_%s%s" % (asset, lv, "_engine" if lv == "L1" else "")
        out[lv] = {"glb": stem + ".glb"}
        if lv in with_fbx_levels:
            out[lv]["fbx"] = stem + ".fbx"
    return out


# ---------------- glb 解析 ----------------

def _image_size(b):
    if b[:8] == b"\x89PNG\r\n\x1a\n":
        return struct.unpack(">II", b[16:24])
    if b[:2] == b"\xff\xd8":
        i = 2
        while i + 9 < len(b):
            if b[i] != 0xFF:
                i += 1; continue
            m = b[i + 1]
            if m in (0xC0, 0xC1, 0xC2):
                h, w = struct.unpack(">HH", b[i + 5:i + 9])
                return (w, h)
            i += 2 + struct.unpack(">H", b[i + 2:i + 4])[0]
    return None


def glb_stats(path):
    """解析 .glb：返回三角面数（总数与按节点名前缀的分组）、网格节点名、蒙皮关节、动画片段名、内嵌贴图尺寸、每顶点影响数上限、扩展。"""
    with open(path, "rb") as f:
        data = f.read()
    if len(data) < 20 or data[:4] != b"glTF":
        raise ValueError("INPUT_ERROR: 不是 glTF 二进制文件: %s" % path)
    clen, ctype = struct.unpack("<I4s", data[12:20])
    if ctype != b"JSON":
        raise ValueError("INPUT_ERROR: 第一个数据块不是 JSON")
    g = json.loads(data[20:20 + clen].decode("utf-8"))
    off = 20 + clen
    binchunk = b""
    if off + 8 <= len(data):
        blen, btype = struct.unpack("<I4s", data[off:off + 8])
        if btype == b"BIN\x00":
            binchunk = data[off + 8:off + 8 + blen]
    acc = g.get("accessors", [])
    nodes = g.get("nodes", [])

    def prim_tris(p):
        mode = p.get("mode", 4)
        n = acc[p["indices"]]["count"] if "indices" in p else acc[p["attributes"]["POSITION"]]["count"]
        return n // 3 if mode == 4 else (max(n - 2, 0) if mode in (5, 6) else 0)

    mesh_tris = [sum(prim_tris(p) for p in m.get("primitives", [])) for m in g.get("meshes", [])]
    by_node, groups = {}, {"body": 0, "cards": 0, "other": 0}
    for n in nodes:
        if "mesh" in n:
            t = mesh_tris[n["mesh"]]
            name = n.get("name", "")
            by_node[name] = by_node.get(name, 0) + t
            groups["cards" if name.startswith("COVER_") else ("body" if name.startswith(BODY_PREFIXES) else "other")] += t
    joints = sorted({nodes[j].get("name", "") for sk in g.get("skins", []) for j in sk.get("joints", [])})
    sizes = []
    for im in g.get("images", []):
        s = None
        if "bufferView" in im and binchunk:
            bv = g["bufferViews"][im["bufferView"]]
            s = _image_size(binchunk[bv.get("byteOffset", 0):bv.get("byteOffset", 0) + bv["byteLength"]])
        sizes.append({"name": im.get("name", ""), "mime": im.get("mimeType"), "size": list(s) if s else None})
    infl = max([sum(1 for k in p.get("attributes", {}) if k.startswith("JOINTS_")) for m in g.get("meshes", []) for p in m.get("primitives", [])] or [0]) * 4
    return {"triangles": int(sum(by_node.values())), "triangles_by_group": groups, "triangles_by_node": by_node, "mesh_nodes": sorted(by_node),
            "joints": len(joints), "non_def_joints": [n for n in joints if not n.startswith("DEF")], "animations": [a.get("name", "") for a in g.get("animations", [])],
            "images": sizes, "max_influences_upper_bound": infl, "extensions_used": g.get("extensionsUsed", []), "generator": g.get("asset", {}).get("generator")}


def _sha(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for b in iter(lambda: f.read(1 << 20), b""):
            h.update(b)
    return h.hexdigest()


def manifest(directory, asset):
    files = []
    for d, ds, fs in os.walk(directory):
        ds.sort()
        for f in sorted(fs):
            p = os.path.join(d, f)
            rel = os.path.relpath(p, directory).replace(os.sep, "/")
            e = {"path": rel, "bytes": os.path.getsize(p), "sha256": _sha(p)}
            if f.lower().endswith(".glb"):
                try:
                    e["glb"] = glb_stats(p)
                except ValueError as ex:
                    e["glb_error"] = str(ex)
            files.append(e)
    return {"asset": asset, "file_count": len(files), "files": files}


# ---------------- 交付核对 ----------------

def check_delivery(man, spec, thresholds=None):
    """交付前核对。spec：资产规格文件内容（读取 target.levels、target.budget_overrides、target.fbx_levels、rig.needed、animations）。
    返回检查器记录列表。预算与贴图规格取配置 delivery 段，规格文件 target.budget_overrides 覆盖预算。"""
    asset = man["asset"]
    by = {f["path"]: f for f in man["files"]}
    tgt = spec.get("target") or {}
    levels = tgt.get("levels") or list(LEVELS)
    ov = tgt.get("budget_overrides") or {}
    names = deliverable_names(asset, tuple(tgt.get("fbx_levels") or ("L1",)))
    recs = []
    need = [names[lv][k] for lv in levels for k in names[lv]] + ["%s.blend" % asset, "%s_preview.html" % asset, "%s_report.md" % asset, "%s_spec.json" % asset]
    missing = [n for n in need if n not in by]
    if not any(p.startswith("%s_contract/" % asset) for p in by):
        missing.append("%s_contract/" % asset)
    bad_names = [p for p in by if not re.match(r"^[a-z0-9_]+(_L[0-3](_engine)?(_uncompressed)?)?[A-Za-z0-9_./-]*$", p)]
    recs.append(checker_result("DELIVERY.files_present", PASS if not missing else FAIL, {"missing": missing, "unexpected_names": bad_names}, "交付文件齐全（deliverables §2）",
                               fail_code=None if not missing else "BELOW_THRESHOLD"))
    bad_glb = [p for p, f in by.items() if p.lower().endswith(".glb") and "glb" not in f]
    recs.append(checker_result("DELIVERY.glb_magic", PASS if not bad_glb else FAIL, {"invalid": bad_glb}, "每个 .glb 以 glTF 魔数开头且可解析",
                               fail_code=None if not bad_glb else "BELOW_THRESHOLD"))
    tex, tb, tc, bb = P("delivery", "texture_px"), P("delivery", "tri_budget_body"), P("delivery", "tri_budget_cards"), P("delivery", "def_bone_budget")
    max_inf = int(P("delivery", "max_influences"))
    per, viol, clips = {}, [], {}
    for lv in levels:
        f = by.get(names[lv]["glb"])
        if f is None or "glb" not in f:
            continue
        s = f["glb"]
        lim_b = (ov.get("tri_budget_body") or {}).get(lv, tb.get(lv)); lim_c = (ov.get("tri_budget_cards") or {}).get(lv, tc.get(lv))
        lim_j = (ov.get("def_bone_budget") or {}).get(lv, bb.get(lv))
        g = s["triangles_by_group"]
        row = {"file": f["path"], "tri_body": g["body"] + g["other"], "tri_cards": g["cards"], "tri_budget_body": lim_b, "tri_budget_cards": lim_c,
               "joints": s["joints"], "bone_budget": lim_j, "texture_sizes": [i["size"] for i in s["images"]], "texture_px": tex[lv], "animations": s["animations"]}
        per[lv] = row; clips[lv] = sorted(s["animations"])
        if lim_b is not None and row["tri_body"] > lim_b:
            viol.append("%s 主体面数 %d > %d" % (lv, row["tri_body"], lim_b))
        if lim_c is not None and row["tri_cards"] > lim_c:
            viol.append("%s 卡片面数 %d > %d" % (lv, row["tri_cards"], lim_c))
        if lim_j is not None and s["joints"] > lim_j:
            viol.append("%s 骨数 %d > %d" % (lv, s["joints"], lim_j))
        for i in s["images"]:
            if i["size"] is None:
                viol.append("%s 贴图 %s 的尺寸无法读取" % (lv, i["name"]))
            elif max(i["size"]) != tex[lv] or min(i["size"]) != tex[lv]:
                viol.append("%s 贴图 %s 边长 %s ≠ 固定规格 %d" % (lv, i["name"], i["size"], tex[lv]))
        if s["max_influences_upper_bound"] > max_inf:
            viol.append("%s 每顶点影响数上限 %d > %d" % (lv, s["max_influences_upper_bound"], max_inf))
        if s["non_def_joints"]:
            viol.append("%s 含非 DEF 骨：%s" % (lv, "、".join(s["non_def_joints"][:8])))
    recs.append(checker_result("DELIVERY.level_specs", PASS if not viol else FAIL, {"levels": per, "violations": viol}, "面数与骨数不超预算；贴图边长等于固定规格；影响数与 DEF 骨合规",
                               fail_code=None if not viol else "BELOW_THRESHOLD"))
    want = sorted(a["clip"] for a in (spec.get("animations") or []) if a.get("clip"))
    if (spec.get("rig") or {}).get("needed") and want:
        diff = {}
        for lv, c in clips.items():
            exp = sorted(a["clip"] for a in spec["animations"] if a.get("clip") and (not a.get("levels") or lv in a["levels"]))
            if c != exp:
                diff[lv] = {"in_file": c, "in_spec": exp}
        recs.append(checker_result("DELIVERY.clip_names", PASS if not diff else FAIL, diff, "各交付级的片段名与规格一致", fail_code=None if not diff else "BELOW_THRESHOLD"))
    return recs


# ---------------- 报告 ----------------

def _sections(text):
    out, cur = [], None
    for line in text.splitlines():
        m = re.match(r"^## (\d+) (.+?)\s*$", line)
        if m:
            cur = {"num": int(m.group(1)), "title": m.group(2), "lines": []}
            out.append(cur)
        elif cur is not None:
            cur["lines"].append(line)
    return out


def _table(rows, cols):
    return ["| " + " | ".join(str(r.get(c, "")).replace("|", "／").replace("\n", " ") for c in cols) + " |" for r in rows]


def fill_report(asset, template_text, contract=None, ledger_status=None, records=(), selfproofs=(), man=None, reviews=()):
    """生成报告文本。records：[(来源文件名, 检查器记录列表)…]；selfproofs：[(来源文件名, 自证结果字典)…]；reviews：[(来源文件名, review_pack judge 的输出)…]。"""
    head, _, rest = template_text.partition("\n## ")
    secs = _sections("## " + rest)
    out = [head.replace("{{ASSET}}", asset).rstrip(), ""]
    for s in secs:
        out.append("## %d %s" % (s["num"], s["title"]))
        body = "\n".join(s["lines"]).strip("\n")
        n = s["num"]
        if n == 1 and contract is not None:
            keep = {k: contract.get(k) for k in ("version", "static_hash", "camera_hash", "config_hash", "input_fingerprint", "tighten_log") if k in contract}
            out += ["", "来源：契约目录的 contract.json。", "", "```json", json.dumps(keep, ensure_ascii=False, indent=1), "```"]
        elif n == 4 and records:
            rows = []
            for src, recs in records:
                for r in recs:
                    if r.get("status") is None:
                        continue
                    rows.append({"审查点": r.get("review_point", ""), "检查器": r.get("checker_id"), "目标": r.get("target"), "实测": json.dumps(r.get("measured"), ensure_ascii=False, default=str)[:160],
                                 "门限来源": "验收契约", "结论": r.get("status"), "证据文件": src})
            lines = body.splitlines()
            hdr = [l for l in lines if l.startswith("|")][:2]
            out += [""] + hdr + _table(rows, ["审查点", "检查器", "目标", "实测", "门限来源", "结论", "证据文件"]) + [""]
            if reviews:
                out += ["各审查点的视觉审查判定（review_pack.py judge 的输出）：", ""]
                out += ["| 审查点 | 轮次 | 判定 | 不通过项 | 不可判断项 | 文件 |", "| --- | --- | --- | --- | --- | --- |"]
                out += _table([{"审查点": j.get("rp"), "轮次": j.get("round"), "判定": j.get("verdict"), "不通过项": "、".join(d["id"] for d in j.get("defects", [])),
                                "不可判断项": "、".join(j.get("undecidable", [])), "文件": src} for src, j in reviews], ["审查点", "轮次", "判定", "不通过项", "不可判断项", "文件"])
                out += ["", "逐项的视觉审查文本见各审查点的作答文件。"]
            else:
                out += [PENDING + " 每个审查点的视觉审查文本与独立语义检查的判定。"]
        elif n == 5 and selfproofs:
            rows = []
            for src, d in selfproofs:
                for cid, v in sorted(d.items()):
                    if isinstance(v, dict) and "ok" in v:
                        rows.append({"检查器": cid, "自证": "通过" if v["ok"] else "未通过（使用时输出“不可判断”）", "文件": src})
            out += ["", "| 检查器 | 自证 | 文件 |", "| --- | --- | --- |"] + _table(rows, ["检查器", "自证", "文件"])
        elif n == 8 and ledger_status is not None:
            out += ["", "来源：scripts/ledger.py status 的输出。", "", "```json", json.dumps(ledger_status, ensure_ascii=False, indent=1, default=str), "```"]
        elif n == 9 and man is not None:
            rows = []
            for f in man["files"]:
                if "glb" in f:
                    g = f["glb"]
                    m = re.search(r"_(L[0-3])", f["path"])
                    rows.append({"交付级": m.group(1) if m else "", "文件": f["path"], "三角面": g["triangles"], "贴图边长": "、".join(sorted({"×".join(map(str, i["size"])) for i in g["images"] if i["size"]})),
                                 "DEF 骨数": g["joints"], "动画片段": "、".join(g["animations"]), "压缩": "、".join(e for e in g["extensions_used"] if "draco" in e.lower() or "meshopt" in e.lower() or "basisu" in e.lower()) or "无",
                                 "glTF 无法直接表达的特性及近似方式": PENDING, "目标环境复检结果": PENDING})
            lines = body.splitlines()
            hdr = [l for l in lines if l.startswith("|")][:2]
            out += ["", "来源：report.py manifest 的输出。", ""] + hdr + _table(rows, ["交付级", "文件", "三角面", "贴图边长", "DEF 骨数", "动画片段", "压缩", "glTF 无法直接表达的特性及近似方式", "目标环境复检结果"])
            out += ["", "FBX 输出规则与实际输出：" + "、".join(f["path"] for f in man["files"] if f["path"].lower().endswith(".fbx"))]
        elif n == 13:
            out += ["", body]
        else:
            out += ["", PENDING, "", body]
        out.append("")
    return "\n".join(out).rstrip() + "\n"


def verify_report(report_text, template_text):
    """核对报告。返回 {"ok", "problems": […]}。"""
    problems = []
    ts, rs = _sections(template_text), _sections(report_text)
    star = [(s["num"], s["title"]) for s in ts if s["title"].endswith("★")]
    got = [(s["num"], s["title"]) for s in rs if s["title"].endswith("★")]
    if got != star:
        problems.append("带 ★ 的固定段缺失或顺序改变：应为 %s" % [n for n, _ in star])
    fixed = next((s for s in ts if "固定声明" in s["title"]), None)
    rfixed = next((s for s in rs if "固定声明" in s["title"]), None)
    if fixed is None or rfixed is None:
        problems.append("缺少固定声明段")
    else:
        for line in [l.strip() for l in fixed["lines"] if l.strip().startswith("- ")]:
            if line not in [l.strip() for l in rfixed["lines"]]:
                problems.append("固定声明被改动或删除：%s…" % line[:24])
    if PENDING in report_text:
        problems.append("残留 %d 处“待填”" % report_text.count(PENDING))
    if "{{" in report_text:
        problems.append("残留占位符")
    s0 = next((s for s in rs if s["num"] == 0), None)
    t = "\n".join(s0["lines"]) if s0 else ""
    m = re.search(r"终态：(.*)", t)
    val = m.group(1).strip() if m else ""
    hit = [x for x in TERMINALS if re.search(r"(?<![A-Z_])%s(?![A-Z_])" % x, val)]
    if len(hit) != 1 or "/" in val.split("（")[0]:
        problems.append("终态未写明或写了多个（只能取 %s 之一）" % "、".join(TERMINALS))
    return {"ok": not problems, "problems": problems}


def _make_glb(path, tris=10, joints=("DEF-a", "DEF-b"), anims=("walk",), png=(8, 8), node="BODY_skin"):
    """自检用：写一个只有 JSON 与一张 PNG 头的最小 glb。"""
    img = b"\x89PNG\r\n\x1a\n" + struct.pack(">I", 13) + b"IHDR" + struct.pack(">II", png[0], png[1]) + b"\x08\x06\x00\x00\x00" + b"\x00" * 4
    img += b"\x00" * ((4 - len(img) % 4) % 4)
    g = {"asset": {"version": "2.0"}, "nodes": [{"name": node, "mesh": 0, "skin": 0}] + [{"name": j} for j in joints],
         "meshes": [{"primitives": [{"attributes": {"POSITION": 0, "JOINTS_0": 0}, "indices": 1}]}], "accessors": [{"count": tris * 3}, {"count": tris * 3}],
         "skins": [{"joints": list(range(1, 1 + len(joints)))}], "animations": [{"name": a} for a in anims],
         "images": [{"name": "tex", "mimeType": "image/png", "bufferView": 0}], "bufferViews": [{"buffer": 0, "byteOffset": 0, "byteLength": len(img)}], "buffers": [{"byteLength": len(img)}]}
    js = json.dumps(g).encode("utf-8"); js += b" " * ((4 - len(js) % 4) % 4)
    body = struct.pack("<I4s", len(js), b"JSON") + js + struct.pack("<I4s", len(img), b"BIN\x00") + img
    with open(path, "wb") as f:
        f.write(b"glTF" + struct.pack("<II", 2, 12 + len(body)) + body)


def selfcheck():
    import tempfile
    res = {}
    here = os.path.dirname(os.path.abspath(__file__))
    with open(os.path.join(here, "..", "templates", "acceptance_report.md"), encoding="utf-8") as f:
        tpl = f.read()
    with tempfile.TemporaryDirectory() as d:
        tex = P("delivery", "texture_px")
        for lv in LEVELS:
            _make_glb(os.path.join(d, deliverable_names("xx")[lv]["glb"]), tris=100, png=(tex[lv], tex[lv]))
        for n in ("xx_L1_engine.fbx", "xx.blend", "xx_preview.html", "xx_report.md", "xx_spec.json"):
            open(os.path.join(d, n), "wb").write(b"x")
        os.makedirs(os.path.join(d, "xx_contract")); open(os.path.join(d, "xx_contract", "contract.json"), "w").write("{}")
        man = manifest(d, "xx")
        g = next(f for f in man["files"] if f["path"] == "xx_L1_engine.glb")["glb"]
        res["glb_stats"] = bool(g["triangles"] == 100 and g["joints"] == 2 and g["animations"] == ["walk"] and g["images"][0]["size"] == [tex["L1"], tex["L1"]]
                                and g["triangles_by_group"]["body"] == 100 and g["max_influences_upper_bound"] == 4)
        spec = {"target": {}, "rig": {"needed": True}, "animations": [{"clip": "walk"}]}
        recs = check_delivery(man, spec)
        res["delivery_good_passes"] = bool(all(r["status"] == PASS for r in recs) and len(recs) == 4)
        os.remove(os.path.join(d, "xx_L3.glb"))
        _make_glb(os.path.join(d, "xx_L2.glb"), tris=10 ** 6, joints=("DEF-a", "CTRL-x"), anims=("run",), png=(64, 64))
        open(os.path.join(d, "xx_L0.glb"), "wb").write(b"not a glb")
        st = {r["checker_id"]: r["status"] for r in check_delivery(manifest(d, "xx"), spec)}
        res["delivery_bad_fails"] = bool(st == {"DELIVERY.files_present": FAIL, "DELIVERY.glb_magic": FAIL, "DELIVERY.level_specs": FAIL, "DELIVERY.clip_names": FAIL})
        rep = fill_report("xx", tpl, contract={"version": 3, "static_hash": "ab"}, ledger_status={"steps": 5},
                          records=[("r.json", [checker_result("V1.silhouette_iou", PASS, 0.93, ">= 0.9")])], selfproofs=[("s.json", {"V1.silhouette_iou": {"ok": True}})], man=man,
                          reviews=[("j.json", {"rp": "RP02", "round": 1, "verdict": PASS, "defects": [], "undecidable": []})])
        v = verify_report(rep, tpl)
        res["fill_keeps_sections_and_statements"] = bool("V1.silhouette_iou" in rep and "xx_L1_engine.glb" in rep and not any("固定" in p for p in v["problems"]))
        res["verify_flags_todo_and_terminal"] = bool(not v["ok"] and any("待填" in p for p in v["problems"]) and any("终态" in p for p in v["problems"]))
        done = rep.replace(PENDING, "已填").replace("- 终态：PASSED / PASSED_WITH_DEGRADATION / FAILED / UNSUPPORTED / REJECT_INPUT（判定表见 08 §6）", "- 终态：PASSED_WITH_DEGRADATION（判定表见 08 §6）")
        res["verify_passes_when_complete"] = bool(verify_report(done, tpl)["ok"])
        cut = done.replace("通过的检查项均来自脚本实测与带证据的视觉审查", "通过的检查项均可信")
        res["verify_flags_changed_statement"] = bool(not verify_report(cut, tpl)["ok"])
        try:
            glb_stats(os.path.join(d, "xx_L0.glb")); res["bad_glb_rejected"] = False
        except ValueError:
            res["bad_glb_rejected"] = True
    return res


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    if argv[:1] == ["selfcheck"]:
        r = selfcheck()
        print(json.dumps(r, ensure_ascii=False, indent=1))
        return 0 if all(r.values()) else 1
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd")
    a = sub.add_parser("manifest"); a.add_argument("--dir", required=True); a.add_argument("--asset", required=True); a.add_argument("--out", required=True)
    a = sub.add_parser("check"); a.add_argument("--manifest", required=True); a.add_argument("--spec", required=True); a.add_argument("--contract"); a.add_argument("--out")
    a = sub.add_parser("fill"); a.add_argument("--asset", required=True); a.add_argument("--template", required=True); a.add_argument("--out", required=True)
    a.add_argument("--contract"); a.add_argument("--ledger"); a.add_argument("--state"); a.add_argument("--records", nargs="*", default=[]); a.add_argument("--selfproof", nargs="*", default=[])
    a.add_argument("--manifest"); a.add_argument("--reviews", nargs="*", default=[])
    a = sub.add_parser("verify"); a.add_argument("--report", required=True); a.add_argument("--template", required=True)
    args = ap.parse_args(argv)
    load = lambda p: json.load(open(p, encoding="utf-8"))
    try:
        if args.cmd == "manifest":
            m = manifest(args.dir, args.asset)
            atomic_write_text(args.out, json.dumps(m, ensure_ascii=False, indent=1))
            print(json.dumps({"files": m["file_count"], "out": args.out}, ensure_ascii=False))
            return 0
        if args.cmd == "check":
            recs = check_delivery(load(args.manifest), load(args.spec))
            text = json.dumps({"records": recs}, ensure_ascii=False, indent=1)
            if args.out:
                atomic_write_text(args.out, text)
            print(text)
            return 0 if all(r["status"] == PASS for r in recs) else 1
        if args.cmd == "fill":
            contract = load(os.path.join(args.contract, "contract.json")) if args.contract else None
            status = None
            if args.ledger:
                import ledger
                status = ledger.status(args.ledger, args.state, args.contract)
            recs = [(os.path.basename(p), (lambda o: o.get("records", []) if isinstance(o, dict) else o)(load(p))) for p in args.records]
            sps = [(os.path.basename(p), (lambda o: o.get("selfproof", o))(load(p))) for p in args.selfproof]
            revs = [(os.path.basename(p), load(p)) for p in args.reviews]
            with open(args.template, encoding="utf-8") as f:
                tpl = f.read()
            text = fill_report(args.asset, tpl, contract, status, recs, sps, load(args.manifest) if args.manifest else None, revs)
            atomic_write_text(args.out, text)
            print(json.dumps({"out": args.out, "pending": text.count(PENDING)}, ensure_ascii=False))
            return 0
        if args.cmd == "verify":
            with open(args.report, encoding="utf-8") as f:
                rep = f.read()
            with open(args.template, encoding="utf-8") as f:
                tpl = f.read()
            v = verify_report(rep, tpl)
            print(json.dumps(v, ensure_ascii=False, indent=1))
            return 0 if v["ok"] else 1
    except (ValueError, OSError, KeyError) as e:
        print("INPUT_ERROR: %s" % e)
        return 2
    ap.print_help()
    return 2


if __name__ == "__main__":
    sys.exit(main())
