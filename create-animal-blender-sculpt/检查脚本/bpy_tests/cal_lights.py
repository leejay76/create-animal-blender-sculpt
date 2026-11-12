"""标定：朝主光的 18% 朗伯卡的线性读数 / 0.18（k）。k≈1 表示反照率即读数。"""
from common import *
import sys
import bl_util as bu, bl_render_review as rr, bl_materials as bmat, color_tools as ct
from abs_common import read_png
OUT = sys.argv[sys.argv.index("--") + 1]
MAIN = {"LA": "LIGHT_LA_key", "LB": "LIGHT_LB_graze", "LC": "LIGHT_LC_back", "LD": "LIGHT_LD_top"}
def run(kind, L):
    piv = [0, 0, 0]
    bpy.ops.wm.read_factory_settings(use_empty=True); sc = bpy.context.scene
    s = rr.apply_review_settings(sc, True, long_edge=64)
    rr.setup_lighting(kind, piv, L)
    key = bpy.data.objects[MAIN[kind]]
    d = np.array(key.location) - np.array(piv); d /= np.linalg.norm(d)
    up = np.array([0, 0, 1.0]) if abs(d[2]) < 0.9 else np.array([1.0, 0, 0])
    x = np.cross(up, d); x /= np.linalg.norm(x); y = np.cross(d, x); h = 0.2 * L
    c = bu.new_mesh_object("RULER_cal", np.array(piv) + np.array([-h*x-h*y, h*x-h*y, h*x+h*y, -h*x+h*y]), [(0, 1, 2, 3)])
    c.data.materials.append(bmat._lambert("RULER_w", [0.18] * 3))
    cam = rr._new_camera("CAM_cal"); cam.data.type = "ORTHO"; cam.data.ortho_scale = 0.2 * L
    rr._orient(cam, tuple(np.array(piv) + d * 2 * L + x * 0.3 * L), tuple(x), tuple(-(d * 2 + x * 0.3) / np.linalg.norm(d * 2 + x * 0.3)), tuple(y))
    sc.render.film_transparent = False
    r = rr.render_view(sc, cam.name, OUT, "cal_%s" % kind.lower(), s); a = read_png(r["file"])
    return round(float(ct.srgb_to_linear(a[a.shape[0]//2, a.shape[1]//2, :3] / 65535.0).mean()) / 0.18, 3)
res = {}
for kind in MAIN:
    for L in (0.3, 1.5, 6.0):
        res["%s_L%s" % (kind, L)] = run(kind, L)
print("CAL", json.dumps(res))
json.dump(res, open(os.path.join(OUT, "cal_lights.json"), "w"), indent=1)
