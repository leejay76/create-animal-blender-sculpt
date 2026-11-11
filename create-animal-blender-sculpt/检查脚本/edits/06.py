import sys, os, re
sys.path.insert(0, os.path.dirname(__file__))
from common import *
from common import _cn2i
_state = {'chap': 0}
def _hs(level, text):
    m = re.match(r'^([〇零一二三四五六七八九十]+)、\s*(.*)$', text)
    if m:
        _state['chap'] = _cn2i(m.group(1))
        return str(_state['chap']), f"06 §{_state['chap']} {m.group(2)}"
    m = re.match(r'^(\d+\.\d+)\s+(.*)$', text)          # 7.0 材质隔离
    if m:
        return m.group(1), f"06 §{m.group(1)} {m.group(2)}"
    m = re.match(r'^(\d+)\.\s+(.*)$', text)              # 1. 建议定义 → §章.1
    if m:
        s = f"{_state['chap']}.{m.group(1)}"
        return s, f"06 §{s} {m.group(2)}"
    return None, text
BL = '本 skill 基于 Blender（任务目标），原文“任何工具均可”的表述改为本 skill 的固定实现指向；规则本身逐字保留'
DOC = dict(
 id='06', code='06', src='动物类三维建模通用规则_摆脱假动物感.md', heading_style=_hs,
 parts=[
  (1, 95, 'references/06a-lifelike-scope-principles-typepacks.md', '细则 06（一）：摆脱假动物感的适用说明、定义边界、十二条底层逻辑与类型包',
   '本文件收录细则 06 的文首说明与 §1–§3。引用写法 `06 §x.y`（如 `06 §4.3` 指“四、通用规则”的第 3 小节“肌肉与皮肤”）。标“经验值”“起步参考值”的数字只用于校验与起步，不是硬性阈值。其余部分：`06b-`（§4）、`06c-`（§5–§10）、`06d-`（§11–§14）。'),
  (96, 245, 'references/06b-lifelike-general-rules.md', '细则 06（二）：通用规则——比例、脊柱体块、肌肉皮肤、头部、四肢步态、毛羽鳞、姿态重心、个体差异、奇幻生物',
   '本文件收录细则 06 的 §4（§4.1–§4.9）。引用写法 `06 §x.y`。'),
  (246, 371, 'references/06c-lifelike-topology-materials-animation.md', '细则 06（三）：拓扑与绑定、几何与贴图分工、材质与渲染、年龄季节状态、动画与引擎适配、群体',
   '本文件收录细则 06 的 §5–§10。引用写法 `06 §x.y`。'),
  (372, 522, 'references/06d-lifelike-workflow-failures-checklist.md', '细则 06（四）：建模流程、常见失败模式与验收清单',
   '本文件收录细则 06 的 §11–§14。引用写法 `06 §x.y`。'),
 ],
 drop=[],
 replace={
  3: ('适用于不依赖图生 3D、由规则与参数驱动的动物建模；规则本身与具体工具无关，在本 skill 中由 Blender 实现（见 `references/blender-implementation.md`），预览器由 three.js + WebGL 实现。覆盖哺乳、鸟类、爬行、两栖、鱼类、昆虫与节肢、软体、刺胞动物与棘皮动物、古生物、群体，以及以动物解剖为基础的奇幻生物（含合成怪兽）。目标：摆脱“僵硬玩偶、体块拼接、头盔式毛发、解剖错误、对称呆板”的假动物感。', BL),
  244: ('- 同样遵守 4.5 的关节折角、近端肌腹与远端肌腱规则；即使是夸张设计，也要给出可信的骨骼与肌肉逻辑。', '节号写法归一（“第四节 5”→“4.5”）'),
  436: ('**问题记录格式**：定位到“部件 × 属性层”，写成“[部件][属性层] 现象 → 目标 → 偏差量”，仅示意格式：“[后肢][G1] 飞节角度偏直，约 165° → 应为约 140°，下段需缩短约 10%”。', '示例值标注“仅示意格式”'),
 },
 insert={
  375: ('\n下列步骤与统一生产链阶段（`references/pipeline.md`）的对应：第 1 步为阶段 S0，第 2 步为 S1，第 3 步为 S2，第 4 步为 S3，第 5 步为 S4（其后执行阶段 S4F 融合与焊接，见 02 §7.6），第 6 步为 S5，第 7 步为 S6，第 8 步为 S7，第 9 步为 S8，第 10 步为含覆盖层与附属物之后的压力姿势回归（07 §6.9），第 11 步为 S9，第 12 步为变体与最终整体审查。闸口、顺序与退回规则以 `references/pipeline.md` 为准。',
        '需求说明 5.1：同一阶段不得出现两套编号，补充本节步骤到统一阶段的对应'),
 },
 sub=[(r'（下称“拆解方案”）', '', 'notation', '删除简称定义（简称统一改为细则编号）')] + XREF + SHORT03 + BASE + LEVEL + CLEAN,
)
