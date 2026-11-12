#!/usr/bin/env python3
"""gpu_setup.py —— 检测并启用 Cycles GPU、逐次渲染与烘焙前确认设备、验证 GPU 确实在工作、按规定顺序回退。

在 Blender 内运行（依赖 bpy）：
  blender --background [file.blend] --python gpu_setup.py -- [--report gpu_report.json] [--require-gpu]
或在其他脚本中：
  import gpu_setup; info = gpu_setup.configure(scene); gpu_setup.confirm_before(scene, "验收渲染")
适用版本：Blender 3.0 及以上（Cycles 设备接口为 compute_device_type / devices）。更早版本不适用。
设备与后端一律通过检测得到，不绑定任何硬件型号、路径或机器。
规则（细则见 references/gpu-plugins-environment.md）：
  - 凡可用 GPU 的环节都用 GPU；检测不到可用 GPU 时回退 CPU 并在报告中写明，不中止任务。
  - 回退只改变设备与耗时，质量参数（采样数、分辨率、细分级别、降噪设置）保持不变。
  - 实际使用 CPU 时不得声称使用了 GPU：报告以本脚本记录的实际设备为准。
运行验证范围见 references/blender-implementation.md §9；随版本变化的 API 用法已在函数内写成“先检测属性是否存在再使用”的形式。
"""
import json
import os
import shutil
import subprocess
import sys
import time

try:
    import bpy  # noqa: F401
    HAVE_BPY = True
except ImportError:  # 允许在无 Blender 的环境中导入以做静态检查与纯逻辑运行
    bpy = None
    HAVE_BPY = False

# 后端优先顺序：先用带硬件光追加速的后端，再用通用后端。实际可用集合由检测得到。
BACKEND_ORDER = ["OPTIX", "CUDA", "HIP", "METAL", "ONEAPI"]
VENDOR_OF_BACKEND = {"OPTIX": "nvidia", "CUDA": "nvidia", "HIP": "amd", "METAL": "apple", "ONEAPI": "intel"}
# 各厂商系统监控命令的候选（按检测到的厂商选择，再用 shutil.which 确认存在；都不存在时如实记录“无可用监控命令”）
MONITOR_CANDIDATES = {
    "nvidia": [["nvidia-smi", "--query-gpu=utilization.gpu,memory.used,memory.total", "--format=csv,noheader"]],
    "amd": [["rocm-smi", "--showuse", "--showmemuse"], ["amd-smi", "metric"], ["radeontop", "-d", "-", "-l", "1"]],
    "intel": [["xpu-smi", "stats", "-d", "0"], ["intel_gpu_top", "-J", "-s", "500", "-o", "-"]],
    "apple": [["powermetrics", "--samplers", "gpu_power", "-n", "1", "-i", "500"]],
}


def order_backends(available):
    """纯逻辑：把检测到的后端按优先顺序排序，未知后端排在已知后端之后（保留检测顺序）。"""
    known = [b for b in BACKEND_ORDER if b in available]
    unknown = [b for b in available if b not in BACKEND_ORDER and b not in ("NONE", "CPU")]
    return known + unknown


def pick_monitor(vendor, which=shutil.which):
    """纯逻辑：按厂商选择系统中存在的监控命令；找不到返回 None。"""
    for cmd in MONITOR_CANDIDATES.get(vendor, []):
        if which(cmd[0]):
            return cmd
    return None


def sample_gpu(vendor, timeout=5.0):
    """采样一次 GPU 利用率或显存占用。返回 {"cmd": [...], "output": 文本} 或 {"cmd": None, "note": 原因}。"""
    cmd = pick_monitor(vendor)
    if cmd is None:
        return {"cmd": None, "note": "未找到 %s 的系统监控命令；改用耗时对比与渲染日志作为证据" % (vendor or "未知厂商")}
    try:
        out = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
        return {"cmd": cmd, "returncode": out.returncode, "output": (out.stdout or out.stderr)[:2000]}
    except (OSError, subprocess.TimeoutExpired) as e:
        return {"cmd": cmd, "note": "监控命令执行失败: %s" % e}


def _cycles_prefs():
    addon = bpy.context.preferences.addons.get("cycles")
    if addon is None:
        raise RuntimeError("Cycles 插件未启用：在 偏好设置 → 插件 中启用 Cycles Render Engine 后重试")
    return addon.preferences


def detect():
    """检测 Blender 版本、可用后端与设备。不修改任何设置以外的状态（刷新设备列表除外）。"""
    info = {"blender_version": list(bpy.app.version), "blender_version_string": bpy.app.version_string,
            "backends": {}, "notes": []}
    if bpy.app.version < (3, 0, 0):
        info["notes"].append("Blender 版本低于 3.0，本脚本的设备接口不适用")
        return info
    prefs = _cycles_prefs()
    try:
        types = [t[0] for t in prefs.get_device_types(bpy.context)]
    except Exception as e:  # 接口在个别版本上的签名差异：改为从枚举定义读取
        info["notes"].append("get_device_types 调用失败（%s），改从属性枚举读取" % e)
        types = [i.identifier for i in prefs.bl_rna.properties["compute_device_type"].enum_items]
    prev = prefs.compute_device_type
    for b in order_backends(types):
        try:
            prefs.compute_device_type = b
        except TypeError:
            info["notes"].append("后端 %s 不被本构建支持" % b)
            continue
        if hasattr(prefs, "refresh_devices"):
            prefs.refresh_devices()
        else:
            prefs.get_devices()
        devs = [{"name": d.name, "type": d.type, "id": d.id} for d in prefs.devices if d.type == b]
        if devs:
            info["backends"][b] = devs
    try:
        prefs.compute_device_type = prev
    except TypeError:
        pass
    info["system_gpu_backend"] = getattr(bpy.context.preferences.system, "gpu_backend", None)
    return info


def enable_backend(backend, use_cpu_too=False):
    """选择计算后端、刷新设备列表、启用该后端的全部 GPU 设备。返回已启用设备列表。"""
    prefs = _cycles_prefs()
    prefs.compute_device_type = backend
    if hasattr(prefs, "refresh_devices"):
        prefs.refresh_devices()
    else:
        prefs.get_devices()
    enabled = []
    for d in prefs.devices:
        d.use = (d.type == backend) or (use_cpu_too and d.type == "CPU")
        if d.use:
            enabled.append({"name": d.name, "type": d.type})
    return enabled


def _set_denoiser(scene, backend, on_gpu):
    """降噪：优先使用 GPU 支持的降噪器；降噪输入通道取最保细节的设置。属性是否存在按版本检测。"""
    c = scene.cycles
    chosen = {}
    if not hasattr(c, "use_denoising"):
        return {"note": "本版本无 scene.cycles.use_denoising，按该版本文档设置降噪"}
    c.use_denoising = True
    options = [i.identifier for i in c.bl_rna.properties["denoiser"].enum_items]
    if on_gpu and backend == "OPTIX" and "OPTIX" in options:
        c.denoiser = "OPTIX"
    elif "OPENIMAGEDENOISE" in options:
        c.denoiser = "OPENIMAGEDENOISE"
    chosen["denoiser"] = c.denoiser
    if hasattr(c, "denoising_use_gpu"):  # 仅较新版本存在：OpenImageDenoise 在 GPU 上运行
        c.denoising_use_gpu = bool(on_gpu)
        chosen["denoising_use_gpu"] = c.denoising_use_gpu
    if hasattr(c, "denoising_input_passes"):
        c.denoising_input_passes = "RGB_ALBEDO_NORMAL"
        chosen["denoising_input_passes"] = c.denoising_input_passes
    if hasattr(c, "denoising_prefilter"):
        c.denoising_prefilter = "ACCURATE"
        chosen["denoising_prefilter"] = c.denoising_prefilter
    return chosen


def configure(scene=None, forbid_backends=()):
    """按优先顺序启用可用 GPU 后端并把场景的 Cycles 设备设为 GPU；全部不可用时回退 CPU。

    返回配置记录：实际后端、设备、降噪器、是否回退及原因。质量参数不在此函数中改动。
    """
    scene = scene or bpy.context.scene
    info = detect()
    rec = {"time": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), "detect": info, "backend": None, "devices": [],
           "scene_device": None, "fallback": None}
    scene.render.engine = "CYCLES"
    tried = []
    for b in order_backends(list(info["backends"])):
        if b in forbid_backends:
            continue
        try:
            devs = enable_backend(b)
        except Exception as e:  # 后端初始化失败：记录并换下一个后端
            tried.append({"backend": b, "error": str(e)})
            continue
        if devs:
            scene.cycles.device = "GPU"
            rec.update(backend=b, devices=devs, scene_device=scene.cycles.device)
            break
        tried.append({"backend": b, "error": "没有可启用的设备"})
    if rec["backend"] is None:
        scene.cycles.device = "CPU"
        rec["scene_device"] = "CPU"
        rec["fallback"] = {"to": "CPU", "reason": "未检测到可用 GPU 后端或全部初始化失败", "tried": tried,
                           "quality_parameters_changed": False}
    elif tried:
        rec["fallback"] = {"to": rec["backend"], "reason": "优先后端不可用，已换用其他后端", "tried": tried,
                           "quality_parameters_changed": False}
    rec["denoise"] = _set_denoiser(scene, rec["backend"], rec["scene_device"] == "GPU")
    rec["vendor"] = VENDOR_OF_BACKEND.get(rec["backend"])
    return rec


def confirm_before(scene, purpose, expect_gpu=True):
    """每次渲染或烘焙前显式确认设备设置，返回一条可写入台账的记录。expect_gpu 而实际不是 GPU 时如实标注。"""
    prefs = _cycles_prefs()
    used = [{"name": d.name, "type": d.type} for d in prefs.devices if d.use]
    actual = scene.cycles.device
    rec = {"purpose": purpose, "engine": scene.render.engine, "scene_device": actual,
           "compute_device_type": prefs.compute_device_type, "enabled_devices": used,
           "samples": scene.cycles.samples, "resolution": [scene.render.resolution_x, scene.render.resolution_y,
                                                           scene.render.resolution_percentage],
           "is_gpu": actual == "GPU" and any(d["type"] != "CPU" for d in used)}
    if expect_gpu and not rec["is_gpu"]:
        rec["warning"] = "本次 %s 实际使用 CPU。报告中写明回退原因与耗时变化，不得写成使用了 GPU。" % purpose
    return rec


def reduce_memory_without_quality_loss(scene):
    """显存不足时的第二步：只改不影响输出质量的设置。返回改动清单。禁止在此降低分辨率、采样数、细分级别。"""
    changed = {}
    r = scene.render
    c = scene.cycles
    if hasattr(c, "use_auto_tile"):
        c.use_auto_tile = True
        changed["use_auto_tile"] = True
    if hasattr(c, "tile_size"):
        c.tile_size = max(256, int(c.tile_size) // 2)
        changed["tile_size"] = c.tile_size
    if hasattr(r, "use_persistent_data"):
        r.use_persistent_data = False
        changed["use_persistent_data"] = False
    changed["manual_steps"] = [
        "把烘焙拆成多个 pass，或按对象、按 UV 区块分批烘焙后合并",
        "释放不需要的数据：清除未使用的数据块，关闭与本次渲染无关的集合",
        "重复件改用实例化（共享网格数据）",
        "关闭视口中不必要的高负载功能（材质预览、视口降噪、过高的视口细分级别不影响最终输出）",
    ]
    return changed


def timed_render(scene, filepath, purpose):
    """渲染一帧并计时，同时在渲染后采样一次 GPU 状态。返回记录。"""
    pre = confirm_before(scene, purpose)
    scene.render.filepath = filepath
    t0 = time.time()
    bpy.ops.render.render(write_still=True)
    dt = time.time() - t0
    return {"confirm": pre, "seconds": dt, "output": filepath, "exists": os.path.exists(bpy.path.abspath(filepath))}


def compare_gpu_cpu(scene, out_dir, purpose="设备耗时对比"):
    """条件允许时用相同质量参数对比 GPU 与 CPU 耗时，作为 GPU 确实在工作的证据之一。会渲染两次。"""
    os.makedirs(out_dir, exist_ok=True)
    rec = {"purpose": purpose}
    prev = scene.cycles.device
    scene.cycles.device = "GPU"
    rec["gpu"] = timed_render(scene, os.path.join(out_dir, "cmp_gpu.png"), purpose + "（GPU）")
    rec["gpu_sample_after"] = sample_gpu(VENDOR_OF_BACKEND.get(_cycles_prefs().compute_device_type))
    scene.cycles.device = "CPU"
    rec["cpu"] = timed_render(scene, os.path.join(out_dir, "cmp_cpu.png"), purpose + "（CPU）")
    scene.cycles.device = prev
    rec["speedup"] = rec["cpu"]["seconds"] / max(rec["gpu"]["seconds"], 1e-9)
    return rec


def main(argv):
    if not HAVE_BPY:
        print("本脚本须在 Blender 内运行：blender --background --python gpu_setup.py -- [--report F] [--require-gpu]")
        return 2
    args = argv[argv.index("--") + 1:] if "--" in argv else []
    report = None
    if "--report" in args:
        i = args.index("--report")
        if i + 1 >= len(args):
            print("INPUT_ERROR: --report 需要文件路径")
            return 2
        report = args[i + 1]
    rec = configure(bpy.context.scene)
    rec["monitor_sample"] = sample_gpu(rec.get("vendor"))
    txt = json.dumps(rec, ensure_ascii=False, indent=1)
    print(txt)
    if report:
        with open(report, "w", encoding="utf-8") as f:
            f.write(txt)
    if "--require-gpu" in args and rec["scene_device"] != "GPU":
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
