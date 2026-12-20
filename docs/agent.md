# HoshinoWeaver | AI 助手与 MCP

**分段审核与成品核对**　可直接审核 RAW 裁片、回读竖拍构图并比较多张底图。用 `sequence-report` 或 MCP `report_sequence` 对照原始帧号、重叠目标、实际入画数和成品校验。主程序使用已有检测记录和已准备的画布或图层。

[R20 序列处理、审核与批量导出指南](sequence.md)

[R18 用户更新与首次连接](../README.md#r18) · [Agent 操作手册](agent_manual.md) · [团队工程说明](engineering_r18.md)

[全景流星雨与位置微调命令](allsky.md)

> 检查昨晚的星空连拍，先告诉我有没有坏片和输出冲突。以第一张为参考，对齐后做均值叠加，保留原片。

## 第一次使用

连接支持 MCP 的 Agent 后，可以用对话让它检查素材、选择处理路线、预演参数、启动任务、回看结果。Agent 负责理解要求和组织调用，实际读图、识别、对齐和输出由本机程序完成。工具数表示可调用的入口，多个工作流或工程操作可以共用一个入口。

**接入方式**　程序提供本机 stdio 服务。先安装各自的项目依赖，再在对应 Python 环境中安装可选依赖。客户端的启动程序选用该环境的 Python，首个参数填写 launcher.py 的绝对路径。下面的路径仅为示例，请换成现有目录。

~~~sh
python -m pip install "mcp>=2.4,<3"
~~~

**数据范围**　只开放这次使用的素材、工程和输出目录。服务本身不需要开放网络端口。预览图、路径、审核信息和诊断结果可能交给调用客户端，使用远程模型前请确认可以传输这些内容。

客户端支持 `mcpServers` 时，可参考下列配置。把 Python、启动脚本、素材及输出目录改成实际的绝对路径。程序在 Linux 容器里运行时，示例路径指容器内可见的位置。客户端也需能在同一环境启动命令。

~~~json
{
  "mcpServers": {
    "hoshinoweaver": {
      "command": "/opt/astro/bin/python",
      "args": [
        "/opt/HoshinoWeaver/launcher.py",
        "mcp",
        "--allow-root",
        "/data/night",
        "--allow-root",
        "/data/results"
      ]
    }
  }
}
~~~

**使用安装包**　自 2026-12-19 之后构建的安装包自带 MCP，无须安装 Python 或上面的依赖。把 `command` 换成安装目录中 `launcher.exe` 的绝对路径（macOS 为 `launcher`），并从 `args` 中去掉 launcher.py 一项，其余参数不变。

~~~json
{
  "mcpServers": {
    "hoshinoweaver": {
      "command": "D:\\HoshinoWeaver\\launcher.exe",
      "args": ["mcp", "--allow-root", "D:\\照片\\night"]
    }
  }
}
~~~

保存并重新连接后，先让助手执行 `list_workflows → get_workflow_schema → check_inputs → plan_run`。这一步检查读取和预演，暂不提交任务。

先查 `list_workflows`，再向 `get_workflow_schema` 传入 `{"workflow":"aligned_stack","routes":{"align_mode":"bundle"},"include_advanced":true}`。检查文件列表与实际镜头参数后预演。长序列分段修复自动生效，不需要指定锚帧编号。下面的 FITS 示例演示另一条直接对齐路线。

## 工具与实际请求

默认提供 **27 个工具**。启动端逐项允许更改设置后，最多 **28 个**。可执行堆栈降噪、校准叠加、对齐叠加、延时降噪、星轨叠加和星轨延时这 6 个内置工作流。下面的例子允许读写两个目录，默认不开放全局设置写入。

~~~sh
python /opt/HoshinoWeaver/launcher.py mcp --allow-root /data/night --allow-root /data/results
~~~

| 对 Agent 说 | 调用工具 | 能得到什么 |
| --- | --- | --- |
| 用天空蒙版遮挡地景，单独移动一条流星 | render_allsky | 可从球图重投影，或在原画布上按编号移动独立图层。 |
| 先看这台机器能跑哪些流程 | diagnose、list_workflows、get_workflow_schema | 核对运行环境、模型和依赖。选定工作流及路线后查询默认值、范围和启用条件，include_advanced 可展开高级参数。 |
| 检查这批素材，先不要出图 | check_inputs、plan_run | 可用 deep 深查输入。预演会列出不可读文件、活动参数、资源和输出冲突。先检查 runnable 和 problems。 |
| 生成天空蒙版，把山脊漏掉的地方修一下 | create_sky_mask、edit_sky_mask | 可设阈值、反相、查看天空占比与叠色预览，按画笔动作修正遮罩。 |
| 按刚才的方案叠加，告诉我进度 | start_run、get_run_events、get_run | 用同一请求启动，获取 job_id。按 next_cursor 续读进度，查询终态、警告、成品路径。 |
| 找回上次任务，或停止仍在执行的任务 | list_jobs、cancel_run | 在相同授权目录下找回任务编号，发出取消请求后再查询最终状态。找回记录不会恢复已中断的计算。 |
| 放大右上角，看看星点有没有重影 | preview_image | 可选局部裁片、拉伸和最长边，返回 JPEG 预览及图像统计。 |
| 帮我复查 Argo 的漏检和疑似眩光 | review_meteor_frames、review_meteor_candidates、evaluate_meteors | 接收 Argo 的逐帧页、候选页或评估批次，按理由排序并复算评估。正式决定仍在 Argo 提交。 |
| 查询默认设置，批准后只改指定项 | list_settings、set_setting | 通过 --allow-setting 逐键授权可写设置。工具不开放任意外部程序路径。 |

**从 FITS 到成品的例子**　可以说“用第一张当参考，先看预演，确认没有输出冲突后再叠加”。Agent 查询 aligned_stack 的 simple 路线，检查素材，然后把下面的对象作为 plan_run 和 start_run 的 request 参数。

~~~json
{
  "workflow": "aligned_stack",
  "routes": {"align_mode": "simple"},
  "inputs": {"fnames": ["/data/night/a.fits", "/data/night/b.fits"]},
  "configs": {
    "align_mode.simple.align_base": "/data/night/a.fits",
    "output_filename": "/data/results/stack.png"
  }
}
~~~

启动前还可选择是否跳过不可读文件、创建目录或覆盖现有输出。预演和正式执行应使用相同选项。完成后通过 get_run 查看输出路径和警告，再用 preview_image 检查成片。

## 写入范围与任务恢复

默认配置可以向允许的目录输出文件。请预留新的输出路径，确认后再调用 `start_run`。需要修改长期设置时，由启动方通过 `--allow-setting` 逐项指定允许的键。未开放时可在本次工作流请求中传入适用的临时参数。

[工作流示例与助手操作规则](../skills/hoshinoweaver/SKILL.md)

运行结果的 `frames.input` 为原始输入张数，`skipped` 统计预检和解码时跳过的坏片，有跳过项时 `skipped_files` 按输入顺序列出文件。解码失败的照片不贡献曝光时间。联合对齐叠加另看 `frames.sky.used`、`excluded_count` 和 `excluded`（每项有 `file` 和 `reason`）。未能通过星点匹配与参考帧建立连接的照片可能仍参与地面叠加，不计入坏片。强制取消也以 `finished` 事件和 `cancelled` 状态结束。

断开后可以重新查询任务编号和最后状态。先检查任务是否已完成，再决定是否重试，避免重复出图。请求失败时检查响应中的 `ok`、`error` 和 `warnings`。对齐失败时，`error.message` 说明原因，`error.hint` 给出下一步。照片缺少焦距信息时，需由用户提供镜头实际焦距和裁切系数，可按机身型号查厂商规格或说明书。若找不到任务，先核对启动目录和授权根目录的顺序。

## 直接使用命令行

在源码目录中执行以下命令，检查支持的参数。命令行和 MCP 共用请求结构，命令行不要求安装 MCP。

~~~sh
python launcher.py commands
python launcher.py schema aligned_stack --all
~~~

[返回首页](../README.md) · [本分支发行说明](agent_release.md)

[开发者集成与兼容入口](agent_integration.md)
