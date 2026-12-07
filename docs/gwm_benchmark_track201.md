# 建模后独立评测：track201

日期：2026-12-07。分支：`benchmark`（更正原拼写 `benchmarn`），基于 `GWM_asset` 的 `aae2833`。

> 历史记录：下面的 native-final 是 v1.0 原图标定链路验证，所用资产实际由小图生成，
> 因此它不是“建模输入一致”的正式评测。v1.1 已禁止这种数据版本混用。
> 当前该资产的正式匹配评测使用 `cropped-conditions.toml`，结果见同级 `cropped-matched/`。
> 旧报告保留作追溯，不与新协议合并统计。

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

## v1.1：与建模输入匹配的小图版

实际执行配置：`results/benchmark/track201-20261207/cropped-conditions.toml`。
省略 camera，自动读取生成 metadata 中 `source.input_views/camera.json`；profile=cropped。
结果目录：`results/benchmark/track201-20261207/cropped-matched/`。

- 四张条件 RGB 和 Mask 均为原始 512×512 小图，camera/RGB/Mask 哈希与生成记录一致。
- 使用简化虚拟相机的原始方向、距离及 FOV，不加载生产流程拟合后的焦距／主点。
- 报告 `virtual_approximate`，不将简化相机声称为精确原生标定；没有独立测试集。
- condition.png 解码像素逐一与源小图相同，实际条件图在 HTML 中直接展示。
- 四视角均值：前景 PSNR 14.8254 dB、crop SSIM 0.6508、crop LPIPS 0.6650、Mask IoU 0.6243。
- 不能将与历史报告的得分差异归因于模型变化：模型未变，图像表示／分辨率／投影协议不同。
- 当前 27 项 Python 回归通过；真实验证了用该小图生成资产切换到原图相机时会拒绝。

原图版仍可用于**从原图生成且具有对应 source 记录的资产**。当前没有这样的已生成实例，
因此不伪造第二个真实生成样例；原生相机投影及来源匹配由既有真实投影回归和原图 profile 回归覆盖。

## v1.2：六项核心指标与 ED-R 接口验证

使用同一 `cropped-conditions.toml`、同一交付 PLY 及四张条件图重新渲染。
结果：`results/benchmark/track201-20261207/core-six-v1.2-partial/report.html`。

| PSNR ↑ | SSIM ↑ | LPIPS ↓ | ED-R ↓ | mask IoU ↑ | boundary IoU ↑ |
|---:|---:|---:|---:|---:|---:|
| 14.8254 | 0.6508 | 0.6650 | 未测量 | 0.6243 | 0.0038 |

这是 reference 均值；相机仍为 virtual_approximate，没有独立测试视图或合格阈值。
轮廓带宽固定为原始 512×512 下的 2 像素，边缘错位对 boundary IoU 很敏感。
ED-R 官方 DINOv3 ViT-H+ 权重下载返回 Hugging Face 401／GatedRepoError，
故实际运行显式使用 `--skip-ed-r`，记录 `metric_completeness=partial`。
不能将其称为完整六指标实测，也不能将 ED-R 缺测当作 0。
获得模型访问权限并登录后，运行 README 的 prepare-ed-r，再以新输出目录运行完整评测。

20 项 benchmark 回归通过，包括空预测不记零距离、独立裁剪的平移行为、忽略域、
薄前景腐蚀缺测、CLS/register token 排除、Transformers DINOv3 接口及批量指标列。
其中小型随机 DINOv3 仅用于离线接口测试，没有用于以上资产评分。
