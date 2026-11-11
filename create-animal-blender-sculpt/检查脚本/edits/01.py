import sys, os
sys.path.insert(0, os.path.dirname(__file__))
from common import *
DOC = dict(
 id='01', code='01', src='动物类参考图部件通用拆解方案.md',
 parts=[
  (1, 290, 'references/01a-decomposition-diagnosis-hierarchy.md', '细则 01（上）：参考图诊断、全局控制、层级树与属性层',
   '本文件收录细则 01 的 §0–§4。引用写法 `01 §x.y`。记号：`层级 L0–L5` 指部件层级树；单独的 `L` 指体长（如 `0.05 L`）；`阶段 S0–S9` 指 `references/pipeline.md` 的统一生产链阶段。其余部分见 `01b-`（§5–§9）、`01c-`（§10–§14）。'),
  (291, 461, 'references/01b-decomposition-implementation-granularity.md', '细则 01（中）：实现方式、材质隔离、粒度、镜像实例化与 T1',
   '本文件收录细则 01 的 §5–§9。引用写法 `01 §x.y`。'),
  (462, 653, 'references/01c-decomposition-taskcard-acceptance.md', '细则 01（下）：阶段闸口、任务卡、术语、验收反馈与自检',
   '本文件收录细则 01 的 §10–§14。引用写法 `01 §x.y`。§10 的阶段与闸口是统一生产链的骨架，完整生产链（含融合、绑定、材质子阶段、动画、分级与导出）以 `references/pipeline.md` 为准。'),
 ],
 drop=[],
 replace={
  495: ('【ID】        仅示意格式：HEAD-03-G1、WING-02-D1', '示例值标注“仅示意格式”'),
  568: ('仅示意格式：[LEG-HIND-02][G1]  飞节角度偏直，约 165° → 应为约 140°，下段需缩短约 10%', '示例值标注“仅示意格式”'),
 },
 insert={
  521: ('\n下表引号内的数值、色值与数量仅示意格式，不是任何物种的规格；每个资产的实际取值只写入该资产的规格文件。', '需求说明第二节第6条：示例数值必须标明“仅示意格式”'),
 },
 sub=XREF + XREF_SEC + STAGE + LEVEL + CLEAN + [
  (r'^(\*\*)(层级 L[1-5])', r'\1\2', 'notation', 'noop', None, 'optional'),
 ],
)
