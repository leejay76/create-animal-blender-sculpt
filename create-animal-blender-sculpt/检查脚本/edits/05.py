import sys, os
sys.path.insert(0, os.path.dirname(__file__))
from common import *
BL = '本 skill 基于 Blender（任务目标），原文“工具无关/示例”表述改为本 skill 的固定实现指向；能力要求逐字保留'
DOC = dict(
 id='05', code='05', src='动物类三维建模通用方案_体型毛羽鳞斑纹色彩与质感与参考图一致.md',
 parts=[
  (1, 150, 'references/05a-fidelity-scope-principles-types.md', '细则 05（一）：还原一致性的定义边界、核心逻辑、十八条总原则与型别部件模数',
   '本文件收录细则 05 的 §0–§3。引用写法 `05 §x.y`。`L` 指体长；“环节一至环节六”是本细则的工作分组，与统一生产链阶段的对应见 05 §0 的对应表与 `references/pipeline.md`。其余部分：`05b-`（§4–§5）、`05c-`（§6–§9）、`05d-`（§10–§12）。'),
  (151, 245, 'references/05b-fidelity-measurement-spec.md', '细则 05（二）：参考图量化反推与部件规格书模板',
   '本文件收录细则 05 的 §4–§5。引用写法 `05 §x.y`。'),
  (246, 398, 'references/05c-fidelity-geometry-pbr-procedural-lighting.md', '细则 05（三）：解剖几何与形变、物理材质、程序化覆盖层与斑纹、光影兜底',
   '本文件收录细则 05 的 §6–§9。引用写法 `05 §x.y`。'),
  (399, 575, 'references/05d-fidelity-acceptance-loop.md', '细则 05（四）：自动验收闭环、执行顺序与交付前自检',
   '本文件收录细则 05 的 §10–§12。引用写法 `05 §x.y`。通过标准为缺省值，登记在 `config/defaults.json`。'),
 ],
 drop=[],
 replace={
  5: ('本细则按与建模工具无关的方式书写，在本 skill 中由 Blender 实现（API 与版本检查见 `references/blender-implementation.md`），预览器由 three.js + WebGL 实现。对工具的能力要求：能生成曲线毛发或毛片，能实例化，能写程序化着色器或节点，能定义方向场，能渲染并对渲染图做代码分析。', BL),
  26: ('**输入**：参考图与多视图（正、侧、俯、背，最好有头部与四肢末端的特写，以及一张展翅、张口或展开的图）。用户可能只提供单张视图或覆盖不全的多张视图，缺失视角按 `references/reference-image-handling.md` 推断并标注“推断”，不停下等待补图。', '与需求说明第三节对齐：视图可能只有单张，缺失视角须推断并严格审查'),
  379: ('- 在本 skill 中由 Blender 实现：毛发用曲线毛发（Hair Curves）加几何节点，或粒子毛发（按 Blender 版本检测可用性）；斑纹用几何节点的模拟区域实现反应扩散，或使用其烘焙结果；羽与鳞用实例化。预览器侧（three.js）：毛发用曲线或毛片实例，着色器用 onBeforeCompile 注入。具体 API 与版本检查见 `references/blender-implementation.md`。', BL),
  536: ('以下顺序与细则 01 §10 的阶段 S0～S9 对应（括号内为阶段号）；融合与焊接阶段 S4F 位于第 6 步之后、第 7 步之前，按 02 §7.6 执行：', '阶段编号统一；按需求说明 5.1 补入融合与焊接阶段在本顺序中的位置'),
 },
 insert={},
 sub=XREF + SHORT03 + BASE + STAGE + [
  (r'阶段 S2 到 5', '阶段 S2 到 S5', 'notation', '阶段编号统一为 S 编号'),
  (r'（示例，以图为准）', '（仅示意格式，以图为准）', 'content', '示例值标注“仅示意格式”'),
  (r'“\[部件ID\]\[属性层\] 现象 → 目标 → 偏差量”。例如：', '“[部件ID][属性层] 现象 → 目标 → 偏差量”。仅示意格式：', 'content', '示例值标注“仅示意格式”'),
 ] + LEVEL + CLEAN,
)
