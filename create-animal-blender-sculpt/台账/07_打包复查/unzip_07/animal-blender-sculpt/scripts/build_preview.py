#!/usr/bin/env python3
"""build_preview.py —— 由固定模板生成单文件 Three.js 交互预览器 XX_preview.html（细则见 references/previewer.md）。

每个资产只注入数据（模型、部件名称表、参数表、环境与曝光设置）；模板本身不改，保证每个资产的预览器外观与交互一致。
纯 Python，不依赖 Blender。
用法：
  python build_preview.py --asset NAME --glb NAME_L1_engine.glb --parts parts.json --params params.json --out NAME_preview.html
        [--level L1] [--env env.json] [--parity parity.json]
parts.json：[{"node": glTF 节点名, "name_zh": 规范中文解剖术语, "group": "skin|eye|teeth|tongue|keratin|membrane|cover|prop", "order": 整数}]
params.json：{"dimensions": [{"key","label_zh","node","axis","min","max","value"}], "materials": [{"key","label_zh","material","property","min","max","value"}]}
env.json：{"exposure": 数值, "key_light": {"az","el","intensity"}}，与 Blender 评测渲染一致（细则 08 §5.5）。
parity.json：一致性对照的机位与光照（由 preview_parity.py spec 生成；Blender 对照渲染与预览器的“导出对照图”共用同一份）。
退出码：0 成功，1 模型体积超过内嵌上限（改内嵌交付级 L2 后重试），2 输入错误。
"""
import argparse
import base64
import json
import os
import sys

from abs_common import P, SKILL_ROOT, atomic_write_text, now_iso, require_safe_name, sha256_file

TEMPLATE = os.path.join(SKILL_ROOT, "templates", "preview_template.html")
MARK = "/*__ASSET_DATA__*/"
GROUPS = {"skin", "eye", "teeth", "tongue", "keratin", "membrane", "cover", "prop"}


def validate_parts(parts):
    if not isinstance(parts, list) or not parts:
        raise ValueError("parts.json 须为非空数组")
    seen = set()
    for p in parts:
        for k in ("node", "name_zh", "group", "order"):
            if k not in p:
                raise ValueError("部件条目缺少字段 %r: %r" % (k, p))
        if p["group"] not in GROUPS:
            raise ValueError("部件分组须为 %s" % "、".join(sorted(GROUPS)))
        if p["node"] in seen:
            raise ValueError("部件节点名重复: %r" % p["node"])
        seen.add(p["node"])
        if not any("一" <= ch <= "鿿" for ch in p["name_zh"]):
            raise ValueError("部件中文名须为中文解剖术语: %r" % p["name_zh"])
    if sum(1 for p in parts if p["group"] == "skin") != 1:
        raise ValueError("融合后的主体皮肤必须且只能登记为一个部件（group=skin）")
    return parts


def build(asset, glb_path, parts, params, out_path, level=None, env=None, parity=None):
    require_safe_name(asset)
    level = level or P("delivery", "preview_embed_level")
    size_mb = os.path.getsize(glb_path) / (1024.0 * 1024.0)
    limit = P("delivery", "preview_embed_max_mb")
    if size_mb > limit:
        return 1, "内嵌模型 %.1f MB 超过上限 %s MB：改为内嵌交付级 L2 后重试" % (size_mb, limit)
    with open(glb_path, "rb") as f:
        head = f.read(4)
        if head != b"glTF":
            raise ValueError("不是 glTF 二进制文件: %s" % glb_path)
        f.seek(0)
        b64 = base64.b64encode(f.read()).decode("ascii")
    with open(TEMPLATE, encoding="utf-8") as f:
        tpl = f.read()
    if tpl.count(MARK) != 1:
        raise ValueError("模板中的数据注入标记数量不是 1，模板可能被改动")
    data = {"asset": asset, "embedded_level": level, "glb_base64": b64, "glb_sha256": sha256_file(glb_path),
            "parts": validate_parts(parts), "params": params or {"dimensions": [], "materials": []},
            "env": env or {}, "parity": parity, "generated_at": now_iso(), "derived_notice": "预览器导出的文件是派生版本；.blend 是唯一源文件"}
    js = "window.__ASSET_DATA__ = " + json.dumps(data, ensure_ascii=False).replace("</", "<\\/") + ";"
    atomic_write_text(out_path, tpl.replace(MARK, js))
    return 0, out_path


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--asset", required=True); ap.add_argument("--glb", required=True); ap.add_argument("--parts", required=True)
    ap.add_argument("--params"); ap.add_argument("--env"); ap.add_argument("--out", required=True); ap.add_argument("--level"); ap.add_argument("--parity")
    args = ap.parse_args(argv)
    try:
        load = lambda p: json.load(open(p, encoding="utf-8")) if p else None
        rc, msg = build(args.asset, args.glb, load(args.parts), load(args.params), args.out, args.level, load(args.env), load(args.parity))
    except (ValueError, OSError, KeyError) as e:
        print("INPUT_ERROR: %s" % e)
        return 2
    print(msg)
    return rc


if __name__ == "__main__":
    sys.exit(main())
