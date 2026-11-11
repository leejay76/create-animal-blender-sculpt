# CHECKPOINT
- 阶段：阶段1 读取与追溯表（里程碑 M1），采用 J06 方案（`检查脚本/build_refs.py` + `检查脚本/edits/NN.py` 生成 references 与 `台账/02_追溯表/ledger_NN.jsonl`）
- 已逐字读完：任务指令；00；吸收规范；09(未建 edits)；01(已建)；02(已建)
- 下一步：读 03（1218 行，分 6 块）→ edits/03.py → 04 → 05 → 06 → 07 → 08 → edits/09.py；之后写 00 的台账、pipeline、SKILL.md、config、scripts、templates
- 统一阶段编号：S0–S4、S4F(融合)、S5–S9（02 的 0–10 已映射）；后续 03 的 MS0–MS8 在 S8 内，07 的 R0–R3 在 S5 内，A1/X1 在 S9 之后
- 规则复用：edits/common.py 的 BASE(XREF+SHORT+XREF_SEC+SECNUM)、LEVEL、STAGE、CLEAN
- 未决：无；最近快照序号：无
