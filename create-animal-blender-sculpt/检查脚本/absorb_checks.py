#!/usr/bin/env python3
"""absorb_checks.py —— 吸收台账的脚本核对（工作目录工具，不进 skill）。

子命令：
  check_ledger   字段完整性、ID 唯一、条目数等式、源行覆盖、源文档哈希（规范 7.3、10.1）
  check_landing  落地位置逐字核对、孤儿内容块、指纹核对、强度核对、不采纳项未落地、执行证据存在（规范 10.2–10.4）
  check_atomicity 原子性警告统计（规范 5.5）
  summary        汇总统计与人读版台账
参数：--skill DIR --ledgers DIR --src DIR --work DIR --out FILE.json
退出码：0 通过，1 发现问题，2 输入错误。无法解析的内容列入 unprocessed，不静默跳过。
锚点形式（裁决 J04）：锚点外置为“落地文件#行号 + 落地文本”，由本脚本逐字比对，不在 skill 文件内写注释锚点。
"""
import argparse, collections, glob, hashlib, json, os, re, sys

sys.dont_write_bytecode = True
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from build_refs import fingerprints, strength_of  # 与生成台账时相同的指纹与强度函数

REQUIRED_ALL = ["id", "source_doc", "original_text", "type", "verdict", "reason"]
VERDICTS = {"采纳", "修改后采纳", "不采纳", "源已删除", "无实质内容", "新增"}
STATUS = {"未落地", "待执行", "已落地", "已核对", "核对不通过", "无法落地", "已按指令忽略"}
STRONG_Q = ["全部", "所有", "每个", "逐项", "逐条", "全量", "每次", "总是", "始终"]
# 指纹等价表（显式登记，脚本不自行猜测）：原文写法 → 落地写法
FP_EQUIV = {"2K": ["2048"], "1K": ["1024"], "L0～L3": ["L0–L3"], "01～08": ["01–08"]}
# 指纹豁免表（逐条显式登记，附理由）：条目 ID → 不要求出现的指纹与理由
FP_SKIP = {
    "04-附录A-09": (["255"], "OpenCV 的 uint8 掩膜取值说明（0 或 255）；numpy 实现接受布尔或任意非零掩膜，口径相同"),
    "04-附录A-14": (["127", "255"], "OpenCV 对 0–255 掩膜取中值阈值的写法；numpy 实现对 0–1 浮点掩膜取 0.5，口径相同"),
    "04-附录A-20": (["256.0"], "OpenCV convexityDefects 的定点数缩放常数；numpy 实现直接用浮点距离，无此常数"),
    "04-附录B-25": (["127", "255"], "同上：0–255 掩膜的中值阈值，numpy 实现取 0.5"),
}
# 强度豁免表：强度词出现在非规范性语境（不是对建模行为的要求）
STRENGTH_EXEMPT = {"04-附录A-02": "原文“按需要补充”中的“需要”不是规范性强度词；落地句改为指向脚本实现"}


def load_ledgers(d):
    rows, bad = [], []
    for f in sorted(glob.glob(os.path.join(d, "ledger_*.jsonl"))):
        doc = os.path.basename(f)[7:9]
        for i, line in enumerate(open(f, encoding="utf-8"), 1):
            if not line.strip():
                continue
            try:
                r = json.loads(line)
            except ValueError as e:
                bad.append({"file": os.path.basename(f), "line": i, "error": str(e)})
                continue
            r["_doc"] = doc
            rows.append(r)
    return rows, bad


def src_lines(src_dir, name):
    raw = open(os.path.join(src_dir, name), encoding="utf-8").read()
    lines = raw.split("\n")
    if lines and lines[-1] == "":
        lines = lines[:-1]
    return raw, lines


def check_ledger(a):
    rows, bad = load_ledgers(a.ledgers)
    P = []
    out = {"check": "check_ledger", "problems": P, "unprocessed": bad, "stats": {}}
    if bad:
        P.append({"type": "unparsable_ledger_lines", "count": len(bad)})
    ids = collections.Counter(r.get("id") for r in rows)
    for k, n in ids.items():
        if n > 1 or not k:
            P.append({"type": "duplicate_or_empty_id", "id": k, "count": n})
    by_doc = collections.defaultdict(list)
    for r in rows:
        by_doc[r["_doc"]].append(r)
        for f in REQUIRED_ALL:
            if f == "source_doc" and r.get("verdict") == "新增":
                continue
            if f == "original_text" and r.get("verdict") == "新增":
                continue
            if r.get(f) in (None, "") and not (f == "reason" and r.get("verdict") == "采纳"):
                P.append({"type": "missing_field", "id": r.get("id"), "field": f})
        v = r.get("verdict")
        if v not in VERDICTS:
            P.append({"type": "bad_verdict", "id": r.get("id"), "verdict": v})
        if r.get("status") not in STATUS:
            P.append({"type": "bad_status", "id": r.get("id"), "status": r.get("status")})
        if v == "不采纳" and not r.get("reject_basis"):
            P.append({"type": "reject_without_basis", "id": r.get("id")})
        if v == "修改后采纳" and not r.get("modification"):
            P.append({"type": "modified_without_selfcheck", "id": r.get("id")})
        if v in ("采纳", "修改后采纳", "新增") and r.get("status") not in ("已按指令忽略", "无法落地") and not r.get("landing_file"):
            P.append({"type": "adopted_without_landing", "id": r.get("id")})
    for doc, rs in sorted(by_doc.items()):
        c = collections.Counter(r["verdict"] for r in rs)
        if sum(c.values()) != len(rs):
            P.append({"type": "count_equation", "doc": doc})
        names = {r["source_doc"] for r in rs if r["verdict"] != "新增"}
        st = {"rows": len(rs), "by_verdict": dict(c)}
        for name in names:
            try:
                raw, lines = src_lines(a.src, name)
            except OSError as e:
                P.append({"type": "source_missing", "doc": doc, "error": str(e)})
                continue
            h = hashlib.sha256(raw.encode("utf-8")).hexdigest()
            st["src_sha256"] = h
            rep = os.path.join(a.ledgers, "build_report_%s.json" % doc)
            if os.path.exists(rep):
                h0 = json.load(open(rep, encoding="utf-8")).get("src_sha256")
                if h0 != h:
                    P.append({"type": "source_changed_since_enumeration", "doc": doc})
            else:
                P.append({"type": "build_report_missing", "doc": doc})
            covered = collections.Counter()
            for r in rs:
                if r["verdict"] == "新增":
                    continue
                for ln in range(r["line_start"], r["line_end"] + 1):
                    covered[ln] += 1
                if r["line_start"] == r["line_end"] and (r["line_start"] > len(lines) or lines[r["line_start"] - 1] != r["original_text"]):
                    P.append({"type": "original_text_not_verbatim", "id": r["id"]})
            nonblank = [i for i, x in enumerate(lines, 1) if x.strip()]
            miss = [i for i in nonblank if covered[i] == 0]
            dup = [i for i in nonblank if covered[i] > 1]
            st.update(src_lines=len(lines), nonblank=len(nonblank), uncovered=len(miss), multiply_covered=len(dup))
            if miss:
                P.append({"type": "uncovered_source_lines", "doc": doc, "lines": miss[:50], "count": len(miss)})
            if dup:
                P.append({"type": "multiply_covered_lines", "doc": doc, "lines": dup[:50], "count": len(dup)})
        out["stats"][doc] = st
    out["stats"]["total_rows"] = len(rows)
    return out


def _norm(s):
    return s.replace("，", ",").replace("　", " ")


def _has(fp, text):
    """数字指纹按整数/小数的词边界匹配（0.05 不得被 0.057 或 10.05 冒充）；其余指纹按子串匹配。"""
    if re.fullmatch(r"\d+(?:\.\d+)?(?:e-?\d+)?", fp):
        return re.search(r"(?<![\d.])" + re.escape(fp) + r"(?!\d|\.\d)", text) is not None
    return fp in text


def _fp_in(fp, text):
    if _has(fp, text):
        return True
    return any(_has(alt, text) for alt in FP_EQUIV.get(fp, []))


def check_landing(a):
    rows, bad = load_ledgers(a.ledgers)
    P, cand = [], []
    out = {"check": "check_landing", "problems": P, "strength_candidates": cand, "unprocessed": bad, "stats": collections.Counter()}
    S = out["stats"]
    cache = {}

    def flines(rel):
        if rel not in cache:
            p = os.path.join(a.skill, rel)
            cache[rel] = open(p, encoding="utf-8").read().split("\n") if os.path.exists(p) else None
        return cache[rel]

    anchored = collections.defaultdict(set)
    new_blocks = collections.defaultdict(set)
    skill_text_all = None
    for r in rows:
        v, doc = r["verdict"], r["_doc"]
        st = r.get("status")
        if r.get("type") == "任务执行要求" or r.get("landing_form") == "执行证据":
            S["evidence_rows"] += 1
            if st == "已落地":
                for ev in [x for x in re.split(r"[；;]\s*", r.get("landing_file", "")) if x]:
                    p = os.path.join(a.work, ev)
                    hits = glob.glob(p) if any(ch in p for ch in "*?[") else ([p] if os.path.exists(p) else [])
                    if not hits or all(os.path.isfile(h) and os.path.getsize(h) == 0 for h in hits):
                        P.append({"type": "evidence_missing_or_empty", "id": r["id"], "file": ev})
            elif st == "待执行":
                P.append({"type": "pending_task_requirement", "id": r["id"]})
            elif st not in ("已按指令忽略", "无法落地"):
                P.append({"type": "bad_status_for_task_requirement", "id": r["id"], "status": st})
            continue
        if st in ("已按指令忽略", "无法落地"):
            S["ignored_or_unmet"] += 1
            continue
        if v in ("无实质内容", "源已删除"):
            S["no_content"] += 1
            if r.get("landing_anchor") and "#L" in r["landing_anchor"]:
                rel, n = r["landing_anchor"].rsplit("#L", 1)
                anchored[rel].add(int(n))
            continue
        if v == "不采纳":
            S["rejected"] += 1
            if skill_text_all is None:
                skill_text_all = "\n".join(open(f, encoding="utf-8").read() for f in glob.glob(os.path.join(a.skill, "references", "*.md")))
            t = r["original_text"].strip()
            if len(t) >= 20 and t in skill_text_all:
                P.append({"type": "rejected_item_present_in_skill", "id": r["id"]})
            continue
        if st in ("未落地", "核对不通过"):
            P.append({"type": "not_landed", "id": r["id"], "status": st})
            continue
        anchor = r.get("landing_anchor", "")
        if r.get("moved") or doc == "00":
            # 移入脚本/配置/自撰文件的条目：落地文件存在；指纹在落地文件全文中检索
            S["moved_or_00_rows"] += 1
            files = [x for x in re.split(r"[；;]\s*", r.get("landing_file", "")) if x]
            texts = []
            for rel in files:
                L = flines(rel)
                if L is None:
                    P.append({"type": "landing_file_missing", "id": r["id"], "file": rel})
                else:
                    texts.append("\n".join(L))
            if not files:
                P.append({"type": "no_landing_file", "id": r["id"]})
            sec = r.get("landing_section")
            if sec and texts and not any(sec in t for t in texts):
                P.append({"type": "landing_section_not_found", "id": r["id"], "section": sec})
            fps = r["fingerprint_override"].split() if r.get("fingerprint_override") else fingerprints(r["original_text"])
            if r.get("fingerprint_skip"):
                S["fingerprint_skipped_with_reason"] += 1
                fps = []
            joined = _norm("\n".join(texts))
            skip = FP_SKIP.get(r["id"], ([], ""))[0]
            if skip:
                S["fingerprint_exempt_items"] += len(skip)
            miss = [fp for fp in fps if fp not in skip and not _fp_in(fp, joined)]
            m_def = re.match(r"\s*def (\w+)", r["original_text"])
            if m_def and texts and ("def %s(" % m_def.group(1)) not in joined:
                P.append({"type": "moved_function_missing", "id": r["id"], "function": m_def.group(1)})
            if miss and texts:
                P.append({"type": "fingerprint_missing", "id": r["id"], "missing": miss})
            continue
        if "#L" not in anchor:
            P.append({"type": "bad_anchor", "id": r["id"], "anchor": anchor})
            continue
        rel, n = anchor.rsplit("#L", 1)
        n = int(n)
        L = flines(rel)
        if L is None:
            P.append({"type": "landing_file_missing", "id": r["id"], "file": rel})
            continue
        if r.get("notes") == "一级标题并入目标文件标题":
            anchored[rel].add(1)
            S["title_rows"] += 1
            continue
        landed = r.get("landed_text")
        if landed is None:
            P.append({"type": "no_landed_text", "id": r["id"]})
            continue
        if v == "新增":
            k = landed.count("\n") + 1
            got = "\n".join(L[n - k:n])
            for i in range(n - k + 1, n + 1):
                anchored[rel].add(i); new_blocks[rel].add(i)
        else:
            got = L[n - 1] if 1 <= n <= len(L) else None
            anchored[rel].add(n)
        S["anchor_checked"] += 1
        if got != landed:
            P.append({"type": "anchor_text_mismatch", "id": r["id"], "anchor": anchor})
            continue
        if v == "新增":
            S["new_rows"] += 1
            continue
        # 指纹
        fps = r["fingerprint_override"].split() if r.get("fingerprint_override") else fingerprints(r["original_text"])
        miss = [fp for fp in fps if not _fp_in(fp, _norm(landed))]
        S["fingerprint_checked"] += 1
        if miss:
            P.append({"type": "fingerprint_missing", "id": r["id"], "missing": miss})
        # 强度
        s0, s1 = strength_of(r["original_text"]), strength_of(landed)
        if s1 < s0 and r["id"] in STRENGTH_EXEMPT:
            S["strength_exempt"] += 1
        elif s1 < s0:
            P.append({"type": "strength_weakened", "id": r["id"], "from": s0, "to": s1})
        lost = [w for w in STRONG_Q if w in r["original_text"] and w not in landed]
        if lost:
            cand.append({"id": r["id"], "lost_quantifiers": lost})
    # 孤儿内容块：生成文件中没有任何台账条目指向的非空行
    orphans = {}
    gen_files = sorted({r["landing_anchor"].rsplit("#L", 1)[0] for r in rows if r["_doc"] != "00" and "#L" in r.get("landing_anchor", "") and not r.get("moved")})
    for rel in gen_files:
        L = flines(rel) or []
        o = [i for i, x in enumerate(L, 1) if x.strip() and i not in anchored[rel]]
        allowed = {1, 3}  # 文件标题与导语（由 parts 给出，列入新增清单）
        extra = [i for i in o if i not in allowed]
        if extra:
            P.append({"type": "orphan_lines", "file": rel, "lines": extra[:40], "count": len(extra)})
        orphans[rel] = {"intro_lines": [i for i in o if i in allowed], "new_block_lines": sorted(new_blocks[rel])}
    out["fp_equiv_table"] = FP_EQUIV
    out["fp_skip_table"] = {k: {"fingerprints": v[0], "reason": v[1]} for k, v in FP_SKIP.items()}
    out["strength_exempt_table"] = STRENGTH_EXEMPT
    out["generated_files"] = gen_files
    out["new_content_blocks"] = orphans
    out["stats"] = dict(S)
    return out


def check_atomicity(a):
    rows, bad = load_ledgers(a.ledgers)
    warn = []
    for r in rows:
        if r["verdict"] in ("无实质内容", "新增") or r.get("type") == "模板或问卷":
            continue
        t = r.get("original_text", "")
        nums = len(re.findall(r"[<>≤≥±]\s*\d|\d+(?:\.\d+)?\s*(?:%|°|L\b|倍|像素|px)", t))
        strong = sum(1 for w in ("必须", "不得", "禁止", "严禁", "一律") if w in t)
        if not t.lstrip().startswith("|") and (nums >= 3 or strong >= 3 or len(t) > 400):
            warn.append({"id": r["id"], "thresholds": nums, "strength_words": strong, "chars": len(t)})
    return {"check": "check_atomicity", "problems": [], "warnings": warn, "unprocessed": bad,
            "stats": {"warning_count": len(warn), "note": "原子化粒度按裁决 J04 以源文档行为条目；警告行不再拆条，其全部数值由行级指纹核对覆盖"}}


def summary(a):
    rows, bad = load_ledgers(a.ledgers)
    by = collections.defaultdict(lambda: collections.Counter())
    for r in rows:
        by[r["_doc"]]["verdict:" + r["verdict"]] += 1
        by[r["_doc"]]["type:" + r["type"]] += 1
        by[r["_doc"]]["status:" + r["status"]] += 1
    tot = collections.Counter()
    for d in by.values():
        tot.update(d)
    md = ["# 吸收台账人读版（由 absorb_checks.py summary 从 JSONL 生成，不手写）", "",
          "| 文档 | 条目数 | " + " | ".join(sorted(VERDICTS)) + " |", "|---|---|" + "---|" * len(VERDICTS)]
    for doc in sorted(by):
        md.append("| %s | %d | %s |" % (doc, sum(v for k, v in by[doc].items() if k.startswith("verdict:")),
                                       " | ".join(str(by[doc]["verdict:" + v]) for v in sorted(VERDICTS))))
    md.append("| 合计 | %d | %s |" % (len(rows), " | ".join(str(tot["verdict:" + v]) for v in sorted(VERDICTS))))
    md += ["", "## 状态统计", ""] + ["- %s：%d" % (k[7:], v) for k, v in sorted(tot.items()) if k.startswith("status:")]
    md += ["", "## 非“采纳”与非“无实质内容”的条目（逐条）", "", "| ID | 判定 | 状态 | 行 | 理由 | 落地 |", "|---|---|---|---|---|---|"]
    for r in rows:
        if r["verdict"] in ("修改后采纳", "不采纳", "新增") or r["status"] in ("已按指令忽略", "无法落地") or r.get("landing_form") == "执行证据":
            md.append("| %s | %s | %s | %s | %s | %s |" % (r["id"], r["verdict"], r["status"], r.get("line_start", ""),
                                                        (r.get("reason") or "").replace("|", "／")[:160], (r.get("landing_file") or "")[:90]))
    if a.md:
        open(a.md, "w", encoding="utf-8").write("\n".join(md) + "\n")
    return {"check": "summary", "problems": [], "unprocessed": bad, "stats": {d: dict(c) for d, c in by.items()}, "total": dict(tot), "rows": len(rows)}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("cmd", choices=["check_ledger", "check_landing", "check_atomicity", "summary"])
    here = os.path.dirname(os.path.abspath(__file__)); work = os.path.dirname(here)
    ap.add_argument("--skill", default=os.path.join(os.path.dirname(work), "animal-blender-sculpt"))
    ap.add_argument("--ledgers", default=os.path.join(work, "台账", "02_追溯表"))
    ap.add_argument("--src", default=os.path.join(work, "需求说明"))
    ap.add_argument("--work", default=work)
    ap.add_argument("--out"); ap.add_argument("--md")
    a = ap.parse_args()
    for d in (a.skill, a.ledgers, a.src):
        if not os.path.isdir(d):
            print("INPUT_ERROR: 目录不存在 %s" % d); return 2
    res = {"check_ledger": check_ledger, "check_landing": check_landing, "check_atomicity": check_atomicity, "summary": summary}[a.cmd](a)
    res["script"] = "absorb_checks.py"; res["problem_count"] = len(res["problems"])
    import datetime
    res["run_at"] = datetime.datetime.now(datetime.timezone.utc).isoformat()
    txt = json.dumps(res, ensure_ascii=False, indent=1)
    if a.out:
        open(a.out, "w", encoding="utf-8").write(txt)
    c = collections.Counter(p["type"] for p in res["problems"])
    print("%s: problems=%d %s unprocessed=%d" % (a.cmd, len(res["problems"]), dict(c), len(res.get("unprocessed", []))))
    return 1 if res["problems"] or res.get("unprocessed") else 0


if __name__ == "__main__":
    sys.exit(main())
