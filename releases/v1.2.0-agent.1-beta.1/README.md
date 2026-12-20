# HoshinoWeaver | 织此星辰 · Agent 适配版 v1.2.0-agent.1-beta.1

Agent 适配版首次提供安装包，包含主程序 HoshinoWeaver 和流星处理程序 HNW Argo。原有图形界面照常使用，不需要配置 AI 服务。

## 下载

| 程序 | 系统 | 文件 | 大小 |
| --- | --- | --- | --- |
| HoshinoWeaver | Windows 64 位 | [HoshinoWeaver_win_1.2.0-agent.1-beta.1.zip](https://github.com/minglinwang86/HoshinoWeaver/releases/download/v1.2.0-agent.1-beta.1/HoshinoWeaver_win_1.2.0-agent.1-beta.1.zip) | 383 MB |
| HoshinoWeaver | macOS 苹果芯片 | [HoshinoWeaver_macos-arm64_1.2.0-agent.1-beta.1.tar.gz](https://github.com/minglinwang86/HoshinoWeaver/releases/download/v1.2.0-agent.1-beta.1/HoshinoWeaver_macos-arm64_1.2.0-agent.1-beta.1.tar.gz) | 499 MB |
| HNW Argo | Windows 64 位 | [HNW-Argo_win_1.0.0-agent.1.zip](https://github.com/minglinwang86/HoshinoWeaver/releases/download/v1.2.0-agent.1-beta.1/HNW-Argo_win_1.0.0-agent.1.zip) | 407 MB |
| HNW Argo | macOS 苹果芯片 | [HNW-Argo_macos-arm64_1.0.0-agent.1.tar.gz](https://github.com/minglinwang86/HoshinoWeaver/releases/download/v1.2.0-agent.1-beta.1/HNW-Argo_macos-arm64_1.0.0-agent.1.tar.gz) | 610 MB |

全部文件的校验值见 [SHA256SUMS.txt](SHA256SUMS.txt)。暂无 Intel Mac 安装包。

## 安装

**Windows**　完整解压后运行 `HoshinoWeaver desktop.exe` 或 `HNW Argo.exe`，不要只取出单个文件。程序没有数字签名，系统可能弹出提醒。

**macOS**　建议使用 macOS 15 或更高版本。文件夹名写有“macos13+”，但部分组件按 macOS 15 编译，13 和 14 上未经验证，可能无法打开。应用没有苹果公证，首次打开被拦截时，请到“系统设置 → 隐私与安全性”中选择仍要打开。安装包解压后约为下载体积的两倍。

**接入 AI 助手**　安装包自带 MCP 服务，无需另装 Python。把客户端配置中的 `command` 指向解压目录里的 `launcher.exe`（macOS 为 `launcher`），详见 [AI 助手与 MCP 指南](../../docs/agent.md)。

## 主程序接口手册

| 手册 | 内容 |
| --- | --- |
| [API 开发指南](API.md) | Python 调用、命令行 JSON、全部工作流参数 |
| [MCP 接入指南](MCP.md) | 客户端配置、完整对话流程、工具字典 |
| [运行示例](examples/) | 生成测试素材、调用 API、调用 MCP 的脚本 |
| 参数表 | [功能参数](功能参数.csv) · [MCP 工具参数](MCP工具参数.csv) · [MCP 与命令行对照](MCP与命令行对照.csv) |

手册按源码运行方式编写。使用安装包时，把命令里的 `python launcher.py` 换成解压目录中的 `launcher.exe`（macOS 为 `launcher`），无需安装依赖。Python 调用和示例脚本仍需要源码环境。

## Argo 接口手册

| 手册 | 内容 |
| --- | --- |
| [手册入口](argo/README.md) | 按用途查找章节 |
| [API 与命令行手册](argo/API.md) | 流星识别、人工审核、识别参数、质量评估 |
| [MCP 接入与审核助手](argo/MCP.md) | 客户端配置、权限、查漏检和误报的对话示例 |

Argo 以安装包形式提供，源码目前未公开。

## 主程序的变化

- **安装包自带 AI 助手接口**　解压后即可接入支持 MCP 的客户端。
- **缺少焦距时说明原因**　照片没有焦距信息导致对齐失败时，直接提示需要手动填写焦距。
- **读不出的照片会列出来**　任务结果写明跳过了哪些坏片，坏片不再影响曝光信息的统计。
- **天空照片的取舍可查**　对齐叠加会报告使用和排除的张数及原因。排除原因目前仍为英文。
- **强制取消后状态正确**　任务记录会正常结束，助手不会一直等待。

## Argo 的变化

- **安装包自带 AI 助手接口**　另附独立的命令行入口 `launcher`。
- **同一颗流星不再重复框选**　合并检测结果中的重复框。
- **合成图保持原始尺寸**　合成按照片原尺寸输出，亮度与原片一致。
- **错误提示指明出错的素材**　素材有问题时会写出具体是哪一项。
- **缺少焦距时说明原因**　提示内容与主程序一致。
- **后台任务更稳定**　Windows 上状态文件被其他程序短暂占用时会自动重试。

更早的 Agent 适配功能见[适配版发行说明](../../docs/agent_release.md)。

## 测试范围

- **Windows**　在一台电脑上用真实 JPG 星空照片和添加了模拟流星的测试图试用通过。
- **macOS**　通过了构建机上的自动检查，尚未在真实 Mac 上人工操作。
- **尚未覆盖**　没有用 RAW 原片完整跑过安装包流程，也未在没有独立显卡的电脑上测试。

## 其他说明

- 程序内显示的主程序版本号为 1.2.0-beta.0。
- 主程序安装包由源码提交 [2830f82](https://github.com/minglinwang86/HoshinoWeaver/commit/2830f824e1d56b5b85158ec9880889d9468b4912) 构建，版本标签指向同一提交。
- 包内附带独立的 FFmpeg 程序，适用其自身的许可证。
