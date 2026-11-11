#!/usr/bin/env python3
"""skill 内部一致性检查（工作目录工具）：节号引用、文件引用、SKILL.md 清单、函数引用、frontmatter、纯净度扫描、脚本语法。
用法：python3 check_skill_internal.py SKILL_DIR  → JSON 到 stdout，退出码 0/1"""
import ast, json, os, re, sys
root = os.path.abspath(sys.argv[1])
res = {"problems": [], "stats": {}}
P = res["problems"].append
files = []
for d, ds, fs in os.walk(root):
    for f in fs:
        files.append(os.path.relpath(os.path.join(d, f), root))
files.sort()
res["stats"]["file_count"] = len(files)
text = {f: open(os.path.join(root, f), encoding="utf-8").read() for f in files if f.endswith((".md", ".py", ".json"))}
# 1 标题集合
heads = set()
for f, t in text.items():
    if f.startswith("references/0"):
        for m in re.finditer(r"^#{2,4} (0\d) (§[\d.]+[A-Z]?|附录 ?[A-Z]?|文首)", t, re.M):
            heads.add((m.group(1), m.group(2).replace(" ", "").rstrip(".")))
res["stats"]["headings"] = len(heads)
# 2 节号引用：仅检查自撰文件与脚本、配置、模板（细则内部引用由吸收台账流程保证，另抽查）
authored = [f for f in text if not f.startswith("references/0") and not f.endswith("preview_template.html")]
cite = 0
pat = re.compile(r"(?<![\d.])(0\d) (§\d+(?:\.\d+)*[A-Z]?)((?:[、–]§\d+(?:\.\d+)*[A-Z]?)*)")
for f in authored:
    for m in pat.finditer(text[f]):
        doc = m.group(1); secs = [m.group(2)] + re.findall(r"§\d+(?:\.\d+)*[A-Z]?", m.group(3))
        for s in secs:
            cite += 1
            if (doc, s) not in heads:
                # 允许引用到上级节存在其子节（如 03 §18 有 §18.1）
                if not any(h[0] == doc and h[1].startswith(s + ".") for h in heads) :
                    P({"type": "bad_section_ref", "file": f, "ref": "%s %s" % (doc, s)})
res["stats"]["section_citations_checked"] = cite
# 3 文件引用
fref = 0
for f, t in text.items():
    if f.endswith("preview_template.html"): continue
    for m in re.finditer(r"(?<![\w/.-])((?:references|scripts|templates|config)/[A-Za-z0-9_.\-]+\.(?:md|py|json|html))", t):
        fref += 1
        if m.group(1) not in files:
            P({"type": "missing_file_ref", "file": f, "ref": m.group(1)})
    for m in re.finditer(r"`((?:0\d[a-f]-)[a-z0-9\-]+\.md|[a-z\-]+\.md|[a-z_]+\.(?:json|html))`", t):
        name = m.group(1); fref += 1
        if not any(os.path.basename(x) == name for x in files) and name not in ("contract.md", "contract.json", "parts.json", "params.json", "env.json", "gpu_report.json", "cams.json", "cards.json", "selfproof.json", "report.json", "asset_spec.json"):
            P({"type": "missing_file_ref_bare", "file": f, "ref": name})
res["stats"]["file_refs_checked"] = fref
# 4 SKILL.md 清单与目录一一对应
sk = text.get("SKILL.md", "")
listed = set()
for m in re.finditer(r"^\| `([^`]+)`", sk, re.M):
    listed.add(m.group(1).split("（")[0])
actual = {os.path.basename(f) for f in files if f != "SKILL.md"}
for a in sorted(actual - listed): P({"type": "not_listed_in_SKILL", "file": a})
for a in sorted(listed - actual): P({"type": "listed_but_missing", "file": a})
res["stats"]["listed"] = len(listed); res["stats"]["actual_non_skill"] = len(actual)
# 5 frontmatter
m = re.match(r"---\n(.*?)\n---\n", sk, re.S)
if not m: P({"type": "frontmatter_missing"})
else:
    fm = dict(l.split(":", 1) for l in m.group(1).splitlines() if ":" in l)
    if set(fm) != {"name", "description"}: P({"type": "frontmatter_keys", "keys": sorted(fm)})
    if fm.get("name", "").strip() != os.path.basename(root): P({"type": "name_mismatch"})
    if "动物类游戏资产 3D 模型的 Blender 建模/雕刻与制作" not in fm.get("description", ""): P({"type": "description_phrase"})
    if "不适用" not in fm.get("description", ""): P({"type": "description_no_exclusion"})
    res["stats"]["description_chars"] = len(fm.get("description", "").strip())
# 6 脚本语法与函数引用
defs = {}
for f in files:
    if f.endswith(".py"):
        try:
            tree = ast.parse(text[f], filename=f)
        except SyntaxError as e:
            P({"type": "syntax", "file": f, "err": str(e)}); continue
        defs[os.path.basename(f)[:-3]] = {n.name for n in ast.walk(tree) if isinstance(n, (ast.FunctionDef, ast.ClassDef))} | \
            {t.id for n in ast.walk(tree) if isinstance(n, ast.Assign) for t in n.targets if isinstance(t, ast.Name)}
        if not ast.get_docstring(tree): P({"type": "no_docstring", "file": f})
res["stats"]["scripts_parsed"] = len(defs)
fn = 0
alias = {"bm": "bl_measure", "cr": "camera_registration", "contract_mod": "contract"}
for f, t in text.items():
    if f.endswith("preview_template.html"): continue
    for m in re.finditer(r"\b([a-z_]+)\.([a-z_][a-z0-9_]*)\b(?=\(|`|\)|，|、|。| |；)", t):
        mod = alias.get(m.group(1), m.group(1))
        if mod in defs and f.endswith(".md"):
            fn += 1
            if m.group(2) not in defs[mod] and m.group(2) not in ("py", "json", "md"):
                P({"type": "missing_function", "file": f, "ref": m.group(0)})
    if f.endswith(".md"):
        for m in re.finditer(r"`([a-z_][a-z0-9_]+)`", t):
            name = m.group(1)
            # 反引号中的裸函数名：若出现在“的 `x`”语境中并且任何脚本都没有定义，则报
            pre = t[max(0, m.start() - 12):m.start()]
            if re.search(r"\.py`? ?的 ?$", pre) and "_" in name:
                fn += 1
                if not any(name in d for d in defs.values()):
                    P({"type": "missing_function_bare", "file": f, "ref": name})
res["stats"]["function_refs_checked"] = fn
# 7 纯净度扫描
banned = [(r"/home/|/root/|/tmp/|[A-Z]:\\\\|/Users/", "path"), (r"RTX|GTX|GeForce|Radeon RX|Apple M\d|Threadripper|Ryzen|Xeon|A100\b|4090|3090", "hardware"),
          (r"毛驴|灰驴|donkey", "instance"), (r"之前的版本|旧版本|(?<!参数)修改记录|版本历史|changelog|(?<!因)此前|原先|改为了|已修正为|本次修订|v\d+\.\d+ ?→", "evolution"),
          (r"追溯表|吸收台账|吸收规范|文档组|需求说明|甄别清单|工作台账|(?<!^)执行者(?!：AI 建模代理)|任务指令", "process_leak"), (r"TODO|FIXME|XXX(?!_)|待补充|此处省略|lorem", "placeholder"),
          (r"资源不足时可|显存不足时可降低|可适当降低(分辨率|采样)|若时间不足", "quality_downgrade")]
for f, t in text.items():
    if f.endswith("preview_template.html"): continue
    for pat_, kind in banned:
        for m in re.finditer(pat_, t):
            line = t.count("\n", 0, m.start()) + 1
            P({"type": "purity_" + kind, "file": f, "line": line, "text": t[max(0, m.start() - 20):m.end() + 20].replace("\n", " ")})
junk = [f for f in files if "__pycache__" in f or f.endswith((".pyc", ".DS_Store", ".tmp", ".bak", ".log")) or os.path.basename(f).startswith(".")]
for j in junk: P({"type": "junk_file", "file": j})
print(json.dumps(res, ensure_ascii=False, indent=1))
sys.exit(1 if res["problems"] else 0)
