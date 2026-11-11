#!/usr/bin/env python3
"""consistency_check.py —— 一致性校验：核对文档中出现的数值与配置文件一致（细则 09 §10.3）。

对 config/defaults.json 中每个登记了细则节号来源的参数，在对应的 references 文件该节（或该附录）的文本中查找其数值；
找不到即报告不一致。配置为准：不一致时修正文档。
用法：python consistency_check.py [--out report.json]
退出码：0 一致，1 存在不一致，2 输入错误。
"""
import argparse
import glob
import json
import os
import re
import sys

from abs_common import SKILL_ROOT, atomic_write_json, load_config

REF_DIR = os.path.join(SKILL_ROOT, "references")


def _sections():
    """解析 references：返回 {(细则号, 节号): 文本}，节文本含其全部子节；附录记作 '附录A'。"""
    out = {}
    for path in sorted(glob.glob(os.path.join(REF_DIR, "0[1-9]*.md"))):
        doc = os.path.basename(path)[:2]
        with open(path, encoding="utf-8") as f:
            lines = f.read().split("\n")
        heads = []
        for i, ln in enumerate(lines):
            m = re.match(r"^(#+)\s+%s (?:§(\d+(?:\.\d+)*[A-Z]?)|附录\s*([A-Z]?))" % doc, ln)
            if m:
                heads.append((i, len(m.group(1)), m.group(2) if m.group(2) else "附录" + (m.group(3) or "")))
        for k, (i, lvl, sec) in enumerate(heads):
            end = len(lines)
            for j, l2, _ in heads[k + 1:]:
                if l2 <= lvl:
                    end = j
                    break
            out[(doc, sec)] = out.get((doc, sec), "") + "\n".join(lines[i:end])
    return out


def _forms(x):
    """一个数值在文档中可能的写法。"""
    if isinstance(x, bool) or x is None:
        return []
    if isinstance(x, str):
        return [x]
    f = float(x)
    if f == 0:
        return []  # 0 在文档中常以文字表达（如“正视”），不做文本核对
    s = set()
    if f == int(f):
        i = int(f)
        s.add(str(i))
        if i >= 10000 and i % 10000 == 0:
            s.add("%d 万" % (i // 10000))
    else:
        s.add(repr(f)); s.add(("%f" % f).rstrip("0").rstrip("."))
        s.add("%g" % f)
    pct = f * 100
    if 0 < abs(f) < 1 and abs(pct - round(pct, 6)) < 1e-9:
        s.add(("%g" % round(pct, 6)) + "%")
    for nd in (1, 2, 3):
        if abs(f - round(f, nd)) < 1e-12:
            s.add("%.*f" % (nd, f))
    if f < 0:
        s |= {"−" + t.lstrip("-") for t in list(s) if t.startswith("-")}  # 文档用全角负号
    if 0 < abs(f) <= 1e-3:
        e = "%e" % f
        mant, ex = e.split("e")
        s.add("%se%d" % (mant.rstrip("0").rstrip("."), int(ex)))
    return sorted(s)


def _flat(v):
    if isinstance(v, dict):
        for x in v.values():
            yield from _flat(x)
    elif isinstance(v, (list, tuple)):
        for x in v:
            yield from _flat(x)
    else:
        yield v


def _has(text, form):
    t = text.replace("\\", "").replace("，", ",")
    if re.match(r"^[\d.]+$", form) and "." not in form:
        return re.search(r"(?<![\d.−-])%s(?![\d]|\.\d)" % re.escape(form), t) is not None
    if re.match(r"^[\d.]+$", form):
        return re.search(r"(?<![\d.])%s(?![\d]|\.\d)" % re.escape(form), t) is not None
    return form in t


def check():
    cfg = load_config()
    secs = _sections()
    problems, checked, skipped = [], 0, []
    for group, items in cfg.items():
        if group.startswith("_"):
            continue
        entries = []
        if group == "color_roles":
            src = items["_src"]
            for role, pr in items.items():
                if role.startswith("_"):
                    continue
                entries.append(("color_roles." + role, src, [pr["L"], pr["C"], pr["h"] if isinstance(pr["h"], list) else []], role))
        else:
            for k, it in items.items():
                if k.startswith("_"):
                    continue
                entries.append(("%s.%s" % (group, k), it["src"], it["v"], None))
        for key, src, val, must_contain in entries:
            m = re.match(r"^(0\d) (?:§(\d+(?:\.\d+)*[A-Z]?)|附录\s*([A-Z]?))", src)
            if not m:
                skipped.append({"key": key, "src": src})
                continue
            doc, sec = m.group(1), (m.group(2) if m.group(2) else "附录" + (m.group(3) or ""))
            text = secs.get((doc, sec))
            if text is None:
                problems.append({"key": key, "src": src, "problem": "找不到该节"})
                continue
            if must_contain:
                line = next((ln for ln in text.split("\n") if ln.startswith("| " + must_contain + " ")), None)
                if line is None:
                    problems.append({"key": key, "src": src, "problem": "角色表中没有该角色的行"})
                    continue
                text = line.replace("–", " ")
            for x in _flat(val):
                forms = _forms(x)
                if not forms:
                    continue
                checked += 1
                if not any(_has(text, fm) for fm in forms):
                    problems.append({"key": key, "src": src, "value": x, "tried": forms, "problem": "该节文本中找不到此数值"})
    return {"checked_values": checked, "problems": problems, "skipped_non_reference_sources": skipped}


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--out")
    args = ap.parse_args(argv)
    try:
        rep = check()
    except (OSError, ValueError, KeyError) as e:
        print("INPUT_ERROR: %s" % e)
        return 2
    print(json.dumps({"checked_values": rep["checked_values"], "problem_count": len(rep["problems"]),
                      "skipped": len(rep["skipped_non_reference_sources"])}, ensure_ascii=False))
    for p in rep["problems"]:
        print("不一致：%s" % json.dumps(p, ensure_ascii=False))
    if args.out:
        atomic_write_json(args.out, rep)
    return 1 if rep["problems"] else 0


if __name__ == "__main__":
    sys.exit(main())
