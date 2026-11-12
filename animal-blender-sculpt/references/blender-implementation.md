# Blender 实现对照与版本核对

细则 01–09 按与工具无关的方式书写。本文件给出各项操作在 Blender 中的实现手段、脚本入口，以及使用前必须按所用版本核对的 API 项。适用 Blender 3.0 及以上；标有“核对”的项随版本变化，先执行 §9 的核对步骤再使用，核对结果写入验收报告。

通用规则：

- 全部操作用 Python（`bpy`、`bmesh`、`mathutils`）脚本执行并写入生产台账；每步的参数来自规格文件，不在脚本里写资产专属数值。
- 后台运行：`blender --background 文件.blend --python 脚本.py -- 参数`。依赖界面上下文的算子（雕刻笔刷、部分视口算子）在后台模式下不可用，改用 §3 的程序化手段，或用 `bpy.context.temp_override(...)`（核对：3.2 起提供）提供上下文。
- 建造调用现成的生成类脚本（文件名以 `bl_` 开头的脚本及其纯计算内核；入口与规格字段的对应表见 `references/pipeline.md` §9）。该表末尾列出脚本覆盖不到的部分，按下文各表现场编写。
- 测量一律调用 `scripts/bl_measure.py`（07 §10.1 的测量工具箱）与 `scripts/metrics_mesh.py`、`scripts/metrics_image.py`，不目测、不估算。

## 1 场景与单位

| 事项 | 实现 |
| --- | --- |
| 单位 | `scene.unit_settings.system = 'METRIC'`，`scale_length = 1.0`；1 单位 = 1 米；体长 `L` 以米写入规格文件 |
| 坐标约定 | 头朝 −Y，左右为 X（动物自身左侧为 +X），上为 +Z；足底最低点在 Z = 0；与 `scripts/camera_registration.py` 的方位约定一致（az = 0 为正面） |
| 原点与变换 | 资产根对象原点在地面投影中心；导出前对网格应用旋转与缩放（`bpy.ops.object.transform_apply(location=False, rotation=True, scale=True)`） |
| 集合 | 每个交付级一个集合；辅助对象（参考图空物体、相机、灯、测量件）放独立集合并以 `HELPER_` 前缀命名，不进入导出集合 |
| 色彩管理 | `scene.view_settings.view_transform = 'Standard'`，`look = 'None'`，`gamma = 1.0`；`scene.display_settings.display_device = 'sRGB'`（08 §5.5）；数据贴图 `image.colorspace_settings.name = 'Non-Color'` |
| 参考图 | 只作为相机背景图或空物体图像用于对齐比例；不得出现在任何材质节点中（`scripts/bl_checks.py` 的 `check_no_background_image_in_materials` 与 `check_texture_lineage` 检查） |

## 2 体块、融合与布尔

| 事项 | 实现 | 版本核对 |
| --- | --- | --- |
| 程序化体块（阶段 S2） | 由脚本生成的基本体与扫掠体：沿骨架中心线放置截面环（截面形状用超椭圆参数，见 `metrics_mesh.superquadric_radius`），用 `bmesh` 蒙面；或元球（`bpy.data.metaballs`）按骨段放置 | — |
| 距离场融合（阶段 S4F，02 §7.6） | 路线一：各制作单元合并后体素重网格（Remesh 修改器 `mode = 'VOXEL'`，或 `bpy.ops.object.voxel_remesh()`，体素尺寸由规格的最小特征尺寸决定）；路线二：几何节点 Mesh to Volume → Volume to Mesh；路线三：几何节点的 SDF 栅格节点做带过渡半径的平滑并集 | 核对：SDF 栅格节点（Mesh to SDF Grid、SDF Grid Boolean、Grid to Mesh 等）是否在所用版本提供且非实验特性 |
| 过渡半径控制 | 融合前在交界处按 02 §7.6 的过渡半径放置过渡体；融合后用 `bl_measure.section_area` 沿交界采样截面积，检查单调与曲率连续 | — |
| 布尔 | Boolean 修改器，`solver = 'EXACT'`；只用于刚性件开槽、口腔与鼻孔开口等确需布尔处 | 核对：求解器枚举值（各版本增减过选项） |
| 融合后重拓扑 | 主体皮肤：把体块站位连成骨架图，用 Skin 修改器沿各段中心线生成横截面环，Subdivision Surface 细分为全四边形后用 Shrinkwrap 贴到融合高模（`bl_fusion.retopo_from_stations`），环线垂直于肢体轴线、关节处有环线。没有站位的形体：四边形重网格 `bpy.ops.object.quadriflow_remesh(...)` 作初稿。两者之后都按 02 §6、07 §4.4 用脚本修正局部（眼口环线、极点位置）；细节通过多级细分或法线贴图找回 | 核对：算子参数名；Skin 修改器的 `skin_vertices` 数据层与 `use_root` |
| 贴合 | Shrinkwrap 修改器把重拓扑网格贴回高模 | — |

## 3 雕刻细化

后台脚本不能直接驱动交互式雕刻笔刷，按下列等效手段实现；有界面会话时可用雕刻模式，结果同样要过闸口。

| 目的 | 实现 |
| --- | --- |
| 高模载体 | Multires 修改器（`bpy.ops.object.multires_subdivide(modifier=名称, mode='CATMULL_CLARK')`）；细分级别由规格的最小细节尺寸与体长像素数推出，写入规格文件后不得下调 |
| 一级形（肌群、骨点、脂肪垫） | 以标志点和骨架为参照的位移场：对顶点按测地距离衰减沿法线或指定方向位移（`numpy` 批量写 `mesh.vertices.foreach_set`）；或 Lattice、Hook、形态键 |
| 二级形（皮褶、腱、血管、趾垫） | 沿曲线的截面扫掠位移；Displace 修改器配程序化纹理与顶点组遮罩；几何节点 Set Position |
| 三级形（毛孔、细鳞、皱纹、角质环纹） | 程序化噪声、Voronoi、波纹纹理驱动的位移或法线；尺度由参考图实测的特征尺度换算（05 §4.2），不由参考图像素生成 |
| 平滑与体积保持 | `metrics_mesh.taubin_smooth`（不缩体积）；Corrective Smooth 修改器；修复范围用顶点组限定并按 09 §8.2 核验范围外不变 |
| 对称与不对称 | 先镜像建立对称基础，再按不对称清单施加个体差异（04 §8.1、06 §4.8）；花纹不镜像 |
| 禁止 | 任何以参考图为笔刷纹理、模板或位移源的做法 |

## 4 体表覆盖层

| 覆盖层 | 实现 | 版本核对 |
| --- | --- | --- |
| 毛发（离线版，保留在 `.blend`） | 曲线毛发对象（Curves）加几何节点毛发节点组（生成、插值、成簇、卷曲、噪乱等资产节点组）；方向场由体表梳理向量属性驱动；或粒子毛发系统 | 核对：曲线毛发对象与毛发节点组资产在所用版本是否提供（3.3 引入曲线毛发，3.5 起随附毛发节点组）；粒子毛发是否仍可用 |
| 毛发（实时版，交付级 L1–L3） | 03 §7.7 路线 B：毛发卡片或网格化发束。由曲线毛发转网格带，或沿导向曲线实例化卡片；卡片贴图由毛发自身渲染烘焙得到（反照率、Alpha、法线、根梢渐变、ID） | — |
| 羽 | 模板羽（羽轴、羽片、羽缘）先单独验收，再按羽区用几何节点 Instance on Points 实例化，方向取方向场；飞羽与尾羽逐枚独立对象并挂扇形骨 | — |
| 鳞、甲 | 模板鳞先验收；沿 UV 或沿曲面流线的点阵实例化，覆瓦层序由排布次序与法线偏移保证（02 §8）；实时版烘焙到法线与高度，轮廓处保留真实几何 | — |
| 斑纹生成 | 程序化纹理节点；反应扩散类斑纹用几何节点模拟区域，或用 `numpy` 在 UV 空间迭代后写入图像 | 核对：模拟区域（3.6 引入）、重复区域（4.0 引入）是否可用；不可用时走 `numpy` 路线 |
| 根部嵌入与层序检查 | `bl_measure.signed_distance`、`bl_checks.check_root_anchors` | — |

## 5 材质

| 事项 | 实现 | 版本核对 |
| --- | --- | --- |
| 基础着色 | Principled BSDF；动物材质金属度为 0（08 §5.3），结构色不用金属度表达 | 核对：插口名。4.0 起多个插口改名（次表面、高光、透射、清漆、绒光、自发光等），脚本必须用 `node.inputs.get(名称)` 取插口，取不到时列出 `node.inputs.keys()` 对照后再写，不得按旧名硬写 |
| 毛发着色（离线版） | Principled Hair BSDF（`ShaderNodeBsdfHairPrincipled`），黑色素参数或直接着色参数由实测毛色换算 | 核对：参数化模式枚举 |
| 次表面散射 | Principled 的次表面相关插口；半径按组织类型与实际尺度（03 §3） | 核对：插口名与散射方法枚举 |
| 薄膜干涉、虹彩 | Principled 的薄膜插口（厚度、IOR）；不可用时用按视角的色移节点（Layer Weight / Fresnel 驱动色带）近似并在报告中写明 | 核对：薄膜插口在所用版本是否存在（4.2 起提供） |
| 透射薄件（翼膜、鳍膜、耳廓逆光） | 透射加厚度图；厚度图由 `bl_bake.bake_derived(obj, "THICKNESS", ...)` 烘焙 | — |
| 眼 | 巩膜、虹膜、瞳孔、角膜分层几何：角膜为独立透明壳，虹膜内凹，湿润层与泪阜单独材质（04 §4.1、03 §8.6） | — |
| 色值写入 | 十六进制色值按 sRGB 声明，用 `color_tools` 的统一函数做一次 sRGB→线性转换后写入插口（08 §5.5）；线性色值直接写 | — |
| 节点命名 | 每个材质单元一个节点组，名称等于材质单元 ID；辅助节点以 `HELPER_` 前缀命名并在烘焙后清除 | — |

## 6 UV、烘焙与贴图

| 事项 | 实现 |
| --- | --- |
| 缝线与展开 | 缝线放在腹中线、肢内侧、耳后、尾腹侧等隐蔽处（04 §3.2）；`bpy.ops.uv.unwrap(method='ANGLE_BASED', margin=...)`；排布 `bpy.ops.uv.pack_islands(margin=...)`；头、眼周、足的纹素密度不低于身体平均的 2 倍 |
| 纹素密度检查 | 按面计算 UV 面积与世界面积之比，统计同类部件的偏差（门限见 `config/defaults.json` 的 `delivery.uv_texel_uniformity_tol`） |
| 烘焙 | `scripts/bl_bake.py`：`available_bake_types()` 先检测所用版本支持的烘焙类型；`bake_map` 做原生类型与高模到低模；`bake_derived` 做曲率、厚度、ID；分辨率、采样、边缘扩张、位深取自配置 |
| 笼体与射线距离 | 高模到低模必须给出 `cage_extrusion_L`（体长的比例），取值先用穿插检测确定并写入规格文件 |
| 通道打包 | glTF 的 MetallicRoughness 贴图：G = 粗糙度，B = 金属度；Occlusion 用 R 通道，可与其同图。用 `numpy` 合成并保存，数据贴图 16 位烘焙、导出时按目标格式量化 |
| 反照率 | 只烘颜色通道（`bl_bake` 已关闭直接光与间接光）；不含光影、AO、湿润、泥污等瞬时状态 |
| 贴图来源登记 | 每张贴图在规格文件 `texture_lineage` 登记生成链与输入哈希；`bl_checks.check_texture_lineage` 拒绝任何输入为参考图或其派生图的贴图 |

## 7 绑定与动画

| 事项 | 实现 | 版本核对 |
| --- | --- | --- |
| 骨架生成 | 脚本按 `templates/rig_templates.json` 与规格文件创建骨架：编辑模式写 `edit_bones` 的 head、tail、roll、parent、`use_deform`；roll 由 bend_vec 计算（`edit_bone.align_roll(向量)`） | 核对：`align_roll` 的参数含义 |
| 控制层 | 约束：`IK`、`LIMIT_ROTATION`、`COPY_ROTATION`、`COPY_TRANSFORMS`、`DAMPED_TRACK`、`STRETCH_TO`、`SPLINE_IK`；驱动属性用自定义属性加驱动器。多段腿 IK 复用经过验证的生成器（如自带的绑定生成插件的肢体模块），不手写（07 §7.2） | 核对：绑定生成插件在所用版本的模块名、肢体类型与生成算子 |
| 蒙皮 | 初始权重：`bpy.ops.object.parent_set(type='ARMATURE_AUTO')`（热扩散）或按体区白名单的测地距离权重；随后 `vertex_group_limit_total(limit=4)`、`vertex_group_normalize_all()`、按白名单清零越界权重；扭转骨、修正形态键按 07 §6 | 核对：算子在后台模式下所需的选择与激活状态 |
| 权重转移 | Data Transfer 修改器（顶点组，最近面插值）把裸体基础体权重转到覆盖层与卡片（07 §6.6） | — |
| 校验 | `bl_checks.check_weights`、`check_topology_numbers`、`check_symmetry`、`check_transforms_applied`；压力姿势集下 `bl_measure.edge_stretch`、`bvh_overlap`、`section_area` | — |
| 动画生成 | 步态参数与足端轨迹驱动 IK，再烘焙：`bpy.ops.nla.bake(frame_start=, frame_end=, only_selected=True, visual_keying=True, clear_constraints=False, bake_types={'POSE'})`；每个片段一个 Action，推入 NLA 轨道以便 glTF 按片段导出 | 核对：Action 的数据结构（4.4 起为分槽 Action）；`nla.bake` 参数名 |
| 骨架与动画校验 | R1：`bl_rig_checks.check_bones_inside`、`check_joints_centered`、`check_bone_symmetry`、`check_hierarchy_naming`、`check_limb_ratios`；A1：`bl_rig_checks.check_animation`（在停用 DEF 骨约束的条件下逐帧采样烘焙后的片段，数值内核为 `anim_metrics.py`）。足端事件另可用 `bl_measure.footfall_events`、`bl_checks.check_ground_contact` | — |
| 次级运动 | 引擎侧弹簧骨（附配置说明），或 Blender 内模拟后烘焙为 DEF 骨关键帧（07 §6.7） | — |

## 8 分级、导出与预览

| 事项 | 实现 | 版本核对 |
| --- | --- | --- |
| 减面 | Decimate 修改器（`COLLAPSE`，保护 UV 缝与对称）作初稿；关节环线、眼口环线、剪影关键边用顶点组保护；减面后重跑 R2 压力姿势与剪影指标 | — |
| LOD | 交付级 L2 内含 LOD 链，面数比与切换阈值取自配置；各 LOD 共用骨名 | — |
| Impostor（交付级 L3） | 固定机位图集渲染（反照率、法线、深度或遮蔽分通道）；烘焙光照只进独立遮蔽通道，不进 BaseColor | — |
| 导出 | `scripts/bl_export.py`：`export_level` 只传入所用版本算子实际支持的参数并记录被忽略的参数，导出后用 `inspect_glb` 读回文件中的节点、蒙皮与动画名；`roundtrip_check` 做往返测试 | 核对：记录中 `ignored_params` 非空时，按该版本文档找到等效设置后重新导出 |
| glTF 材质扩展 | 透射、体积、绒光、清漆、各向异性、虹彩、IOR、高光、自发光强度等扩展由导出器按 Principled 插口映射 | 核对：所用版本导出器支持的扩展清单；目标引擎导入器支持的扩展清单 |
| 压缩 | Draco 网格压缩由导出器选项开启；meshopt 与 KTX2/Basis 纹理压缩用 glTF 官方工具链在导出后处理 | 核对：目标引擎导入器是否支持；不支持时同时交付未压缩版本 |
| 预览器 | `scripts/build_preview.py`，见 `references/previewer.md`；一致性对照渲染 `bl_render_review.render_parity_set`（导入导出的 `.glb` 到临时场景，一盏平行光加均匀环境光，渲染后清理） | 核对：glTF 导入算子在所用版本的参数名 |

## 9 使用前核对步骤（逐项执行，结果写入验收报告）

对上表每个标“核对”的项，在所用 Blender 版本中执行：

1. 属性与插口：`[p.identifier for p in 对象.bl_rna.properties]`；节点插口 `node.inputs.keys()`。
2. 枚举值：`对象.bl_rna.properties['属性名'].enum_items.keys()`。
3. 算子参数：`bpy.ops.模块.算子.get_rna_type().properties.keys()`。
4. 节点类型是否存在：`hasattr(bpy.types, '节点类名')`；几何节点资产节点组是否随版本提供：在资产库中按名称查询。
5. 插件模块：`bpy.context.preferences.addons.keys()`；4.2 及以上的扩展按该版本文档的扩展接口查询。
6. 渲染引擎枚举：`bpy.types.RenderSettings.bl_rna.properties['engine'].enum_items.keys()`（实时预览引擎的标识在不同版本间变化）。
7. 查不到或与本文件不一致时，以该版本官方文档为准，按文档写法实现，并把差异记入决策日志；不得凭记忆猜测后直接使用。

运行验证范围：Blender 侧脚本只在 Blender 5.3 的无界面模式、CPU 设备、基本体测试场景上运行过；GPU 各后端、其他版本、真实资产规模均未运行验证。因此：本 skill 的全部 Blender 侧脚本（`gpu_setup.py` 与文件名以 `bl_` 开头的脚本）首次在某一 Blender 版本或某一 GPU 后端上使用时，先在一个由基本体构成的测试场景上各运行一次，确认无报错且输出合理，再用于资产；`bl_checks.py` 的自证（`selfproof`）必须通过，否则对应检查器输出“不可判断”（09 §6.5）。
