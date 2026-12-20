# Agent 接口的集成与兼容

[R20 序列处理、审核与批量导出指南](sequence.md)

审阅时先看 launcher.py 的分派、hoshicore/agent/cli.py 的参数转换，再跟随 service.py 到具体操作。mcp_server.py 负责工具声明和调用。命令行可以在未安装 MCP 的环境中使用。修改参数时同步检查预演、写入授权、后台任务和两种调用方式的返回数据。

启动参数共用的解析逻辑位于 engine/launcher_inputs.py。全天域请求由 agent/allsky_render.py 处理，投影和流星微调保留在 engine/。

接口实现和协议放在 hoshicore/agent/。产生相同结果的图像处理、工作流和数据模型在原有核心目录维护。只复制接口目录无法带走启动入口、依赖和底层功能。接口变更请连同 [调用说明](agent.md)、测试和兼容入口一起审查。

## 兼容路径

旧调用方可继续使用原入口。新增调用统一引用右栏。移除转发前要先核查脚本、任务进程和外部使用者。

| 旧入口 | 实现位置 |
| --- | --- |
| hoshicore.engine.ai_protocol | hoshicore.agent.ai_protocol |
| hoshicore.engine.cli_catalog | hoshicore.agent.cli_catalog |
| hoshicore.engine.frame_review | hoshicore.agent.frame_review |
| hoshicore.engine.job_events | hoshicore.agent.job_events |
| hoshicore.engine.mask_actions | hoshicore.agent.mask_actions |
| hoshicore.engine.review_advice | hoshicore.agent.review_advice |
| hoshicore.engine.review_box | hoshicore.agent.review_box |
| hoshicore.engine.review_metrics | hoshicore.agent.review_metrics |
| hoshicore.engine.service | hoshicore.agent.service |
| hoshicore.engine.allsky_render | hoshicore.agent.allsky_render |
| hoshicore.mcp_server | hoshicore.agent.mcp_server |

## 验证

按仓库的开发说明安装依赖并准备本地算子。在源码根目录执行以下命令，再运行完整测试。检查旧路径、命令帮助、无 MCP 的启动及工具行为。

~~~sh
python launcher.py --help
python -m pytest -q tests/agent tests/engine
~~~

重点查看 tests/engine/test_mcp_server.py、tests/engine/test_service.py 和 tests/agent/test_agent_layout.py。
