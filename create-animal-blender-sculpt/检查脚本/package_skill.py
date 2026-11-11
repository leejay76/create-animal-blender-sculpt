#!/usr/bin/env python3
"""打包 skill 为 .skill（zip，根目录为 skill 名），排除缓存与隐藏文件；输出清单与哈希。用法：package_skill.py SKILL_DIR OUT_FILE"""
import hashlib, json, os, sys, zipfile
src, out = os.path.abspath(sys.argv[1]), os.path.abspath(sys.argv[2])
name = os.path.basename(src)
items = []
for d, ds, fs in os.walk(src):
    ds[:] = sorted(x for x in ds if x != "__pycache__" and not x.startswith(".") and x != "__MACOSX")
    for f in sorted(fs):
        if f.startswith(".") or f.endswith((".pyc", ".pyo", ".tmp", ".bak", ".log", "~")): continue
        items.append(os.path.relpath(os.path.join(d, f), src))
os.makedirs(os.path.dirname(out), exist_ok=True)
with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
    for rel in sorted(items):
        zi = zipfile.ZipInfo(name + "/" + rel.replace(os.sep, "/"), date_time=(2026, 1, 1, 0, 0, 0))
        zi.compress_type = zipfile.ZIP_DEFLATED; zi.external_attr = 0o644 << 16
        z.writestr(zi, open(os.path.join(src, rel), "rb").read())
h = hashlib.sha256(open(out, "rb").read()).hexdigest()
print(json.dumps({"out": out, "files": len(items), "bytes": os.path.getsize(out), "sha256": h}, ensure_ascii=False))
