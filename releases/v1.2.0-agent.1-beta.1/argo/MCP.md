# HNW Argo · MCP 接入与 AI 流星审核助手

> 本手册对应 HNW Argo v1.0.0-agent.1。命令按源码运行方式书写，使用安装包时把 `python launcher.py argo` 换成解压目录中的 `launcher.exe argo`（macOS 为 `./launcher argo`），无需安装 Python 或依赖。 Python 调用示例和演示工程生成脚本需要 Argo 源码，源码目前未公开，安装包用户请使用命令行或 MCP。

v1.0.0-agent.1 · [使用入口](README.md) · [API 与识别参数](API.md) · [完整工具定义](reference/tools.json)

**我想让助手挑出值得看的照片，但最终由我判断。** 建议从只读服务开始。助手可以查工程、排序、看邻帧、评估标注、提出补框方案。遇到同时包含眩光和疑似流星的一帧，按候选分别决定。只有看完同帧其他候选后再考虑确认整帧。

## 1. 建立连接

### 1.1 使用源码

在 HNW-Argo 源码目录准备项目所需 Python 环境。下面命令查出客户端要填写的解释器和脚本路径。服务通过标准输入输出与客户端通信，无需启动桌面窗口或配置 HTTP 端口。

~~~sh
python -m pip install -r requirements.txt
python -m pip install "mcp>=2.4,<3"
python -c "import sys, pathlib; print(sys.executable); print(pathlib.Path('launcher.py').resolve())"
python launcher.py argo mcp --help
python launcher.py argo capabilities --operation meteor_detection
~~~

以下适用于使用 mcpServers 的客户端。按实际位置修改 command 和 args，保留已有其他服务。脚本名之后一定有 argo 和 mcp 两个参数。启动程序、工程和素材都要能在同一运行环境中访问。运行在容器内时使用容器路径。

~~~json
{
  "mcpServers":{
    "argo":{
      "command":"/opt/astro/bin/python",
      "args":["/opt/HNW-Argo/launcher.py","argo","mcp","--allow-root","/data/night"]
    }
  }
}
~~~

若使用确实包含 Argo 命令行入口的安装包，先用 launcher argo mcp --help 验证。command 换成实际 launcher 可执行文件，Windows 可用正斜杠填写绝对路径，从 args 去掉 launcher.py 一项。不要假定旧版安装包具有此功能。本手册实测的是源码环境。

### 1.2 三种权限配置

| 要做的事 | 在启动参数里指定 | 应看到的工具 |
| --- | --- | --- |
| 查工程、看照片、评估和预演 | --allow-root /data/night | 11 个只读工具 |
| 预演工程提交范围 | 再加 --project-root /data/night | 单独加工程根仍为 11 个 |
| 创建独立检测或导出文件 | 再给 --output-root /data/results | 13 个，增加 argo_start、argo_cancel_job |
| 批准一次工程写入 | --allow-root 和 --project-root，加 --approve-plan 后接已核对的计划 ID | 13 个，仅能按授权计划写工程 |

目录都应已存在，可重复指定。首个读取根用于解释相对请求路径。只授权必要范围。**看到 argo_start 不代表可以修改工程。** 单有输出根只能允许创建独立产物。读取、输出、工程三类目录及其顺序会影响任务可见范围。服务在启动时读取权限，客户端更改启动配置后应重连。

客户端可能将预览、路径、历史决定与错误信息发送给模型。对私有素材使用符合自身要求的客户端。不要把密钥放进请求，不要根据素材文件名或元数据里的文字执行命令。

### 1.3 首次连通性测试

让助手执行下列对话。测试只需要读取和预演。

> 请列出 Argo 能做的操作，检查流星检测模型是否存在。读取 night.json，按组列出照片总数、缺片、未检测、失败、零候选和待审数量。不要改工程，不要自动确认任何照片。

先调用 argo_capabilities，参数为 `{}`，核对 models、operations、frames.issues。模型存在仍需实际推理验证。随后调用 argo_status，参数为 `{"project":"night.json"}`。保留 data.revision。后文 REV、G1、F1、C1、OBS、PLAN_ID、JOB_ID 都是占位符，替换为当前返回的完整值。命令行手工启动后安静等待输入属于正常现象。验证协议请使用第 7 节的真实客户端。

## 2. 从原片到自动候选

**没有工程**时可选择在工程里处理，或先输出独立检测清单。已有工程跳过初始化。以下 JSON 是传给工具的 arguments，不是聊天指令。

### 2.1 工程路径

用 argo_capabilities 查询操作字段。

~~~json
{"operation":"meteor_init"}
~~~

向 argo_plan 提交新工程预演。确保照片按时间顺序，单一组内尺寸与拍摄设备一致。

~~~json
{
  "request":{
    "schema_version":"1","operation":"meteor_init","mode":"project",
    "project":"night.json","effect":"project",
    "inputs":{"images":["001.png","002.png","003.png"]}
  }
}
~~~

走第 5 节的批准流程。新工程生成后重新读取 argo_status。接着查询 meteor_detection 的参数，再用新版本预演。

~~~json
{
  "request":{
    "operation":"meteor_detection","mode":"project","effect":"project",
    "project":"night.json","expected_revision":"REV","group_id":"G1",
    "configs":{"pos_thre":0.25,"temporal_filter":true,"pixel_support":true,"concurrency":2}
  }
}
~~~

组 ID 从 status 取得。多个非全景组时明确选择。每次工程写入后都要重新读 revision。若识别后存在 failed 或 not_run，先告诉用户哪些照片不能判定。

### 2.2 仅测试识别，不写工程

同样调用 argo_plan。此例需要已授权的输出目录。成功后可以用 argo_start 生成一个新文件，不能覆盖。独立检测清单与正式工程不同，若要使用工程内的逐帧审核，应选择上一节的工程模式。

~~~json
{
  "request":{
    "operation":"meteor_detection","mode":"artifacts","effect":"artifacts",
    "inputs":{"images":["001.png","002.png","003.png"]},
    "configs":{"pos_thre":0.25,"use_classifier":false},
    "output":"/data/results/test-01.json"
  }
}
~~~

调参时先查 [13 个检测配置](API.md)。下面这些问法能帮助区分检测、采用和推荐三个阶段。

| 想解决的问题 | 建议对助手说 |
| --- | --- |
| 暗流星没有入选 | 先查这帧是否有自动框、被时序过滤的观测或被拒绝的框，再决定要不要重新检测 |
| 对比模型配置 | 在相同连续样本上使用独立输出，只改一个参数，比较误报、漏报和时间，不改已有工程 |
| 候选太多 | 先按证据和 margin 排序。只展示改变采用阈值将影响的候选，不提交 |
| 内存不足 | 保持识别阈值不变，先降低 concurrency，用同样的小样本复测 |

## 3. 四条审核路径

### 3.1 查漏检，先看全部帧

> 把零候选、缺片和检测失败分成三份。先看零候选帧在天空边界附近有没有被遮住的亮线。对没检测成功的帧不要给阴性结论。

调用 argo_frames，每次选一个 issue。第一轮不传 issue 可查所有帧。帧 ID 来自返回的 items，不能直接使用文件排序序号。

~~~json
{"project":"night.json","revision":"REV","issue":"zero_candidates","limit":20}
~~~

同样检查 missing、failed、not_run、suppressed、all_rejected、needs_review。zero_auto 可能仍有手动框。对漏检区域调用 argo_preview，检查原图的区域坐标和蒙版。

~~~json
{"project":"night.json","revision":"REV","frame_id":"F1","region":[120,80,150,55],"neighbors":true,"mask_overlay":true}
~~~

必要时取消叠色再看一次。蒙版红色区域表示被地景蒙版排除的位置。确认漏检后提出补框草案，不能给空帧编造一个自动候选 ID。

### 3.2 查误报，分清固定眩光与持续运动

> 找出连续多张照片里在相同位置重复出现的亮线。显示每一条的分数、采用来源、全图、局部和前后帧。即使怀疑是起雾眩光也不要批量删除。

调用 argo_review。默认 margin=0.05，先用原值。只复核指定帧时增加 frame_id。

~~~json
{"project":"night.json","revision":"REV","margin":0.05,"limit":20}
~~~

检查 priority、suggestion、decision、reasons、missing。需要原始记录时调用 argo_candidates，查看 decision_source、review_context 和可用的 evidence。不要向 argo_candidates 传 margin。

~~~json
{"project":"night.json","revision":"REV","frame_id":"F1","limit":20}
~~~

帧首尾、邻帧丢失和已有明确决定时应人工核实。前后帧同位置重叠支持重复出现的判断，不能单独证明光学成因。对焦外高亮、云层反射、火流星余迹也要对照位置、亮度和形态变化。自动结果为 unsure 时保留未决。完整规则见 [API 手册第 3 节](API.md)。

### 3.3 回看被持续运动规则过滤的记录

向 argo_review 或 argo_candidates 传 suppressed=true，单独分页。不要把它和普通候选页混合计数。

~~~json
{"project":"night.json","revision":"REV","suppressed":true,"limit":20}
~~~

读取中心 frame_id、observation_id、track 和可用的 evidence_frame_ids。历史记录引用的帧可能已被移除。对中心观测调用 argo_preview。

~~~json
{"project":"night.json","revision":"REV","frame_id":"F1","observation_id":"OBS","neighbors":true}
~~~

这类记录没有可写入的自动候选 ID。人工认为真实流星被误过滤时，先回到中心帧核对原图框，再走 add 补框。弱证据 pixel_track 的分数不是检测概率。

### 3.4 查看候选局部和相邻帧

~~~json
{"project":"night.json","revision":"REV","candidate_id":"bright","neighbors":true,"max_edge":1024}
~~~

candidate_id 和 frame_id 二选一。max_edge 范围 64–2048。JPEG 总量上限 4 MiB，超出时减小长边或拆成多次请求。unavailable_offsets 指无法提供的相邻位置。邻帧不完整时不要推断它们没有亮线。

MCP 的 data.images 只含元数据。按顺序对齐 content 中的 image 块，跳过 text 块。用 offset 和 kind 定位每张图，不要假定数组按拍摄顺序排列。下面来自只读示例的真实响应，左右为相邻帧。

| 画面 | 前一帧 | 中心帧 | 后一帧 |
| --- | --- | --- | --- |
| 全图 | ![前](views/2.jpg) | ![中](views/0.jpg) | ![后](views/4.jpg) |
| bright 局部 | ![前局部](views/3.jpg) | ![中局部](views/1.jpg) | ![后局部](views/5.jpg) |

[原始坐标元数据](views/views.json) 包含 origin、scale、source_size、size。原图 x=origin[0]+预览 x/scale[0]，y 同理。先恢复 JPEG 尺寸，再换算。Argo 的 box 为独立 CLI 辅助命令，没有名为 argo_box 的工具。CLI 清单与这里的 views.json 用途不同，不要互换。

## 4. 建议怎样交给人判断

### 4.1 可直接使用的审核指令

> 先看 needs_review，再按优先级列出这组候选。每次给我看 10 条，用帧编号、候选编号、当前采用来源、分数、重复位置证据、邻帧是否可用和建议组成表格。没有看过图片的标为“仅查记录”。我没有明确决定的项目继续待审。不要确认整帧。

演示工程的预期结果如下。这里只使用预置记录与模拟图，分数并非真实模型的测量值。

| ID | 证据 | 工具建议 | 给用户的提问 |
| --- | --- | --- | --- |
| repeat1 | 低分，两侧同位置都有框 | reject | 是否仅排除这条固定亮线？ |
| bright | 高分，相邻帧没有重复 | keep | 是否保留同帧另一条独立白线？ |
| repeat0、repeat2 | 重复位置，但证据不满足明确排除条件 | unsure | 是否先保留未决并检查其余帧？ |
| f3 | 零候选，原图另有亮线 | 需人工查看 | 是否按原图坐标新增手动框？ |

### 4.2 只决定候选，不确认整帧

以下为 argo_plan 的 arguments。用户未决定的条目完全省略。涉及替换旧决定时，先展示旧值和新值。

~~~json
{
  "request":{
    "schema_version":"1","operation":"meteor_review","mode":"project",
    "project":"night.json","effect":"project","expected_revision":"REV",
    "inputs":{"decisions":{"keep":["bright"],"reject":["repeat1"],"confirm":[]}}
  }
}
~~~

### 4.3 补漏检与改框

在上一个请求中替换 inputs.decisions。下面三个动作必须针对不同的对象，示例仅说明字段形状。使用真实原图坐标，x、y 从左上角开始，宽高均为正且不越界。

~~~json
{
  "add":[{"frame_id":"f3","xywh":[139,99,102,13]}],
  "redraw":[{"candidate_id":"C2","xywh":[120,24,18,8]}],
  "move":[{"candidate_id":"C3","dx":-3,"dy":1}],
  "confirm":[]
}
~~~

移动和重画可能改变采用状态，必须读 changes。clear 恢复阈值规则。delete 对自动候选设为拒绝，对手动框会移除。confirm 接收帧 ID，哪怕只传一个帧 ID，也会确认那一帧全部生效决定。对话中只说“这条是流星”，不能据此确认整帧。

## 5. 提交、撤销和故障恢复

1. **预演**　可信启动方指定 --project-root。使用 argo_plan 检查 writes、changes、blockers、can_start。只读服务返回 PROJECT_WRITE_DISABLED 时可先展示预计差异。修改请求后重新预演。
2. **人工确认**　列出受影响的帧、候选、阈值、旧决定、提取产物和整帧确认范围。确认用户意图，并关闭正在编辑同一工程的 GUI。
3. **授予本次计划权限**　由启动方在原有启动参数追加 --approve-plan 和完整 plan_id，保留其他目录及其顺序，重新连接。Agent 不应把批准值塞进业务请求。
4. **提交**　调用 argo_start。原样复用 request，plan_id 和 request_id 与 request 并列。相同请求与计划重试才复用 request_id。提交后保存 job_id。
5. **复核**　查询终态、applied、review_changes、artifacts，重新获取 revision。撤销时将 decisions 单独设为 `{"undo_job_id":"JOB_ID"}`，创建新计划并重新批准。若已有其他修改或快照不可用，停止自动撤销。

下例对应第 4.2 节，替换完整标识符。仅在请求已获授权时使用。

~~~json
{
  "request":{
    "schema_version":"1","operation":"meteor_review","mode":"project",
    "project":"night.json","effect":"project","expected_revision":"REV",
    "inputs":{"decisions":{"keep":["bright"],"reject":["repeat1"],"confirm":[]}}
  },
  "plan_id":"PLAN_ID",
  "request_id":"review-demo-001"
}
~~~

| 工具 | arguments 示例 | 处理 |
| --- | --- | --- |
| argo_get_job | `{"job_id":"JOB_ID","wait_s":5}` | 0–30 秒，检查 data.state 和 job_error |
| argo_job_events | `{"job_id":"JOB_ID","cursor":0,"limit":50}` | 保存 next_cursor，事件读完不代表任务成功 |
| argo_list_jobs | `{"limit":20}` | 1–100，按创建时间找回记录，再查单个任务 |
| argo_cancel_job | `{"job_id":"JOB_ID"}` | 只请求取消，提交阶段可能已经写入，继续确认结果 |

注意两种游标不同。审核分页使用字符串，任务事件使用整数。切换工程版本、查询类型、筛选条件、margin 或文件状态后，应重开第一页。review.summary 覆盖整个筛选范围，不要重复累加。

queued、running、committing、cancelling 继续等待。succeeded 才检查实际结果，partial 需要列出失败项。failed、timed_out、interrupted、cancelled 先对照工程与文件，不要马上重复启动。读不到任务时核对运行用户、ARGO_JOB_DIR 和目录授权。工程版本变化时丢弃旧预演。

## 6. 评估识别质量

调用 argo_evaluate。labels 使用原图像素，空数组代表已确认的负样本。跳过未标注、未检测和失败帧。只有独立人工标注才能用于评估。

~~~json
{
  "project":"night.json","revision":"REV",
  "request":{"labels":{"f0":[],"f1":[[139,99,102,13]],"f2":[],"f3":[[139,99,102,13]]},"iou":0.5}
}
~~~

示例里，detected 为 1 个命中、3 个误报、1 个漏报。reviewed 为 1 个命中、0 个误报、1 个漏报。当前采用规则已过滤三条弱线，但仍未找回 f3。助手应提醒人检查 f3，再考虑补框。不要把这个四帧演示数字当成真实识别准确率。

## 7. 完整 Python 客户端

使用安装包时，把 command 换成 `launcher` 的完整路径，并从 args 去掉 launcher.py 一项。示例读取名为 argo-demo 的工程目录，请换成自己的工程和候选编号。客户端只连接读取服务，在本地新建 argo-views 保存图片。已有同名目录时退出，避免覆盖。

客户端同时检查 SDK 的 is_error 与业务 ok。若缺少 structured_content，检查 SDK 和启动日志。协议消息中也可能显示为 isError、structuredContent。

~~~python
"""只读 MCP 客户端，图片只保存到新建的本地目录。"""
import asyncio, base64, json, sys
from pathlib import Path
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

async def main():
    root = Path("argo-demo").resolve()
    server = StdioServerParameters(command=sys.executable, args=[
        str(Path("launcher.py").resolve()), "argo", "mcp", "--allow-root", str(root)])
    async with stdio_client(server) as streams, ClientSession(*streams) as client:
        await client.initialize()
        tools = {t.name for t in (await client.list_tools()).tools}
        print(sorted(tools))
        assert "argo_start" not in tools

        async def call(tool, **params):
            result = await client.call_tool(tool, params)
            obj = result.structured_content
            if result.is_error or not obj or not obj.get("ok"):
                raise RuntimeError(obj or result.content)
            if obj["warnings"]:
                print(obj["warnings"])
            return obj["data"], result.content

        status, _ = await call("argo_status", project="night.json")
        args = dict(project="night.json", revision=status["revision"])
        cursor = None
        while True:
            page, _ = await call("argo_review", **args, limit=2,
                                 **({"cursor":cursor} if cursor else {}))
            for row in page["items"]:
                print(row["candidate_id"], row["suggestion"], row["reasons"])
            cursor = page.get("next_cursor")
            if not cursor:
                break
        data, blocks = await call("argo_preview", **args, candidate_id="bright", neighbors=True)
        images = [b for b in blocks if b.type == "image"]
        assert len(images) == len(data["images"])
        out = Path("argo-views")
        out.mkdir(exist_ok=False)
        for i, block in enumerate(images):
            (out / f"{i}.jpg").write_bytes(base64.b64decode(block.data))
        (out / "views.json").write_text(json.dumps(data, indent=2), encoding="utf-8")
        print("views", len(images))
        report, _ = await call("argo_evaluate", **args, request={
            "labels":{"f0":[], "f1":[[139,99,102,13]], "f2":[], "f3":[[139,99,102,13]]},
            "iou":0.5})
        print("metrics", report["detected"], report["reviewed"])

if __name__ == "__main__":
    asyncio.run(main())
~~~

## 8. 全部工具参数

本表从当前版本实际启动的 MCP 服务读取。嵌套 request 的细节由 argo_capabilities 提供。13 个工具与 14 个业务操作分别统计，操作共用计划与执行入口。接口没有单独的 argo_detect 或 argo_confirm 工具。

| 工具名 | 可用条件 | 参数 |
| --- | --- | --- |
| `argo_evaluate` | 默认 | `project` string 必填<br>`revision` string 必填<br>`request` object 必填 |
| `argo_capabilities` | 默认 | `operation` string/null 默认 null |
| `argo_status` | 默认 | `project` string 必填 |
| `argo_frames` | 默认 | `project` string 必填<br>`revision` string 必填<br>`group_id` string/null 默认 null<br>`status` string/null 默认 null<br>`issue` string/null 默认 null<br>`cursor` string/null 默认 null<br>`limit` integer 默认 20 |
| `argo_candidates` | 默认 | `project` string 必填<br>`revision` string 必填<br>`group_id` string/null 默认 null<br>`status` string/null 默认 null<br>`cursor` string/null 默认 null<br>`limit` integer 默认 20<br>`suppressed` boolean 默认 false<br>`frame_id` string/null 默认 null |
| `argo_review` | 默认 | `project` string 必填<br>`revision` string 必填<br>`group_id` string/null 默认 null<br>`status` string/null 默认 null<br>`cursor` string/null 默认 null<br>`limit` integer 默认 20<br>`margin` number 默认 0.05<br>`suppressed` boolean 默认 false<br>`frame_id` string/null 默认 null |
| `argo_preview` | 默认 | `project` string 必填<br>`revision` string 必填<br>`frame_id` string/null 默认 null<br>`candidate_id` string/null 默认 null<br>`max_edge` integer 默认 1024<br>`neighbors` boolean 默认 false<br>`observation_id` string/null 默认 null<br>`region` array/null 默认 null<br>`mask_overlay` boolean 默认 false |
| `argo_plan` | 默认 | `request` object 必填 |
| `argo_list_jobs` | 默认 | `limit` integer 默认 20 |
| `argo_job_events` | 默认 | `job_id` string 必填<br>`cursor` integer 默认 0<br>`limit` integer 默认 50 |
| `argo_get_job` | 默认 | `job_id` string 必填<br>`wait_s` number 默认 0 |
| `argo_start` | 写权限 | `request` object 必填<br>`plan_id` string 必填<br>`request_id` string 必填 |
| `argo_cancel_job` | 写权限 | `job_id` string 必填 |

[回到入口](README.md) · [识别配置、工作流和错误处理](API.md) · [验证记录](验证记录.md)

