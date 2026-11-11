# 跨文档通用替换规则（记号与引用归一）。各 edits/NN.py 通过 from common import * 复用。
import re
# 文档标题 → 细则编号
XREF = [
 (r'《动物类参考图部件通用拆解方案》', '细则 01', 'notation', '跨文档引用改为 skill 内细则编号'),
 (r'《动物类\s*3D\s*建模通用规则[:：]消除拼接感、穿模与分离》', '细则 02', 'notation', '跨文档引用改为 skill 内细则编号'),
 (r'《动物类建模材质一致性方案》', '细则 03', 'notation', '跨文档引用改为 skill 内细则编号'),
 (r'《动物类三维建模[:：]去玩具感（写实化）执行方案》', '细则 04', 'notation', '跨文档引用改为 skill 内细则编号'),
 (r'《动物类三维建模通用方案[:：]体型、毛羽鳞、斑纹、色彩与质感与参考图一致》', '细则 05', 'notation', '跨文档引用改为 skill 内细则编号'),
 (r'《动物类三维建模通用规则[:：]摆脱[^》]*假动物感》', '细则 06', 'notation', '跨文档引用改为 skill 内细则编号'),
 (r'《动物类\s*AI\s*建模[:：]骨骼绑定与骨骼动画的系统性解决方案》', '细则 07', 'notation', '跨文档引用改为 skill 内细则编号'),
 (r'《动物类\s*AI\s*程序化建模[:：]材质与色彩系统性偏差的解决方案》', '细则 08', 'notation', '跨文档引用改为 skill 内细则编号'),
 (r'《3D\s*建模通用方案[:：]参考图度量、相机配准、验收契约与检查器自证》', '细则 09', 'notation', '跨文档引用改为 skill 内细则编号'),
]
XREF = [x + (None, 'optional') for x in XREF]
# 细则 NN 后紧跟的节号补 § ：  “细则 07 4.1” → “细则 07 §4.1”；“细则 08第 7 节” → “细则 08 §7”
XREF_SEC = [
 (r'(细则 0\d)\s*第\s*(\d+(?:\.\d+)*[A-Z]?)\s*节', r'\1 §\2', 'notation', '节号写法归一', None, 'optional'),
 (r'(细则 0\d)\s*(\d+(?:\.\d+)*[A-Z]?)(?=[、，,。；）)\s]|$)', r'\1 §\2', 'notation', '节号写法归一', None, 'optional'),
]
# 阶段编号统一：01 第十节“阶段 N” → “阶段 SN”
STAGE = [(r'阶段\s*([0-9])(?![0-9])', r'阶段 S\1', 'notation', '阶段编号统一为 S 编号', None, 'optional')]
# 层级记号：L0–L5 → 层级 L0…（仅 01 及引用 01 层级处使用，逐文档决定是否启用）
LEVEL = [(r'(?<![A-Za-z0-9级])L([0-5])(?![0-9A-Za-z])', r'层级 L\1', 'notation', '层级记号与交付级/体长 L 区分', None, 'optional')]
# 清理：归一后多余/缺失空格
CLEAN = [
 (r'(?<=[一-鿿（、]) (层级 L[0-5])', r'\1', 'notation', '空格清理', None, 'optional'),
 (r'(细则 0\d)(?=[一-鿿])', r'\1 ', 'notation', '空格清理', None, 'optional'),
 (r'(层级 L[0-5]) (?=[一-鿿])', r'\1 ', 'notation', '空格清理', None, 'optional'),
]
_CN = {'〇':0,'零':0,'一':1,'二':2,'三':3,'四':4,'五':5,'六':6,'七':7,'八':8,'九':9}
def _cn2i(s):
    if s == '十': return 10
    if '十' in s:
        a, b = s.split('十'); return (_CN[a] if a else 1)*10 + (_CN[b] if b else 0)
    return _CN[s]
_N = '[〇零一二三四五六七八九十]+'
# “第十六节” → “§16”；“第六、七节” → “§6、§7”
SECNUM = [
 (r'第(' + _N + r')、(' + _N + r')节', lambda m: f'§{_cn2i(m.group(1))}、§{_cn2i(m.group(2))}', 'notation', '节号写法归一为 §', None, 'optional'),
 (r'第(' + _N + r')节', lambda m: f'§{_cn2i(m.group(1))}', 'notation', '节号写法归一为 §', None, 'optional'),
 (r'第\s*(\d+(?:\.\d+)*[A-Z]?)\s*节', r'§\1', 'notation', '节号写法归一为 §', None, 'optional'),
 (r'(细则 0\d) (§\d)', r'\1 \2', 'notation', 'noop', None, 'optional'),
]
# 文档简称 → 细则编号（各文档内对其他文档的简称）
SHORT = [
 (r'骨骼绑定方案\s*(?=\d)', '细则 07 §', 'notation', '文档简称改为细则编号', None, 'optional'),
 (r'骨骼绑定方案', '细则 07', 'notation', '文档简称改为细则编号', None, 'optional'),
 (r'拆解方案\s*(?=\d)', '细则 01 §', 'notation', '文档简称改为细则编号', None, 'optional'),
 (r'拆解方案', '细则 01', 'notation', '文档简称改为细则编号', None, 'optional'),
]
BASE = XREF + SHORT + XREF_SEC + SECNUM
CLEAN += [
 (r'(?<=[一-鿿])(§\d)', r' \1', 'notation', '空格清理', None, 'optional'),
 (r'(§\d+(?:\.\d+)*[A-Z]?)(?=[一-鿿])', r'\1 ', 'notation', '空格清理', None, 'optional'),
]
CHAP = [(r'第(' + _N + r')章', lambda m: f'§{_cn2i(m.group(1))}', 'notation', '章号写法归一为 §', None, 'optional')]
SHORT03 = [
 (r'（下称“色彩方案”）', '', 'notation', '删除简称定义（简称统一改为细则编号）', None, 'optional'),
 (r'部件拆解方案', '细则 01', 'notation', '文档简称改为细则编号', None, 'optional'),
 (r'部件方案\s*(?=\d)', '细则 01 §', 'notation', '文档简称改为细则编号', None, 'optional'),
 (r'部件方案', '细则 01', 'notation', '文档简称改为细则编号', None, 'optional'),
 (r'色彩方案\s*(?=\d)', '细则 08 §', 'notation', '文档简称改为细则编号', None, 'optional'),
 (r'色彩方案', '细则 08', 'notation', '文档简称改为细则编号', None, 'optional'),
]
SHORT03 += [
 (r'材质一致性方案\s*(?=\d)', '细则 03 §', 'notation', '文档简称改为细则编号', None, 'optional'),
 (r'材质一致性方案', '细则 03', 'notation', '文档简称改为细则编号', None, 'optional'),
]
CLEAN += [(r'层级 层级 L', '层级 L', 'notation', '空格清理', None, 'optional')]
CLEAN += [(r'层级层级 L', '层级 L', 'notation', '空格清理', None, 'optional')]
SHORT08 = [
 (r'（下称“材质方案”）', '', 'notation', '删除简称定义（简称统一改为细则编号）', None, 'optional'),
 (r'（下称“拆解方案”）', '', 'notation', '删除简称定义（简称统一改为细则编号）', None, 'optional'),
 (r'材质方案\s*(?=\d)', '细则 03 §', 'notation', '文档简称改为细则编号', None, 'optional'),
 (r'材质方案', '细则 03', 'notation', '文档简称改为细则编号', None, 'optional'),
 (r'去玩具感方案\s*(?=\d)', '细则 04 §', 'notation', '文档简称改为细则编号', None, 'optional'),
 (r'去玩具感方案', '细则 04', 'notation', '文档简称改为细则编号', None, 'optional'),
 (r'通用方案\s*(?=\d)', '细则 05 §', 'notation', '文档简称改为细则编号', None, 'optional'),
 (r'骨骼方案\s*(?=\d)', '细则 07 §', 'notation', '文档简称改为细则编号', None, 'optional'),
 (r'拼接穿模规则\s*(?=\d)', '细则 02 §', 'notation', '文档简称改为细则编号', None, 'optional'),
]
# 交叉引用写法归一：“细则 01§9”“细则 0510.6” → “细则 01 §9”“细则 05 §10.6”
CLEAN += [
 (r'(细则 0\d)§', r'\1 §', 'notation', '交叉引用写法归一（细则编号与节号之间加空格）', None, 'optional'),
 (r'(细则 0\d)(?=\d+\.\d)', r'\1 §', 'notation', '交叉引用写法归一（补 § 号）', None, 'optional'),
]
