# 实拍纹理、相机配准与验收：独立实验

2026-12-11，对 `web-e3a84c39c9a9-instance-001`（东莞南方电网直流充电桩）做独立测试。代码和执行Agent提示词位于 [实例脚本](../projects/instance_scripts/viga/web-e3a84c39c9a9-instance-001/)。原图、掩码、Blend、PLY、视频和本机运行路径不上传仓库。

## 已实现与范围

- `prepare_photo_test.py --workspace <本机资产工作目录>`：读取既有原图、人工保留Mask和旧版交付；分配新的日期运行目录；将照片统一到562×1000处理坐标，使用人工标注正面四角 `[100,124] [442,130] [393,728] [133,724]` 做透视校正；用假设40°FOV拟合刚体相机。
- `build_photo_test.py`：Blender 5.3内构造独立部件、正面实拍UV纹理和枪体照片投影；先清空默认场景；所有表面单位强度Emission，侧背面保守纯色推断；渲染真实对照轮次和最终36帧转台。
- `normalize_photo_test.py RUN SPIRULA_EXTENSIONS_DIR`：将现有EMIT转换结果变换为右手Y-up/+Z前向，保持SH3固定颜色；生成实际PLY预览及视频任务。
- `package_photo_test.py RUN`：对比图、Metadata、脚本快照、实验状态。现有实例尺寸、图片坐标、补色区和部件仍是此充电桩专用，不是通用自动贴图工具。
- `check_candidate.py FINAL`：验证必要产物、SH3格式与固定颜色、尺寸预算、非空预览、视频回读及不误报验收的状态。它不替代视觉检查，输入仍需可信的实际PLY渲染记录。
- [PROMPT.txt](../projects/instance_scripts/viga/web-e3a84c39c9a9-instance-001/PROMPT.txt)：完整执行提示词，包含前置条件、颜色管理、遮挡、相机估计、导出和验收要求。不是现有CLI的新增自动功能。

尺寸按部件估计：柜体宽0.82m、深0.42m、高1.50m，底座和线缆单独构造。原版整体2m深度范围包含线缆，不能直接当作柜体深度。没有实测尺寸或真实相机标定，图像四角也由人工标注。

正面纹理校正为1024×2048并打包到Blend；插枪及线缆遮挡的局部漆面用邻域颜色补全，区域为本例专用，不能自动迁移到其他图片。枪体投影仍是单视角近似，并非完整可见性求解。没有自动恢复真实背面，也没有动态金属反射。

## 复现顺序

需要：本地原始资产数据、Python的NumPy/Pillow、Blender 5.3、Splat Patch、Spirula。中文拼图依赖macOS的STHeiti字体。脚本不调用外部API、不读取API凭据。

1. 在仓库根目录执行 `python projects/instance_scripts/viga/web-e3a84c39c9a9-instance-001/prepare_photo_test.py --workspace /path/to/GPT_3d_asset`，记下输出的绝对 `RUN`。
2. `blender -b --factory-startup --python-exit-code 1 -P projects/instance_scripts/viga/web-e3a84c39c9a9-instance-001/build_photo_test.py -- RUN`。生成实际轮次3（几何对照）和4（纹理候选），不会重新制造历史失败轮次1/2。
3. 用现有 `projects/gwm_asset/convert.py` 执行转换JSON，设置 `blend=RUN/final/photo_textured_unlit.blend`、`output=RUN/output/convert`、本机`splat_patch`路径、`appearance_mode=unlit`、`spacing_m=0.005`、`sh_degree=3`、`bake_samples=16`、`threads=4`、`max_ply_bytes=60000000`、`budget_attempts=3`。用 `blender ... -P projects/gwm_asset/convert.py -- JOB_JSON` 运行。
4. 建立 `RUN/video-timeline.json`，仅列出本次真实渲染过的轮次3和4；可先加入 `output/reference/old_ply.png`，注明是此前运行的已有基线。每项使用`label`及相对于RUN的`image`。不要填入未发生的历史失败。
5. `python projects/instance_scripts/viga/web-e3a84c39c9a9-instance-001/normalize_photo_test.py RUN /path/to/Blender/extensions/user_default`。
6. 用 `projects/gwm_asset/standard_preview.py -- RUN/output/preview_job.json` 渲染实际PLY，并用 `projects/gwm_asset/video.py -- RUN/output/video_job.json` 合成并回读视频，二者都由Blender执行。
7. 查看预览日志：GPU失败时Blender可能返回0但写出全透明PNG，不能判成功。确认实际非空RGBA后再以白底合成RGB；查看`output/video_readback/row_*.png`，确认双栏、轮次顺序和最终模型。
8. 执行 `python projects/instance_scripts/viga/web-e3a84c39c9a9-instance-001/package_photo_test.py RUN` 与 `python projects/instance_scripts/viga/web-e3a84c39c9a9-instance-001/check_candidate.py RUN/final`。打包脚本按实际timeline生成轮次说明。不同日期的基线位置目前仍固定`20261211-001/final`，迁移前检查源路径。

## 实测备注与验收

历史测试运行为 `20261211-002`。54,642,929字节，220,328个高斯，SH3高阶为零；实际PLY标准预览白底512×512、FOV40°、方位45°、俯视12°，不重打光。最终刚体相机四角重投影RMSE约10.44像素（562×1000），不能写成标定精度。代码使用最终R/t计算误差，避免迭代闭包重复施加旋转。

目视检查：相较旧版程序重绘，正面文字、标签、污渍和柜体厚度比例明显改善；侧背面仍平、枪托和线缆简化、PLY小字有模糊。照片纹理放大不代表恢复了新细节。**只是实验候选，完整写实外观未通过。**

原测试有两次默认方块残留遮挡，真实画面已保存在视频右栏，清空场景后修正。视频左侧为最终候选网格360°，不是PLY转台；右侧顺序为已有基线、失败1、失败2、修正几何3、实拍纹理4。视频2160×1080、300帧、10秒；8帧实际解码回读确认。复现只记录新发生的尝试，不复演这两次失败。

验收严格区分：文件导出、视觉改进、外观通过。实验状态固定`experimental_candidate_pending_human_review`和`automatic_pass=false`，不自动入正式四目录；缺视频、空PLY预览、视觉失败均不能声称完整验收。

**当前批量核心pipeline仍按尺寸和落地合格选择候选，视觉只作反馈；本提交不改变它、不追认其他实例通过。** 此处新增的检查器是实验产物证据检查，不是完整的自动视觉质量门禁。
