# R08 Blender 侧脚本 API 自查记录（静态；未在 Blender 中运行）

方法：逐文件通读 gpu_setup.py、bl_measure.py、bl_checks.py、bl_render_review.py、bl_bake.py、bl_export.py 全文，对每个 bpy/bmesh/mathutils 调用按我对 Blender 3.x–4.x Python API 的知识核对名称、参数、返回值；不能确认的改成“先检测再使用”或运行期自检，并登记为 skill 中的核对项。语法由 R07_ast_parse.txt 证明（18 个脚本 ast.parse 通过）；在无 bpy 环境下 import 全部成功、主入口返回退出码 2（R06、R07 末段）。

## 本轮自查发现并修复的问题
| 文件 | 问题 | 修复 |
|---|---|---|
| bl_bake.py | bake_derived 以 EMIT 烘焙曲率/厚度/ID 时被当作 sRGB 8 位颜色贴图 | bake_map 增加 data 参数，派生贴图按数据贴图（Non-Color、16 位）处理 |
| bl_bake.py | 厚度（AO 节点）用了“其他类”采样数 | bake_derived 对 THICKNESS 传入 AO 类采样规格；bake_map 拒绝低于规格的 samples |
| bl_bake.py | Image.save_render 是否对数据贴图施加色彩变换不能确认 | 新增 _verify_saved：数据贴图保存后回读与缓冲逐像素比较，不一致时记录警告并禁止交付 |
| bl_measure.py | 顶点组索引取自原始网格，评估后网格被修改器改变顶点数时会错位 | _region_mesh 检测到顶点数不一致即报 INPUT_ERROR |
| bl_measure.py | footfall_events 的足滑量相对首个触地帧计算，多周期与根运动下偏大 | 改为每个支撑区间内相对区间首帧的最大位移 |
| bl_checks.py | 只有 SEAM 组三个检查器有自证，其余检查器未自证即可给出通过 | 全部 17 个判定型检查器加 _guard；selfproof 为每个检查器构造好/坏对照；未通过自证输出“不可判断” |
| bl_checks.py | check_texture_lineage 跳过了非 IMAGE 类型（含程序生成与烘焙目标图像） | 只跳过渲染结果与合成器图像 |
| bl_checks.py | 扫描型检查器受场景已有内容影响，无法做独立对照 | 增加 names 过滤参数（仅自证使用） |
| bl_render_review.py | 重复调用 panorama_cameras 会累积相机 | 重建前清除 CAM_pano_ 相机 |
| bl_render_review.py | shift 的参照边（高/宽/较长边）不能确认 | camera_from_registration 增加 shift_unit；adapter_autofix 试验符号 × 参照边组合，由 adapter_check 以像素误差判定 |
| bl_render_review.py | 光照没有设置环境光；按节点名查找 Principled | 增加 _set_world；节点按 type 查找 |
| bl_render_review.py | 文件头用法行与 main 的参数不一致 | 改为实际参数 |
| env_check.py | 未检查 templates/acceptance_report.md | 已加入 |

## 不能确认、已在 skill 中写成核对步骤或运行期自检的项（交付说明“检查步骤清单”的来源）
1. Principled BSDF 插口名随版本变化（4.0 起改名；薄膜插口 4.2 起）→ blender-implementation.md §5、§9：用 inputs.get 取、取不到先列 keys。
2. SDF 栅格几何节点在所用版本是否提供且非实验 → §2。
3. Boolean 求解器枚举、quadriflow_remesh 参数名 → §2、§9。
4. 曲线毛发对象与毛发节点组资产、粒子毛发的可用性 → §4。
5. 几何节点模拟区域/重复区域的可用性 → §4。
6. Principled Hair BSDF 参数化枚举、次表面方法枚举 → §5。
7. edit_bone.align_roll 的参数含义；绑定生成插件的模块名与肢体类型 → §7。
8. parent_set(ARMATURE_AUTO) 等算子在后台模式所需的选择与激活状态；temp_override 的可用版本 → 通用规则、§7。
9. Action 数据结构（4.4 起分槽）、nla.bake 参数名 → §7。
10. glTF/FBX 导出算子参数随版本变化 → bl_export._supported 只传入存在的参数并记录 ignored_params；非空时按该版本文档找等效设置（§8）。
11. 导出器是否把 Action 自定义属性写入 glTF 动画 extras → deliverables.md §4 第 4 条。
12. glTF 材质扩展在导出器与目标引擎导入器中的支持清单；Draco/meshopt/KTX2 的导入器支持 → §8、deliverables.md §5。
13. 实时预览引擎枚举标识、扩展平台接口（4.2+）→ §9。
14. 相机 shift 的符号与参照边、正交相机 ortho_scale 与 sensor_fit 的关系 → adapter_check / adapter_autofix 运行期判定（09 §1.2 自检第 3 项）。
15. 数据贴图保存路径是否保持数值 → bl_bake._verify_saved 运行期判定。
16. Cycles 设备接口：get_device_types 签名差异与 refresh_devices/get_devices → gpu_setup.detect 内 try/hasattr；降噪属性按 hasattr 检测。
17. 烘焙类型枚举 → bl_bake.available_bake_types 先检测。
18. bl_checks.selfproof 中的对照构造（基本体算子、骨架创建、材质节点）首次在某版本运行时可能报错 → 报错即该检查器“不可判断”（安全方向），并按 blender-implementation.md §9 末段先在测试场景运行。

## 结论
6 个依赖 bpy 的脚本：语法通过；API 用法为静态自查，未在 Blender 中运行，不得表述为“已验证”。
