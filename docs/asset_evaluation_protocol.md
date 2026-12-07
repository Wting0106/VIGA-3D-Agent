# 实例资产评测协议

实现版本：`gwm-benchmark-1.2`。适用阶段：VIGA 建模、光照烘焙及 Gaussian PLY 导出完成后，独立运行。
本协议评价交付资产在条件视角下的外观、投影轮廓和可见区域残留；不是完整 3D 几何／场景插入验收。

## 1. 评价对象和输入

| 输入 | 要求 |
|---|---|
| 交付资产 | 已烘焙的 Gaussian PLY；验证 BAKED 记录及文件 SHA256 |
| 建模来源记录 | metadata.source 中的输入目录、camera SHA256、逐图 RGB/Mask SHA256、尺寸及已选视角 |
| 条件图和 Mask | 与来源记录一致的图像及 0/255 可见实例掩码；不能混用小图／原图 |
| 相机 | 自动沿用 metadata.source.input_views/camera.json；搬家副本须内容不变 |
| 模型坐标约定 | 米制、轴向、原点；原图模式还需要正确的 asset_to_box 刚体变换 |
| 评测配置 | profile、splits、分辨率、背景、Alpha 阈值、裁剪留边、轮廓带宽、可选忽略掩码和验收阈值 |

一个资产版本绑定一个 PLY 校验和。模型／烘焙结果变化后，另开评测运行；不覆盖既有报告。
输入目录名不作为真实物体类别，分类以经过核验的资产 metadata 为准。

## 2. 两套相机协议

| 项目 | 小图版 `cropped` | 原图版 `native` |
|---|---|---|
| 建模和评价图像 | 同一套实例小图及对应 Mask，例如 512×512 | 同一套原生照片及对应 Mask |
| 相机来源 | normalized_cam_positions、cam_dists、cam_fovs | 内参、畸变、camera_to_world、obj_to_world |
| 是否重新估计 | 不估计、不配准；按约定构造完整渲染相机 | 不估计；从已给内外参及坐标映射计算 |
| 默认图像处理 | 保留小图分辨率 | 使用标定去畸变，保留原始宽高，输出有效域 |
| 报告标记 | virtual_approximate | native_fixed |

小图相机构造（资产 +Z 向上、底部中心为原点）：

```text
C = (0, 0, H/2)                         # Box 中心
u = normalize((p_y, -p_x, -p_z))        # 转换 source 方向到资产坐标
camera_position = C + cam_dist × u
camera_forward = normalize(C - camera_position)
上方向约束 = +Z；主点 = 图像中心；水平 FOV = cam_fov
```

这一步是参数转换，不是位姿估计。简化文件缺失的滚转、主点等由约定补全；相机误差仍会进入分数。
不得读取生产流程中按 Mask 拟合的 camera_registration.json，也不得针对不同候选模型独立调整相机。

原图相机构造：

```text
T_asset_camera = inverse(T_world_box × T_box_asset) × T_world_camera
```

原图相机轴显式确认为 OpenCV（右／下／前）；支持 KANNALA_BRANDT 和 PINHOLE。
去畸变的新 K 由相机标定及源图边界射线确定，不读取物体 Mask、不拟合生成资产。
源相机位姿、Box 跟踪及 asset_to_box 的准确性需要单独核验。缺失这些信息时当前 native 模式拒绝执行，
不会自动运行 SfM/PnP 或猜测相机方向。

两套协议不能混为一个榜单。当前 GWM 建模入口只接收小图虚拟相机；native 评测用于有对应原图建模来源的资产。

## 3. 固定执行顺序

1. 校验资产烘焙来源、相机／照片／Mask 哈希、尺寸与 profile。拒绝数据版本不一致。
2. 按相机文件构造各视角，不根据候选资产调方向、距离、焦距、主点、尺度或曝光。
3. 原图模式同步去畸变 RGB、Mask 和 ignore mask；小图模式固定使用其自身相机和像素空间。
4. 回读实际 PLY，使用 Spirula 渲染 RGBA，关闭重打光、景深和额外合成。Standard、exposure=0、gamma=1。
5. 按下节固定口径计算每个视角的指标，保存实际输入、渲染、叠图与数值。
6. 分别汇总 reference／test，运行配置的阈值门槛，生成每资产报告和批次运行清单。
7. 运行结束复核输入哈希，确认源资产、照片与生产状态没有被修改。

RGB 对比的对象是**已经烘焙的最终外观**。不会为评测重新调灯、重烘焙或匹配 GT 色彩。
烘焙不等于恢复实拍照明，RGB 差异仍混合材质、几何、照明与相机误差。

## 4. 指标和默认口径

记 GT RGB 为 I、可见实例掩码为 M，渲染为 RGB R 和 Alpha A；V 为有效像素域减去明确的 ignore mask。
背景 b=(0.5,0.5,0.5)，sRGB 范围为 0..1。

```text
预测合成图 P = A × R + (1-A) × b
参考合成图 G = M × I + (1-M) × b
预测二值掩码 Q = (A >= 0.5)
外观前景 F = M ∩ V
```

| 指标 | 固定计算区域／方法 | 解释 |
|---|---|---|
| fg_psnr_db ↑ | F 内 RGB MSE，PSNR=-10log10(MSE) | 像素还原；漏部件保留误差 |
| fg_mae ↓ | F 内 RGB 绝对误差均值 | 直接查看颜色偏差幅度 |
| crop_lpips ↓ | F 的包围框，每侧留边为长边 10%，两图同框；alex-v0.1 | 感知外观；不是严格 masked LPIPS |
| crop_ssim ↑ | 同一裁剪图；11×11、sigma=1.5、总体协方差、valid window 平均 | 局部图像结构；不是 3D 几何指标 |
| ed_r ↓ | 官方 DINOv3 ViT-H+ 前景 patch 均值的 1−cosine；GT 11×11 椭圆腐蚀，两图各自前景裁剪留边 5%，缩放为 256×256 | 语义特征相似；独立裁剪不评价位置或绝对尺度 |
| mask_iou ↑ | V 内 M 与 Q 的交集／并集 | 可见投影轮廓一致性 |
| foreground_precision ↑ | V 内交集／预测前景面积；空预测为 0 | 多余投影结构 |
| foreground_recall ↑ | V 内交集／GT 前景面积 | 缺失的可见结构 |
| boundary_iou ↑ | 各自 Mask 内部 2 像素边界带的交并比 | 轮廓边缘辅助检查 |
| outside_alpha_per_gt_area ↓ | V 内 GT 膨胀 2 像素后外部的 Alpha 总量／有效 GT 面积 | 可见域残留；可大于 1 |

核心验收列为 **PSNR、SSIM、LPIPS、ED-R、mask IoU、boundary IoU**；其余为辅助排错指标。
ED-R 采用 [Asset Harvester 官方方法](https://github.com/NVIDIA/asset-harvester/blob/main/benchmark/embedding_metrics.py)
的前景特征池化方式，不使用 CLS／register tokens。本地变体标记 `asset-harvester-style-ed-r-v1`：
固定本协议背景、valid/ignore 处理、空前景记为缺测，不能与上游榜单直接混合。
空预测不返回 0；GT 腐蚀后为空、特征网格无前景时也保留具体缺测原因。ED-R 只能辅助评价视觉语义，
不能证明实例身份完全一致、真实几何正确或隐藏面完整。必须同时读取固定相机下的轮廓指标。

PSNR 不在预测／GT 交集内算，避免漏掉的部件被排除。预测不能被 GT 掩码强行裁干净后再评价轮廓。
远处残留由全幅 IoU／Alpha 指标检查，不能仅凭物体裁剪内 LPIPS 判断不存在漂浮物。
默认不降采样；批次需要固定分辨率策略。修改 max_side、背景、阈值或裁剪参数后应使用不同配置组。

存在相邻物体遮挡时，使用源图尺寸的 ignore mask 排除未知／遮挡区域（白色=忽略），并记录文件哈希。
未提供时，外部轮廓评价按“实例外是已知背景”解释。截断和遮挡可导致错误的多余区域处罚，应人工标注复核。
感知指标中的无效区域填相同灰背景，仍可能有窗口／感受野边界效应。

## 5. 参考视角、测试视角及证据边界

- reference：用于生成或生成前筛选的视图，得分表示对已知条件的拟合能力。
- test：明确未用于生成、筛选、修正、选优的独立视图。不能仅因某图未被最终选中建模就称其独立。
- 当前实现要求视图集合预先纳入来源清单并保留哈希，selected_views 不得标为 test。
  代码能阻止已选视角误标，但不能自动证明测试图从未被其他阶段看过，仍须数据管理保证。
- 没有独立测试图时输出 test=not_available，不把 reference 得分作为新视角泛化结果。
- 没有对应视角 GT 时，不能计算该方向的真实还原分数；不能用生成器自己产生的图替代 GT。

## 6. 汇总与合格判定

| 层级 | 当前输出与判定 |
|---|---|
| 每个视角 | 全部指标、split、相机标记、裁剪框及有效域占比 |
| 每个资产 | reference／test 分开；各指标算术均值、最差值、最差视角、有效测量视角数 |
| 有配置阈值 | 每个视角分别执行所有门槛；任一违规则 thresholds failed，并列出 violations |
| 无配置阈值 | measured + acceptance not_configured，只报告测量，不宣称合格 |
| 批次 | batch.json／batch.csv 记录每资产运行状态、门槛结果或错误，以及六项 reference／test 均值、最差值、最差视角、测量／缺测数；单资产失败后继续 |

缺测指标的汇总为 partial 或 not_measured，并记录 missing_views；完整度 metric_completeness 单独输出。
当前 batch 不自动生成跨资产质量均值。汇总全库时先算每资产均值，再对同协议资产做等权均值，
避免视角多的资产占更大权重；同时单列总数、渲染失败数、缺测数和门槛通过数，不能只汇报成功样本。
不同 profile／分辨率配置／指标版本／遮挡标注策略分别统计，不合成一个平均分。

验收阈值须由同类资产的人工合格／不合格样本校准，固化为有版本的 TOML 配置。
当前门槛为逐视角硬约束，不采用“高外观分抵消缺部件”的加权总分，也不默认允许一定比例失败视角。
相机为 virtual_approximate 或存在遮挡／截断时，门槛通过仅表示该协议下指标达标，不代表纯几何正确。

技术异常不等同于模型质量不合格：校验错误、GPU 失败、LPIPS 缺权重等记为运行失败。
有效前景少于 16 像素、SSIM 裁剪小于 11×11、LPIPS 裁剪小于 64×64 均明确失败，不静默放大或跳过。
显式 --skip-lpips／--skip-ed-r 的部分评测记录缺测，不能通过相应指标门槛（crop_lpips_max／ed_r_max）。
ED-R 默认要求已通过 prepare-ed-r 准备的官方权重和 SHA256 清单；缺权重直接失败，不静默改用其他主干。
相同图像的 PSNR 正无穷使用 null + fg_psnr_identical=true 表示，不能当作缺测或 0 分。

## 7. 批量执行和交付记录

每资产一个配置，使用 [小图模板](../projects/gwm_benchmark/example_cropped.toml) 或
[原图模板](../projects/gwm_benchmark/example_native.toml)。批次配置文件名必须唯一。

```bash
# 在 VIGA-3D-Agent 仓库根目录；先 inspect 一个代表性实例核对条件图与相机。
.venv-benchmark/bin/python -m projects.gwm_benchmark inspect --config /path/to/case.toml
.venv-benchmark/bin/python -m projects.gwm_benchmark batch \
  --configs /path/to/case_a.toml /path/to/case_b.toml \
  --output /path/to/results/benchmark/batch-001
```

输出目录须不存在。每资产保存 HTML、JSON、CSV，实际条件图、处理后 GT／Mask／有效域、
同视角预测 RGBA、外观裁剪、轮廓叠图、相机任务、版本、代码快照及输入哈希。
校验阶段失败写入批次错误记录；已建立运行目录后的失败另有 failure.json／渲染日志。

## 8. 当前不覆盖的评价

本协议不能单独证明：未观测背面完整、GT 3D 表面准确、真实绝对尺度正确、物理可用性，
或插入目标 3DGS 场景后的接触、遮挡、光照合理性。
这些需要独立测试图、扫描真值、尺寸／放置真值、物理检查或场景插入评测，另行记录，不从本协议分数推断。

实现及环境安装参见 [评测工具说明](../projects/gwm_benchmark/README.md)。
