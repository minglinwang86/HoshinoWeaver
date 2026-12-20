# HNW Argo · 流星识别与人工审核 API 开发手册

> 本手册对应 HNW Argo v1.0.0-agent.1。命令按源码运行方式书写，使用安装包时把 `python launcher.py argo` 换成解压目录中的 `launcher.exe argo`（macOS 为 `./launcher argo`），无需安装 Python 或依赖。 Python 调用示例和演示工程生成脚本需要 Argo 源码，源码目前未公开，安装包用户请使用命令行或 MCP。

适用 **v1.0.0-agent.1** · [MCP 详细介绍](MCP.md) · [完整操作结构](reference/capabilities.json) · [命令行定义](reference/commands.json)

如果只想找到漏检或误报，直接从第 1 节跑只读示例。要把一整晚照片交给本机批处理，按第 2 至 6 节搭建流程。已在桌面软件里完成一半的工作，请保存工程后读 status，不要重新初始化。

## 1. 十分钟理解一次审核

Argo 有三层结果。检测器给出自动框和分数。工程根据采用阈值、显式决定及手动框计算当前保留结果。审核助手另行给出复核建议。**建议不会自动写进工程，当前保留也不等于人工已确认。** 这是读懂统计和避免误删真实流星的关键。

### 1.1 安装与演示

以下步骤面向持有源码的开发者，安装包用户可直接看第 2 节。命令行和 Python 服务层可独立运行，无需安装 MCP。新环境先按项目 README 准备平台依赖并执行 `python -m pip install -r requirements.txt`。确认模型文件已实际下载。

~~~sh
python launcher.py argo commands
python launcher.py argo capabilities --operation meteor_detection
python launcher.py argo status --allow-root argo-demo --project night.json
~~~

生成演示工程 会新建 argo-demo，已有同名目录时退出。工程内有六张模拟图，检测记录由脚本预置，便于复现边界情况。实际模型验证另见[验证记录](验证记录.md)。

| 帧 | 人为构造的情况 | 应检查什么 |
| --- | --- | --- |
| f0、f1、f2 | 同位置有一条弱亮线 | 中帧 repeat1 有两侧重叠证据，首尾证据不全 |
| f1 | 另有一条只出现一次的亮线 bright | 独立检查同帧两个候选，避免按整帧排除 |
| f3 | 图上有亮线，检测成功但无候选 | 从 frames 找出，再查看原图并预演 add |
| f4 | 检测失败 | 修复读取或推理问题，不能计作无流星 |
| f5 | 尚未检测 | 单独安排检测，不计入已检测样本 |

以下是 MCP 实际返回的三张全图。对照左上角固定横线和中间帧独有的白线。图像用于说明证据组织方式，不代表模型知道亮线的物理来源。

| 前帧 f0 | 中心帧 f1 | 后帧 f2 |
| --- | --- | --- |
| ![前帧](views/2.jpg) | ![中心帧](views/0.jpg) | ![后帧](views/4.jpg) |

### 1.2 Python 只读检查和修改预演

直接调用 `hoshicore.meteor_service.dispatch(roots, command, params, approved_plans=())`。这是随源码维护的内部 Python 入口，跨程序推荐使用稳定的 JSON 命令行并固定版本。它不需要 HTTP 服务。下面是可运行脚本的完整内容。

~~~python
"""从 HNW-Argo 源码根目录运行，只读演示工程和预演。"""
from pathlib import Path
import sys
sys.path.insert(0, str(Path.cwd()))
from hoshicore.meteor_inspect import Roots
from hoshicore.meteor_service import dispatch

roots = Roots.create([Path("argo-demo")])
def call(command, **params):
    response = dispatch(roots, command, params)
    if not response["ok"]:
        raise RuntimeError(response["error"])
    if response["warnings"]:
        print(response["warnings"])
    return response["data"]

project = "night.json"
rev = call("status", project=project)["revision"]
args = dict(project=project, revision=rev)
print("revision", rev)
for issue in ["zero_candidates", "failed", "not_run"]:
    page = call("frames", **args, issue=issue)
    print(issue, [x["frame_id"] for x in page["items"]])
print("review", call("review", **args)["summary"])
request = dict(schema_version="1", operation="meteor_review", mode="project",
               effect="project", project=project, expected_revision=rev,
               inputs={"decisions": {"keep": ["bright"], "reject": ["repeat1"],
                                     "add": [{"frame_id":"f3","xywh":[139,99,102,13]}],
                                     "confirm": []}})
plan = call("plan", request=request)
print(plan["changes"], plan["can_start"], plan["blockers"])
~~~

示例只授予读取权限。预期 summary 为 keep 1、reject 1、unsure 2。计划中 can_start=false、blockers 包含 PROJECT_WRITE_DISABLED，这是预期的保护。即使拿到 plan_id，工程仍未修改。

### 1.3 参数和响应的层次

| 调用位置 | 名称 | 示例 |
| --- | --- | --- |
| Python dispatch | command 用原生命令名 | `dispatch(roots,"status",{"project":"night.json"})` |
| CLI | 子命令和选项 | `python launcher.py argo status --project night.json --allow-root argo-demo` |
| MCP | 工具名加 arguments | `argo_status` 接收 `{"project":"night.json"}` |
| 业务计划 | operation 放入 request | `meteor_detection`、`meteor_review` 等 |

Roots.create(read, outputs=(), projects=()) 接收现有目录列表。读取根目录非空，首个读取根用于解析相对请求路径。工程中的相对素材路径按工程目录解析。输出目录和工程授权目录也可读。CLI 的 @文件按启动目录加载。CLI 未指定读取根时默认当前目录，建议每次明确指定。

Python 和 CLI 的业务结果都用 schema_version、command、ok、data、warnings、error、next。先判断 ok，失败时读 error.code、field、message、hint、details 等存在的字段。Python dispatch 返回完整响应字典，Roots.create 在进入 dispatch 前也可能抛异常。CLI 默认标准输出为 JSON，日志从标准错误读取。不要把 stderr 混入 JSON。请求可用内联 JSON、@文件、- 或 @-。CLI 的 commands 和 box 在命令行适配层处理，不能直接当作 dispatch 命令名。

## 2. 从原始素材开始识别

### 2.1 先决定保存到哪里

| 目标 | mode | effect | 所需条件 |
| --- | --- | --- | --- |
| 输出独立检测清单 | artifacts | artifacts | 输出根目录与全新文件名 |
| 在工程中检测、补框或确认 | project | project | 工程根目录、当前修订号及单次批准，新建时没有旧修订 |
| 从工程导出最终图 | project | artifacts | 提供工程与修订号、已完成的合成及新输出路径 |

接口 schema_version 用字符串 "1"。工程写入要求 v6，旧 v5 先通过图形界面另存升级。未保存的窗口状态不能从离线接口读取。工程模式适合需要反复修改和撤销的用户。独立检测只生成检测清单，不能把它直接当作 night.json 运行工程审核。

### 2.2 独立检测

按真实拍摄时间排列输入。不要跨机位、序列断点和不同图像尺寸混排。以下假设 /data/night 和 /data/results 已存在。将请求另存为 detect.json。图像路径要替换成自己的照片。

~~~json
{
  "schema_version":"1",
  "operation":"meteor_detection",
  "mode":"artifacts",
  "effect":"artifacts",
  "inputs":{"images":["001.png","002.png","003.png"]},
  "configs":{"pos_thre":0.25,"temporal_filter":true,"pixel_support":true,"concurrency":2},
  "output":"/data/results/detections.json",
  "timeout_s":3600
}
~~~

~~~sh
python launcher.py argo plan --allow-root /data/night --output-root /data/results --request @detect.json
python launcher.py argo start --allow-root /data/night --output-root /data/results --request @detect.json --plan-id PLAN_ID --request-id detect-run-001
python launcher.py argo jobs status JOB_ID --allow-root /data/night --output-root /data/results --wait-s 10
~~~

用 data.plan_id 和 data.job_id 分别替换占位符。先检查计划再执行。检测清单格式为 meteor.detections.v1，检查 frames、candidates 和 errors，尤其要核实失败帧。输出路径已存在时另换名称。

### 2.3 工程检测

先在新目录预演初始化请求。已有工程跳过此步。以下各对象分别是独立的 request，每个都需走第 5 节的预演和授权流程。

~~~json
{"schema_version":"1","operation":"meteor_init","mode":"project","effect":"project","project":"night.json","inputs":{"images":["001.png","002.png","003.png"]}}
~~~

初始化成功后用 status 读取 revision 和分组标识。把返回的修订号填入下一个请求的 expected_revision。多个非全景素材组时给检测、组内对齐、提取和构图指定顶层 group_id。

~~~json
{
  "schema_version":"1","operation":"meteor_detection",
  "mode":"project","effect":"project","project":"night.json",
  "expected_revision":"REV","group_id":"G1",
  "configs":{"temporal_filter":true,"pixel_support":true}
}
~~~

再次识别会更新自动检测结果。原有审核决定与手动框需在新结果下核对，优先检查 needs_review。想比较两组模型参数时，优先在独立产物或工程副本上测试。不要拿已经人工筛过的保留框数量衡量模型召回率。

### 2.4 识别参数详解

下表默认值取自本版 capabilities 的 artifact_default。工程值请以实际工程与计划为准。不同模型的生效字段不同，参数可传入不保证每个后端都使用。

| 配置键 | 类型 | 独立默认 | 范围或选项 | 调节意义 |
| --- | --- | --- | --- | --- |
| `pos_thre` | float | 0.25 | 0 至 1 | 候选分数门槛，降低后可能增加弱线与误报 |
| `use_classifier` | bool | false | — | 启用额外分类器复核，需对应模型 |
| `enhance_raw` | bool | false | — | RAW 增强，需用相同显影条件验证 |
| `concurrency` | int | 4 | 1 至 — | 并发数量，内存紧张时先降低 |
| `pixel_support` | bool | true | — | 使用局部像素证据辅助三帧持续运动判断 |
| `temporal_filter` | bool | true | — | 按连续拍摄记录过滤持续运动，依赖支持该功能的模型 |
| `objectness_thre` | float | 0.25 | 0 至 1 | 适用模型的目标存在分数门槛 |
| `nms_thre` | float | 0.45 | 0 至 1 | 重复框抑制的重叠阈值，检查相近的两条真实轨迹是否被合并 |
| `nms` | bool | true | — | 启用重复检测框抑制 |
| `hw_tolerance` | float | 0.2 | 0 至 1 | 图像高宽比与模型输入比例的容差，影响转置、切分或适配 |
| `multiscale_pred` | int | 2 | 0 至 3 | 多尺度预测配置，增加前先比较小样本耗时 |
| `multiscale_partition` | int | 2 | 2 至 4 | 多尺度切片划分参数，切片增多可能增加计算量 |
| `resize_interpolation` | str | "auto" | ["auto", "area", "bicubic", "linear"] | 缩放插值方法，暗弱细线需对比平滑和清晰度 |

**推荐调试顺序**

1. 先保持基线参数，选连续小段，包含已知真流星、飞机、卫星、固定眩光和没有流星的帧。补全独立标注。
2. 原始候选就没有目标时，检查素材是否缺失、尺寸和天空蒙版，再检查被时序过滤的证据。单独调低工程采用阈值不能恢复一个从未生成的自动框。
3. 暗弱或短轨迹漏检时，固定其他参数，分别比较 pos_thre、模型支持的 objectness_thre 和多尺度设置。候选数量变多时也记录误报、耗时和内存。
4. 同一条亮线有多个框时检查旋转 NMS 和窗口拼接。多尺度可能增加重复框和推理耗时，先用少量照片比较。内存紧张先降低 concurrency。
5. 对于连续移动的飞机或卫星，比较开启、关闭 temporal_filter 后的结果。YOLO26s OBB 的时序判断使用连续观测，pixel_support 提供额外像素支持。pixel_track 的 score 表示受支持的分段比例，不应当作模型概率。固定眩光需要另查同位置复现。
6. 把每轮配置、帧清单、模型、耗时、TP、FP、FN 一并保存。用另一段未参与调参的序列验收。

## 3. 人工审核助手

### 3.1 覆盖全部帧

~~~sh
python launcher.py argo frames --allow-root argo-demo --project night.json --revision REV --issue zero_candidates
python launcher.py argo frames --allow-root argo-demo --project night.json --revision REV --issue failed
python launcher.py argo candidates --allow-root argo-demo --project night.json --revision REV --frame-id f1
python launcher.py argo review --allow-root argo-demo --project night.json --revision REV --margin 0.05
python launcher.py argo review --allow-root argo-demo --project night.json --revision REV --suppressed
~~~

REV 必须取自同一次 status。分页默认 20，范围 1–100。保持 command、revision、group_id、status、margin、suppressed、frame_id 等筛选条件不变，使用 next_cursor 续页。若文件存在状态或工程发生变化，从第一页重查。review.summary 已覆盖整个筛选范围，不能逐页相加。

| frames.issue | 检查目的 |
| --- | --- |
| missing、failed、not_run | 分开处理缺文件、推理失败和未运行 |
| zero_auto、zero_candidates | 区分没有自动候选和连手动框也没有的帧 |
| suppressed、all_rejected | 查被过滤的观测，或候选均未被采用的帧 |
| has_candidates、manual、explicit、redrawn | 定位已有候选、手动框、显式决定与修正框 |
| pending、needs_review、confirmed | 识别待审、需重审、已确认帧 |
| panorama | 单独检查全景素材 |

issue 可能重叠，不要将各筛选项数量相加当作总帧数。status.pending 按帧计数。候选 status 支持 unreviewed、reviewed、needs_review。decision_source 可为 threshold、explicit、manual，显式记录不一定能证明是谁做的决定。

### 3.2 理解复核建议

先查 priority=1 的已确认后发生变化项，再看 2 的阈值附近、重复位置和信息不足项，随后是 3 的普通未决项、4 的受保护决定。decision 是现在的决定，suggestion 仅提供建议。reasons 解释依据，missing 列出缺失信息。

margin 默认 0.05，范围 0–1，仅改变建议的不确定带。假设工程采用阈值为 0.50，分数在 0.45–0.55 含端点时保留人工判断。检测阶段的 pos_thre、工程采用阈值和这里的 margin 分别控制生成候选、当前采用和复核排序。

| 证据 | 建议 | 人还要确认什么 |
| --- | --- | --- |
| 高于不确定带且两侧无同位置自动框 | keep | 对照原图，排除瞬态反光、热像素或短暂灯光 |
| 低于不确定带且前后均有重叠自动框 | reject | 是否有起雾眩光、固定反射或持续余迹 |
| 边界帧、证据缺失、受保护、其他情况 | unsure 或交回人工 | 补证据，不自动转成拒绝 |

上述明确建议需要三帧均成功检测、相邻帧可用且无保护条件。重叠比较原图矩形 IoU 至少 0.5。review_context 提供相关 ID、文件与检测状态。pixels_inspected=false 表示只看了记录，不代表审核助手已看图。

### 3.3 看图与补框

~~~sh
python launcher.py argo preview --allow-root argo-demo --project night.json --revision REV --candidate-id bright --neighbors
python launcher.py argo preview --allow-root argo-demo --project night.json --revision REV --frame-id f3 --region 120 80 150 55 --neighbors
~~~

选择 frame_id 或 candidate_id 之一。候选可带邻帧，指定区域用 frame_id。--mask-overlay 标红地景蒙版排除像素。保存预览需另给 --output-root 和 --save-dir，目标必须是新目录。将 CLI 保存的 manifest.json 交给 box，先恢复到程序返回的 JPEG 原始尺寸。

~~~sh
python launcher.py argo box --request @manifest.json --frame-id f3 --view crop --xywh 19 19 102 13
~~~

原图位置按每轴 origin + 预览坐标 / scale 计算，宽高分别除以对应缩放率。比如原点 (120,80)、缩放率 1 时，上例得到 (139,99,102,13)。如果客户端进一步缩小了图片，不要直接使用屏幕坐标。核对完整原图后才能用于 add 或 redraw。

## 4. 保存决定、修正与撤销

将以下内容存成 review.json，使用新的 REV。只有在用户已确认示例中每一项时才提交。真实照片必须替换演示 ID 和坐标。

~~~json
{
  "schema_version":"1","operation":"meteor_review","mode":"project",
  "project":"night.json","expected_revision":"REV","effect":"project",
  "inputs":{"decisions":{
    "keep":["bright"],"reject":["repeat1"],
    "add":[{"frame_id":"f3","xywh":[139,99,102,13]}],
    "confirm":[]
  }}
}
~~~

| decisions 字段 | 对象与语义 |
| --- | --- |
| keep、reject | 明确保留或排除自动候选，填候选 ID。暂不确定的项不要传 |
| add | frame_id 与原图 xywh。候选列表为空也可补手动框 |
| redraw | candidate_id 与新的 xywh，保留原始检测框记录 |
| move | candidate_id、dx、dy，基于当前有效框平移 |
| clear | 清除自动候选显式决定与改框，恢复阈值判断 |
| delete | 自动候选改成拒绝，手动框被移除。对手动框不能用 reject 代替删除 |
| thresholds | 全局或按 group_id 改采用阈值。指定组和 null 恢复继承，范围 0–1 |
| confirm | 帧 ID，最后对整帧生效，影响该帧所有有效决定 |
| undo_job_id | 单独使用，指定先前成功审核任务的 ID |

同一候选只操作一次。移动或重画自动框保留已有显式决定，原本没有显式决定时会设为保留。阈值不替换显式决定。所有框需为正面积且在图内。以下仅是 decisions 片段，展示字段形状，不能把多个互斥动作一起套到同一候选。

~~~json
{
  "redraw":[{"candidate_id":"C2","xywh":[120,24,18,8]}],
  "move":[{"candidate_id":"C3","dx":-3,"dy":1}],
  "clear":["C4"],"delete":["C5"],
  "thresholds":[{"value":0.55},{"group_id":"G1","value":0.4},{"group_id":"G2","value":null}],
  "confirm":[]
}
~~~

撤销时先查最新 revision，将 inputs.decisions 整体替换为 `{"undo_job_id":"原审核任务编号"}`。仅适用于同一权限范围、同一工程、原任务提交后未再变化且快照仍存在的情况。重新预演并取得新批准，用新 request_id 提交。传统 --apply 不提供该任务撤销快照。

## 5. 预演、提交、任务恢复

以下命令使用演示工程。关闭正在编辑同一工程的 GUI，做好工程和外部资产备份。真实环境只授权精确的目录。

~~~sh
python launcher.py argo plan --allow-root argo-demo --project-root argo-demo --request @review.json
~~~

检查 can_start、writes、changes、estimate、blockers。重点查看 previous_explicit、added_ids、candidate_edits、threshold_edits、frame_edits、needs_review、extraction_changed_frames。提示受影响的提取帧，旧产物尚在也要重新核对。can_start 只表示计划路径条件允许，不代表用户已批准。

~~~sh
python launcher.py argo start --allow-root argo-demo --project-root argo-demo --approve-plan PLAN_ID --plan-id PLAN_ID --request-id review-001 --request @review.json
python launcher.py argo jobs list --allow-root argo-demo --project-root argo-demo
python launcher.py argo jobs events JOB_ID --allow-root argo-demo --project-root argo-demo --cursor 0 --limit 50
python launcher.py argo jobs status JOB_ID --allow-root argo-demo --project-root argo-demo --wait-s 10
~~~

--approve-plan 由可信启动方指定。--plan-id 选择要提交的计划，两处须匹配。新操作用唯一 request_id，断线重试仅在请求和计划都相同时复用。保持读取、产物、工程目录及其顺序和任务存储目录不变。任务记录可通过 ARGO_JOB_DIR 指定，放在受信任位置。

- queued、running、committing、cancelling 继续查。单次等待 0–30 秒，业务请求 timeout_s 为 0–86400 整数秒。jobs events 按 next_cursor 续取。
- succeeded 核对 applied、artifacts、review_changes 和实际文件。工程写入成功后重读 status。独立输出可能成功且 applied=false。
- partial 核对失败项和已保留产物。failed、timed_out、interrupted、cancelled 查看 job_error，核对是否已写入，勿自行清锁。取消用 jobs cancel JOB_ID 并附相同目录参数，随后继续查状态。
- PROJECT_CHANGED、PLAN_STALE 重新读工程和预演，REQUEST_CONFLICT 检查编号是否复用，REVIEW_REQUIRED 核对审核范围，GROUP_REQUIRED 补入实际组 ID，PATH_NOT_ALLOWED 检查授权，MODEL_MISSING 检查模型，BUSY 查现有任务。

## 6. 识别质量评估与成品

用独立标注核对 automatic 和 current 两层结果。把下列 JSON 存为 labels.json。每个键是已成功检测的帧编号，空列表表示人工确认该帧没有目标。没有标注的帧不要传。

~~~json
{"labels":{"f0":[],"f1":[[139,99,102,13]],"f2":[],"f3":[[139,99,102,13]]},"iou":0.5}
~~~

~~~sh
python launcher.py argo evaluate --project night.json --revision REV --request @labels.json --allow-root argo-demo
~~~

每批 1–100 帧，每帧每类不超过 128 框，整批不超过 4096 框。IoU 默认 0.5，一对一匹配。TP 为匹配数、FP 为多报、FN 为漏报。precision = TP/(TP+FP)，recall = TP/(TP+FN)。分母为零时显示为 null。跨批次先累加 TP、FP、FN，再计算比率。detected 统计自动框，reviewed 统计当前保留框，后者可能包含阈值决定。不能用两者差异宣称人工审核已经完成。

审核后按需要设置镜头和相机，组内对齐，多组时检查组间结果，再提取、构图、导出。流星识别与几何求解独立。可选 WCS 默认关闭，九区每区最多 9 颗，可调至 18 颗。工程通过 meteor_settings 配置，组内核对失败时保留原对齐算法。查看 wcs_report，不把求得坐标的帧数当成最终有效帧数。

## 附录 · 操作与命令速查

| 操作名 | 用途 | 输入键（按模式选择） |
| --- | --- | --- |
| `meteor_init` | 新建工程 | images |
| `meteor_status` | 查询工程，用 status 调用 | — |
| `meteor_detection` | 检测流星与时序过滤 | images |
| `meteor_review` | 候选决定、补框、确认与撤销 | decisions |
| `meteor_alignment` | 组内星空对齐 | images |
| `meteor_inter_group` | 组间求解、测光与控制点 | task |
| `meteor_composition` | 构图与图层合成 | foregrounds |
| `meteor_export` | 导出成品 | composition |
| `meteor_extraction` | 提取流星前景 | detections, geometry |
| `meteor_alpha` | 独立前景透明度修正 | foregrounds, edits |
| `meteor_mask` | 天空蒙版 | mask |
| `meteor_settings` | 相机、对齐、构图和导出设置 | settings |
| `meteor_copy` | 另存与合并 | sources, versions |
| `meteor_materials` | 素材与分组管理 | edit |

### 配置字段

下表为 capabilities 返回的其余操作参数。模式和默认值按当前版本列出。工程编辑类操作往往通过 inputs 传递嵌套对象，不能仅查 configs。详细结构见 [JSON 定义](reference/capabilities.json)。

| 操作 | 配置键 | 类型 | 独立默认 | 范围或选项 | 模式 |
| --- | --- | --- | --- | --- | --- |
| meteor_composition | `background` | str | "" | — | artifacts, project |
| meteor_composition | `long_edge` | int | 0 | 0 至 30000 | artifacts, project |
| meteor_export | `output_dtype` | str | "" | — | artifacts, project |
| meteor_export | `develop` | bool | true | — | artifacts, project |
| meteor_export | `separate_layers` | bool | false | — | artifacts, project |
| meteor_export | `jpg_quality` | int | 85 | 1 至 100 | artifacts, project |
| meteor_export | `png_compressing` | int | 7 | 0 至 9 | artifacts, project |
| meteor_export | `long_edge` | int | — | 0 至 30000 | project |
| meteor_export | `output_format` | str | — | ["JPEG", "PNG", "TIFF"] | project |
| meteor_extraction | `min_score` | float | 0.0 | 0 至 1 | artifacts |
| meteor_extraction | `input_transfer` | str | "srgb" | ["srgb", "linear"] | artifacts |
| meteor_alignment | `focal_length_mm` | float | 0.0 | 0 至 — | artifacts |
| meteor_alignment | `crop_factor` | float | 1.0 | — | artifacts |
| meteor_alignment | `lens_type` | str | "auto" | ["auto", "perspective", "fisheye"] | artifacts |
| meteor_alignment | `use_helpers` | bool | true | — | artifacts |
| meteor_alignment | `max_gap_frames` | int | 30 | 1 至 — | artifacts |
| meteor_alignment | `max_gap_seconds` | float | 120.0 | — | artifacts |
| meteor_alignment | `camera_solve_frames` | int | 32 | 2 至 — | artifacts |
| meteor_alignment | `max_nfev` | int | 2000 | 1 至 — | artifacts |
| meteor_alignment | `optimize_focal` | bool | true | — | artifacts |
| meteor_alignment | `optimize_distortion` | bool | true | — | artifacts |
| meteor_alignment | `optimize_principal_point` | bool | true | — | artifacts |
| meteor_alignment | `wcs_mode` | str | "off" | ["off", "header", "offline"] | artifacts |
| meteor_alignment | `wcs_stars_per_region` | int | 9 | 2 至 18 | artifacts |
| meteor_alignment | `wcs_timeout_s` | int | 30 | 1 至 300 | artifacts |
| meteor_alignment | `wcs_solve_frames` | int | 0 | -1 至 256 | artifacts |

### CLI 命令

以下命令均加前缀 `python launcher.py argo`。服务启动另用 `argo mcp`。退出码和参数类型见 [commands 原表](reference/commands.json)。

| 命令 | 参数与选项 |
| --- | --- |
| `commands` | — |
| `capabilities` | `--operation` `--allow-root` `--output-root` `--project-root` `--approve-plan` |
| `evaluate` | `--project` `--revision` `--request` `--allow-root` `--output-root` `--project-root` `--approve-plan` |
| `status` | `--project` `--allow-root` `--output-root` `--project-root` `--approve-plan` |
| `candidates` | `--project` `--revision` `--suppressed` `--frame-id` `--group-id` `--cursor` `--status` `--limit` `--allow-root` `--output-root` `--project-root` `--approve-plan` |
| `review` | `--project` `--revision` `--margin` `--suppressed` `--frame-id` `--group-id` `--cursor` `--status` `--limit` `--allow-root` `--output-root` `--project-root` `--approve-plan` |
| `frames` | `--project` `--revision` `--issue` `--group-id` `--cursor` `--status` `--limit` `--allow-root` `--output-root` `--project-root` `--approve-plan` |
| `preview` | `--project` `--revision` `--save-dir` `--frame-id` `--candidate-id` `--observation-id` `--region` `--mask-overlay` `--neighbors` `--max-edge` `--allow-root` `--output-root` `--project-root` `--approve-plan` |
| `box` | `--request` `--frame-id` `--view` `--xywh` |
| `plan` | `--request` `--allow-root` `--output-root` `--project-root` `--approve-plan` |
| `start` | `--request` `--plan-id` `--request-id` `--allow-root` `--output-root` `--project-root` `--approve-plan` |
| `jobs list` | `--limit` `--allow-root` `--output-root` `--project-root` `--approve-plan` |
| `jobs events` | `job_id` `--cursor` `--limit` `--allow-root` `--output-root` `--project-root` `--approve-plan` |
| `jobs status` | `job_id` `--wait-s` `--allow-root` `--output-root` `--project-root` `--approve-plan` |
| `jobs cancel` | `job_id` `--wait-s` `--allow-root` `--output-root` `--project-root` `--approve-plan` |

[回到入口](README.md) · [MCP 对话示例与权限](MCP.md)

