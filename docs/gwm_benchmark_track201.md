# 建模后独立评测：track201

日期：2026-12-07。分支：`benchmarn`，基于 `GWM_asset` 的 `aae2833`。

## 实际输入和执行

- 使用现有生产结果 `parking-lock-yr-m83-11939-20260924-074355-track-201/20261207-001`。
  来源名称与实际类别不同；生产 metadata 将它识别为 `traffic_barrel`。
- 读取已完成的 BAKED PLY：372,748 个高斯。未重新生成、缩放、调色或重烘焙模型。
- 使用 `harvester_data_training_split_v001_yuantu` 中同一实例的四张原始照片、Mask、
  KANNALA_BRANDT 内外参及逐帧物体 Box 位姿。
- 原始 1920×1080，使用完整视野的固定标定去畸变；相机不依赖 Mask 配准。
- 实际 Spirula 回读 PLY，关闭重打光，Standard、exposure=0。
- 四张图全部标记 reference，不将未选中建模的相邻帧自动当作独立测试集。
- 预训练 alex-v0.1 LPIPS 真正运行，未使用随机特征或模型评价代替。
- 运行前后输入 SHA256 检查通过，源资产及原生产验收状态未写入。

本机可审阅产物：

```text
/Users/wting/CODE/GWM/GPT_3d_asset/results/benchmark/track201-20261207/
  native-original-resolution.toml
  native-final/report.html
  native-final/report.json
  native-final/per_view.csv
  native-final/views/000/...003/
```

## 本次测量

| 视角索引 | 前景 PSNR dB | crop SSIM | crop LPIPS | Mask IoU |
|---|---:|---:|---:|---:|
| 0 | 13.7443 | 0.6498 | 0.5654 | 0.8503 |
| 1 | 13.7728 | 0.7259 | 0.4272 | 0.9136 |
| 2 | 16.0627 | 0.4754 | 0.4615 | 0.7011 |
| 3 | 15.7109 | 0.4521 | 0.4814 | 0.5500 |
| 均值 | 14.8227 | 0.5758 | 0.4839 | 0.7537 |

没有设置未经校准的合格线；报告为 measured / acceptance not_configured。
没有独立测试图，test=not_available。真实照片存在截断、遮挡和照明差异，且本次没有提供 ignore mask；
这些数值用于验证评测流程和定位问题，不能据此单独断言全部误差来自模型几何。

## 开发过程保留的失败

同目录保存 native-smoke、native-render-check、native-complete 等失败评测目录。
分别记录沙箱内 GPU 初始化失败、旧版同 K 去畸变裁掉边缘实例、低分辨率远处实例不足 LPIPS 输入尺寸。
失败目录有 failure.json／日志，没有作为有效结果计入最终测量。
native-full-fov-check 为显式跳过 LPIPS 的部分验证；最终结果以 native-final 为准。

## 验证证据

- 24 项 Python 回归通过：原生产流程 13 项，独立 benchmark 11 项（含批次失败后继续评测）。
- 真正 bpy 投影检查通过：12 个非方形／非中心主点／旋转相机测试点。
- 实际高斯光栅器验证通过：期望中心 `[83.4,88.4]`，测得约 `[83.40026,88.40011]` 像素。
- 修复在评测进程内实现：Blender 像素比例小于 1 时的钳制，以及 Spirula 0.13.1 的主点换算差异。
  外部插件源码保持不变。
- 环境：Blender 5.3.0，torch 2.15.0，torchvision 0.29.2，lpips 0.1.4；报告保留版本。

使用方法与指标口径见 `projects/gwm_benchmark/README.md`。
