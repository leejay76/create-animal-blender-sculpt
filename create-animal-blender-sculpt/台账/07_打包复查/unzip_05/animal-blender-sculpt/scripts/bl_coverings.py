#!/usr/bin/env python3
"""bl_coverings.py —— 阶段 S6 体表覆盖层：全身连续方向场、单元模板的实例化铺设（羽、鳞、甲片）、毛发卡片、离线毛发（依赖 bpy）。

顺序固定（细则 02 §8、04 §5、05 §8.1）：裸体皮肤已冻结 → build_direction_field 建方向场并验收 → 单元模板先单独验收
→ scatter_units 或 build_hair_cards 按体区铺设 → bl_checks.check_root_anchors 与层叠互穿检查 → 压力姿势回归。
规格文件字段 coverings：
  direction_guides：{对象名: [{"point":[x,y,z], "dir":[dx,dy,dz]}…]}（毛流、羽向、鳞向的导向，取自参考图与该物种的毛旋分缝规律）
  layers：[{"id","host","region_group","kind":"units|cards","template":模板对象名,"spacing","scale","scale_gradient":{"group":顶点组,"min","max"},
            "lift_deg","embed","jitter_deg","seed","length","width","segments","droop","taper"}]
间距、长度、外翘角、嵌入深度来自参考图实测与细则门限，不写在本脚本里。铺设结果是一个 COVER_ 前缀的网格对象（实例已实化，便于导出与权重转移）。
适用版本：Blender 3.0 及以上。运行验证范围见 references/blender-implementation.md §9；方向场、点阵与实例矩阵的计算在 gen_math.py（已在无 Blender 环境自检）。
"""
import numpy as np

import bl_util as bu
import gen_math as gm

bpy = bu.bpy
FLOW_ATTR = "abs_flow"


def build_direction_field(host_name, guides, iterations=300):
    """由导向向量扩散出全表面方向场，写入网格的点属性 abs_flow（FLOAT_VECTOR），并返回覆盖率与导向一致性。
    guides：[{"point": 世界坐标, "dir": 世界方向}]，每个导向吸附到最近顶点。导向少于 3 个时拒绝（无法约束全身）。"""
    bu.need_bpy()
    o = bu.obj(host_name)
    if len(guides) < 3:
        raise ValueError("INPUT_ERROR: 导向向量少于 3 个")
    V, F, N = bu.base_arrays(o)
    M = np.array(o.matrix_world); Mi3 = np.array(o.matrix_world.inverted().to_3x3())
    Vw = V @ M[:3, :3].T + M[:3, 3]
    g = {}
    for it in guides:
        i = int(np.argmin(np.linalg.norm(Vw - np.asarray(it["point"], dtype=float), axis=1)))
        g[i] = Mi3 @ np.asarray(it["dir"], dtype=float)
    D = gm.diffuse_direction_field(V, F, N, g, iterations)
    me = o.data
    attr = me.attributes.get(FLOW_ATTR)
    if attr is None:
        attr = me.attributes.new(name=FLOW_ATTR, type="FLOAT_VECTOR", domain="POINT")
    attr.data.foreach_set("vector", D.astype(np.float32).reshape(-1))
    me.update()
    covered = float((np.linalg.norm(D, axis=1) > 0.5).mean())
    return {"op": "build", "step": "direction_field", "object": o.name, "guides": len(g), "coverage": covered,
            "ok": covered > 0.999, "note": "覆盖率不足说明存在与导向不连通的表面：补导向或检查皮肤是否为单一连通分量"}


def read_direction_field(o):
    attr = o.data.attributes.get(FLOW_ATTR)
    if attr is None:
        raise ValueError("INPUT_ERROR: 对象 %r 还没有方向场，先运行 build_direction_field" % o.name)
    D = np.empty(len(o.data.vertices) * 3, dtype=np.float32)
    attr.data.foreach_get("vector", D)
    return D.reshape(-1, 3).astype(np.float64)


def _region_samples(o, layer):
    """在体区内取近似等间距点阵，返回 (点, 法线, 方向, 逐点比例)，均为世界坐标。"""
    V, F, N = bu.base_arrays(o)
    D = read_direction_field(o)
    w = bu.group_weights(o, layer.get("region_group"))
    keepF = F[(w[F] > 0.5).all(axis=1)]
    if len(keepF) == 0:
        raise ValueError("REGION_NOT_FOUND: 体区 %r 内没有面" % layer.get("region_group"))
    M = np.array(o.matrix_world); R = M[:3, :3]
    Vw = V @ R.T + M[:3, 3]
    P, fi = gm.poisson_points(Vw, keepF, float(layer["spacing"]), int(layer.get("seed", 0)))
    tri = keepF[fi]
    fn = np.cross(Vw[tri[:, 1]] - Vw[tri[:, 0]], Vw[tri[:, 2]] - Vw[tri[:, 0]])
    fn /= np.maximum(np.linalg.norm(fn, axis=1), 1e-20)[:, None]
    Dw = (D[tri].mean(axis=1)) @ R.T
    Dw -= (Dw * fn).sum(axis=1)[:, None] * fn
    ok = np.linalg.norm(Dw, axis=1) > 1e-6
    scale = np.full(len(P), float(layer.get("scale", 1.0)))
    sg = layer.get("scale_gradient")
    if sg:  # 大小梯度：按顶点组权重在 min 与 max 之间插值（如关节处鳞变小）
        gw = bu.group_weights(o, sg["group"])[tri].mean(axis=1)
        scale = scale * (sg["min"] + (sg["max"] - sg["min"]) * gw)
    return P[ok], fn[ok], Dw[ok], scale[ok], int((~ok).sum())


def scatter_units(layer, collection="COVERINGS"):
    """把已验收的单元模板（单枚羽、单片鳞、单块甲片）按体区、方向场与间距铺设，实化为一个网格对象。
    模板约定：原点在根部，+Y 为根到梢，+Z 为外表面法向。相邻实例的覆瓦关系由 lift_deg（外翘角）与 spacing 相对模板长度的比例决定。"""
    bu.need_bpy()
    host, tpl = bu.obj(layer["host"]), bu.obj(layer["template"])
    P, Nn, D, S, dropped = _region_samples(host, layer)
    M = gm.instance_matrices(P, Nn, D, float(layer.get("lift_deg", 0.0)), S, float(layer.get("embed", 0.0)),
                             float(layer.get("jitter_deg", 0.0)), int(layer.get("seed", 0)))
    tv = bu.get_vertices(tpl)
    polys = [tuple(p.vertices) for p in tpl.data.polygons]
    n, k = len(M), len(tv)
    hom = np.hstack([tv, np.ones((k, 1))])
    allv = np.einsum("nij,kj->nki", M, hom)[:, :, :3].reshape(-1, 3)
    faces = [tuple(i + a * k for i in p) for a in range(n) for p in polys]
    uvs = None
    if tpl.data.uv_layers.active is not None:
        uv = np.empty(len(tpl.data.loops) * 2, dtype=np.float32)
        tpl.data.uv_layers.active.data.foreach_get("uv", uv)
        uvs = np.tile(uv.reshape(-1, 2), (n, 1))
    o = bu.new_mesh_object("COVER_" + layer["id"], allv, faces, collection, uvs)
    for slot in tpl.material_slots:
        o.data.materials.append(slot.material)
    return {"op": "build", "step": "scatter_units", "object": o.name, "host": host.name, "template": tpl.name, "instances": n,
            "spacing": float(layer["spacing"]), "embed": float(layer.get("embed", 0.0)), "dropped_no_direction": dropped,
            "root_points": P.tolist() if n <= 2000 else None,
            "note": "铺设后运行 bl_checks.check_root_anchors（根部嵌入）与 bl_measure.bvh_overlap（层叠互穿）"}


def build_hair_cards(layer, collection="COVERINGS"):
    """按体区与方向场生成毛发卡片（实时版路线，细则 03 §7.7）。每张卡片根部嵌入皮肤，沿方向场伸出并下垂，带 0–1 的根梢 UV。"""
    bu.need_bpy()
    host = bu.obj(layer["host"])
    P, Nn, D, S, dropped = _region_samples(host, layer)
    rng = np.random.default_rng(int(layer.get("seed", 0)))
    jit = np.radians(float(layer.get("jitter_deg", 0.0)))
    Vs, Fs, UVs, off = [], [], [], 0
    for p, nrm, d, s in zip(P, Nn, D, S):
        if jit:
            a = jit * (rng.random() * 2 - 1)
            x = np.cross(d, nrm)
            d = np.cos(a) * d + np.sin(a) * x
        v, q, uv = gm.card_strip(p - float(layer.get("embed", 0.0)) * nrm, d, nrm, float(layer["length"]) * s, float(layer["width"]) * s,
                                 int(layer.get("segments", 4)), float(layer.get("lift_deg", 20.0)), float(layer.get("droop", 0.0)),
                                 float(layer.get("taper", 0.6)))
        Vs.append(v); Fs += [tuple(int(i) + off for i in f) for f in q]
        UVs.append(uv[q.reshape(-1)])
        off += len(v)
    o = bu.new_mesh_object("COVER_" + layer["id"], np.vstack(Vs), Fs, collection, np.vstack(UVs))
    return {"op": "build", "step": "hair_cards", "object": o.name, "host": host.name, "cards": len(P), "triangles": 2 * len(Fs),
            "dropped_no_direction": dropped}


def add_offline_hair(host_name, layer):
    """离线版毛发（保留在 .blend，不进入实时交付级）：粒子毛发系统，密度由体区顶点组控制。
    属性按版本检测：所用版本不提供粒子毛发时返回 note，改用曲线毛发对象并按 references/blender-implementation.md §4、§9 核对。"""
    bu.need_bpy()
    o = bu.obj(host_name)
    mod = o.modifiers.new("hair_" + layer["id"], "PARTICLE_SYSTEM")
    ps = getattr(mod, "particle_system", None)
    if ps is None:
        o.modifiers.remove(mod)
        return {"op": "build", "step": "offline_hair", "created": False, "note": "本版本不提供粒子毛发系统"}
    st = ps.settings
    st.type = "HAIR"
    st.count = int(layer["count"])
    st.hair_length = float(layer["length"])
    if hasattr(st, "use_advanced_hair"):
        st.use_advanced_hair = True
    if layer.get("region_group"):
        if o.vertex_groups.get(layer["region_group"]) is None:
            raise ValueError("REGION_NOT_FOUND: 对象 %r 没有顶点组 %r" % (o.name, layer["region_group"]))
        ps.vertex_group_density = layer["region_group"]
    return {"op": "build", "step": "offline_hair", "created": True, "object": o.name, "system": ps.name, "count": st.count,
            "note": "毛流方向按方向场梳理并在 RP08 验收；粒子毛发不随 glTF 导出"}


def build_from_spec(spec):
    """按规格文件执行：先各宿主的方向场，再逐层铺设。任何一步方向场覆盖不足即停止。"""
    cov = spec.get("coverings")
    if not cov:
        raise ValueError("INPUT_ERROR: 规格文件缺少 coverings 段")
    recs = []
    for host, guides in cov.get("direction_guides", {}).items():
        r = build_direction_field(host, guides)
        recs.append(r)
        if not r["ok"]:
            return recs
    for layer in cov.get("layers", []):
        if layer["kind"] == "units":
            recs.append(scatter_units(layer))
        elif layer["kind"] == "cards":
            recs.append(build_hair_cards(layer))
        else:
            raise ValueError("INPUT_ERROR: 未知覆盖层类型 %r（可用 units、cards）" % layer["kind"])
    return recs
