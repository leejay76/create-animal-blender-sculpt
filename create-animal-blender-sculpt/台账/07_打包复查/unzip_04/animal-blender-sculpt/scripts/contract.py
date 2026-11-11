#!/usr/bin/env python3
"""contract.py —— 验收契约：建造前写入静态段、相机冻结时追加相机段、每个闸口先校验（细则 09 §4、附录 C）。

纯 Python，不依赖 Blender。契约是 JSON 文件（机器读）加由模板生成的 Markdown（人读）。
命令：
  init     --spec asset_spec.json --out DIR [--ledger ledger.jsonl]   建造开始前写入静态段
  freeze-cameras --contract DIR --cameras cams.json                     体量闸口通过时追加相机段
  verify   --contract DIR                                              闸口第一步：校验两段哈希、输入指纹、配置哈希
  tighten  --contract DIR --key 段.键 --value V --reason 文本           只许收紧，生成新版本，所有闸口重验
  calibrate --contract DIR --key 段.键 --value V --record FILE          登记按 09 §6.4 标定得到的门限（仅限原值为 null 的项）
退出码：0 通过，1 CONTRACT_MISMATCH 或被拒绝，2 输入错误。
"""
import argparse
import copy
import json
import os
import sys

from abs_common import (CONFIG_PATH, FAIL_CODES, SKILL_ROOT, atomic_write_json, atomic_write_text, config_hash,
                        load_config, now_iso, require_safe_name, sha256_file, sha256_obj)

STATIC_KEYS = ["contract_version", "created_at", "asset", "input_fingerprint", "views", "metric_defs", "thresholds",
               "reliability_tiers", "free_choices", "config_hash"]
METRIC_DEFS = {
    "silhouette_iou": "度量项 1：冻结相机下模型剪影与参考掩膜的 IoU（metrics_image.silhouette_iou）v1",
    "contour_distance": "度量项 2：双向轮廓距离的中位数与 95 分位，除以特征尺寸 L 的像素数（metrics_image.contour_distance）v1",
    "detail_ratio": "度量项 3：同一区域、同一尺度的梯度幅值中位数之比（metrics_image.detail_ratio）v1",
    "region_metrics": "度量项 4：度量项 1–3 在区域掩膜内的值（metrics_image.region_metrics）v1",
    "category_probes": "度量项 5：细则 01–08 的比例、计数、色彩等探针，定义见各细则节号 v1",
    "render_backend": "度量输入由点集投影或 Cycles 渲染得到；后端差异记入本字段",
}
BUILD_OPS = {"build", "fit", "sculpt", "repair"}


def _paths(d):
    return os.path.join(d, "contract.json"), os.path.join(d, "contract.md")


def _threshold_snapshot(cfg, overrides):
    snap = {}
    for sec, items in cfg.items():
        if sec.startswith("_") or sec == "color_roles":
            continue
        for k, it in items.items():
            if k.startswith("_"):
                continue
            snap["%s.%s" % (sec, k)] = {"v": it["v"], "src": it["src"], "cls": it["cls"]}
    snap["color_roles"] = {"v": {k: v for k, v in cfg["color_roles"].items() if not k.startswith("_")},
                           "src": cfg["color_roles"]["_src"], "cls": "default"}
    for key, ov in (overrides or {}).items():
        if key not in snap:
            raise ValueError("规格覆盖了未登记的参数 %r" % key)
        sec, k = key.split(".", 1)
        if not cfg[sec][k].get("ov", False):
            raise ValueError("参数 %r 不可由规格覆盖" % key)
        if cfg[sec][k]["cls"] in ("threshold", "spec") and snap[key]["v"] is not None and not _is_tighter(key, snap[key]["v"], ov["v"]):
            raise ValueError("规格对门限 %r 的覆盖不是收紧（%r → %r）" % (key, snap[key]["v"], ov["v"]))
        snap[key] = {"v": ov["v"], "src": ov.get("src", "规格文件"), "cls": cfg[sec][k]["cls"]}
    return snap


def _direction(key):
    k = key.split(".")[-1]
    if k.endswith("_max") or "_max_" in k or k.endswith("_tol") or k.endswith("_fail"):
        return "max"
    if k.endswith("_min") or "_min_" in k:
        return "min"
    return "band"


def _is_tighter(key, old, new):
    """判断 new 是否不比 old 宽松。上限类只许变小，下限类只许变大，区间类只许变窄。"""
    d = _direction(key)
    if isinstance(old, dict) and isinstance(new, dict):
        return set(old) == set(new) and all(_is_tighter(key + "." + k + ("_max" if d != "min" else "_min"), old[k], new[k]) for k in old)
    if isinstance(old, (int, float)) and isinstance(new, (int, float)):
        return new <= old if d in ("max", "band") else new >= old
    if isinstance(old, list) and isinstance(new, list) and len(old) == 2 and len(new) == 2:
        return new[0] >= old[0] and new[1] <= old[1]
    return old == new


def _static_hash(c):
    return sha256_obj({k: c[k] for k in STATIC_KEYS})


def _render_md(c):
    tpl_path = os.path.join(SKILL_ROOT, "templates", "acceptance_contract.md")
    with open(tpl_path, encoding="utf-8") as f:
        t = f.read()
    rep = {"{{ASSET}}": c["asset"], "{{INPUT_FINGERPRINT}}": "\n".join("- `%s`  %s" % (x["sha256"], x["name"]) for x in c["input_fingerprint"]),
           "{{CONFIG_HASH}}": c["config_hash"]}
    for k, v in rep.items():
        t = t.replace(k, v)
    if "{{" in t:
        raise ValueError("契约模板占位符未全部替换")
    views = "\n".join("| %s | %s | %s | %s |" % (v["id"], v["role"], v["source"], v.get("holdout_rule", "")) for v in c["views"])
    free = "\n".join("- %s：%s（理由：%s）" % (k, json.dumps(v.get("value"), ensure_ascii=False), v.get("reason", "")) for k, v in c["free_choices"].items())
    t += "\n\n## 附：机器登记摘要\n\n- 契约版本：%s\n- 静态段写入时间：%s\n- 静态段哈希：`%s`\n- 相机段哈希：`%s`\n\n| 视图 | 角色 | 来源 | 留出选择规则 |\n| --- | --- | --- | --- |\n%s\n\n自由选择：\n%s\n" % (
        c["contract_version"], c["created_at"], c["static_hash"], c.get("camera_hash") or "（相机未冻结）", views, free or "- 无")
    return t


def cmd_init(args):
    with open(args.spec, encoding="utf-8") as f:
        spec = json.load(f)
    asset = require_safe_name(spec["asset"])
    cj, cm = _paths(args.out)
    if os.path.exists(cj):
        print("契约已存在，不覆盖：%s" % cj)
        return 1
    if args.ledger and os.path.exists(args.ledger):
        with open(args.ledger, encoding="utf-8") as f:
            for line in f:
                if line.strip() and json.loads(line).get("op") in BUILD_OPS:
                    print("台账中已有建造记录，契约静态段必须早于任何建造记录写入。")
                    return 1
    base = os.path.dirname(os.path.abspath(args.spec))
    fps = []
    for v in spec["reference_views"]:
        p = v["file"] if os.path.isabs(v["file"]) else os.path.join(base, v["file"])
        fps.append({"name": os.path.basename(v["file"]), "view": v["id"], "sha256": sha256_file(p)})
    roles = {"建造", "留出", "仅局部", "待裁定"}
    views = []
    for v in spec["reference_views"]:
        require_safe_name(v["id"])
        if v["role"] not in roles:
            raise ValueError("视图角色须为 %s" % "、".join(sorted(roles)))
        views.append({"id": v["id"], "role": v["role"], "source": v.get("source", "用户提供"),
                      "generated": bool(v.get("generated", False)), "holdout_rule": v.get("holdout_rule", "")})
    cfg = load_config()
    c = {
        "contract_version": 1, "created_at": now_iso(), "asset": asset, "input_fingerprint": fps, "views": views,
        "metric_defs": METRIC_DEFS,
        "thresholds": _threshold_snapshot(cfg, spec.get("threshold_overrides")),
        "reliability_tiers": spec.get("reliability_tiers", {}),
        "free_choices": spec.get("free_choices", {}),
        "config_hash": config_hash(),
        "cameras": None, "camera_hash": None, "history": [],
    }
    c["static_hash"] = _static_hash(c)
    c["_spec_base"] = base
    c["_view_files"] = {v["id"]: v["file"] for v in spec["reference_views"]}
    atomic_write_json(cj, c)
    atomic_write_text(cm, _render_md(c))
    print(json.dumps({"contract": cj, "static_hash": c["static_hash"], "version": 1}, ensure_ascii=False))
    return 0


def _load(d):
    cj, _ = _paths(d)
    with open(cj, encoding="utf-8") as f:
        return json.load(f)


def verify(d, check_inputs=True):
    """校验契约。返回 (ok, 问题列表)。任一不一致即 CONTRACT_MISMATCH，不得继续评估（09 §4.5）。"""
    c = _load(d)
    problems = []
    if _static_hash(c) != c["static_hash"]:
        problems.append("静态段哈希不一致")
    if c.get("cameras") is not None and sha256_obj(c["cameras"]) != c.get("camera_hash"):
        problems.append("相机段哈希不一致")
    if c["config_hash"] != config_hash():
        problems.append("配置文件哈希与契约不一致（配置被改动）")
    if check_inputs:
        for fp in c["input_fingerprint"]:
            rel = c["_view_files"][fp["view"]]
            p = rel if os.path.isabs(rel) else os.path.join(c["_spec_base"], rel)
            if not os.path.exists(p) or sha256_file(p) != fp["sha256"]:
                problems.append("输入指纹不一致：%s" % fp["name"])
    return (not problems), problems


def cmd_verify(args):
    ok, problems = verify(args.contract)
    if ok:
        c = _load(args.contract)
        print(json.dumps({"status": "通过", "version": c["contract_version"], "static_hash": c["static_hash"],
                          "cameras_frozen": c.get("cameras") is not None}, ensure_ascii=False))
        return 0
    print("CONTRACT_MISMATCH: %s。%s" % ("；".join(problems), FAIL_CODES["CONTRACT_MISMATCH"]))
    return 1


def cmd_freeze(args):
    ok, problems = verify(args.contract)
    if not ok:
        print("CONTRACT_MISMATCH: %s" % "；".join(problems))
        return 1
    c = _load(args.contract)
    with open(args.cameras, encoding="utf-8") as f:
        cams = json.load(f)
    ids = {v["id"] for v in c["views"]}
    for vid, cam in cams.items():
        if vid not in ids:
            raise ValueError("相机对应的视图 %r 不在契约视图清单中" % vid)
        for k in ("camera", "score", "silhouette_iou", "disambiguation"):
            if k not in cam:
                raise ValueError("视图 %r 的配准输出缺少字段 %r" % (vid, k))
    if c.get("cameras") is not None:
        c["history"].append({"time": now_iso(), "event": "解冻并重新冻结相机", "reason": args.reason or "",
                             "old_camera_hash": c["camera_hash"]})
        if not args.reason:
            print("相机已冻结。解冻只限 09 §2.8 的三种情形，必须用 --reason 写明原因并走完解冻流程。")
            return 1
    for cam in cams.values():
        cam["frozen"] = True
    c["cameras"] = cams
    c["camera_hash"] = sha256_obj(cams)
    cj, cm = _paths(args.contract)
    atomic_write_json(cj, c)
    atomic_write_text(cm, _render_md(c))
    print(json.dumps({"camera_hash": c["camera_hash"], "views": sorted(cams)}, ensure_ascii=False))
    return 0


def _new_version(c, d, event):
    old = copy.deepcopy(c)
    cj, cm = _paths(d)
    atomic_write_json(os.path.join(d, "contract_v%d.json" % old["contract_version"]), _load(d))
    c["contract_version"] += 1
    c["history"].append(dict(event, time=now_iso(), old_static_hash=old["static_hash"]))
    c["static_hash"] = _static_hash(c)
    atomic_write_json(cj, c)
    atomic_write_text(cm, _render_md(c))


def cmd_tighten(args):
    ok, problems = verify(args.contract)
    if not ok:
        print("CONTRACT_MISMATCH: %s" % "；".join(problems))
        return 1
    c = _load(args.contract)
    if args.key not in c["thresholds"]:
        raise ValueError("未登记的门限 %r" % args.key)
    new = json.loads(args.value)
    old = c["thresholds"][args.key]["v"]
    if old is None:
        print("该门限尚未标定，用 calibrate 登记。")
        return 1
    if not _is_tighter(args.key, old, new) or new == old:
        print("拒绝：%r → %r 不是收紧。门限只许收紧，不得放宽或删除（09 §4.3）。" % (old, new))
        return 1
    c["thresholds"][args.key]["v"] = new
    _new_version(c, args.contract, {"event": "收紧门限", "key": args.key, "old": old, "new": new, "reason": args.reason})
    print(json.dumps({"version": c["contract_version"], "key": args.key, "old": old, "new": new,
                      "note": "所有闸口按新版本全部重验"}, ensure_ascii=False))
    return 0


def cmd_calibrate(args):
    ok, problems = verify(args.contract)
    if not ok:
        print("CONTRACT_MISMATCH: %s" % "；".join(problems))
        return 1
    c = _load(args.contract)
    if args.key not in c["thresholds"]:
        raise ValueError("未登记的门限 %r" % args.key)
    if c["thresholds"][args.key]["v"] is not None:
        print("拒绝：该门限已有值。已有门限只能用 tighten 收紧。")
        return 1
    if not os.path.exists(args.record) or os.path.getsize(args.record) == 0:
        raise ValueError("标定记录文件不存在或为空")
    c["thresholds"][args.key] = {"v": json.loads(args.value), "src": "标定记录 %s（sha256 %s）" % (os.path.basename(args.record), sha256_file(args.record)), "cls": "threshold"}
    _new_version(c, args.contract, {"event": "登记标定门限", "key": args.key, "new": c["thresholds"][args.key]["v"]})
    print(json.dumps({"version": c["contract_version"], "key": args.key, "value": c["thresholds"][args.key]["v"]}, ensure_ascii=False))
    return 0


def threshold(contract_dir, key):
    """供各检查脚本读取门限：一律从契约的门限快照读取，不直接读配置。"""
    return _load(contract_dir)["thresholds"][key]["v"]


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd")
    a = sub.add_parser("init"); a.add_argument("--spec", required=True); a.add_argument("--out", required=True); a.add_argument("--ledger")
    a = sub.add_parser("freeze-cameras"); a.add_argument("--contract", required=True); a.add_argument("--cameras", required=True); a.add_argument("--reason")
    a = sub.add_parser("verify"); a.add_argument("--contract", required=True)
    a = sub.add_parser("tighten"); a.add_argument("--contract", required=True); a.add_argument("--key", required=True); a.add_argument("--value", required=True); a.add_argument("--reason", required=True)
    a = sub.add_parser("calibrate"); a.add_argument("--contract", required=True); a.add_argument("--key", required=True); a.add_argument("--value", required=True); a.add_argument("--record", required=True)
    args = ap.parse_args(argv)
    fn = {"init": cmd_init, "freeze-cameras": cmd_freeze, "verify": cmd_verify, "tighten": cmd_tighten, "calibrate": cmd_calibrate}.get(args.cmd)
    if fn is None:
        ap.print_help()
        return 2
    try:
        return fn(args)
    except (ValueError, KeyError, OSError, json.JSONDecodeError) as e:
        print("INPUT_ERROR: %s" % e)
        return 2


if __name__ == "__main__":
    sys.exit(main())
