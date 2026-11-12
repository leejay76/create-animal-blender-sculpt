#!/usr/bin/env python3
"""bl_parts.py —— 专用部件的建造：眼的分层与眼睑、口腔与鼻孔开口、齿列、耳鳍冠等叶状薄壳、翼膜鳍膜蹼、逐枚羽与扇形排布，
以及重拓扑后的关节环线补加与拓扑报告（依赖 bpy；几何计算在 gen_parts.py，已在无 Blender 环境自检）。

规格文件字段 parts（每项一个部件，尺寸与位置来自参考图测量与该物种资料）：
  {"id", "kind": "eye|eyelids|leaf|membrane|feather_fan|teeth|cavity", "frame": {"origin":[x,y,z], "y":[…], "z":[…]}（部件局部坐标系在世界中的位置与朝向：
   +Y 为视线、长轴或齿弓前方，+Z 为上方或外表面法向）, …该类部件的参数（与 gen_parts 对应函数的参数同名）}
对象命名按变形性质加前缀（references/deliverables.md §2）：眼 EYE_，齿 TEETH_，叶状薄壳与羽 RIGID_ 或 COVER_，薄膜 MEMB_。
开口（口腔、鼻孔、耳道）用布尔差集在皮肤上切出，并保留内衬网格；布尔之后必须重跑水密与非预期相交检查（bl_checks）。
适用版本：Blender 3.0 及以上。运行验证范围见 references/blender-implementation.md §9。
"""
import numpy as np

import bl_util as bu
import gen_math as gm
import gen_parts as gp

bpy = bu.bpy


def frame_matrix(frame):
    """由 {"origin","y","z"} 得到 4×4 世界矩阵（列为局部 X、Y、Z 轴）。y 与 z 不必严格正交，以 y 为准重新正交化。"""
    y = np.asarray(frame["y"], dtype=np.float64); y /= np.linalg.norm(y)
    z = np.asarray(frame["z"], dtype=np.float64)
    z = z - np.dot(z, y) * y
    if np.linalg.norm(z) < 1e-9:
        raise ValueError("INPUT_ERROR: 部件坐标系的 y 与 z 平行")
    z /= np.linalg.norm(z)
    x = np.cross(y, z)
    M = np.eye(4)
    M[:3, 0], M[:3, 1], M[:3, 2], M[:3, 3] = x, y, z, np.asarray(frame["origin"], dtype=np.float64)
    return M


def _place(V, M):
    V = np.asarray(V, dtype=np.float64)
    return V @ M[:3, :3].T + M[:3, 3]


def _make(name, V, F, M, collection):
    o = bu.new_mesh_object(name, _place(V, M), F, collection)
    for p in o.data.polygons:
        p.use_smooth = True
    return o


def build_eye(part, collection="PARTS"):
    """眼球各层：巩膜、虹膜、瞳孔底、角膜（独立的透明隆起壳）。四个对象分别赋材质单元（03 §8.6）。返回记录含角膜隆起量。"""
    bu.need_bpy()
    M = frame_matrix(part["frame"])
    e = gp.eye_layers(part["radius"], part["iris_radius"], part["cornea_radius"], part["pupil_w"], part["pupil_h"], part.get("pupil_eps", 1.0),
                      part.get("iris_depth"), part.get("cornea_thickness"))
    names = {}
    for layer in ("sclera", "iris", "pupil", "cornea"):
        names[layer] = _make("EYE_%s_%s" % (part["id"], layer), e[layer][0], e[layer][1], M, collection).name
    return {"op": "build", "step": "eye", "part": part["id"], "objects": names, "info": e["info"], "center": M[:3, 3].tolist(), "radius": part["radius"]}


def build_eyelids(part, contract_delta, collection="PARTS"):
    """上下眼睑的同心壳（制作单元，前缀 BODY_，随后与头部皮肤融合）。contract_delta 为契约中的 seam.eyelid_shell_delta（相对眼球半径）。
    part：{"radius","thickness","half_width_deg","open_upper_deg","open_lower_deg","outer_deg","canthus_tilt_deg"}。
    睁眼与闭眼两种状态分别生成后各用 bl_checks.check_eyelid_concentric 检查。"""
    bu.need_bpy()
    M = frame_matrix(part["frame"])
    R = part["radius"]
    out = {}
    for up, key in ((True, "open_upper_deg"), (False, "open_lower_deg")):
        V, F, inner = gp.eyelid_shell(R, contract_delta * R, part["thickness"], part["half_width_deg"], part[key], part["outer_deg"], up,
                                      canthus_tilt_deg=part.get("canthus_tilt_deg", 0.0))
        o = _make("BODY_%s_lid_%s" % (part["id"], "upper" if up else "lower"), V, F, M, collection)
        bu.set_group_weights(o, "lid_inner", np.isin(np.arange(len(V)), inner).astype(float))
        out["upper" if up else "lower"] = o.name
    return {"op": "build", "step": "eyelids", "part": part["id"], "objects": out, "inner_group": "lid_inner",
            "note": "内表面顶点组 lid_inner 供 check_eyelid_concentric 使用"}


def build_leaf(part, collection="PARTS", prefix="BODY_"):
    """叶状薄壳：耳廓、冠、肉髯（软组织，BODY_ 制作单元，根部与头部融合）；鳍、尾叶可用 MEMB_ 或 BODY_。"""
    bu.need_bpy()
    V, F = gp.leaf_shell(part["length"], part["width_profile"], part["thickness_root"], part["thickness_tip"], part.get("cup", 0.0),
                         part.get("curl", 0.0), part.get("nu", 20), part.get("nv", 11))
    o = _make(prefix + part["id"], V, F, frame_matrix(part["frame"]), collection)
    return {"op": "build", "step": "leaf", "part": part["id"], "object": o.name, "vertices": len(V)}


def build_membrane(part, collection="PARTS"):
    """薄膜：edge_a、edge_b 为两条骨性边的世界坐标折线（根到梢）。收拢与展开两种状态各建一次并分别检查（02 §11.2）。"""
    bu.need_bpy()
    V, F = gp.membrane_patch(part["edge_a"], part["edge_b"], part.get("sag", 0.15), part.get("thickness_bone"), part.get("thickness_free"),
                             part.get("nu", 16), part.get("nv", 12), part.get("slack", 0.0), part.get("normal_hint", (0.0, 0.0, 1.0)))
    o = bu.new_mesh_object("MEMB_" + part["id"], V, F, collection)
    for p in o.data.polygons:
        p.use_smooth = True
    return {"op": "build", "step": "membrane", "part": part["id"], "object": o.name, "vertices": len(V)}


def build_feather_fan(part, collection="PARTS"):
    """逐枚羽并按扇形排布（飞羽、尾羽）。part：{"feather": feather_mesh 的参数, "roots": [[x,y,z]…]（沿骨线的各枚根部，世界坐标）,
    "dir_first","dir_last","normal","scales","stagger_deg","overlap"}。每枚一个 RIGID_ 对象（之后各自绑到扇形骨），共享同一份网格数据的副本以便逐枚微差。
    羽的数量等于 roots 的数量，以参考图为准。"""
    bu.need_bpy()
    fp = part["feather"]
    V, F, _ = gp.feather_mesh(fp["length"], fp["vane_lead"], fp["vane_trail"], fp.get("calamus_frac", 0.12), fp.get("camber", 0.06),
                              fp.get("rachis_thickness"), fp.get("tip_round", 0.5), fp.get("sweep", 0.0))
    Ms = gp.fan_matrices(part["roots"], part["dir_first"], part["dir_last"], part["normal"], part.get("scales", 1.0),
                         part.get("stagger_deg", 6.0), part.get("overlap", "later_over"))
    names = []
    for i, M in enumerate(Ms):
        o = bu.new_mesh_object("RIGID_%s_%02d" % (part["id"], i + 1), _place(V, M), F, collection)
        names.append(o.name)
    return {"op": "build", "step": "feather_fan", "part": part["id"], "objects": names, "count": len(names)}


def tooth_rotation(outward, crown):
    """齿的局部轴到齿弓坐标系的旋转：局部 +Y（唇侧）对齐 outward，局部 +Z（牙冠）对齐 crown × Z；局部 X 由右手系确定，保证法向朝外。"""
    oy = np.asarray(outward, dtype=np.float64); oy = oy / np.linalg.norm(oy)
    z = np.array([0.0, 0.0, float(crown)])
    return np.stack([np.cross(oy, z), oy, z], axis=1)


def build_teeth(part, collection="PARTS"):
    """齿列：part：{"arch_width","arch_depth","formula":[{"kind","count","width","height","depth"}…], "upper": true|false, "curve"}。
    frame 的 +Y 为齿弓前方、+Z 为上方；上颌齿的牙冠朝 −Z，下颌齿朝 +Z。全部齿合为一个 TEETH_ 对象；牙根段埋入齿龈。"""
    bu.need_bpy()
    M = frame_matrix(part["frame"])
    arch = gp.dental_arch(part["arch_width"], part["arch_depth"], part["formula"], part.get("gap", 0.04))
    Vs, Fs, off = [], [], 0
    crown = -1.0 if part.get("upper", True) else 1.0
    for t in arch:
        V, F = gp.tooth_mesh(t["kind"], t["width"], t["height"], t["depth"], curve=part.get("curve", 0.0))
        Vs.append(V @ tooth_rotation(t["outward"], crown).T + np.asarray(t["position"]))
        Fs += [tuple(i + off for i in f) for f in F]
        off += len(V)
    o = _make("TEETH_" + part["id"], np.vstack(Vs), Fs, M, collection)
    return {"op": "build", "step": "teeth", "part": part["id"], "object": o.name, "teeth": len(arch),
            "by_kind": {k: sum(1 for t in arch if t["kind"] == k) for k in sorted({t["kind"] for t in arch})}}


def cut_cavity(skin_name, part, collection="PARTS"):
    """在皮肤上切出开口并保留内衬（口腔、鼻孔、耳道）。part：{"id","stations":[…]（开口内腔的扫掠站位，世界坐标，第一站位于体表之外）,"segments"}。
    做法：内腔扫掠体作为切割体对皮肤做布尔差集（EXACT 求解器；枚举值按版本检测）。布尔后皮肤内陷出一个封闭的腔，仍是单一封闭表面。
    切割体保留为 HELPER_ 对象，供 bl_checks.check_inside_cavity 作口腔包络使用。返回布尔前后的网格健康。"""
    bu.need_bpy()
    import metrics_mesh as mm
    skin = bu.obj(skin_name)
    V, Q, T = gm.sweep_mesh(part["stations"], int(part.get("segments", 16)), part.get("up_hint", (0.0, 0.0, 1.0)))
    cutter = bu.new_mesh_object("HELPER_cavity_" + part["id"], V, [tuple(q) for q in Q] + [tuple(t) for t in T], collection)
    before = bu.polygon_health(skin)
    mod = skin.modifiers.new("cavity_" + part["id"], "BOOLEAN")
    mod.operation = "DIFFERENCE"
    mod.object = cutter
    solvers = [i.identifier for i in mod.bl_rna.properties["solver"].enum_items]
    mod.solver = "EXACT" if "EXACT" in solvers else solvers[0]
    bu.apply_modifier(skin, mod.name)
    import bl_fusion
    bl_fusion.clean_mesh(skin)
    cutter.hide_render = True
    after = bu.polygon_health(skin)
    ok = bool(after["watertight"] and after["components"] == 1 and after["signed_volume"] < before["signed_volume"])
    return {"op": "sculpt", "step": "cut_cavity", "part": part["id"], "skin": skin.name, "cutter": cutter.name, "solver": "EXACT" if "EXACT" in solvers else solvers[0],
            "before": before, "after": after, "ok": ok,
            "note": "ok 为假时：切割体没有与皮肤相交、或布尔产生了非流形；调整站位后在皮肤的冻结存档上重做。开口周围会出现三角面与多边面（after.ngons），"
                    "须在开口处重新布成环绕开口的四边环线后再进入 S5"}


def add_joint_loops(obj_name, center, axis, offsets, radius):
    """重拓扑后在关节处补加横向环线：在 center 沿 axis 方向偏移 offsets 的各平面上对网格做平面切分（只加边，不移动顶点）。
    offsets：相对 center 的有符号距离列表；radius：只切分面心到 center 距离不超过 radius 的面（避免切到被同一平面穿过的其他肢体或躯干）。返回切分前后带内的环线计数（gen_parts.ring_stations）与四边面占比；
    只适用于布线已垂直于骨轴的关节（before.aligned 为真）；不满足时 ok=False 并说明须重新布线。"""
    bu.need_bpy()
    import bmesh
    from mathutils import Vector
    o = bu.obj(obj_name)
    Mi = o.matrix_world.inverted()
    a = np.asarray(axis, dtype=np.float64); a /= np.linalg.norm(a)
    if not offsets or radius is None or radius <= 0:
        raise ValueError("INPUT_ERROR: offsets 为空或 radius 非正")
    half = max(abs(x) for x in offsets) * 1.5

    def report():
        V = bu.get_vertices(o, world=True)
        return gp.ring_stations(V, [tuple(p.vertices) for p in o.data.polygons], center, a, half, radius)
    before = report()
    bm = bmesh.new()
    bm.from_mesh(o.data)
    for d in offsets:
        co = Mi @ Vector(tuple(np.asarray(center, dtype=np.float64) + d * a))
        no = (Mi.to_3x3() @ Vector(tuple(a))).normalized()
        lc = Mi @ Vector(tuple(np.asarray(center, dtype=np.float64)))
        lr = float(radius) / max(abs(o.scale[0]), 1e-12)
        near = [f for f in bm.faces if (f.calc_center_median() - lc).length <= lr]
        if not near:
            bm.free()
            raise ValueError("REGION_NOT_FOUND: 关节半径内没有面")
        geom = list({v for f in near for v in f.verts}) + list({e for f in near for e in f.edges}) + near
        bmesh.ops.bisect_plane(bm, geom=geom, dist=1e-7, plane_co=co, plane_no=no, clear_inner=False, clear_outer=False)
    bm.to_mesh(o.data)
    bm.free()
    o.data.update()
    after = report()
    rec = {"op": "repair", "step": "joint_loops", "object": o.name, "before": before, "after": after, "added": after["rings"] - before["rings"],
           "ok": after["rings"] > before["rings"] and before["aligned"] and after["quad_fraction"] >= before["quad_fraction"] - 1e-9}
    if not before["aligned"]:
        rec["note"] = "该关节处的布线不垂直于骨轴（alignment = %.2f）：平面切分会把四边面切成三角与多边面，不能用补环线解决，须按 02 §6 重新布线" % before["alignment"]
    elif after["quad_fraction"] < before["quad_fraction"] - 1e-9:
        rec["note"] = "切分使四边面占比下降：回退本步并重新布线"
    return rec


def topology_report(obj_name, joints, zones):
    """拓扑数据：各关节带内的环线圈数（joints：[{"name","center","axis","half_width","radius"}]）与落在主变形区内的极点（zones：[{"name","center","radius"}]）。
    判定见 02 §6、§15 与 07 §4.4：主要关节 2–3 圈（默认 3 圈），极点不得位于关节、口角、眼周的主变形区。"""
    bu.need_bpy()
    from abs_common import P
    o = bu.obj(obj_name)
    V = bu.get_vertices(o, world=True)
    faces = [tuple(p.vertices) for p in o.data.polygons]
    lo = P("seam", "joint_loops")[0]
    rings = {}
    for j in joints:
        r = gp.ring_stations(V, faces, j["center"], j["axis"], j["half_width"], j.get("radius"))
        rings[j["name"]] = dict(r, ok=r["aligned"] and r["rings"] >= lo)
    poles = gp.pole_vertices(len(V), faces, zones, V)
    bad_zones = {k: v for k, v in poles["in_zones"].items() if v}
    return {"op": "gate_eval", "step": "topology_report", "object": o.name, "joint_rings": rings, "pole_count": len(poles["poles"]),
            "poles_in_zones": bad_zones, "ok": all(r["ok"] for r in rings.values()) and not bad_zones}


BUILDERS = {"eye": build_eye, "leaf": build_leaf, "membrane": build_membrane, "feather_fan": build_feather_fan, "teeth": build_teeth}


def build_from_spec(spec, contract_delta=None):
    """按规格文件 parts 段逐个建造。eyelids 需要契约中的眼睑壳厚度；cavity 需要皮肤对象名（part["skin"]）。"""
    recs = []
    for part in spec.get("parts", []):
        k = part.get("kind")
        if k in BUILDERS:
            recs.append(BUILDERS[k](part))
        elif k == "eyelids":
            if contract_delta is None:
                raise ValueError("INPUT_ERROR: 建眼睑须给出契约的 seam.eyelid_shell_delta")
            recs.append(build_eyelids(part, contract_delta))
        elif k == "cavity":
            recs.append(cut_cavity(part["skin"], part))
        else:
            raise ValueError("INPUT_ERROR: 未知部件类型 %r" % k)
    return recs
