#!/usr/bin/env python3
"""absorb_selftest.py —— 用故意构造的缺陷证明 absorb_checks.py 能发现问题（规范第四节自测要求）。
在临时副本上逐个种入缺陷，要求对应检查报出指定类型的问题；并要求未种缺陷的基线为 0 问题。
用法：python3 absorb_selftest.py TMPDIR  → JSON；退出码 0 全部缺陷被发现，1 有缺陷未被发现。"""
import json, os, shutil, subprocess, sys
here = os.path.dirname(os.path.abspath(__file__)); work = os.path.dirname(here)
skill = os.path.join(os.path.dirname(work), "animal-blender-sculpt")
tmp = sys.argv[1]

def fresh():
    if os.path.exists(tmp): shutil.rmtree(tmp)
    os.makedirs(tmp)
    shutil.copytree(os.path.join(skill, "references"), os.path.join(tmp, "skill", "references"))
    shutil.copytree(os.path.join(skill, "scripts"), os.path.join(tmp, "skill", "scripts"))
    os.makedirs(os.path.join(tmp, "ledgers"))
    for f in os.listdir(os.path.join(work, "台账", "02_追溯表")):
        if f.endswith((".jsonl", ".json")) and f[-8:-6] in ("02", "04") or f in ("ledger_02.jsonl", "build_report_02.json", "ledger_04.jsonl", "build_report_04.json"):
            shutil.copy(os.path.join(work, "台账", "02_追溯表", f), os.path.join(tmp, "ledgers", f))
    shutil.copytree(os.path.join(work, "需求说明"), os.path.join(tmp, "src"))

def run(cmd):
    out = os.path.join(tmp, "out.json")
    p = subprocess.run([sys.executable, os.path.join(here, "absorb_checks.py"), cmd, "--skill", os.path.join(tmp, "skill"),
                        "--ledgers", os.path.join(tmp, "ledgers"), "--src", os.path.join(tmp, "src"), "--work", work, "--out", out],
                       capture_output=True, text=True, env=dict(os.environ, PYTHONDONTWRITEBYTECODE="1"))
    d = json.load(open(out, encoding="utf-8"))
    return p.returncode, {x["type"] for x in d["problems"]}, len(d["problems"])

def rows(doc):
    return [json.loads(l) for l in open(os.path.join(tmp, "ledgers", "ledger_%s.jsonl" % doc), encoding="utf-8")]
def write_rows(doc, rs):
    open(os.path.join(tmp, "ledgers", "ledger_%s.jsonl" % doc), "w", encoding="utf-8").write("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rs))
def ref(rel): return os.path.join(tmp, "skill", rel)
def pick(rs, pred): return next(r for r in rs if pred(r))
def landed(r): return r["verdict"] == "采纳" and r.get("landed_text") and "#L" in r.get("landing_anchor", "")

results = []
def case(name, cmd, mutate, expect):
    fresh(); mutate()
    rc, types, n = run(cmd)
    ok = rc == 1 and expect in types
    results.append({"case": name, "check": cmd, "expect": expect, "rc": rc, "found_types": sorted(types), "detected": ok})

fresh()
b1 = run("check_ledger"); b2 = run("check_landing")
results.append({"case": "基线（未种缺陷）", "check": "check_ledger+check_landing", "rc": [b1[0], b2[0]], "problems": [b1[2], b2[2]], "detected": b1[0] == 0 and b2[0] == 0})

def edit_line(rel, n, fn):
    L = open(ref(rel), encoding="utf-8").read().split("\n"); L[n - 1] = fn(L[n - 1]); open(ref(rel), "w", encoding="utf-8").write("\n".join(L))
def del_line(rel, n):
    L = open(ref(rel), encoding="utf-8").read().split("\n"); del L[n - 1]; open(ref(rel), "w", encoding="utf-8").write("\n".join(L))

def m_delete_ref_line():
    r = pick(rows("02"), lambda r: landed(r) and "必须" in r["landed_text"]); rel, n = r["landing_anchor"].rsplit("#L", 1); del_line(rel, int(n))
case("删去参考文档中的一行", "check_landing", m_delete_ref_line, "anchor_text_mismatch")

def m_change_number_in_ref():
    r = pick(rows("02"), lambda r: landed(r) and any(c.isdigit() for c in r["landed_text"])); rel, n = r["landing_anchor"].rsplit("#L", 1)
    import re; edit_line(rel, int(n), lambda t: re.sub(r"\d", lambda m: str((int(m.group()) + 1) % 10), t, count=1))
case("改动参考文档中的一个数字", "check_landing", m_change_number_in_ref, "anchor_text_mismatch")

def m_number_consistent():
    rs = rows("02"); import re
    r = pick(rs, lambda r: landed(r) and re.search(r"\d\.\d+", r["landed_text"]) and not r.get("fingerprint_override"))
    num = re.search(r"\d+\.\d+", r["landed_text"]).group()
    new = re.sub(r"(?<![\d.])" + re.escape(num) + r"(?!\d)", num + "7", r["landed_text"])  # 该数字的全部出现处同步改动
    rel, n = r["landing_anchor"].rsplit("#L", 1); edit_line(rel, int(n), lambda t: new); r["landed_text"] = new; write_rows("02", rs)
case("落地文本与台账同步改数字（模拟施工时改了门限）", "check_landing", m_number_consistent, "fingerprint_missing")

def m_strength():
    rs = rows("02"); r = pick(rs, lambda r: landed(r) and "必须" in r["landed_text"] and "不得" not in r["landed_text"] and "禁止" not in r["landed_text"] and "一律" not in r["landed_text"])
    new = r["landed_text"].replace("必须", "建议"); rel, n = r["landing_anchor"].rsplit("#L", 1)
    edit_line(rel, int(n), lambda t: new); r["landed_text"] = new; write_rows("02", rs)
case("把“必须”弱化为“建议”（落地与台账同步）", "check_landing", m_strength, "strength_weakened")

def m_orphan():
    L = open(ref("references/02a-seamless-skeleton-anatomy-mesh.md"), encoding="utf-8").read().rstrip("\n").split("\n")
    L.append("这是一行没有任何台账条目对应的新增内容。"); open(ref("references/02a-seamless-skeleton-anatomy-mesh.md"), "w", encoding="utf-8").write("\n".join(L) + "\n")
case("参考文档中加入无台账条目的内容块", "check_landing", m_orphan, "orphan_lines")

def m_del_table_row():
    r = pick(rows("02"), lambda r: landed(r) and r["landed_text"].startswith("|") and "---" not in r["landed_text"]); rel, n = r["landing_anchor"].rsplit("#L", 1); del_line(rel, int(n))
case("去掉表格的一行", "check_landing", m_del_table_row, "anchor_text_mismatch")

def m_del_ledger_row():
    rs = rows("02"); r = pick(rs, landed); rs.remove(r); write_rows("02", rs)
case("删去台账的一行", "check_ledger", m_del_ledger_row, "uncovered_source_lines")
case("删去台账的一行（落地侧：孤儿）", "check_landing", m_del_ledger_row, "orphan_lines")

def m_dup_id():
    rs = rows("02"); rs[10]["id"] = rs[11]["id"]; write_rows("02", rs)
case("ID 重复", "check_ledger", m_dup_id, "duplicate_or_empty_id")

def m_src_changed():
    p = os.path.join(tmp, "src", rows("02")[0]["source_doc"]); t = open(p, encoding="utf-8").read(); open(p, "w", encoding="utf-8").write(t.replace("必须", "应当", 1))
case("源文档自枚举后被改动", "check_ledger", m_src_changed, "source_changed_since_enumeration")

def m_missing_field():
    rs = rows("02"); r = pick(rs, lambda r: r["verdict"] == "修改后采纳"); r["modification"] = ""; write_rows("02", rs)
case("修改后采纳缺保留项自查", "check_ledger", m_missing_field, "modified_without_selfcheck")

def m_reject_present():
    rs = rows("02"); r = pick(rs, lambda r: landed(r) and len(r["original_text"].strip()) > 40 and r["original_text"] == r["landed_text"])
    r["verdict"] = "不采纳"; r["reject_basis"] = "自测"; r["reason"] = "自测"; write_rows("02", rs)
case("标为不采纳的条目仍出现在 skill 中", "check_landing", m_reject_present, "rejected_item_present_in_skill")

def m_moved_func():
    p = ref("scripts/metrics_image.py"); t = open(p, encoding="utf-8").read(); open(p, "w", encoding="utf-8").write(t.replace("def band_energy(", "def band_energy_renamed("))
case("移入脚本的函数被删除或改名", "check_landing", m_moved_func, "moved_function_missing")

def m_bad_json():
    p = os.path.join(tmp, "ledgers", "ledger_02.jsonl"); t = open(p, encoding="utf-8").read().split("\n"); t[5] = t[5][:40]; open(p, "w", encoding="utf-8").write("\n".join(t))
case("台账出现无法解析的行（不得静默跳过）", "check_ledger", m_bad_json, "unparsable_ledger_lines")

shutil.rmtree(tmp)
ok = all(r["detected"] for r in results)
print(json.dumps({"all_detected": ok, "cases": results}, ensure_ascii=False, indent=1))
sys.exit(0 if ok else 1)
