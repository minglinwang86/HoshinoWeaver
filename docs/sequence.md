# HoshinoWeaver 序列处理与成品导出

想把全景底图与已选流星层叠加后导出，可直接看下文的分阶段处理。手里只有一组原片时，先用前四个入口检查序列、试算对齐和挑选素材。候选审核需要已有检测结果。 只用命令行就能走完本页流程，配置 MCP 后也可以让 Agent 调用相同的操作。

| 命令行 | MCP 工具 | 用途 | 写入 |
| --- | --- | --- | --- |
| `sequence-check` | `check_sequence` | 检查缺帧、下载状态与元数据 | 无 |
| `alignment-probe` | `probe_alignment` | 抽样比较镜头参数 | 无 |
| `sequence-review` | `review_sequence` | 按可疑程度排列流星候选 | 无 |
| `background-rank` | `rank_backgrounds` | 选出值得查看的底图 | 无 |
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

调用 `check_sequence` 时直接提交下列工具参数。其余五项也将对应文件的内容放入 `request`，不要把请求文件名当作工具参数。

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

本页六个入口同步返回。只有通过后台任务接口取得的 `job_id` 才能用于下列命令。用实际编号替换 `JOB_ID`，按需重复查询。

~~~powershell
python launcher.py jobs status JOB_ID --wait 30 --summary --allow-root D:/night
~~~

MCP 调用 `get_run` 时直接传下面的参数，无需 `request` 包装。排查问题时可改成 `"detail":"full"` 或去掉命令行的 `--summary`。

~~~json
{"job_id":"JOB_ID","wait_s":30,"detail":"summary"}
~~~
