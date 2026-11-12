#!/usr/bin/env python3
"""gen_parts.py —— 专用部件的参数化几何（仅依赖 numpy，可单独运行自检）：眼的分层、眼睑同心壳、叶状薄壳（耳、鳍、冠、肉髯）、
薄膜（翼膜、鳍膜、蹼）、羽、齿与齿弓，以及重拓扑后的环线与极点分析。Blender 侧由 bl_parts.py 调用。

全部尺寸来自资产规格文件（由参考图测量与该物种资料得到），本文件不含任何资产的具体数值。局部坐标约定与实例化一致：
+Y 为长轴或视线方向，+Z 为外表面法向或上方，原点在根部或眼球中心。返回的网格为 (V, faces)，faces 为顶点索引元组列表（四边与三角混合）。
  eye_layers        巩膜球、角膜透镜（隆起）、虹膜（内凹盘，中央为任意形状瞳孔开口）、瞳孔底（04 §4.1、03 §8.6）
  eyelid_shell      与眼球同心的眼睑壳（内表面到球心距离落在 [R, R + δ]；02 §9.2）
  leaf_shell        有厚度渐变的叶状薄壳：边缘薄、基部厚，可内凹与卷曲
  membrane_patch    两条骨性边之间的薄膜：自由缘呈悬链状内凹，厚度由骨侧向自由缘递减（04 §5.7）
  feather_mesh      单枚羽：羽轴处最厚、羽片横向微拱、内外翈不等宽
  fan_matrices      一组羽（或鳍条）沿骨线的扇形排布与覆瓦次序
  tooth_mesh / dental_arch  齿与齿弓排布（齿式由规格给出）
  ring_stations / pole_vertices   环线计数与极点定位（02 §6、07 §4.4 的拓扑检查数据）
命令行：python gen_parts.py selfcheck   退出码 0 通过，1 不通过
"""
import json
import math
import sys

import numpy as np

import gen_math as gm
import metrics_mesh as mm


def _grid_faces(nu, nv, off=0, wrap_v=False, flip=False):
    """(nu × nv) 顶点网格的四边面；wrap_v 时 v 方向首尾相接。"""
    F = []
    for i in range(nu - 1):
        for j in range(nv if wrap_v else nv - 1):
            a = off + i * nv + j
            b = off + i * nv + (j + 1) % nv
            q = (a, b, b + nv, a + nv)
            F.append(q[::-1] if flip else q)
    return F


def _closed_from_two_sheets(top, bot):
    """两张同拓扑的 (nu, nv, 3) 面片沿四周缝合成封闭薄壳。top 的法向朝外。"""
    nu, nv = top.shape[:2]
    V = np.vstack([top.reshape(-1, 3), bot.reshape(-1, 3)])
    n = nu * nv
    F = _grid_faces(nu, nv) + _grid_faces(nu, nv, n, flip=True)
    rim = [(0, j) for j in range(nv)] + [(i, nv - 1) for i in range(1, nu)] + [(nu - 1, j) for j in range(nv - 2, -1, -1)] + [(i, 0) for i in range(nu - 2, 0, -1)]
    idx = [i * nv + j for i, j in rim]
    for a, b in zip(idx, idx[1:] + idx[:1]):
        F.append((b, a, a + n, b + n))
    return V, F


def weld(V, faces, tol=1e-9):
    """合并重合顶点并去掉退化面（零厚度边缘、重合的根部）。返回 (V, faces)。"""
    V = np.asarray(V, dtype=np.float64)
    scale = max(float(np.abs(V).max()), 1e-12)
    key = np.round(V / (scale * max(tol, 1e-12))).astype(np.int64)
    _, first, inv = np.unique(key, axis=0, return_index=True, return_inverse=True)
    inv = inv.reshape(-1)
    out, seen = [], set()
    for f in faces:
        g = []
        for i in (int(inv[i]) for i in f):
            if not g or g[-1] != i:
                g.append(i)
        if len(g) > 1 and g[0] == g[-1]:
            g.pop()
        if len(set(g)) < 3 or len(set(g)) != len(g):
            continue
        k = frozenset(g)
        if k in seen:      # 上下两面在零厚度处重合成同一个面：两面都去掉会开洞，保留一面
            continue
        seen.add(k)
        out.append(tuple(g))
    return V[first], out


def tri_faces(faces):
    T = []
    for f in faces:
        for k in range(1, len(f) - 1):
            T.append((f[0], f[k], f[k + 1]))
    return np.array(T, dtype=np.int64)


# ---------------- 眼 ----------------

def _pupil_radius(theta, pw, ph, eps):
    return mm.superquadric_radius(theta, pw, ph, eps)


def eye_layers(R, iris_radius, cornea_radius, pupil_w, pupil_h, pupil_eps=1.0, iris_depth=None, cornea_thickness=None, segments=48, rings=24):
    """眼球中心在原点，视线沿 +Y。iris_radius 即角膜缘半径；cornea_radius < R 时角膜隆起于巩膜之外。
    pupil_w、pupil_h 为瞳孔半宽与半高（圆瞳二者相等，竖缝瞳 w < h，横瞳 w > h），pupil_eps 控制形状（1 为椭圆，小于 1 趋方）。
    返回 {"sclera","cornea","iris","pupil"} 各自的 (V, faces) 与 "info"（角膜隆起量等）。角膜为封闭透镜，虹膜向内凹。"""
    if not (0 < iris_radius < R):
        raise ValueError("INPUT_ERROR: 虹膜半径须小于眼球半径")
    if not (iris_radius < cornea_radius <= R):
        raise ValueError("INPUT_ERROR: 角膜曲率半径须大于角膜缘半径且不大于眼球半径")
    if max(pupil_w, pupil_h) >= iris_radius:
        raise ValueError("INPUT_ERROR: 瞳孔须小于虹膜")
    iris_depth = 0.12 * iris_radius if iris_depth is None else iris_depth
    cornea_thickness = 0.06 * iris_radius if cornea_thickness is None else cornea_thickness
    th = np.linspace(0, 2 * math.pi, segments, endpoint=False)
    zl = math.sqrt(R * R - iris_radius * iris_radius)          # 角膜缘平面到球心的距离
    # 巩膜：从后极到角膜缘的球冠（角膜缘处开口，由虹膜与角膜封住）
    phi_l = math.acos(zl / R)
    ph = np.linspace(math.pi, phi_l, rings)
    sv = [[0.0, -R, 0.0]]
    for p in ph[1:]:
        sv += [[R * math.sin(p) * math.cos(t), R * math.cos(p), R * math.sin(p) * math.sin(t)] for t in th]
    sV = np.array(sv)
    sF = [(0, 1 + j, 1 + (j + 1) % segments) for j in range(segments)]
    sF += [tuple(1 + x for x in q) for q in _grid_faces(rings - 1, segments, wrap_v=True, flip=True)]
    # 角膜：外表面为半径 cornea_radius 的球冠，底圆与角膜缘重合；内表面内缩 cornea_thickness
    zc = zl - math.sqrt(cornea_radius ** 2 - iris_radius ** 2)
    apex = zc + cornea_radius
    a_max = math.asin(iris_radius / cornea_radius)
    nr = max(6, rings // 3)
    def cap(rad, shrink):
        pts = [[0.0, zc + rad - shrink, 0.0]]
        for a in np.linspace(0, a_max, nr + 1)[1:]:
            pts += [[rad * math.sin(a) * math.cos(t), zc + rad * math.cos(a) - shrink * (1 - a / a_max), rad * math.sin(a) * math.sin(t)] for t in th]
        return np.array(pts)
    co, ci = cap(cornea_radius, 0.0), cap(cornea_radius, cornea_thickness)
    ci[1 + (nr - 1) * segments:] = co[1 + (nr - 1) * segments:]   # 角膜缘处内外表面共边
    n1 = len(co)
    cV = np.vstack([co, ci[:1 + (nr - 1) * segments]])
    cF = [(0, 1 + (j + 1) % segments, 1 + j) for j in range(segments)]
    cF += [tuple(1 + x for x in q) for q in _grid_faces(nr, segments, wrap_v=True)]
    cF += [(n1, n1 + 1 + j, n1 + 1 + (j + 1) % segments) for j in range(segments)]
    inner = _grid_faces(nr - 1, segments, wrap_v=True, flip=True)
    cF += [tuple(n1 + 1 + x for x in q) for q in inner]
    last_in = n1 + 1 + (nr - 2) * segments
    rim = 1 + (nr - 1) * segments
    cF += [(last_in + j, rim + j, rim + (j + 1) % segments, last_in + (j + 1) % segments) for j in range(segments)]
    # 虹膜：从角膜缘到瞳孔缘的内凹环；瞳孔底：瞳孔缘之后的深色底
    rp = _pupil_radius(th, pupil_w, pupil_h, pupil_eps)
    ni = 6
    iv = []
    for k in range(ni + 1):
        s = k / ni
        r = iris_radius * (1 - s) + rp * s
        y = zl - iris_depth * (s ** 0.7)
        iv += [[r[j] * math.cos(th[j]) if np.ndim(r) else r * math.cos(th[j]), y, r[j] * math.sin(th[j]) if np.ndim(r) else r * math.sin(th[j])] for j in range(segments)]
    iV = np.array(iv)
    iF = _grid_faces(ni + 1, segments, wrap_v=True, flip=True)   # 法向朝 +Y（朝向观察者）
    pV = np.vstack([iV[-segments:] - [0, 0.02 * iris_radius, 0], [[0.0, zl - iris_depth - 0.3 * iris_radius, 0.0]]])
    pF = [(segments, (j + 1) % segments, j) for j in range(segments)]
    return {"sclera": (sV, sF), "cornea": (cV, cF), "iris": (iV, iF), "pupil": (pV, pF),
            "info": {"limbus_plane": zl, "cornea_apex": apex, "cornea_bulge": apex - R, "pupil_area_fraction": float(np.mean(rp ** 2) / iris_radius ** 2)}}


def eyelid_shell(R, delta, thickness, half_width_deg, open_deg, outer_deg, upper=True, nu=24, nv=8, canthus_tilt_deg=0.0):
    """与眼球同心的眼睑壳。眼球中心在原点、视线 +Y、上方 +Z。内表面半径 R + delta/2（落在 [R, R + delta] 内），外表面再加 thickness。
    half_width_deg：睑裂半宽对应的方位角；open_deg：睑缘在正中处离视线的仰角（闭眼为 0）；outer_deg：眼睑外缘（与眶部皮肤相接处）的仰角；
    睑缘呈杏仁形：仰角由正中的 open_deg 向内外眦收为 0。canthus_tilt_deg：内外眦连线的倾斜。返回封闭薄壳 (V, faces) 与内表面顶点索引。"""
    if delta <= 0 or thickness <= 0:
        raise ValueError("INPUT_ERROR: delta 与 thickness 须为正")
    if not (0 <= open_deg < outer_deg <= 89):
        raise ValueError("INPUT_ERROR: 须满足 0 ≤ open_deg < outer_deg ≤ 89")
    sgn = 1.0 if upper else -1.0
    az = np.radians(np.linspace(-half_width_deg, half_width_deg, nu))
    tilt = math.radians(canthus_tilt_deg)
    def sheet(rad):
        P = np.zeros((nu, nv, 3))
        for i, a in enumerate(az):
            u = a / math.radians(half_width_deg)
            e0 = math.radians(open_deg) * (1 - u * u) + sgn * tilt * u
            e1 = math.radians(outer_deg) * (1 - 0.25 * u * u)
            for j, s in enumerate(np.linspace(0, 1, nv)):
                e = sgn * (e0 + (e1 - e0) * s) if sgn * e0 >= 0 or True else 0.0
                P[i, j] = [rad * math.cos(e) * math.sin(a), rad * math.cos(e) * math.cos(a), rad * math.sin(e)]
        return P
    r_in = R + 0.5 * delta
    inner, outer = sheet(r_in), sheet(r_in + thickness)
    if upper:
        V, F = _closed_from_two_sheets(outer, inner)
        inner_idx = np.arange(nu * nv, 2 * nu * nv)
    else:
        V, F = _closed_from_two_sheets(inner, outer)
        inner_idx = np.arange(0, nu * nv)
    return V, F, inner_idx


# ---------------- 叶状薄壳与薄膜 ----------------

def _interp_profile(profile, u):
    P = np.asarray(profile, dtype=np.float64)
    return np.interp(u, P[:, 0], P[:, 1])


def leaf_shell(length, width_profile, thickness_root, thickness_tip, cup=0.0, curl=0.0, nu=20, nv=11, edge_thin=0.25):
    """叶状薄壳（耳廓、鳍、冠、肉髯、尾叶）。根部在原点，长轴 +Y，外表面法向 +Z。
    width_profile：[(u, 半宽)…]，u 从 0（根）到 1（梢）；cup：横向内凹深度（相对半宽）；curl：沿长轴向 +Z 卷曲的总角度（弧度）。
    厚度由根到梢线性过渡，并向两侧边缘收薄到 edge_thin 倍。返回封闭薄壳。"""
    if length <= 0 or thickness_root <= 0 or thickness_tip <= 0 or nv < 3 or nu < 3:
        raise ValueError("INPUT_ERROR: 尺寸须为正，nu、nv 不小于 3")
    us = np.linspace(0, 1, nu); vs = np.linspace(-1, 1, nv)
    mid = np.zeros((nu, nv, 3)); nrm = np.zeros((nu, nv, 3)); thick = np.zeros((nu, nv))
    for i, u in enumerate(us):
        w = float(_interp_profile(width_profile, u))
        ang = curl * u
        # 长轴按 curl 弯曲：弧长参数化
        if abs(curl) > 1e-9:
            rad = length / curl
            y, z = rad * math.sin(ang), rad * (1 - math.cos(ang))
        else:
            y, z = length * u, 0.0
        t_dir = np.array([0.0, math.cos(ang), math.sin(ang)]); n_dir = np.array([0.0, -math.sin(ang), math.cos(ang)])
        for j, v in enumerate(vs):
            c = cup * w * (v * v - 1.0)          # 中线最深，边缘为 0（向 −法向凹）
            mid[i, j] = np.array([w * v, y, z]) + c * n_dir
            nn = n_dir + np.array([2 * cup * v, 0, 0])   # 近似法向：随横向坡度倾斜
            nrm[i, j] = nn / np.linalg.norm(nn)
            thick[i, j] = (thickness_root * (1 - u) + thickness_tip * u) * (edge_thin + (1 - edge_thin) * (1 - v * v))
    top = mid + 0.5 * thick[..., None] * nrm
    bot = mid - 0.5 * thick[..., None] * nrm
    return _closed_from_two_sheets(top, bot)


def _resample(poly, n):
    P = np.asarray(poly, dtype=np.float64)
    if len(P) < 2:
        raise ValueError("INPUT_ERROR: 折线至少 2 个点")
    d = np.concatenate([[0], np.cumsum(np.linalg.norm(np.diff(P, axis=0), axis=1))])
    if d[-1] <= 0:
        raise ValueError("INPUT_ERROR: 折线长度为零")
    t = np.linspace(0, d[-1], n)
    return np.stack([np.interp(t, d, P[:, k]) for k in range(3)], axis=1)


def membrane_patch(edge_a, edge_b, sag=0.15, thickness_bone=None, thickness_free=None, nu=16, nv=12, slack=0.0, normal_hint=(0.0, 0.0, 1.0)):
    """两条骨性边（如相邻翼指骨、相邻鳍条，均由根到梢）之间的薄膜。自由缘（两梢之间）按 sag（相对两梢间距）悬链状内凹；
    slack：膜面沿法向的松弛鼓起量（相对两边间距，收拢状态下取正值形成皱褶余量）。厚度由骨侧 thickness_bone 向膜中部与自由缘减到 thickness_free。
    返回封闭薄壳。两条边的根部可以重合（三角形膜）。"""
    A, B = _resample(edge_a, nu), _resample(edge_b, nu)
    span = float(np.linalg.norm(A[-1] - B[-1]))
    if span <= 0:
        raise ValueError("INPUT_ERROR: 两条边的梢端重合")
    thickness_bone = 0.02 * span if thickness_bone is None else thickness_bone
    thickness_free = 0.4 * thickness_bone if thickness_free is None else thickness_free
    root_mid, tip_mid = 0.5 * (A[0] + B[0]), 0.5 * (A[-1] + B[-1])
    inward = root_mid - tip_mid
    inward /= max(np.linalg.norm(inward), 1e-12)
    nh = np.asarray(normal_hint, dtype=np.float64)
    mid = np.zeros((nu, nv, 3)); th = np.zeros((nu, nv)); nrm = np.zeros((nu, nv, 3))
    for i in range(nu):
        u = i / (nu - 1)
        for j in range(nv):
            v = j / (nv - 1)
            p = (1 - v) * A[i] + v * B[i]
            p = p + sag * span * (u ** 2) * math.sin(math.pi * v) * inward
            mid[i, j] = p
            row_span = float(np.linalg.norm(A[i] - B[i]))
            th[i, j] = (thickness_free + (thickness_bone - thickness_free) * (abs(2 * v - 1) ** 2) * (1 - 0.5 * u)) * min(1.0, row_span / (4.0 * thickness_bone))
    # 面法向：由相邻差分估计，方向与 normal_hint 一致
    du = np.gradient(mid, axis=0); dv = np.gradient(mid, axis=1)
    nrm = np.cross(dv, du)                      # 与 _grid_faces 的绕向一致的面法向
    ln = np.linalg.norm(nrm, axis=2)
    bad = ln < 1e-12
    ref = nrm[~bad].sum(axis=0)
    ref /= max(np.linalg.norm(ref), 1e-12)
    nrm[bad] = ref
    nrm[~bad] /= ln[~bad][:, None]
    if slack:
        sgn = 1.0 if float(ref @ nh) >= 0 else -1.0   # 鼓起方向朝 normal_hint 一侧
        for i in range(nu):
            for j in range(nv):
                v = j / (nv - 1)
                mid[i, j] += sgn * slack * np.linalg.norm(A[i] - B[i]) * math.sin(math.pi * v) * nrm[i, j]
    return weld(*_closed_from_two_sheets(mid + 0.5 * th[..., None] * nrm, mid - 0.5 * th[..., None] * nrm))


# ---------------- 羽 ----------------

def feather_mesh(length, vane_lead, vane_trail, calamus_frac=0.12, camber=0.06, rachis_thickness=None, tip_round=0.5, sweep=0.0, nu=24, nv=5):
    """单枚羽。根在原点，羽轴沿 +Y，上表面 +Z，+X 为前缘侧（外翈）。vane_lead、vane_trail 为外翈与内翈的最大半宽（飞羽外翈窄、内翈宽）。
    calamus_frac：羽根（无羽片段）占全长的比例；camber：羽片横向拱起高度（相对半宽）；tip_round：0 尖、1 圆；sweep：羽轴向后缘侧的弯曲（相对长度）。
    羽轴处最厚并向两缘收薄为零厚度的边（边缘顶点已合并）。返回封闭薄壳 (V, faces) 与 {"top_sheet": 上表面网格点 (nu, 2nv+1, 3), "top_uv": 对应的 (u, v)}。"""
    if length <= 0 or vane_lead <= 0 or vane_trail <= 0 or not (0 <= calamus_frac < 0.6):
        raise ValueError("INPUT_ERROR: 羽的尺寸不合法")
    rachis_thickness = 0.012 * length if rachis_thickness is None else rachis_thickness
    us = np.linspace(0, 1, nu)
    cols = 2 * nv + 1
    top = np.zeros((nu, cols, 3)); bot = np.zeros((nu, cols, 3)); uv = np.zeros((nu, cols, 2))
    for i, u in enumerate(us):
        s = max(0.0, (u - calamus_frac) / (1 - calamus_frac))
        shape = 0.0 if s <= 0 else (math.sin(math.pi * min(s, 1.0) ** 0.6) ** 0.5 if s < 0.5 else
                                    (math.cos(0.5 * math.pi * ((s - 0.5) / 0.5) ** (1.0 + 2.0 * (1 - tip_round)))) ** (0.5 + 0.5 * (1 - tip_round)) * math.sin(math.pi * 0.5 ** 0.6) ** 0.5)
        ax = -sweep * length * u * u
        tr = rachis_thickness * (1 - 0.8 * u)
        for k in range(cols):
            v = (k - nv) / nv                      # −1（内翈缘）… 0（羽轴）… +1（外翈缘）
            w = (vane_lead if v > 0 else vane_trail) * shape
            x = ax + w * v
            z = camber * (vane_lead if v > 0 else vane_trail) * shape * (1 - v * v) * 0.5
            if s > 0:   # 羽片段：厚度随羽片宽度收窄到零，使梢端收成一个点
                t = tr * (1 - abs(v)) ** 2 * min(1.0, (vane_lead + vane_trail) * shape / (4.0 * tr))
                z *= min(1.0, shape * 4.0)
            else:
                t = tr * (1 - abs(v))
            wx = 0.5 * tr * v if shape <= 0 else 0.0     # 羽根段：细杆
            top[i, k] = [x + wx, length * u, z + 0.5 * t]
            bot[i, k] = [x + wx, length * u, z - 0.5 * t]
            uv[i, k] = [0.5 + 0.5 * v, u]
    V, F = weld(*_closed_from_two_sheets(top, bot))
    return V, F, {"top_sheet": top, "top_uv": uv}


def _slerp(a, b, t):
    a = a / np.linalg.norm(a); b = b / np.linalg.norm(b)
    d = float(np.clip(np.dot(a, b), -1, 1))
    om = math.acos(d)
    if om < 1e-9:
        return a
    return (math.sin((1 - t) * om) * a + math.sin(t * om) * b) / math.sin(om)


def fan_matrices(roots, dir_first, dir_last, normal, scales=1.0, stagger_deg=6.0, overlap="later_over"):
    """一组羽（飞羽、尾羽）或鳍条沿骨线的扇形排布：第 i 枚的方向在 dir_first 与 dir_last 之间球面插值；
    每枚绕自身长轴偏转 stagger_deg，并沿法向微量递增抬高，形成覆瓦（later_over：序号大的压在上面；earlier_over 相反）。
    roots：(n, 3) 各枚的根部位置（沿骨线排列）；返回 (n, 4, 4) 矩阵，局部轴约定同 gen_math.instance_matrices。"""
    P = np.asarray(roots, dtype=np.float64)
    n = len(P)
    if n < 1:
        raise ValueError("INPUT_ERROR: 至少 1 枚")
    if overlap not in ("later_over", "earlier_over"):
        raise ValueError("INPUT_ERROR: overlap 须为 later_over 或 earlier_over")
    S = np.broadcast_to(np.asarray(scales, dtype=np.float64), (n,)) if np.ndim(scales) else np.full(n, float(scales))
    z0 = np.asarray(normal, dtype=np.float64); z0 /= np.linalg.norm(z0)
    sg = math.radians(stagger_deg) * (1 if overlap == "later_over" else -1)
    span = float(np.linalg.norm(P[-1] - P[0])) if n > 1 else 0.0
    M = np.zeros((n, 4, 4))
    for i in range(n):
        t = i / (n - 1) if n > 1 else 0.0
        y = _slerp(np.asarray(dir_first, dtype=float), np.asarray(dir_last, dtype=float), t)
        y = y - np.dot(y, z0) * z0
        if np.linalg.norm(y) < 1e-9:
            raise ValueError("INPUT_ERROR: 方向与法向平行")
        y /= np.linalg.norm(y)
        x = np.cross(y, z0)
        c, s = math.cos(sg), math.sin(sg)
        x2, z2 = c * x + s * z0, c * z0 - s * x          # 绕长轴偏转：一侧边缘抬起，压住相邻一枚
        lift = 0.002 * span * (i if overlap == "later_over" else (n - 1 - i))
        M[i, :3, 0], M[i, :3, 1], M[i, :3, 2] = x2 * S[i], y * S[i], z2 * S[i]
        M[i, :3, 3] = P[i] + lift * z0
        M[i, 3, 3] = 1.0
    return M


# ---------------- 齿 ----------------

def tooth_mesh(kind, width, height, depth, segments=12, curve=0.0):
    """单颗齿，根在原点，牙冠沿 +Z，唇侧 +Y。kind：incisor（切齿，铲形）、canine（犬齿，圆锥并可后弯）、premolar、molar（臼齿，低冠宽台）、
    peg（同型齿，圆锥，爬行类与鱼类等）。牙根段（Z < 0）占 0.4 倍冠高，用于埋入齿龈。返回封闭网格。"""
    if min(width, height, depth) <= 0:
        raise ValueError("INPUT_ERROR: 齿的尺寸须为正")
    root = 0.4 * height
    prof = {"incisor": [(-1.0, 0.55, 0.55, 1.0), (0.0, 1.0, 1.0, 0.9), (0.6, 1.0, 0.55, 0.6), (1.0, 0.9, 0.12, 0.5)],
            "canine": [(-1.0, 0.6, 0.6, 1.0), (0.0, 1.0, 1.0, 1.0), (0.5, 0.75, 0.75, 1.0), (0.85, 0.35, 0.35, 1.0), (1.0, 0.06, 0.06, 1.0)],
            "peg": [(-1.0, 0.7, 0.7, 1.0), (0.0, 1.0, 1.0, 1.0), (0.6, 0.6, 0.6, 1.0), (1.0, 0.08, 0.08, 1.0)],
            "premolar": [(-1.0, 0.6, 0.6, 1.0), (0.0, 1.0, 1.0, 0.8), (0.7, 0.95, 0.9, 0.7), (1.0, 0.45, 0.3, 0.7)],
            "molar": [(-1.0, 0.7, 0.7, 0.9), (0.0, 1.0, 1.0, 0.6), (0.8, 1.0, 1.0, 0.5), (1.0, 0.7, 0.7, 0.5)]}.get(kind)
    if prof is None:
        raise ValueError("INPUT_ERROR: 未知齿型 %r（可用 incisor、canine、peg、premolar、molar）" % kind)
    st = []
    for s, fw, fd, eps in prof:
        z = s * height if s >= 0 else s * root
        st.append({"center": [0.0, -curve * height * max(s, 0.0) ** 2, z], "half_width": 0.5 * width * fw, "half_height": 0.5 * depth * fd, "eps": eps})
    V, Q, T = gm.sweep_mesh(st, segments, up_hint=(0.0, 1.0, 0.0))
    return V, [tuple(q) for q in Q] + [tuple(t) for t in T]


def dental_arch(width, depth, formula, gap=0.04):
    """沿抛物线齿弓排布一侧齿列并镜像。齿弓在 XY 平面，前端（切齿侧）朝 +Y，开口朝 −Y：y = depth × (1 − (x / (width/2))²)。
    formula：自中线向后的齿序 [{"kind", "count", "width", "height", "depth"}…]（一侧的齿式，由该物种资料给出）。gap：相邻齿间隙（相对齿宽）。
    返回 [{"kind","side","position":[x,y,0],"tangent","outward","width","height","depth"}]；齿列总弧长超过齿弓时报错，不压缩齿宽。"""
    if width <= 0 or depth <= 0 or not formula:
        raise ValueError("INPUT_ERROR: 齿弓尺寸与齿式不合法")
    xs = np.linspace(0, width / 2.0, 400)
    ys = depth * (1 - (xs / (width / 2.0)) ** 2)
    arc = np.concatenate([[0], np.cumsum(np.hypot(np.diff(xs), np.diff(ys)))])
    need = sum(f["count"] * f["width"] * (1 + gap) for f in formula)
    if need > arc[-1] + 1e-9:
        raise ValueError("INPUT_ERROR: 齿列弧长 %.4g 超过齿弓半弧长 %.4g：核对齿式、齿宽或齿弓尺寸" % (need, arc[-1]))
    out, s = [], 0.0
    for f in formula:
        for _ in range(int(f["count"])):
            sc = s + 0.5 * f["width"] * (1 + gap)
            x = float(np.interp(sc, arc, xs)); y = float(np.interp(sc, arc, ys))
            slope = -2 * depth * x / (width / 2.0) ** 2
            t = np.array([1.0, slope, 0.0]); t /= np.linalg.norm(t)
            o = np.array([-t[1], t[0], 0.0])           # 朝齿弓外侧（唇颊侧）
            for side, sx in (("L", 1.0), ("R", -1.0)):
                out.append({"kind": f["kind"], "side": side, "position": [sx * x, y, 0.0], "tangent": [sx * t[0], t[1], 0.0],
                            "outward": [sx * o[0], o[1], 0.0], "width": f["width"], "height": f["height"], "depth": f["depth"]})
            s += f["width"] * (1 + gap)
    return out


# ---------------- 拓扑分析 ----------------

def ring_stations(V, faces, center, axis, half_width, radius=None, azimuths=8):
    """关节处的环线计数。在以 center 为中心、沿 axis 方向 ±half_width、径向不超过 radius 的范围内：
    取过骨轴的若干个纵向半平面，数每个半平面穿过的“横向边”（与骨轴夹角大于 60° 的边）条数，取中位数作为环线圈数；
    同时给出布线对齐度（范围内的边中，方向接近骨轴或接近垂直骨轴的比例）。环线不垂直于骨轴时圈数没有意义，aligned 为假。
    返回 {"rings", "per_azimuth", "alignment", "aligned", "quad_fraction"}。"""
    V = np.asarray(V, dtype=np.float64)
    a = np.asarray(axis, dtype=np.float64); a /= np.linalg.norm(a)
    c = np.asarray(center, dtype=np.float64)
    rel = V - c
    t = rel @ a
    rad = np.linalg.norm(rel - t[:, None] * a, axis=1)
    radius = np.inf if radius is None else float(radius)
    inband = (np.abs(t) <= half_width) & (rad <= radius)
    if not inband.any():
        raise ValueError("REGION_NOT_FOUND: 范围内没有顶点")
    edges = set()
    in_faces = 0; quads = 0
    for f in faces:
        if all(inband[i] for i in f):
            in_faces += 1; quads += int(len(f) == 4)
        for i, j in zip(f, tuple(f[1:]) + tuple(f[:1])):
            if inband[i] or inband[j]:
                edges.add((min(i, j), max(i, j)))
    E = np.array(sorted(edges), dtype=np.int64)
    if len(E) == 0:
        raise ValueError("REGION_NOT_FOUND: 范围内没有边")
    d = V[E[:, 1]] - V[E[:, 0]]
    ln = np.linalg.norm(d, axis=1)
    cosax = np.abs(d @ a) / np.maximum(ln, 1e-20)
    transverse = cosax < 0.5                      # 与骨轴夹角大于 60°
    longitudinal = cosax > math.cos(math.radians(25.0))
    near_perp = cosax < math.sin(math.radians(25.0))
    alignment = float((longitudinal | near_perp).mean())
    ref = np.cross(a, [1.0, 0.0, 0.0])
    if np.linalg.norm(ref) < 1e-6:
        ref = np.cross(a, [0.0, 1.0, 0.0])
    ref /= np.linalg.norm(ref)
    counts = []
    for k in range(int(azimuths)):
        ang = 2 * math.pi * (k + 0.37) / azimuths       # 偏开整数分度，避免半平面恰好通过顶点
        r = math.cos(ang) * ref + math.sin(ang) * np.cross(a, ref)
        n = np.cross(a, r)
        s0 = (V[E[:, 0]] - c) @ n; s1 = (V[E[:, 1]] - c) @ n
        cross = (s0 * s1) < 0
        if not cross.any():
            counts.append(0); continue
        w = s0[cross] / (s0[cross] - s1[cross])
        q = V[E[cross, 0]] + w[:, None] * d[cross] - c
        ok = ((q @ r) > 0) & (np.abs(q @ a) <= half_width) & (np.linalg.norm(q - (q @ a)[:, None] * a, axis=1) <= radius) & transverse[cross]
        counts.append(int(ok.sum()))
    return {"rings": int(np.median(counts)), "per_azimuth": counts, "alignment": alignment, "aligned": alignment >= 0.8,
            "quad_fraction": (quads / in_faces) if in_faces else 0.0}


def pole_vertices(nverts, faces, zones=None, V=None):
    """极点（价数不为 4 的内部顶点）。zones：[{"name","center","radius"}]（关节、口角、眼周等主变形区）；给出 V 与 zones 时返回落在各区内的极点。
    返回 {"poles": [(顶点, 价数)…], "in_zones": {区名: [顶点…]}}。边界顶点不计。"""
    val = np.zeros(nverts, dtype=np.int64)
    edge_count = {}
    for f in faces:
        for i, j in zip(f, tuple(f[1:]) + tuple(f[:1])):
            k = (min(i, j), max(i, j))
            edge_count[k] = edge_count.get(k, 0) + 1
    boundary = np.zeros(nverts, dtype=bool)
    for (i, j), c in edge_count.items():
        val[i] += 1; val[j] += 1
        if c == 1:
            boundary[i] = boundary[j] = True
    poles = [(int(i), int(val[i])) for i in range(nverts) if val[i] not in (0, 4) and not boundary[i]]
    out = {"poles": poles, "in_zones": {}}
    if zones and V is not None:
        V = np.asarray(V, dtype=np.float64)
        for z in zones:
            d = np.linalg.norm(V[[p[0] for p in poles]] - np.asarray(z["center"], dtype=np.float64), axis=1) if poles else np.array([])
            out["in_zones"][z["name"]] = [poles[k][0] for k in np.nonzero(d <= z["radius"])[0]]
    return out


# ---------------- 自检 ----------------

def _wt(V, F):
    h = mm.mesh_health(np.asarray(V), tri_faces(F))
    return bool(h["watertight"] and h["components"] == 1 and h["degenerate_faces"] == 0), h


def selfcheck():
    res = {}
    e = eye_layers(1.0, 0.45, 0.62, 0.08, 0.3)
    res["cornea_bulges"] = bool(e["info"]["cornea_bulge"] > 0.02)
    res["cornea_closed"] = _wt(*e["cornea"])[0]
    sV = e["sclera"][0]
    res["sclera_on_sphere"] = bool(np.abs(np.linalg.norm(sV, axis=1) - 1.0).max() < 1e-9)
    iV = e["iris"][0]
    def _ny(V, F):
        T = tri_faces(F); V = np.asarray(V)
        return float(np.cross(V[T[:, 1]] - V[T[:, 0]], V[T[:, 2]] - V[T[:, 0]])[:, 1].sum())
    res["iris_pupil_face_viewer"] = bool(_ny(*e["iris"]) > 0 and _ny(*e["pupil"]) > 0)
    res["iris_concave"] = bool(iV[-48:, 1].max() < iV[:48, 1].min() and abs(np.linalg.norm(iV[:48], axis=1).mean() - 1.0) < 1e-9)
    rim = iV[-48:]
    res["pupil_slit_shape"] = bool(np.ptp(rim[:, 0]) < 0.5 * np.ptp(rim[:, 2]))
    hs = mm.mesh_health(sV, tri_faces(e["sclera"][1]))
    res["sclera_oriented"] = bool(hs["signed_volume"] > 0 and hs["inconsistent_edges"] == 0)
    for up in (True, False):
        V, F, inner = eyelid_shell(1.0, 0.05, 0.08, 55, 18, 60, upper=up)
        d = np.linalg.norm(V[inner], axis=1)
        ok, h = _wt(V, F)
        res["eyelid_concentric_%s" % ("upper" if up else "lower")] = bool(ok and d.min() >= 1.0 - 1e-9 and d.max() <= 1.05 + 1e-9 and h["signed_volume"] > 0
                                                                          and (V[:, 2].min() >= -1e-9 if up else V[:, 2].max() <= 1e-9))
    Vc, Fc, ic = eyelid_shell(1.0, 0.05, 0.08, 55, 0, 60)
    res["eyelid_closed_meets_axis"] = bool(abs(Vc[ic][:, 2].min()) < 1e-9)
    V, F = leaf_shell(1.0, [(0, 0.15), (0.4, 0.3), (1, 0.02)], 0.06, 0.01, cup=0.3, curl=0.5)
    ok, h = _wt(V, F)
    res["leaf_closed"] = bool(ok and h["signed_volume"] > 0)
    top = V[: len(V) // 2].reshape(20, 11, 3); bot = V[len(V) // 2:].reshape(20, 11, 3)
    tk = np.linalg.norm(top - bot, axis=2)
    res["leaf_thickness_gradient"] = bool(tk[1, 5] > tk[-2, 5] and tk[5, 5] > tk[5, 0] and abs(tk[0, 5] - 0.06) < 1e-9)
    a = [[0, 0, 0], [0.2, -0.6, 0], [0.3, -1.2, 0]]; b = [[0, 0, 0], [0.7, -0.5, 0], [1.1, -0.9, 0]]
    V, F = membrane_patch(a, b, sag=0.2)
    ok, h = _wt(V, F)
    res["membrane_watertight"] = bool(ok and h["signed_volume"] > 0)
    chord = 0.5 * (np.array(a[-1]) + np.array(b[-1]))
    dfree = np.linalg.norm(V - chord, axis=1).min()
    res["membrane_free_edge_sags"] = bool(dfree > 0.05)
    res["membrane_attached_to_bones"] = bool(np.linalg.norm(V - np.array(a[-1]), axis=1).min() < 0.02 and np.linalg.norm(V - np.array(b[1]), axis=1).min() < 0.05)
    V4, F4 = membrane_patch([[0, 0, 0], [0, -1, 0]], [[0.5, 0, 0], [0.5, -1, 0]], sag=0.1, slack=0.2, normal_hint=(0, 0, -1))
    res["membrane_slack_side"] = bool(V4[:, 2].min() < -0.05 and V4[:, 2].max() < 0.03 and _wt(V4, F4)[0])
    V, F, fx = feather_mesh(1.0, 0.05, 0.12)
    ok, h = _wt(V, F)
    top = fx["top_sheet"]
    res["feather_watertight"] = bool(ok and h["signed_volume"] > 0)
    res["feather_asymmetric_vanes"] = bool(abs(top[12, -1, 0]) < 0.6 * abs(top[12, 0, 0]) and top[12, -1, 0] > 0 > top[12, 0, 0])
    res["feather_rachis_thickest"] = bool(top[12, 5, 2] - V[:, 2].min() > 0.005 and abs(np.ptp(V[np.abs(V[:, 0] - top[12, -1, 0]) < 1e-12][:, 2])) < 1e-12)
    res["feather_calamus_bare"] = bool(np.ptp(top[1, :, 0]) < 0.02)
    roots = np.stack([np.linspace(0, 1, 9), np.zeros(9), np.zeros(9)], axis=1)
    M = fan_matrices(roots, [0, -1, 0], [1, -0.3, 0], [0, 0, 1], stagger_deg=8)
    ang = [math.degrees(math.atan2(M[i, 0, 1], -M[i, 1, 1])) for i in range(9)]
    R = M[:, :3, :3]
    res["fan_monotonic_spread"] = bool(all(np.diff(ang) > 0) and np.abs(np.einsum("nij,nkj->nik", R, R) - np.eye(3)).max() < 1e-9)
    res["fan_overlap_order"] = bool(all(np.diff(M[:, 2, 3]) > 0))
    for k in ("incisor", "canine", "peg", "premolar", "molar"):
        V, F = tooth_mesh(k, 0.01, 0.02, 0.008)
        ok, h = _wt(V, F)
        res["tooth_%s" % k] = bool(ok and h["signed_volume"] > 0 and V[:, 2].min() < 0 < V[:, 2].max())
    arch = dental_arch(0.08, 0.06, [{"kind": "incisor", "count": 3, "width": 0.006, "height": 0.01, "depth": 0.004},
                                    {"kind": "canine", "count": 1, "width": 0.008, "height": 0.02, "depth": 0.008},
                                    {"kind": "molar", "count": 4, "width": 0.009, "height": 0.008, "depth": 0.008}])
    P = np.array([t["position"] for t in arch if t["side"] == "L"])
    res["arch_count_and_order"] = bool(len(arch) == 16 and all(np.diff(P[:, 0]) > 0) and all(np.diff(P[:, 1]) < 0))
    gaps = np.linalg.norm(np.diff(P, axis=0), axis=1)
    res["arch_no_overlap"] = bool(gaps.min() >= 0.006 - 1e-6)
    res["arch_mirrored"] = bool(np.allclose(sorted(t["position"][0] for t in arch if t["side"] == "R"), sorted(-p for p in P[:, 0])))
    st = [{"center": [0, 0, z], "half_width": 0.1, "half_height": 0.1} for z in (0, 0.2, 0.4, 0.45, 0.5, 0.55, 0.6, 0.8, 1.0)]
    V, Q, T = gm.sweep_mesh(st, 16)
    faces = [tuple(q) for q in Q] + [tuple(t) for t in T]
    rs = ring_stations(V, faces, [0, 0, 0.5], [0, 0, 1], 0.08)
    res["ring_count"] = bool(rs["rings"] == 3 and rs["aligned"] and rs["quad_fraction"] == 1.0 and len(set(rs["per_azimuth"])) == 1)
    res["ring_count_wider_band"] = bool(ring_stations(V, faces, [0, 0, 0.5], [0, 0, 1], 0.12)["rings"] == 5)
    th = 0.6; c_, s_ = math.cos(th), math.sin(th)
    Vt = V.copy(); ang = th * (V[:, 2] - 0.5) * 8          # 沿轴扭转网格：布线不再垂直于骨轴
    Vt[:, 0] = V[:, 0] * np.cos(ang) - V[:, 1] * np.sin(ang); Vt[:, 1] = V[:, 0] * np.sin(ang) + V[:, 1] * np.cos(ang)
    res["ring_misaligned_flagged"] = bool(not ring_stations(Vt, faces, [0, 0, 0.5], [0, 0, 1], 0.12)["aligned"])
    pv = pole_vertices(len(V), faces, [{"name": "joint", "center": [0, 0, 0.5], "radius": 0.2}, {"name": "cap", "center": [0, 0, 0], "radius": 0.05}], V)
    res["poles_found"] = bool(len(pv["poles"]) == 2 and pv["in_zones"]["joint"] == [] and len(pv["in_zones"]["cap"]) == 1)
    bad = 0
    for fn, args in ((eye_layers, (1.0, 1.2, 1.0, 0.1, 0.1)), (eye_layers, (1.0, 0.4, 0.3, 0.1, 0.1)), (eyelid_shell, (1.0, 0.05, 0.08, 55, 70, 60)),
                     (tooth_mesh, ("fang", 1, 1, 1)), (dental_arch, (0.02, 0.01, [{"kind": "molar", "count": 9, "width": 0.01, "height": 1, "depth": 1}])),
                     (membrane_patch, ([[0, 0, 0], [1, 0, 0]], [[0, 0, 0], [1, 0, 0]])), (leaf_shell, (1.0, [(0, 1), (1, 1)], 0.0, 0.1))):
        try:
            fn(*args)
        except ValueError:
            bad += 1
    res["bad_inputs_rejected"] = bad == 7
    return res



if __name__ == "__main__":
    if len(sys.argv) > 1 and sys.argv[1] == "selfcheck":
        r = selfcheck()
        print(json.dumps(r, ensure_ascii=False, indent=1))
        sys.exit(0 if all(r.values()) else 1)
    print(__doc__)
    sys.exit(2)
