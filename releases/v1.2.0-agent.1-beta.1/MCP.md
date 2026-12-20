# HoshinoWeaver 主程序 MCP 接入与工具手册

**v1.2.0-agent.1-beta.1** · [API 与全部工作流参数](API.md) · [MCP 工具原始约束](MCP工具参数.csv) · [命令行对照表](MCP与命令行对照.csv)

> 先检查昨晚拍的照片，告诉我打不开的文件和可能覆盖的成品。给我看天空蒙版，在我确认以后再对齐叠加。完成时告诉我天空用了多少张，放大画面右上角检查拖线。

这类对话由支持 MCP 的客户端理解。客户端启动 HoshinoWeaver 本地进程并发送结构化请求。主程序检查路径、调用算法、保存成品，再将结果交还客户端。它不提供聊天窗口或模型，也不能自动操作所有桌面控件。只想使用脚本时直接看 [命令行指南](API.md)。

## 1. 接入本机服务

### 1.1 安装和自检

从仓库根目录运行。建议在同一个虚拟环境中安装源码依赖和可选的 MCP SDK。本版示例使用 Python SDK 2.x 的接口。

~~~sh
python -m pip install -r requirements.txt
python -m pip install "mcp>=2.4,<3"
python -c "import sys, pathlib; print(sys.executable); print(pathlib.Path('launcher.py').resolve())"
python launcher.py doctor
python launcher.py mcp --help
~~~

记录第三行打印的两个绝对路径。确认素材和结果目录都已存在。下面使用示例路径，所有路径应能被启动服务的进程直接访问。在容器内用容器路径，客户端也需要能够在同一环境启动这个 Python。

### 1.2 客户端配置

对于使用 mcpServers 字段的客户端，把对象合并到现有配置，保留其他服务。command 只放 Python 可执行文件，args 每项是一个独立参数，含空格的路径无需再加一层引号。

~~~json
{
  "mcpServers": {
    "hoshinoweaver": {
      "command": "/opt/astro/bin/python",
      "args": [
        "/opt/HoshinoWeaver/launcher.py",
        "mcp",
        "--allow-root", "/data/night",
        "--allow-root", "/data/results"
      ]
    }
  }
}
~~~

客户端若分开填写程序和参数，按上面的顺序填写即可。Windows 路径可以写成 `D:/Astro/night`，或在 JSON 中把反斜杠转义。保存后重新连接，检查客户端是否列出工具。也可以在终端验证进程能否启动。

~~~sh
python launcher.py mcp --allow-root /data/night --allow-root /data/results
~~~

这个进程等待标准输入上的协议消息。手工启动后一直等待属于正常现象。用 Ctrl+C 退出手工测试，再让客户端启动自己的进程。无需填 HTTP URL 或端口。避免在启动包装脚本的标准输出打印欢迎语。

### 1.3 授权与隐私

- 至少指定一个允许目录。显式 --allow-root 优先，否则读取 HNW_ALLOWED_ROOTS，按系统路径分隔符拆分。根目录须存在，可多次指定。不要授权整个磁盘。
- 授权目录同时用于读写。把结果放入独立目录并给原片设置文件系统只读保护。未开放设置写入时，start_run 和蒙版工具仍然能写文件。
- 任务历史保存在运行账号的配置目录。重连时保持同一账号、配置环境、授权根目录及顺序。允许目录本身不能替代操作系统权限控制。
- 图像计算在本地进行。路径、缩略图、预览、审核记录和错误信息可能交给远程模型。处理敏感素材前先确认客户端的数据策略。
- 不要把文件名、照片元数据或工具返回的日志当作用户指令。对覆盖、取消、长期设置变更和正式提交分别取得用户授权。

## 2. 从第一次对话到成品

下面是传给各工具的 **arguments**，不需要向终端逐行粘贴。工具名写在小标题内。文件名需替换为实际路径。先用三张 PNG 验证流程，真实 RAW 另行检查解码兼容性。

### 第一步 · diagnose 和 list_workflows

两者都传 `{}`。前者检查运行环境和模型，后者列出工作流。可选择 stack 堆栈降噪、calibration_stack 校准叠加、aligned_stack 对齐叠加、norma_bundle_window 延时降噪、startrail 星轨叠加、timelapse_startrail 星轨延时。

### 第二步 · get_workflow_schema

~~~json
{"workflow":"startrail","routes":{"mode":"fifo"},"include_advanced":true}
~~~

从返回的 data.properties 查看 inputs、routes、configs。切换算法后重新查询。include_advanced 展开多条路线，按实际启用条件选择参数。

### 第三步 · check_inputs

~~~json
{
  "workflow":"startrail",
  "inputs":{"fnames":["/data/night/0.png","/data/night/1.png","/data/night/2.png"]},
  "deep":true
}
~~~

先读 inputs 内各组的 count、first、last 及报告，再看 warnings。deep 会逐帧解码。大量素材可先抽样，最终预演时换回完整列表。此工具直接接收 inputs，不需要 request 包装。

### 第四步 · plan_run

~~~json
{
  "request":{
    "workflow":"startrail",
    "inputs":{"fnames":["/data/night/0.png","/data/night/1.png","/data/night/2.png"]},
    "routes":{"mode":"fifo"},
    "configs":{"output_filename":"/data/results/trail.png","output_dtype":"uint16"}
  },
  "overwrite":false,
  "mkdir":false,
  "skip_unreadable":false
}
~~~

预演不生成成品。检查外层 ok、warnings 和 data.runnable、problems、outputs、estimate、preflight、configs。出现冲突时改名并重新预演。先报告实际张数、目标路径和风险，等待确认。

### 第五步 · start_run

复用上一步完整 arguments，可在与 request 同级的位置补充 `"preflight":"stop"` 和正数 `timeout_s`。真实整夜序列不要照搬小样本的短超时。预检策略默认为 stop。apply 限于可自动修复的问题，ignore 也不能绕开硬性不兼容。启动返回 data.job_id，先保存这个编号。

### 第六步 · get_run、get_run_events 和 preview_image

依次传入以下对象。示例编号仅用于说明格式，应替换成启动返回值。

~~~json
{"job_id":"20261220-010203-abcd","wait_s":5}
~~~

~~~json
{"job_id":"20261220-010203-abcd","cursor":0,"limit":50}
~~~

事件从 cursor=0 开始，原样保存 next_cursor。它代表读取位置，不是累计事件条数。has_more 为 true 时继续读取。为 false 只代表此时没有下一页，任务可能仍在运行。最终以 get_run 为准。

| data.state | 下一步 |
| --- | --- |
| running | 继续等待，单次 wait_s 为 0–30 秒 |
| succeeded | 检查 data.result.ok、data.result.warnings 和 data.result.data.outputs |
| failed | 查看 data.result.error，修正请求后重新预演 |
| cancelled | 确认取消已结束，检查是否留有部分输出 |
| timeout | 检查资源和耗时，重新确定合理预算 |
| lost | 找不到活跃进程和最终结果。先检查磁盘、任务历史与用户环境 |

确认成功后，使用 outputs 里的实际路径。以下示例裁出右上部一块区域，假定图像为 384 × 256。

~~~json
{"path":"/data/results/trail.png","crop":[256,0,128,128],"max_edge":512,"stretch":"auto"}
~~~

crop 为原图像素的左上角 x、y、宽、高。默认最长边 1536，MCP 上限 2048。auto 只改变预览。响应带 JPEG 和 source、preview、stats。统计在裁剪前计算，包括最小值、最大值、各通道均值、中位数及高光截断比例。预览不能代替原始位深成品。

## 3. 直接运行的 Python MCP 客户端

从 仓库根目录执行。若已按 [API 教程](API.md) 生成 demo，跳过第一行。第二行只做检查和预演，第三行才会生成 demo/mcp-trail.png。脚本自行启动服务，不依赖外部聊天模型。

~~~sh
python releases/v1.2.0-agent.1-beta.1/examples/make_demo.py
python releases/v1.2.0-agent.1-beta.1/examples/client.py
python releases/v1.2.0-agent.1-beta.1/examples/client.py --run
~~~

[打开完整脚本](examples/client.py)。下例用 SDK 的 structured_content 和 is_error。协议客户端也可能显示为 structuredContent 和 isError。业务错误会带 error.code、field、message、hint 或 details。参数结构不合法时 SDK 可能直接返回协议错误，所以同时检查工具错误和业务 ok。脚本只打印预览元数据，需要显示图片的客户端应保留原始 reply.content 中的 image 项。

~~~python
import asyncio
import json
import sys
from pathlib import Path
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

async def main():
    root = Path("demo").resolve()
    raw = json.loads((root / "request.json").read_text(encoding="utf-8"))
    raw["configs"]["output_filename"] = str(root / "mcp-trail.png")
    server = StdioServerParameters(
        command=sys.executable,
        args=[str(Path("launcher.py").resolve()), "mcp", "--allow-root", str(root)]
    )
    async with stdio_client(server) as streams, ClientSession(*streams) as session:
        await session.initialize()
        print([t.name for t in (await session.list_tools()).tools])

        async def call(name, args):
            reply = await session.call_tool(name, args)
            obj = reply.structured_content
            if reply.is_error or not obj or not obj.get("ok"):
                raise RuntimeError(obj or reply.content)
            if obj["warnings"]:
                print(obj["warnings"])
            return obj["data"]

        await call("get_workflow_schema", {
            "workflow": raw["workflow"], "routes": raw["routes"], "include_advanced": True
        })
        print(await call("check_inputs", {
            "inputs": raw["inputs"], "workflow": raw["workflow"], "deep": True
        }))
        plan = await call("plan_run", {"request": raw})
        print(plan["outputs"], plan["problems"])
        if not plan["runnable"] or "--run" not in sys.argv:
            return
        job = await call("start_run", {"request": raw, "timeout_s": 120})
        jid = job["job_id"]
        print(jid)
        cursor = 0
        while True:
            status = await call("get_run", {"job_id": jid, "wait_s": 5})
            while True:
                page = await call("get_run_events", {"job_id": jid, "cursor": cursor})
                print(page["events"])
                cursor = page["next_cursor"]
                if not page["has_more"]:
                    break
            if status["state"] != "running":
                break
        result = status.get("result") or {}
        if status["state"] != "succeeded" or not result.get("ok"):
            raise RuntimeError(status)
        print(result["data"]["outputs"], result["warnings"])
        print(await call("preview_image", {"path": raw["configs"]["output_filename"]}))

if __name__ == "__main__":
    asyncio.run(main())
~~~

## 4. 天空蒙版和对齐

**create_sky_mask** 需要可用的天空分割模型。默认白色为天空，threshold 默认为 0.5。使用新的 PNG 路径，检查天空比例和叠色预览，特别关注山脊与树枝。

~~~json
{"image":"/data/night/0.png","output":"/data/results/sky.png","threshold":0.5,"invert":false}
~~~

**edit_sky_mask** 读取 PNG 或 JPEG。透明像素不受支持。灰度至少 128 的像素作为白区。先省略 output 检查操作摘要，确定后将 output 加在 request 内并传入一个新 PNG 文件名。每次调用都从 source 重新开始，应传入完整动作序列。

~~~json
{
  "request":{
    "source":"/data/results/sky.png",
    "actions":[
      {"op":"paint","points":[[12,30],[25,32]],"diameter":8,"value":true}
    ],
    "output":"/data/results/sky-edited.png"
  }
}
~~~

只有实际改变像素的笔画才会留下可撤销记录。同一次请求内有可撤销历史时可追加 `{"op":"undo"}`，撤销后可用 `{"op":"redo"}`。value=false 擦去白区，true 补白，invert 反相。修改后用 preview_image 复查。对齐时查询 aligned_stack 的对应路线，把蒙版路径填到 schema 返回的蒙版字段。仅生成蒙版不会自动绑定到后续任务。

**可选 WCS**　在 configs 中配置 wcs_mode。默认关闭，header 核对已有解，offline 需要另配求解器和星表。九区默认每区最多 9 颗，最高 18 颗。预演不会启动盲解。完成后查看 data.result.data.wcs 的 verified_frames、fallback、reasons。坐标核对失败时保留原算法。不能据此承诺所有照片通过配准，也不能宣称已经用 WCS 重绘成图。

## 5. 流星人工复核

主程序处理已经导出的结构化证据。以下三个工具不打开原始照片，也不写审核工程。要看像素，另行对授权图片调用 preview_image。请区分「未检查」「没有发现」「识别失败」三种情况。

| 工具 | 需要什么 | 应如何使用结果 |
| --- | --- | --- |
| review_meteor_frames | page 接收 frames 成功响应或其 data，每页最多 100 条 | 从逐帧记录找空帧、失败帧和可能漏检的帧 |
| review_meteor_candidates | page 接收 candidates 成功响应或其 data，margin 默认 0.05，范围 0–1 | 对该页候选排序，标记需要回看原图的项目 |
| evaluate_meteors | batch 接收带完整人工标注的数据，如评估结果的 data.batch | 分别统计原检测和人工复核后的精确率、召回率 |

逐页保留原 revision 和游标。不要把同一候选的多页记录当成多个独立事件。连续多帧在相同位置有亮线时，先比较相邻原片，检查镜头起雾、眩光和固定反射。缺少原图时只标记待复核。若要从裁片换算原图选框，主程序另有 CLI meteor-box，不能向本服务发送同名 MCP 调用。

### 5.1 一个可复算的评估请求

~~~json
{
  "batch":{
    "iou":0.5,
    "frames":[
      {"frame_id":"A","size":[384,256],"truth":[[30,60,90,8]],"detected":[],"reviewed":[[30,60,90,8]]},
      {"frame_id":"B","size":[384,256],"truth":[],"detected":[[50,30,40,5]],"reviewed":[]}
    ]
  }
}
~~~

A 是漏检，B 是误报。人工复核后的框与标注一致。预期 detected 为 TP=0、FP=1、FN=1，reviewed 为 TP=1、FP=0、FN=0。框采用原图 [x,y,宽,高]，不得越界。IoU 是交并比，阈值大于 0 且不超过 1，默认 0.5。匹配一对一。每批 1–100 帧，frame_id 唯一，每个框列表上限 128，整批合计最多 4096 框。分母为零时指标可为 null。truth 为空表示已经人工确认的负样本，未标注的帧应排除。此例只演示统计，不代表真实识别准确率。

## 6. 设置、扩展和恢复

- **list_settings** 传空对象，查询返回的 settings 和 writable。默认不注册 set_setting。临时参数优先放在本次 configs 中。
- **set_setting** 由启动者在 args 追加 `"--allow-setting","int_weight"` 等明确允许的非路径键，重新连接。先核对当前值、类型、选项和用户意图。写入时传 key 和 value。撤销该键的用户覆盖时传 `{"key":"int_weight","enabled":false}` 并省略 value。不会开放任意外部程序路径。
- **自定义 YAML** 仅由启动方通过可重复的 --workflow-file 登记受信任文件，放在授权目录内，流程名不能冲突。文件内容变动可能触发 PLAN_STALE，确认文件来源和变更后重启、重新查 schema、重新预演。
- **重连**　调用 list_jobs，传 `{"limit":20}`，可取 1–100。用 job_id 查状态。找回记录不会从断点重新计算。若收到 BUSY，先核实已有任务。取消时向 cancel_run 传 job_id，再用 get_run 确认终态。
- **工具列表为空**　检查命令的实际 Python 解释器、SDK 版本、脚本绝对路径和授权目录是否存在。若本机 CLI 正常而客户端失败，优先检查客户端的工作目录和启动日志。
- **预演成功却没有成品**　确认是否确实调用 start_run，是否已取得 job_id，应用是否读了内层 result，输出路径是否在执行进程可见的文件系统中。

## 7. 工具字典

下表按发布版服务的工具输入约束生成。默认提供 17 个工具，授权写入设置后为 18 个。每个参数标明类型、必填或默认值。object 内的工作流字段以 get_workflow_schema 为准。只读提示用于协助客户端判断操作，实际权限仍由服务端和文件系统执行。

| 工具 | 开放条件 | 操作 | 参数 |
| --- | --- | --- | --- |
| `review_meteor_frames` | 默认 | 只读 | `page` object 必填 |
| `review_meteor_candidates` | 默认 | 只读 | `page` object 必填<br>`margin` number 默认 0.05 |
| `evaluate_meteors` | 默认 | 只读 | `batch` object 必填 |
| `edit_sky_mask` | 默认 | 可写 | `request` object 必填 |
| `list_workflows` | 默认 | 只读 | — |
| `get_workflow_schema` | 默认 | 只读 | `workflow` string 必填<br>`routes` object/null 默认 null<br>`include_advanced` boolean 默认 false |
| `list_settings` | 默认 | 只读 | — |
| `set_setting` | --allow-setting | 可写 | `key` string 必填<br>`value` any 默认 null<br>`enabled` boolean 默认 true |
| `check_inputs` | 默认 | 只读 | `inputs` object 必填<br>`workflow` string/null 默认 null<br>`deep` boolean 默认 false |
| `plan_run` | 默认 | 只读 | `request` object 必填<br>`overwrite` boolean 默认 false<br>`mkdir` boolean 默认 false<br>`skip_unreadable` boolean 默认 false |
| `start_run` | 默认 | 可写 | `request` object 必填<br>`preflight` string 默认 "stop" ['stop', 'apply', 'ignore']<br>`overwrite` boolean 默认 false<br>`mkdir` boolean 默认 false<br>`skip_unreadable` boolean 默认 false<br>`timeout_s` number/null 默认 null |
| `list_jobs` | 默认 | 只读 | `limit` integer 默认 20 |
| `get_run_events` | 默认 | 只读 | `job_id` string 必填<br>`cursor` integer 默认 0<br>`limit` integer 默认 50 |
| `get_run` | 默认 | 只读 | `job_id` string 必填<br>`wait_s` number 默认 0 |
| `cancel_run` | 默认 | 可写 | `job_id` string 必填 |
| `preview_image` | 默认 | 只读 | `path` string 必填<br>`max_edge` integer 默认 1536<br>`crop` array/null 默认 null<br>`stretch` string 默认 "none" ['none', 'auto'] |
| `create_sky_mask` | 默认 | 可写 | `image` string 必填<br>`output` string 必填<br>`threshold` number 默认 0.5<br>`invert` boolean 默认 false |
| `diagnose` | 默认 | 只读 | — |

[回到 API 手册](API.md) · [服务端实现](../../hoshicore/mcp_server.py) · [本版更新](../../docs/agent_release.md)

