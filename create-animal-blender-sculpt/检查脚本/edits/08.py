import sys, os
sys.path.insert(0, os.path.dirname(__file__))
from common import *
DOC = dict(
 id='08', code='08', src='动物类AI程序化建模_材质与色彩系统性偏差的解决方案.md',
 parts=[
  (1, 168, 'references/08a-color-pipeline-principles-priors.md', '细则 08（一）：色彩偏差的适用约束、根因、设计原则、总体流程、去光影取色与颜色角色先验',
   '本文件收录细则 08 的文首与 §1–§5.2。引用写法 `08 §x.y`。动物类角色表是未标定的起步围栏 [B]，须按 08 §5.2 的建表规程标定后使用，同时登记在 `config/defaults.json`。分工：色彩管线、显示变换、颜色先验与参数硬拦截以细则 08 为准，材质单元与规格以细则 03 为准。其余部分：`08b-`（§5.3–§5.9）、`08c-`（§6–§11、附录）。'),
  (169, 290, 'references/08b-color-hard-intercepts-management-ruler.md', '细则 08（二）：材质参数硬拦截、细节几何化与等效色、色彩管理、比较光照与色彩标尺、机器可读规格',
   '本文件收录细则 08 的 §5.3–§5.9。引用写法 `08 §x.y`。'),
  (291, 414, 'references/08c-color-qc-repair-terminal-states.md', '细则 08（三）：质检与回修、降级链与交付终态、暗沉排查、测量陷阱、回归、类群适配与上线前检查清单',
   '本文件收录细则 08 的 §6–§11 与附录。引用写法 `08 §x.y`。回修轮数、降级链与五种交付终态以本文件 08 §6 为全 skill 的权威位置。'),
 ],
 drop=[],
 replace={
  395: ('- 本 skill 不含 AI 生成贴图的环节（所有贴图由程序化方式生成、按测得的统计值生成，或由模型自身烘焙）；对程序化与烘焙得到的底色同样检查是否含烘焙光影（低频明暗梯度、暗部集中在皮褶与毛被深处），判据见 04 §9.2 的 V18。',
        '与需求说明第二节硬性约束第2条对齐：禁止用 AI 从参考图生成贴图，原文“若流程中另有 AI 生成贴图的环节”的假设在本 skill 不成立；保留并强化“底色是否含烘焙光影”的检查'),
 },
 insert={},
 sub=XREF + SHORT08 + SHORT03 + BASE + CHAP + [
  (r'例如「\[COAT-BACK-GUARD\]', '仅示意格式：「[COAT-BACK-GUARD]', 'content', '示例值标注“仅示意格式”'),
 ] + LEVEL + CLEAN,
)
