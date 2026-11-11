import sys, os
sys.path.insert(0, os.path.dirname(__file__))
from common import *
MV = '脚本需求须落地为真实脚本且同一事项只保留一个权威位置：函数实现移入脚本文件，改为仅依赖 numpy 的等价实现（Blender 自带 Python 无 opencv/trimesh），函数名、参数名、公式与阈值口径保持一致'
DOC = dict(
 id='04', code='04', src='动物类三维建模_去玩具感（写实化）执行方案.md',
 parts=[
  (1, 97, 'references/04a-realism-scope-toyfeatures-evidence.md', '细则 04（一）：去玩具感的总则、玩具感特征清单（TS）与建模前证据采集（E 系列）',
   '本文件收录细则 04 的 §0–§2。引用写法 `04 §x.y`。`L` 指体长，`L_px`、`L_m` 见 04 §0.4。标“起始”的数值是实测缺失时的起点，登记在 `config/defaults.json`。其余部分：`04b-`（§3–§5）、`04c-`（§6–§8）、`04d-`（§9–§12、附录）。'),
  (98, 284, 'references/04b-realism-structure-head-coverings.md', '细则 04（二）：结构层规则、头部五官与覆盖层',
   '本文件收录细则 04 的 §3–§5。引用写法 `04 §x.y`。'),
  (285, 403, 'references/04c-realism-material-color-life.md', '细则 04（三）：材质与光学、颜色与图案、生命感',
   '本文件收录细则 04 的 §6–§8。引用写法 `04 §x.y`。'),
  (404, 678, 'references/04d-realism-review-anticheat-taxa.md', '细则 04（四）：审查体系、防投机与防过度、任务卡追加字段、类群补充与自检函数索引',
   '本文件收录细则 04 的 §9–§12 与附录 A、B。引用写法 `04 §x.y`。'),
 ],
 drop=[
  (536, 593, '修改后采纳', MV, 'scripts/metrics_image.py'),
  (594, 614, '修改后采纳', MV, 'scripts/metrics_mesh.py'),
  (615, 633, '修改后采纳', MV, 'scripts/metrics_image.py'),
  (639, 678, '修改后采纳', MV, 'scripts/metrics_image.py'),
 ],
 replace={
  534: ('函数的可执行实现在 `scripts/metrics_image.py`（图像类：`norm_scale`、`silhouette_stats`、`band_energy`、`spectrum_slope`、`coherence`、`albedo_check`、`highlight_shift`）与 `scripts/metrics_mesh.py`（网格类：`section_ar`、`relief`），仅依赖 numpy，可在无图形环境运行；使用前按 09 §6 通过检查器自证。',
        MV),
 },
 insert={
  409: ('- 全景机位以 `references/review-protocol.md` 规定的 10 个全景机位为准（在上述视角基础上增加仰视，用于检查腹面）。', '需求说明 5.3 第1条：补充仰视以检查腹面'),
  637: ('\n可执行实现在 `scripts/metrics_image.py`：`flat_normal_fraction`（V17）、`bandpass_ncc`（V18）、`edge_roughness`（V19）、`cross_unit_ratio`（V19）。', MV),
 },
 sub=XREF + SHORT03 + BASE + STAGE + [
  (r'（示例：根部浅灰', '（仅示意格式：根部浅灰', 'content', '示例值标注“仅示意格式”'),
 ] + LEVEL + CLEAN,
)
