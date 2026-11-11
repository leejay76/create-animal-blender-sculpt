#!/usr/bin/env python3
"""spring_sim.py —— 次级运动的弹簧骨链模拟（细则 07 §6.7）：垂皮、长耳、鬃毛、尾毛、触须等骨链跟随主体运动的滞后与摆动。
纯 Python + numpy，不依赖 Blender，可单独运行自检。Blender 侧由 bl_secondary.py 读取根骨逐帧变换、调用本文件、把结果烘焙为 DEF 骨关键帧。

  simulate_chain    骨链质点的阻尼弹簧模拟（位置式积分 + 段长约束）：每个关节被拉向“随父段刚性运动时应在的位置”，并受重力与阻尼；段长严格保持。
  simulate_loop     循环片段：重复播放根运动若干周期直到首尾状态闭合，再取最后一个周期（保证循环连续）。
  chain_quaternions 由模拟位置求每段相对其静止方向的最小旋转
  engine_config     引擎侧弹簧骨的配置数据（采用“引擎侧物理骨”方案时随交付说明提供；物理设置不随 glb 导出）
参数（刚度、阻尼、重力系数、子步数）写在规格文件 rig.secondary_motion.items，由参考视频或目标观感标定；本文件不含资产数值。
命令行：python spring_sim.py selfcheck   退出码 0 通过，1 不通过
"""
import json
import math
import sys

import numpy as np

import gen_math as gm


def _constrain(p, lengths, iterations=4):
    for _ in range(iterations):
        for i in range(1, len(p)):
            d = p[i] - p[i - 1]
            n = np.linalg.norm(d)
            if n < 1e-12:
                d, n = np.array([0.0, 0.0, -1.0]), 1.0
            p[i] = p[i - 1] + d / n * lengths[i - 1]
    return p


def simulate_chain(rest_local, root_frames, stiffness, damping, gravity=(0.0, 0.0, 0.0), fps=30, substeps=4, state=None):
    """rest_local：(k+1, 3) 骨链各关节在根骨局部坐标系中的静止位置（第 0 个为链根）；
    root_frames：[(R (3,3), t (3,))…] 每帧根骨（链所挂的父骨）的世界旋转与平移；
    stiffness：0–1，每个子步把关节拉向刚性目标的比例（越大越硬）；damping：0–1，速度衰减比例；gravity：世界加速度向量（长度单位每秒平方）。
    返回 (positions (帧数, k+1, 3), state)。state 可传入下一次调用以延续（用于循环预热）。"""
    R0 = np.asarray(rest_local, dtype=np.float64)
    if R0.ndim != 2 or len(R0) < 2:
        raise ValueError("INPUT_ERROR: 骨链至少 2 个关节")
    if not (0.0 < stiffness <= 1.0) or not (0.0 <= damping < 1.0):
        raise ValueError("INPUT_ERROR: stiffness 须在 (0, 1]，damping 须在 [0, 1)")
    if not root_frames:
        raise ValueError("INPUT_ERROR: 没有根骨帧")
    lengths = np.linalg.norm(np.diff(R0, axis=0), axis=1)
    if (lengths < 1e-12).any():
        raise ValueError("INPUT_ERROR: 骨链有零长度段")
    g = np.asarray(gravity, dtype=np.float64)
    dt = 1.0 / (fps * substeps)
    Rm, t = root_frames[0]
    rigid = lambda Rm, t: (R0 @ np.asarray(Rm, dtype=np.float64).T) + np.asarray(t, dtype=np.float64)
    if state is None:
        p = rigid(Rm, t); prev = p.copy()
    else:
        p, prev = state[0].copy(), state[1].copy()
    out = np.zeros((len(root_frames), len(R0), 3))
    last = root_frames[0]
    for f, (Rm, t) in enumerate(root_frames):
        Ra, ta = np.asarray(last[0], dtype=np.float64), np.asarray(last[1], dtype=np.float64)
        Rb, tb = np.asarray(Rm, dtype=np.float64), np.asarray(t, dtype=np.float64)
        for s in range(substeps):
            a = (s + 1) / substeps
            tgt = (R0 @ ((1 - a) * Ra + a * Rb).T) + ((1 - a) * ta + a * tb)   # 子步内根变换线性过渡（帧间转角小，足够）
            vel = (p - prev) * (1.0 - damping)
            prev = p.copy()
            p = p + vel + g * dt * dt
            p[0] = tgt[0]
            for i in range(1, len(p)):
                goal = p[i - 1] + (tgt[i] - tgt[i - 1])     # 随父段刚性运动时应在的位置
                p[i] = p[i] + stiffness * (goal - p[i])
            p = _constrain(p, lengths)
        out[f] = p
        last = (Rm, t)
    return out, (p, prev)


def simulate_loop(rest_local, root_frames, stiffness, damping, gravity=(0.0, 0.0, 0.0), fps=30, substeps=4, max_cycles=12, tol=None):
    """root_frames 为一个循环周期（首尾帧姿势相同；带根运动时由调用方先去掉根位移）。预热到相邻两个周期的末帧状态之差小于 tol
    （缺省为链长的 0.1%），返回最后一个周期的位置、所用周期数与闭合误差。未收敛时 converged=False，由调用方加大阻尼或刚度。"""
    R0 = np.asarray(rest_local, dtype=np.float64)
    total = float(np.linalg.norm(np.diff(R0, axis=0), axis=1).sum())
    tol = 1e-3 * total if tol is None else tol
    state, prev_end, err = None, None, math.inf
    for c in range(1, max_cycles + 1):
        pos, state = simulate_chain(R0, root_frames, stiffness, damping, gravity, fps, substeps, state)
        if prev_end is not None:
            err = float(np.abs(pos[-1] - prev_end).max())
            if err < tol:
                return pos, {"cycles": c, "closure_error": err, "converged": True}
        prev_end = pos[-1].copy()
    return pos, {"cycles": max_cycles, "closure_error": err, "converged": False}


def chain_quaternions(rest_world_dirs, positions):
    """rest_world_dirs：(k, 3) 各段在“随根刚性运动”时的世界方向（逐帧给出时为 (帧数, k, 3)）；positions：(帧数, k+1, 3)。
    返回 (帧数, k, 4) 的四元数 (w, x, y, z)：把刚性方向转到模拟方向的最小旋转（世界空间增量旋转）。"""
    Pn = np.asarray(positions, dtype=np.float64)
    D = np.diff(Pn, axis=1)
    Rd = np.asarray(rest_world_dirs, dtype=np.float64)
    if Rd.ndim == 2:
        Rd = np.broadcast_to(Rd, D.shape)
    Q = np.zeros(D.shape[:2] + (4,))
    for f in range(D.shape[0]):
        for i in range(D.shape[1]):
            Q[f, i] = gm.quat_between(Rd[f, i], D[f, i])
    return Q


def engine_config(items):
    """采用引擎侧弹簧骨方案时的配置数据。items：规格文件 rig.secondary_motion.items
    [{"chain": [骨名…], "stiffness", "damping", "gravity_scale", "collision": [{"bone","radius","height"}], "limit_deg"}]。
    字段名为通用描述，按目标引擎的物理骨组件（以其当前文档为准）逐项对应填写。"""
    out = []
    for it in items:
        if len(it.get("chain", [])) < 2:
            raise ValueError("INPUT_ERROR: 次级运动骨链至少 2 根骨")
        out.append({"root_bone": it["chain"][0], "end_bone": it["chain"][-1], "bones": list(it["chain"]),
                    "stiffness": float(it["stiffness"]), "damping": float(it["damping"]), "gravity_scale": float(it.get("gravity_scale", 1.0)),
                    "angle_limit_deg": it.get("limit_deg"), "collision_capsules": it.get("collision", [])})
    return {"type": "spring_bone_chains", "note": "物理骨设置不随 glb 导出；在目标引擎中按本数据配置后，用压力姿势与标准动作集复检穿插", "chains": out}


# ---------------- 自检 ----------------

def selfcheck():
    res = {}
    rest = np.stack([np.zeros(6), np.zeros(6), -0.1 * np.arange(6)], axis=1)
    I = np.eye(3)
    still = [(I, np.zeros(3))] * 40
    pos, _ = simulate_chain(rest, still, 0.3, 0.2)
    res["rest_stays"] = bool(np.abs(pos[-1] - rest).max() < 1e-9)
    n = 60
    osc = [(I, np.array([0.1 * math.sin(2 * math.pi * f / n), 0.0, 0.0])) for f in range(n)]
    pos, _ = simulate_chain(rest, osc + osc, 0.25, 0.15)
    seg = np.linalg.norm(np.diff(pos, axis=1), axis=2)
    res["lengths_preserved"] = bool(np.abs(seg - 0.1).max() < 1e-6)
    res["root_pinned"] = bool(np.allclose(pos[:, 0, 0], [o[1][0] for o in osc + osc]))
    tip = pos[n:, -1, 0]; root = pos[n:, 0, 0]
    lag = (int(np.argmax(tip)) - int(np.argmax(root))) % n
    res["tip_lags_root"] = bool(0 < lag < n // 2)
    soft, _ = simulate_chain(rest, osc + osc, 0.08, 0.15)
    hard, _ = simulate_chain(rest, osc + osc, 0.9, 0.15)
    dev = lambda P_: float(np.abs(P_[n:, -1, 0] - P_[n:, 0, 0]).max())
    res["stiffness_reduces_swing"] = bool(dev(hard) < dev(soft))
    lp, info = simulate_loop(rest, osc, 0.25, 0.3)
    res["loop_converges"] = bool(info["converged"] and info["closure_error"] < 1e-3 * 0.5)
    first_step = float(np.abs(lp[0] - lp[-1]).max())
    typical = float(np.abs(np.diff(lp, axis=0)).max())
    res["loop_seam_smooth"] = bool(first_step <= 1.5 * typical)
    hang, _ = simulate_chain(np.stack([0.1 * np.arange(6), np.zeros(6), np.zeros(6)], axis=1), [(I, np.zeros(3))] * 200, 0.02, 0.1, gravity=(0, 0, -9.8))
    res["gravity_droops"] = bool(hang[-1, -1, 2] < -0.05 and np.abs(np.linalg.norm(np.diff(hang[-1], axis=0), axis=1) - 0.1).max() < 1e-6)
    Q = chain_quaternions(np.tile([0, 0, -1.0], (5, 1)), pos[n:n + 2])
    d = gm.quat_rotate(Q[1, 4], [0, 0, -1.0])
    res["quaternions_reproduce_direction"] = bool(np.allclose(d, np.diff(pos[n + 1], axis=0)[4] / 0.1, atol=1e-6) and np.allclose(np.linalg.norm(Q, axis=2), 1.0))
    cfg = engine_config([{"chain": ["DEF-ear_01.L", "DEF-ear_02.L"], "stiffness": 0.3, "damping": 0.2}])
    res["engine_config"] = bool(cfg["chains"][0]["root_bone"] == "DEF-ear_01.L" and cfg["chains"][0]["gravity_scale"] == 1.0)
    bad = 0
    for fn, args in ((simulate_chain, (rest[:1], still, 0.3, 0.2)), (simulate_chain, (rest, still, 0.0, 0.2)), (simulate_chain, (rest, [], 0.3, 0.2)),
                     (engine_config, ([{"chain": ["a"], "stiffness": 1, "damping": 0}],))):
        try:
            fn(*args)
        except ValueError:
            bad += 1
    res["bad_inputs_rejected"] = bad == 4
    return res


if __name__ == "__main__":
    if len(sys.argv) > 1 and sys.argv[1] == "selfcheck":
        r = selfcheck()
        print(json.dumps(r, ensure_ascii=False, indent=1))
        sys.exit(0 if all(r.values()) else 1)
    print(__doc__)
    sys.exit(2)
