#!/usr/bin/env python3
"""abs_common.py —— 本 skill 全部脚本共用的基础设施（纯 Python + numpy，不依赖 Blender）。

提供：配置读取、检查器结构化输出（09 §7.6）、稳定失败码、安全标识校验与原子写入（09 §7.4）、
文件指纹、最小 PNG 读写（无第三方图像库时使用）。
依赖：Python >= 3.9，numpy。可在 Blender 自带 Python 或系统 Python 中运行。
"""
import hashlib
import json
import os
import re
import struct
import sys
import tempfile
import time
import zlib

import numpy as np

SKILL_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CONFIG_PATH = os.path.join(SKILL_ROOT, "config", "defaults.json")

# 状态与失败码（文本保持稳定，AI 依赖它判断原因；提示文本写明下一步动作）
PASS, FAIL, UNDECIDABLE = "通过", "不通过", "不可判断"
FAIL_CODES = {
    "CONTRACT_MISMATCH": "契约静态段哈希、相机段哈希或输入指纹不一致。下一步：停止评估，核对是否有人改动契约、配置或参考图；不得重写契约绕过。",
    "CAMERA_ADAPT_FAIL": "脚本投影与渲染工具像素差超过适配像素容差。下一步：修正坐标适配函数，全部配准与度量作废重做。",
    "CHECKER_UNCERTIFIED": "检查器未通过自证或自证记录缺失。下一步：运行 checker_selfproof.py；该项改用其他度量或多视角视觉审查。",
    "VIEW_AMBIGUOUS": "视图前后未定或无法消歧。下一步：用规格中的前后可辨特征核对；仍未定则该视图不用于前后依赖的部件。",
    "REGION_NOT_FOUND": "区域掩膜或构件清单项不存在。下一步：核对区域名与规格文件，不做静默替换。",
    "THRESHOLD_UNCALIBRATED": "门限未标定。下一步：按 09 §6.4 用对照样例标定并写入契约。",
    "INPUT_ERROR": "输入缺失或格式错误。下一步：核对参数与文件路径。",
    "UNSAFE_NAME": "名称不是安全标识（小写字母、数字、下划线）。下一步：改名后重试，脚本不做静默清洗。",
    "BELOW_THRESHOLD": "实测未达门限。下一步：按 09 §5.4 归因矩阵定位后修复，不得改门限。",
}

_cfg_cache = None


def load_config(path=None):
    """读取 config/defaults.json。path 为空时读 skill 内的默认文件。"""
    global _cfg_cache
    if path is None and _cfg_cache is not None:
        return _cfg_cache
    with open(path or CONFIG_PATH, encoding="utf-8") as f:
        cfg = json.load(f)
    if path is None:
        _cfg_cache = cfg
    return cfg


def P(section, key, cfg=None):
    """取配置值：P('metrology', 'prior_penalty')。缺失时抛 KeyError，不给默认值。"""
    cfg = cfg or load_config()
    item = cfg[section][key]
    return item["v"] if isinstance(item, dict) and "v" in item else item


def config_hash(path=None):
    return sha256_file(path or CONFIG_PATH)


def sha256_file(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def sha256_obj(obj):
    """对可 JSON 序列化对象求规范化哈希（键排序、紧凑分隔）。"""
    s = json.dumps(obj, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(s.encode("utf-8")).hexdigest()


_SAFE = re.compile(r"^[a-z0-9_]+$")


def require_safe_name(name):
    """名称必须是安全标识；不符合直接报错，不做静默清洗（09 §7.4）。"""
    if not isinstance(name, str) or not _SAFE.match(name):
        raise ValueError("UNSAFE_NAME: %r。%s" % (name, FAIL_CODES["UNSAFE_NAME"]))
    return name


def atomic_write_text(path, text):
    """原子替换写入：先写同目录临时文件再 os.replace。"""
    d = os.path.dirname(os.path.abspath(path))
    os.makedirs(d, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=".tmp_", dir=d)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(text)
        os.replace(tmp, path)
    finally:
        if os.path.exists(tmp):
            os.remove(tmp)


def atomic_write_json(path, obj):
    atomic_write_text(path, json.dumps(obj, ensure_ascii=False, indent=1))


def now_iso():
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


def checker_result(checker_id, status, measured=None, target=None, evidence=None, fail_code=None, note=""):
    """检查器结构化记录（09 §7.6）：检查器 ID、状态、实测、目标、证据引用、失败码。"""
    if status not in (PASS, FAIL, UNDECIDABLE):
        raise ValueError("状态必须是 通过/不通过/不可判断")
    if fail_code is not None and fail_code not in FAIL_CODES:
        raise ValueError("未登记的失败码 %r" % fail_code)
    rec = {
        "checker_id": checker_id,
        "status": status,
        "measured": measured,
        "target": target,
        "evidence": evidence or [],
        "fail_code": fail_code,
        "hint": FAIL_CODES.get(fail_code, "") if fail_code else "",
        "note": note,
        "time": now_iso(),
    }
    return rec


def log_line(rec):
    """同时输出一行可读日志。"""
    line = "[%s] %s 实测=%s 目标=%s%s" % (
        rec["checker_id"], rec["status"], _short(rec["measured"]), _short(rec["target"]),
        (" 失败码=" + rec["fail_code"]) if rec.get("fail_code") else "")
    print(line)
    return line


def _short(v):
    if isinstance(v, float):
        return "%.5g" % v
    s = json.dumps(v, ensure_ascii=False) if not isinstance(v, str) else v
    return s if len(s) <= 120 else s[:117] + "..."


def exit_code(records):
    """退出码约定：0 全部通过；1 存在不通过或不可判断；2 输入错误由调用方直接返回。"""
    return 0 if all(r["status"] == PASS for r in records) else 1


# ---------- 最小 PNG 读写（8/16 位，灰度、RGB、RGBA，非隔行） ----------

def read_png(path):
    """读 PNG 为 numpy 数组 (H, W) 或 (H, W, C)，dtype uint8 或 uint16。不支持隔行与调色板。"""
    with open(path, "rb") as f:
        data = f.read()
    if data[:8] != b"\x89PNG\r\n\x1a\n":
        raise ValueError("INPUT_ERROR: 不是 PNG 文件: %s" % path)
    pos, idat, hdr = 8, [], None
    while pos < len(data):
        (length,) = struct.unpack(">I", data[pos:pos + 4])
        ctype = data[pos + 4:pos + 8]
        body = data[pos + 8:pos + 8 + length]
        pos += 12 + length
        if ctype == b"IHDR":
            hdr = struct.unpack(">IIBBBBB", body)
        elif ctype == b"IDAT":
            idat.append(body)
        elif ctype == b"IEND":
            break
    if hdr is None:
        raise ValueError("INPUT_ERROR: PNG 缺少 IHDR")
    w, h, depth, ctype_, _, _, interlace = hdr
    if interlace != 0 or ctype_ == 3 or depth not in (8, 16):
        raise ValueError("INPUT_ERROR: 仅支持 8/16 位非隔行、非调色板 PNG")
    ch = {0: 1, 2: 3, 4: 2, 6: 4}[ctype_]
    bpp = ch * depth // 8
    raw = zlib.decompress(b"".join(idat))
    stride = w * bpp
    out = np.zeros((h, stride), np.uint8)
    prev = np.zeros(stride, np.int32)
    p = 0
    for y in range(h):
        ft = raw[p]
        line = np.frombuffer(raw, np.uint8, stride, p + 1).astype(np.int32)
        p += stride + 1
        if ft == 0:
            cur = line
        elif ft == 2:
            cur = (line + prev) & 255
        elif ft == 1:
            cur = line.copy()
            for i in range(bpp, stride):
                cur[i] = (cur[i] + cur[i - bpp]) & 255
        elif ft == 3:
            cur = line.copy()
            for i in range(stride):
                a = cur[i - bpp] if i >= bpp else 0
                cur[i] = (cur[i] + ((a + prev[i]) >> 1)) & 255
        elif ft == 4:
            cur = line.copy()
            for i in range(stride):
                a = cur[i - bpp] if i >= bpp else 0
                b = prev[i]
                c = prev[i - bpp] if i >= bpp else 0
                pa, pb, pc = abs(b - c), abs(a - c), abs(a + b - 2 * c)
                pr = a if (pa <= pb and pa <= pc) else (b if pb <= pc else c)
                cur[i] = (cur[i] + pr) & 255
        else:
            raise ValueError("INPUT_ERROR: 未知 PNG 滤波类型 %d" % ft)
        out[y] = cur
        prev = cur
    if depth == 16:
        arr = out.reshape(h, w, ch, 2).astype(np.uint16)
        arr = (arr[..., 0] << 8) | arr[..., 1]
    else:
        arr = out.reshape(h, w, ch)
    return arr[..., 0] if ch == 1 else arr


def write_png(path, arr):
    """写 PNG。arr: (H, W) 或 (H, W, 1/3/4)，uint8 或 uint16。"""
    a = np.asarray(arr)
    if a.ndim == 2:
        a = a[..., None]
    h, w, ch = a.shape
    if ch not in (1, 3, 4) or a.dtype not in (np.uint8, np.uint16):
        raise ValueError("INPUT_ERROR: write_png 仅支持 uint8/uint16 的 1、3、4 通道")
    depth = 8 if a.dtype == np.uint8 else 16
    if depth == 16:
        a = a.astype(">u2")
    raw = b"".join(b"\x00" + a[y].tobytes() for y in range(h))

    def chunk(t, b):
        return struct.pack(">I", len(b)) + t + b + struct.pack(">I", zlib.crc32(t + b) & 0xFFFFFFFF)

    ctype = {1: 0, 3: 2, 4: 6}[ch]
    png = b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, depth, ctype, 0, 0, 0)) \
        + chunk(b"IDAT", zlib.compress(raw, 6)) + chunk(b"IEND", b"")
    d = os.path.dirname(os.path.abspath(path))
    os.makedirs(d, exist_ok=True)
    with open(path, "wb") as f:
        f.write(png)


def read_image(path):
    """读图像为 float32 [0,1] 数组。支持 .npy 与 .png。其他格式须先在 Blender 中另存为 PNG。"""
    ext = os.path.splitext(path)[1].lower()
    if ext == ".npy":
        return np.load(path).astype(np.float32)
    if ext == ".png":
        a = read_png(path)
        return a.astype(np.float32) / (65535.0 if a.dtype == np.uint16 else 255.0)
    raise ValueError("INPUT_ERROR: 不支持的图像格式 %s（先转为 PNG 或 NPY）" % ext)


def mask_from_image(img, threshold=0.5):
    """由图像得到前景掩膜：有 alpha 用 alpha，否则用亮度；阈值固定（09 §1.4）。"""
    a = np.asarray(img)
    if a.ndim == 3 and a.shape[2] in (2, 4):
        m = a[..., -1]
    elif a.ndim == 3:
        m = a[..., :3].mean(axis=2)
    else:
        m = a
    return m > threshold


if __name__ == "__main__":
    # 环境自检的最小入口：打印配置哈希与失败码表
    try:
        print(json.dumps({"config_hash": config_hash(), "fail_codes": sorted(FAIL_CODES)}, ensure_ascii=False))
    except Exception as e:  # 配置缺失属输入错误
        print("INPUT_ERROR:", e)
        sys.exit(2)
