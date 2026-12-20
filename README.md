<div align="center">

<h1><center> <img height=30 src="./imgs/HNW.jpg"> HoshinoWeaver | 织此星辰</center></h1>


[![GitHub release](https://img.shields.io/github/release/S-T-A-R-Laboratory/HoshinoWeaver.svg)](https://github.com/S-T-A-R-Laboratory/HoshinoWeaver/releases/latest) [![GitHub Release Date](https://img.shields.io/github/release-date/S-T-A-R-Laboratory/HoshinoWeaver.svg)](https://github.com/S-T-A-R-Laboratory/HoshinoWeaver/releases/latest) [![Github All Releases](https://img.shields.io/github/downloads/S-T-A-R-Laboratory/HoshinoWeaver/total.svg)](https://github.com/S-T-A-R-Laboratory/HoshinoWeaver/releases) 
[![license](https://img.shields.io/github/license/S-T-A-R-Laboratory/HoshinoWeaver)](./LICENSE) [![Tests](https://github.com/S-T-A-R-Laboratory/HoshinoWeaver/actions/workflows/test.yaml/badge.svg)](https://github.com/S-T-A-R-Laboratory/HoshinoWeaver/actions/workflows/test.yaml)

[**简体中文** | [English](./docs/README-en.md)]

</div>

## 简介

HoshinoWeaver (织此星辰, HNW) 是一个为天文摄影设计的通用图像预处理工具，支持创建渐隐星轨、图像对齐、图像堆栈等功能。在基础功能以外，HoshinoWeaver 还为上述功能添加了独创的优化与功能(去除星轨卫星线，消除星轨网格等)。你也可以为自己的后期场景自定义计算流程，并通过 HoshinoWeaver 一键运行，而不必在多个软件之间流转。

访问 [官网](https://hoshinoweaver.springcitystudio.top/) 以了解更多最新信息。

<a id="r19"></a>
<a id="r20"></a>

## Agent 适配版 R20 更新说明

**分段审核与成品核对**　可直接审核 RAW 裁片、回读竖拍构图并比较多张底图。用 `sequence-report` 或 MCP `report_sequence` 对照原始帧号、重叠目标、实际入画数和成品校验。主程序使用已有检测记录和已准备的画布或图层。

**让助手先检查整组照片，再决定如何处理。** 你可以直接说“检查这个目录的照片，列出拍摄间隔异常和镜头冲突，先不要合成”。助手可以通过本机命令行完成检查，也可连接 MCP。先运行 `python launcher.py commands`，检查 `data.sequence` 是否提供以下入口。

把 `{"images":"D:/night/photos"}` 保存为 `D:/night/check.json`，将示例目录换成自己的目录。

~~~powershell
python launcher.py sequence-check --request "D:/night/check.json" --allow-root D:/night --summary
~~~

连接本地 MCP 后，调用 `check_sequence`，工具参数用 `{"request":{"images":"D:/night/photos","summary":true}}`。

- **检查和试算**　`sequence-check` 标出未完成的下载、尺寸差异和拍摄断点。`alignment-probe` 在少量照片上比较镜头参数，完整序列仍需验证。
- **辅助审核**　`sequence-review` 按重复位置、轨迹及其他疑点整理候选，保留人工决定。`background-rank` 列出推荐底图和评分依据。
- **合成与导出**　`sequence-run` 支持预演和校验续算。主程序可以把已准备的全景底图、流星层和天空蒙版合成为成片，也可以直接处理已有画布。流星复核需要已有的检测记录。`export-batch` 可同时输出 JPG、PNG 和 TIFF。
- **定位每条流星**　`radiant-check` 或 MCP `check_radiant` 对照候选编号、主图像素、轨迹角度与天空占比。提供参考相机的天球标定后，还会列出赤经、赤纬和天球位置角。疑似离群项先列给你确认。
- **检查地景重影**　`seam-check` 或 MCP `check_seam` 测量已投影底图的重叠区错位。
- **问题修复**　关闭焦距优化后，长序列求解回退也保持焦距锁定。后台任务可用 `jobs status 任务编号 --summary` 查询进度、计数和首条失败信息。

[命令行与 MCP 完整示例](docs/sequence.md) · [Agent 操作手册](docs/agent_manual.md) · [首次连接](#r18)

<a id="r18"></a>

## Agent 适配版 R18 更新说明

2026 年 12 月 20 日　·　源码分支更新

**本仓库提供织此星辰主程序。** Argo 的命令需使用单独的 Argo 启动程序。

[Agent 操作手册](docs/agent_manual.md) · [MCP 接入指南](docs/agent.md) · [团队工程说明](docs/engineering_r18.md) · [公开版与最终版完整工作说明](docs/branch_work.md)

**现在可以在对话里让 AI 助手直接操作织此星辰和 Argo。** 你说出目标，助手调用本机程序检查照片、预演参数、启动任务并取回结果。织此星辰负责对齐、叠加、星轨和延时。Argo 负责检测流星、对照邻帧、辅助审核并合成流星雨。使用图形界面时无需配置助手。

> **先选一种接法。** 助手能在你的电脑上运行命令，直接用方式一，**无需 MCP**。助手支持添加本地工具，想长期使用，可选方式二。普通网页聊天窗口若没有本地工具权限，无法直接操作电脑里的软件。

### 方式一　把启动程序的路径告诉助手

在软件目录找 `launcher.exe`（Windows）或 `launcher`（macOS，通常在 `.app` 旁）。保留同目录的其他文件。复制完整路径，把下面一句发给能用本机终端的 Agent。只安装一套软件时，选对应的一句即可。

**织此星辰**

> 请用本机命令行运行 "D:\HoshinoWeaver\launcher.exe" 的 commands 和 workflows，告诉我能做哪些任务。先不要读照片或生成文件。以后我说“织此星辰”时，请调用这个程序。

**Argo**

> 请用本机命令行运行 "D:\HNW Argo\launcher.exe" 的 argo commands 和 argo capabilities，告诉我能否检测、审核和导出流星。先不要改工程。

把路径换成自己的。想手动确认连接，也可以在 Windows PowerShell 执行对应命令。

~~~powershell
& "D:\HoshinoWeaver\launcher.exe" workflows
& "D:\HNW Argo\launcher.exe" argo capabilities
~~~

macOS 在终端内输入带引号的 `launcher` 完整路径，后接相同参数，省去开头的 `&`。使用源码时，在已装好项目依赖的对应目录运行以下命令，每行对应一套程序。

~~~sh
python launcher.py workflows
python launcher.py argo capabilities
~~~

看到主程序结果中有 `aligned_stack`，或 Argo 结果中有 `meteor_review`，且 `ok` 为 `true`，就说明该程序可以接收调用。让助手查参数时，主程序用 `schema aligned_stack --all`，Argo 用 `argo capabilities --operation meteor_review`。

### 方式二　在助手里添加本地 MCP 工具

MCP 让助手从工具列表中选择操作。打开客户端的 MCP 设置，添加本地 **stdio** 服务。无需填写网址或开放端口。按下表填入启动程序和参数，路径改为你电脑上已存在的目录。

| 服务名 | 启动程序示例 | 参数，按顺序逐项填写 |
|---|---|---|
| `hoshinoweaver` | `D:\HoshinoWeaver\launcher.exe` | `mcp`、`--allow-root`、`D:\照片\night`、`--allow-root`、`D:\照片\results` |
| `argo` | `D:\HNW Argo\launcher.exe` | `argo`、`mcp`、`--allow-root`、`D:\照片\night` |

<details>
<summary>展开可复制的 MCP 配置（Windows）</summary>

支持 `mcpServers` 的客户端也可直接用下面的 JSON。已有配置时只合并需要的服务，保留原有条目。只装一套就删去另一项。Windows 在 JSON 中每个反斜杠写两次。

~~~json
{
  "mcpServers": {
    "hoshinoweaver": {
      "command": "D:\\HoshinoWeaver\\launcher.exe",
      "args": ["mcp", "--allow-root", "D:\\照片\\night", "--allow-root", "D:\\照片\\results"]
    },
    "argo": {
      "command": "D:\\HNW Argo\\launcher.exe",
      "args": ["argo", "mcp", "--allow-root", "D:\\照片\\night"]
    }
  }
}
~~~

</details>

macOS 将 `command` 换成实际的 `launcher` 路径，素材和输出也改用本机路径。源码用户需要在项目环境安装可选 MCP 依赖，再把 `command` 换成该环境的 Python 绝对路径，将对应的 `launcher.py` 绝对路径插到 `args` 第一项。保存后重新连接，再发一句话验证。

> 请实际调用织此星辰的 list_workflows 或 Argo 的 argo_capabilities，告诉我工具返回了什么。若未连接，请报告错误，先别运行处理任务。

**权限怎么给？** 只开放本次使用的目录。主程序可在授权目录内生成文件。示例中的 Argo 只开放读取和预演，导出时由启动端增加 `--output-root` 和输出目录。写回工程还要指定 `--project-root`、工程目录并单独批准具体计划。预览图可能传给使用中的模型，分享前请确认范围。

### 连通后，试做第一件事

- **星空叠加**　“请检查 `D:\照片\night` 里的连拍，以第一张为参考做星点对齐叠加。先报告坏片、需要的空间和输出冲突。等我确认后，再把成品另存到 `D:\照片\results`，给我看预览。”
- **流星审核**　“请打开 `D:\照片\night\night.json`，列出最需要复核的 10 条候选。疑似起雾眩光的，给我看同一位置的前后帧。保留人工决定，先不写回。”

**连不上时**　先检查助手能否访问程序和素材所在的电脑或容器。确认选中了 `launcher`，Argo 的参数以 `argo` 开头。若命令行能返回结果但 MCP 没有工具，检查服务参数、目录和 MCP 依赖，重新连接。若命令不存在，先核对版本。

> R18 已更新到源码分支。这次没有发布新安装包。已安装版本的功能以实际查询结果为准。若目录里没有 `launcher`，请使用带命令行入口的完整安装包或准备好依赖的源码环境。

<details>
<summary><strong>展开完整用户更新说明 · 全景流星雨、流星位置微调、人工审核、整夜对齐与 RAW 兼容性</strong></summary>

### 先选对程序

| 你手里的素材与目标 | 建议从这里开始 |
|---|---|
| 一组星空照片，想降噪、叠加、合成星轨或做延时 | 织此星辰。可先检查坏片，再选参考帧和天空蒙版 |
| 一整夜的连拍，想找流星、排除干扰、做流星雨 | Argo。先按机位和镜头分组，再检测、审核、对齐、提取和合成 |
| 已经拼好的 360° 全景，想做圆形天空 | 织此星辰。输入调平的 2:1 等距柱状全景，由助手或命令行完成投影 |
| 多组底图和流星，想检查拼接缺口或微调构图 | Argo。指定全景底图组，先看没有移动过流星的预览 |

### 这次更新了什么

#### 01　把整片夜空放进一张照片

可选择**等距鱼眼**或**立体投影**，比较地平线附近景物的形状和拉伸程度。默认输出约 4,000 × 3,846 像素。织此星辰支持保留输入的 8 位或 16 位深度。Argo 可以用单张或多张底图，也可以只渲染背景，先检查拼接是否完整。

如果球形底图周围出现相互交叉的长弧，本次修正了镜头畸变映射折返、把画外内容重新投进画面的情况。**请用原始素材重新渲染。** 已经导出的照片不会自动改变。反馈中的原始工程尚未逐帧复测。

#### 02　流星跑到黑边或山脊上，先检查这三件事

| 看到的现象 | 建议处理 |
|---|---|
| 天空边缘缺了一块，流星伸到黑色区域 | 先看底图覆盖。Argo 默认裁去缺少底图覆盖的流星像素。想保留完整轨迹，可补充有重叠的底图，或调整方向和视场 |
| 流星穿过山体、树木或建筑 | 检查天空蒙版。底图在这里有画面，仍需标明哪些地方属于地景 |
| 只想让某一条流星稍微挪开 | 先保存原位版，指定流星编号、预览尺寸和移动量。导出时沿用同一组调整值 |

例如，在宽 2,000 像素的同构图预览上向右移 12 像素、向上移 6 像素，输出宽 4,000 像素时会换算成右移 24、上移 12。Argo 保留原来的审核框和决定。

**微调只用于艺术构图。** 用于观测分析时请保留真实位置。只有一张已经合成好的 JPEG 时，需要找回原始工程或独立流星图层才能单独移动。整条轨迹已经在画布之外时，先调整视场。

#### 03　Argo 更方便整理多机位、横竖混拍素材

- 可以自动分组，并检查跨组重复素材。慢速存储上的素材读取放到独立进程，导入时可以查看进度和停止任务。
- 改进候选切换、审核快捷键和缩放预览。全景构图可显示或隐藏零度参考线。
- 新工程格式 v7 统一处理横竖幅。旧工程转换时会尽量保留候选框、人工决定、蒙版和连接点。部分方向发生变化的组需要重新对齐和提取。

**打开旧工程前，先复制工程文件并保留原片。** 首次覆盖 v6 文件时，Argo 会在旁边保存 `.v6.bak` 备份。能安全转换的 v5 文件请另存为 v7。如果原片暂时离线，先重新连接素材，再核对框和蒙版位置。复制工程文件不会自动复制所有原片。

### 适配版还有哪些实用功能

#### 流星太多，先让助手找出最值得看的几张

> “把最需要复核的候选排在前面。连续几张都在同一个位置发亮的，给我看局部和前后帧。已经确认的保留，先别改工程。”

助手能把临近识别阈值、反复出现在相同位置、缺少邻帧证据的候选列出来，也能查找漏检帧。镜头起雾、眩光和固定反光都可能造成重复亮线，仍需看图判断。你可以指定补框、改框、保留或排除，再确认要写回的变化。没有看到照片时，助手只能根据记录给出初筛建议。

#### 整夜拍摄遇到“锚帧无法连通”

程序会尝试找回跨过分段边界的有效星点匹配。Argo 将同一组的失败原因集中显示，避免一条错误反复出现在很多张照片下面。遇到这类报错，可以先这样排查。

1. 复制工程，先用原参数重试。大量 ARW 文件同时出现在报错列表里，也可能只有一处对齐中断。
2. 查看出错时段附近的照片。晨光、云雾或遮挡可能让相邻画面失去共同星点。
3. 在 Argo 中开启辅助帧，可试用最大时间间隔 **60–120 秒**、最大帧序间距 **10–20 张**。相机及镜头信息准确时，再尝试暂时关闭焦距、畸变和光心优化作对照。

如果两段确实没有共同星点，可能需要分段处理，或暂时剔除天亮后星点不足的照片。

#### 尼康和索尼 RAW 兼容性

以下是当前适配版累计覆盖的变化。能否解码还取决于实际安装的 RAW 解码组件。

| 品牌 | 增加或改善的兼容范围 |
|---|---|
| 尼康 | 新增 Z5 II、Z50 II、ZR、COOLPIX P1100 机型记录。改善 Z6 III、Z8、Z9、Z f 的 HE／HE★ 压缩兼容，以及 D1X 的非方形像素处理 |
| 索尼 | 新增 α1 II、α7 V、α7R VI、ILCE-6100A、ILCE-6400A、RX1R III、RX100 VIIA 机型记录。改善 DSLR-A100 异常拍摄信息处理 |

支持导入 NEF、NRW、ARW、SRF、SR2 和已经合成的 ARQ。当前不能从多张像素位移 ARW 生成 ARQ。此前在适配解码环境中验证了 112 份尼康和 129 份索尼样片。ILCE-6100A 仍缺独立样片，尚未覆盖每种固件、尺寸和压缩档。处理整晚素材前，建议先从相同拍摄设置中试读几张。

### 可以直接这样告诉助手

- **星空降噪**　“先检查所有原片和输出目录。第一张作参考，对齐星点后做均值叠加。遇到坏片先告诉我，保留原片。”
- **审核漏检**　“找出没有候选的帧，按拍摄顺序抽几张让我看。把你无法确定的单独列出来。”
- **全景成片**　“先给我看没有移动流星的版本，标出缺底图和被裁切的地方。等我确认后，再单独导出一份 16 位 PNG。”

助手可以通过本机命令行直接调用程序，也可以接入 MCP。图像运算在本机执行。使用联网助手前，请确认它是否需要接收缩略图或原片。未保存的窗口状态、最终艺术取舍和外部软件中的操作仍需由你核对。

</details>

## 功能一览

### AI 助手与 MCP

从检查素材、制作天空蒙版，到对齐叠加、星轨合成和延时输出，现在可以用自然语言安排这些步骤。比如，你可以告诉助手

> 检查昨晚的星空连拍，先告诉我有没有坏片和输出冲突。以第一张为参考，对齐后做均值叠加，保留原片。

助手通过本机命令行或可选的 MCP 服务调用程序。任务由本机处理，可先预演，再查看进度和成品。使用原来的图形界面无需配置 AI 服务。

[Agent 适配版发行说明](docs/agent_release.md) · [接入 AI 助手、配置 MCP 与示例](docs/agent.md)

### 星轨叠加

将多张连续拍摄的图像合成为一张完整星轨照片。

| 模式 | 适用场景 | 说明 |
|------|----------|------|
| **最大值叠加** | ISO 较低、噪声少、未做镜头校正 | 逐像素取最大值，速度极快。支持渐入渐出效果 |
| **噪声均匀化** | 高ISO拍摄、有亮光干扰，应用镜头校正等场景 | 在最大值叠加基础上自动校正空间噪声不均，可融合均值地景 |

可选增强：去除卫星线 / 缩星

### 堆栈降噪

多张图像直接叠加求统计值，适合模拟慢门（流云、流水、平滑海面）以及固定场景的降噪叠加。支持均值、Sigma 裁剪、中位数、Huber 均值等多种稳健统计算法。

### 星点对齐叠加

将多张星空照片按星点对齐叠加，产出高信噪比的星空图像。

| 能力 | 说明 |
|------|------|
| **自动对齐** | 检测星点并对齐旋转误差，支持透视变换和畸变优化两种模型 |
| **联合对齐** | 使用同一相机拍摄时支持联合对齐，一致性更好，速度更快 |
| **天地分离** | 通过遮罩分别处理天空和地面，天空按星点对齐叠加降噪，地面独立叠加保留细节 |
| **灵活的叠加算法** | 天空和地面可分别选用不同的叠加算法（均值 / Sigma 裁剪 / 中位数 / Huber 均值） |

> 详细的参数说明和使用指引请参阅 [用户手册](./docs/manual/manual_cn.md)。

### 延时对齐降噪

将序列图像按照每张图像的星点分别对齐叠加，产出高信噪比的降噪延时序列。
| 能力 | 说明 |
|------|------|
| **联合对齐** | 使用联合对齐算法，一致性更好，长序列一致性稳定 |
| **灵活的叠加算法** | 天空和地面可分别选用不同的叠加算法和叠加窗口，高度自定义支持 |

### 星轨延时

将序列图像按照顺序计算，合成为逐帧变化的星轨序列。

| 模式 | 适用场景 | 说明 |
|------|----------|------|
| **滑窗最大值** |简单快速的完整星轨效果|每张图像均逐像素取最大值，速度极快，适合创建简单的星轨效果。|
| **指数衰减** |快速的渐出星轨效果|历史图像使用指数衰减，速度极快，适合创建渐出星轨效果。|
| **渐入渐出** |为每帧图像保留渐入渐出星轨效果|每张图像均呈现为渐入渐出，速度较慢，效果自然。|


### 支持的文件格式

| 支持程度 | 格式类型 | 备注 |
| --- | --- | --- |
| **完整支持** | TIFF, JPEG, PNG | 保留 EXIF 信息与色彩配置文件 |
| **RAW 支持** | CR2, CR3, ARW, NEF, DNG, RW2, RAF, ORF | 基础解析（不支持 XMP 调整） |
| **基础支持** | BMP, GIF, FITS | 仅读入像素数据 |


## 快速上手

### 运行发行版本

目前的最新版本是 `v1.1.0 "Lyra"`。可以从 [官方网站](https://hoshinoweaver.springcitystudio.top/) 或 [GitHub Release 页](https://github.com/S-T-A-R-Laboratory/HoshinoWeaver/releases) 获取。下载安装后，双击运行 `HoshinoWeaver.exe` 即可启动图形界面。

> [!NOTE]
> 
> **基本使用流程：**
> 
> 1. **选择工作流** — 根据预期结果（星轨 / 降噪 / 星点对齐）选择对应工作流
> 2. **导入图像** — 选择待处理的图像序列
> 3. **准备遮罩**（按需） — 部分功能需要一张标注天空/地面分界的黑白遮罩图像
> 4. **调整参数** — 选择模式并配置参数，初次使用保持默认即可
> 5. **执行输出** — 设置输出路径和格式，点击执行
> 
> 详细的参数说明与操作指引请参阅 [用户手册](./docs/manual/manual_cn.md)。

### 从源码运行

- 至少需要 Python >= 3.10 的环境。
- 在项目目录下运行 `pip install -r requirements.txt` 安装依赖包。
- macOS 需先运行 `brew install inih brotli gettext`，`pyexiv2` 依赖这些库；缺少时程序仍可启动，但不读写 EXIF 和色彩配置文件。
- Intel Mac 需要 macOS 14 或更高版本和 Python 3.11–3.13。依赖会自动选用仍提供 Intel 安装包的最后版本（`onnxruntime` 1.23.2、`rawpy` 0.25.1）。
- 运行 `python "HoshinoWeaver desktop.py"` 启动图形界面，或运行 `python launcher.py --help` 查看 CLI 的运行参数。
- 项目包含可选的 C++/CUDA 加速算子，可以通过 `python csrc/build_ops.py` 构建加速算子。无编译环境时会自动回退到 NumPy 实现。

#### 命令行（CLI）

```powershell
python launcher.py <pipeline.yaml> [image_dir] [--route KEY=VALUE] [--input KEY=VALUE] [--config KEY=VALUE]
```

`--input KEY=VALUE` 的 `KEY` 是 pipeline YAML 中声明的输入名（如 `fnames`、`light_fnames`），`VALUE` 支持三种写法：

| 写法 | 含义 |
|------|------|
| `D:\lights` | 目录：展开为目录内经文件名排序的受支持图像 |
| `@lights.txt` | 清单文件：一行一个路径（UTF-8，支持空行与 `#` 注释），顺序即投递顺序 |
| `["a.tif","b.tif"]` | JSON 数组：显式路径列表 |

`@清单文件` 适合超长输入集（规避命令行长度上限）或固定"前 N 帧"。清单内的相对路径按**启动 launcher 时的当前目录**解析，建议直接写绝对路径。`--route` 选择路由（如 `--route stacker=sigma_clip`），`--config` 覆盖全局配置（如 `--config output_filename=D:\out\stack.tif`）。完整参数以 `python launcher.py --help` 为准。


自动化运行可设置 `--preflight {ask,apply,ignore,abort}`：默认 `ask` 交互询问，其余模式分别自动应用建议、忽略警告继续或中止。`--log-path PATH` 指定日志文件；`--no-progress` 关闭进度条。

```powershell
python launcher.py <pipeline.yaml> --inspect
```

`--inspect` 仅显示工作流参数 schema 后退出，不启动处理。

#### JSON 命令与 AI 助手

用 `python launcher.py workflows` 列出流程，`python launcher.py schema startrail` 查询请求格式。先用 `plan --request request.json` 核对输出和预检，再用 `run --request request.json --detach` 后台运行。通过 `jobs status 任务编号` 确认最终结果。

[操作指南](skills/hoshinoweaver/SKILL.md)提供完整示例、路径授权、预览及本机 MCP 配置。MCP 是可选依赖，使用 `python launcher.py mcp --allow-root 允许目录` 启动。

## 技术特性

以下特性使 HoshinoWeaver 能够在普通硬件上高效处理大量高分辨率图像：

- **流式处理**：帧数据逐张流过管线，无需同时加载所有图片，低内存即可处理大批量高像素素材。
- **并行计算加速**：通过 OpenMP 多线程和可选的 GPU 加速提高计算效率。
- **DAG 算子引擎**：处理流程基于有向无环图驱动，通过 YAML 自由定义。你可以像搭建积木一样组合出自定义工作流，也可以开发新的算子扩展处理能力。


### 相关文档

| 文档 | 内容 |
|------|------|
| [技术架构](./docs/README.md) | hoshicore 引擎层、算子层、队列机制、多进程执行等详细设计 |
| [DAG 节点定义规范](./docs/dag_node_definition.md) | YAML DAG 完整语法规范 |
| [C++ 算子构建](./csrc/README.md) | C++/CUDA 自定义算子的构建、平台策略、新增算子指南 |
| [性能基准测试](./bench/README.md) | Benchmark 套件使用说明 |
| [用户手册](./docs/manual/manual_cn.md) | 面向用户的完整功能与参数说明 |

## 附录

### 许可证

本项目基于 [MPL-2.0](./LICENSE) 协议开源。

### 致谢

* 星点对齐算法改进自 [LoveDaisy/star_alignment](https://github.com/LoveDaisy/star_alignment/)。
* 感谢所有为本项目提供样片与建议的摄影师。

### 为什么叫 HoshinoWeaver？

**Hoshino** 代表我们的目标（与致敬）；**Weaver** 代表我们的方式。

> "数字时代的摄影不再仅仅是捕捉，更是对数据的重新编织。我们希望通过这个工具，让每一位摄影师都能精密地控制每一根'数据经纬'，最终织出一幅属于自己的星河长卷。"

## Stargazers

[![Stargazers over time](https://starchart.cc/S-T-A-R-Laboratory/HoshinoWeaver.svg?variant=adaptive)](https://starchart.cc/S-T-A-R-Laboratory/HoshinoWeaver)

## 开发版接口与更新

[回到 R18 用户更新](#r18) · [Agent 操作手册](docs/agent_manual.md) · [MCP 接入指南](docs/agent.md) · [团队工程说明](docs/engineering_r18.md)
