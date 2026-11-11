#!/usr/bin/env python3
"""make_ledger_00.py —— 需求说明（文档编号 00）的吸收台账：逐非空行一条，按规范 6.7 分为 skill 内容要求与任务执行要求。
skill 内容要求：落地到自撰文件（落地文件 + 章节标题），由 absorb_checks.py 做落地文件存在、章节存在与指纹核对。
任务执行要求：以执行证据满足；“实例验证”相关条目按任务指令一.4 标“已按指令忽略”；确实无法满足的标“无法落地”。"""
import hashlib, json, os, re, sys, datetime
sys.dont_write_bytecode = True
here = os.path.dirname(os.path.abspath(__file__)); work = os.path.dirname(here)
sys.path.insert(0, here)
from build_refs import fingerprints, strength_of, guess_type
SRC = "动物类3D建模skill创建需求说明.md"
raw = open(os.path.join(work, "需求说明", SRC), encoding="utf-8").read()
lines = raw.split("\n")
if lines[-1] == "": lines = lines[:-1]
S = "skill"; T = "task"; IG = "ignore"; UN = "unmet"
SK = "SKILL.md"; PL = "references/pipeline.md"; RV = "references/review-protocol.md"; RI = "references/reference-image-handling.md"
DL = "references/deliverables.md"; PV = "references/previewer.md"; GP = "references/gpu-plugins-environment.md"; BI = "references/blender-implementation.md"
D01 = "台账/03_裁决与矛盾/D01_裁决记录.md"; P01 = "台账/03_裁决与矛盾/P01_方案.md"; U01 = "台账/03_裁决与矛盾/U01_未落地与无法满足清单.md"
LED = "台账/02_追溯表/ledger_0*.jsonl；台账/02_追溯表/reports/check_ledger_final.json；台账/02_追溯表/reports/check_landing_final.json"
# (行起, 行止, 类别, 落地文件(分号分隔), 章节标题片段或 None, 说明)
MAP = [
 (1, 5, S, SK, None, "标题与用途说明：skill 名称与用途落在 frontmatter 与文首"),
 (7, 20, T, D01 + "；台账/02_追溯表/build_report_0*.json", None, "输入材料的读取与登记（J03、J04、J06）"),
 (21, 21, IG, "", None, "实例验证用参考图：按任务指令一.4 忽略，不读取、不使用（J03）"),
 (22, 22, T, LED, None, "吸收规范作为输入并按其执行（J04）"),
 (23, 23, S, SK + "；references/09a-metrology-basics-camera-registration-views.md", "记号", "通用度量方法的记号区分与优先级"),
 (25, 25, T, D01, None, "信息隔离（J02、J12）"),
 (27, 27, S, SK, "记号", "三种 L 记号的区分写法"),
 (29, 36, S, SK + "；" + DL, None, "skill 目标、适用范围、质量与还原目标、交付内容"),
 (38, 59, S, SK, "硬性规则", "硬性约束写成禁止项并配检查手段"),
 (61, 84, S, RI, None, "参考图的处理"),
 (86, 95, S, DL + "；config/defaults.json；" + PL, None, "还原内容与精度预算、默认预算在配置文件"),
 (97, 125, S, PL, None, "三条主线的生产链"),
 (127, 141, S, RV + "；" + PL, "RP01", "部件提取与划分的三种审查与反向检查"),
 (143, 163, S, RV, None, "视觉审查机制"),
 (165, 171, S, RV + "；" + PL, None, "穿模、分离与拼接感的方案与审查（细则 02、06、01）"),
 (173, 182, S, RV, "RP09", "色彩、图案与纹理：先描述再制作"),
 (184, 196, S, PL + "；" + RI + "；" + RV + "；references/09b-metrology-contract-metrics-attribution.md", None, "通用度量方法落到生产链"),
 (198, 217, S, DL, "骨骼与动画的交付", "骨骼与动画"),
 (219, 228, S, GP, None, "GPU、插件与版本"),
 (230, 251, S, DL + "；config/defaults.json", "四个交付级", "交付分级（数值在配置）"),
 (253, 269, S, DL + "；templates/acceptance_report.md", "交付文件与命名", "交付文件、命名与报告"),
 (271, 277, S, DL, "glb 内容要求", "glb 内容"),
 (279, 301, S, PV + "；templates/preview_template.html；scripts/build_preview.py", None, "Three.js 交互预览器"),
 (303, 305, S, SK, "文件导航", "skill 结构"),
 (306, 311, T, LED + "；检查脚本/absorb_checks.py；检查脚本/build_refs.py", None, "文档组甄别与吸收（台账、脚本核对；独立复核见 U01）"),
 (312, 312, S, "scripts/camera_registration.py；scripts/checker_selfproof.py；scripts/offline_selftest.py；config/defaults.json；templates/acceptance_contract.md；templates/asset_spec.json", None, "通用度量方法落地到脚本、配置、模板"),
 (313, 317, S, SK, "优先级", "优先级"),
 (319, 320, T, "台账/03_裁决与矛盾/C01_重叠与矛盾表.md；" + P01, None, "发现文档组错误时按正确做法写并列入甄别清单；全面设计"),
 (322, 333, T, P01 + "；" + LED, None, "先出方案（含甄别清单与源覆盖核对）"),
 (334, 334, T, "台账/05_静态检查/R05_internal_final.json", None, "创建 skill 全部文件"),
 (335, 335, IG, "", None, "实例验证：按任务指令一.4 忽略"),
 (336, 340, IG, "", None, "基于实例验证的全面优化：按任务指令一.4 忽略（其中“修改后配套文件严格对齐”的要求已由 R05 与 consistency_check 在创建阶段满足）"),
 (341, 343, IG, "", None, "最终报告中的实例验证结果与优化清单：按任务指令一.4 忽略"),
 (344, 344, T, U01, None, "仍未解决的问题"),
 (346, 350, T, "台账/05_静态检查/R05_internal_final.json", None, "完成定义 1：文件已创建且互相对齐"),
 (351, 351, T, LED, None, "完成定义 2：甄别清单覆盖与源覆盖核对"),
 (352, 352, UN, U01, None, "完成定义 3：吸收规范第十四节要求独立复核报告；本次禁用子代理且用户不在场，无法取得独立会话复核"),
 (353, 354, IG, "", None, "完成定义 4、5：实例验证相关，按任务指令一.4 忽略"),
 (355, 355, T, U01, None, "完成定义 6：未执行、未验证、未达标项如实列出"),
 (356, 356, T, "台账/05_静态检查/R06_checker_selfproof.txt；台账/05_静态检查/R06_offline_selftest.txt", None, "完成定义 7：检查器自证与离线全链路自测真实执行（契约、相机冻结记录属实例验证部分，已按指令忽略）"),
]
def rule(ln):
    for a, b, *rest in MAP:
        if a <= ln <= b: return rest
    return None
rows, seq, sec, in_code = [], {}, "H0", False
hc = 0
for ln, text in enumerate(lines, 1):
    if not text.strip(): continue
    r = rule(ln)
    hm = re.match(r"^(#+)\s*(.*)$", text)
    if hm:
        hc += 1
        m = re.match(r"^([〇一二三四五六七八九十]+)、|^(\d+\.\d+)", hm.group(2))
        sec = (m.group(1) or m.group(2)) if m else "H%d" % hc
    seq[sec] = seq.get(sec, 0) + 1
    row = dict(id="00-%s-%02d" % (sec, seq[sec]), source_doc=SRC, source_section=sec, line_start=ln, line_end=ln, original_text=text, context=sec,
               type=None, strength=strength_of(text), verdict="采纳", reason="", modification="", fingerprint_override="", reject_basis="",
               landing_file="", landing_anchor="", landing_form="", is_authority="是", status="", review_id="", notes="")
    if hm:
        row.update(type="无实质内容", verdict="无实质内容", reason="标题", status="已核对", is_authority="")
    elif r is None:
        print("未映射的行", ln, text[:40]); sys.exit(1)
    else:
        kind, lf, anchor, note = r
        row["reason"] = note
        if re.match(r"^\s*\|\s*-{3}", text):
            row.update(type="无实质内容", verdict="无实质内容", reason="表格分隔行", status="已核对", is_authority="")
        elif kind == S:
            row.update(type=guess_type(text, False), landing_file=lf, landing_anchor=lf.split("；")[0] + ("#" + anchor if anchor else ""), landing_form="规则正文", status="已落地")
            if anchor: row["landing_section"] = anchor
        elif kind == T:
            row.update(type="任务执行要求", landing_file=lf, landing_anchor=lf, landing_form="执行证据", status="已落地")
        elif kind == IG:
            row.update(type="任务执行要求", landing_form="执行证据", status="已按指令忽略", notes="任务指令一.4：实例验证部分一律忽略，不写入 skill，也不执行")
        elif kind == UN:
            row.update(type="任务执行要求", landing_file=lf, landing_anchor=lf, landing_form="执行证据", status="无法落地", notes="列入无法满足项清单")
    rows.append(row)
out = os.path.join(work, "台账", "02_追溯表")
open(os.path.join(out, "ledger_00.jsonl"), "w", encoding="utf-8").write("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows))
rep = dict(doc="00", src=SRC, src_sha256=hashlib.sha256(raw.encode("utf-8")).hexdigest(), src_lines=len(lines), nonblank=sum(1 for x in lines if x.strip()),
           ledger_rows=len(rows), built_at=datetime.datetime.now(datetime.timezone.utc).isoformat())
json.dump(rep, open(os.path.join(out, "build_report_00.json"), "w", encoding="utf-8"), ensure_ascii=False, indent=1)
import collections
print(json.dumps({"rows": len(rows), "by_status": collections.Counter(r["status"] for r in rows), "by_type": collections.Counter(r["type"] for r in rows)}, ensure_ascii=False))
