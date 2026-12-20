# HoshinoWeaver 序列处理与成品导出

想把全景底图与已选流星层叠加后导出，可直接看下文的分阶段处理。手里只有一组原片时，先用前四个入口检查序列、试算对齐和挑选素材。候选审核需要已有检测结果。 只用命令行就能走完本页流程，配置 MCP 后也可以让 Agent 调用相同的操作。

| 命令行 | MCP 工具 | 用途 | 写入 |
| --- | --- | --- | --- |
| `sequence-report` | `report_sequence` | 汇总分段交付并检查重叠 | 无 |
| `sequence-check` | `check_sequence` | 检查缺帧、下载状态与元数据 | 无 |
| `alignment-probe` | `probe_alignment` | 抽样比较镜头参数 | 无 |
| `sequence-review` | `review_sequence` | 按可疑程度排列流星候选 | 无 |
| `background-rank` | `rank_backgrounds` | 选出值得查看的底图 | 无 |
| `radiant-check` | `check_radiant` | 对照天球和主图位置、轨迹与天空 | 无 |
| `seam-check` | `check_seam` | 检查两幅投影图层的地景重叠区 | 无 |
| `export-batch` | `export_batch` | 将一张成品转成多种格式 | 成品目录 |
| `sequence-run` | `run_sequence` | 预演、分阶段处理、校验后续跑 | 阶段结果与成品 |

## 准备目录与权限

下文使用 PowerShell，在已安装程序依赖的源码根目录执行。把示例路径换成实际绝对路径。将同一组照片放入 `D:/night/photos`，先建好 `D:/night/out`，保留每次任务的输出子目录名给程序创建。输出与原片分开，避免后续扫描混入成品。

- `--allow-root` 同时限定读写范围，可重复传入。MCP 必须指定授权目录，示例仅开放本次任务的目录。
- 请求文件、照片、引用的 JSON 、流星层、蒙版和输出都要满足对应权限。授权在命令行或 MCP 启动时设置，不能靠请求体扩大。只使用可信目录，不手改阶段文件，不用符号链接代替工作目录。
- `images` 用目录字符串时只扫描这一层，按文件名中的数字排序。也可用绝对路径数组明确顺序，单个文件也要放在数组里。上限 50,000 项。涉及检测记录时须保持文件名和帧顺序一致。
- 每个命令的请求文件只保存一个 UTF-8 JSON 对象，建议无 BOM。`--request -` 可改从标准输入读取同样内容。

## 从命令行或 MCP 开始

将下面内容保存为 `D:/night/check.json`。

~~~json
{"images":"D:/night/photos","options":{"deep":false,"limit":10,"max_gap_seconds":120}}
~~~

~~~powershell
python launcher.py sequence-check --request "D:/night/check.json" --allow-root D:/night --summary
python launcher.py alignment-probe --request "D:/night/probe.json" --allow-root D:/night
python launcher.py sequence-review --request "D:/night/review.json" --allow-root D:/night
python launcher.py background-rank --request "D:/night/rank.json" --allow-root D:/night
python launcher.py export-batch --request "D:/night/export.json" --allow-root D:/night
python launcher.py sequence-run --request "D:/night/run.json" --allow-root D:/night
~~~

先运行第一行。其余各行按需选择，请求文件见后文。需要定位具体异常时，去掉 `--summary` 后再查。使用 MCP 时，让客户端通过标准输入输出启动本地服务，解释器与入口脚本都换成绝对路径。

~~~powershell
python launcher.py mcp --allow-root D:/night
~~~

调用 `check_sequence` 时直接提交下列工具参数。其他序列工具也将对应文件的内容放入 `request`，不要把请求文件名当作工具参数。

~~~json
{"request":{"images":"D:/night/photos","options":{"deep":false,"limit":10,"max_gap_seconds":120},"summary":true}}
~~~

先检查 `ok`。失败时读取 `error`，成功时读取 `data`。`summary:true` 或 `--summary` 会省去候选、异常样例、试算过程和文件清单等明细，保留关键计数和阶段状态。需要操作具体候选或核对成品时使用完整响应。

### 检查原片

先看 `counts.failed`、`issues` 和 `ready`。下载未完成、文件损坏、尺寸或焦距不一致时，补齐素材或按拍摄条件分组。`deep:true` 会做更深入的读取，耗时更长。`limit` 限制样例数，仍检查整组。可用 `focal_length_mm` 核对拍摄焦距，`max_gap_seconds` 指定允许的时间间隔。即使 `ready` 为真，也要看时间缺失和断档提示。检查结果不会自动阻止其他阶段执行。

### 试算对齐参数

`probe.json` 使用至少两张不同的图片。

~~~json
{"images":"D:/night/photos","options":{"lens_type":"auto","budget":3,"sample_size":4}}
~~~

`sample_size` 可取 2 到 8 帧，`budget` 可取 1 到 4 组试算。`lens_type` 支持 `auto`、`perspective`、`fisheye`。已知机身和镜头时可指定 `crop_factor`、`focal_length_mm` 和三个布尔开关 `optimize_focal`、`optimize_distortion`、`optimize_principal_point`。查看 `star_counts`、`attempts`、`recommended`。没有通过时看 `reason` 和可能返回的 `retry_options`。抽样通过不保证整晚连通，程序不会自动应用建议。

### 挑选底图

`rank.json` 可先只提供以下参数。

~~~json
{"images":"D:/night/photos","options":{"top_k":3,"thumbnail_edge":512,"ground_start":0.65}}
~~~

查看 `items` 中的 `index`、`score`、`metrics` 和 `reasons`。帧下标从 0 开始。`top_k` 取 1 到 20，`thumbnail_edge` 取 128 到 1024。`ground_start` 指地景区域起始高度占画面高度的比例，可取 0.1 到 0.95。程序按缩略图估计清晰度、曝光偏离、强光和下部画面变化。云、灯光和相机移动都可能干扰评分。

已知哪些帧含流星时，可在 `options` 增加 `"candidate_frames":[0,3]`，减少重复叠入同一流星的风险。已有不同底图上的投影结果时，可增加 `"projected_boxes":{"0":[[0.92,0.3,0.12,0.04]]}`。键为底图下标字符串，框为按目标画布宽高归一化的左上角 x、y 和宽、高。未提供投影时裁切风险未知，不能将 `null` 当作零风险。排名仅供参考，底图须自行选定。

### 分页审核候选

`review.json` 引用已有检测文件与可选的几何解。按实际位置替换两个路径，尚无几何解时删除 `geometry`。

~~~json
{"images":"D:/night/photos","options":{"detections":"D:/night/detections.json","geometry":"D:/night/geometry.json","window":12,"radius_px":36,"pixel_budget":8,"offset":0,"limit":20,"flagged_only":true}}
~~~

- `detections` 必须是 `meteor.detections.v1`，`geometry` 使用同一序列的 `meteor.geometry.v1`。两者都接受 JSON 对象或授权范围内不超过 64 MiB 的 JSON 文件。只查记录时可省略 `images`，同时将 `pixel_budget` 设为 0。程序不会跟随检测文档中的路径去读图。
- `window` 为前后查询帧数，`radius_px` 为匹配半径。可用 `max_gap_seconds` 隔开拍摄中断。`pixel_budget` 取 0 到 64，默认 0。仅在需要局部像素证据时提高预算。`detail:"summary"` 只取统计，`detail:"items"` 查看条目。`limit` 为 1 到 100，按 `next_offset` 翻页至空。
- 先看 `priority`、`reasons`、`repeat_frames`、`sky_repeat_frames` 和 `evidence_frame_ids`。比较画面固定位置重复、星空坐标重复及连续运动，再核对相邻帧。`pixel_checked:false` 表示缺少局部像素验证。`protected` 标记需保留的既有决定。高优先级表示优先复核，不能据此自动删除。
- `flagged_only:true` 只列有提示的条目。确认最终名单前设为 `false` 检查其余候选。审核只提供建议，不会写回判断或改变工程。

## 分阶段处理全景与流星层

`run.json` 示例使用一张已经调平、覆盖 360° × 180° 的等距柱状全景。`render` 仅作为 `sequence-run` 的一个阶段使用。

~~~json
{
  "images":["D:/night/panorama.tif"],
  "output":"D:/night/out/sky",
  "plan":true,
  "stages":{
    "sequence-check":{},
    "render":{"input_space":"equirectangular","preset":"allsky","long_edge":4000,"roll_deg":0},
    "export-batch":{"formats":["jpg","png"]}
  }
}
~~~

输入须为 8 或 16 位灰度或 RGB，宽高比 2∶1，宽度小于 32767。`preset` 可用 `allsky` 或 `allsky_stereo`，`long_edge` 取 64 到 8192，`roll_deg` 取 −360 到 360。原片组需先在相应流程中完成拼接。此阶段不从原片自动检出流星，也不自动生成流星层。

若底图已经投影完成，下面是给 MCP 工具 `run_sequence` 的完整调用参数。命令行则只取 `request` 中的对象保存到 `run.json`。示例假定底图为 4000 × 3000，每一层仅含拟叠加的流星信号。

~~~json
{
  "request":{
    "images":["D:/night/canvas.png"],
    "output":"D:/night/out/placed",
    "plan":true,
    "stages":{
      "render":{
        "input_space":"canvas",
        "sky_mask":"D:/night/sky.png",
        "meteor_layers":[{"id":"m1","path":"D:/night/m1.png"}],
        "placement":{"reference_size":[4000,3000],"offsets":{"m1":[12,-6]},"clip_to_coverage":true}
      },
      "export-batch":{}
    }
  }
}
~~~

`canvas` 保持原尺寸，长边不超过 30000，不能再传 `preset`、`long_edge` 或 `roll_deg`。流星层、天空蒙版与位置设置也可用于全景重投影，均按**投影后的输出画布**准备。

1. `meteor_layers` 中的 ID 必须唯一，图片尺寸、通道和位深与输出一致。`sky_mask` 为同尺寸的 8 或 16 位单通道图，非零区域代表可叠加天空。要保护地景或黑边时需提供蒙版。
2. `reference_size` 是调整位置时的参考画布宽高，宽高比应与输出相同。`[12,-6]` 表示右移 12、上移 6 个参考像素。`clip_to_coverage:true` 仅保留天空覆盖范围内的叠加。未指定偏移时保持原位置。
3. 实际运行后查看 `data.stages.render.rendered_file`，再核对 `counts.rendered`、`outside`、`clipped_pixels`、`uncovered_pixels` 与逐层 `placements`。发现越界时先检查投影和蒙版，再调整偏移。移动流星会改变画面中的实际位置，需保留未调整版本用于对照。

## 预演、续跑与交付

`sequence-run` 只执行 `stages` 中选定的操作，各阶段的值直接填写选项对象，不再嵌套 `options`。分析阶段共享同一个 `images`。它们不自动把排名、镜头建议或审核条目传给渲染，请先核对再显式传入。若只希望把已有合成图接入分阶段导出，在顶层指定 `source` 并省略 `render`。有 `render` 时禁止传 `source`。

| 操作 | 请求设置 | 应检查的结果 |
| --- | --- | --- |
| 预演 | 顶层 `"plan":true` | `planned`、`pending`、`reused`。可能读取和计算输入摘要，不生成新结果，不保证后续解码或求解成功 |
| 首次执行 | 新目录，去掉 `plan` | `data.stages` 各阶段明细和 `pending` |
| 从已有目录继续 | 同一 `output`，顶层 `"resume":true` | 检查 `reused`，只复用输入、选项及校验匹配的结果 |
| 检查成品 | 查看完整响应 | `pending` 为空且 `data.stages.export-batch.files` 有所需文件。将 `folder` 相对目录拼在 `output` 后定位成品 |

已存在的目录不会被盲目覆盖。遇到校验失败，保留原目录，改用新的输出子目录。避免同时运行多个写入同一目录的任务。`run_id` 用于标识这一组阶段，不能拿它查询后台任务。

### 单张成品一次导出多种格式

`export.json` 使用已经完成合成的一张 PNG 或 TIFF。单独执行 `export-batch` 时，输出目录就是指定的 `output`。

~~~json
{
  "images":["D:/night/render.png"],
  "output":"D:/night/out/final",
  "options":{"formats":["jpg","png","tiff"],"jpg_quality":95,"png_compressing":6,"input_transfer":"srgb"}
}
~~~

- 默认导出 8 位 `final.jpg` 和 16 位 `final.png`，可选 16 位 `final.tiff`。`jpg_quality` 范围 1 到 100，`png_compressing` 范围 0 到 9。核对 `manifest.json` 或 `data.files` 中的文件名、尺寸、位深、字节数和 SHA-256。
- 只接受灰度或三通道图，不能含透明通道。默认 `srgb` 适用于已转为显示亮度的 8 或 16 位整数图。将 8 位源图转为 16 位不会恢复丢失的细节。
- 16 位整数或 32 位浮点线性数据用 `"input_transfer":"linear"`，默认 `linear_scale` 为 65535。仅对已归一化的浮点线性 TIFF 设为 1。程序裁切超范围值并转到显示亮度，线性原件应另行保留。
- 单独导出时，把 `"resume":true` 放进 `options` 才会核对已有目录并复用。参数或来源改变时改用新目录。在 `sequence-run` 中只用顶层 `resume`。

### 查询已有后台任务

本页序列入口同步返回。只有通过后台任务接口取得的 `job_id` 才能用于下列命令。用实际编号替换 `JOB_ID`，按需重复查询。

~~~powershell
python launcher.py jobs status JOB_ID --wait 30 --summary --allow-root D:/night
~~~

MCP 调用 `get_run` 时直接传下面的参数，无需 `request` 包装。排查问题时可改成 `"detail":"full"` 或去掉命令行的 `--summary`。

~~~json
{"job_id":"JOB_ID","wait_s":30,"detail":"summary"}
~~~

## 检查地景接缝

两张底图都覆盖同一片地景时，即使覆盖率很高，错位的山脊、建筑或路牌仍可能在羽化后出现双边。用 `seam-check` 在拼合前测量两层中同一地物的局部偏移。它只读图层，不改像素、相机参数或工程。

准备两张**已投影到同一坐标系、尺寸相同的独立图层**，可用 8 或 16 位灰度、RGB 或带透明通道的 PNG、TIFF，也可用 JPEG。仅有一张已拼合成品时无法恢复各层的位移。未投影原片、不同构图或分辨率的图片不能直接比较。

将以下请求保存为 `D:/night/seam.json`。示例选取左上角为 (800, 1400)、宽 960、高 480 像素的重叠地景，请按实际画布修改。

~~~json
{
  "images":["D:/night/left.png","D:/night/right.png"],
  "options":{"roi_xywh":[800,1400,960,480],"threshold_px":1.0,"reference_index":0}
}
~~~

~~~powershell
python launcher.py seam-check --request "D:/night/seam.json" --allow-root D:/night
~~~

通过 MCP 调用 `check_seam` 时传入以下参数。

~~~json
{
  "request":{
    "images":["D:/night/left.png","D:/night/right.png"],
    "options":{"roi_xywh":[800,1400,960,480],"threshold_px":1.0,"reference_index":0}
  }
}
~~~

也可在已验证读取权限的 Python 调用方中直接使用同一测量函数。直接调用方负责限制文件范围。

~~~python
from hoshicore.agent.seam_check import measure

report = measure(["D:/night/left.png", "D:/night/right.png"],
                 {"roi_xywh": [800, 1400, 960, 480], "threshold_px": 1.0, "reference_index": 0})
print(report["status"], report["p90_shift_px"], report["advice"])
~~~

- `roi_xywh` 按左上角 x、y、宽、高填写整数，范围须在画布内，省略时检查全图。建议在近景、中景和远景分别选宽高至少 64 像素的区域，避开天空、移动物体、黑边和透明边缘。
- 程序按九宫格在原始分辨率取样，每轴搜索半径为区域短边的五分之一向下取整，最多 48 像素。`counts.matched` 表示可靠匹配数量。少于 3 处、纹理不足、仅有单一方向的直边或重复图案可能得到 `unknown`。可换到含角点的地物，或先校准大幅错位再检查。
- 查看 CLI 或 MCP 响应的 `data.status`。`median_shift_px` 为位移中位数，`p90_shift_px` 为第 90 百分位。后者超过 `threshold_px` 时为 `misaligned`，否则为 `ok`。阈值默认 1 像素，可设 0.1 至 32。单处达标不能代表整条接缝都没有重影。
- 完整响应的 `items` 给出各采样点坐标、匹配位移及相关性，或未匹配原因。`dx_px`、`dy_px` 表示目标层相对于参考层的偏移，正值向右、向下。`--summary` 省略采样明细。
- `reference_index` 取 0 或 1，对应 `images` 数组下标。省略时默认按第一张为参考测量。只有显式选择参考层、至少 5 处可靠匹配、位移方向和幅度一致且超过阈值时，才可能返回 `adjustment`。其中的偏移是目标层需要试移的反向量，仅供在副本的测量区域验证。如不同区域建议相互冲突，请检查近景视差、镜头参数和旋转，避免将局部平移套用到整幅星空。

## 流星在主图和天球上的位置

要让助手先列出可疑目标，可以说“按候选编号列主图位置、天空占比、赤经赤纬和轨迹方向，标出偏离辐射点、完全落在地景和跨地平线的目标，先别修改”。使用 `check_radiant` 时，把以下 JSON 放到工具的 `request` 中。也可在本地将它保存为 `D:/night/direction.json`。

~~~json
{
  "images":"D:/night/photos",
  "options":{
    "detections":"D:/night/detections.json",
    "geometry":"D:/night/geometry.json",
    "main_image":"D:/night/main.png",
    "main_frame_id":"frame-12",
    "reference_xy":[2048,1365],
    "threshold_deg":3,
    "pixel_budget":16,
    "offset":0,
    "limit":20
  }
}
~~~

~~~powershell
python launcher.py radiant-check --request "D:/night/direction.json" --allow-root D:/night
~~~

将帧号、坐标和文件换成实际输入。原片列表的顺序、文件名和计算网格应与检测文档一致。不需要读局部图时省略 `images` 并将 `pixel_budget` 设为 0。用 `next_offset` 翻页，计数和清单只针对本页。需要坐标明细时省略 `--summary`。

### 输入和对照规则

- `reference_xy` 是辐射点在几何解**参考帧**中的像素坐标。使用已确认的辐射点。省略后仍可查看轨迹和主图位置，辐射点偏差为未知。`threshold_deg` 默认 3°，仅供筛查。
- `tracks` 可直接提供已测端点，例如 `{"c1":[[120,80],[201,132]]}`。端点在对应帧的计算网格和候选框内。未提供方向时，可用 `pixel_budget` 限定每页最多读取 64 处候选区域。它从局部亮线估算长轴，平行线、反光和星点都可能干扰测量。无可靠方向时只报告框中心。
- `main_image` 是用于识别天空的底图，宜使用叠加流星之前的底图。`main_frame_id` 表示其在几何解中的帧号，省略时采用参考帧。未提供构图清单或显式轨迹时，底图必须保持同一镜头、方向、尺寸及裁切。默认运行本机 SkySeg，也可用 `sky_mask` 传同尺寸黑地白天的蒙版。灰色过渡、透明像素和黑色空洞保留为未知。
- 拼接、重新投影或手动移动后的成片要显式传 `main_tracks`，按编号给出该画布上的两端点。使用这个映射时，未列出的候选没有主图位置。只给一对端点时按直线采样，强弯曲轨迹请人工复核。不能从已经混合的单张照片恢复逐条检测记录。
- `sky_reference` **仅在知道标定值时填写**。示例 `{"ra_deg":120.5,"dec_deg":24.2,"up_pa_deg":15,"right":"west"}` 表示几何参考相机光轴的 ICRS 赤经、赤纬、画面向上方向从天北向东量的位置角，以及零转角时画面右侧对应的方向（`east` 或 `west`）。光轴是相机主点对应的方向。角度以度为单位，赤经不是小时。需有相机内参、畸变和逐帧旋转。该功能不自动解星图。缺少标定时 `icrs` 为空，不能用样例值代替。
- `items` 每一行以 `candidate_id` 和 `frame_id` 关联。`main.xy` 从左上角开始，x 向右、y 向下。`normalized_xy` 分别除以宽和高。`source_axis_deg` 和 `main.axis_deg` 从画面向右顺时针量，`icrs.axis_pa_deg` 从天北向东量，均为 0 至 180° 的无向轴。`icrs.ra_deg`、`dec_deg` 和 `endpoints` 给出中心与端点的赤经赤纬。`reference_ray` 为参考相机坐标系的单位方向。单张照片不能仅靠轴线判定飞行方向。
- `deviation_deg` 为辐射点到轨迹所在天球大圆的最短角距。`status=review` 代表超出容差，`unknown` 表示证据不足。`main.sky_fraction` 为 65 个轨迹采样点落在天空中的比例。`location` 区分 `sky`、`ground`、`crossing`、`partial_canvas`、`outside_canvas` 和 `unknown`。只有框中心时不根据中心判定整条轨迹。
- `suggested_reject` 汇总超出辐射点容差、明确全部在地景或完全在画布同一侧外面的候选。已确认、人工新增或有显式审核决定的记录单列为 `protected_review`。所有结果仅给建议。重投影失败、方向不明、跨界及蒙版不确定都不能单独作为删除依据。

用户确认后，按候选和图层的对应关系从新构图的 `meteor_layers` 列表中去掉核准排除的层，并一并清理相应的微调参数。使用新输出路径，保留原始图层。多个候选若已合并在同一图层，需要回到独立素材或审核工程处理。

## 用原始帧号审核并核对交付

想让助手处理分段照片时，可以说“按整组编号列出拍摄断点，试算第 27 到 32 帧。对同一批候选比较两张底图，先告诉我缺少证据和可能出画的编号。确认保留项后再导出，最后核对重叠帧。”

### 对齐试算与审核

序号从 0 开始。对连续片段调用 `alignment-probe` 时，把片段起点填入 `options.source_start`，如 `27`。`samples` 的 `local_index` 是片段下标，`source_index` 是原序列下标。`source_id` 来自本机规范化路径，换路径会变化，文件内容变化不会改变该编号。只有传 `include_names:true` 才显示文件名。非连续列表请按 `source_id` 对照整组报告，勿用起点推算。

`attempts[].pairs` 列出每对样本的原序号、`matches` 和 `required`。门槛为 8 与两帧中较少星点数的 10% 向上取整两者中的较大值。未算出匹配时返回空值。还需检查残差和最终 `status`，试算通过不保证全组对齐。

`sequence-review` 与 `radiant-check` 在有序 `images` 和非零 `pixel_budget` 下可读取 RAW。用原图解码方向和计算网格裁片。单个裁片的 `pixel_error` 如 `grid_mismatch`、`raw_decode_failed`、`unsupported_raw`、`pixel_limit`、`decode_failed` 需单独复核，其他候选继续。查看 `pixel_unavailable` 统计。方向优先采用手工提供的端点，其次用有效观测，缺失时才按预算估计。`direction_source` 对应 `provided`、`observation`、`estimated` 或 `unknown`。方向轴没有区分头尾，缺少天球标定仍无法获得绝对赤经赤纬。

### 比较底图与回读竖幅

下面是 `radiant-check` 的独立请求。把示例编号换成实际检测结果和已求解的帧号。

~~~json
{"options":{"detections":"D:/night/detections.json","geometry":"D:/night/geometry.json","candidate_ids":["c1","c2"],"background_frame_ids":["frame-2","frame-9"],"limit":100}}
~~~

`candidate_ids` 可选 1 到 100 个，按原检测顺序分页。`background_frame_ids` 可选 1 到 32 个。`background_visibility` 只预测当前页在原始底图的几何可见性，不含后续裁切、蒙版或人工位移。先比较 `visible`、`outside` 和 `unknown`，再看相应 ID、`center_only_ids` 和 `partial_ids`。最终以实际渲染为准。

回读单底图成品时，在 `options` 增加 `"main_image":"D:/night/final.png","composition":"D:/night/composition.json"`。清单可用原生单底图 v1 对象或授权文件，程序按计算画布缩放、逐条位移和 `display_turns` 转换。若成品另行裁切和缩放，按显示方向给出 `display_crop_xywh` 和最终 `display_size:[宽,高]`。不按尺寸猜方向。自定义全景另用 `main_tracks`，不能与 `composition` 混用。

`projection_status` 报告投影问题。`main.canvas_state` 区分仅框中心越界 `center_outside`、部分轨迹越界 `partial_canvas` 和整条在外 `outside_canvas`。`main.sky_status=no_mask` 表示没有天空证据。只有中心位置或投影失败时，保留候选供核对。

### 分段报告与验收

将整组原片目录和各段完整 `sequence-run` 响应保存位置写入 `D:/night/report.json`。`runs` 也接受完整响应对象或其 `data`，最多 64 份，合计不超过 64 MiB。使用同一台机器和原有路径，勿使用 `plan` 或 `summary` 结果。省略 `runs` 可先取得原片索引和时间断点。

~~~json
{"images":"D:/night/photos","options":{"runs":["D:/night/first.json","D:/night/second.json"],"include_names":true}}
~~~

~~~powershell
python launcher.py sequence-report --request "D:/night/report.json" --allow-root D:/night
~~~

MCP 调用 `report_sequence`，把同一个请求对象放在 `request` 中。`sequence-report` 是独立只读命令。`time_breaks` 列出时序异常，`segments[].source_indices` 是每段完整映射，`alignment_completed` 表示执行过对齐阶段，`probe_status` 单独表示试算结果。`untested_indices` 表示未被传入的任务覆盖的原片。`overlap_frames` 按原片编号列出重复出现的帧，`possible_duplicates` 提示同帧入选目标 ID 相同或框交并比至少 0.8 的跨段记录。缺少入选框时仍需人工比较。分段的渲染数不能直接相加当作独立流星数。程序不会自动合并或删除。

`sequence-run` 返回的 `data.status` 区分分析结束 `analysis_complete`、仅渲染 `rendered`、已交付 `delivered`、部分出画 `delivered_with_outside` 和选中图层全部不可见 `no_visible_targets`。核对 `rendered_ids`、`outside_ids`、`warnings` 和 `output_check`。报告汇总执行当时的文件校验结果，需再次检查磁盘文件时用原请求 `resume:true`。文件完整不代表候选已确认为流星。
