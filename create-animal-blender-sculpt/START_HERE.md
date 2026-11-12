# START_HERE（固定入口，只更新不删除）

**任务一句话目标**：依据《动物类3D建模skill创建任务指令.md》（唯一权威、只读）与「需求说明」目录全部文档，从零创建基于 Blender 的动物类游戏资产 3D 建模 skill `animal-blender-sculpt`，打包为 zip 交付（用户后续要求由 `.skill` 改为 `.zip`）；不做实例验证；全程主智能体完成，不用子代理。创建阶段未运行 Blender；交付后经用户明确同意（裁决 J19），用 bpy 模块在 Blender 5.3 无界面模式实跑了 Blender 侧脚本（R14），GPU 路径仍未运行。其后应用户要求三次补全（R15 顺肢体重拓扑与缝线；R16 校验器、审查包、一致性、报告、流程驱动与端到端；裁决 J20 允许参考用户上传的植物类 skill 的结构）。

## 位置（均为绝对路径）
- 任务指令（只读权威）：`/home/user/create-animal-blender-sculpt/create-animal-blender-sculpt/动物类3D建模skill创建任务指令.md`
- 需求说明目录（只读）：`/home/user/create-animal-blender-sculpt/create-animal-blender-sculpt/需求说明`
- 工作目录：`/home/user/create-animal-blender-sculpt/create-animal-blender-sculpt`
- skill 目录（直接在此编写）：`/home/user/create-animal-blender-sculpt/animal-blender-sculpt`
- 输出目录（只放最终压缩包 animal-blender-sculpt.zip）：`/home/user/create-animal-blender-sculpt/dist`
- git 分支：`claude/animal-blender-sculpt-skill-62iskf`（提交并推送到此分支；PR 由用户在界面创建，推送即更新，不另建）

## 工作目录结构
- `START_HERE.md` 本文件；`INDEX.md` 索引；`CHECKPOINT.md` 检查点
- `台账/01_需求提取/` 需求文档提取全文与逐文档要点
- `台账/02_追溯表/` 需求追溯表、吸收台账（机器可读）、源覆盖核对
- `台账/03_裁决与矛盾/` 矛盾歧义处理、裁决记录、补充内容清单、方案
- `台账/04_问题与修复/` 问题与修复记录
- `台账/05_静态检查/` 检查命令与原始输出
- `台账/06_清单与对齐/` skill 文件清单与对齐核对表
- `台账/07_打包复查/` 打包与解压复查记录
- `检查脚本/` 工作用脚本（枚举、核对、静态检查；`bpy_tests/` 为 Blender 实跑测试），不进 skill
- `快照/NN/` 每里程碑 skill 目录完整副本
- `备份/` skill 目录原有内容的移入处
- `需求说明/`、`灰色毛驴参考图/` 输入（只读；参考图属“实例验证”材料，按指令忽略）

## 恢复步骤
1. 读本文件。2. 读 `CHECKPOINT.md` 确认阶段与下一步。3. 读 `INDEX.md` 定位详情文档。
4. 索引找不到就在工作目录全文检索，找到后补登索引。5. 完整读相关详情文档再动手；核对需求须回读原文。
6. 仍找不到视为丢失：重新获取，不凭记忆补写。
另：每个里程碑开始前、写交付说明前，重读任务指令文件与本文件。
