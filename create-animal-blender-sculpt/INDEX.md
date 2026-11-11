# INDEX
| 编号 | 主题 | 相对路径 | 一句话摘要 | 关键词 | 最后更新(UTC) |
|---|---|---|---|---|---|
| D01 | 裁决记录 | 台账/03_裁决与矛盾/D01_裁决记录.md | J01–J07：参数歧义、目录位置、实例验证忽略、吸收规范执行方式(锚点外置/G6未达标)、不跑bpy、references构建方案、统一阶段编号 | 裁决 J06 构建 锚点 阶段编号 S4F | 2026-11-11 |
| N01 | 01 阅读笔记 | 台账/01_需求提取/N01_阅读笔记.md | 01 文档逐块阅读时记录的编辑要点 | 01 拆解 层级 记号 | 2026-11-11 |
| N02 | 自撰文件清单与承诺 | 台账/01_需求提取/N02_自撰文件清单与承诺.md | references 中已引用、必须由我撰写的文件清单 | pipeline review-protocol blender-implementation metrics | 2026-11-11 |
| T01 | 构建脚本 | 检查脚本/build_refs.py | 源文档+编辑规则→skill references 与吸收台账 JSONL | build_refs 台账 ledger 生成 | 2026-11-11 |
| T02 | 编辑规则 | 检查脚本/edits/ | common.py 通用记号规则；NN.py 每份文档的切分/删除/替换/插入规则（即甄别结论） | edits 甄别 修改后采纳 不采纳 | 2026-11-11 |
| L01 | 吸收台账(分文档) | 台账/02_追溯表/ledger_NN.jsonl | 每个源非空行一条：判定、理由、落地文件与行、状态；build_report_NN.json 为构建统计 | ledger 追溯表 台账 jsonl | 2026-11-11 |
| S01 | 快照 01 | 快照/01/ | M1 结束时 skill 目录完整副本（references 01–09 共 35 文件） | 快照 回退 | 2026-11-11 |
| F01 | 问题与修复记录 | 台账/04_问题与修复/F01_问题与修复记录.md | 真实运行脚本时发现的问题、根因、修复与回归证据（F-001 起） | 问题 修复 自证 配准 像素中心 | 2026-11-11 |
| R01 | 检查器自证首次通过记录 | 台账/05_静态检查/R01_checker_selfproof.txt(.json) | checker_selfproof.py --slow 原始输出，13 项通过 | 自证 selfproof 原始输出 | 2026-11-11 |
| R02 | 离线全链路自测记录（含失败轮） | 台账/05_静态检查/R02_offline_selftest.txt、R02b、R02c(.json) | offline_selftest.py 三轮原始输出：R02、R02b 失败，R02c rc=0 | 离线自测 配准还原 失败 通过 | 2026-11-11 |
| R03 | 检查器自证复跑 | 台账/05_静态检查/R03_checker_selfproof.txt(.json) | 像素约定修复后的自证复跑原始输出 | 自证 回归 | 2026-11-11 |
| R04 | 预览器模板无头浏览器测试 | 台账/05_静态检查/R04_preview/ | 合成 GLB + build_preview.py 生成的预览器在无头 Chromium 中的三轮运行输出(R04_run1–3.txt)与截图；run3 rc=0 | 预览器 three.js playwright 爆炸 导出 | 2026-11-11 |
| T03 | 预览器源码与组装 | 检查脚本/preview_src/、检查脚本/build_preview_template.py、make_test_glb.py、test_preview.js | 预览器模板的分件源码（three 打包件、css、js、html 骨架）与组装/测试脚本 | 预览器 模板 组装 | 2026-11-11 |
