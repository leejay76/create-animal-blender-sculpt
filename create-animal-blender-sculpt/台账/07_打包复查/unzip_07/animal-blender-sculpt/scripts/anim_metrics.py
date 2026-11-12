#!/usr/bin/env python3
"""anim_metrics.py —— 动画校验的数值内核（细则 07 §8.7、§8.7A）：只处理数组，不依赖 Blender。

输入由 bl_rig_checks.py 在 Blender 内逐帧采样得到：足端世界位置 (帧, 3)、各骨局部旋转四元数 (帧, 骨, 4；w 在前)、
局部欧拉角 (帧, 骨, 3；度)、骨头世界位置 (帧, 骨, 3)。循环片段的采样帧为 1…N+1（首尾两帧应相同）。
函数：stance_analysis、phase_errors、duty_errors、speed_error、loop_closure、rotation_flips、accel_spikes、limit_violations、
variance_ratio、support_polygon_margin。
用法：python anim_metrics.py selfcheck
"""
import json
import math
import sys

import numpy as np

sys.dont_write_bytecode = True


def stance_analysis(P, ground_z, height_tol, speed_tol=None, body_velocity=None, loop=True):
    """足端的支撑相分析。P：(n, 3) 足端世界位置，循环片段不含重复的末帧。body_velocity：原地循环片段的身体世界速度（长度每帧），
    给出时累加到足端位置上，使支撑相的足在世界中静止。speed_tol 缺省取最大帧间位移的十分之一。
    返回 {"stance"（布尔数组）, "duty", "touchdown_phase"（各次触地的相位）, "max_slide"（各支撑区间内相对区间首帧的最大位移）,
    "max_height_err"（支撑相内足端与地面高度差的最大绝对值）, "intervals"}。"""
    P = np.asarray(P, dtype=np.float64).copy()
    n = len(P)
    if n < 3:
        raise ValueError("INPUT_ERROR: 帧数过少")
    if body_velocity is not None:
        P = P + np.asarray(body_velocity, dtype=np.float64)[None, :] * np.arange(n)[:, None]
    nxt = np.roll(P, -1, axis=0) if loop else np.vstack([P[1:], P[-1:]])
    step = nxt - P
    if loop and body_velocity is not None:
        step[-1] = step[-1] + np.asarray(body_velocity, dtype=np.float64) * n     # 回绕一帧时补上一个周期的身体位移
    speed = np.linalg.norm(step, axis=1)
    st = float(speed_tol) if speed_tol is not None else max(0.1 * float(speed.max()), 1e-12)
    stance = (np.abs(P[:, 2] - ground_z) <= height_tol) & (speed <= st)
    if not stance.any():
        return {"stance": stance, "duty": 0.0, "touchdown_phase": [], "max_slide": None, "max_height_err": None, "intervals": []}
    idx = list(range(n))
    start = 0
    if loop and stance.all():
        intervals = [idx]
    else:
        if loop:
            start = next(i for i in range(n) if not stance[i])           # 从一个摆动帧起算，避免把跨越首尾的支撑区间拆成两段
        order = [(start + k) % n for k in range(n)] if loop else idx
        intervals, cur = [], []
        for i in order:
            if stance[i]:
                cur.append(i)
            elif cur:
                intervals.append(cur); cur = []
        if cur:
            intervals.append(cur)
    slide = 0.0
    for iv in intervals:
        Q = P[iv].copy()
        if loop and body_velocity is not None:                            # 跨越首尾的区间：回绕后的帧再加一个周期的身体位移
            wrap = np.array([1.0 if (k > 0 and iv[k] < iv[0]) else 0.0 for k in range(len(iv))])
            Q = Q + wrap[:, None] * np.asarray(body_velocity, dtype=np.float64)[None, :] * n
        slide = max(slide, float(np.linalg.norm(Q - Q[0], axis=1).max()))
    return {"stance": stance, "duty": float(stance.mean()), "touchdown_phase": [float(iv[0] / n) for iv in intervals], "max_slide": slide,
            "max_height_err": float(np.abs(P[stance, 2] - ground_z).max()), "intervals": [[int(iv[0]), int(iv[-1])] for iv in intervals]}


def _circ(d):
    return float((d + 0.5) % 1.0 - 0.5)


def phase_errors(measured, expected, reference=None):
    """落足相位误差（以周期为单位的环向差）。measured、expected：{足名: 相位}；相位以 reference 足为零点比较（缺省取 expected 的第一个键），
    因为循环的起始帧可以任取。返回 {足名: 误差}。"""
    keys = list(expected)
    ref = reference or keys[0]
    return {k: abs(_circ((measured[k] - measured[ref]) - (expected[k] - expected[ref]))) for k in keys}


def duty_errors(measured, expected):
    """占空比与步态表之差。expected 为单个数值或 {足名: 数值}。"""
    return {k: abs(float(v) - float(expected[k] if isinstance(expected, dict) else expected)) for k, v in measured.items()}


def speed_error(stride, speed, period_s):
    """速度一致：步幅与 v·T 的相对偏差。"""
    vt = float(speed) * float(period_s)
    if vt <= 0:
        raise ValueError("INPUT_ERROR: 速度与周期须为正")
    return abs(float(stride) - vt) / vt


def quat_angle_deg(q1, q2):
    """两个单位四元数之间的旋转角（度）；q 与 −q 表示同一旋转。"""
    d = np.abs(np.sum(np.asarray(q1, dtype=np.float64) * np.asarray(q2, dtype=np.float64), axis=-1))
    return np.degrees(2.0 * np.arccos(np.clip(d, 0.0, 1.0)))


def loop_closure(Q, H):
    """循环闭合：首帧与末帧（第 N+1 帧）之间，各骨局部旋转的最大差（度）与骨头世界位置的最大差。Q：(n, B, 4)；H：(n, B, 3)。"""
    Q = np.asarray(Q, dtype=np.float64); H = np.asarray(H, dtype=np.float64)
    return {"rot_max_deg": float(quat_angle_deg(Q[0], Q[-1]).max()), "pos_max": float(np.linalg.norm(H[0] - H[-1], axis=1).max())}


def rotation_flips(Q, max_step_deg=90.0):
    """旋转翻转：相邻帧之间某骨的局部旋转变化超过 max_step_deg 的次数与位置 [(帧序号, 骨序号)…]。"""
    Q = np.asarray(Q, dtype=np.float64)
    a = quat_angle_deg(Q[1:], Q[:-1])
    w = np.argwhere(a > max_step_deg)
    return {"count": int(len(w)), "where": [(int(f) + 1, int(b)) for f, b in w[:50]], "max_step_deg": float(a.max()) if a.size else 0.0}


def accel_spikes(Q, factor=5.0, floor_deg=0.05):
    """平滑性：逐骨逐帧的角加速度（相邻两步角速度之差，度每帧平方）超过该骨中位数 factor 倍的尖峰。
    中位数低于 floor_deg 的骨按 floor_deg 计，避免几乎不动的骨报出大量尖峰。返回 [(帧序号, 骨序号, 倍数)…]，按倍数从大到小。"""
    Q = np.asarray(Q, dtype=np.float64)
    if len(Q) < 4:
        return []
    v = quat_angle_deg(Q[1:], Q[:-1])
    acc = np.abs(np.diff(v, axis=0))
    med = np.maximum(np.median(acc, axis=0), floor_deg)
    ratio = acc / med[None, :]
    w = np.argwhere(ratio > factor)
    out = [(int(f) + 1, int(b), float(ratio[f, b])) for f, b in w]
    return sorted(out, key=lambda x: -x[2])[:100]


def limit_violations(E, limits, tol_deg=0.5):
    """关节限位：E (n, B, 3) 为各骨局部欧拉角（度，XYZ）；limits：{骨序号: {"x": [lo, hi], "y": […], "z": […]}}（只列有限位的轴）。
    返回超限的 [(帧序号, 骨序号, 轴, 角度, 下限, 上限)…]。"""
    E = np.asarray(E, dtype=np.float64)
    out = []
    for b, lim in limits.items():
        for ax, (lo, hi) in lim.items():
            a = E[:, int(b), "xyz".index(ax)]
            for f in np.nonzero((a < lo - tol_deg) | (a > hi + tol_deg))[0]:
                out.append((int(f), int(b), ax, float(a[f]), float(lo), float(hi)))
    return out


def variance_ratio(a, b):
    """头部稳定：序列 a 的方差与序列 b 的方差之比（b 的方差为零时返回 None）。"""
    va, vb = float(np.var(np.asarray(a, dtype=np.float64), axis=0).sum()), float(np.var(np.asarray(b, dtype=np.float64), axis=0).sum())
    return None if vb <= 1e-30 else va / vb


def support_polygon_margin(com_xy, feet_xy):
    """支撑多边形：重心的水平投影到触地足凸包的有符号距离（内部为正）。触地足少于 3 个时退化为到线段或点的距离并取负。"""
    c = np.asarray(com_xy, dtype=np.float64); F = np.asarray(feet_xy, dtype=np.float64)
    if len(F) == 0:
        return None
    if len(F) == 1:
        return -float(np.linalg.norm(c - F[0]))
    if len(F) == 2:
        d = F[1] - F[0]
        u = float(np.clip((c - F[0]) @ d / max(float(d @ d), 1e-30), 0.0, 1.0))
        return -float(np.linalg.norm(c - (F[0] + u * d)))
    # 单调链凸包
    pts = sorted(map(tuple, F.tolist()))
    def cross(o, a, b):
        return (a[0] - o[0]) * (b[1] - o[1]) - (a[1] - o[1]) * (b[0] - o[0])
    lower, upper = [], []
    for p in pts:
        while len(lower) >= 2 and cross(lower[-2], lower[-1], p) <= 0:
            lower.pop()
        lower.append(p)
    for p in reversed(pts):
        while len(upper) >= 2 and cross(upper[-2], upper[-1], p) <= 0:
            upper.pop()
        upper.append(p)
    H = np.array(lower[:-1] + upper[:-1])
    if len(H) < 3:
        return support_polygon_margin(c, H)
    dmin, inside = np.inf, True
    for i in range(len(H)):
        a, b = H[i], H[(i + 1) % len(H)]
        e = b - a
        s = e[0] * (c[1] - a[1]) - e[1] * (c[0] - a[0])                  # 逆时针凸包：内部点在各边左侧
        inside = inside and s >= 0
        u = float(np.clip((c - a) @ e / max(float(e @ e), 1e-30), 0.0, 1.0))
        dmin = min(dmin, float(np.linalg.norm(c - (a + u * e))))
    return dmin if inside else -dmin


def selfcheck():
    res = {}
    n = 24
    t = np.arange(n) / n
    def foot(phase, duty=0.75, stride=0.3, lift=0.05, slide=0.0):
        p = (t - phase) % 1.0
        y = np.where(p < duty, stride * (0.5 - p / duty), stride * (-0.5 + (p - duty) / (1 - duty)))      # 原地循环：支撑相向后匀速
        z = np.where(p < duty, 0.0, lift * np.sin(math.pi * (p - duty) / (1 - duty)))
        y = y + np.where(p < duty, slide * p / duty, 0.0)
        return np.stack([np.zeros(n), y, z], axis=1)
    bv = [0.0, 0.3 / (0.75 * n), 0.0]
    a = stance_analysis(foot(0.0), 0.0, 0.004, body_velocity=bv)
    b = stance_analysis(foot(0.5), 0.0, 0.004, body_velocity=bv)
    res["stance_duty"] = bool(abs(a["duty"] - 0.75) < 0.05 and abs(b["duty"] - 0.75) < 0.05)
    res["stance_no_slide"] = bool(a["max_slide"] < 1e-9 and b["max_slide"] < 1e-9 and a["max_height_err"] < 1e-12)
    res["stance_touchdown"] = bool(len(a["touchdown_phase"]) == 1 and abs(_circ(a["touchdown_phase"][0] - 0.0)) < 0.05 and abs(_circ(b["touchdown_phase"][0] - 0.5)) < 0.05)
    s = stance_analysis(foot(0.0, slide=0.02), 0.0, 0.004, speed_tol=0.01, body_velocity=bv)
    res["slide_detected"] = bool(0.015 < s["max_slide"] < 0.025)
    hi = foot(0.0); hi[:, 2] += 0.003
    res["height_err_detected"] = bool(abs(stance_analysis(hi, 0.0, 0.004, body_velocity=bv)["max_height_err"] - 0.003) < 1e-9)
    pe = phase_errors({"a": 0.30, "b": 0.82, "c": 0.05}, {"a": 0.0, "b": 0.5, "c": 0.75})
    res["phase_errors"] = bool(abs(pe["a"]) < 1e-12 and abs(pe["b"] - 0.02) < 1e-9 and abs(pe["c"] - 0.0) < 1e-9)
    res["duty_speed"] = bool(abs(duty_errors({"a": 0.7}, 0.65)["a"] - 0.05) < 1e-12 and abs(speed_error(0.3, 0.36, 0.8) - abs(0.3 - 0.288) / 0.288) < 1e-12)
    def qz(deg):
        r = math.radians(deg) / 2.0
        return [math.cos(r), 0.0, 0.0, math.sin(r)]
    Q = np.array([[qz(10 * math.sin(2 * math.pi * k / n)), qz(0)] for k in range(n + 1)])
    H = np.zeros((n + 1, 2, 3))
    lc = loop_closure(Q, H)
    Qb = Q.copy(); Qb[-1, 0] = qz(3.0)
    res["loop_closure"] = bool(lc["rot_max_deg"] < 1e-6 and abs(loop_closure(Qb, H)["rot_max_deg"] - 3.0) < 1e-6)
    Qf = Q.copy(); Qf[7, 1] = qz(170.0)
    res["rotation_flips"] = bool(rotation_flips(Q)["count"] == 0 and rotation_flips(Qf)["count"] == 2 and rotation_flips(np.array([[qz(0)], [[-1.0, 0, 0, 0]]]))["count"] == 0)
    Qs = Q.copy(); Qs[12, 0] = qz(10 * math.sin(2 * math.pi * 12 / n) + 8.0)
    sp = accel_spikes(Qs)
    res["accel_spikes"] = bool(len(accel_spikes(Q)) == 0 and len(sp) >= 1 and sp[0][1] == 0 and 10 <= sp[0][0] <= 13)
    E = np.zeros((5, 2, 3)); E[3, 1, 0] = 150.0
    lv = limit_violations(E, {1: {"x": [-10, 140]}})
    res["limit_violations"] = bool(len(lv) == 1 and lv[0][:3] == (3, 1, "x") and len(limit_violations(E, {1: {"x": [-10, 150.4]}})) == 0)
    res["variance_ratio"] = bool(abs(variance_ratio([0, 1, 0, 1], [0, 2, 0, 2]) - 0.25) < 1e-12 and variance_ratio([0, 1], [3, 3]) is None)
    sq = [[0, 0], [1, 0], [1, 1], [0, 1]]
    res["support_polygon"] = bool(abs(support_polygon_margin([0.5, 0.5], sq) - 0.5) < 1e-12 and abs(support_polygon_margin([1.5, 0.5], sq) + 0.5) < 1e-12
                                  and abs(support_polygon_margin([0.5, 1.0], [[0, 0], [1, 0]]) + 1.0) < 1e-12)
    try:
        stance_analysis(np.zeros((2, 3)), 0, 0.1); res["bad_inputs_rejected"] = False
    except ValueError:
        res["bad_inputs_rejected"] = True
    return res


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    if argv[:1] == ["selfcheck"]:
        r = selfcheck()
        print(json.dumps(r, ensure_ascii=False, indent=1))
        return 0 if all(r.values()) else 1
    print(__doc__)
    return 2


if __name__ == "__main__":
    sys.exit(main())
