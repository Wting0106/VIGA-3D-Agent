# GWM 资产输出约定

- 后续最终交付遵循 [资产输出规范](docs/asset_output_spec.md)：SH3 Gaussian PLY、右手 Y-up／+Z 前向／米制／主体底部中心原点、Y=0 地面。
- 实际 PLY 预览使用白底、512×512、水平 FOV 40°、方位角 45°、俯视角 12°；关闭重新打光，不能用网格预览代替。
- 精简 metadata.json 使用上述规范中的固定 schema，bbox_size 为最终 `[X,Y,Z]` 尺寸（宽、高、长），asset_id 可留空；完整溯源继续保留在 metadata_raw.json。
- 规范与当前实现状态分开记录：仅修改文档不能声称已执行坐标转换、生成 PLY 预览或完成 Metadata schema 迁移。
- 原工作区关于 final/row.mp4 的真实迭代记录和脚本存放约定继续有效。

- 生成端 Metadata 以 docs/资产库标准化与入库工作说明.md 为准：source=gpt，新资产 asset_id 留空，sub_category 暂时留空；顶层 brightness 仅用“亮／暗／未知”，由输入审核 AI 根据 Mask 内 RGB 判断。未知质量／外观字符串留空，原始信息留在 raw，bbox_size 从实际交付 PLY 测量。
- 默认 PLY 大小上限 60,000,000 字节（60 MB），采样间距独立配置；不得将提高上限描述为自动提高采样密度。
