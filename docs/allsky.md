# HoshinoWeaver 全天域构图与流星位置微调

如果地平线外的黑区还有流星，先看底图是否覆盖那里。想保留真实天球位置时，补拍或补拼底图，或用天空蒙版遮住缺口。想为构图移动个别流星时，请保留未调整版并记录偏移。只有一张已经压平的成片时，程序无法无损分离其中的流星。

## 直接用命令行

在源码目录运行。以下请求假定素材和空闲输出路径都在已有目录 /data/night。每次写一个新文件，程序拒绝覆盖。可直接从标准输入传 JSON，无需启动 MCP。

~~~sh
python launcher.py commands
python launcher.py allsky --help
python launcher.py allsky --allow-root /data/night --request - <<'JSON'
{
  "source": "/data/night/sky-360.tif",
  "output": "/data/night/dome.tif",
  "preset": "allsky",
  "long_edge": 4000,
  "roll_deg": 0
}
JSON
~~~

输入为已经拼合、调平的 360° × 180° 等距柱状全景，宽高比 2:1，宽小于 32767 像素。支持 8 或 16 位单通道及三通道。输出 PNG 或 TIFF，保持位深。天顶位于中心，零经度默认朝下。旋转范围 ±360°。默认长边 4000，可取 64 至 8192 的整数。长边 4000 时输出 4000 × 3846。

| preset | 投影与水平视场 | 适用情形 |
| --- | --- | --- |
| allsky | 等距鱼眼 240°，默认 | 天空居中，保留一圈地景 |
| allsky_stereo | 立体投影 212° | 希望改变外围形状和拉伸程度 |

该命令不从多张 RAW 求解相机姿态。若底图已经是鱼眼图或局部拼图，请直接使用下一节。

## 在现有底图上单独移动一条流星

将下列 JSON 存为 /data/night/place.json。底图、每个独立流星层和天空蒙版对应同一画布。为便于说明，示例中实际画布为 4000 × 3846，量取位置的预览为 2000 × 1923。

~~~json
{
  "input_space": "canvas",
  "source": "/data/night/dome.tif",
  "output": "/data/night/moved.tif",
  "sky_mask": "/data/night/sky-only.png",
  "meteor_layers": [
    {"id": "M01", "path": "/data/night/M01.tif"},
    {"id": "M02", "path": "/data/night/M02.tif"}
  ],
  "placement": {
    "reference_size": [2000, 1923],
    "offsets": {"M01": [12, -6]},
    "clip_to_coverage": true
  }
}
~~~

~~~sh
python launcher.py allsky --request /data/night/place.json --allow-root /data/night
~~~

- M01 最终右移 24、上移 12 像素，M02 保持原位。正数向右、向下。位移不循环，越界部分舍弃。参考尺寸和成品应为同一构图，允许尺寸取整。每轴偏移不能超过对应参考边长。
- 流星层使用零背景，须与输出同尺寸、通道数及位深，按像素加法合成并限制在位深上限。建议用线性图像。不要把已有流星的底图重复叠加，也不要直接传带 Alpha 的四通道图。
- sky_mask 是输出尺寸的 8 或 16 位单通道蒙版。天空非零，缺口、地景和禁止叠加区域为零。未提供时仅检查画布边界，程序无法靠黑色识别缺口。默认启用裁切。显式设为 false 会忽略此蒙版，只适合排查或单独制作图层。
- canvas 用底图原尺寸，长边至多 30000，省略 preset、long_edge、roll_deg。也可在第一节重投影时一并传入图层和蒙版，它们始终使用**输出**坐标。按图层顺序处理，内存仍需容纳底图和至少一个完整图层。
- 检查 data.placements 中每条记录。bounds 为平移后、裁切前的非零范围 [左, 上, 宽, 高]。pixels 是原非零像素数，visible 是通过裁切的数量，clipped 包括画布外或蒙版排除的部分，uncovered 是画布内落在蒙版外的数量。空层的 bounds 为 null。

## MCP

~~~sh
python launcher.py mcp --allow-root /data/night
~~~

调用 render_allsky，将以上任一 JSON 作为 request 对象。此工具会立即写入新图。可先用较小的同构图底图、蒙版和分层预演，再提交成品尺寸。CLI 和 MCP 共用参数校验及渲染代码。更多工具见 [Agent 指南](agent.md)。
