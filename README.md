# GWM 资产生产流程

> `test/unlit-appearance` 实验分支新增[无光照材质外观测试](docs/unlit_appearance_test.md)。使用 `--appearance-mode unlit`，并通过专用交付步骤生成 Y-up PLY、实际 PLY 标准预览和新 Metadata；未指定该模式时仍沿用下文固定光照方案。

> 最终交付目标以[资产输出规范](docs/asset_output_spec.md)为准：SH3、Y-up／+Z 前向、实际 PLY 标准预览及新 Metadata 字段。该文档单独列出尚未接入 CLI 的部分；下文为当前代码行为，旧检索字段不是新交付 schema。当前生成版 Metadata 以[资产库入库说明](docs/资产库标准化与入库工作说明.md)为准，source=gpt、sub_category 留空，顶层 brightness 使用“亮／暗／未知”。

## 当前流程：导出即结束

输入校验/筛选 → 尺寸约束建模与网格反馈迭代 → 选定尺寸合规网格 → 外观烘焙并导出3DGS PLY → 保存文件。
**不再回读渲染 PLY，不进行 PLY 视觉评审、数值外观验收、质量失败重试或场景插入。**
输出状态为 `exported_unreviewed`，`quality.ply.status=not_run`、`quality.automatic_pass=false`，不代表验收通过。
保留 Blend、PLY、双 Metadata、源网格参考对比图与 `row.mp4` 建模过程视频；视频只展示实际网格迭代，不冒充 PLY 预览，不生成 PLY 转台。
PLY 字节上限和基本文件有效性检查仍属于导出约束；`--budget-attempts` 仅控制满足字节预算的转换尝试，不执行质量评审重试。
`--spirula-path` 不再必需；`--min-ply-iou`、`--max-ply-mae` 是无效的旧参数，`--scene/--placement` 在此模式下不支持。
下文曾描述完整验收链路的部分以此处当前流程为准；历史记录不会因本次更改而被删除或改判。


本项目基于 VIGA 的 Generator / Verifier 角色，构建面向实物重建的 GWM 资产生产流水线。
`main` 为主开发分支；原版 VIGA 保留在 `viga` 测试分支，使用说明见 [原版 VIGA 文档](README_VIGA.md)。
主分支也保留原 `main.py` 和原 Agent 模式。
执行入口是 `python -m projects.gwm_asset`，必须在仓库根目录运行。

## GitHub 分支与本地目录对应关系

远程仓库：[Wting0106/VIGA-3D-Agent](https://github.com/Wting0106/VIGA-3D-Agent)。
以下为 2026-12-10 核对的状态；本地目录相对于 `/Users/wting/CODE/GWM/GPT_3d_asset/`。

| GitHub／本地分支 | 本地工作目录 | 用途 | 核对时提交 |
|---|---|---|---|
| `main` | `projects/VIGA-3D-Agent-GWM_asset` | 当前资产生成与主开发 | `522aa43` |
| `benchmark` | `projects/VIGA-3D-Agent` | 资产评测 | `e8e189f` |
| `GWM_asset` | 暂无独立工作目录 | 保留的旧版资产生成分支 | `e402a5c` |
| `viga` | 暂无独立工作目录 | 保留的原版基线分支 | `f83c58d` |

前两个目录是同一 Git 仓库的不同 worktree，共享仓库历史，各自检出不同分支。
**目录名不等于分支名**：`VIGA-3D-Agent-GWM_asset` 当前检出的是 `main`，并不是 `GWM_asset`。
`projects/viga/` 是早期运行环境和实例脚本目录，不是上述 `viga` 分支的独立工作目录。

核对时，GitHub `main` 与本地 `main` 的已提交版本一致；本地尚有未提交的修改，包括取消视觉／IoU 导出阻断、
默认 SH3 格式和新输出规范文档。这些修改不属于远程版本，需本地提交后再推送才会更新 GitHub。
提交号和未提交状态是本次核对快照，后续以实际 Git 状态为准：

```bash
git branch --show-current
git worktree list
git status --short
git ls-remote origin refs/heads/main refs/heads/benchmark refs/heads/GWM_asset refs/heads/viga
```

## 流程概览

流程：输入与相机/Box 校验 → 建立 Metadata → 逐视图审核 → 实例 accept/skip →
参数化尺寸建模与测量反馈 → 尺寸/轮廓/外观验收 → Cycles 烘焙与 Gaussian PLY 转换 →
字节预算 → 保存导出文件与网格迭代视频（不审核 PLY）。

## 安装

Host Python 3.10+：

```bash
python -m pip install -r requirements/requirement_gwm_asset.txt
```

另外需要：

- Blender 5.3，内置 Python 和 NumPy。
- Gaussian Splat Patch 0.2.2 的 `gs_patch` 包目录，包含 `mesh_convert.py`、`ply_io.py` 等。
- 当前导出模式不需要 Spirula Render；它只用于另行手动渲染 Gaussian。
- 支持图像输入和 Responses API 函数调用的模型服务。

Splat Patch 保持为外部依赖，不把 GPL 插件源码复制进本 MIT 仓库。项目地址：
[Splat Patch](https://github.com/timfennell/blender-splat-patch)。
把 `--splat-patch` 指向包本身，把 `--spirula-path` 指向 `spirula_render` 的父目录。
依赖检查会在任何模型调用前进行。Blender 的内置普通网格 PLY 导出不能代替 Gaussian 导出器。

## 准备输入

每个实物一个目录，名称用于追溯，不用于判断类别：

```text
instance/
  metadata.json                  # 可选：来源 instance_key、clip_id、obj_id
  input_views/
    camera.json
    frame_00.jpeg
    mask_00.png
    frame_01.jpeg
    mask_01.png
```

`camera.json` 必须为当前裁剪版虚拟相机格式：

```json
{
  "frame_filenames": ["frame_00.jpeg", "frame_01.jpeg"],
  "mask_filenames": ["mask_00.png", "mask_01.png"],
  "normalized_cam_positions": [[1, 0, 0], [0, 1, 0]],
  "cam_dists": [2.5, 2.5],
  "cam_fovs": [30, 30],
  "object_lwh": [0.8, 0.4, 1.2]
}
```

- `object_lwh` 为米制整体 Box 的 L/W/H，必须是三个有限正数。
- RGB 和 Mask 同分辨率，Mask 为 0/255 可见实例区域，不包含邻近物体。
- 五组逐视图数组必须等长，一一对应。`alpha_filenames` 可保留，但筛选/轮廓使用硬 Mask。
- `cam_dists` 是相机到 Box 中心的距离，`cam_fovs` 是水平视场角，单位为度。
- 资产局部坐标为 +Z 向上、-Y 为前，X/Y/Z 目标尺寸为 **[W,L,H]**；不会把长短轴排序。
- 虚拟相机方向固定采用 `(x,y,z) → (y,-x,-z)`，看向 `(0,0,H/2)`；这是本适配器的明确输入约定。
  先保留 `nominal/` 原参数渲染；比较视图允许在输入焦距的 0.65–1.35 倍、主点偏移 ±0.2 画幅范围内
  进行包围框图像配准，不改变几何、相机方位或模型尺寸，写入 `camera_registration.json`。
  这种配准补偿裁剪/Box 中心误差，不能声称是重新标定的真实相机；参考轮廓分数是配准后的分数。
  PLY 必须复用同一套配准参数，不能独立拟合来隐藏转换损失。
- 不支持原图版鱼眼相机 JSON。检测到 `camera_models` 或 `native_full_resolution` 会拒绝，不能拿裁剪版参数配原图。
- 物体整体 Box 即使偏松，也不会被模型擅自更改。Box 的真实精度由人工核验。
- `asset_to_box_matrix` 假设源 Box 原点在中心；若后续世界坐标来源不同，必须换用正确放置矩阵。

先只验证数据，不产生资产或调用模型：

```bash
python -m projects.gwm_asset inspect --input /path/to/instance/input_views
```

## 准备 Prompt 和模型凭据

通用约束已经放在 [projects/gwm_asset/prompts.py](projects/gwm_asset/prompts.py)；通常不需要每个实例重写完整提示词。
额外需求可写到 UTF-8 文本，使用 `--prompt-file`，参考 [example_prompt.txt](projects/gwm_asset/example_prompt.txt)。
适合补充：需要保留的可读标记、磨损、状态、透明/反光材质的处理偏好。
细小文字、喷漆、贴花必须做成物体表面纹理/着色，不能以近共面细线网格叠加，
否则薄笔画在 3DGS 中容易变成偏黑、变粗的不透明高斯。
不要用附加 Prompt 更改单位、Box 或跳过验收；这些由代码控制。

```bash
export OPENAI_API_KEY='你的模型服务密钥'
export OPENAI_BASE_URL='https://api.openai.com/v1'
export VIGA_MODEL='你的视觉模型名称'
```

程序不自动读取 Codex 登录文件，也不硬编码代理站点。若确需从自己维护的 JSON 读取密钥，
可显式提供 `--credential-file /path/to/credentials.json`，其中字段为 `OPENAI_API_KEY`。
密钥和凭据文件不会复制到运行产物或请求日志；图像和 Prompt 会发送给你选定的服务。

## 单实例生成

```bash
python -m projects.gwm_asset run \
  --input /path/to/instance \
  --results-root /path/to/results \
  --blender /Applications/Blender.app/Contents/MacOS/Blender \
  --splat-patch /path/to/gs_patch-0.2.2 \
  --spirula-path '/path/to/Blender/extensions/user_default' \
  --prompt-file projects/gwm_asset/example_prompt.txt \
  --max-ply-bytes 60000000
```

`--input` 可以指向实例或 `input_views`。默认最多 4 轮，每一轮是真实模型生成代码、
Blender 执行、测量与视觉反馈。生成器从 `target_xyz` 参数直接建模；执行器只允许自动平移到
底面中心，不进行完成后逐轴拉伸。生成代码的静态检查用于防止误加 I/O，不是安全沙箱；
应仅在受控的建模执行环境运行。

输入筛选先检查可读性、尺寸对应、有效像素和前景清晰度/曝光，再由视觉模型逐图判断遮挡、
完整度和外观信息。遮挡率不是由可见 Mask 精确测量出的真值。单实例可以只选择部分视图，
不足以建模则 `skipped` 并保留原因，不生成伪资产。

默认数值门槛（均可通过 CLI 配置，建议先校准再批量使用）：

| 门槛 | 默认值 |
|---|---|
| 整体各轴尺寸误差 | 不超过 max(3%, 5 mm) |
| 输入对齐视图的平均 Mask IoU | 仅记录与反馈，不设导出门槛 |
| PLY 轮廓/颜色评审 | 不执行 |

| PLY 文件大小 | ≤ 60,000,000 字节，十进制 60 MB |
| 烘焙 | Cycles 64 samples，BAKED，SH 3 格式（高阶系数为零，固定外观写入 DC） |
| 初始采样间距 | 0.006 m，最多 3 次预算尝试 |

视觉 Verifier 的整体、轮廓和外观判断仅用于迭代反馈，不阻止导出。整体视觉判断通过可提前结束；达到轮数上限时导出最后一个执行成功、尺寸和锚点合规的网格，即使视觉仍未通过。所有轮次均无尺寸/锚点合规网格时仍报错。
验收目标是可人工核验的近似重建；遮挡边界、不可读标记、未观测背面和轻微磨损差异记为限制，
均记录为反馈与限制，导出结果仍需人工核验。
源图和模型的颜色差异会记录，但不会以 RGB MAE 单独判定建模正确与否。
烘焙直接在转换中完成，不重复叠加一次照明。材质、程序纹理、打包图像进入 Cycles 烘焙。
BAKED 固定外观不保留随视角变化的真实镜面高光，也不是可重打光材质。

若超出文件大小预算，增大采样间距重新转换，保留每次实际产物和参数。
当前不实现按部件自适应密度、优化训练或精确光照反演。

适配层包含针对 Splat Patch 0.2.2 的材质槽复制修正：保留 evaluated 网格的逐面材质索引，
防止临时网格清空/重建材质槽时全部回到材质 0。外部插件和源 Blend 均不改写。

## 输出和人工核验

默认在文件导出与网格迭代视频保存后清理中间结果，运行目录只剩 `final/`，`row.mp4` 位于其中。
失败或尚未完成的运行保留中间数据供恢复；调试需要保留成功运行的中间数据时添加 `--keep-intermediates`。
下面的目录树为历史完整模式示例；当前模式不生成 ply_review/、mesh_ply_comparison.jpg、ply_turntable.mp4 或 PENDING_HUMAN_REVIEW.txt，改为 EXPORTED_UNREVIEWED.txt：

```text
results/viga/<来源实例>/<上海日期-运行号>/
  run.json
  metadata_raw.json
  output/
    reference/                   # 实际输入副本和哈希
    input_quality.json
    rounds/1/                    # build_asset.py / generator.json / measurements / verifier / renders
    rounds/2/
    conversion/                  # 每次预算尝试的真实 PLY、参数、报告
    ply_review/                  # 从 PLY 回读后实际渲染
    source_history/              # 每次执行/恢复时的工具代码快照
    video_readback/              # 实际编码视频的首/中/尾回读帧
    logs/
  final/
    <category>__i_<稳定哈希>__v001.blend
    <category>__i_<稳定哈希>__v001.ply
    metadata_raw.json
    metadata.json
    reference_comparison.jpg
    mesh_ply_comparison.jpg
    row.mp4
    ply_turntable.mp4
    PENDING_HUMAN_REVIEW.txt
```

完成后实际保留的 `final/` 还包含 `timing.json`、`timing.md` 和 `modeling_history.zip`。
追溯包仅保存每轮代码、简要决策、Prompt/配置和工具代码快照，不保存大量帧图、临时 Blend 或失败 PLY。
每次迭代的真实画面已经进入 `row.mp4`；清理前校验成品哈希，清理后仍可人工批准或拒绝。
完成且已清理的运行不能恢复；需要修改资产时新建运行。
已有的成功运行也可清理：

```bash
python -m projects.gwm_asset compact --run /path/to/results/viga/instance/run
```

导出成功后生成 `final/`，状态为 `exported_unreviewed`。没有执行 PLY 外观审核，不声称完成该审核。
`row.mp4` 左侧为最终源网格360°转台，右侧为每轮实际网格渲染；没有渲染的失败轮次标明原因。

人工重点检查：

1. 类别、轮廓、部件和形态是否与 Mask 内实物一致。
2. Box 与实物大小是否可信，尺寸/坐标映射和落地点是否合理。
3. 颜色、亮度、纹理、标记是否足够接近，背面推断是否可接受。
4. PLY 是否有洞、漂浮、高斯边缘、文字丢失；两段视频是否正确。
5. 若未提供目标场景，只能批准独立资产用途，不能声称已经通过场景融合验收。

以下 review 命令仅用于历史完整自动验收候选。新 exported_unreviewed 导出不会由该命令直接批准；后续需另行检查 PLY。

```bash
python -m projects.gwm_asset review \
  --run /path/to/results/viga/instance/run \
  --decision approved --reviewer '你的名字' --note '已检查图像、视频、尺寸和 PLY'
```

不通过时改为 `--decision rejected` 并写明原因；修改 Prompt 或配置后另建运行。
批准前会核对文件哈希，防止审批与实际产物不一致。批准后的运行不能恢复覆盖。

`metadata_raw.json` 保留完整原始记录，作为恢复运行、审核、排查和评估的权威数据。
旧版完整 `metadata.json` 可兼容读取，迁移后使用新名称；下表描述的是 raw 字段，均予以保留：

| 字段 | 含义 |
|---|---|
| `asset_id` | `category__instance_id__variant_id`，运行目录区分生产尝试 |
| `instance_id` | 数据集名称＋来源 instance_key 的稳定哈希，不依赖本机绝对路径 |
| `variant_id` / `run_id` | 外观/形态变体版本与生产运行编号 |
| `category` / `display_name` | 根据 RGB/Mask 识别的类别与展示名，不照抄来源标签 |
| `source` | 来源数据集、序列、Track、原标签、逐视图副本、文件哈希、选用视图 |
| `dimensions` | 米制原始 LWH、目标 XYZ、评估后网格实际 XYZ 和各轴相对误差 |
| `coordinates` | Up/Front、底面锚点、Box/资产变换及相机约定 |
| `appearance` | 观测颜色、亮度、表面观感、形态状态、置信度及固定烘焙模式 |
| `quality` | 输入筛选、每轮测量/视觉意见、PLY 回读指标、场景/视频/人工审核 |
| `export` | 烘焙参数、SH 阶数、点数、字节数、采样间距、预算尝试及版本 |
| `files` | 交付相对文件名、实际字节数和 SHA256；包含精简 metadata.json 的哈希，不自哈希 metadata_raw.json |
| `status` / `errors` | `validating`、`skipped`、`failed`、`human_review_pending`、`approved`、`rejected` |
| `storage` | 是否保留中间结果、代码追溯包、视频位置、能否恢复 |
| `timing` | 各阶段累计耗时、活动/墙钟时间、完整 timing.json 位置 |

颜色为照片观测属性，受曝光/照明影响，不声称是精确反照率；无法判断的属性填 `unknown`。
`quality.input.per_view` 记录每张合格输入的清晰度、完整度、遮挡和外观信息判断，
硬拒绝视图的原因保留在 `source.views[].hard_reject_reasons`。

当前代码使用的旧版 `metadata.json` 检索字段如下；新交付字段以开头链接的输出规范为准，尚未迁移：

| 字段 | 检索语义 |
|---|---|
| `asset_id` / `track_id` | 与 raw 相同的资产 ID、来源 Track ID；Track ID 以字符串表示，未知为 null |
| `category` / `display_name` | 规范类别和简短可辨识名称 |
| `appearance.colors` | 简短颜色名列表，例如 yellow、red、off_white |
| `appearance.shape` | 可见形态，例如 cylindrical、raised arch |
| `appearance.material` | 可靠识别的材质；不确定时省略 |
| `appearance.brightness` | 参考视图的观测亮暗 dim / medium / bright，不代表固有反照率 |
| `appearance.features` | 最多 5 个显著特征，如格纹所在区域、展开状态、磨损；不重复罗列颜色或形状 |
| `category_confidence` | 原始类别判断的置信度 |
| `dimensions` | 实测模型 L/W/H、单位及轴约定；长度=局部 Y、宽度=局部 X、高度=局部 Z，+Z 朝上 |
| `ply.file_name` / `ply.path` | PLY 文件名及相对于这两个 JSON 所在目录的路径 |
| `status` | 区分 human_review_pending / approved / rejected，便于检索时筛选可用资产 |

不把输入 Box 尺寸、相机、逐轮反馈、API 用量、绝对路径或工具配置复制进检索版。
尺寸来自 evaluated 网格的 `mesh_xyz`，以微米精度四舍五入；原始精度仍保留在 raw。
未知/不可靠的外观属性直接省略，不填推测值，也不添加缺少辨识度的长描述。
生成时在原输入审核的同一次 VLM 请求中产生 `retrieval_appearance`，不增加第二次调用。
旧资产没有该字段时仅对已有原始描述做保守提取，不调用模型、不补充未观察的属性。

成功后自动输出两份 JSON，包括 `--keep-intermediates` 模式；人工批准/拒绝会同步两者的状态。
失败或跳过建模仅保存 raw 诊断记录，不创建没有有效模型/PLY 的检索项。
审核、恢复、清理和批次汇总内部读取 raw；benchmark、来源证明等外部调用也应将 Metadata 路径改为 `metadata_raw.json`。
不得用精简检索版代替需要相机/哈希/导出证明的原始记录。

已有完整成品可无 API 调用地拆分：

```bash
python -m projects.gwm_asset metadata --run /path/to/results/viga/instance/run
```

迁移先验证实测尺寸、PLY 相对路径和已有哈希，再保存原始记录并写检索版；可重复执行。
原有未知自定义字段也保留在 raw。旧成品的 Blend、PLY、图片和视频不会修改。
实际示例与验证说明见 [Metadata 示例](docs/gwm_metadata_example.md)。

## 场景插入检查

当前导出模式不执行场景插入；设置 --scene 或 --placement 会明确报错。历史运行的已有场景检查记录仍保留。

## 批量与恢复

将单实例命令的 `--input` 换成 `--batch-root /path/to/dataset/train` 即可按序遍历
`input_views/camera.json`。每个实例独立目录，skip/失败不会影响后续实例；最后写批次汇总。
当前有意串行执行，避免多个 Blender/烘焙任务争用内存。

建模默认最多 4 轮，`--max-rounds N` 可配置；通过验收即提前停止，未通过且到达上限则失败。
未额外设置硬编码轮次上限。转换阶段的 `--budget-attempts` 默认为 3：
每个转换候选最多 3 次字节预算尝试，渲染质量失败也受候选次数约束。
单次 Blender 子进程默认超时 1800 秒；单次 API 请求超时 300 秒。这些不是整个实例的总时限。

后续运行对输入校验、模型生成/验证、Blender 执行、烘焙转换、PLY 审核和视频生成记录真实阶段计时，
恢复运行的尝试累计记录。`timing.json` 含 UTC 起止时间、状态和阶段秒数，`timing.md` 是阅读版。
阶段活动耗时不包含人工等待和阶段之间未计时的本地整理；批量吞吐还受失败重试影响。

恢复尚未完成的运行：在相同的单实例命令后添加 `--resume /path/to/run`。
已记录的输入审核、生成代码、已完成的轮次渲染和导出会复用；参数或输入内容变化会拒绝恢复。
唯一允许的参数变化是增加 `--max-rounds`，原配置另存历史记录，已有轮次不删除、不重新编号。
当前恢复仅继续未完成的输入/建模/导出步骤，不根据历史 PLY 评审失败自动加密或返回建模；新 exported_unreviewed 完成包需要修改时新建运行。
模型请求在服务端成功、但本地未写下结果的极端中断无法保证只计费一次。

离线回归测试：

```bash
python -m unittest projects.gwm_asset.test_pipeline projects.gwm_asset.test_delivery projects.gwm_asset.test_metadata -v
```

真实 Blender 回归（临时几何夹具，不生成生产实例）：

```bash
blender -b --factory-startup --python-exit-code 1 -P projects/gwm_asset/blender_checks.py
blender -b --factory-startup --python-exit-code 1 \
  -P projects/gwm_asset/blender_conversion_checks.py -- /path/to/gs_patch-0.2.2
```

这些测试不调用付费 API、不生成实例资产。真实单实例全链路测试的结果必须另外人工核验。


## 保留的 Metadata 与交付兼容扩展

生成、验收、重试和迭代流程使用提交 `134588c` 的行为；不新增独立的 PLY 对参考图验收或其自动建模反馈循环。

- 已提供 `dimensions.export_mesh_xyz` 的 Y-up 资产，检索尺寸解释为宽=X、高=Y、长=Z；未提供时沿用内部 Z-up 的旧映射。本扩展不自动旋转 PLY。
- `metadata_raw.json` 保留已有参考验收和修正记录；清理追溯包保留已有 PLY 评审 JSON 和参考指标，不额外执行新评审。
- 成功清理保留并递归登记 `previews/` 等子目录文件及 SHA256。本扩展不自动生成标准预览图。
