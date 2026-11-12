# CHECKPOINT
- 阶段：应用户要求补写“顺肢体走向的重拓扑”与“按骨架标 UV 缝线”，在 Blender 5.3 实跑后重新打包（dist/animal-blender-sculpt.zip，91 个文件，哈希见 台账/07_打包复查/pack_06.json）。
- 刚完成：R15（六组实跑回归 124 步通过）；复审第 14–16 轮（R09）；absorb 核对 *_final6.json（问题 0）；解压复查 recheck_06.txt；快照 06。
- 下一步：skill 再有改动时，重跑 检查脚本/bpy_tests/ 的 t1–t6（需在暂存目录重新安装 bpy 模块）、全部 selfcheck、check_skill_internal、consistency_check、absorb_checks，重新打包与解压复查，更新 K01、A01、快照。
- 未决：无。未达标与未验证见 U01（第七、八节）：GPU 路径、其他 Blender 版本、生产规模、真实资产均未验证；眼周口周的局部布线与缝线没有脚本入口。
- 最近快照序号：06
