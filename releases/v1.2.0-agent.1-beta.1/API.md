# HoshinoWeaver 主程序 API 开发指南

适用版本 **v1.2.0-agent.1-beta.1** · [MCP 接入指南](MCP.md) · [源码首页](../../README.md) · [功能参数原表](功能参数.csv)

如果想把一批照片交给脚本处理，先看第 1、2 节。如果要在自己的 Python 程序中集成，接着看第 3、4 节。最后的附录可以按工作流名或参数名搜索。

| 入口 | 适合谁 | 输入和返回 | 运行边界 |
| --- | --- | --- | --- |
| Python 服务层 | 能控制 Python 环境的开发者 | 字典、Request、协程、ServiceError | 进程内调用，随源码版本更新 |
| 命令行 JSON | 任务队列、其他编程语言、本地 Agent | 子进程参数、JSON 文件或标准输入，标准输出返回 JSON | 不依赖 MCP，可与宿主程序分离 |
| MCP | 已能启动本地工具的对话客户端 | 工具名、参数对象、结构化响应和可选图片 | 客户端启动 stdio 子进程，强制目录授权 |

本版没有为这些操作提供 HTTP 地址、API Key 或内置聊天模型。下文的 API 指 [engine.service](../../hoshicore/engine/service.py) 与 [launcher](../../launcher.py) 暴露的本机能力。跨版本集成请固定源码版本，启动时重新读取命令和工作流定义。服务层是项目内部接口，不承诺独立 SDK 的兼容周期。

## 1. 第一次出图

在 [源码运行说明](../../README.md#从源码运行) 所列环境中打开 仓库根目录，确认能看到 launcher.py。建议使用独立虚拟环境。以下所有命令均从这个目录启动。示例只在新建的 demo 目录生成三张 384 × 256 测试图，每张含一个位置不同的亮点。它演示数据传递，不评价真实星轨质量。

~~~sh
python -m pip install -r requirements.txt
python launcher.py doctor
python launcher.py workflows
python launcher.py schema startrail --all
python releases/v1.2.0-agent.1-beta.1/examples/make_demo.py
python launcher.py check --request demo/request.json --allow-root demo --deep
python launcher.py plan --request demo/request.json --allow-root demo
~~~

检查 `ok`、`data.runnable`、`data.outputs`、`data.problems` 和 `warnings`。确认可以写出后，从下面两种方式中任选一种。两种方式共用同一个输出路径，重复执行前请修改 request.json 中的文件名。生成脚本发现 demo 已存在会停止，避免覆盖现有内容。

~~~sh
python launcher.py run --request demo/request.json --allow-root demo
~~~

或运行 [Python 示例](examples/run_api.py)：

~~~sh
python releases/v1.2.0-agent.1-beta.1/examples/run_api.py
~~~

预期得到 `demo/trail.png`。打开图像应能看到三个亮点。样图没有原始相机 EXIF，可能收到新增 Software 标签的警告，仍要核对输出文件和任务状态。单独复制示例脚本时，确保源码根目录在 Python 模块搜索路径中。

<details>
<summary>展开测试素材生成代码，真实素材可直接跳到下一节</summary>

~~~python
import json
from pathlib import Path
import numpy as np
from PIL import Image

root = Path("demo").resolve()
root.mkdir(exist_ok=False)
files = []
for i in range(3):
    pixels = np.full((256, 384, 3), 12, dtype=np.uint8)
    x = 70 + 20*i
    pixels[80:85, x:x+5] = 220
    path = root / f"{i}.png"
    Image.fromarray(pixels).save(path)
    files.append(str(path))
raw = {
    "workflow": "startrail",
    "inputs": {"fnames": files},
    "routes": {"mode": "fifo"},
    "configs": {"output_filename": str(root / "trail.png"), "output_dtype": "uint16"}
}
(root / "request.json").write_text(json.dumps(raw, indent=2), encoding="utf-8")
print(root)
~~~

</details>

## 2. 从素材构建请求

以下是固定机位星空对齐叠加的独立例子。替换所有路径，确保参考图属于输入序列，并预先建立结果目录。真实星空照片需要足够多的共同星点，不要用上面的三个亮点测试配准。

~~~json
{
  "workflow": "aligned_stack",
  "inputs": {"fnames": ["/data/night/a.fits", "/data/night/b.fits"]},
  "routes": {"align_mode": "simple", "stacker": "mean"},
  "configs": {
    "align_mode.simple.align_base": "/data/night/a.fits",
    "wcs_mode": "header",
    "wcs_stars_per_region": 9,
    "output_filename": "/data/results/stack.png"
  }
}
~~~

| 字段 | 说明 | 常见错误 |
| --- | --- | --- |
| workflow | 内置标识符或已注册流程名 | 把界面中文标题当作标识符 |
| inputs | 按流程定义分组的输入文件集合 | 校准流程误用 fnames |
| routes | 选择算法分支，先选路线再查配置 | 把 stacker 写进 configs |
| configs | 当前路线启用的参数，保留数字、布尔、数组类型 | 把含点的完整键拆成嵌套对象，或把 false 写成字符串 |

请求顶层只接受以上四类字段。覆盖、建目录、超时等属于执行选项。不要把返回的整个 plan 当成下一次的请求。CLI 的 `--request -` 可以从标准输入读 JSON。相对路径从启动目录解析，跨进程优先绝对路径。

### 2.1 六个内置工作流

| 标识符 | 用途 | 输入（* 必填） | 路线键 |
| --- | --- | --- | --- |
| `aligned_stack` | 对齐叠加。先对齐星点再叠加成一张低噪声星空图。给出天空遮罩时，地面单独叠加后再合成。 | fnames * | align_mode, stacker, ground_stacker |
| `calibration_stack` | 校准叠加。先用偏置、暗场、平场校准亮场，再叠加成一张图。不对齐星点。 | light_fnames *, bias_fnames, dark_fnames, flat_fnames | bias_stacker, dark_stacker, flat_stacker, main_stacker |
| `norma_bundle_window` | 延时降噪。给延时序列逐帧降噪：每帧与前后若干帧对齐后叠加，输出图片序列或视频。 | fnames * | window_stacker, ground_window_stacker |
| `stack` | 堆栈降噪。把画面不动的序列叠加成一张低噪声图。不对齐星点，星空素材请用 aligned_stack。 | fnames * | stacker |
| `startrail` | 星轨叠加。把固定机位连续拍摄的星空序列叠加成一张星轨图。 | fnames * | mode |
| `timelapse_startrail` | 星轨延时。逐帧输出星轨的生长过程，得到图片序列或视频。 | fnames * | mode |

校准时把亮场、偏置、暗场、平场分别交给 light_fnames、bias_fnames、dark_fnames、flat_fnames。对齐前先核对照片次序、参考帧和镜头参数。联合对齐使用同一相机的一段序列，simple 逐张配准。星轨延时和普通单图输出的目标不同，请根据各自 schema 确认输出字段，避免沿用上一流程的配置。

### 2.2 四种常用输入写法

以下分别是 `inputs.fnames` 的值。精确控制参考帧和顺序时优先显式列举。预检时核对展开后的数量、首尾文件。输出目录应和输入分开，防止下次递归收图时把成品也读进来。

| 目的 | 示例 |
| --- | --- |
| 明确顺序 | `["/data/01.fits","/data/02.fits"]` |
| 扫描目录 | `{"dir":"/data/lights","pattern":"*.ARW","recursive":true,"limit":20}` |
| 通配表达式 | `{"glob":"/data/night/*.NEF"}` |
| 文件清单 | `{"list_file":"/data/selected.txt"}` 或 `"@/data/selected.txt"` |

dir、glob、list_file 三选一。pattern 和 recursive 仅能与 dir 同用。注意文件名大小写。先对小样本预演，再去掉 limit 处理整夜数据。

## 3. Python 调用与返回值

下面是完整的前台执行逻辑。直接从源码目录粘贴运行时使用当前 Python 环境。已有异步事件循环的宿主应直接 `await main()`。

~~~python
import asyncio
import json
from pathlib import Path
import sys
sys.path.insert(0, str(Path.cwd()))  # 从可信的源码根目录运行
from hoshicore.engine import service as api

async def main():
    root = Path("demo").resolve()
    policy = api.PathPolicy.from_environment([str(root)])
    raw = json.loads((root / "request.json").read_text(encoding="utf-8"))
    request = api.build_request(raw, policy, allow_programs=False)
    plan, problems = api.plan_run(request)
    if not plan["runnable"]:
        print(plan["problems"])
        return
    print(plan["outputs"], plan["warnings"])
    result, warnings = await api.execute(
        request, api.RunOptions(timeout_s=120), emit=print
    )
    print(result["outputs"], warnings)

if __name__ == "__main__":
    try:
        asyncio.run(main())
    except api.ServiceError as exc:
        print(exc.to_dict())
        raise
~~~

### 3.1 查询与验证

~~~python
from hoshicore.engine import service as api
schema = api.workflow_schema("aligned_stack", {"align_mode": "simple"},
                             include_advanced=True)
for key, spec in schema["properties"]["configs"]["properties"].items():
    if "wcs" in key:
        print(key, spec.get("default"), spec.get("enum"), spec.get("description"))
~~~

高级查询会展开更多分支，列出的键可能互斥。切换路线后重新查询普通 schema，再用 plan 判断参数是否生效。缺省和显式 null 的含义可能不同，未确定的可选项先省略。

| Python 调用 | 返回值及用途 |
| --- | --- |
| `api.diagnose()` | 环境报告、警告列表。检查依赖和模型 |
| `api.list_workflows()["workflows"]` | 流程列表，包括输入、输出、路线和默认选项 |
| `api.check_inputs(raw["inputs"], policy, workflow=raw["workflow"], deep=True)` | 报告、警告。深查逐帧解码，大批素材耗时更长 |
| `api.build_request(raw, policy, allow_programs=False)` | 解析路径并检查参数，得到 Request。格式或值不合法可立即抛异常 |
| `request.to_json()` | 导出规范化请求。记录实际使用的路径时注意隐私 |
| `api.plan_run(request)` | 计划字典和 ServiceError 列表。计划里的 problems 已转为字典 |
| `await api.execute(request, options, emit=callback, cancel_requested=predicate)` | 成品信息、警告列表。使用同步回调接收进度，用返回布尔值的函数请求取消 |
| `api.render_preview(path, crop=[0,0,128,128], stretch="auto", policy=policy)` | 编码图片字节和元数据。默认 JPEG，不做色彩管理 |
| `api.create_mask(image, output, policy=policy)` | 天空蒙版摘要和警告。先检查模型，使用新的 PNG 路径 |
| `api.edit_mask({"source": path, "actions": [{"op":"invert"}]}, policy)` | 省略 output 时仅计算编辑摘要 |
| `api.list_settings(public=True)` | 读取公开设置，路径会隐藏 |

**路径授权**　Python 的空 PathPolicy 不限制目录。外部调用方应传入非空、确实存在的根目录，并在每次操作复用同一 policy。from_environment 优先用显式目录，否则读取 HNW_ALLOWED_ROOTS。符号链接会按实际路径检查。allow_programs=False 限制请求指定外部程序，不能替代操作系统隔离。传入 execute 前务必先构建受约束的 Request。

## 4. 后台运行和故障恢复

以下代码在第 3 节完成预演后使用，替换前台 execute。start_job 会再做一次预检。后台进程需要能够启动同一源码环境。轮询调用为同步函数，异步宿主可放到工作线程。

~~~python
job = api.start_job(request, api.RunOptions(timeout_s=120), policy)
jid = job["job_id"]
print(jid)
while True:
    state = api.job_status(jid, wait_s=5, policy=policy)
    if state["state"] != "running":
        break
result = state.get("result") or {}
if state["state"] != "succeeded" or not result.get("ok"):
    raise RuntimeError(state)
print(result["data"]["outputs"], result["warnings"])
~~~

| RunOptions | 默认值 | 使用条件 |
| --- | --- | --- |
| preflight | stop | apply 允许可自动修复的预检项，ignore 仅放行代码允许忽略的预检项，不能强行处理不兼容输入 |
| overwrite | false | 已存在目标会阻止执行。优先换新文件名 |
| mkdir | false | 允许创建缺失的目标目录 |
| skip_unreadable | false | 允许跳过坏片，结束后核对实际使用帧数 |
| timeout_s | None | 正的有限秒数，和单次状态查询的等待时间分开 |

overwrite、mkdir、skip_unreadable 必须在 plan_run 和 RunOptions 保持一致。后台查询用 `api.list_jobs(policy=policy)`、`api.job_events(jid, cursor=0, limit=50, policy=policy)`、`api.cancel_job(jid, policy=policy)`。任务记录在用户配置目录下的 jobs 中，历史数量有限，请另存重要结果。

## 5. CLI 集成

~~~sh
python launcher.py commands
python launcher.py schema aligned_stack --all
python launcher.py run --request demo/request.json --allow-root demo --detach
python launcher.py jobs list --allow-root demo
python launcher.py jobs events JOB_ID --cursor 0 --limit 50 --allow-root demo
python launcher.py jobs status JOB_ID --wait 10 --allow-root demo
~~~

替换 JOB_ID。需要停止时使用 `python launcher.py jobs cancel JOB_ID --allow-root demo` 并复查状态。前台可用 `--events` 逐行读取，最后一行是结果。机器读取默认 JSON，日志从标准错误读取，避免开启面向人的 --text。处理进程退出码和返回体两层错误。以下展示响应形状，省略业务数据。

~~~json
{"schema_version":"1","command":"plan","ok":true,"data":{},"warnings":[],"error":null,"next":[]}
~~~

**三次判断**　调用被接受看 ok。计划能否执行看 data.runnable。后台成品可用需 data.state 为 succeeded 且 data.result.ok 为 true，读取 data.result.data.outputs。前台 run 直接读 data.outputs。Python 原生方法通常直接返回业务数据，不套这层结构。

### 5.1 结果质量与错误

- 看 frames.input、skipped 和 skipped_files。联合对齐另看 frames.sky.used、excluded_count、excluded。无法与参考帧建立共同星点的照片可能仍参与地面合成。
- WCS 默认关闭。header 核对已有解，offline 需要本机求解器和星表。九区各取最多 9 颗，可提高到每区 18 颗。预演的 verified=false 不代表失败，运行后看 wcs.verified_frames、fallback、reasons。成图仍用原对齐几何。长序列分段断连修复不需要开启 WCS。
- 收到错误时记录 code、field、message、hint、details。INVALID_VALUE 重新查 schema，PATH_NOT_ALLOWED 核对根目录，BUSY 先查已运行任务，PREFLIGHT_BLOCKED 阅读修复建议。状态 lost 时先检查磁盘和历史，避免重复执行。
- 流星辅助接收现有候选和标注。额外的 CLI 命令 `meteor-box` 可以把预览框换回原图坐标。例子见 [操作指南](../../skills/hoshinoweaver/SKILL.md)。主程序不会替用户提交外部审核工程。

## 附录 A · 结构化命令索引

下表按本版 commands 清单生成。省略通用显示和调试开关，位置参数按名称显示。具体用法运行 `python launcher.py 命令 --help`。MCP 服务启动命令单列于 [MCP 指南](MCP.md)。

| 命令 | 参数与选项 |
| --- | --- |
| `meteor-box` | `--allow-root` `--request` `--frame-id` `--view` `--xywh` |
| `commands` | `--allow-root` |
| `meteor-frames` | `--allow-root` `--request` |
| `meteor-review` | `--allow-root` `--request` `--margin` |
| `meteor-evaluate` | `--allow-root` `--request` |
| `mask-edit` | `--allow-root` `--request` |
| `workflows` | `--allow-root` `--workflow-file` |
| `schema` | `--allow-root` `--workflow-file` `--workflow-sha256` `workflow` `--route` `--all` |
| `check` | `--allow-root` `--workflow-file` `--workflow-sha256` `--request` `--workflow` `--input` `--route` `--config` `--deep` |
| `plan` | `--allow-root` `--workflow-file` `--workflow-sha256` `--request` `--workflow` `--input` `--route` `--config` `--public` `--overwrite` `--mkdir` `--skip-unreadable` |
| `run` | `--allow-root` `--workflow-file` `--workflow-sha256` `--request` `--workflow` `--input` `--route` `--config` `--public` `--overwrite` `--mkdir` `--skip-unreadable` `--preflight` `--timeout` `--events` `--detach` |
| `jobs list` | `--allow-root` `--limit` |
| `jobs events` | `--allow-root` `job_id` `--cursor` `--limit` |
| `jobs status` | `--allow-root` `job_id` `--wait` |
| `jobs cancel` | `--allow-root` `job_id` |
| `preview` | `--allow-root` `image` `--output` `--inline` `--max-edge` `--crop` `--stretch` `--overwrite` |
| `mask` | `--allow-root` `image` `--output` `--threshold` `--invert` `--preview` `--inline` `--overwrite` |
| `settings list` | `--allow-root` `--allow-setting` `--public` |
| `settings set` | `--allow-root` `--allow-setting` `--public` `key` `value` |
| `settings unset` | `--allow-root` `--allow-setting` `--public` `key` |
| `doctor` | `--allow-root` |

## 附录 B · 六个工作流参数速查

按发布版本的参数表逐项展开。每个流程可独立展开。空白以「—」表示，范围按下限至上限列出。默认值以实时 schema 为准，尤其注意路线、启用条件与本机设置。

<details>
<summary>对齐叠加 · aligned_stack · 71 项</summary>

| 分组 | 键 | 含义 | 类型 | 默认 | 选项或范围 | 条件与备注 |
| --- | --- | --- | --- | --- | --- | --- |
| inputs | `fnames` | 图像文件 | #/$defs/images | — | — | 同一场景拍摄的序列。直接对齐逐帧独立配准；联合对齐需整段序列由同一相机拍摄。 |
| routes | `align_mode` | 对齐方式 | string | `"bundle"` | ["simple", "bundle"] | — |
| routes | `stacker` | 天空叠加算法 | string | `"mean"` | ["mean", "sigma_clip", "median", "huber_mean", "max_mix", "max"] | — |
| routes | `ground_stacker` | 地面叠加算法 | string | `"mean"` | ["mean", "sigma_clip", "median", "huber_mean", "max_mix", "max"] | 启用条件 {"key": "enable_ground", "eq": true} |
| configs | `star_detection_mode` | 星点检测策略 | string | `"native_relaxed"` | ["auto", "native_relaxed", "contour"] | 星点检测策略：auto / native_relaxed / contour |
| configs | `star_detection_recovery` | 自动恢复变形星点 | boolean | `true` | — | 自动恢复变形星点 |
| configs | `wcs_mode` | WCS 辅助对齐 | string | `"off"` | ["off", "header", "offline"] | WCS 只辅助识别和核对星点。每对图像仍需验证星点对应关系。几何求解、镜头模型和重采样沿用原流程。缺解或核验失败时回退常规匹配。离线求解需本机星表。 |
| configs | `wcs_stars_per_region` | WCS 每区星点上限 | integer | `9` | 2 至 18 | 启用条件 {"key": "wcs_mode", "neq": "off"}。画面分 3×3 区，每区默认 9 颗，最多 18 颗。每帧最多 81 颗，可调至 162 颗。空缺不跨区补足。 |
| configs | `wcs_timeout_s` | 单帧离线求解时限（秒） | integer | `30` | 1 至 300 | 启用条件 {"key": "wcs_mode", "eq": "offline"}。达到时限时终止本地求解，退回普通星点匹配。 |
| configs | `wcs_solve_frames` | 每组离线求解帧数上限 | integer | `0` | -1 至 256 | 启用条件 {"all": [{"key": "wcs_mode", "eq": "offline"}, {"key": "align_mode", "eq": "bundle"}]}。0 自动选取最多 32 帧，1 至 256 指定上限，-1 尝试所有符合条件的缺解帧，可能非常耗时。已有解不占名额。 |
| configs | `loader_type` | — | string | `"img_file_list"` | — | 加载器类型：img_file_list / img_array，命令行只用前者 |
| configs | `loader_configs` | — | object | `{}` | — | 加载器附加配置 |
| configs | `distortion` | — | ['array', 'null'] | — | — | 手动畸变系数列表 |
| configs | `remap_map_scale` | — | number | `0.5` | — | 重映射网格的分辨率比例，越小越快 |
| configs | `int_weight` | 整数权重 | boolean | `true` | — | 用整数累加权重，精度更好也更快 |
| configs | `mask` | 天空遮罩 | ['string', 'null'] | — | — | 为天空部分施加蒙版，仅允许白色区域参与对齐和叠加。 |
| configs | `enable_ground` | 叠加地面 | boolean | `true` | — | 使用天空遮罩的反向区域叠加地面，并与天空结果重新混合。 |
| configs | `exif_reduce_type` | — | string | `"sum"` | — | EXIF 合并方式，只支持 sum（曝光时间累加） |
| configs | `output_filename` | — | string | — | — | 输出图像路径，扩展名决定格式 |
| configs | `output_dtype` | 输出数据类型 | string | `"uint16"` | ["uint8", "uint16", "uint32", "float32"] | 输出位深（uint8 / uint16 / uint32 / float32，JPG 只能 uint8） |
| configs | `jpg_quality` | JPG 图像质量 | integer | `85` | 1 至 100 | JPG 质量，范围 1～100 |
| configs | `png_compressing` | PNG 压缩级别 | integer | `7` | 1 至 9 | PNG 压缩级别，范围 1～9 |
| configs | `align_mode.simple.align_base` | 对齐基准帧 | string | — | — | 须先选择相符路线。启用条件 {"key": "align_mode", "eq": "simple"}。对齐的参考图像，可来自序列外部。 |
| configs | `align_mode.simple.align_method` | 对齐方式 | string | `"homography"` | ["homography", "distortion"] | 须先选择相符路线。启用条件 {"key": "align_mode", "eq": "simple"}。透视变换速度快，适合已矫正畸变的图像；畸变校正路径更精确，但需要 EXIF 或手动焦距。 |
| configs | `align_mode.simple.camera_setup_mode` | 相机信息 | string | `"auto"` | ["auto", "manual", "separate"] | 须先选择相符路线。启用条件 {"all": [{"key": "align_mode", "eq": "simple"}, {"key": "align_mode.simple.align_method", "eq": "distortion"}]}。优先使用自动读取；仅在 EXIF 不完整或参考帧、输入帧来自不同镜头时手动展开。 |
| configs | `align_mode.simple.same_camera` | — | boolean | `true` | — | 须先选择相符路线。参考帧与输入帧是否同一相机 |
| configs | `align_mode.simple.matching_path` | — | string | `"asterism"` | — | 须先选择相符路线。星点匹配路径，默认 asterism |
| configs | `align_mode.simple.guided_refine` | — | boolean | `false` | — | 须先选择相符路线。畸变校正路径的二次精化 |
| configs | `align_mode.simple.ref_lens_type` | 参考帧镜头类型 | ['string', 'null'] | — | [null, "perspective", "fisheye"] | 须先选择相符路线。启用条件 {"all": [{"key": "align_mode", "eq": "simple"}, {"key": "align_mode.simple.align_method", "eq": "distortion"}, {"key": "align_mode.simple.camera_setup_mode", "eq": "separate"}]}。显式指定参考帧投影模型；留空时尝试从参考帧 EXIF 推断。 |
| configs | `align_mode.simple.src_lens_type` | 输入帧镜头类型 | ['string', 'null'] | — | [null, "perspective", "fisheye"] | 须先选择相符路线。启用条件 {"all": [{"key": "align_mode", "eq": "simple"}, {"key": "align_mode.simple.align_method", "eq": "distortion"}, {"key": "align_mode.simple.camera_setup_mode", "eq": "separate"}]}。显式指定输入帧投影模型；留空时逐帧从 EXIF 推断。 |
| configs | `align_mode.simple.lens_type` | 镜头类型 | ['string', 'null'] | — | [null, "perspective", "fisheye"] | 须先选择相符路线。启用条件 {"all": [{"key": "align_mode.simple.camera_setup_mode", "eq": "manual"}]}。自动时从 EXIF 推断；EXIF 不完整时请明确选择标准镜头或鱼眼。 |
| configs | `align_mode.simple.focal_length_mm` | 镜头焦距（mm） | ['number', 'null'] | — | 1 至 2000 | 须先选择相符路线。启用条件 {"all": [{"key": "align_mode.simple.camera_setup_mode", "eq": "manual"}]}。手动指定模式下使用的实际焦距；该值会覆盖 EXIF 焦距。 |
| configs | `align_mode.simple.crop_factor` | 传感器裁切系数 | number | `1.0` | 0.5 至 4.0 | 须先选择相符路线。启用条件 {"all": [{"key": "align_mode.simple.camera_setup_mode", "eq": "manual"}]}。全画幅为 1.0；等效焦距 = 实际焦距 × 裁切系数。 |
| configs | `align_mode.simple.fallback_focal_equiv_mm` | — | number | `20.0` | — | 须先选择相符路线。没有 EXIF 焦距时使用的 35mm 等效焦距 |
| configs | `align_mode.simple.allow_large_principal_point_offset` | 中心偏移 | boolean | `false` | — | 须先选择相符路线。允许共享光心在每个图像轴上最多偏移 50%；关闭时默认限制为 5%。仅在已知裁切或明显偏心时开启。 |
| configs | `align_mode.bundle.reference_frame_index` | 参考帧序号 | ['integer', 'null'] | — | 0 至 不限 | 须先选择相符路线。启用条件 {"key": "align_mode", "eq": "bundle"}。指定从 0 开始计数，序列内部的帧号；所有图像将重映射到该帧。 |
| configs | `align_mode.bundle.camera_setup_mode` | 焦距信息 | string | `"auto"` | ["auto", "manual"] | 须先选择相符路线。读取 EXIF 时，信息不完整则使用默认等效焦距；手动指定会覆盖 EXIF 焦距。 |
| configs | `align_mode.bundle.lens_type` | 镜头类型 | ['string', 'null'] | — | [null, "perspective", "fisheye"] | 须先选择相符路线。自动时从 EXIF 推断；EXIF 不完整时请明确选择标准镜头或鱼眼。 |
| configs | `align_mode.bundle.focal_length_mm` | 镜头焦距（mm） | ['number', 'null'] | — | 1 至 2000 | 须先选择相符路线。启用条件 {"all": [{"key": "align_mode.bundle.camera_setup_mode", "eq": "manual"}]}。手动指定模式下使用的实际焦距；该值会覆盖 EXIF 焦距。 |
| configs | `align_mode.bundle.crop_factor` | 传感器裁切系数 | number | `1.0` | 0.5 至 4.0 | 须先选择相符路线。启用条件 {"all": [{"key": "align_mode.bundle.camera_setup_mode", "eq": "manual"}]}。全画幅为 1.0；等效焦距 = 实际焦距 × 裁切系数。 |
| configs | `align_mode.bundle.optimize_focal` | 联合优化焦距 | boolean | `true` | — | 须先选择相符路线。启用条件 {"key": "align_mode", "eq": "bundle"}。使用全序列匹配共同优化共享焦距。 |
| configs | `align_mode.bundle.optimize_distortion` | 联合优化畸变 | boolean | `true` | — | 须先选择相符路线。启用条件 {"key": "align_mode", "eq": "bundle"}。使用全序列匹配共同优化共享畸变；需要足够的边缘星点覆盖。 |
| configs | `align_mode.bundle.optimize_principal_point` | 联合优化主点 | boolean | `true` | — | 须先选择相符路线。仅在主点存在明确系统偏差时启用，会提高可观测性要求。 |
| configs | `align_mode.bundle.pair_offsets` | — | array | `[1, 2, 4]` | — | 须先选择相符路线。联合对齐时配对的帧间隔 |
| configs | `align_mode.bundle.max_pairs_per_edge` | — | integer | `128` | — | 须先选择相符路线。每对帧最多使用的星点对数 |
| configs | `align_mode.bundle.edge_topology` | 建边拓扑 | string | `"multiscale"` | ["dense", "multiscale"] | 须先选择相符路线。稠密：为 pair_offsets 中每个间隔连接全部符合位置的帧对，边数随间隔数线性增长。多尺度：稀疏交错起点的多尺度拓扑，边数恒定在约 2 倍帧数附近，帧数较多时求解显著更快，但长距离约束更稀疏。 |
| configs | `align_mode.bundle.max_pair_offset` | — | ['integer', 'null'] | — | — | 须先选择相符路线。最大配对帧间隔 |
| configs | `align_mode.bundle.fallback_focal_equiv_mm` | — | number | `20.0` | — | 须先选择相符路线。没有 EXIF 焦距时使用的 35mm 等效焦距 |
| configs | `align_mode.bundle.allow_large_principal_point_offset` | 中心偏移 | boolean | `false` | — | 须先选择相符路线。允许共享光心在每个图像轴上最多偏移 50%；关闭时默认限制为 5%。仅在已知裁切或明显偏心时开启。 |
| configs | `stacker.sigma_clip.rej_high` | 亮像素排异阈值 (σ) | number | `3.0` | 0 至 5.0 | 须先选择相符路线。排除偏亮像素的激进程度。值越小排除越多。推荐 2.5–3.5 |
| configs | `stacker.sigma_clip.rej_low` | 暗像素排异阈值 (σ) | number | `3.0` | 0 至 5.0 | 须先选择相符路线。排除偏暗像素的激进程度。值越小排除越多。推荐 2.5–3.5 |
| configs | `stacker.sigma_clip.max_iter` | 最大迭代次数 | integer | `5` | 1 至 10 | 须先选择相符路线。迭代剔除的最大轮数。越多越精确但越慢，通常 3–5 次即可 |
| configs | `stacker.huber_mean.huber_c` | Huber 常数 c | number | `1.345` | 0.1 至 5.0 | 须先选择相符路线。越小对异常像素抑制越强，越大越接近普通均值。推荐 1.0–2.0 |
| configs | `stacker.max_mix.rej_high` | 亮像素排异阈值 (σ) | number | `3.0` | 0 至 5.0 | 须先选择相符路线。估算背景时排除偏亮像素的激进程度。值越小排除越多。推荐 2.5–3.5 |
| configs | `stacker.max_mix.rej_low` | 暗像素排异阈值 (σ) | number | `3.0` | 0 至 5.0 | 须先选择相符路线。估算背景时排除偏暗像素的激进程度。值越小排除越多。推荐 2.5–3.5 |
| configs | `stacker.max_mix.max_iter` | 最大迭代次数 | integer | `5` | 1 至 10 | 须先选择相符路线。估算背景时迭代剔除的最大轮数。越多越精确但越慢，通常 3–5 次即可 |
| configs | `stacker.max_mix.minus_only` | 还原均值亮度 | boolean | `true` | — | 须先选择相符路线。开启后将图像亮度降至均值水平，提升对比度。关闭则仅消除不均匀 |
| configs | `ground_stacker.sigma_clip.rej_high` | 亮像素排异阈值 (σ) | number | `3.0` | 0 至 5.0 | 须先选择相符路线。排除偏亮像素的激进程度。值越小排除越多。推荐 2.5–3.5 |
| configs | `ground_stacker.sigma_clip.rej_low` | 暗像素排异阈值 (σ) | number | `3.0` | 0 至 5.0 | 须先选择相符路线。排除偏暗像素的激进程度。值越小排除越多。推荐 2.5–3.5 |
| configs | `ground_stacker.sigma_clip.max_iter` | 最大迭代次数 | integer | `5` | 1 至 10 | 须先选择相符路线。迭代剔除的最大轮数。越多越精确但越慢，通常 3–5 次即可 |
| configs | `ground_stacker.huber_mean.huber_c` | Huber 常数 c | number | `1.345` | 0.1 至 5.0 | 须先选择相符路线。越小对异常像素抑制越强，越大越接近普通均值。推荐 1.0–2.0 |
| configs | `ground_stacker.max_mix.rej_high` | 亮像素排异阈值 (σ) | number | `3.0` | 0 至 5.0 | 须先选择相符路线。估算背景时排除偏亮像素的激进程度。值越小排除越多。推荐 2.5–3.5 |
| configs | `ground_stacker.max_mix.rej_low` | 暗像素排异阈值 (σ) | number | `3.0` | 0 至 5.0 | 须先选择相符路线。估算背景时排除偏暗像素的激进程度。值越小排除越多。推荐 2.5–3.5 |
| configs | `ground_stacker.max_mix.max_iter` | 最大迭代次数 | integer | `5` | 1 至 10 | 须先选择相符路线。估算背景时迭代剔除的最大轮数。越多越精确但越慢，通常 3–5 次即可 |
| configs | `ground_stacker.max_mix.minus_only` | 还原均值亮度 | boolean | `true` | — | 须先选择相符路线。开启后将图像亮度降至均值水平，提升对比度。关闭则仅消除不均匀 |
| configs | `buffer_mode` | 中间帧缓冲模式 | ['string', 'null'] | `"memory"` | ["memory", "disk"] | memory=内存缓冲，disk=磁盘缓冲 |
| configs | `temp_path` | 临时文件目录 | ['string', 'null'] | — | — | 磁盘缓冲的临时文件存放路径，留空使用系统默认 (tempfile.gettempdir()) |
| configs | `runtime_planner` | 自动规划分块大小 | ['boolean', 'null'] | `true` | — | 根据可用内存、输入尺寸、帧数和算法内存模型自动设置 chunk_rows |
| configs | `ffmpeg_path` | FFmpeg 可执行文件 | ['string', 'null'] | — | — | 执行程序路径仅限 CLI 或本地受信设置。用于导出 MP4 视频。留空时自动查找 external/ffmpeg.exe 和 PATH |
| configs | `photoshop_path` | Photoshop 程序路径 | ['string', 'null'] | — | — | 执行程序路径仅限 CLI 或本地受信设置。实验性 RAW 后端使用的 Windows Photoshop.exe 或 macOS Photoshop.app；仅在读取 RAW 时检查。 |
| configs | `loader_configs.on_read_error` | — | "string" | — | ["skip", "error"] | — |

</details>

<details>
<summary>校准叠加 · calibration_stack · 30 项</summary>

| 分组 | 键 | 含义 | 类型 | 默认 | 选项或范围 | 条件与备注 |
| --- | --- | --- | --- | --- | --- | --- |
| inputs | `light_fnames` | 亮场文件 (Light) | #/$defs/images | — | — | 待叠加的拍摄原片 |
| inputs | `bias_fnames` | 偏置场文件 (Bias) | #/$defs/images | — | — | 用于减去传感器读出噪声。需多张，可选 |
| inputs | `dark_fnames` | 暗场文件 (Dark) | #/$defs/images | — | — | 用于减去暗电流和热噪声。需多张，可选 |
| inputs | `flat_fnames` | 平场文件 (Flat) | #/$defs/images | — | — | 用于校正暗角和镜头灰尘。需多张，可选 |
| routes | `bias_stacker` | 偏置场来源 | string | `"none"` | ["none", "master", "mean", "median"] | — |
| routes | `dark_stacker` | 暗场来源 | string | `"none"` | ["none", "master", "mean", "median"] | — |
| routes | `flat_stacker` | 平场来源 | string | `"none"` | ["none", "master", "mean", "median"] | — |
| routes | `main_stacker` | 叠加算法 | string | `"mean"` | ["mean", "median", "sigma_clip", "huber_mean"] | — |
| configs | `loader_type` | — | string | `"img_file_list"` | — | 加载器类型：img_file_list / img_array，命令行只用前者 |
| configs | `loader_configs` | — | object | `{}` | — | 加载器附加配置 |
| configs | `int_weight` | 整数累加 | boolean | `true` | — | 使用整数累加器，更快且更省内存。推荐保持开启 |
| configs | `enable_exif` | 写入 EXIF | boolean | `true` | — | 在输出文件中保留拍摄参数。关闭后输出不含 EXIF 信息 |
| configs | `exif_reduce_type` | — | string | `"sum"` | — | EXIF 合并方式，只支持 sum（曝光时间累加） |
| configs | `output_filename` | — | string | — | — | 输出图像路径，扩展名决定格式 |
| configs | `output_dtype` | 输出数据类型 | string | `"uint16"` | ["uint8", "uint16", "uint32", "float32"] | 输出位深（uint8 / uint16 / uint32 / float32，JPG 只能 uint8） |
| configs | `jpg_quality` | JPG 图像质量 | integer | `85` | 1 至 100 | JPG 质量，范围 1～100 |
| configs | `png_compressing` | PNG 压缩级别 | integer | `7` | 1 至 9 | PNG 压缩级别，范围 1～9 |
| configs | `bias_master_path` | Bias 主帧路径 | ['string', 'null'] | — | — | 启用条件 {"key": "bias_stacker", "eq": "master"}。选择已有主帧时，指定其文件路径 |
| configs | `dark_master_path` | Dark 主帧路径 | ['string', 'null'] | — | — | 启用条件 {"key": "dark_stacker", "eq": "master"}。选择已有主帧时，指定其文件路径 |
| configs | `flat_master_path` | Flat 主帧路径 | ['string', 'null'] | — | — | 启用条件 {"key": "flat_stacker", "eq": "master"}。选择已有主帧时，指定其文件路径 |
| configs | `main_stacker.sigma_clip.rej_high` | 亮像素排异阈值 (σ) | number | `3.0` | 0 至 5.0 | 须先选择相符路线。排除偏亮像素的激进程度。值越小排除越多。推荐 2.5–3.5 |
| configs | `main_stacker.sigma_clip.rej_low` | 暗像素排异阈值 (σ) | number | `3.0` | 0 至 5.0 | 须先选择相符路线。排除偏暗像素的激进程度。值越小排除越多。推荐 2.5–3.5 |
| configs | `main_stacker.sigma_clip.max_iter` | 最大迭代次数 | integer | `5` | 1 至 20 | 须先选择相符路线。迭代剔除的最大轮数。越多越精确但越慢，通常 3–5 次即可 |
| configs | `main_stacker.huber_mean.huber_c` | Huber 常数 c | number | `1.345` | 0.1 至 5.0 | 须先选择相符路线。越小对异常像素抑制越强，越大越接近普通均值。推荐 1.0–2.0 |
| configs | `buffer_mode` | 中间帧缓冲模式 | ['string', 'null'] | `"memory"` | ["memory", "disk"] | memory=内存缓冲，disk=磁盘缓冲 |
| configs | `temp_path` | 临时文件目录 | ['string', 'null'] | — | — | 磁盘缓冲的临时文件存放路径，留空使用系统默认 (tempfile.gettempdir()) |
| configs | `runtime_planner` | 自动规划分块大小 | ['boolean', 'null'] | `true` | — | 根据可用内存、输入尺寸、帧数和算法内存模型自动设置 chunk_rows |
| configs | `ffmpeg_path` | FFmpeg 可执行文件 | ['string', 'null'] | — | — | 执行程序路径仅限 CLI 或本地受信设置。用于导出 MP4 视频。留空时自动查找 external/ffmpeg.exe 和 PATH |
| configs | `photoshop_path` | Photoshop 程序路径 | ['string', 'null'] | — | — | 执行程序路径仅限 CLI 或本地受信设置。实验性 RAW 后端使用的 Windows Photoshop.exe 或 macOS Photoshop.app；仅在读取 RAW 时检查。 |
| configs | `loader_configs.on_read_error` | — | "string" | — | ["skip", "error"] | — |

</details>

<details>
<summary>延时降噪 · norma_bundle_window · 70 项</summary>

| 分组 | 键 | 含义 | 类型 | 默认 | 选项或范围 | 条件与备注 |
| --- | --- | --- | --- | --- | --- | --- |
| inputs | `fnames` | 图像文件 | #/$defs/images | — | — | 同一相机拍摄的延时序列。Norma 联合求解全序列，再以各中心帧为参考执行滑窗对齐与叠加。 |
| routes | `window_stacker` | 星空叠加算法 | string | `"mean"` | ["mean", "max", "median", "sigma_clip"] | — |
| routes | `ground_window_stacker` | 地景叠加算法 | string | `"mean"` | ["mean", "max", "median", "sigma_clip"] | 启用条件 {"all": [{"key": "enable_ground", "eq": true}]} |
| configs | `star_detection_mode` | 星点检测策略 | string | `"native_relaxed"` | ["auto", "native_relaxed", "contour"] | 星点检测策略：auto / native_relaxed / contour |
| configs | `star_detection_recovery` | 自动恢复变形星点 | boolean | `true` | — | 自动恢复变形星点 |
| configs | `wcs_mode` | WCS 辅助对齐 | string | `"off"` | ["off", "header", "offline"] | WCS 只辅助识别和核对星点。每对图像仍需验证星点对应关系。几何求解、镜头模型和重采样沿用原流程。缺解或核验失败时回退常规匹配。离线求解需本机星表。 |
| configs | `wcs_stars_per_region` | WCS 每区星点上限 | integer | `9` | 2 至 18 | 启用条件 {"key": "wcs_mode", "neq": "off"}。画面分 3×3 区，每区默认 9 颗，最多 18 颗。每帧最多 81 颗，可调至 162 颗。空缺不跨区补足。 |
| configs | `wcs_timeout_s` | 单帧离线求解时限（秒） | integer | `30` | 1 至 300 | 启用条件 {"key": "wcs_mode", "eq": "offline"}。达到时限时终止本地求解，退回普通星点匹配。 |
| configs | `wcs_solve_frames` | 每组离线求解帧数上限 | integer | `0` | -1 至 256 | 启用条件 {"key": "wcs_mode", "eq": "offline"}。0 自动选取最多 32 帧，1 至 256 指定上限，-1 尝试所有符合条件的缺解帧，可能非常耗时。已有解不占名额。 |
| configs | `loader_type` | — | string | `"img_file_list"` | — | 加载器类型：img_file_list / img_array，命令行只用前者 |
| configs | `loader_configs` | — | object | `{}` | — | 加载器附加配置 |
| configs | `reference_frame_index` | BA 参考帧序号 | ['integer', 'null'] | — | — | 从 0 开始计数，仅定义全局 BA 坐标系；每张输出仍以其窗口中心帧为重映射参考。 |
| configs | `camera_setup_mode` | 焦距信息 | string | `"auto"` | ["auto", "manual"] | 读取 EXIF 时，信息不完整则使用默认等效焦距；手动指定会覆盖 EXIF 焦距。 |
| configs | `lens_type` | 镜头类型 | ['string', 'null'] | — | [null, "perspective", "fisheye"] | 自动时从 EXIF 推断；EXIF 不完整时请明确选择标准镜头或鱼眼。 |
| configs | `distortion` | — | ['array', 'null'] | — | — | 手动畸变系数列表 |
| configs | `focal_length_mm` | 镜头焦距（mm） | ['number', 'null'] | — | 1 至 2000 | 启用条件 {"all": [{"key": "camera_setup_mode", "eq": "manual"}]}。手动指定模式下使用的实际焦距；该值会覆盖 EXIF 焦距。 |
| configs | `crop_factor` | 传感器裁切系数 | number | `1.0` | 0.5 至 4.0 | 启用条件 {"all": [{"key": "camera_setup_mode", "eq": "manual"}]}。全画幅为 1.0；等效焦距 = 实际焦距 × 裁切系数。 |
| configs | `fallback_focal_equiv_mm` | — | number | `20.0` | — | 没有 EXIF 焦距时使用的 35mm 等效焦距 |
| configs | `optimize_focal` | 联合优化焦距 | boolean | `true` | — | 使用全序列匹配共同优化共享焦距。 |
| configs | `optimize_distortion` | 联合优化畸变 | boolean | `true` | — | 使用全序列匹配共同优化共享畸变；需要足够的边缘星点覆盖。 |
| configs | `optimize_principal_point` | 联合优化主点 | ['boolean', 'null'] | — | — | 仅在主点存在明确系统偏差时启用，会提高可观测性要求。 |
| configs | `allow_large_principal_point_offset` | 中心偏移 | boolean | `false` | — | 允许共享光心在每个图像轴上最多偏移 50%；关闭时默认限制为 5%。仅在已知裁切或明显偏心时开启。 |
| configs | `pair_offsets` | — | array | `[1, 2, 4]` | — | 联合对齐时配对的帧间隔 |
| configs | `max_pairs_per_edge` | — | integer | `128` | — | 每对帧最多使用的星点对数 |
| configs | `edge_topology` | 建边拓扑 | string | `"multiscale"` | ["dense", "multiscale"] | 稠密：为 pair_offsets 中每个间隔连接全部符合位置的帧对，边数随间隔数线性增长。多尺度：稀疏交错起点的多尺度拓扑，边数恒定在约 2 倍帧数附近，帧数较多时求解显著更快，但长距离约束更稀疏。 |
| configs | `max_pair_offset` | — | ['integer', 'null'] | — | — | 最大配对帧间隔 |
| configs | `max_nfev` | — | integer | `2000` | — | 优化器最大求值次数 |
| configs | `random_seed` | — | integer | `0` | — | 随机种子 |
| configs | `window_size` | 星空窗口大小 | integer | `5` | 1 至 31 | 每张输出参与叠加的最大帧数，必须为正奇数；序列两端会自动缩小窗口。 |
| configs | `min_contributors` | 最少贡献帧数 | integer | `1` | 1 至 31 | 统计包含中心主帧；有效对齐帧少于该值时跳过对应中心帧。设为 1 时，即使邻帧均对齐失败也会仅使用主帧。 |
| configs | `ground_window_size` | 地景窗口大小 | integer | `5` | 1 至 31 | 启用条件 {"all": [{"key": "enable_ground", "eq": true}]}。地景不做几何变换，以当前帧为中心使用独立的滑动窗口。 |
| configs | `ground_min_contributors` | — | integer | `1` | — | 地景窗口最少贡献帧数 |
| configs | `remap_map_scale` | Remap 映射分辨率 | number | `0.5` | 0.1 至 1.0 | 较低值减少映射构建开销；1.0 使用完整分辨率。 |
| configs | `mask` | 天空蒙版 | ['string', 'null'] | — | — | 白色使用天空对齐结果，黑色使用未变换的地景窗口结果。 |
| configs | `enable_ground` | 启用地景窗口 | boolean | `true` | — | — |
| configs | `enable_sequence_export` | — | boolean | `true` | — | 是否导出图片序列 |
| configs | `enable_video_export` | — | boolean | `false` | — | 是否导出视频 |
| configs | `video_output_filename` | — | ['string', 'null'] | — | — | 视频输出路径；开启视频导出时必填 |
| configs | `video_codec` | 编码方式 | string | `"h264"` | ["h264", "raw_rgb"] | — |
| configs | `ffmpeg_path` | FFmpeg 可执行文件 | ['string', 'null'] | — | — | 执行程序路径仅限 CLI 或本地受信设置。FFmpeg 程序路径 |
| configs | `video_fps` | 视频帧率 | number | `25.0` | 0.1 至 240 | — |
| configs | `video_width` | 目标宽度 | integer | `0` | 0 至 32768 | 0 表示自动；同时指定宽高时按边界等比例缩放。H.264 按色度采样要求调整为偶数。 |
| configs | `video_height` | 目标高度 | integer | `0` | 0 至 32768 | 0 表示自动；宽高均为 0 时使用原始尺寸。 |
| configs | `video_chroma` | 色度采样 | string | `"420"` | ["420", "422", "444"] | — |
| configs | `video_rate_control` | 质量控制 | string | `"crf"` | ["crf", "bitrate"] | — |
| configs | `video_crf` | CRF | number | `18.0` | 0 至 51 | 启用条件 {"key": "video_rate_control", "eq": "crf"}。数值越小质量越高；默认 18。 |
| configs | `video_bitrate_kbps` | 码率（kbps） | integer | `12000` | 1 至 1000000 | 启用条件 {"key": "video_rate_control", "eq": "bitrate"} |
| configs | `video_preset` | 编码速度 | string | `"medium"` | ["ultrafast", "superfast", "veryfast", "faster", "fast", "medium", "slow", "slower", "veryslow"] | — |
| configs | `video_color_range` | 数值范围 | string | `"limited"` | ["limited", "full"] | — |
| configs | `video_input_color` | 输入色彩 | string | `"auto"` | ["auto", "srgb", "linear_srgb", "bt709", "rawpy_prophoto"] | 输入图像的色彩空间。如果图像缺少ICC或不使用色彩配置文件的色彩空间，须在此处指定输入色彩。输出固定为 Rec.709。 |
| configs | `output_dir` | — | ['string', 'null'] | — | — | 序列输出目录；开启序列导出时必填，目录不存在会自动创建 |
| configs | `output_template` | — | string | `"frame_{index:05d}.png"` | — | 序列文件名模板，支持 {index}、{frame_index}；没有占位符就自动加序号 |
| configs | `output_dtype` | 输出数据类型 | string | `"uint16"` | ["uint8", "uint16", "uint32"] | 输出位深（uint8 / uint16 / uint32 / float32，JPG 只能 uint8） |
| configs | `jpg_quality` | JPG 图像质量 | integer | `85` | 1 至 100 | JPG 质量，范围 1～100 |
| configs | `png_compressing` | PNG 压缩级别 | integer | `7` | 1 至 9 | PNG 压缩级别，范围 1～9 |
| configs | `enable_star_shrink` | 缩星 | boolean | `false` | — | 缩小星点，使轨迹更稀疏。 |
| configs | `star_shrink_mode` | 缩星力度 | string | `"moderate"` | ["light", "moderate", "strong", "aggressive", "removal"] | 启用条件 {"key": "enable_star_shrink", "eq": true} |
| configs | `enable_frame_rotation_export_save` | — | boolean | `false` | — | 是否把逐帧旋转诊断写成 JSON |
| configs | `frame_rotations_output_path` | — | ['string', 'null'] | — | — | 旋转诊断 JSON 的路径 |
| configs | `window_stacker.sigma_clip.rej_high` | 亮像素排异阈值（σ） | number | `3.0` | 0 至 5.0 | 须先选择相符路线。值越小，越积极排除偏亮异常值。 |
| configs | `window_stacker.sigma_clip.rej_low` | 暗像素排异阈值（σ） | number | `3.0` | 0 至 5.0 | 须先选择相符路线。值越小，越积极排除偏暗异常值。 |
| configs | `window_stacker.sigma_clip.max_iter` | 最大迭代次数 | integer | `5` | 1 至 10 | 须先选择相符路线。异常值剔除的最大迭代轮数，通常 3–5 次即可。 |
| configs | `ground_window_stacker.sigma_clip.rej_high` | 亮像素排异阈值（σ） | number | `3.0` | 0 至 5.0 | 须先选择相符路线。值越小，越积极排除偏亮异常值。 |
| configs | `ground_window_stacker.sigma_clip.rej_low` | 暗像素排异阈值（σ） | number | `3.0` | 0 至 5.0 | 须先选择相符路线。值越小，越积极排除偏暗异常值。 |
| configs | `ground_window_stacker.sigma_clip.max_iter` | 最大迭代次数 | integer | `5` | 1 至 10 | 须先选择相符路线。异常值剔除的最大迭代轮数，通常 3–5 次即可。 |
| configs | `buffer_mode` | 中间帧缓冲模式 | ['string', 'null'] | `"memory"` | ["memory", "disk"] | memory=内存缓冲，disk=磁盘缓冲 |
| configs | `temp_path` | 临时文件目录 | ['string', 'null'] | — | — | 磁盘缓冲的临时文件存放路径，留空使用系统默认 (tempfile.gettempdir()) |
| configs | `runtime_planner` | 自动规划分块大小 | ['boolean', 'null'] | `true` | — | 根据可用内存、输入尺寸、帧数和算法内存模型自动设置 chunk_rows |
| configs | `photoshop_path` | Photoshop 程序路径 | ['string', 'null'] | — | — | 执行程序路径仅限 CLI 或本地受信设置。实验性 RAW 后端使用的 Windows Photoshop.exe 或 macOS Photoshop.app；仅在读取 RAW 时检查。 |
| configs | `loader_configs.on_read_error` | — | "string" | — | ["skip", "error"] | — |

</details>

<details>
<summary>堆栈降噪 · stack · 22 项</summary>

| 分组 | 键 | 含义 | 类型 | 默认 | 选项或范围 | 条件与备注 |
| --- | --- | --- | --- | --- | --- | --- |
| inputs | `fnames` | 图像文件 | #/$defs/images | — | — | — |
| routes | `stacker` | 叠加算法 | string | `"mean"` | ["mean", "sigma_clip", "median", "huber_mean"] | — |
| configs | `raw_backend` | RAW 解码方式 | string | `"native"` | ["native", "photoshop"] | 仅影响 RAW；JPEG/TIFF/PNG 等仍使用内置读取器。 |
| configs | `photoshop_path` | Photoshop 程序路径 | ['string', 'null'] | — | — | 执行程序路径仅限 CLI 或本地受信设置。Photoshop 程序路径 |
| configs | `int_weight` | 整数权重 | boolean | `true` | — | 用整数累加权重，精度更好也更快 |
| configs | `enable_exif` | 写入 EXIF | boolean | `true` | — | 在输出文件中保留拍摄参数。关闭后输出不含 EXIF 信息 |
| configs | `exif_reduce_type` | — | string | `"sum"` | — | EXIF 合并方式，只支持 sum（曝光时间累加） |
| configs | `output_filename` | — | string | — | — | 输出图像路径，扩展名决定格式 |
| configs | `output_dtype` | 输出数据类型 | string | `"uint16"` | ["uint8", "uint16", "uint32", "float32"] | 输出位深（uint8 / uint16 / uint32 / float32，JPG 只能 uint8） |
| configs | `jpg_quality` | JPG 图像质量 | integer | `85` | 1 至 100 | JPG 质量，范围 1～100 |
| configs | `png_compressing` | PNG 压缩级别 | integer | `7` | 1 至 9 | PNG 压缩级别，范围 1～9 |
| configs | `loader_type` | — | string | `"img_file_list"` | — | 加载器类型：img_file_list / img_array，命令行只用前者 |
| configs | `loader_configs` | — | object | `{}` | — | 加载器附加配置 |
| configs | `stacker.sigma_clip.rej_high` | 亮像素排异阈值 (σ) | number | `3.0` | 0 至 5.0 | 须先选择相符路线。排除偏亮像素的激进程度。值越小排除越多。推荐 2.5–3.5 |
| configs | `stacker.sigma_clip.rej_low` | 暗像素排异阈值 (σ) | number | `3.0` | 0 至 5.0 | 须先选择相符路线。排除偏暗像素的激进程度。值越小排除越多。推荐 2.5–3.5 |
| configs | `stacker.sigma_clip.max_iter` | 最大迭代次数 | integer | `5` | 1 至 10 | 须先选择相符路线。迭代剔除的最大轮数。越多越精确但越慢，通常 3–5 次即可 |
| configs | `stacker.huber_mean.huber_c` | Huber 常数 c | number | `1.345` | 0.1 至 5.0 | 须先选择相符路线。越小对异常像素抑制越强，越大越接近普通均值。推荐 1.0–2.0 |
| configs | `buffer_mode` | 中间帧缓冲模式 | ['string', 'null'] | `"memory"` | ["memory", "disk"] | memory=内存缓冲，disk=磁盘缓冲 |
| configs | `temp_path` | 临时文件目录 | ['string', 'null'] | — | — | 磁盘缓冲的临时文件存放路径，留空使用系统默认 (tempfile.gettempdir()) |
| configs | `runtime_planner` | 自动规划分块大小 | ['boolean', 'null'] | `true` | — | 根据可用内存、输入尺寸、帧数和算法内存模型自动设置 chunk_rows |
| configs | `ffmpeg_path` | FFmpeg 可执行文件 | ['string', 'null'] | — | — | 执行程序路径仅限 CLI 或本地受信设置。用于导出 MP4 视频。留空时自动查找 external/ffmpeg.exe 和 PATH |
| configs | `loader_configs.on_read_error` | — | "string" | — | ["skip", "error"] | — |

</details>

<details>
<summary>星轨叠加 · startrail · 34 项</summary>

| 分组 | 键 | 含义 | 类型 | 默认 | 选项或范围 | 条件与备注 |
| --- | --- | --- | --- | --- | --- | --- |
| inputs | `fnames` | 图像文件 | #/$defs/images | — | — | — |
| routes | `mode` | 星轨模式 | string | `"fifo"` | ["fifo", "mix"] | — |
| configs | `raw_backend` | RAW 解码方式 | string | `"native"` | ["native", "photoshop"] | 仅影响 RAW；JPEG/TIFF/PNG 等仍使用内置读取器。 |
| configs | `photoshop_path` | Photoshop 程序路径 | ['string', 'null'] | — | — | 执行程序路径仅限 CLI 或本地受信设置。Photoshop 程序路径 |
| configs | `fin` | 渐入 | number | `0` | 0 至 1.0 | 轨迹起始处的淡入比例，0 表示不淡入。 |
| configs | `fout` | 渐出 | number | `0` | 0 至 1.0 | 轨迹末尾的淡出比例，0 表示不淡出。 |
| configs | `enable_star_shrink` | 缩星 | boolean | `false` | — | 缩小星点，使轨迹更稀疏。适用于星点密集的原始图像。 |
| configs | `star_shrink_mode` | 缩星力度 | string | `"moderate"` | ["light", "moderate", "strong", "aggressive", "removal"] | 启用条件 {"key": "enable_star_shrink", "eq": true}。力度越高星点越小。 |
| configs | `enable_satellite_clean` | 去卫星线 | boolean | `false` | — | 去除卫星/飞机轨迹。 |
| configs | `sat_window_size` | 去卫星窗口大小 | integer | `3` | 3 至 9 | 启用条件 {"key": "enable_satellite_clean", "eq": true}。检测窗口帧数。越大去除越彻底，但可能会增大时间开销。推荐设置为 3。 |
| configs | `sat_camera_mode` | 焦距信息 | string | `"exif"` | ["exif", "manual"] | 启用条件 {"key": "enable_satellite_clean", "eq": true}。选择从逐帧 EXIF 读取焦距，或手动指定整段序列使用的焦距。 |
| configs | `sat_focal_length_mm` | 镜头焦距（mm） | ['number', 'null'] | — | 0.1 至 2000 | 启用条件 {"all": [{"key": "enable_satellite_clean", "eq": true}, {"key": "sat_camera_mode", "eq": "manual"}]}。手动模式下使用的实际焦距。 |
| configs | `sat_crop_factor` | 传感器裁切系数 | number | `1.0` | 0.1 至 10.0 | 启用条件 {"all": [{"key": "enable_satellite_clean", "eq": true}, {"key": "sat_camera_mode", "eq": "manual"}]}。全画幅为 1.0；实际焦距乘以该值作为 35mm 等效焦距。 |
| configs | `mask` | 天空区域遮罩 | ['string', 'null'] | — | — | 启用条件 {"key": "enable_satellite_clean", "eq": true}。选择一张天空区域遮罩图像（白色=天空，黑色=地面）。该遮罩用于限定星点检测区域。 |
| configs | `int_weight` | 整数权重 | boolean | `true` | — | 用整数累加权重，精度更好也更快 |
| configs | `enable_exif` | 写入 EXIF | boolean | `true` | — | 在输出文件中保留拍摄参数。关闭后输出不含 EXIF 信息 |
| configs | `exif_reduce_type` | — | string | `"sum"` | — | EXIF 合并方式，只支持 sum（曝光时间累加） |
| configs | `loader_type` | — | string | `"img_file_list"` | — | 加载器类型：img_file_list / img_array，命令行只用前者 |
| configs | `loader_configs` | — | object | `{}` | — | 加载器附加配置 |
| configs | `output_filename` | — | string | — | — | 输出图像路径，扩展名决定格式 |
| configs | `output_dtype` | 输出数据类型 | string | `"uint16"` | ["uint8", "uint16", "uint32", "float32"] | 输出位深（uint8 / uint16 / uint32 / float32，JPG 只能 uint8） |
| configs | `jpg_quality` | JPG 图像质量 | integer | `85` | 1 至 100 | JPG 质量，范围 1～100 |
| configs | `png_compressing` | PNG 压缩级别 | integer | `7` | 1 至 9 | PNG 压缩级别，范围 1～9 |
| configs | `mode.mix.rej_high` | 亮像素排异阈值 (σ) | number | `3.0` | 0 至 5.0 | 须先选择相符路线。估算背景时排除偏亮像素的激进程度。值越小排除越多。推荐 2.5–3.5 |
| configs | `mode.mix.rej_low` | 暗像素排异阈值 (σ) | number | `3.0` | 0 至 5.0 | 须先选择相符路线。估算背景时排除偏暗像素的激进程度。值越小排除越多。推荐 2.5–3.5 |
| configs | `mode.mix.max_iter` | 最大迭代次数 | integer | `5` | 1 至 20 | 须先选择相符路线。估算背景时迭代剔除的最大轮数。越多越精确但越慢，通常 3–5 次即可 |
| configs | `mode.mix.buffer_mode` | 中间帧缓冲模式 | string | `"memory"` | ["memory", "disk"] | 须先选择相符路线。中间帧缓冲：memory / disk |
| configs | `mode.mix.mask` | 天空区域遮罩 | ['string', 'null'] | — | — | 须先选择相符路线。选择一张天空区域遮罩图像（白色=天空，黑色=地面）。启用该遮罩时，天空区域将使用星轨叠加结果，地面区域使用Sigma裁剪均值结果融合。 |
| configs | `mode.mix.minus_only` | 还原均值亮度 | boolean | `true` | — | 须先选择相符路线。开启后将背景降至均值水平，轨迹对比度更高，和平均值地景融合更好。关闭则仅消除不均匀 |
| configs | `buffer_mode` | 中间帧缓冲模式 | ['string', 'null'] | `"memory"` | ["memory", "disk"] | memory=内存缓冲，disk=磁盘缓冲 |
| configs | `temp_path` | 临时文件目录 | ['string', 'null'] | — | — | 磁盘缓冲的临时文件存放路径，留空使用系统默认 (tempfile.gettempdir()) |
| configs | `runtime_planner` | 自动规划分块大小 | ['boolean', 'null'] | `true` | — | 根据可用内存、输入尺寸、帧数和算法内存模型自动设置 chunk_rows |
| configs | `ffmpeg_path` | FFmpeg 可执行文件 | ['string', 'null'] | — | — | 执行程序路径仅限 CLI 或本地受信设置。用于导出 MP4 视频。留空时自动查找 external/ffmpeg.exe 和 PATH |
| configs | `loader_configs.on_read_error` | — | "string" | — | ["skip", "error"] | — |

</details>

<details>
<summary>星轨延时 · timelapse_startrail · 45 项</summary>

| 分组 | 键 | 含义 | 类型 | 默认 | 选项或范围 | 条件与备注 |
| --- | --- | --- | --- | --- | --- | --- |
| inputs | `fnames` | 图像文件 | #/$defs/images | — | — | — |
| routes | `mode` | 延时模式 | string | `"sliding_max"` | ["sliding_max", "ema_decay", "weighted_max"] | — |
| configs | `raw_backend` | RAW 解码方式 | string | `"native"` | ["native", "photoshop"] | 仅影响 RAW；JPEG/TIFF/PNG 等仍使用内置读取器。 |
| configs | `photoshop_path` | Photoshop 程序路径 | ['string', 'null'] | — | — | 执行程序路径仅限 CLI 或本地受信设置。Photoshop 程序路径 |
| configs | `enable_star_shrink` | 缩星 | boolean | `false` | — | 缩小星点，使轨迹更稀疏。 |
| configs | `star_shrink_mode` | 缩星力度 | string | `"moderate"` | ["light", "moderate", "strong", "aggressive", "removal"] | 启用条件 {"key": "enable_star_shrink", "eq": true} |
| configs | `enable_satellite_clean` | 去卫星线 | boolean | `false` | — | 去除卫星/飞机轨迹。 |
| configs | `sat_window_size` | 去卫星窗口大小 | integer | `3` | 3 至 9 | 启用条件 {"key": "enable_satellite_clean", "eq": true}。检测窗口帧数。推荐 3。 |
| configs | `sat_camera_mode` | 焦距信息 | string | `"exif"` | ["exif", "manual"] | 启用条件 {"key": "enable_satellite_clean", "eq": true}。选择从逐帧 EXIF 读取焦距，或手动指定整段序列使用的焦距。 |
| configs | `sat_focal_length_mm` | 镜头焦距（mm） | ['number', 'null'] | — | 0.1 至 2000 | 启用条件 {"all": [{"key": "enable_satellite_clean", "eq": true}, {"key": "sat_camera_mode", "eq": "manual"}]}。手动模式下使用的实际焦距。 |
| configs | `sat_crop_factor` | 传感器裁切系数 | number | `1.0` | 0.1 至 10.0 | 启用条件 {"all": [{"key": "enable_satellite_clean", "eq": true}, {"key": "sat_camera_mode", "eq": "manual"}]}。全画幅为 1.0；实际焦距乘以该值作为 35mm 等效焦距。 |
| configs | `mask` | 天空区域遮罩 | ['string', 'null'] | — | — | 启用条件 {"key": "enable_satellite_clean", "eq": true}。白色=天空，黑色=地面。限定星点检测区域。 |
| configs | `loader_type` | — | string | `"img_file_list"` | — | 加载器类型：img_file_list / img_array，命令行只用前者 |
| configs | `loader_configs` | — | object | `{}` | — | 加载器附加配置 |
| configs | `enable_sequence_export` | — | boolean | `true` | — | 是否导出图片序列 |
| configs | `enable_video_export` | — | boolean | `false` | — | 是否导出视频 |
| configs | `video_output_filename` | — | ['string', 'null'] | — | — | 视频输出路径；开启视频导出时必填 |
| configs | `video_codec` | 编码方式 | string | `"h264"` | ["h264", "raw_rgb"] | — |
| configs | `ffmpeg_path` | FFmpeg 可执行文件 | ['string', 'null'] | — | — | 执行程序路径仅限 CLI 或本地受信设置。FFmpeg 程序路径 |
| configs | `video_fps` | 视频帧率 | number | `25.0` | 0.1 至 240 | — |
| configs | `video_width` | 目标宽度 | integer | `0` | 0 至 32768 | 0 表示自动；同时指定宽高时按边界等比例缩放。H.264 按色度采样要求调整为偶数。 |
| configs | `video_height` | 目标高度 | integer | `0` | 0 至 32768 | 0 表示自动；宽高均为 0 时使用原始尺寸。 |
| configs | `video_chroma` | 色度采样 | string | `"420"` | ["420", "422", "444"] | — |
| configs | `video_rate_control` | 质量控制 | string | `"crf"` | ["crf", "bitrate"] | — |
| configs | `video_crf` | CRF | number | `18.0` | 0 至 51 | 启用条件 {"key": "video_rate_control", "eq": "crf"}。数值越小质量越高；默认 18。 |
| configs | `video_bitrate_kbps` | 码率（kbps） | integer | `12000` | 1 至 1000000 | 启用条件 {"key": "video_rate_control", "eq": "bitrate"} |
| configs | `video_preset` | 编码速度 | string | `"medium"` | ["ultrafast", "superfast", "veryfast", "faster", "fast", "medium", "slow", "slower", "veryslow"] | — |
| configs | `video_color_range` | 数值范围 | string | `"limited"` | ["limited", "full"] | — |
| configs | `video_input_color` | 输入色彩 | string | `"auto"` | ["auto", "srgb", "linear_srgb", "bt709", "rawpy_prophoto"] | 输入图像的色彩空间。如果图像缺少ICC或不使用色彩配置文件的色彩空间，须在此处指定输入色彩。输出固定为 Rec.709。 |
| configs | `output_dir` | — | ['string', 'null'] | — | — | 序列输出目录；开启序列导出时必填，目录不存在会自动创建 |
| configs | `output_template` | — | string | `"frame_{index:05d}.png"` | — | 序列文件名模板，支持 {index}、{frame_index}；没有占位符就自动加序号 |
| configs | `output_dtype` | 输出数据类型 | string | `"uint16"` | ["uint8", "uint16", "uint32"] | 输出位深（uint8 / uint16 / uint32 / float32，JPG 只能 uint8） |
| configs | `jpg_quality` | JPG 图像质量 | integer | `85` | 1 至 100 | JPG 质量，范围 1～100 |
| configs | `png_compressing` | PNG 压缩级别 | integer | `7` | 1 至 9 | PNG 压缩级别，范围 1～9 |
| configs | `mode.sliding_max.window_size` | 窗口大小 | integer | `30` | 1 至 300 | 须先选择相符路线。滑窗帧数。值越大轨迹越长。 |
| configs | `mode.sliding_max.buffer_mode` | 中间帧缓冲模式 | string | `"memory"` | ["memory", "disk"] | 须先选择相符路线。中间帧缓冲：memory / disk |
| configs | `mode.ema_decay.half_life` | 半衰期 | integer | `30` | 1 至 300 | 须先选择相符路线。亮度衰减到一半所需的帧数。值越大轨迹越长。 |
| configs | `mode.weighted_max.window_size` | 窗口大小 | integer | `30` | 1 至 300 | 须先选择相符路线。滑窗帧数。值越大轨迹越长。 |
| configs | `mode.weighted_max.fade_in` | 渐入 | number | `0.3` | 0 至 1.0 | 须先选择相符路线。轨迹起始处的淡入比例，0 表示不淡入。 |
| configs | `mode.weighted_max.fade_out` | 渐出 | number | `0.3` | 0 至 1.0 | 须先选择相符路线。轨迹末尾的淡出比例，0 表示不淡出。 |
| configs | `mode.weighted_max.buffer_mode` | 中间帧缓冲模式 | string | `"memory"` | ["memory", "disk"] | 须先选择相符路线。中间帧缓冲：memory / disk |
| configs | `buffer_mode` | 中间帧缓冲模式 | ['string', 'null'] | `"memory"` | ["memory", "disk"] | memory=内存缓冲，disk=磁盘缓冲 |
| configs | `temp_path` | 临时文件目录 | ['string', 'null'] | — | — | 磁盘缓冲的临时文件存放路径，留空使用系统默认 (tempfile.gettempdir()) |
| configs | `runtime_planner` | 自动规划分块大小 | ['boolean', 'null'] | `true` | — | 根据可用内存、输入尺寸、帧数和算法内存模型自动设置 chunk_rows |
| configs | `loader_configs.on_read_error` | — | "string" | — | ["skip", "error"] | — |

</details>

