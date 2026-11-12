#!/usr/bin/env python3
"""gen_math.py —— 生成类脚本的纯数值内核（仅依赖 numpy，不依赖 Blender，可单独运行自检）。

Blender 侧生成脚本（bl_blockout、bl_fusion、bl_sculpt、bl_coverings、bl_rig、bl_anim、bl_materials、bl_lod）只做数据读写与算子调用，
几何与运动的计算全部在本文件，便于在没有 Blender 的环境里验证。所有输入来自资产规格文件，本文件不含任何资产的具体数值。
函数：
  sweep_rings / sweep_mesh        沿中心线按超二次截面生成扫掠体（阶段 S2 基础体块）
  falloff / landmark_displacement 以标志点为中心的位移场（一级形）；polyline_displacement 沿折线的沟或嵴（二级形）
  diffuse_direction_field         把少量导向向量扩散为全表面连续方向场（覆盖层方向场）
  poisson_points                  表面点阵（近似等间距），instance_matrices 由法线与方向场求实例变换（羽、鳞、卡片）
  card_strip                      毛发卡片条带顶点
  roll_from_bend / hinge_axis     由 bend_vec 求骨的 roll 参考向量与铰链转轴（07 §5.3）
  two_bone_ik / three_segment_leg 两段肢与三段腿的解析 IK；split_weights_along_bone 扭转骨权重拆分；quat_between 最小旋转
  gait_phase / foot_trajectory    步态相位与足端轨迹（07 §8.2–§8.3）
  merge_bone_weights              删减骨时把权重并入父骨并归一（交付级派生）
  texel_density                   纹素密度与均匀性
  pack_orm                        通道打包（R=遮蔽，G=粗糙度，B=金属度）
命令行：python gen_math.py selfcheck   退出码 0 通过，1 不通过
"""
import json
import math
import sys

import numpy as np

import metrics_mesh as mm


# ---------------- 扫掠体 ----------------

def _frames(centers, up_hint=(0.0, 0.0, 1.0)):
    """沿折线的平行输运标架：返回每站位的 (切向 t, 侧向 w, 背腹向 h)。"""
    C = np.asarray(centers, dtype=np.float64)
    if len(C) < 2:
        raise ValueError("INPUT_ERROR: 中心线至少 2 个站位")
    T = np.gradient(C, axis=0)
    n = np.linalg.norm(T, axis=1)
    if (n < 1e-12).any():
        raise ValueError("INPUT_ERROR: 中心线有重合站位")
    T /= n[:, None]
    up = np.asarray(up_hint, dtype=np.float64)
    h = up - np.dot(up, T[0]) * T[0]
    if np.linalg.norm(h) < 1e-6:  # 切向与上方向平行：换一个参考
        alt = np.array([0.0, 1.0, 0.0]) if abs(T[0][1]) < 0.9 else np.array([1.0, 0.0, 0.0])
        h = alt - np.dot(alt, T[0]) * T[0]
    h /= np.linalg.norm(h)
    W, H = [], []
    for i in range(len(C)):
        if i > 0:
            h = h - np.dot(h, T[i]) * T[i]
            h /= max(np.linalg.norm(h), 1e-12)
        w = np.cross(h, T[i])
        w /= max(np.linalg.norm(w), 1e-12)
        W.append(w); H.append(h.copy())
    return T, np.array(W), np.array(H)


def sweep_rings(stations, segments=24, up_hint=(0.0, 0.0, 1.0)):
    """stations：[{"center":[x,y,z], "half_width":侧向半宽, "half_height":背腹向半高, "eps":超二次指数（缺省 1）,
    "offset":[侧向偏移, 背腹向偏移]（缺省 0，用于截面不以中心线为心）}]。返回 (K, segments, 3) 的环顶点。"""
    if segments < 6:
        raise ValueError("INPUT_ERROR: segments 须不小于 6")
    C = [s["center"] for s in stations]
    T, W, H = _frames(C, up_hint)
    phi = np.linspace(0.0, 2.0 * math.pi, segments, endpoint=False)
    rings = []
    for s, c, w, h in zip(stations, np.asarray(C, dtype=np.float64), W, H):
        r = mm.superquadric_radius(phi, float(s["half_width"]), float(s["half_height"]), float(s.get("eps", 1.0)))
        off = s.get("offset", (0.0, 0.0))
        rings.append(c + off[0] * w + off[1] * h + (r * np.cos(phi))[:, None] * w + (r * np.sin(phi))[:, None] * h)
    return np.array(rings)


def sweep_mesh(stations, segments=24, up_hint=(0.0, 0.0, 1.0), cap=True):
    """扫掠体网格：返回 (V, quads, tris)。侧面为四边面；cap 为真时两端各加一个中心点做三角扇封口，结果水密。"""
    R = sweep_rings(stations, segments, up_hint)
    K, S = R.shape[0], R.shape[1]
    V = R.reshape(-1, 3)
    quads = []
    for k in range(K - 1):
        for j in range(S):
            a, b = k * S + j, k * S + (j + 1) % S
            quads.append((a, b, b + S, a + S))
    tris = []
    if cap:
        V = np.vstack([V, R[0].mean(axis=0), R[-1].mean(axis=0)])
        c0, c1 = K * S, K * S + 1
        for j in range(S):
            tris.append((c0, (j + 1) % S, j))
            tris.append((c1, (K - 1) * S + j, (K - 1) * S + (j + 1) % S))
    return V, np.array(quads, dtype=np.int64), np.array(tris, dtype=np.int64).reshape(-1, 3)


def triangulate(quads, tris):
    q = np.asarray(quads, dtype=np.int64).reshape(-1, 4)
    t = np.asarray(tris, dtype=np.int64).reshape(-1, 3)
    return np.vstack([q[:, [0, 1, 2]], q[:, [0, 2, 3]], t])


# ---------------- 位移场（程序化雕刻） ----------------

def falloff(d, radius, kind="smooth"):
    """衰减权重：d 为到中心的距离。smooth 为 smoothstep，sphere 为球形，linear 为线性；半径外为 0。"""
    if radius <= 0:
        raise ValueError("INPUT_ERROR: radius 须为正")
    x = np.clip(1.0 - np.asarray(d, dtype=np.float64) / radius, 0.0, 1.0)
    if kind == "smooth":
        return x * x * (3.0 - 2.0 * x)
    if kind == "sphere":
        return np.sqrt(np.clip(1.0 - (1.0 - x) ** 2, 0.0, 1.0))
    if kind == "linear":
        return x
    raise ValueError("INPUT_ERROR: 未知衰减类型 %r" % kind)


def landmark_displacement(V, N, center, radius, amount, kind="smooth", direction=None, mask=None):
    """以标志点为中心的位移：amount 为正向外（沿法线或 direction），为负向内。mask 为逐顶点 0–1 权重（限定作用范围）。
    返回 (新顶点, 逐顶点权重)。权重为 0 的顶点保持逐位不变，供修复局部性核验（09 §8.2）。"""
    V = np.asarray(V, dtype=np.float64)
    w = falloff(np.linalg.norm(V - np.asarray(center, dtype=np.float64), axis=1), radius, kind)
    if mask is not None:
        w = w * np.clip(np.asarray(mask, dtype=np.float64), 0.0, 1.0)
    D = np.asarray(N, dtype=np.float64) if direction is None else np.broadcast_to(np.asarray(direction, dtype=np.float64) / np.linalg.norm(direction), V.shape)
    out = V.copy()
    sel = w > 0
    out[sel] = V[sel] + (amount * w[sel])[:, None] * D[sel]
    return out, w


def _dist_to_polyline(V, pts):
    P = np.asarray(pts, dtype=np.float64)
    best = np.full(len(V), np.inf)
    for a, b in zip(P[:-1], P[1:]):
        ab = b - a
        t = np.clip(((V - a) @ ab) / max(float(ab @ ab), 1e-20), 0.0, 1.0)
        best = np.minimum(best, np.linalg.norm(V - (a + t[:, None] * ab), axis=1))
    return best


def polyline_displacement(V, N, polyline, width, amount, kind="smooth", mask=None):
    """沿折线的沟（amount < 0）或嵴（amount > 0）：皮褶、腱、肌间沟、血管。width 为半宽。"""
    V = np.asarray(V, dtype=np.float64)
    if len(polyline) < 2:
        raise ValueError("INPUT_ERROR: 折线至少 2 个点")
    w = falloff(_dist_to_polyline(V, polyline), width, kind)
    if mask is not None:
        w = w * np.clip(np.asarray(mask, dtype=np.float64), 0.0, 1.0)
    out = V.copy()
    sel = w > 0
    out[sel] = V[sel] + (amount * w[sel])[:, None] * np.asarray(N, dtype=np.float64)[sel]
    return out, w


# ---------------- 方向场 ----------------

def diffuse_direction_field(V, F, N, guides, iterations=200):
    """把导向向量扩散成全表面连续的切向方向场。guides：{顶点索引: [dx,dy,dz]}，作为固定约束。
    每次迭代取邻居平均、投影到切平面并归一。返回 (len(V), 3) 的单位切向量；孤立且无约束的分量返回零向量。"""
    V = np.asarray(V, dtype=np.float64); N = np.asarray(N, dtype=np.float64)
    if not guides:
        raise ValueError("INPUT_ERROR: 至少给出 1 个导向向量")
    e = np.unique(np.sort(mm._edges(np.asarray(F)), axis=1), axis=0)
    D = np.zeros_like(V)
    fixed = np.zeros(len(V), dtype=bool)
    for i, d in guides.items():
        d = np.asarray(d, dtype=np.float64)
        d = d - np.dot(d, N[int(i)]) * N[int(i)]
        if np.linalg.norm(d) < 1e-9:
            raise ValueError("INPUT_ERROR: 顶点 %s 的导向向量与法线平行" % i)
        D[int(i)] = d / np.linalg.norm(d); fixed[int(i)] = True
    G = D[fixed].copy()
    for _ in range(int(iterations)):
        acc = np.zeros_like(D)
        np.add.at(acc, e[:, 0], D[e[:, 1]]); np.add.at(acc, e[:, 1], D[e[:, 0]])
        acc -= (acc * N).sum(axis=1)[:, None] * N
        n = np.linalg.norm(acc, axis=1)
        ok = n > 1e-12
        D[ok] = acc[ok] / n[ok][:, None]
        D[fixed] = G
    return D


# ---------------- 实例化（羽、鳞、卡片） ----------------

def poisson_points(V, F, spacing, seed=0, oversample=6.0):
    """表面近似等间距点阵：先按面积过采样，再用网格哈希做最小间距筛选。返回 (点, 所在三角面索引)。"""
    if spacing <= 0:
        raise ValueError("INPUT_ERROR: spacing 须为正")
    V = np.asarray(V, dtype=np.float64); F = np.asarray(F, dtype=np.int64)
    a, b, c = V[F[:, 0]], V[F[:, 1]], V[F[:, 2]]
    area = 0.5 * np.linalg.norm(np.cross(b - a, c - a), axis=1)
    total = float(area.sum())
    n = int(max(8, oversample * total / (0.866 * spacing * spacing)))
    rng = np.random.default_rng(seed)
    fi = rng.choice(len(F), size=n, p=area / total)
    r1, r2 = np.sqrt(rng.random(n)), rng.random(n)
    P = (1 - r1)[:, None] * a[fi] + (r1 * (1 - r2))[:, None] * b[fi] + (r1 * r2)[:, None] * c[fi]
    grid, keep = {}, []
    inv = 1.0 / spacing
    for i, p in enumerate(P):
        k = tuple(np.floor(p * inv).astype(int))
        ok = True
        for dx in (-1, 0, 1):
            for dy in (-1, 0, 1):
                for dz in (-1, 0, 1):
                    for j in grid.get((k[0] + dx, k[1] + dy, k[2] + dz), ()):
                        if np.linalg.norm(P[j] - p) < spacing:
                            ok = False; break
                    if not ok: break
                if not ok: break
            if not ok: break
        if ok:
            grid.setdefault(k, []).append(i); keep.append(i)
    keep = np.array(keep, dtype=np.int64)
    return P[keep], fi[keep]


def instance_matrices(points, normals, directions, lift_deg=0.0, scale=1.0, embed=0.0, jitter_deg=0.0, seed=0):
    """每个实例的 4×4 世界矩阵。实例局部轴约定：+Y 为长轴（根到梢），+Z 为外表面法向，原点为根部。
    lift_deg：梢端相对表面的外翘仰角；embed：根部沿法线嵌入宿主的深度（正值向内，保证根部不悬空）；
    scale 可为标量或逐实例数组；jitter_deg：绕法线的随机偏转幅度（打破完全一致）。"""
    P = np.asarray(points, dtype=np.float64); N = np.asarray(normals, dtype=np.float64); D = np.asarray(directions, dtype=np.float64)
    n = len(P)
    S = np.broadcast_to(np.asarray(scale, dtype=np.float64), (n,)) if np.ndim(scale) else np.full(n, float(scale))
    rng = np.random.default_rng(seed)
    jit = np.radians(jitter_deg) * (rng.random(n) * 2.0 - 1.0) if jitter_deg else np.zeros(n)
    lift = math.radians(lift_deg)
    M = np.zeros((n, 4, 4))
    for i in range(n):
        z = N[i] / max(np.linalg.norm(N[i]), 1e-12)
        y = D[i] - np.dot(D[i], z) * z
        if np.linalg.norm(y) < 1e-9:
            raise ValueError("INPUT_ERROR: 第 %d 个实例的方向与法线平行或为零" % i)
        y /= np.linalg.norm(y)
        x = np.cross(y, z)
        if jit[i]:
            cj, sj = math.cos(jit[i]), math.sin(jit[i])
            x, y = cj * x + sj * y, cj * y - sj * x
        y2 = math.cos(lift) * y + math.sin(lift) * z   # 梢端外翘
        z2 = math.cos(lift) * z - math.sin(lift) * y
        M[i, :3, 0], M[i, :3, 1], M[i, :3, 2] = x * S[i], y2 * S[i], z2 * S[i]
        M[i, :3, 3] = P[i] - embed * z
        M[i, 3, 3] = 1.0
    return M


def card_strip(root, direction, normal, length, width, segments=4, lift_deg=20.0, droop=0.0, taper=0.6):
    """一条毛发卡片：从根部沿方向伸出，逐段按 droop（每段向表面回落的弧度）弯曲，宽度按 taper 收窄。
    返回 (顶点 (2*(segments+1), 3), 四边面, UV)。UV 的 V 方向由根 0 到梢 1。"""
    if segments < 1 or length <= 0 or width <= 0:
        raise ValueError("INPUT_ERROR: segments、length、width 须为正")
    z = np.asarray(normal, dtype=np.float64); z /= np.linalg.norm(z)
    y = np.asarray(direction, dtype=np.float64); y = y - np.dot(y, z) * z; y /= np.linalg.norm(y)
    x = np.cross(y, z)
    ang = math.radians(lift_deg)
    p = np.asarray(root, dtype=np.float64).copy()
    verts, uvs = [], []
    step = length / segments
    for k in range(segments + 1):
        t = k / segments
        hw = 0.5 * width * (1.0 - (1.0 - taper) * t)
        verts += [p - hw * x, p + hw * x]
        uvs += [(0.0, t), (1.0, t)]
        d = math.cos(ang) * y + math.sin(ang) * z
        p = p + step * d
        ang -= droop
    quads = [(2 * k, 2 * k + 1, 2 * k + 3, 2 * k + 2) for k in range(segments)]
    return np.array(verts), np.array(quads, dtype=np.int64), np.array(uvs)


# ---------------- 骨架 ----------------

def hinge_axis(head, tail, bend_vec):
    """铰链转轴 = 归一化（bend_vec × 骨轴）（07 §5.3 第 2 条）。bend_vec 与骨轴近乎平行时报错，不用相邻骨叉积代替。
    正负号约定：骨的局部 X 对齐此转轴，绕局部 X 的正向旋转使远端骨背离 bend_vec，屈曲（朝 bend_vec）为负向旋转；限位的换算见 limits_to_local。"""
    axis = np.asarray(tail, dtype=np.float64) - np.asarray(head, dtype=np.float64)
    L = np.linalg.norm(axis)
    if L < 1e-12:
        raise ValueError("INPUT_ERROR: 骨长为零")
    axis /= L
    b = np.asarray(bend_vec, dtype=np.float64)
    b = b - np.dot(b, axis) * axis
    if np.linalg.norm(b) < 1e-6:
        raise ValueError("INPUT_ERROR: bend_vec 与骨轴平行")
    b /= np.linalg.norm(b)
    h = np.cross(b, axis)
    return h / np.linalg.norm(h), b


def limits_to_local(limits):
    """把规格里的限位换算成骨的局部欧拉角区间（度）。铰链骨可用 "flex": [min, max]（屈曲为正：远端骨朝 bend_vec 摆动）填写；
    转轴 = bend_vec × 骨轴（07 §5.3）时，按右手定则屈曲是绕局部 X 的负向旋转，所以 flex [a, b] 换算为 x [−b, −a]。
    已直接给出 x、y、z 的项原样保留；同时给出 flex 与 x 时报错。"""
    out = {k: [float(v[0]), float(v[1])] for k, v in (limits or {}).items() if k in ("x", "y", "z")}
    if limits and "flex" in limits:
        if "x" in limits:
            raise ValueError("INPUT_ERROR: 限位不能同时给出 flex 与 x")
        a, b = float(limits["flex"][0]), float(limits["flex"][1])
        if a > b:
            raise ValueError("INPUT_ERROR: flex 区间须为 [min, max]")
        out["x"] = [-b, -a]
    return out


def roll_from_bend(head, tail, bend_vec):
    """返回 (骨的局部 X 轴应对齐的世界向量即铰链转轴, 正交化后的 bend_vec, 二者夹角与 90° 之差（度）)。"""
    h, b = hinge_axis(head, tail, bend_vec)
    err = abs(90.0 - math.degrees(math.acos(float(np.clip(np.dot(h, b), -1.0, 1.0)))))
    return h, b, err


def two_bone_ik(root, target, len_a, len_b, bend_dir):
    """两段肢解析 IK：返回 (中间关节位置, 实际末端位置, 是否被截断到可达范围)。bend_dir 指中间关节突出的方向。"""
    r = np.asarray(root, dtype=np.float64); t = np.asarray(target, dtype=np.float64)
    d = t - r
    dist = float(np.linalg.norm(d))
    if dist < 1e-12:
        raise ValueError("INPUT_ERROR: 目标与根重合")
    lo, hi = abs(len_a - len_b) + 1e-9, len_a + len_b - 1e-9
    clamped = not (lo <= dist <= hi)
    dc = min(max(dist, lo), hi)
    u = d / dist
    a = (len_a * len_a - len_b * len_b + dc * dc) / (2.0 * dc)
    hgt = math.sqrt(max(len_a * len_a - a * a, 0.0))
    b = np.asarray(bend_dir, dtype=np.float64)
    b = b - np.dot(b, u) * u
    if np.linalg.norm(b) < 1e-9:
        raise ValueError("INPUT_ERROR: bend_dir 与根到目标的连线平行")
    b /= np.linalg.norm(b)
    mid = r + a * u + hgt * b
    return mid, r + dc * u, clamped


def three_segment_leg(root, foot_target, len_a, len_b, len_c, distal_dir, bend_dir):
    """三段腿（大腿、小腿、跖或掌；趾行与蹄行动物的后肢与前肢远端）：远端段的朝向由足控制器给定（distal_dir：由飞节或腕指向球节或趾根的单位方向），
    先由足目标反推远端段的近端关节（飞节），再对前两段做解析 IK。这样不会出现三段链数值 IK 的翻转（07 §7.2）。
    返回 (膝或肘位置, 飞节或腕位置, 实际足端位置, 是否被截断)。"""
    d = np.asarray(distal_dir, dtype=np.float64)
    n = np.linalg.norm(d)
    if n < 1e-12:
        raise ValueError("INPUT_ERROR: distal_dir 为零向量")
    d = d / n
    hock_target = np.asarray(foot_target, dtype=np.float64) - len_c * d
    mid, hock, clamped = two_bone_ik(root, hock_target, len_a, len_b, bend_dir)
    return mid, hock, hock + len_c * d, clamped


def split_weights_along_bone(V, w, head, tail, segments):
    """扭转骨的权重拆分（07 §6.3）：把一根骨的权重 w 按顶点在骨轴上的投影位置分给 segments 根扭转段，相邻段之间线性过渡。
    返回 (顶点数, segments) 的权重，逐行之和等于 w。"""
    if segments < 2:
        raise ValueError("INPUT_ERROR: 扭转段数须不小于 2")
    V = np.asarray(V, dtype=np.float64); w = np.asarray(w, dtype=np.float64)
    axis = np.asarray(tail, dtype=np.float64) - np.asarray(head, dtype=np.float64)
    L2 = float(axis @ axis)
    if L2 < 1e-20:
        raise ValueError("INPUT_ERROR: 骨长为零")
    t = np.clip(((V - np.asarray(head, dtype=np.float64)) @ axis) / L2, 0.0, 1.0) * segments - 0.5   # 以各段中心为节点
    t = np.clip(t, 0.0, segments - 1.0)
    i0 = np.floor(t).astype(int)
    i1 = np.minimum(i0 + 1, segments - 1)
    f = t - i0
    out = np.zeros((len(V), segments))
    np.add.at(out, (np.arange(len(V)), i0), (1 - f) * w)
    np.add.at(out, (np.arange(len(V)), i1), f * w)
    return out


def quat_between(a, b):
    """把单位方向 a 转到 b 的最小旋转四元数 (w, x, y, z)。方向相反时取任一垂直轴转 180°。"""
    a = np.asarray(a, dtype=np.float64); b = np.asarray(b, dtype=np.float64)
    a = a / np.linalg.norm(a); b = b / np.linalg.norm(b)
    d = float(np.clip(np.dot(a, b), -1.0, 1.0))
    if d < -1.0 + 1e-10:
        ax = np.cross(a, [1.0, 0.0, 0.0])
        if np.linalg.norm(ax) < 1e-6:
            ax = np.cross(a, [0.0, 1.0, 0.0])
        ax /= np.linalg.norm(ax)
        return np.array([0.0, ax[0], ax[1], ax[2]])
    c = np.cross(a, b)
    q = np.array([1.0 + d, c[0], c[1], c[2]])
    return q / np.linalg.norm(q)


def quat_rotate(q, v):
    w, x, y, z = q
    u = np.array([x, y, z]); v = np.asarray(v, dtype=np.float64)
    return v + 2.0 * np.cross(u, np.cross(u, v) + w * v)


# ---------------- 步态 ----------------

def gait_phase(t, period, phase_offset):
    """某足在时刻 t 的归一化周期相位，范围 [0, 1)；相位 0 为该足触地时刻。phase_offset 为步态表中该足的落足相位（周期 = 1，
    即该足在 t = phase_offset × period 时触地；07 §8.2）。"""
    if period <= 0:
        raise ValueError("INPUT_ERROR: period 须为正")
    return ((t / period) - phase_offset) % 1.0


def foot_trajectory(phase, duty, stride, lift, forward=(0.0, -1.0, 0.0), up=(0.0, 0.0, 1.0)):
    """足端相对其中立触地点的位移。stride 为步幅（一个周期内身体前进的距离 = 速度 × 周期）；
    支撑相（phase < duty）：足相对身体匀速后移 duty × stride，高度为 0；摆动相：前移同样的距离并按正弦平方抬起，起止处竖直速度为 0。forward 为前进方向（缺省 −Y，与资产坐标约定一致）。
    根运动片段中身体前移由根骨承担，足在世界中的支撑相位置由调用方加上根位移后保持不动。"""
    if not (0.0 < duty < 1.0):
        raise ValueError("INPUT_ERROR: 占空比须在 (0, 1) 内")
    f = np.asarray(forward, dtype=np.float64); f /= np.linalg.norm(f)
    u = np.asarray(up, dtype=np.float64); u /= np.linalg.norm(u)
    phase = float(phase) % 1.0
    if phase < duty:
        s = phase / duty
        return (0.5 - s) * duty * stride * f
    s = (phase - duty) / (1.0 - duty)
    smooth = s * s * (3.0 - 2.0 * s)
    return (-0.5 + smooth) * duty * stride * f + lift * math.sin(math.pi * s) ** 2 * u


def stance_speed(stride, duty, period):
    """支撑相足相对身体的速度 = 身体前进速度（07 §8.3A）= 步幅 ÷ 周期（支撑相内足后移 duty × stride，历时 duty × period）。"""
    return stride / period


# ---------------- 交付级派生 ----------------

def merge_bone_weights(W, names, parent_of, remove):
    """删减骨：把 remove 中每根骨的权重并入其最近的保留祖先，再逐顶点归一。
    W：(顶点数, 骨数)；names：骨名列表；parent_of：{骨名: 父骨名或 None}。返回 (新权重, 保留骨名)。"""
    W = np.asarray(W, dtype=np.float64)
    idx = {n: i for i, n in enumerate(names)}
    rem = set(remove)
    unknown = rem - set(names)
    if unknown:
        raise ValueError("REGION_NOT_FOUND: 不存在的骨 %s" % sorted(unknown))
    out = W.copy()
    for n in names:
        if n in rem:
            p = parent_of.get(n)
            while p is not None and p in rem:
                p = parent_of.get(p)
            if p is None:
                raise ValueError("INPUT_ERROR: 骨 %r 没有可接收权重的保留祖先" % n)
            out[:, idx[p]] += out[:, idx[n]]
            out[:, idx[n]] = 0.0
    keep = [n for n in names if n not in rem]
    out = out[:, [idx[n] for n in keep]]
    s = out.sum(axis=1, keepdims=True)
    nz = s[:, 0] > 0
    out[nz] /= s[nz]
    return out, keep


def limit_influences(W, max_influences):
    """每顶点只保留最大的 max_influences 个权重并归一。"""
    W = np.asarray(W, dtype=np.float64).copy()
    if W.shape[1] > max_influences:
        order = np.argsort(-W, axis=1)[:, max_influences:]
        np.put_along_axis(W, order, 0.0, axis=1)
    s = W.sum(axis=1, keepdims=True)
    nz = s[:, 0] > 0
    W[nz] /= s[nz]
    return W


def vertex_components(n_vertices, edges):
    """顶点连通分量标签（并查集）。edges：(E, 2)。返回长度 n_vertices 的整数标签数组，标签从 0 连续编号。"""
    parent = np.arange(int(n_vertices), dtype=np.int64)

    def find(i):
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    for a, b in np.asarray(edges, dtype=np.int64).reshape(-1, 2):
        ra, rb = find(int(a)), find(int(b))
        if ra != rb:
            parent[max(ra, rb)] = min(ra, rb)
    roots = np.array([find(i) for i in range(int(n_vertices))], dtype=np.int64)
    _, labels = np.unique(roots, return_inverse=True)
    return labels


def unit_root_weights(labels, root_dist, sample_weights, max_influences):
    """覆盖层单元（每张卡片、每枚羽、每片鳞为一个连通分量）的整片同权重：每个单元取离宿主表面最近的顶点为根点，
    用根点处从宿主插值得到的权重（sample_weights 的对应行）作为整个单元的权重，限制影响数后归一（07 §6.6）。
    返回 (W (N, B), 每个单元的根点顶点索引)。"""
    labels = np.asarray(labels, dtype=np.int64); d = np.asarray(root_dist, dtype=np.float64)
    S = np.asarray(sample_weights, dtype=np.float64)
    order = np.lexsort((d, labels))
    first = np.r_[True, labels[order][1:] != labels[order][:-1]]
    roots = order[first]                               # 每个标签中距离最小的顶点
    Wu = limit_influences(S[roots], max_influences)
    return Wu[labels], roots


# ---------------- 沿站位的骨架图（顺肢体走向的重拓扑） ----------------

def _polyline_param(C):
    seg = np.linalg.norm(np.diff(C, axis=0), axis=1)
    return np.concatenate([[0.0], np.cumsum(seg)])


def _polyline_at(C, R, T, t):
    t = float(np.clip(t, 0.0, T[-1]))
    i = int(min(np.searchsorted(T, t, side="right") - 1, len(C) - 2))
    u = 0.0 if T[i + 1] == T[i] else (t - T[i]) / (T[i + 1] - T[i])
    return C[i] + u * (C[i + 1] - C[i]), R[i] + u * (R[i + 1] - R[i])


def station_graph(parts, joints=None, spacing_factor=1.5, mirror_axis=0, trim_factor=0.8):
    """把体块站位转成“骨架图”：顶点（截面中心）、等效半径、边、根顶点。每条边对应重拓扑网格上的一段管，环线垂直于管轴。
    parts：规格文件 blockout 段（[{"id","stations":[{"center","half_width","half_height"}…],"mirror"}]）；第一项为根部件（躯干）。
    沿每个部件的中心线按“间距 ≈ spacing_factor × 当地等效半径”重采样，使细分后的四边面接近正方形；
    joints：[{"name","center","half_width"}]，在离关节中心最近的部件中心线上于关节处及其两侧 half_width 处各放一个顶点（关节带内至少 3 圈环线）。
    其余部件按“端点离已放置图的距离从近到远”依次接入：端点连到最近的已放置顶点；接入端落在该顶点截面球（trim_factor × 半径）内的顶点先裁掉。
    返回 {"vertices","radii","edges","root","part_of"（每个顶点所属部件名）,"joint_vertices"（关节名 → 顶点索引）}。"""
    exp = []
    for p in parts:
        st = p["stations"]
        if len(st) < 2:
            raise ValueError("INPUT_ERROR: 部件 %r 的站位少于 2 个" % p.get("id"))
        C = np.array([s["center"] for s in st], dtype=np.float64)
        R = np.array([math.sqrt(float(s["half_width"]) * float(s["half_height"])) for s in st], dtype=np.float64)
        if (R <= 0).any():
            raise ValueError("INPUT_ERROR: 部件 %r 的站位半径须为正" % p.get("id"))
        if p.get("mirror"):
            Cm = C.copy(); Cm[:, mirror_axis] *= -1.0
            exp.append((p["id"] + "_l", C, R)); exp.append((p["id"] + "_r", Cm, R))
        else:
            exp.append((p["id"], C, R))
    # 关节归属：离关节中心最近的中心线
    jt = {i: [] for i in range(len(exp))}
    for j in (joints or []):
        c = np.asarray(j["center"], dtype=np.float64)
        best = None
        for i, (_n, C, R) in enumerate(exp):
            T = _polyline_param(C)
            for k in range(len(C) - 1):
                d = C[k + 1] - C[k]
                u = float(np.clip(np.dot(c - C[k], d) / max(np.dot(d, d), 1e-30), 0.0, 1.0))
                dist = float(np.linalg.norm(C[k] + u * d - c))
                if best is None or dist < best[0]:
                    best = (dist, i, T[k] + u * (T[k + 1] - T[k]))
        jt[best[1]].append((j["name"], best[2], float(j["half_width"])))
    polys = []
    for i, (name, C, R) in enumerate(exp):
        T = _polyline_param(C)
        ts, t = [0.0], 0.0
        while True:
            _c, r = _polyline_at(C, R, T, t)
            t += spacing_factor * r
            if t >= T[-1] - 0.5 * spacing_factor * r:
                break
            ts.append(t)
        ts.append(float(T[-1]))
        marks = {}
        for jn, tj, hw in jt[i]:
            band = [float(np.clip(tj + k * hw, 0.0, T[-1])) for k in (-1, 0, 1)]
            ts = [x for x in ts if not (band[0] - 0.5 * hw < x < band[2] + 0.5 * hw) or x in (0.0, float(T[-1]))]
            ts += band
            marks[jn] = band[1]
        ts = sorted(set(round(x, 12) for x in ts))
        # 去掉过近的相邻点（保留端点与关节点）
        keep = [ts[0]]
        for x in ts[1:]:
            _c, r = _polyline_at(C, R, T, x)
            is_mark = any(abs(x - m) < 1e-9 or abs(abs(x - m) - hw) < 1e-9 for (jn, m, hw) in [(a, b, c2) for (a, b, c2) in jt[i]])
            if x - keep[-1] < 0.25 * r and not is_mark and x != ts[-1]:
                continue
            if x - keep[-1] < 1e-9:
                continue
            keep.append(x)
        P = np.array([_polyline_at(C, R, T, x)[0] for x in keep]); Rr = np.array([_polyline_at(C, R, T, x)[1] for x in keep])
        polys.append((name, P, Rr, {jn: int(np.argmin(np.abs(np.array(keep) - m))) for jn, m in marks.items()}))
    V, Rad, E, part_of, jv = [], [], [], [], {}

    def place(idx, attach=None):
        name, P, Rr, marks = polys[idx]
        if attach is not None:
            # 接入端落在目标顶点的截面球内的那些顶点会与目标的管壁重叠：从接入端起裁掉（至少保留 1 个），再把剩余的首个顶点连到目标
            end, target = attach
            order = list(range(len(P))) if end == 0 else list(range(len(P) - 1, -1, -1))
            tc, tr = np.array(V[target]), Rad[target]
            while len(order) > 1 and np.linalg.norm(P[order[0]] - tc) < trim_factor * tr:
                order.pop(0)
            sel = sorted(order)
            remap = {old: new for new, old in enumerate(sel)}
            marks = {jn: remap[k] for jn, k in marks.items() if k in remap}
            P, Rr = P[sel], Rr[sel]
        base = len(V)
        for k in range(len(P)):
            V.append(P[k]); Rad.append(float(Rr[k])); part_of.append(name)
            if k:
                E.append((base + k - 1, base + k))
        for jn, k in marks.items():
            jv[jn] = base + k
        if attach is not None:
            end, target = attach
            E.append((base + (0 if end == 0 else len(P) - 1), target))

    place(0)
    todo = list(range(1, len(polys)))
    while todo:
        best = None
        A = np.array(V)
        for idx in todo:
            _n, P, _r, _m = polys[idx]
            for end in (0, 1):
                d = np.linalg.norm(A - P[0 if end == 0 else -1], axis=1)
                k = int(np.argmin(d))
                if best is None or d[k] < best[0]:
                    best = (float(d[k]), idx, end, k)
        place(best[1], (best[2], best[3]))
        todo.remove(best[1])
    return {"vertices": np.array(V), "radii": np.array(Rad), "edges": np.array(E, dtype=np.int64), "root": 0, "part_of": part_of, "joint_vertices": jv}


# ---------------- UV 缝线：按骨链分片与沿隐蔽侧的纵向切线 ----------------

def face_chart_labels(faces, W, chart_of_column, min_faces=8, smooth_iterations=2):
    """把每个面归到一个分片：面内各顶点的权重按分片求和后取最大者。faces：每个面的顶点索引列表；W：(N, B) 顶点权重；
    chart_of_column：长度 B 的分片编号。随后做多数滤波去掉锯齿，并把面数少于 min_faces 的连通小块、以及同一分片里除最大一块以外的其余连通块并入相邻面最多的分片（每个分片是一块连通的面）。返回每个面的分片编号。"""
    W = np.asarray(W, dtype=np.float64); cc = np.asarray(chart_of_column, dtype=np.int64)
    nc = int(cc.max()) + 1
    Wc = np.zeros((W.shape[0], nc))
    for j in range(W.shape[1]):
        Wc[:, cc[j]] += W[:, j]
    lab = np.array([int(np.argmax(Wc[list(f)].sum(axis=0))) for f in faces], dtype=np.int64)
    em = {}
    for fi, f in enumerate(faces):
        f = list(f)
        for a, b in zip(f, f[1:] + f[:1]):
            em.setdefault((min(a, b), max(a, b)), []).append(fi)
    nb = [[] for _ in faces]
    for fl in em.values():
        if len(fl) == 2:
            nb[fl[0]].append(fl[1]); nb[fl[1]].append(fl[0])
    for _ in range(int(smooth_iterations)):
        new = lab.copy()
        for fi, ns in enumerate(nb):
            if len(ns) >= 3:
                cnt = np.bincount(lab[ns], minlength=nc)
                k = int(np.argmax(cnt))
                if k != lab[fi] and cnt[k] * 2 > len(ns) and cnt[lab[fi]] <= 1:
                    new[fi] = k
        lab = new
    for _ in range(6):                                  # 小连通块并入邻居；每个分片只留面数最多的一块
        seen = np.full(len(faces), -1, dtype=np.int64); comps = []
        for f0 in range(len(faces)):
            if seen[f0] >= 0:
                continue
            stack, comp = [f0], []
            seen[f0] = len(comps)
            while stack:
                x = stack.pop(); comp.append(x)
                for y in nb[x]:
                    if seen[y] < 0 and lab[y] == lab[x]:
                        seen[y] = len(comps); stack.append(y)
            comps.append(comp)
        changed = False
        biggest = {}
        for comp in comps:
            k = int(lab[comp[0]])
            biggest[k] = max(biggest.get(k, 0), len(comp))
        for comp in comps:
            if len(comp) < min_faces or len(comp) < biggest[int(lab[comp[0]])]:
                around = [lab[y] for x in comp for y in nb[x] if seen[y] != seen[comp[0]]]
                if around:
                    lab[comp] = int(np.argmax(np.bincount(around, minlength=nc))); changed = True
        if not changed:
            break
    return lab


def chart_boundary_edges(faces, labels):
    """分片之间的边界边（两侧面的分片不同）。返回 [(a, b)…]，a < b。"""
    em = {}
    for fi, f in enumerate(faces):
        f = list(f)
        for a, b in zip(f, f[1:] + f[:1]):
            em.setdefault((min(a, b), max(a, b)), []).append(fi)
    return sorted(k for k, fl in em.items() if len(fl) == 2 and labels[fl[0]] != labels[fl[1]])


def polyline_project(P, C):
    """点集 P 到折线 C 的最近点：返回 (沿折线的弧长参数 t, 由最近点指向 P 的径向向量)。"""
    P = np.asarray(P, dtype=np.float64); C = np.asarray(C, dtype=np.float64)
    T = _polyline_param(C)
    best_d = np.full(len(P), np.inf); best_t = np.zeros(len(P)); best_r = np.zeros((len(P), 3))
    for k in range(len(C) - 1):
        d = C[k + 1] - C[k]
        u = np.clip(((P - C[k]) @ d) / max(float(d @ d), 1e-30), 0.0, 1.0)
        q = C[k] + u[:, None] * d
        dist = np.linalg.norm(P - q, axis=1)
        m = dist < best_d
        best_d[m] = dist[m]; best_t[m] = T[k] + u[m] * (T[k + 1] - T[k]); best_r[m] = (P - q)[m]
    return best_t, best_r


def hidden_side_path(V, edges, vertex_mask, axis_polyline, hidden_dir, boundary_vertices=None, side_weight=4.0):
    """沿隐蔽侧的纵向切线：在 vertex_mask 标出的分片顶点内，用带权最短路从分片近端走到远端。
    边的代价 = 长度 × (1 + side_weight × 偏离隐蔽方向的程度)，偏离程度 = 1 − cos(径向, hidden_dir)。
    起点：boundary_vertices（与相邻分片的边界上的顶点）中靠近端的那些；没有边界时取近端隐蔽侧的顶点。终点：远端隐蔽侧的顶点。
    返回 {"path": 顶点序列, "edges": [(a, b)…], "length", "mean_deviation"}；走不通时 path 为空。"""
    import heapq
    V = np.asarray(V, dtype=np.float64); mask = np.asarray(vertex_mask, dtype=bool)
    idx = np.where(mask)[0]
    if len(idx) < 2:
        return {"path": [], "edges": [], "length": 0.0, "mean_deviation": None}
    h = np.asarray(hidden_dir, dtype=np.float64); h = h / np.linalg.norm(h)
    t, r = polyline_project(V[idx], axis_polyline)
    rn = np.linalg.norm(r, axis=1)
    dev = np.ones(len(V)); dev[idx] = 1.0 - (r @ h) / np.maximum(rn, 1e-12)
    tt = np.zeros(len(V)); tt[idx] = t
    span = max(float(t.max() - t.min()), 1e-12)
    far = idx[np.argmin(dev[idx] - 2.0 * (t - t.min()) / span)]            # 远端且在隐蔽侧
    if boundary_vertices is not None and len(boundary_vertices):
        bv = np.array([b for b in boundary_vertices if mask[b]], dtype=np.int64)
        near = bv[tt[bv] <= t.min() + 0.35 * span] if len(bv) else bv
        if len(near) == 0:
            near = bv
    else:
        near = np.array([idx[np.argmin(dev[idx] + 2.0 * (t - t.min()) / span)]])
    if len(near) == 0:
        return {"path": [], "edges": [], "length": 0.0, "mean_deviation": None}
    adj = {}
    for a, b in np.asarray(edges, dtype=np.int64).reshape(-1, 2):
        if mask[a] and mask[b]:
            w = float(np.linalg.norm(V[a] - V[b])) * (1.0 + side_weight * 0.5 * (dev[a] + dev[b]))
            adj.setdefault(int(a), []).append((int(b), w)); adj.setdefault(int(b), []).append((int(a), w))
    mean_e = float(np.mean([w for l in adj.values() for _b, w in l])) if adj else 0.0
    dist = {int(s): side_weight * float(dev[s]) * mean_e for s in near}
    prev = {}
    heap = [(d, s) for s, d in dist.items()]
    heapq.heapify(heap)
    done = set()
    while heap:
        d, x = heapq.heappop(heap)
        if x in done:
            continue
        done.add(x)
        if x == int(far):
            break
        for y, w in adj.get(x, ()):
            nd = d + w
            if nd < dist.get(y, np.inf):
                dist[y] = nd; prev[y] = x; heapq.heappush(heap, (nd, y))
    if int(far) not in done:
        return {"path": [], "edges": [], "length": 0.0, "mean_deviation": None}
    path = [int(far)]
    while path[-1] in prev:
        path.append(prev[path[-1]])
    path.reverse()
    es = [(min(a, b), max(a, b)) for a, b in zip(path, path[1:])]
    return {"path": path, "edges": es, "length": float(sum(np.linalg.norm(V[a] - V[b]) for a, b in es)), "mean_deviation": float(np.mean(dev[path]))}


# ---------------- UV 与贴图 ----------------

def texel_density(V, F, UV_per_corner, texture_px):
    """逐三角面纹素密度（纹素 ÷ 世界长度）= sqrt(UV 面积 ÷ 世界面积) × 贴图边长。UV_per_corner：(三角面数, 3, 2)。
    返回 {"per_face", "median", "rel_spread"（(P95 − P5) ÷ 中位数，按面数）, "rel_spread_area"（同一跨度，按三维面积加权）, "zero_uv_faces"}。"""
    V = np.asarray(V, dtype=np.float64); F = np.asarray(F, dtype=np.int64); UV = np.asarray(UV_per_corner, dtype=np.float64)
    a, b, c = V[F[:, 0]], V[F[:, 1]], V[F[:, 2]]
    aw = 0.5 * np.linalg.norm(np.cross(b - a, c - a), axis=1)
    e1, e2 = UV[:, 1] - UV[:, 0], UV[:, 2] - UV[:, 0]
    au = 0.5 * np.abs(e1[:, 0] * e2[:, 1] - e1[:, 1] * e2[:, 0])
    ok = (aw > 1e-20) & (au > 1e-20)
    d = np.zeros(len(F))
    d[ok] = np.sqrt(au[ok] / aw[ok]) * float(texture_px)
    if not ok.any():
        raise ValueError("INPUT_ERROR: 没有有效的 UV 面积")
    med = float(np.median(d[ok]))
    order = np.argsort(d[ok])
    cw = np.cumsum(aw[ok][order]) / aw[ok].sum()                       # 按三维面积加权的分位数
    q = lambda x: float(d[ok][order][min(int(np.searchsorted(cw, x)), len(order) - 1)])
    return {"per_face": d, "median": med, "rel_spread": float((np.percentile(d[ok], 95) - np.percentile(d[ok], 5)) / med),
            "rel_spread_area": float((q(0.95) - q(0.05)) / q(0.5)), "zero_uv_faces": int((~ok).sum())}


def pack_orm(occlusion, roughness, metallic):
    """通道打包为 glTF 约定：R = 遮蔽，G = 粗糙度，B = 金属度。输入为同尺寸的 0–1 单通道数组。"""
    o, r, m = (np.asarray(x, dtype=np.float64) for x in (occlusion, roughness, metallic))
    if not (o.shape == r.shape == m.shape) or o.ndim != 2:
        raise ValueError("INPUT_ERROR: 三张图须为同尺寸的二维数组")
    return np.clip(np.stack([o, r, m], axis=-1), 0.0, 1.0)


# ---------------- 自检 ----------------

def selfcheck():
    res = {}
    st = [{"center": [0, y, 1.0], "half_width": 0.2 + 0.05 * math.sin(i), "half_height": 0.3, "eps": 0.9} for i, y in enumerate(np.linspace(0, -2, 9))]
    V, Q, T = sweep_mesh(st, 24)
    h = mm.mesh_health(V, triangulate(Q, T))
    res["sweep_watertight"] = bool(h["watertight"] and h["components"] == 1 and h["signed_volume"] > 0)
    ar = mm.section_ar(V, triangulate(Q, T), [0, -1.0, 1.0], [0, -1, 0], [1, 0, 0])
    res["sweep_section_ar"] = bool(abs(ar - 0.3 / (0.2 + 0.05 * math.sin(4))) < 0.03)
    N = mm.vertex_normals(V, triangulate(Q, T))
    V2, w = landmark_displacement(V, N, V[30], 0.3, 0.05)
    res["displace_local"] = bool(np.array_equal(V2[w == 0], V[w == 0]) and np.abs(V2 - V).max() <= 0.05 + 1e-12 and (w > 0).sum() > 3)
    V3, w3 = polyline_displacement(V, N, [[0.25, 0, 1.0], [0.25, -2, 1.0]], 0.08, -0.02)
    res["groove_local"] = bool(np.array_equal(V3[w3 == 0], V[w3 == 0]) and (w3 > 0).any())
    D = diffuse_direction_field(V, triangulate(Q, T), N, {0: [0, -1, 0], len(V) - 3: [0, -1, 0]}, 300)
    nz = np.linalg.norm(D, axis=1) > 0.5
    res["field_tangent_unit"] = bool(nz.mean() > 0.99 and np.abs((D[nz] * N[nz]).sum(axis=1)).max() < 1e-6)
    res["field_follows_guides"] = bool(np.median(D[nz][:, 1]) < -0.5)
    P, fi = poisson_points(V, triangulate(Q, T), 0.08, seed=1)
    dmin = min(np.linalg.norm(P - p, axis=1)[np.linalg.norm(P - p, axis=1) > 0].min() for p in P[:60])
    res["poisson_spacing"] = bool(dmin >= 0.08 - 1e-9 and len(P) > 200)
    Tn = triangulate(Q, T)
    fn = np.cross(V[Tn[fi, 1]] - V[Tn[fi, 0]], V[Tn[fi, 2]] - V[Tn[fi, 0]])
    fn /= np.linalg.norm(fn, axis=1)[:, None]
    Dp = D[Tn[fi, 0]]
    good = np.linalg.norm(Dp - (Dp * fn).sum(axis=1)[:, None] * fn, axis=1) > 1e-3
    M = instance_matrices(P[good], fn[good], Dp[good], lift_deg=25, scale=0.05, embed=0.004)
    R = M[:, :3, :3] / 0.05
    res["instance_orthonormal"] = bool(np.abs(np.einsum("nij,nkj->nik", R, R) - np.eye(3)).max() < 1e-9)
    res["instance_embedded"] = bool((((M[:, :3, 3] - P[good]) * fn[good]).sum(axis=1) < 0).all())
    cv, cq, cuv = card_strip([0, 0, 0], [0, -1, 0], [0, 0, 1], 0.1, 0.02, 4)
    res["card_shape"] = bool(cv.shape == (10, 3) and len(cq) == 4 and abs(np.linalg.norm(cv[1] - cv[0]) - 0.02) < 1e-9 and cv[-1][2] > 0)
    hx, b, err = roll_from_bend([0, 0, 1], [0, 0, 0], [0, -1, 0.2])
    hx_m, _, _ = roll_from_bend([0, 0, 1], [0, 0, 0], [0, -1, 0.2])
    hz, bz = hinge_axis([0, 0, 1], [0, 0, 0], [0, -1, 0])
    ang = math.radians(-30.0)                                         # 屈曲 30° = 绕转轴 −30°
    v = np.array([0.0, 0.0, -1.0])
    vr = v * math.cos(ang) + np.cross(hz, v) * math.sin(ang) + hz * float(np.dot(hz, v)) * (1 - math.cos(ang))
    res["flexion_is_negative_about_hinge_axis"] = bool(float(np.dot(vr, bz)) > 0.4 and limits_to_local({"flex": [-10, 140], "y": [-5, 5]}) == {"y": [-5.0, 5.0], "x": [-140.0, 10.0]})
    res["hinge_axis"] = bool(err < 1e-6 and abs(np.dot(hx, [0, 0, -1])) < 1e-9 and np.allclose(hx, hx_m))
    mid, end, cl = two_bone_ik([0, 0, 1], [0, -0.3, 0.2], 0.5, 0.5, [0, -1, 0])
    res["ik_lengths"] = bool(not cl and abs(np.linalg.norm(mid - [0, 0, 1]) - 0.5) < 1e-9 and abs(np.linalg.norm(end - mid) - 0.5) < 1e-9)
    _, _, cl2 = two_bone_ik([0, 0, 1], [0, 0, -5], 0.5, 0.5, [0, -1, 0])
    res["ik_clamped_reported"] = bool(cl2)
    a0, a1 = foot_trajectory(0.0, 0.6, 0.4, 0.1), foot_trajectory(0.999999, 0.6, 0.4, 0.1)
    res["gait_loop_continuous"] = bool(np.linalg.norm(a0 - a1) < 1e-4)
    zs = [foot_trajectory(p, 0.6, 0.4, 0.1)[2] for p in np.linspace(0, 0.6, 20, endpoint=False)]
    res["gait_stance_on_ground"] = bool(max(abs(z) for z in zs) < 1e-12 and abs(foot_trajectory(0.8, 0.6, 0.4, 0.1)[2] - 0.1) < 1e-9)
    res["gait_phase_is_touchdown_time"] = bool(abs(gait_phase(6.0, 24.0, 0.25)) < 1e-12 and abs(gait_phase(0.0, 24.0, 0.25) - 0.75) < 1e-12)
    res["gait_stance_travel_is_duty_times_stride"] = bool(abs(abs(a0[1] - foot_trajectory(0.6 - 1e-9, 0.6, 0.4, 0.1)[1]) - 0.6 * 0.4) < 1e-6 and abs(stance_speed(0.4, 0.6, 0.8) - 0.5) < 1e-12)
    ys = [foot_trajectory(p, 0.6, 0.4, 0.1)[1] for p in np.linspace(0, 0.6, 7, endpoint=False)]
    res["gait_stance_uniform"] = bool(np.allclose(np.diff(ys), np.diff(ys)[0]))
    W = np.array([[0.5, 0.3, 0.2], [0.0, 0.0, 1.0]])
    W2, keep = merge_bone_weights(W, ["a", "b", "c"], {"a": None, "b": "a", "c": "b"}, ["c"])
    res["merge_weights"] = bool(keep == ["a", "b"] and np.allclose(W2, [[0.5, 0.5], [0.0, 1.0]]))
    sg = station_graph([{"id": "trunk", "stations": [{"center": [0, 0.5, 1], "half_width": 0.2, "half_height": 0.2}, {"center": [0, -0.5, 1], "half_width": 0.2, "half_height": 0.2}]},
                        {"id": "leg", "mirror": True, "stations": [{"center": [0.15, -0.4, 0.9], "half_width": 0.05, "half_height": 0.05}, {"center": [0.15, -0.4, 0.0], "half_width": 0.05, "half_height": 0.05}]}],
                       joints=[{"name": "knee_l", "center": [0.15, -0.4, 0.45], "half_width": 0.04}])
    gv, ge = sg["vertices"], sg["edges"]
    kj = sg["joint_vertices"]["knee_l"]
    res["station_graph"] = bool(len(vertex_components(len(gv), ge)) == len(gv) and vertex_components(len(gv), ge).max() == 0 and len(ge) == len(gv) - 1
                                and np.allclose(gv[kj], [0.15, -0.4, 0.45]) and np.allclose(gv[kj - 1], [0.15, -0.4, 0.49]) and np.allclose(gv[kj + 1], [0.15, -0.4, 0.41])
                                and sg["part_of"].count("leg_l") == sg["part_of"].count("leg_r") + 2 and np.diff(gv[[i for i, n in enumerate(sg["part_of"]) if n == "trunk"], 1]).max() < 0)
    # 缝线：一根沿 Y 的圆管（两个骨段各占一半），分两片；隐蔽方向取 −Z，切线应贴着管底从分片边界走到远端
    nr, ns = 12, 9
    cv = np.array([[0.1 * math.cos(2 * math.pi * k / ns), y, 0.1 * math.sin(2 * math.pi * k / ns)] for y in np.linspace(0, 1.1, nr) for k in range(ns)])
    cf = [[i * ns + k, i * ns + (k + 1) % ns, (i + 1) * ns + (k + 1) % ns, (i + 1) * ns + k] for i in range(nr - 1) for k in range(ns)]
    cw = np.stack([(cv[:, 1] < 0.55).astype(float), (cv[:, 1] >= 0.55).astype(float)], axis=1)
    fl = face_chart_labels(cf, cw, [0, 1], min_faces=2)
    be = chart_boundary_edges(cf, fl)
    ce = sorted({(min(a, b), max(a, b)) for f in cf for a, b in zip(f, f[1:] + f[:1])})
    m1 = np.zeros(len(cv), dtype=bool); m1[[v for f, l in zip(cf, fl) if l == 1 for v in f]] = True
    hp = hidden_side_path(cv, ce, m1, [[0, 0.55, 0], [0, 1.1, 0]], [0, 0, -1], boundary_vertices=sorted({v for e in be for v in e}))
    res["seam_charts_and_path"] = bool(len(be) == ns and set(fl.tolist()) == {0, 1} and len(hp["path"]) >= 5 and hp["mean_deviation"] < 0.1
                                       and cv[hp["path"][0]][1] < 0.62 and cv[hp["path"][-1]][1] > 1.05 and all(cv[v][2] < -0.09 for v in hp["path"]))
    # 同一分片被别的分片隔成两块时，只留面数最多的一块：管子沿 Y 的权重为 片0 | 片1 | 片0（后一段较短），后一段应并入片 1
    cw3 = np.stack([((cv[:, 1] < 0.45) | (cv[:, 1] > 0.85)).astype(float), ((cv[:, 1] >= 0.45) & (cv[:, 1] <= 0.85)).astype(float)], axis=1)
    fl3 = face_chart_labels(cf, cw3, [0, 1], min_faces=2)
    res["seam_chart_is_one_piece"] = bool(set(fl3.tolist()) == {0, 1} and len(chart_boundary_edges(cf, fl3)) == ns)
    tp, rp = polyline_project([[0.3, 0.5, 0.0]], [[0, 0, 0], [0, 1, 0]])
    res["polyline_project"] = bool(abs(tp[0] - 0.5) < 1e-12 and np.allclose(rp[0], [0.3, 0, 0]))
    lab = vertex_components(7, [[0, 1], [1, 2], [3, 4], [5, 6], [6, 5]])
    res["vertex_components"] = bool(lab.tolist() == [0, 0, 0, 1, 1, 2, 2])
    Wt, rt = unit_root_weights(lab, [0.3, 0.1, 0.2, 0.05, 0.4, 0.5, 0.0],
                               np.array([[1, 0, 0], [0.5, 0.5, 0], [0, 1, 0], [0.2, 0.3, 0.5], [0, 0, 1], [1, 0, 0], [0, 0.25, 0.75]], dtype=float), 2)
    res["unit_root_weights"] = bool(rt.tolist() == [1, 3, 6] and np.allclose(Wt[0], [0.5, 0.5, 0]) and np.allclose(Wt[2], Wt[0])
                                    and np.allclose(Wt[4], [0, 0.375, 0.625]) and np.allclose(Wt[5], [0, 0.25, 0.75]) and np.allclose(Wt.sum(1), 1))
    res["limit_influences"] = bool(np.allclose(limit_influences(np.array([[0.4, 0.3, 0.2, 0.1]]), 2), [[4 / 7, 3 / 7, 0, 0]]))
    Vq = np.array([[0, 0, 0], [1, 0, 0], [0, 1, 0]], dtype=float)
    td = texel_density(Vq, np.array([[0, 1, 2]]), np.array([[[0, 0], [0.5, 0], [0, 0.5]]]), 1024)
    res["texel_density"] = bool(abs(td["median"] - 512.0) < 1e-9)
    res["pack_orm"] = bool(pack_orm(np.ones((2, 2)), np.full((2, 2), 0.5), np.zeros((2, 2))).shape == (2, 2, 3))
    knee, hock, foot, cl3 = three_segment_leg([0, 0, 1.0], [0, 0.05, 0.0], 0.45, 0.45, 0.3, [0, -0.2, -1.0], [0, -1, 0])
    res["leg3_lengths"] = bool(not cl3 and abs(np.linalg.norm(knee - [0, 0, 1.0]) - 0.45) < 1e-9 and abs(np.linalg.norm(hock - knee) - 0.45) < 1e-9
                               and abs(np.linalg.norm(foot - hock) - 0.3) < 1e-9 and np.linalg.norm(foot - [0, 0.05, 0.0]) < 1e-9)
    res["leg3_z_shape"] = bool(knee[1] < 0 and hock[1] > knee[1])      # 膝朝前（−Y 为前）、飞节在膝之后
    Vt = np.stack([np.zeros(11), np.zeros(11), np.linspace(0, 1, 11)], axis=1)
    sw = split_weights_along_bone(Vt, np.full(11, 0.8), [0, 0, 0], [0, 0, 1], 3)
    res["twist_split_sums"] = bool(np.allclose(sw.sum(axis=1), 0.8) and sw[0, 0] == 0.8 and sw[-1, 2] == 0.8 and sw[5, 1] > 0.7)
    q = quat_between([0, 0, 1], [0, 1, 0])
    res["quat_between"] = bool(np.allclose(quat_rotate(q, [0, 0, 1]), [0, 1, 0]) and np.allclose(quat_rotate(quat_between([1, 0, 0], [-1, 0, 0]), [1, 0, 0]), [-1, 0, 0]))
    errs = 0
    for fn_, args in ((sweep_rings, ([{"center": [0, 0, 0], "half_width": 1, "half_height": 1}],)), (falloff, (1.0, -1.0)),
                      (foot_trajectory, (0.1, 1.5, 0.4, 0.1)), (hinge_axis, ([0, 0, 0], [0, 0, 1], [0, 0, 2])),
                      (merge_bone_weights, (W, ["a", "b", "c"], {"a": None, "b": "a", "c": "b"}, ["a"])), (poisson_points, (V, Tn, 0.0))):
        try:
            fn_(*args)
        except ValueError:
            errs += 1
    res["bad_inputs_rejected"] = errs == 6
    return res


if __name__ == "__main__":
    if len(sys.argv) > 1 and sys.argv[1] == "selfcheck":
        r = selfcheck()
        print(json.dumps(r, ensure_ascii=False, indent=1))
        sys.exit(0 if all(r.values()) else 1)
    print(__doc__)
    sys.exit(2)
