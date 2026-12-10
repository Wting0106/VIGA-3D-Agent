# 无光照外观实验

测试分支：`test/unlit-appearance`。固定光照方案基线保存在本地 `main` 的 `1c5a0eb`，尚未推送。

```text
RGB / Mask / camera.json
    → Agent 调整几何、颜色和固定外观纹理
    → 单位强度 Emission 渲染，对照条件视图反馈
    → 相同颜色图 EMIT 烘焙（不烘焙场景灯光）
    → SH3 PLY（高阶为零）
    → Y-up 坐标与实际 PLY 标准预览
    → 双 Metadata、Blend、row.mp4，人工核验
```

## 实现与限制

- 新增 `--appearance-mode unlit`；默认 `baked` 保留原有固定光照方案。
- 无光照模式不添加主光／补光，环境强度为零；将 Principled 的 Base Color 图连接到强度 1 的 Emission，保留图像／程序颜色纹理。材质必须直接输出 Principled 或 Emission，不接受混合或视角相关着色。
- Generator 和 Verifier 明确针对颜色、纹理、几何提出修改，不依靠灯光、粗糙度、金属度或曝光。
- PLY 转换仍复用 Splat Patch 的采样和写出，但颜色烘焙改为 `EMIT`。沿用插件的一次线性到 sRGB 转换，不重复 gamma。原始 Blend 不被转换器改写。
- 记录 `appearance.mode=reference_unlit`、`export.lighting=UNLIT_EMISSION`、`export.bake_pass=EMIT`。SH3 格式的 45 个高阶颜色系数为零。
- 照片中的明暗与反射图案被视为固定颜色纹理，并非物理反照率。不同机位的镜面反射无法全部由同一份固定纹理复现；不可见区域仍为推断。
- 无光照转换按真实三角形表面积采样，使用确定性重心坐标和最大 `0.7 × spacing` 的切向 sigma；烘焙 UV 仅用于颜色查询。采用 15° UV 分组，避免曲面侧向投影造成超长高斯。两份实验均从相同最终 Blend 重导出，几何、材质和建模视频不变。修正历史保存在 raw 与代码追溯包。
- 没有新增实际 PLY 与参考图／Blend 的外观验收、评分或自动返工环节。PLY 标准预览仅用于交付可视化。

## 两个手机实例

沿用已准备的 `results/viga/phone-inputs-20261209/` 中锥桶和升降柱输入，原始素材来自 `input/手机拍摄数据/`。
Mask、相机和尺寸依据与旧实验相同；相机未经实测标定，尺寸来自已授权的历史近似值。每个最多 6 轮，PLY ≤ 30,000,000 字节，variant 为 `v002`，新建运行，不覆盖原结果。该段为已完成实验的历史配置；当前默认与后续测试上限已提升到 60,000,000 字节（60 MB），采样间距仍为 6 mm，不会因上限增加自动补点。
运行脚本及额外提示词在工作区 `projects/instance_scripts/viga/phone-unlit-test-20261210/`；脚本包含凭据文件位置，但不保存凭据内容。

## 使用入口

在仓库根目录，以现有服务配置运行：

```bash
python -m projects.gwm_asset run \
  --input /path/to/instance/input_views \
  --results-root /path/to/results \
  --splat-patch /path/to/gs_patch-0.2.2 \
  --appearance-mode unlit --sh-degree 3 \
  --max-rounds 6 --max-ply-bytes 60000000 \
  --keep-intermediates
```

使用已有 API 环境或显式服务参数；命令中省略了认证配置。初次导出保留内部 Z-up 和旧索引，
随后用专用交付步骤变换实际 PLY、生成标准预览并写新 Metadata schema：

```bash
python -m projects.gwm_asset.unlit_delivery \
  --run /path/to/results/viga/instance/run \
  --spirula-path '/path/to/Blender/extensions/user_default'
```

最终 PLY 为右手 Y-up、+Z 前向、米制、主体底部中心原点。地面由实测网格确定；
位置、法线和四元数同步旋转，保留 DC、透明度、尺度。Blend／row.mp4 保留内部 Z-up，以追溯真实建模结果。
预览加载实际规范化 PLY，关闭重打光，白底、512×512、水平 FOV 40°、方位角 45°、俯视角 12°。
新索引按资产库标准输出：source=gpt、sub_category 为空、asset_id 新实例留空、brightness 为 AI 基于输入图片判断的“亮／暗／未知”；bbox_size 为实际最终 PLY 的 XYZ 包围盒尺寸（Y-up 下为宽、高、长）。raw 保留原始信息及坐标变换。
交付步骤检查视频回读帧、生成可人工查看的临时视频缩略图，并按现有规则清理到仅 `final/`。

## 无付费调用的检查

```bash
python -m unittest projects.gwm_asset.test_pipeline projects.gwm_asset.test_metadata projects.gwm_asset.test_delivery projects.gwm_asset.test_sampling
blender -b --factory-startup --python-exit-code 1 \
  -P projects/gwm_asset/blender_unlit_checks.py -- /path/to/gs_patch-0.2.2
```

真实 Blender 检查覆盖：环境强度从 0 改为 1000 时的无光照渲染一致；打包纹理与多材质颜色保留；
中间色经 EMIT 烘焙后仅执行一次线性到 sRGB 变换；SH3 布局和高阶补零。

## 本次结果（2026-12-10）

| 实例 | 建模轮数 | 最终 PLY | 运行目录（相对工作区） |
|---|---:|---:|---|
| 手机锥桶 | 4 | 10.22 MB，41,202 高斯 | `results/viga/phone-traffic-cone/20261210-001/final/` |
| 手机升降柱 | 3 | 20.88 MB，84,180 高斯 | `results/viga/phone-lifting-bollard/20261210-001/final/` |

均包含 Blend、SH3/Y-up PLY、双 Metadata、实际 PLY 标准预览和已回读的 row.mp4，已清理中间结果。
完整逐轮代码与转换修正代码保留在 modeling_history.zip。检查通过不代表照片外观完全一致：
文字细节、金属固定反射及高斯采样的柔化仍需人工核验。此次未通过 PLY 外观比较驱动重新建模。
原 20261209 手机实验未覆盖；测试汇总位于 `results/viga/phone-unlit-test-20261210/test_report.json`。
