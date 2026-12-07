# VIGA 建模后的独立资产评测

入口：`python -m projects.gwm_benchmark`。在 **VIGA-3D-Agent 仓库根目录**执行。
评测读取生产完成的 **BAKED Gaussian PLY**，使用条件照片对应的固定相机渲染，再对参考 RGB／Mask
计算指标。不调用生成模型，不修改 VIGA 生成流程、资产、相机、材质、曝光或原有人工审核状态。
这不是 Artisan 的原始排行榜协议，也不依赖 GT Mesh。

批量评估的统一口径见 [实例资产评测协议](../../docs/asset_evaluation_protocol.md)，
包含相机约定、指标默认值、来源与测试集要求、异常处理及判定规则。

## 两套匹配协议（v1.2）

| 建模输入 | 评测 profile | 评测照片／Mask | 相机 |
|---|---|---|---|
| 实例小图（例如 512×512） | `cropped` | 建模时同一套小图和小图 Mask | 小图 camera.json 的虚拟方向、距离和 FOV，固定原值 |
| 原生照片（例如 1920×1080） | `native` | 建模时同一套原图和原图 Mask | 原图内外参、畸变及 Box 位姿，固定去畸变 |

分别复制 `example_cropped.toml`、`example_native.toml`。`profile="auto"`（缺省）从资产记录的相机格式选择。
**推荐省略配置中的 `camera`**：自动使用 `metadata.source.input_views/camera.json`，避免手动换错数据集。
显式指定 `camera` 仅用于输入数据搬家后的相同内容副本；不能把另一版本相机用于该资产。

运行前校验：

1. `metadata.source.camera_sha256` 必须匹配实际相机文件。
2. 每张 RGB、Mask 的 SHA256 和尺寸必须与生成记录逐一匹配。
3. `profile` 必须匹配相机表示；源相机是小图时，不能换原图相机，反之亦然。
4. `source.selected_views` 中参与生成的视角不能被标为 `test`。

报告保存 `input_profile`、完整来源及验证结果，并展示**实际读取的条件图**、GT 合成图和同视角渲染。
两套协议的得分独立解释，不能跨分辨率或跨表示直接排名。
当前 GWM **生成器**只支持裁剪虚拟相机输入；`native` 是独立评测器支持的协议，
仅用于已经有原图建模记录的资产。本次没有新增原图生成器支持，也没有把小图生成资产冒充为原图生成资产。

## 安装

Host Python 3.11+，与 Blender 的内置 Python 分开：

```bash
python3 -m venv .venv-benchmark
.venv-benchmark/bin/python -m pip install -r requirements/requirement_gwm_benchmark.txt
.venv-benchmark/bin/python -m projects.gwm_benchmark prepare-lpips --cache .benchmark-cache
```

上述最后一步显式下载预训练 AlexNet（约 233 MiB）。LPIPS 使用 alex、v0.1、ImageNet 预训练主干、CPU。
评测过程不联网、不使用随机特征代替预训练 LPIPS。缓存、虚拟环境均不提交 Git。
ED-R 需另行准备官方 DINOv3 ViT-H+ 权重（较大的模型，CPU 推理比 LPIPS 慢）：

```bash
# 先在模型页申请访问并接受许可，再在自己的终端登录 Hugging Face。
.venv-benchmark/bin/hf auth login
.venv-benchmark/bin/python -m projects.gwm_benchmark prepare-ed-r \
  --model-dir .benchmark-cache/ed-r-dinov3
```

模型页：https://huggingface.co/facebook/dinov3-vith16plus-pretrain-lvd1689m 。
`prepare-ed-r` 保存权重清单及 SHA256；可用 `--revision <HF commit>` 固定下载版本。
配置 `ed_r_model` 指向下载目录；省略则使用仓库 `.benchmark-cache/ed-r-dinov3`。
评测离线校验并加载这些权重，不使用 DINOv2、CLIP 或随机初始化替代 ED-R。
仅有本地权重文件时，也应通过 `prepare-ed-r` 完成官方缓存／校验清单准备。

另需 Blender 5.3 和 Spirula Render；`spirula_path` 指向包含 `spirula_render` 的父目录。
Spirula 需要可用的 GPU／Vulkan；沙箱禁止 GPU 时需要在有 GPU 权限的执行环境运行。

## 每个资产一个配置

按建模数据版本复制 `example_cropped.toml` 或 `example_native.toml` 到自己的配置位置，填写真实路径。
所有相对路径相对于配置文件。

必需输入：

- `camera`：与建模一致的照片目录的 `camera.json`，以及其中引用的 RGB 和二值实例 Mask（0/255）；可省略自动沿用生成来源。
- `baked_ply`：最终烘焙 Gaussian PLY，不能是普通网格 PLY 或未烘焙源 Mesh。
- `metadata`：生产流程最终 metadata，包含 `source.input_views`、`source.camera_sha256`、
  `source.views`（逐图 index、size、rgb_sha256、mask_sha256），以及 `export.lighting=BAKED`、PLY SHA256。
  native 还需要 `coordinates.asset_to_box_matrix` 或显式的 `asset_to_box`。
- `camera_axes="opencv"`：native 协议明确确认原生相机为 +X 右、+Y 下、+Z 前。
- `splits`：每一视角的 `reference` 或 `test`。缺省全部为 reference；不能将生成阶段用过的照片标为 test。

旧资产没有烘焙记录时，可用 `bake_report`（必须含 `lighting=BAKED`）和
`baked_ply_sha256` 补充烘焙溯源；仍须提供真实生成输入的 metadata.source，不能事后把另一套图记成生成输入。
native 显式填写 `asset_to_box`。不根据形状猜轴向或缩放来提高分数。
自定义模型坐标必须提供正确的刚体映射；不支持在评测时缩放资产。

原生相机格式支持：

```text
frame_filenames, mask_filenames, image_sizes: 每视角文件与 [宽,高]
camera_models: KANNALA_BRANDT 或 PINHOLE
camera_intrinsics: [fx,fy,cx,cy,k1,k2,k3,k4,0]（KB）
                   [fx,fy,cx,cy,k1,k2,p1,p2,k3]（PINHOLE）
camera_to_world, obj_to_world: 逐视角 4x4 刚体矩阵
transform_convention: 声明矩阵将 local coordinates to world
```

相机到资产坐标的变换严格为：

```text
T_asset_camera = inverse(T_world_box × T_box_asset) × T_world_camera
```

源 Box 原点、轴向及跟踪位姿由数据提供方负责确认。相机校准和 Box 跟踪误差仍会进入分数；
“native_fixed”表示固定使用所给标定，不代表本工具独立证明了标定准确。

## 去畸变与固定相机

1. KB 使用 theta 多项式，PINHOLE 使用 Brown–Conrady 畸变。
2. 从原图边界的标定射线确定完整视野的透视画布；新 K **不读取物体掩码，不做任何轮廓拟合**。
   不能直接沿用鱼眼 K 去畸变，否则边缘实例可能落出画布。不能用一个前向透视画布表示的 FOV 明确拒绝。
3. RGB 双线性采样，Mask／ignore mask 最近邻采样。去畸变后无效区域不计分。
4. 默认保留原始宽高。可设置 `max_side` 下采样，逐视角记录实际 K 与输出尺寸；不同分辨率得分不可混比。
5. Blender 相机考虑 fx≠fy、非居中主点、横／竖画幅和像素中心。
   Spirula 0.13.1 原生主点转换与 Blender 有差异，因此运行时提供固定 K 适配；不修改外部插件。
6. 直接回读 PLY，关闭重打光、景深、额外世界灯光和合成器；Standard、曝光 0、gamma 1。
   **烘焙不等于反演了真实照片照明**，这里测的是交付资产已经烘焙的最终外观，不用 GT 颜色重新拟合它。

裁剪版虚拟相机使用 `profile="cropped"`，直接读取与裁剪 RGB 匹配的生成来源 camera.json。
只采用原始 FOV／方向／距离，不读取生产流程的 `camera_registration.json`；报告标为 `virtual_approximate`。
明确带 `reference_only`／`not_valid_for_native_images` 的裁剪参数禁止与原生 RGB 混用。

例如 track201 的 `harvester_data_training_split_v001/.../input_views/camera.json` 对应小图：
`normalized_cam_positions` 为归一化方向，`cam_dists` 为到 Box 中心距离（米），`cam_fovs` 为水平 FOV（度）。
生成和评测适配器采用 `(x,y,z)→(y,-x,-z)`、看向 `(0,0,H/2)`、固定上方向，得到资产局部坐标中的相机。
这是简化的虚拟观测参数，不是原生完整 K/R/t、畸变或任意滚转矩阵，不能额外证明像素标定精确。

## 执行

```bash
# 只校验文件、烘焙来源、哈希和相机变换；不渲染
.venv-benchmark/bin/python -m projects.gwm_benchmark inspect --config /path/to/case.toml

# 独立输出目录必须尚不存在，且不能位于资产 final/ 内
.venv-benchmark/bin/python -m projects.gwm_benchmark evaluate \
  --config /path/to/case.toml --output /path/to/results/benchmark/instance/eval-001

# 多实例串行评测；某实例失败后保留错误并继续下一实例
.venv-benchmark/bin/python -m projects.gwm_benchmark batch \
  --configs /path/to/a.toml /path/to/b.toml --output /path/to/results/benchmark/batch-001
```

`--skip-ed-r` 明确跳过 ED-R；缺权重但未加该参数时直接失败。
`--skip-lpips` 只用于显式的部分评测；报告记录 `explicitly_skipped`，任何 LPIPS 门槛均不会通过。
LPIPS 裁剪尺寸必须至少 64×64；小于此尺寸明确失败，需保留原分辨率／采集更清晰的照片，不能静默放大。

## 指标口径

所有 RGB 指标使用 sRGB 0..1。`M` 为 GT 掩码，`A` 为渲染 Alpha，`V` 为去畸变有效域减去 ignore mask。
预测图用自己的 Alpha 合成到固定灰背景；GT 用参考掩码合成到同一背景。

| 指标 | 定义 |
|---|---|
| `fg_psnr_db`、`fg_mae` | 只在 M∩V 内计算预测与 GT 的误差，**包含漏掉的部件**，不取预测／GT 交集 |
| `crop_ssim` | GT 包围框加固定比例留边；两图相同裁剪，11×11 sigma=1.5 高斯窗口、总体协方差、valid window 平均 |
| `crop_lpips` | 同一裁剪图上的标准 alex-v0.1 LPIPS；不是严格 masked LPIPS |
| `ed_r` | DINOv3 ViT-H+ 最后一层前景 patch token 均值向量的余弦距离；分别按前景方框留边 5% 裁剪到 256×256，GT 先用 11×11 椭圆腐蚀；排除 CLS/register tokens |
| `mask_iou` | 在 V 内比较 A≥阈值 与 M 的交并比 |
| `foreground_precision/recall` | 交集／预测面积、交集／GT 面积；空预测 precision 为 0 |
| `boundary_iou` | 两张 Mask 各自内部轮廓带（原 Mask 减腐蚀 Mask）的交并比，带宽由配置固定 |
| `outside_alpha_per_gt_area` | GT 膨胀容差带外的 Alpha 总量／有效 GT 面积；可大于 1 |

六项核心指标按图中三组展示：PSNR／SSIM／LPIPS（渲染质量），ED-R（语义特征），
mask IoU／boundary IoU（投影轮廓）。保留 MAE、precision／recall、Alpha 残留作为辅助指标。

ED-R 算法依据 [NVIDIA Asset Harvester 官方实现](https://github.com/NVIDIA/asset-harvester/blob/main/benchmark/embedding_metrics.py)。
本协议是 `asset-harvester-style-ed-r-v1`：固定灰背景、有效域／ignore 处理和缺失值策略沿用本工具，
不宣称与其原始榜单完全可比。尤其空预测、GT 腐蚀后为空、patch 前景为空时输出 null 和原因，
**不会沿用上游空前景返回 0 的行为**。ED-R 独立裁剪消除了部分位置／尺度差异，
只能辅助判断实例视觉特征，不能替代同相机的 IoU 或证明几何正确。
每次保存 `ed_r_gt/prediction.png` 和对应 Mask，便于核查真实特征输入。

裁剪之外的漂浮物由全画幅轮廓／残留指标检查，不在 LPIPS 内隐藏后宣称没有漂浮物。
忽略区域在两张感知指标输入中均填同一背景，仍有窗口／感受野边界效应，协议保持固定。
完全相同图像的 PSNR 为正无穷，JSON 使用 null 加 `fg_psnr_identical=true`，不是缺失测量。

可见掩码不提供隐藏部分的 GT。若有邻近物体遮挡，请显式提供源图尺寸的 `ignore_masks`，
白色代表遮挡／未知区域；否则轮廓和残留指标按“物体外部为已知背景”假设解释。
截断图只能评价可见内容，不能据此证明资产完整。不要把低轮廓分数直接等同为模型几何错误。

## 输出与门槛

```text
eval-001/
  report.html, report.json, per_view.csv
  input_hashes.json, render_job.json, render_report.json, render.log
  source/                         # 本次评测代码快照、配置
  views/000/
    condition.png                 # 本视角实际读取的原始条件 RGB，展示用
    gt.png, mask.png, valid.png    # 校正后的实际评测输入
    prediction.png                # 实际烘焙 PLY 的同视角 RGBA
    gt_composite.png, prediction_composite.png
    crop_gt.png, crop_prediction.png, silhouette_overlay.png
```

HTML 六列表格和逐视图 CSV 展示核心指标；batch.csv 记录 reference／test 的六项均值、最差值、最差视角及测量／缺测数量。
reference／test 各自汇总均值、最差值、最差视角；没有测试图明确为 `not_available`。
缺测的指标不参与均值，但保留缺测数；`metric_completeness=partial` 时不能称为完整六项评测。
默认只测量，`acceptance=not_configured`，不替用户发明合格阈值。
可在 `[thresholds]` 配置 `mask_iou_min`、`fg_psnr_db_min`、`crop_lpips_max`、`ed_r_max` 等门槛；
所有视角分别检查，违规视角和数量保留在 violations 中。不同物体类别、遮挡情况先用人工样本校准。
GPU／渲染失败会保留 `failure.json` 和日志，不会把插件失败后写出的空白图当作有效结果。
输入文件在运行前后逐一 SHA256 检查；源模型、照片、相机和生产验收状态保持只读。
评测不生成新模型，不替代原生产运行要求的 `final/row.mp4`，也不覆盖该视频。

## 验证

```bash
.venv-benchmark/bin/python -m unittest projects.gwm_benchmark.test_benchmark -v
blender -b --factory-startup --python-exit-code 1 -P projects/gwm_benchmark/blender_checks.py
blender -b --factory-startup --python-exit-code 1 -P projects/gwm_benchmark/gaussian_checks.py -- /parent/of/spirula_render
```

单元回归覆盖坐标变换、鱼眼射线、输入拒绝、漏部件、漂浮物、遮挡排除及无测试图语义；
另覆盖两种建模来源匹配、相机／RGB／Mask 版本误用、参与生成视角误标为测试图的拒绝；
Blender 回归独立检查 12 个非方形／非居中／旋转相机投影，Gaussian 回归验证实际光栅器半像素约定。

## 评测整个 VIGA 成品目录

```bash
.venv-benchmark/bin/python -m projects.gwm_benchmark.directory \
  --root /path/to/results/viga --output /path/to/results/benchmark/viga-reference-001 \
  --spirula-path /parent/of/spirula_render --include-legacy-diagnostics
```

每实例只取最新已有成品，不重复统计 `all_instance` 集合副本；未完成运行、缺相机／Mask、
失败实例均保留在 inventory 和 summary 中。输出 `index.html`、`summary.csv/json` 及逐实例报告。
来源完整的新资产只汇总 `source.selected_views`；未选条件图保存在 `all_conditions.html/json/csv`。
目录主表和实例主报告使用相同参考视图集合，不将被跳过的输入混入参考均值。

`--include-legacy-diagnostics` 是显式的历史诊断模式，不改变严格 evaluate 入口的来源要求。
旧资产必须能核对 run.json 相机数组与源 camera.json，以及每张留存 RGB／Mask 的相同字节。
缺生成时哈希、历史模型坐标映射未验证、烘焙依据缺失等均在报告声明；这类数值仅供诊断，
不与来源完整的资产合并为质量排名。不拟合相机、尺度、曝光，不自动生成 Mask 或补造标定。
无此参数时不对缺少严格来源记录的资产计分。输出必须位于源 VIGA 目录之外。
