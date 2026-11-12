---
name: animal-blender-sculpt
description: 动物类游戏资产 3D 模型的 Blender 建模/雕刻与制作。依据用户提供的动物参考图，在 Blender 中用程序化体块、距离场融合、几何节点、雕刻细化、重拓扑、曲线毛发与羽鳞实例化制作生产级写实动物资产，含骨骼绑定与骨骼动画、PBR 材质与烘焙、L0–L3 四个交付级的 glb/fbx 导出与 Three.js 交互预览器，全程以量化指标和多视角视觉审查逐闸口验收。适用于哺乳类、鸟类、爬行类、两栖类、鱼类、昆虫与节肢动物、软体动物、刺胞与棘皮动物、海洋哺乳类、翼手类与翼龙、古生物与幻想生物、合成怪兽、群体及动物的穿戴物。当用户要求按参考图制作、雕刻、绑定、赋材质或导出动物类游戏模型时使用。不适用于：人形角色、载具、建筑、道具、植物与场景等非动物资产；图生 3D、文生 3D 或把参考图投射到模型上的做法；光滑卡通玩具风格的造型；不使用 Blender 的流程。
---

# animal-blender-sculpt

按参考图在 Blender 中制作动物类游戏资产：高精度、高保真、高还原，可直接用于游戏开发并适合骨骼动画。还原对象是参考图上各部件的轮廓、形状、大小、色泽、图案、纹理、材质、位置、精细度，并保留该物种区别于近缘种的辨识特征（01 §1.2，不少于 3 条）。“是否还原”由数据审查与多视角视觉审查共同判定，不由自述判定。

记号：`层级 L0–L5` 是部件层级树；`交付级 L0–L3` 是交付分级；单独的 `L` 是体长（如 `0.05 L`）；`特征尺寸 L` 与 `主体外接尺寸 E` 是度量方法的量（09 §0.5）；`阶段 S0–S9、S4F、S5a–S5c、S8a、SX` 是统一生产链阶段；`RP01–RP14` 是审查点；“细则 NN §x.y”指 `references/NN*-*.md` 中标题为 `NN §x.y` 的小节。

## 一、硬性规则（最高优先级；每条都有检查手段，任何情况下不得违反）

| # | 规则 | 检查手段 |
| --- | --- | --- |
| 1 | **禁止图生 3D 及同类手段**：图生 3D 工具、文生 3D、从参考图做单目深度或法线估计后生成网格或位移、NeRF 与高斯泼溅等从图像重建几何、从参考图拟合参数化动物模型后直接作成品网格、封装上述功能的插件或在线服务，一律不用。 | 生产台账记录每一步建造操作与所用工具；`scripts/camera_registration.py` 只把掩膜用作比较目标；插件启用前按 `references/gpu-plugins-environment.md` §6 逐条核对；RP01 与终审核对台账中无此类操作 |
| 2 | **禁止把参考图贴在模型上**：参考图（含裁切、描摹、变形、调色后的版本）不得用作颜色、法线、粗糙度或任何其他贴图；不得投影绘制、视图投影 UV 后贴图、以参考图为笔刷或模板、从参考图烘焙、用 AI 从参考图生成贴图。参考图只用于测量、取色、比对与视口背景对齐比例。全部贴图由程序化方式生成、按测得的统计值生成，或由模型自身烘焙。 | 契约登记参考图指纹；每张贴图登记生成链；`scripts/bl_checks.py` 的 `check_texture_lineage`、`check_no_background_image_in_materials`；`scripts/checker_selfproof.py` 的贴图粘贴对照样例 |
| 3 | **禁止玩具感与假动物感**：不得做成光滑、均匀、对称的卡通玩具感模型（判定见细则 04），不得出现僵硬玩偶、体块拼接、头盔式毛发、解剖错误、对称呆板（细则 06）。 | 04 §9 的数据自检指标与 TS-01–TS-15 逐项判定；06 §13 验收清单；RP03、RP05、RP08、RP14 |
| 4 | **禁止幻觉审核**：没有达标就不得判通过。每个“通过”必须同时有数值报告与带证据的视觉审查文本，并经独立语义检查。数值不通过不得被视觉覆盖；数值通过而视觉不通过同样判不通过。 | `references/review-protocol.md` §2 的流程；检查器先自证（09 §6）；契约门限只许收紧（`scripts/contract.py`）；台账哈希链（`scripts/ledger.py verify`） |
| 5 | **真实执行**：每一步真实执行并留下命令、输出与图像。无法运行 Blender、无法渲染或无法调用某工具时，写“未执行、未验证”，不得声称完成，不得估算填表（07 §10.3、03 §18.6）。 | 生产台账与证据文件；验收报告的未达标清单（09 §9.4） |
| 6 | **禁止硬编码**：本 skill 的任何文件中不写入某一物种、某一参考图或某一资产的具体参数值、部件名、文件名或调色板。每个资产的具体数值只写在该资产自己的规格文件中。细则中的示例数值均标“仅示意格式”，不得当作取值。 | 资产数值全部进入由 `templates/asset_spec.json` 复制出的规格文件；`scripts/consistency_check.py` 校验配置与细则一致 |
| 7 | **交付规格固定**：贴图分辨率、采样数、烘焙精度、细分级别、纹素密度、验收项不因耗时、硬件或步骤繁琐而降低、跳过或放宽。GPU 不可用时按规定顺序回退，质量参数不变。低配快速查看的图标注“非验收预览”，不作验收证据，不作最终产物。 | `config/defaults.json` 中 `ov` 为 `false` 的项不可覆盖；`references/gpu-plugins-environment.md` §4、§5；每次渲染与烘焙的设备确认记录 |

优先级：本节硬性规则 > 细则 01–08（内部分工与冲突裁决以各细则写明的分工为准）> 细则 09（与细则 01–08 冲突处，门限与类别判据以细则 01–08 为准，取更严者）> 专业知识。

## 二、核心流程

完整的阶段表、闸口、返工与回环规则在 `references/pipeline.md`，按它执行；下面只是主干。

1. **开工准备**：环境自检 → GPU 检测 → 配置一致性 → 检查器自证 → 离线全链路自测 → 建规格文件与生产台账（`references/pipeline.md` §2）。
2. **S0 诊断 → S1 全局控制**：处理参考图（`references/reference-image-handling.md`），判定类群、物种与不少于 3 条近缘种区分特征，建立比例、标志点、部件层级树与任务卡；写入验收契约静态段后才开始建造。审查点 RP01。
3. **S2 骨架与基础体块**：按裸体表面建白模，核对整体剪影与比例；通过后冻结相机。RP02。
4. **S3 头部与五官 → S4 身体解剖形态**：部件逐个完成，一任务一属性层；每个部件先单独审查（RP03、RP06）。
5. **S4F 融合与焊接**：有机肌肉体积部件融合为单一皮肤流形（RP05，即它们的适配审查）；通过后皮肤冻结。
6. **S5、S5a、S5b、S5c**：绑定准备度、骨架、蒙皮、控制层（RP07）。是否制作骨骼动画按 `references/deliverables.md` §4 判定。
7. **S6 体表覆盖层 → S7 附属与特征物**：方向场、单元模板、阵列；刚性件锚定（RP08、RP03、RP04）。
8. **S8 材质（MS4–MS8）→ S8a 动画**：试片先行、受控赋值、色彩管线与校色（RP09、RP10）；动画生成与校验（RP11）。
9. **S9 摆姿势与整体校准**（RP13）→ **SX 分级派生、导出与预览器**（RP12）→ **终审**（RP14）→ 编写验收报告并判定终态。

始终遵守：

- 每个部件、每个属性层、每个阶段完成后立即审查，通过才进入下一步；不达标按归因返工，回修上限用尽后走降级链并如实列出，终态只有 PASSED、PASSED_WITH_DEGRADATION、FAILED、UNSUPPORTED、REJECT_INPUT（`references/pipeline.md` §5）。
- 影响整体剪影或比例的修改回到 RP02；已冻结的部件按“解冻 → 修改 → 重新验收 → 重新冻结 → 复验依赖它的部件”处理；皮肤被改动回到 S4F（`references/pipeline.md` §6）。
- 参考图未覆盖的视角按解剖规律推断并标注“推断”，与可见部分同等严格地审查；每次视觉审查都用 10 个全景机位（`references/review-protocol.md` §1）。
- 建造步骤一律调用 `references/pipeline.md` §9 入口表中的脚本（可由 `scripts/bl_pipeline.py` 按规格文件逐步驱动），参数只来自规格文件，操作记录写入生产台账，记录不成立即停；每个审查点用 `scripts/review_pack.py` 生成问卷骨架与对照图版并校验作答（`references/review-protocol.md` §2）。
- 凡可用 GPU 的环节都用 GPU，并逐次确认设备（`references/gpu-plugins-environment.md`）。
- 不向用户索取中途确认：证据不足处按 03 §18 的自决规则裁决，记入决策日志。

## 三、文件导航

`SKILL.md` 只写流程主干与必须遵守的规则；细则在参考文档，可执行的检查与生成在脚本，固定内容在模板，数值在配置。各文件内容互相对齐，同一事项只有一个权威位置。

### 参考文档（`references/`）——流程与横向规范

| 文件 | 用途 | 何时读取 |
| --- | --- | --- |
| `pipeline.md` | 统一生产链：阶段、闸口、两级审查、返工与降级、回环、台账与续跑 | 开工时通读；每个阶段开始前读对应行 |
| `review-protocol.md` | 机位、光照、审查流程、RP01–RP14 的图像集、数据审查项、问卷与通过标准 | 每个闸口审查前 |
| `reference-image-handling.md` | 参考图用途边界、防扁平与推断、参考图错误判定、多视图配准与留出 | 阶段 S0；出现视图矛盾或疑似错误时 |
| `sculpt-methods-by-taxon-and-part.md` | 各类群、各部位的建造与雕刻做法及易错点；复用与实例化规则 | 阶段 S2–S7 做每个部件前 |
| `blender-implementation.md` | 各操作的 Blender 实现手段、脚本入口、使用前的版本核对步骤 | 写任何 Blender 脚本前；API 不确定时 |
| `gpu-plugins-environment.md` | 环境检测、GPU 启用与验证、回退顺序与禁止做法、非验收预览、插件规则 | 开工准备；每次渲染与烘焙前；出现设备或显存问题时 |
| `deliverables.md` | 四个交付级、文件命名、glb 内容、骨骼动画交付、压缩、交付前核对 | 阶段 S1 定预算时；阶段 S8a、SX |
| `previewer.md` | 预览器的生成、注入数据、功能、爆炸拆解规则、与 Blender 显示一致性 | 阶段 SX |

### 参考文档（`references/`）——细则 01–09

| 文件 | 内容 | 何时读取 |
| --- | --- | --- |
| `01a-decomposition-diagnosis-hierarchy.md` | 01 §0–§4：参考图诊断、全局控制、层级树、属性层 | S0、S1 |
| `01b-decomposition-implementation-granularity.md` | 01 §5–§9：实现方式判定、材质隔离、粒度与强制切分点、镜像实例化、T1 | S1 拆部件；S5 |
| `01c-decomposition-taskcard-acceptance.md` | 01 §10–§14：阶段闸口、任务卡模板、术语词表、验收反馈、自检清单 | 写每张任务卡时；返工归因时 |
| `02a-seamless-skeleton-anatomy-mesh.md` | 02 §1–§6：一体化原则、骨架与锚点类型、解剖要点、身体网格与拓扑 | S2；S4F 前 |
| `02b-seamless-fusion-coverings-penetration.md` | 02 §7–§12：融合流程、覆盖层、附属器官与五官、防穿模、姿态、光学融合 | S3、S4F、S6、S7 |
| `02c-seamless-gates-acceptance-params.md` | 02 §13–§17、附录：群体、交付、闸口、检查项与修复、默认参数 | RP04、RP05；出现穿模、分离、拼接时 |
| `03a-material-principles-science.md` | 03 文首–§3：八道防线、动物材质学基础 | MS0；材质开工前 |
| `03b-material-units-evidence-mss.md` | 03 §4–§6：材质单元、证据包、材质规格表 | MS1–MS3 |
| `03c-material-controlled-assignment.md` | 03 §7：受控赋值、试片先行、通道分离、毛羽鳞路线、导出降级、LOD | MS4–MS5；SX |
| `03d-material-animal-specifics.md` | 03 §8：毛、羽、鳞、甲、裸皮、眼、口腔、角质等专项 | 做对应材质单元时 |
| `03e-material-metrics-acceptance-feedback.md` | 03 §9–§10：度量指标、验收渲染、审计表、反馈归因 | RP09、RP10 |
| `03f-material-freeze-taxa-stages-selfcheck.md` | 03 §11–§18：冻结回归、类群重点、MS0–MS8、材质任务卡、自决与决策日志 | 材质全程；任何需要自决时 |
| `04a-realism-scope-toyfeatures-evidence.md` | 04 §0–§2：来源约束、玩具感特征清单 TS、证据采集 | S0；每个部件开工前 |
| `04b-realism-structure-head-coverings.md` | 04 §3–§5：结构层、头部五官、覆盖层规则 | S2–S6 |
| `04c-realism-material-color-life.md` | 04 §6–§8：材质与光学、颜色与图案、生命感 | S8；破对称与痕迹 |
| `04d-realism-review-anticheat-taxa.md` | 04 §9–§12、附录：渲染矩阵、自检指标、视觉审查协议、防投机、类群补充 | 每个闸口审查；终审 |
| `05a-fidelity-scope-principles-types.md` | 05 §0–§3：还原一致性的原则、型别与部件、诊断 | S0、S1 |
| `05b-fidelity-measurement-spec.md` | 05 §4–§5：参考图量化反推、部件规格书模板 | S0–S1 实测；写规格时 |
| `05c-fidelity-geometry-pbr-procedural-lighting.md` | 05 §6–§9：几何与形变、PBR、程序化覆盖层与斑纹、光影兜底 | S2–S8 |
| `05d-fidelity-acceptance-loop.md` | 05 §10–§12：验收闭环、反向检查、执行顺序、交付前自检 | 每个闸口；终审 |
| `06a-lifelike-scope-principles-typepacks.md` | 06 文首–§3：十二条底层逻辑、五大病灶、类型包 | S0 选类型包 |
| `06b-lifelike-general-rules.md` | 06 §4：比例、脊柱、肌肉皮肤、头、四肢步态、毛羽鳞、姿态、个体差异、奇幻生物 | S2–S7、S9 |
| `06c-lifelike-topology-materials-animation.md` | 06 §5–§10：拓扑绑定、几何贴图分工、材质渲染、状态、动画适配、群体 | S5、S8、S8a |
| `06d-lifelike-workflow-failures-checklist.md` | 06 §11–§14：流程、失败模式、验收清单 | 终审；排查假动物感时 |
| `07a-rig-scope-problems-architecture.md` | 07 §0–§3：保证边界、问题全景、R 轴架构 | S0 判定动画需求；S5 前 |
| `07b-rig-r0-readiness-r1-skeleton.md` | 07 §4–§5：R0 绑定准备度、R1 骨架 | S5、S5a |
| `07c-rig-r2-skinning.md` | 07 §6：蒙皮、次级运动、特殊体制、压力姿势集 | S5b、S6 |
| `07d-rig-r3-control-a1-animation-x1-export.md` | 07 §7–§9：控制层、动画、导出 | S5c、S8a、SX |
| `07e-rig-protocol-difficulty-risks.md` | 07 §10–§14：执行协议、测量工具箱、视觉审查协议、体制难度与降级、归因 | 绑定与动画全程 |
| `08a-color-pipeline-principles-priors.md` | 08 §1–§5.2：色彩流程、去光影取色、颜色角色先验 | S0–S1 取色；MS2 |
| `08b-color-hard-intercepts-management-ruler.md` | 08 §5.3–§5.9：材质参数硬拦截、等效色、色彩管理、色彩标尺 | S8；每次评测渲染前 |
| `08c-color-qc-repair-terminal-states.md` | 08 §6–§11、附录：质检表、回修、降级链与终态、暗沉排查 | RP10；判定终态时 |
| `09a-metrology-basics-camera-registration-views.md` | 09 §0–§3：度量约定、相机配准、视图角色、留出与交叉核验 | S0 预配准；S2 配准与冻结 |
| `09b-metrology-contract-metrics-attribution.md` | 09 §4–§5：验收契约、并列指标、归因矩阵、视觉审查规范、对称度 | 写契约时；每个与参考比对的闸口 |
| `09c-metrology-checker-selfproof-ledger-repair-report.md` | 09 §6–§10、附录：检查器自证、台账、修复循环、报告与固定声明、规格填写项 | 开工准备；返工时；写报告时 |

### 配置（`config/`）

| 文件 | 用途 | 何时读取 |
| --- | --- | --- |
| `defaults.json` | 全部数值参数的集中登记：值、单位、来源、类别、可否覆盖、说明。脚本只从这里读数；资产覆盖项写在规格文件并进入契约 | 脚本自动读取；需要查门限或预算时 |

### 模板（`templates/`）

| 文件 | 用途 | 何时使用 |
| --- | --- | --- |
| `asset_spec.json` | 资产规格文件模板（含 09 §10.5 的填写项） | 开工准备时复制并逐阶段填写 |
| `acceptance_contract.md` | 验收契约可读版模板，由 `scripts/contract.py` 填充 | 契约写入时自动使用 |
| `acceptance_report.md` | 验收报告与交付说明模板（09 §9.1 固定段与三条固定声明） | 终审后编写报告 |
| `rig_templates.json` | 体制模板库：骨链、关节类型、屈曲方向、命名规则 | S0 选模板；S5a 建骨架 |
| `preview_template.html` | 预览器固定模板（内联 three.js 与查看器） | 由 `scripts/build_preview.py` 读取，不手工修改 |

### 脚本（`scripts/`）

纯 Python 与 numpy 的脚本可在 Blender 外运行；标“Blender 内”的脚本依赖 `bpy`，首次在某一 Blender 版本上使用前按 `references/blender-implementation.md` §9 核对。

| 文件 | 用途 | 何时运行 |
| --- | --- | --- |
| `env_check.py` | 环境自检：Python、numpy、文件、模块、Blender 能力 | 开工准备 |
| `gpu_setup.py`（Blender 内） | 检测并启用 GPU、逐次确认设备、采样 GPU 状态、回退、耗时对比 | 开工准备；每次渲染与烘焙前由其他脚本调用 |
| `consistency_check.py` | 核对配置与细则中的数值一致 | 开工准备；改动配置后 |
| `checker_selfproof.py` | 检查器自证：用好坏对照样例证明各检查器分辨得出好坏；门限标定 | 开工准备；新增或修改检查器后 |
| `offline_selftest.py` | 离线全链路自测：合成体上走通契约、配准、留出、度量、台账 | 开工准备 |
| `contract.py` | 验收契约：写入静态段、冻结相机、校验、收紧、登记标定门限 | S0 结束；S2 通过；每个闸口第一步 |
| `ledger.py` | 生产台账、阶段状态、状态查询、哈希链校验 | 每一步操作后；续跑时 |
| `camera_registration.py` | 相机模型、投影、相机配准与自检 | S0 预配准；S2 正式配准 |
| `metrics_image.py` | 图像类度量：剪影 IoU、轮廓距离、细节量比、区域指标、宽度剖面、频带能量、对称与镜像检测等 | 各与参考比对的闸口 |
| `metrics_mesh.py` | 网格类度量：网格健康、截面与 AR、relief、边拉伸、镜像误差、根部锚定 | S2–S7、S5b |
| `color_tools.py` | 色彩换算、ΔE2000、角色先验投影、等效色、色彩标尺评估 | 取色；S8；预览器一致性 |
| `gen_math.py` | 生成类脚本的数值内核：扫掠体、位移场、方向场扩散、表面点阵与实例矩阵、卡片条带、骨 roll 与铰链轴、两段 IK、步态相位与足端轨迹、权重合并、站位骨架图、UV 分片与隐蔽侧切线、纹素密度、通道打包；带自检 | 开工准备运行自检；被生成类脚本导入 |
| `anim_metrics.py` | 动画校验的数值内核：触地段与足滑、落足相位与占空比、速度一致、循环闭合、旋转翻转、加速度尖峰、关节限位、支撑多边形；带自检 | 开工准备运行自检；被 `bl_rig_checks.py` 导入 |
| `gen_parts.py` | 专用部件的参数化几何：眼的分层、眼睑同心壳、叶状薄壳（耳、鳍、冠）、薄膜、羽与扇形排布、齿与齿弓；环线计数与极点定位；带自检 | 开工准备运行自检；被 `bl_parts.py` 导入 |
| `ref_mask.py` | 参考图前景掩膜提取（附质量判定）、前景颜色聚类与面积占比、部件标注图的统计 | S0、S1 |
| `pattern_synth.py` | 花纹与分带贴图合成：按 UV 光栅化位置图，在三维空间生成斑点、环斑、条纹、网纹、斑驳、环带与渐变，面积占比解到实测值；带自检 | S8；被 `bl_patterns.py` 导入 |
| `light_color_solve.py` | 比较光照求解（方位、仰角、主光环境光比）与一轮校色（全局曝光与中性偏色分离、阻尼、夹取、先验投影）；带自检 | S8 的 MS7、S9；被 `bl_light.py` 导入 |
| `hair_synth.py` | 毛发导向曲线的梳理（外翘、下垂、成簇、卷曲、不穿入表面）与毛发卡片贴图合成；带自检 | S6；被 `bl_groom.py` 导入 |
| `spring_sim.py` | 次级运动的弹簧骨链模拟（段长保持、循环预热闭合）与引擎侧弹簧骨配置数据；带自检 | S8a；被 `bl_secondary.py` 导入 |
| `review_pack.py` | 审查包：按审查点生成问卷作答骨架、参考与渲染的对照图版、图像拼版，校验作答并给出判定（数值优先、证据与差异条数齐全、不接受笼统结论）；带自检 | 每个审查点的视觉审查前后 |
| `report.py` | 交付清单（逐文件哈希与 glb 内容统计）、交付前核对、验收报告的机械填写与固定段核对；带自检 | SX；终审后写报告 |
| `preview_parity.py` | 预览器与 Blender 渲染的一致性：生成对照参数、比较两侧同机位图（剪影配准、平均 ΔE2000、单材质 ΔE2000、偏暗像素）；带自检 | SX 的 RP12 |
| `post_export.py` | Impostor 图集拼合与帧表、Impostor 面片、压缩工具探测与执行记录、目标引擎导入核对清单；带自检 | SX |
| `bl_util.py`（Blender 内） | 生成类脚本的公共读写函数：网格与顶点组的批量读写、集合、算子参数按版本过滤、按规则建体区顶点组 | 被生成类脚本导入，不单独运行 |
| `bl_blockout.py`（Blender 内） | 按规格的中心线与超二次截面生成基础体块白模 | S2 |
| `bl_fusion.py`（Blender 内） | 体素融合为单一皮肤、交界带平滑、顺肢体走向的重拓扑（由体块站位，消除肢根自相交）与自动四边形重拓扑、回贴、多级细分 | S4F |
| `bl_sculpt.py`（Blender 内） | 程序化雕刻：标志点位移、折线沟嵴、程序化细碎起伏、限定范围平滑；逐条记录并核验范围外不变；保存冻结基线 | S3、S4、S7 及返工 |
| `bl_coverings.py`（Blender 内） | 方向场、单元模板铺设（羽、鳞、甲片）、毛发卡片、离线毛发 | S6 |
| `bl_rig.py`（Blender 内） | 建骨架（roll 由 bend_vec 决定）、限位、两段 IK、自动权重与权重清理、覆盖层权重转移、刚性件绑单骨、压力姿势集 | S5a–S5c、S6、S7、SX |
| `bl_anim.py`（Blender 内） | 步态参数生成移动循环、关键姿势动作、烘焙到 DEF 骨、片段属性、循环闭合检查 | S8a |
| `bl_materials.py`（Blender 内） | 按机器可读材质规格建材质、按骨架标 UV 缝线、UV 展开与纹素密度、色彩标尺场景与读数、ORM 通道打包 | S8 |
| `bl_parts.py`（Blender 内） | 眼与眼睑、口腔鼻孔开口（布尔并保留内衬）、齿列、叶状薄壳、薄膜、逐枚羽的扇形排布；关节环线补加与拓扑报告 | S3、S4、S6、S7；S4F 之后的拓扑修正 |
| `bl_rig_ext.py`（Blender 内） | 三段腿 IK、FK/IK 切换、扭转骨与权重拆分、修正形态键及驱动、驱动属性、扇形骨 | S5b、S5c、S6 |
| `bl_patterns.py`（Blender 内） | 花纹贴图的生成、写出与接入材质；结构色的薄膜或视角色移节点 | S8 |
| `bl_groom.py`（Blender 内） | 离线版毛发曲线的生成与梳理；毛发卡片贴图写出 | S6、S8 |
| `bl_secondary.py`（Blender 内） | 次级运动：弹簧骨链模拟烘焙为关键帧，或输出引擎侧配置 | S8a |
| `bl_light.py`（Blender 内） | 相机空间法线图与材质序号图的测量渲染、各材质单元明暗比与中位色、比较光照求解、校色轮 | S8 的 MS7、S9 |
| `bl_lod.py`（Blender 内） | 交付级派生：减面到预算、骨删减、LOD 链、Impostor 分视角渲染 | SX |
| `bl_measure.py`（Blender 内） | 测量工具箱：区域包围盒、截面、中心线、有符号距离、测地距离、重叠检测、落足事件等 | 所有需要测量处，不目测 |
| `bl_rig_checks.py`（Blender 内） | R1 骨架校验器（骨在体内、关节居中、左右镜像、层级与命名、骨长比）与 A1 动画校验器（循环闭合、足滑、穿地与悬浮、落足相位、占空比、速度一致、关节限位、旋转翻转、自穿插） | S5a 闸口；S8a 闸口 |
| `bl_checks.py`（Blender 内） | 闸口检查器：贴图来源、材质隔离、金属度、色彩空间、命名、水密、锚定、相交、眼睑同心、口腔包络、权重、拓扑、对称、冻结不变等 | 各闸口 |
| `bl_render_review.py`（Blender 内） | 审查渲染：验收规格、10 全景机位、冻结相机转换、固定光照、图 ID；预览器一致性的对照渲染 | 各闸口视觉审查前 |
| `bl_bake.py`（Blender 内） | 烘焙：原生类型、高模到低模、曲率、厚度、ID | S8；SX |
| `bl_export.py`（Blender 内） | 按交付级导出 glb 与 fbx（贴图按该级固定边长写出）、导出前检查、往返测试；预览器参数修改记录的回写 | SX |
| `bl_pipeline.py`（Blender 内） | 建造步骤的驱动：按规格文件逐步调用各建造脚本，记录写入生产台账，记录不成立即停 | S2–SX 各建造步骤（闸口审查仍逐个执行） |
| `build_preview.py` | 由固定模板生成预览器（可带一致性对照参数） | SX |
| `abs_common.py` | 公共库：配置读取、检查器输出格式、失败代码、安全名称、原子写入、PNG 读写 | 被其他脚本导入，不单独运行 |
