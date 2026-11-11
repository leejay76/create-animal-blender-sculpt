#!/usr/bin/env python3
"""metrics_mesh.py —— 网格类度量（纯 numpy；输入为顶点数组 V (N,3) 与三角面数组 F (M,3)）。

包含：
  - mesh_health：水密、流形、退化面、重合顶点、连通分量（02 §16.1 体表水密、07 §4.2 网格健康）
  - section_loops / section_ar / section_area：截面、截面纵横比 AR（04 附录 A、V3）、截面面积（07 §6.9）
  - relief：地标显著性（04 §3.1 C-S1、V4）
  - superquadric_radius：截面形状指数（04 §3.9）
  - edge_stretch：边拉伸比（07 §6.9）
  - sample_surface：按面积采样表面点（配准用，09 §2.2）
  - mirror_pair_error：镜像顶点配对误差（07 §4.2）
  - root_anchor_ok：附件根部符号距离判据（02 §16.1 零悬空）
在 Blender 中用 bl_measure.mesh_arrays(obj) 取得 V、F 后调用；也可读取三角化的 OBJ。
"""
import sys

import numpy as np


def read_obj(path):
    """读取 OBJ（只取 v 与 f，多边形按扇形三角化）。"""
    vs, fs = [], []
    with open(path, encoding="utf-8", errors="replace") as f:
        for line in f:
            if line.startswith("v "):
                vs.append([float(x) for x in line.split()[1:4]])
            elif line.startswith("f "):
                idx = [int(tok.split("/")[0]) for tok in line.split()[1:]]
                idx = [i - 1 if i > 0 else len(vs) + i for i in idx]
                for k in range(1, len(idx) - 1):
                    fs.append([idx[0], idx[k], idx[k + 1]])
    if not vs or not fs:
        raise ValueError("INPUT_ERROR: OBJ 中没有顶点或面: %s" % path)
    return np.array(vs, dtype=np.float64), np.array(fs, dtype=np.int64)


def _edges(F):
    e = np.concatenate([F[:, [0, 1]], F[:, [1, 2]], F[:, [2, 0]]], axis=0)
    return e


def mesh_health(V, F, weld_tol=0.0, allowed_boundary_loops=0):
    """返回网格健康指标。水密判据：无边界边（登记开口除外）、无非流形边、无退化面、无重合顶点。"""
    V = np.asarray(V, dtype=np.float64); F = np.asarray(F, dtype=np.int64)
    e = _edges(F)
    und = np.sort(e, axis=1)
    uniq, counts = np.unique(und, axis=0, return_counts=True)
    boundary = int((counts == 1).sum())
    nonmanifold = int((counts > 2).sum())
    # 翻转法线：同一无向边被两个面以相同方向使用
    key = e[:, 0].astype(np.int64) * (len(V) + 1) + e[:, 1]
    _, dcounts = np.unique(key, return_counts=True)
    inconsistent = int((dcounts > 1).sum())
    a, b, c = V[F[:, 0]], V[F[:, 1]], V[F[:, 2]]
    area2 = np.linalg.norm(np.cross(b - a, c - a), axis=1)
    scale = max(float(np.ptp(V, axis=0).max()), 1e-12)
    degenerate = int((area2 < 1e-12 * scale * scale).sum())
    tol = weld_tol if weld_tol > 0 else 1e-9 * scale
    q = np.round(V / tol).astype(np.int64)
    dup = int(len(q) - len(np.unique(q, axis=0)))
    # 连通分量（并查集）
    parent = np.arange(len(V))

    def find(i):
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    for u, v in uniq:
        ru, rv = find(u), find(v)
        if ru != rv:
            parent[ru] = rv
    used = np.unique(F)
    comps = len({find(i) for i in used})
    vol = float(np.einsum("ij,ij->i", a, np.cross(b, c)).sum() / 6.0)
    return {
        "boundary_edges": boundary, "nonmanifold_edges": nonmanifold, "inconsistent_edges": inconsistent,
        "degenerate_faces": degenerate, "duplicate_vertices": dup, "components": comps,
        "signed_volume": vol,
        "watertight": bool(boundary == 0 and nonmanifold == 0 and degenerate == 0 and dup == 0 and inconsistent == 0)
        if allowed_boundary_loops == 0 else None,
    }


def section_loops(V, F, origin, normal):
    """平面与三角网格的截面，返回闭合折线列表（每条为 (K,3) 数组）。"""
    V = np.asarray(V, dtype=np.float64); F = np.asarray(F, dtype=np.int64)
    n = np.asarray(normal, dtype=np.float64); n = n / np.linalg.norm(n)
    d = (V - np.asarray(origin, dtype=np.float64)) @ n
    d = np.where(np.abs(d) < 1e-12, 1e-12, d)
    fd = d[F]
    cross = (fd.min(axis=1) < 0) & (fd.max(axis=1) > 0)
    segs = []
    for tri, td in zip(F[cross], fd[cross]):
        pts = []
        for i in range(3):
            a, b = tri[i], tri[(i + 1) % 3]
            da, db = td[i], td[(i + 1) % 3]
            if (da < 0) != (db < 0):
                t = da / (da - db)
                pts.append(((min(a, b), max(a, b)), V[a] + t * (V[b] - V[a])))
        if len(pts) == 2:
            segs.append(pts)
    # 以被切的边为键串接
    adj = {}
    for (ka, pa), (kb, pb) in segs:
        adj.setdefault(ka, []).append((kb, pa, pb))
        adj.setdefault(kb, []).append((ka, pb, pa))
    loops, seen = [], set()
    for start in list(adj):
        if start in seen:
            continue
        loop, cur, prev = [], start, None
        while cur not in seen:
            seen.add(cur)
            nxt = [x for x in adj[cur] if x[0] != prev] or adj[cur]
            k, p_here, _ = nxt[0]
            loop.append(p_here)
            prev, cur = cur, k
        if len(loop) >= 3:
            loops.append(np.array(loop))
    return loops


def _nearest_loop(loops, origin):
    return min(loops, key=lambda p: np.linalg.norm(p.mean(0) - np.asarray(origin, dtype=np.float64)))


def section_ar(V, F, origin, normal, lateral):
    """垂直于体轴或肢轴的截面纵横比 AR = 侧视厚度 / 正视宽度（与 04 §2 E3 的定义一致）。
    normal：体轴或肢轴方向；lateral：模型的左右方向（正视图中的宽度方向）。无截面返回 None。"""
    loops = section_loops(V, F, origin, normal)
    if not loops:
        return None
    n = np.asarray(normal, float); n = n / np.linalg.norm(n)
    w = np.asarray(lateral, float); w = w - np.dot(w, n) * n
    if np.linalg.norm(w) < 1e-9:
        raise ValueError("INPUT_ERROR: lateral 与 normal 平行")
    w = w / np.linalg.norm(w)
    t = np.cross(n, w)  # 截面内与左右方向垂直的方向，即侧视图中的厚度方向
    loop = _nearest_loop(loops, origin)  # 取最靠近轴线的环
    d = loop - np.asarray(origin, float)
    a, b = d @ t, d @ w
    return float((a.max() - a.min()) / max(b.max() - b.min(), 1e-12))


def section_area(V, F, origin, normal):
    """最靠近 origin 的截面环面积（用于截面面积比）。无截面返回 None。"""
    loops = section_loops(V, F, origin, normal)
    if not loops:
        return None
    loop = _nearest_loop(loops, origin)
    n = np.asarray(normal, float); n = n / np.linalg.norm(n)
    c = loop.mean(0)
    s = np.zeros(3)
    for i in range(len(loop)):
        s += np.cross(loop[i] - c, loop[(i + 1) % len(loop)] - c)
    return float(abs(s @ n) / 2.0)


def vertex_normals(V, F):
    V = np.asarray(V, dtype=np.float64)
    fn = np.cross(V[F[:, 1]] - V[F[:, 0]], V[F[:, 2]] - V[F[:, 0]])
    vn = np.zeros_like(V)
    for i in range(3):
        np.add.at(vn, F[:, i], fn)
    return vn / (np.linalg.norm(vn, axis=1, keepdims=True) + 1e-20)


def taubin_smooth(V, F, iterations, lamb=0.5, nu=0.5):
    """Taubin 平滑（λ 收缩与 μ 膨胀交替，μ = −(λ / (1 − ν·λ)) 的常用取法）。"""
    V = np.asarray(V, dtype=np.float64).copy()
    e = np.unique(np.sort(_edges(np.asarray(F)), axis=1), axis=0)
    deg = np.zeros(len(V))
    np.add.at(deg, e[:, 0], 1); np.add.at(deg, e[:, 1], 1)
    deg = np.maximum(deg, 1)[:, None]
    mu = -lamb / (1.0 - nu * lamb)
    for it in range(int(iterations)):
        s = np.zeros_like(V)
        np.add.at(s, e[:, 0], V[e[:, 1]]); np.add.at(s, e[:, 1], V[e[:, 0]])
        V = V + (lamb if it % 2 == 0 else mu) * (s / deg - V)
    return V


def relief(V, F, vert_idx, iters):
    """地标显著性：网格表面相对其平滑版本沿法线的带符号偏移；正为凸，负为凹。
    iters 须按网格密度标定，使平滑尺度约 0.05 L（04 §3.1）。返回 vert_idx 各顶点的偏移。"""
    V = np.asarray(V, dtype=np.float64)
    sm = taubin_smooth(V, F, iters)
    d = np.einsum("ij,ij->i", V - sm, vertex_normals(V, F))
    return d[np.asarray(vert_idx)]


def superquadric_radius(phi, W, H, eps):
    """超二次截面半径 R(φ)（04 §3.9）：ε = 1 为椭圆，ε < 1 趋方，ε > 1 趋菱。"""
    if eps <= 0 or W <= 0 or H <= 0:
        raise ValueError("INPUT_ERROR: W、H、eps 须为正")
    phi = np.asarray(phi, dtype=np.float64)
    return (np.abs(np.cos(phi) / W) ** (2.0 / eps) + np.abs(np.sin(phi) / H) ** (2.0 / eps)) ** (-eps / 2.0)


def edge_stretch(V_rest, V_posed, F):
    """边拉伸比 = 变形后 ÷ 静止边长，返回 (min, max, 每边比值数组)。"""
    e = np.unique(np.sort(_edges(np.asarray(F)), axis=1), axis=0)
    r0 = np.linalg.norm(np.asarray(V_rest)[e[:, 0]] - np.asarray(V_rest)[e[:, 1]], axis=1)
    r1 = np.linalg.norm(np.asarray(V_posed)[e[:, 0]] - np.asarray(V_posed)[e[:, 1]], axis=1)
    ratio = r1 / np.maximum(r0, 1e-20)
    return float(ratio.min()), float(ratio.max()), ratio


def sample_surface(V, F, n, seed=0):
    """按面积在三角面上均匀采样 n 个点（配准用模型剪影的点集）。"""
    V = np.asarray(V, dtype=np.float64); F = np.asarray(F, dtype=np.int64)
    a, b, c = V[F[:, 0]], V[F[:, 1]], V[F[:, 2]]
    area = 0.5 * np.linalg.norm(np.cross(b - a, c - a), axis=1)
    if area.sum() <= 0:
        raise ValueError("INPUT_ERROR: 网格面积为 0")
    rng = np.random.default_rng(seed)
    idx = rng.choice(len(F), size=int(n), p=area / area.sum())
    u, v = rng.random(int(n)), rng.random(int(n))
    flip = u + v > 1
    u[flip], v[flip] = 1 - u[flip], 1 - v[flip]
    return a[idx] + u[:, None] * (b[idx] - a[idx]) + v[:, None] * (c[idx] - a[idx])


def mirror_pair_error(V, axis=0):
    """镜像顶点配对误差：每个顶点到其镜像位置最近顶点的距离最大值（调用方除以体长后与门限比较）。"""
    V = np.asarray(V, dtype=np.float64)
    M = V.copy(); M[:, axis] *= -1
    worst = 0.0
    for i in range(0, len(M), 1024):
        d = np.linalg.norm(M[i:i + 1024, None, :] - V[None, :, :], axis=2).min(axis=1)
        worst = max(worst, float(d.max()))
    return worst



def root_anchor_ok(phi_host, delta_max):
    """零悬空判据（02 §16.1）：附件根部基准点相对宿主的有符号距离满足 −δ_max ≤ Φ_host ≤ 0。"""
    if delta_max <= 0:
        raise ValueError("INPUT_ERROR: delta_max 须为正")
    return bool(-delta_max <= phi_host <= 0.0)


def make_capsule(radius=0.2, half_len=0.5, seg=24, rings=8, axis=0):
    """生成水密胶囊体三角网格（对照样例与自测用）。返回 (V, F)。"""
    vs, fs = [], []
    lat = []
    for i in range(1, rings):
        th = np.pi / 2 * i / rings
        lat.append((np.cos(th) * radius, half_len + np.sin(th) * radius))
    prof = [(-half_len - radius, 0.0)] + [(-z, r) for r, z in reversed(lat)] + [(-half_len, radius), (half_len, radius)] \
        + [(z, r) for r, z in lat] + [(half_len + radius, 0.0)]
    vs.append([prof[0][0], 0, 0])
    for z, r in prof[1:-1]:
        for j in range(seg):
            a = 2 * np.pi * j / seg
            vs.append([z, r * np.cos(a), r * np.sin(a)])
    vs.append([prof[-1][0], 0, 0])
    nring = len(prof) - 2
    for j in range(seg):
        fs.append([0, 1 + (j + 1) % seg, 1 + j])
    for i in range(nring - 1):
        for j in range(seg):
            a, b = 1 + i * seg + j, 1 + i * seg + (j + 1) % seg
            c, d = a + seg, b + seg
            fs += [[a, b, d], [a, d, c]]
    last = len(vs) - 1
    base = 1 + (nring - 1) * seg
    for j in range(seg):
        fs.append([last, base + j, base + (j + 1) % seg])
    V = np.array(vs, dtype=np.float64)
    if axis != 0:
        V = np.roll(V, axis, axis=1)
    return V, np.array(fs, dtype=np.int64)


if __name__ == "__main__":
    if len(sys.argv) == 2:
        try:
            v, f = read_obj(sys.argv[1])
        except (ValueError, OSError) as e:
            print("INPUT_ERROR: %s" % e); sys.exit(2)
        import json
        print(json.dumps(mesh_health(v, f), ensure_ascii=False))
        sys.exit(0)
    print(__doc__)
    sys.exit(2)
