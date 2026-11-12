# Three.js 交互预览器

预览器由固定模板 `templates/preview_template.html` 生成。模板内联 three.js、查看器代码与样式；每个资产只注入数据，不改模板。生成脚本：`scripts/build_preview.py`。输出 `XX_preview.html` 是单文件，双击即可离线打开。

## 1 生成

```
python scripts/build_preview.py --asset XX --glb XX_L1_engine.glb --parts parts.json --params params.json --env env.json --out XX_preview.html
```

- 默认内嵌交付级 L1（`delivery.preview_embed_level`）；模型体积超过 `delivery.preview_embed_max_mb` 时脚本以退出码 1 结束，改为 `--glb XX_L2.glb --level L2` 重试。其余交付级在页面内用文件选择或拖入加载（浏览器从本地 `file://` 打开页面时通常不能读取同目录的其他文件）；文件名含 `_L0`–`_L3` 时自动归入对应交付级。
- 做 §5 的一致性对照时加 `--parity parity.json`（由 `scripts/preview_parity.py spec` 生成），页面上出现“导出对照图”按钮。
- 脚本校验：资产名安全、文件为 glTF 二进制、部件表字段齐全且节点名不重复、中文名含中文、主体皮肤恰好一个部件、模板中的注入标记恰好一处。任一不满足以退出码 2 结束。

## 2 注入数据

| 文件 | 内容 | 规则 |
| --- | --- | --- |
| `parts.json` | `[{"node", "name_zh", "group", "order"}]` | `node` 等于 glb 中的节点名；`name_zh` 用规范中文解剖术语，取自部件层级树与 01 §12；`group` 取 `skin`（融合后的主体皮肤，恰好一个）、`eye`、`teeth`、`tongue`、`keratin`（角、爪、蹄、喙鞘、甲等角质件）、`membrane`（翼膜、鳍膜、蹼等薄膜）、`cover`（毛、羽、鳞覆盖层）、`prop`（穿戴物）；`order` 为同组内的展开次序（由头至尾、由近端至远端递增） |
| `params.json` | `{"dimensions": [{"key","label_zh","node","axis","min","max","value"}], "materials": [{"key","label_zh","material","property","min","max","value"}]}` | 尺寸参数作用于节点缩放（`axis` 取 `x`、`y`、`z`、`uniform`）；材质参数作用于同名材质的属性（如 `roughness`、`metalness`、`emissiveIntensity`）；范围取规格文件允许的微调范围 |
| `env.json` | `{"exposure", "key_light": {"az","el","intensity"}}` | 与 Blender 评测渲染使用的曝光与主光一致（08 §5.5） |

## 3 功能（模板固定提供）

- PBR 光照环境与主光；轨道相机 360° 检视；重置视角。
- 视图：成品、线框、BaseColor、Normal、Roughness、Metallic、AO。
- 交付级 L0–L3 切换；显示当前交付级的三角面数、网格数、骨数、动画片段数。
- 尺寸与材质参数微调面板，记录每项修改的原值与新值。
- 爆炸拆解（§4）。
- 骨骼显示与动画播放（片段选择、播放与停止、速度、循环）；没有骨骼或动画时对应控件禁用。
- 一键导出当前交付级的 `.glb`，同时导出参数修改记录 `…_param_changes.json`。导出文件名带 `_preview_derived`，页面顶部固定提示“.blend 是唯一源文件；本页导出的文件是派生版本”。

## 4 爆炸拆解规则（固定在模板中，所有资产一致）

- 主体皮肤不移动；其余部件沿“部件中心 − 模型中心”的方向向外平移，位于中心附近的部件沿上方移出。
- 分组展开顺序由内向外分四环：眼、牙、舌为第一环；角质件与薄膜为第二环；覆盖层为第三环；穿戴物为第四环。位移量 = 展开量 × 模型尺寸 ×（基础系数 + 环序增量 + 组内次序增量），系数固定在模板中。
- 每个分组可单独勾选是否展开。
- 标签显示 `name_zh`，分列画面左右两侧，竖直方向自动错开不重叠，用引线连到部件中心；标签样式固定。
- 蒙皮部件在拆解时切换为脱离绑定的显示方式，使位移可见；展开量归零后导出不受影响。

## 5 与 Blender 显示一致

1. 预览器与 Blender 评测渲染使用同一个模型文件（导出的 `.glb`）、同样的线性色调映射与 sRGB 输出、同样的曝光（`env.json`）。模板使用线性色调映射，对应 Blender 的 Standard 显示变换。
2. 环境光照：模板内置一个程序化中性环境。Blender 侧做一致性评测时，使用 08 §5.5 的色彩标尺场景与等效的中性环境；两侧主光方位、仰角与强度取同一份 `env.json`。
3. 一致性按 08 §6 的“预览器与离线渲染一致性”指标用数值验收（平均 ΔE2000、单材质 ΔE2000、偏暗像素占比，门限见 08 §6 与 `config/defaults.json`），不以“看起来差不多”为准。步骤：`python scripts/preview_parity.py spec` 生成对照参数（机位、一盏平行光、均匀环境光、曝光；对照光照只为让两个渲染器逐项对应，不是审查光照）→ Blender 内 `bl_render_review.render_parity_set(glb, parity, out_dir)` 对同一个 `.glb` 逐机位渲染颜色图与材质序号图 → 预览器页面点“导出对照图”得到同机位的图 → `python scripts/preview_parity.py compare` 输出四条检查器记录（`PARITY.registration` 剪影配准、`PARITY.delta_e_mean`、`PARITY.delta_e_unit`、`PARITY.dark_pixels`）。配准不通过时其余三项为“不可判断”，先查两侧机位与模型是否相同。
4. 无法完全一致的特性在验收报告“预览器一致性”段写明差异：曲线毛发与卡片的差异、次表面散射、部分透射与薄膜干涉效果、环境贴图差异造成的高光形状差异。
5. 指标不达标时按 08 §6 的修复列排查环境全景、遮蔽半径与色调映射，不通过修改底色来凑一致。

## 6 参数回写

预览器中的微调只用于查看与沟通。需要采纳时，按导出的参数修改记录把改动写回 `.blend`（尺寸参数写回对应部件或骨的比例参数，材质参数写回对应材质单元的规格与节点）：`bl_export.apply_param_changes(record)` 先列出每条改动对应的对象或材质、原值与新值以及须解冻的部件清单（`apply=False`），确认后以 `apply=True` 写入；对不上对象、材质或属性的条目标为未解决，不猜测对应关系。随后被改动的部件走“解冻 → 修改 → 重新验收 → 重新冻结 → 复验依赖它的部件”，再重新导出各交付级与预览器。预览器导出的 `.glb` 不作为交付文件。

## 7 验收

- 预览器在浏览器中打开无报错；内嵌交付级正确显示；各视图、交付级切换、爆炸拆解（标签为中文解剖术语且无重叠）、骨骼显示、动画播放、参数微调、导出均可用。
- §5 的一致性指标通过，或差异已如实写明。
