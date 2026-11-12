#!/usr/bin/env python3
"""env_check.py —— 环境自检命令：逐项列出依赖的可用性（细则 09 §7.7）。

缺少可选依赖时标“可选”并继续；缺少必需依赖时明确失败。
用法：
  python env_check.py                                   # 系统 Python 下：检查纯 Python 部分
  blender --background --python env_check.py            # Blender 内：另检查 bpy、Cycles、导入导出插件与 GPU
退出码：0 必需依赖齐全，1 缺少必需依赖。
"""
import importlib
import json
import os
import shutil
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)


def check():
    items = []

    def add(name, ok, required, detail=""):
        items.append({"item": name, "available": bool(ok), "required": bool(required), "detail": str(detail)})

    add("python>=3.9", sys.version_info >= (3, 9), True, sys.version.split()[0])
    try:
        import numpy
        add("numpy", True, True, numpy.__version__)
    except ImportError as e:
        add("numpy", False, True, e)
    for rel in ("config/defaults.json", "templates/acceptance_contract.md", "templates/preview_template.html",
                "templates/rig_templates.json", "templates/asset_spec.json", "templates/acceptance_report.md"):
        add("file:" + rel, os.path.exists(os.path.join(ROOT, rel)), True)
    try:
        with open(os.path.join(ROOT, "config", "defaults.json"), encoding="utf-8") as f:
            json.load(f)
        add("config 可解析", True, True)
    except (OSError, ValueError) as e:
        add("config 可解析", False, True, e)
    sys.path.insert(0, HERE)
    for mod in ("abs_common", "color_tools", "metrics_image", "metrics_mesh", "camera_registration", "contract", "ledger",
                "checker_selfproof", "offline_selftest", "consistency_check", "build_preview", "gen_math", "gen_parts",
                "ref_mask", "pattern_synth", "light_color_solve", "hair_synth", "spring_sim", "post_export"):
        try:
            importlib.import_module(mod)
            add("module:" + mod, True, True)
        except Exception as e:
            add("module:" + mod, False, True, e)
    try:
        import bpy
        add("bpy（Blender 内）", True, False, bpy.app.version_string)
        add("Blender>=3.0", bpy.app.version >= (3, 0, 0), True, bpy.app.version_string)
        add("Cycles 插件", "cycles" in bpy.context.preferences.addons, True)
        add("glTF 导出算子", hasattr(bpy.ops.export_scene, "gltf"), True)
        add("FBX 导出算子", hasattr(bpy.ops.export_scene, "fbx"), True)
        try:
            import gpu_setup
            info = gpu_setup.detect()
            add("GPU 后端", bool(info["backends"]), False, ", ".join(info["backends"]) or "未检测到，回退 CPU 并在报告中写明")
        except Exception as e:
            add("GPU 后端", False, False, e)
    except ImportError:
        add("bpy（Blender 内）", False, False, "当前不在 Blender 内：建模、渲染、烘焙、导出步骤不可执行，须如实写“未执行、未验证”")
    for tool in ("nvidia-smi", "rocm-smi", "amd-smi", "radeontop", "xpu-smi", "intel_gpu_top", "powermetrics"):
        add("GPU 监控命令:" + tool, shutil.which(tool) is not None, False)
    return items


def main():
    items = check()
    for it in items:
        tag = "可用" if it["available"] else ("缺失（必需）" if it["required"] else "缺失（可选）")
        print("%-44s %s  %s" % (it["item"], tag, it["detail"]))
    missing = [it["item"] for it in items if it["required"] and not it["available"]]
    if missing:
        print("缺少必需依赖：%s" % "、".join(missing))
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
