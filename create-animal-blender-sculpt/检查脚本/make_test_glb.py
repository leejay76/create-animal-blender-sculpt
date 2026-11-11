#!/usr/bin/env python3
"""生成合成测试 GLB（蒙皮盒体 + 两个独立构件 + 一个动画片段），仅用于在无头浏览器里测试预览器模板。"""
import json, struct, sys
import numpy as np

def cube(c, h):
    c = np.array(c, np.float32); h = np.array(h, np.float32)
    P, N, I = [], [], []
    for ax in range(3):
        for s in (-1, 1):
            n = np.zeros(3, np.float32); n[ax] = s
            u = np.zeros(3, np.float32); u[(ax + 1) % 3] = 1
            v = np.cross(n, u)
            b = len(P)
            for a, bb in ((-1, -1), (1, -1), (1, 1), (-1, 1)):
                P.append(c + h * (n + a * u + bb * v)); N.append(n)
            I += [b, b + 1, b + 2, b, b + 2, b + 3]
    return np.array(P, np.float32), np.array(N, np.float32), np.array(I, np.uint16)

def build(path):
    bin_ = bytearray(); views = []; acc = []
    def add(arr, ctype, typ, target=None, minmax=False):
        while len(bin_) % 4: bin_.append(0)
        off = len(bin_); raw = arr.tobytes(); bin_.extend(raw)
        v = {"buffer": 0, "byteOffset": off, "byteLength": len(raw)}
        if target: v["target"] = target
        views.append(v)
        a = {"bufferView": len(views) - 1, "componentType": ctype, "count": int(arr.shape[0]), "type": typ}
        if minmax: a["min"] = arr.min(0).tolist(); a["max"] = arr.max(0).tolist()
        acc.append(a); return len(acc) - 1
    meshes = []
    # 主体：沿 Z 的长盒，前半随 joint1
    P, N, I = cube((0, 0.5, 0), (0.3, 0.3, 1.0))
    J = np.zeros((len(P), 4), np.uint8); W = np.zeros((len(P), 4), np.float32)
    J[:, 0] = (P[:, 2] > 0).astype(np.uint8); W[:, 0] = 1
    prim = {"attributes": {"POSITION": add(P, 5126, "VEC3", 34962, True), "NORMAL": add(N, 5126, "VEC3", 34962),
                           "JOINTS_0": add(J, 5121, "VEC4", 34962), "WEIGHTS_0": add(W, 5126, "VEC4", 34962)},
            "indices": add(I, 5123, "SCALAR", 34963), "material": 0}
    meshes.append({"name": "Body", "primitives": [prim]})
    for name, c, h, m in (("Eye_L", (0.31, 0.6, 0.8), (0.03, 0.05, 0.05), 1), ("Horn_L", (0.15, 0.95, 0.7), (0.04, 0.15, 0.04), 2)):
        P, N, I = cube(c, h)
        meshes.append({"name": name, "primitives": [{"attributes": {"POSITION": add(P, 5126, "VEC3", 34962, True), "NORMAL": add(N, 5126, "VEC3", 34962)},
                                                      "indices": add(I, 5123, "SCALAR", 34963), "material": m}]})
    ibm = np.array([np.eye(4), np.eye(4)], np.float32); ibm[1, 3, 2] = 0.0
    ibm_a = add(ibm.reshape(2, 16), 5126, "MAT4")
    t = np.array([0, 0.5, 1.0], np.float32)
    q = np.array([[0, 0, 0, 1], [0, 0.2588, 0, 0.9659], [0, 0, 0, 1]], np.float32)
    ta = add(t, 5126, "SCALAR", None, True); qa = add(q, 5126, "VEC4")
    nodes = [{"name": "Armature", "children": [1]}, {"name": "DEF_spine", "children": [2]}, {"name": "DEF_neck"},
             {"name": "Body", "mesh": 0, "skin": 0}, {"name": "Eye_L", "mesh": 1}, {"name": "Horn_L", "mesh": 2}]
    g = {"asset": {"version": "2.0"}, "scene": 0, "scenes": [{"nodes": [0, 3, 4, 5]}], "nodes": nodes, "meshes": meshes,
         "materials": [{"name": "Skin", "pbrMetallicRoughness": {"baseColorFactor": [0.5, 0.4, 0.3, 1], "roughnessFactor": 0.7, "metallicFactor": 0}},
                       {"name": "Eye", "pbrMetallicRoughness": {"baseColorFactor": [0.05, 0.04, 0.03, 1], "roughnessFactor": 0.1, "metallicFactor": 0}},
                       {"name": "Horn", "pbrMetallicRoughness": {"baseColorFactor": [0.7, 0.65, 0.5, 1], "roughnessFactor": 0.5, "metallicFactor": 0}}],
         "skins": [{"joints": [1, 2], "inverseBindMatrices": ibm_a, "skeleton": 1}],
         "animations": [{"name": "idle_loop", "samplers": [{"input": ta, "output": qa, "interpolation": "LINEAR"}],
                         "channels": [{"sampler": 0, "target": {"node": 2, "path": "rotation"}}]}],
         "accessors": acc, "bufferViews": views, "buffers": [{"byteLength": len(bin_)}]}
    while len(bin_) % 4: bin_.append(0)
    g["buffers"][0]["byteLength"] = len(bin_)
    js = json.dumps(g).encode(); js += b" " * (-len(js) % 4)
    total = 12 + 8 + len(js) + 8 + len(bin_)
    with open(path, "wb") as f:
        f.write(struct.pack("<4sII", b"glTF", 2, total)); f.write(struct.pack("<I4s", len(js), b"JSON")); f.write(js)
        f.write(struct.pack("<I4s", len(bin_), b"BIN\x00")); f.write(bin_)
build(sys.argv[1])
