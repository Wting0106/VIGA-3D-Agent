# 最终资产输出规范

本规范定义后续资产交付格式，优先于旧版检索 Metadata 和内部 Blender 坐标约定。Metadata 字段以[资产库标准化与入库工作说明](资产库标准化与入库工作说明.md)为准。
适用于所有类别；车辆使用车头定义前向，其他物体使用其语义正面定义前向。
输出规范不等于自动验收门槛，不恢复已取消的 PLY 视觉审核或失败重试。

## 1. 3DGS PLY

- 使用 Gaussian PLY，不得以普通网格顶点 PLY 代替。
- 默认 PLY 文件上限为 **60,000,000 字节（十进制 60 MB）**，可用 `--max-ply-bytes` 显式调整；上限不是目标大小，不自动提高采样密度。
- 默认导出 **SH 3**：每个 RGB 通道包含 1 个零阶系数和 15 个高阶系数。
- 编码为 `binary_little_endian 1.0`，每个顶点包含 62 个 `float32` 字段，按以下顺序保存：

```text
x, y, z
nx, ny, nz
f_dc_0, f_dc_1, f_dc_2
f_rest_0 … f_rest_44
opacity
scale_0, scale_1, scale_2
rot_0, rot_1, rot_2, rot_3
```

`f_rest` 按颜色通道排列：红色 15 项、绿色 15 项、蓝色 15 项。
尺度存储为自然对数，不透明度存储为 logit；旋转四元数顺序为 `w, x, y, z`。
字段结构与历史 `results/viga/lifting-bollard/20261202-001/final/asset_3dgs.ply` 一致，
点数和系数取值随资产变化，不要求文件大小相同。

当前固定烘焙外观允许高阶系数全部为零，颜色保存在 DC 中；必须在
`metadata_raw.json` 如实记录 `sh_degree=3`、`higher_sh_zero` 和烘焙方式。
补零只保证三阶存储结构兼容，不声称获得新的视角相关反射或高光。

## 2. 最终资产坐标系

| 项目 | 约定 |
|---|---|
| 坐标系 | 右手直角坐标系，`X × Y = Z` |
| 上方向 | `+Y` |
| 车头／语义正面方向 | `+Z` |
| 横向 | X 轴，满足上述右手关系 |
| 水平面 | XZ 平面 |
| 地面参考 | `Y=0` |
| 长度单位 | 米；1 个坐标单位表示 1 米 |
| 原点 | 主要车体／主体在 XZ 平面内的中心在接地参考面上的投影 |
| 默认偏航 | `default_yaw=0`，保留交付 PLY 中已校正的前向 |

主体底部朝下，接地参考面为 `Y=0`。主体中心与地面应由建模几何或明确的主体范围确定，
不能用少量离群高斯、渲染阴影或无限延伸的高斯尾部来定义地面。
旋转对称或前向不可可靠判断的物体使用建模约定正面，并在 raw 记录前向定义及其限制。

“车头朝 +Z”表示车辆的水平前进方向朝 +Z，不表示每个高斯的局部椭球方向都朝 +Z。
旋转角度、图像中的左右与资产坐标轴的语义必须分别处理；不得直接把某张预览的水平轴当成资产 X 轴。

插入系统的 yaw 使用弧度，绕 +Y 按右手定则旋转：

```text
Ry(θ) = [[ cosθ, 0, sinθ],
         [    0, 1,    0],
         [-sinθ, 0, cosθ]]
```

正 yaw 将 +Z 转向 +X。外部引擎采用不同上方向或手性时，必须显式转换。

内部 Blender 可以继续使用 +Z 向上、−Y 为正面，但交付前必须转换真实 PLY 数据，
不能只改 Metadata。该内部约定到最终约定的基础旋转为 `(x, y, z) → (x, z, −y)`；
再按主体底部中心设置平移。位置和高斯四元数必须同步变换；非零高阶 SH 也须按相同旋转变换其基底。
坐标变换、主体范围、最终尺寸和前向依据记录在 raw。

## 3. PLY 预览

```text
final/previews/preview.png
白底 · 512×512 · 水平 FOV 40° · 方位角 45° · 俯视角 12°
```

- 必须加载最终已规范化的实际 PLY 渲染，不能用 Blend／GLB 网格渲染代替。
- 使用交付坐标，不为使画面看起来端正而额外旋转资产。
- 方位角从 +Z 朝 +X 为正；45° 时相机位于主体的 +X、+Z 一侧。
- 相机高于目标中心，向下看 12°；以主体包围盒中心为观察目标，移动相机距离使资产完整入画。
- 使用 PLY 自带外观，关闭重新打光，保持曝光 0、gamma 1；不得通过每实例曝光修饰亮暗。
- 这是交付可视化要求，不增加 PLY 视觉通过／失败门槛。`row.mp4` 继续记录真实建模轮次。

## 4. 最终 metadata.json

每个实例提供以下固定字段。新实例 `asset_id` 留空，交由资产库分配；`sub_category` 暂时留空。
来源固定 `gpt`；未知质量、外观字符串留空，未知列表使用 `[]`，不得猜测。完整过程、原始 ID、相机、尺寸来源、
PLY 文件关联、哈希及限制继续保存在 `metadata_raw.json`，不丢失溯源信息。
raw 保留内部唯一 ID、原始来源路径及对应交付文件；已正式入库的替换版本可通过 raw.library_asset_id 显式保留正式 ID。

下列为结构示例，不代表某个已有资产的实测结果：

```json
{
  "asset_id": "",
  "category": "锥桶",
  "sub_category": "",
  "brightness": "未知",
  "bbox_size": [
    0.356,
    0.746,
    0.356
  ],
  "ground_anchor": "bottom_face",
  "default_yaw": 0.0,
  "source": "gpt",
  "quality": "",
  "semantic_label": "traffic_cone",
  "display_name": "黑黄禁止泊车锥桶",
  "appearance": {
    "colors": [
      "black",
      "yellow"
    ],
    "shape": "tapered_square_cone",
    "material": "",
    "features": [
      "顶部提手",
      "侧面黑色横条",
      "正面禁止泊车标记"
    ]
  }
}
```

| 字段 | 填写约定 |
|---|---|
| `asset_id` | 新实例固定为空字符串，由资产库分配；正式替换版本使用明确登记的 library_asset_id |
| `category` | AI 根据 Mask 内实物识别的中文主体类别，例如锥桶、升降柱；不照搬目录标签 |
| `sub_category` | 当前固定 `""`；将来只在用户提供规格范围后填写“大／中／小”，不用于物体类型或开关状态 |
| `brightness` | 顶层字段，仅允许“亮”“暗”“未知”；AI 在现有输入审核请求中依据实例 RGB 判断并在 raw 记录理由。多个视图矛盾、曝光异常或无法可靠判断时填“未知”；不按颜色名、文件名或像素阈值自动猜测 |
| `bbox_size` | 实际最终 PLY 的局部 `[X尺寸,Y尺寸,Z尺寸]`，单位米；Y-up 下为 `[宽,高,长]`。按高斯中心包围盒测量，不包含无限高斯尾部；不抄输入 Box 或网格尺寸 |
| `ground_anchor` | 固定为 `bottom_face`，放置参考为主体底部中心 |
| `default_yaw` | 固定 `0.0`，单位弧度 |
| `source` | 固定 `gpt`；输入路径另存于 metadata_raw.json，不受 RGB 来自手机或数采数据的影响 |
| `quality` | 未知时 `""`，不将导出成功／未审核状态伪装成质量等级；人工审核状态在 raw 保留 |
| `semantic_label` | 稳定英文语义标签；保留具体物体类型，不能填入 sub_category |
| `display_name` | 简短可辨识名称，可包含颜色、类别和形态 |
| `appearance.colors` | 有依据的主要颜色列表；未知为 `[]` |
| `appearance.shape` / `appearance.material` | 有依据的简短形态／材质描述；未知为 `""` |
| `appearance.features` | 最多 5 个显著特征；未知为 `[]`，不猜写不可读文字；不包含 brightness 子字段 |

亮暗表示条件视图中实例的观测状态，不等于物体固有颜色或物理反照率。
历史 AI 的 bright／dim 可兼容映射为亮／暗；medium、缺失或模糊描述保守记为未知，不会触发额外 API 调用。
初步导出 Metadata 记录当前 PLY 的实际局部 XYZ；若仍是内部 Z-up，坐标转换后必须刷新 Metadata，不能只交换字段而不转换 PLY。

## 5. 交付与实现状态

```text
final/
├── <asset>.blend
├── <asset>.ply                  # SH3，最终 Y-up 坐标
├── metadata_raw.json            # 完整溯源
├── metadata.json                # 本规范的精简字段
├── previews/preview.png         # 实际 PLY 的标准预览
└── row.mp4                      # 最终模型转台 + 逐轮真实结果
```

当前主生成入口和 unlit 交付步骤均输出资产库 schema（内部标记 `asset_library_v1`）。
默认 SH3、60 MB 上限、中文主体类别、空子类别、`source=gpt`、顶层 AI 亮暗标签均已实现；
新实例正式 ID 留空，内部 ID 和原始信息保留在 raw。`bbox_size` 从当前实际 PLY 读取。

主生成入口仍按内部 Z-up 导出；在 `test/unlit-appearance` 分支中，需在
`--appearance-mode unlit --keep-intermediates` 生成后，显式执行
`python -m projects.gwm_asset.unlit_delivery`，完成实际 PLY 的 Y-up 转换、标准预览并刷新尺寸。
默认固定光照方案不自动执行该交付步骤。详见[无光照实验说明](unlit_appearance_test.md)。
历史资产不自动批量重写；刷新旧版实验 Metadata 时可复用已有 AI 观测，缺少可靠亮暗标签则记为未知。
