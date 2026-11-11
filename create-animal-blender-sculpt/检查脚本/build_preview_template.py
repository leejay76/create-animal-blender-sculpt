#!/usr/bin/env python3
"""由 preview_src/ 组装 skill 的 templates/preview_template.html（工作目录工具，不进 skill）。"""
import os, sys
here = os.path.dirname(os.path.abspath(__file__))
src = os.path.join(here, "preview_src")
out = os.path.abspath(os.path.join(here, "..", "..", "animal-blender-sculpt", "templates", "preview_template.html"))
rd = lambda n: open(os.path.join(src, n), encoding="utf-8").read()
html = rd("viewer.html")
lic = "three.js r160（MIT 许可），内联于本文件。许可全文：\n" + rd("three_LICENSE.txt").strip()
assert "-->" not in lic
parts = {"/*__THREE_LICENSE__*/": lic, "/*__CSS__*/": rd("viewer.css").strip(),
         "/*__THREE_BUNDLE__*/": rd("three_bundle.min.js").strip(), "/*__VIEWER_JS__*/": rd("viewer.js").strip()}
for k, v in parts.items():
    assert html.count(k) == 1, k
    assert "</script" not in v.lower() or k == "/*__THREE_LICENSE__*/", k
    html = html.replace(k, v)
assert html.count("/*__ASSET_DATA__*/") == 1, html.count("/*__ASSET_DATA__*/")
open(out, "w", encoding="utf-8").write(html)
print(out, len(html.encode("utf-8")))
