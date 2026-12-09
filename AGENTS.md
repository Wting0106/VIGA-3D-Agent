# GWM 资产输出约定

- 后续最终交付遵循 [资产输出规范](docs/asset_output_spec.md)：SH3 Gaussian PLY、右手 Y-up／+Z 前向／米制／主体底部中心原点、Y=0 地面。
- 实际 PLY 预览使用白底、512×512、水平 FOV 40°、方位角 45°、俯视角 12°；关闭重新打光，不能用网格预览代替。
- 精简 metadata.json 使用上述规范中的固定 schema，bbox_size 为最终 `[X,Y,Z]` 尺寸（宽、高、长），asset_id 可留空；完整溯源继续保留在 metadata_raw.json。
- 规范与当前实现状态分开记录：仅修改文档不能声称已执行坐标转换、生成 PLY 预览或完成 Metadata schema 迁移。
- 原工作区关于 final/row.mp4 的真实迭代记录和脚本存放约定继续有效。
