# 实际 Metadata 拆分示例

复用已有 track201 防撞桶成品，在独立验证目录复制完整成品后运行 metadata 命令；没有调用模型或 Blender，没有重新建模。
原 track201 成品及其 Metadata 保持不变，避免影响其他分支已有的 benchmark 配置。
这是同一资产的验证副本，不是新的实例或变体。

本地验证目录：

```text
/Users/wting/CODE/GWM/GPT_3d_asset/results/metadata-validation/track201/20261207-001/final/
```

原始记录保存在 metadata_raw.json（181,605 字节）；检索版 metadata.json 为 947 字节。
所有旧字段和值（包括额外自定义字段）保留，files 仅新增检索文件的哈希记录。
Blend、PLY、视频、对照图等资产文件逐一核对 SHA256 均未变化，PLY 仍为 25,347,334 字节。
两份 JSON 的 asset_id 相同，track_id 为 201，PLY 相对路径解析到同一个文件。

精简文件的实际内容：

```json
{
  "asset_id": "traffic_barrel__i_a966b7c87c73__v001",
  "track_id": "201",
  "category": "traffic_barrel",
  "display_name": "Yellow traffic barrel with red-and-white checkerboard band",
  "appearance": {
    "colors": [
      "yellow",
      "red",
      "off_white"
    ],
    "shape": "nearly_cylindrical",
    "material": "plastic",
    "brightness": "dim",
    "features": [
      "yellow upper and lower bands",
      "red and off-white checkerboard center",
      "Upright",
      "small upper-rim notches",
      "minor surface wear"
    ]
  },
  "category_confidence": 0.96,
  "dimensions": {
    "unit": "m",
    "length": 0.689157,
    "width": 0.607175,
    "height": 0.929597,
    "axes": {
      "length": "Y",
      "width": "X",
      "height": "Z"
    }
  },
  "ply": {
    "file_name": "traffic_barrel__i_a966b7c87c73__v001.ply",
    "path": "traffic_barrel__i_a966b7c87c73__v001.ply"
  },
  "status": "human_review_pending"
}
```

尺寸是实际模型的局部包围盒：L=Y，W=X，H=Z，+Z 向上；不是原输入 Box 或世界坐标包围盒。
外观来自已有条件视图描述的保守提取；“反光膜”在原文仅为 appears reflective，因此未将其作为确定材质写入检索项。
未观察的内部结构、背面和不可读文字未加入检索属性。

新生成资产会在原输入审核请求内直接产生简短结构化外观，不依赖旧记录提取。
完整原始记录继续承载相机、尺寸依据、轮次反馈、质量检查、用量、耗时及文件哈希；流程内部只读 raw。
人工审核同步更新两份文件的 status，尚未人工批准的本示例仍为 human_review_pending。
