# HoshinoWeaver · R18 工程说明

**适用分支**　`agent-adapted`　·　2026-12-20　·　[用户更新](../README.md#r18)　·　[Agent 操作手册](agent_manual.md)

## 版本与评审范围

本次适配在上游 `main` 的 `6c9dd358` 上验证。分支源码从 [ea2af35](https://github.com/minglinwang86/HoshinoWeaver/commit/ea2af35f4982ddd6fd5ca0a617c5ec548214ee45) 更新到 [3e40ff3](https://github.com/minglinwang86/HoshinoWeaver/commit/3e40ff33bf2f16c159c6f8ed4b4f7ee7ff69a998)，相对上一版涉及 107 个路径。合并无文本冲突。第一父提交保留原分支历史，第二父提交 `e8e96ca4` 是测试合并。`releases/` 保留原有历史说明和校验文件，其余路径与测试树一致。R18 是本轮源码标识，安装包和标签未随之更新。

主程序负责星空预处理、独立流星层构图和审核数据分析。流星工程的检测与写回由 Argo 负责。本页仅覆盖当前仓库的实现、测试和维护接口。

## 从用户请求追到实现

| 维护区域 | 阅读入口 | 修改前应确认 |
|---|---|---|
| 启动和协议 | `launcher.py`、`hoshicore/engine/launcher_inputs.py`、`hoshicore/agent/cli.py` | 保留已有 YAML 入口，CLI 可以在未安装 MCP 时运行 |
| 服务与工具 | `hoshicore/agent/service.py`、`hoshicore/agent/mcp_server.py` | 同一请求经过相同的参数校验与预演。目录权限、覆盖、任务状态和取消行为保持一致 |
| 工作流 | `hoshicore/dag/`、`hoshicore/engine/` | 修改工作流时同步检查输入、路线、默认值、可选参数和 `schema --all` 输出 |
| 全天域构图 | `hoshicore/agent/allsky_render.py`、`hoshicore/engine/allsky.py`、`hoshicore/engine/meteor_placement.py` | 接口层解析请求，核心层处理投影、位移和裁切。校验同构图参考尺寸与非零像素覆盖 |
| 读图与几何 | `hoshicore/component/image_io.py`、`hoshicore/component/norma/` | 核对解码库、像素比例、长序列跨段连接和超广角映射的有效范围 |
| 审核辅助 | `hoshicore/agent/` 中的 `frame_review`、`review_advice`、`review_box`、`review_metrics` | 输入来自导出的 JSON。重复亮线仅供复核，不自动修改工程。预览坐标要换算回原图 |

新接入代码放到 `hoshicore/agent/`，图像算法由核心层维护。协议、任务事件、蒙版动作与审核模块随本仓库独立提供。保留兼容转发，不引入跨仓库运行时导入。参见[接口迁移表](agent_integration.md)、[工作流与 MCP](agent.md)及[全天域构图](allsky.md)。

## 评审时重点复现

1. **命令行与 MCP**　查询六条工作流，比较同一路线的输入和参数。默认 MCP 提供 18 个工具，受控设置写入开放后最多 19 个。检查未授权路径、输出冲突、取消和中断后查询。
2. **投影和层位置**　用调平的 2:1 全景做重投影，再在已有画布测试独立图层。比较无偏移、跨边界、地景遮挡、预览与成品像素换算。画外射线不能经畸变映射折返到画内。
3. **长序列**　同时覆盖跨段可以连接和真实断开的情况。保留已正常求解的段。仍无法连接时，错误应定位到具体位置。
4. **RAW**　使用项目适配的解码环境检查 NEF、NRW、ARW、SRF、SR2 和已合成 ARQ。此前验证过的样片不代表全部固件或压缩设置，普通依赖安装也可能使用不同版本的 LibRaw。

## 测试与复查

Linux、Python 3.11.18、离屏 Qt 下的完整回归。下列数字按后端分别统计。

| 后端 | 通过 | 跳过 | 失败 | 警告 |
|---|---:|---:|---:|---:|
| GCC CPU | 1,955 | 248 | 0 | 26 |
| NumPy | 1,955 | 248 | 0 | 29 |
| CUDA | 2,083 | 117 | 0 | 27 |

跳过项与平台、硬件和权限有关。先检出对应源码、完成 LFS 检出并构建依赖和本地算子。下列比较固定到源码合并提交，后续文档提交不会影响结果。

~~~sh
git diff --exit-code 3e40ff3^2 3e40ff3 -- . ':(exclude)releases/**'
git diff --exit-code 3e40ff3^1 3e40ff3 -- releases/
python launcher.py commands
python launcher.py schema aligned_stack --all
python -m pytest -q tests/agent tests/engine
python -m pytest -q tests
~~~

下一步需要在 Windows 与 macOS 实际安装包中验证命令行、MCP 和解码，并用真实整夜序列和广角全景复核。模拟用例通过不能替代这些验收。
