# HoshinoWeaver 织此星辰 · Agent 适配版完整工作说明

本说明比较两个固定的源码快照。**最主要的变化是 Agent 可以直接调用本机程序**，从询问可用参数、检查原片、预演方案，到启动任务、查看结果，既可以只用命令行，也可以接入 MCP。桌面用户仍可沿用原有工作方式。

| 检查点 | 仓库与分支 | 固定源码 |
|---|---|---|
| A　公开仓库版本 | S-T-A-R-Laboratory/HoshinoWeaver · `main` | [`6c9dd358`](https://github.com/S-T-A-R-Laboratory/HoshinoWeaver/tree/6c9dd358dd521a45b1e491608655cb07ed4b7c66) |
| B　Agent 适配版最终版本 | minglinwang86/HoshinoWeaver · `agent-adapted` | [`1cb2546`](https://github.com/minglinwang86/HoshinoWeaver/tree/1cb254606d6b7aaa3ddb3f137ae62d2d9bb4c6fd) |

范围是 A 到 B 最终保留的程序、配置、构建和文档差异。历史发行资料、测试目录及专用测试工作流不计入。按 Git 相似度识别重命名，共 **117 项，新增 57 项、修改 58 项、重命名 2 项**。同一功能可能横跨多个文件。本文及其导航链接位于两个快照之外，便于以后复核时得到同样的结果。

[首次接入](../README.md#r20) · [Agent 操作手册](agent_manual.md) · [接口迁移表](agent_integration.md) · [逐文件清单](#files)

## 一眼看懂分支差异

| 使用场景 | A · 公开仓库 | B · 最终版本 |
|---|---|---|
| 让助手运行软件 | 已有图形界面、YAML 命令行和参数检查 | 增加结构化命令、可选的本地 MCP 服务、任务预演和后台管理 |
| 配置叠加与延时 | 已提供多种处理流程 | 六条内置工作流可由助手按路线查询、传参和执行，参数、默认值与输出约束可读取 |
| 导入整夜素材 | 由不同入口识别格式，读图和预检在部分文件上结果不一致 | 扩充 RAW 入口，统一部分尺寸、位深与方向处理，汇总坏片并区分跳过与中止 |
| 固定机位长序列 | 全局存在的匹配可能在局部分段时丢失 | 保留成功段，为未解区域找回有效的跨段连接，并区分焦距缺失与匹配失败 |
| 流星人工复核 | 主程序没有面向助手的候选证据处理入口 | 读取 Argo 导出的记录，整理疑点、换算预览框并复算标注指标。实际工程由 Argo 管理 |
| 全天域构图 | 缺少直接处理已拼全景和独立流星层的命令 | 可重投影、按编号调整单层位置、应用天空蒙版并查看裁切量 |
| 输出和异常处理 | 部分错误在计算结束后才出现，取消和失败容易混淆 | 提前核对输出、区分终态、记录跳过帧和排除帧，恢复可操作的界面 |

### 序列处理与交付

两端点观测和像素估计分开显示。RAW 局部读取失败按候选记录。支持按构图清单核对显示方向与裁切，比较不同底图上的可见范围，按原始帧号检查跨段重复目标与输出校验。

锁定焦距时，分段回退和尺度投票保留用户设置。对已拼好的全景和画布，可复用投影、蒙版、位置微调和导出结果。每条候选可对照主图像素、天空占比和轨迹轴线。有外部天球标定时再给赤经、赤纬和位置角。重叠地景可分别测量配准偏差。[序列指南](sequence.md) 列出预演、指纹校验、任务简报和多格式导出步骤。重复位置、疑似平行光束、长弧和持续运动只用于安排复核顺序。

## 1　让 Agent 直接操作程序

### 1.1　两种连接方法

**命令行**适合能在本机运行程序的助手。把 `launcher` 的完整路径交给助手，并明确允许访问哪些目录。Windows 使用 `launcher.exe`，macOS 使用同目录的 `launcher`。使用源码时，在已安装项目依赖的环境中运行以下命令。

~~~sh
python launcher.py commands
python launcher.py workflows
python launcher.py schema aligned_stack --all
~~~

第一条返回命令、参数和互斥规则。第二条列出工作流。第三条查看对齐叠加的参数。普通命令输出 JSON，调用方结合退出码和 `ok` 判断成功与否，读取 `data` 或 `error`。CLI 可在没有 MCP 的情况下运行。

**MCP** 适合支持本地工具的助手。让客户端以 stdio 方式启动以下进程，替换为实际路径。只开放本次需要的目录，授权目录也可能用于写入输出。

~~~sh
python launcher.py mcp --allow-root /data/night --allow-root /data/results
~~~

让助手调用 `list_workflows`，再调用 `get_workflow_schema`。默认开放 27 个工具。启动方用 `--allow-setting` 逐项授权持久设置后，才开放第 28 个工具 `set_setting`。具体设置见 [MCP 接入指南](agent.md)。

> 可以直接对助手说“请先检查这组原片，以第一张为参考做星点对齐叠加。列出无法读取的照片、输出冲突和预计占用。等我确认后再运行，把成品另存到结果目录，并给我一张预览。”

### 1.2　命令、工具和执行边界

| 目标 | CLI 子命令 | MCP 工具 |
|---|---|---|
| 交付与重复目标核对 | `sequence-report` | `report_sequence` |
| 序列预检 | `sequence-check` | `check_sequence` |
| 对齐试算 | `alignment-probe` | `probe_alignment` |
| 跨帧复核 | `sequence-review` | `review_sequence` |
| 底图评分 | `background-rank` | `rank_backgrounds` |
| 批量编码 | `export-batch` | `export_batch` |
| 按阶段续算 | `sequence-run` | `run_sequence` |
| 主图与天球坐标对照 | `radiant-check` | `check_radiant` |
| 地景错位测量 | `seam-check` | `check_seam` |
| 检查环境和发现工作流 | `doctor`、`workflows`、`schema` | `diagnose`、`list_workflows`、`get_workflow_schema` |
| 预检、预演、启动 | `check`、`plan`、`run` | `check_inputs`、`plan_run`、`start_run` |
| 查询、找回、取消 | `jobs list`、`jobs events`、`jobs status`、`jobs cancel` | `list_jobs`、`get_run_events`、`get_run`、`cancel_run` |
| 查看与编辑图像 | `preview`、`mask`、`mask-edit` | `preview_image`、`create_sky_mask`、`edit_sky_mask` |
| 流星审核辅助 | `meteor-frames`、`meteor-review`、`meteor-evaluate` | `review_meteor_frames`、`review_meteor_candidates`、`evaluate_meteors` |
| 全天域成图 | `allsky` | `render_allsky` |
| 设置 | `settings list`、`settings set`、`settings unset` | `list_settings`、获授权的 `set_setting`。恢复默认时传 `enabled=false` 并省略 `value` |

另有 `commands` 供命令行发现参数，`meteor-box` 用于把选框换算成待确认的草案。保留以 YAML 文件启动的原命令。输入可使用有序路径、清单或支持的展开方式，单个路径按一个文件处理。布尔值、工作流路线和字段名写错时返回可定位的问题，避免把无效参数静默带入计算。

请求按 `workflow`、`inputs`、`routes`、`configs` 组织。查询时按所选路线确定有效字段、范围和默认值。切换路线后重新检查。预演和执行应使用相同输入、输出与授权范围。持久设置与单次参数分开，受信任的启动端可显式登记自定义工作流。

### 1.3　从发出请求到交付成品

1. **检查**　用 `check` 检查输入，必要时加 `--deep`。检查缺片、不可读文件、尺寸及输出冲突。计划跳过坏片时先说明影响。
2. **预演**　`plan` 解析当前路线，给出实际采用的配置、写入位置及资源估算。确认 `data.runnable` 后再提交。
3. **执行**　`run --detach` 返回任务编号。前台运行可按行输出事件。后台记录进度、警告和终态，连接中断后可按授权范围找回任务并用游标续读事件。
4. **核实**　启动成功仅表示任务已受理。核对终态、结果、输出文件和预览。取消后继续查状态，避免把取消当作完成。找回任务记录不会恢复已中止的计算。
5. **保护数据**　新建目录、覆盖旧文件、跳过坏片均有单独选项。主程序在本机运算，远程助手仍可能收到路径、缩略图或诊断信息。未保存的窗口状态与第三方软件交互不在自动化范围内。

## 2　六条工作流与处理参数

这些工作流在公开仓库已有基础。适配版补齐了面向 Agent 的发现、预检和运行入口，并修正部分执行路径。

| 工作流 | 可交给助手的任务 | 最终保留的改进 |
|---|---|---|
| `stack` | 固定画面降噪，选择均值、中位数、Sigma 裁剪或 Huber 均值 | 统一输入选择、有效参数、输出约束和异常报告 |
| `aligned_stack` | 按参考帧对齐或联合求解，分别处理天空和地景 | 直接对齐明确要求参考帧，传入缺省等效焦距，区分天空排除帧与坏片 |
| `calibration_stack` | 按现有亮场、暗场、平场、偏置组织校准 | 校准序列可生成母帧。按每条输入序列的实际长度估算资源，明确报告不可读的主校准帧 |
| `startrail` | 合成星轨，配置渐入渐出、噪声均匀化、卫星线清理和缩星 | 对齐界面和接口中的路线参数、浮点步长与读图策略 |
| `norma_bundle_window` | 对齐滑窗内的照片，输出延时降噪结果 | 可查询窗口、匹配、缓冲与输出选项，沿用长序列求解修正 |
| `timelapse_startrail` | 生成滑窗、加权渐变或指数衰减的星轨序列与视频 | 修正加权滑窗的淡入淡出，传递图片质量与压缩参数，区分序列和视频开关 |

**内存预检**会沿节点连接关系推算每条数据流的帧数。亮场、暗场和平场数量不相同时，分别估算，不再把所有输入当成同样长的序列。工作流编译、预检和运行计划读取一致的默认值。不可自动修复的预检问题会保留具体原因。

**整数彩色缩星**调整了 NumPy 路径的颜色转换。按照原生算子使用的 D65 Lab 常量计算亮度，缓存整数传递函数，并在分块运算中保留色度，减少暗星附近的数值偏差。浮点高动态范围路径沿用原有处理。

## 3　素材导入、RAW 与图像读写

### 相机与解码环境

| 范围 | 最终支持与边界 |
|---|---|
| 入口 | 统一扩展名判断、目录导入、素材选择器和工作流面板。支持 NEF、NRW、ARW、SRF、SR2 及已合成 ARQ。不能从一组像素位移 ARW 生成 ARQ |
| 尼康 | 配套解码库增加 Z5 II、Z50 II、ZR、COOLPIX P1100 机型记录。改善 Z6 III、Z8、Z9、Z f 的 HE／HE★ 压缩兼容。D1X 预检考虑非方形像素 |
| 索尼 | 增加 α1 II、α7 V、α7R VI、ILCE-6100A、ILCE-6400A、RX1R III、RX100 VIIA 机型记录。处理 DSLR-A100 异常 EXIF |
| 构建 | 项目构建脚本取 rawpy 0.28.0 与固定 LibRaw 源码提交，校验源包并应用兼容补丁。普通依赖安装与 Intel Mac 的兼容依赖可能加载其他解码库 |

实际支持取决于所加载的解码库、相机固件、压缩模式和图像尺寸。机型表新增不等于所有组合都可解码。程序会区分机型不支持、文件缺失和图像损坏。已选择 Photoshop 解码时，预检避免提前被 LibRaw 的机型判断拦截，仍需可用的外部环境。

### 预检、预览与导出

| 环节 | 最终处理 |
|---|---|
| TIFF | 对缺少可选编码组件导致的压缩 TIFF 读取失败，按条件回退到 OpenCV。统一颜色通道和灰度顺序，保留位深，拒绝无有效像素的结果 |
| FITS / FTS | 预检考虑图像 HDU、存储位深、缩放、无符号偏移和空值。统一字节序、单平面与彩色平面。去除 Alpha 后的通道数与实际解码一致 |
| 预览 | 支持 FITS 和 TIFF 的显示转换，按数据类型选取量程或分位数拉伸，只改变预览。修正 16 位 RGB、RGBA PNG 的尺寸与位深判断 |
| 元数据 | 结合旋转后的实际宽高和方向写出图像，避免重复旋转或沿用不适用的颜色标记。元数据组件无法加载时，基础像素读写可降级运行，涉及 EXIF 或 ICC 的操作提示限制 |
| 坏片与曝光 | 汇总不可读文件。按读取策略选择跳过或报错。解码失败的照片不计入有效曝光。天空求解排除的照片单列，仍可能用于地景 |

## 4　对齐、投影和天空蒙版

**整夜序列断在两个锚帧之间。** 公开版分段后可能看不到边界外的有效连线。最终版先保留已正常解出的分段，再从已有姿态沿有效连接恢复剩余帧。自由姿态按批次处理，每批上限 96，避免一次求解整晚的所有未知量。若真实星点匹配已经断开，程序仍会报告失败。晨光、云雾和地景遮挡需要回看原片。

**缺少真实焦距。** 区分从照片或手工配置得到的相机参数和回退估算值。使用估算值时给出提示。对齐失败时，可先核实镜头类型、实际焦距与裁切系数，再判断是否属于匹配问题。

**广角画面出现交叉弧线。** 透视与鱼眼投影都要排除畸变映射第一次折返之后的无效分支，避免画外射线再次映入画面。仅在视场满足条件时使用对应加速路径。已经输出的图片需要由原素材重新渲染。

**蒙版缺失与尺寸冲突。** 未提供蒙版时使用缺省占位。显式提供但无法读取或尺寸不匹配时报告错误。界面与 Agent 共用蒙版文档，支持按原图坐标绘制、反相、撤销和重做。可先查看像素影响，再保存到新文件。预览时核对地平线和天空占比。

## 5　流星审核与全天域成片

### 人工审核辅助

主程序接收 Argo 导出的候选页、逐帧页、预览清单和评估数据。按已确认后发生变化、接近阈值、邻帧证据不全或相同位置重复出现等情况排列复核优先级。统计区分当前页和整组，后续页面按游标读取。

- 重复亮线可能来自雾气、灯光或镜头眩光。依据记录给出的建议仍需结合中心帧和邻帧核实。证据不足时保持不确定，保留人工决定。
- 用户在缩放预览里圈出漏检位置时，先恢复到预览实际像素，再从整图或裁片坐标换算到原图，输出待确认的框。主程序不会据此直接改写流星工程。
- 可用标注批次复算评估指标。没有独立人工标注时，候选得分和建议数量不能代替识别准确率。

### 全天域重投影与位置微调

用 `allsky` 或 `render_allsky` 将已经拼合、调平的 2:1 等距柱状全景转成天顶居中的画面。支持等距鱼眼和立体投影、画面旋转与跨经度接缝处理。默认长边 4,000 像素，对应画幅 4,000 × 3,846。支持 8 位或 16 位 PNG、TIFF 输出。

已有鱼眼底图可使用 `input_space=canvas`。提供同尺寸、同通道和同位深的独立黑底流星层，按编号给出预览参考尺寸和偏移。正方向为右、下。按成品尺寸换算后叠加，用天空蒙版挡住地景与缺口，并查看实际偏移、可见范围及裁切像素。

**移动审核框会改变标注，移动独立图层只影响成片构图。** 用于观测分析时保留原位版。压平的 JPEG 无法无损拆回单独图层，画布外已经丢失的像素也无法靠平移恢复。主程序这个入口使用已有底图，多组原始素材的流星检测、工程求解和写回由 Argo 完成。参见[构图请求示例](allsky.md)。

## 6　桌面操作与文件保护

| 使用位置 | 变化 |
|---|---|
| 素材列表 | 目录自然排序，过滤隐藏伴生项。区分当前目录与子目录的导入范围，减少重复添加。修正分类标题或箭头点击后反复展开的问题 |
| 照片浏览 | 右键预览、上下切换和删除后保持当前分类与照片一致。删到最后一张时清空预览。放大时只绘制可见区域，触控板按垂直滚动量缩放，忽略单纯横滚 |
| 参数面板 | 按步长计算滑块刻度、显示精度和回填值，允许表达 1.345 等默认值。修正路线切换时的参数传递。界面记录的等价命令便于在命令行复用 |
| 文件命名 | 切换格式只更换已知扩展名，保留名称中的其他点号。检查输出目录、单图扩展名、序列模板和系统禁止字符，防止算完后文件不可见 |
| 输出安全 | 只检查已启用的单图、序列和视频输出。已有结果先询问，取消后不创建任务。修正视频 Limited 范围提示为 16–235。序列质量、压缩选项与实际编码一致 |
| 任务收尾 | 成功、失败、取消分别处理，保留失败原因。关闭窗口时先请求停止并等待收尾。预检对话框按 Esc 可中止，结果预览失败不会改写计算终态 |
| 配置与日志 | Linux 遵循用户配置目录。安装目录不可写时允许回退到用户位置。全局设置按键合并并原子保存，保留无关项，使日志级别设置生效 |

## 7　代码组织、兼容性与交付

- **接口层**　`hoshicore/agent/` 负责命令发现、请求协议、授权边界、服务、后台事件、审核辅助和 MCP 工具声明。命令行和 MCP 使用相同的服务。兼容入口保留转发，新增调用优先使用集中后的模块。
- **核心层**　共享输入解析、工作流检查、资源计划、输出预设和 YAML 加载位于 `hoshicore/engine/`。蒙版数据从画布交互中分离。桌面、命令行和工具接口按职责调用同一套底层逻辑。
- **构建层**　配套 RAW 构建区分平台，Intel Mac 使用兼容的 onnxruntime 和 rawpy。Metal 的默认启用取决于架构。macOS 打包区分目标架构，检查 FFmpeg 校验值及架构。打包配置明确要求 MCP 依赖、启动程序和配套操作说明。
- **使用资料**　README 提供首次对话、连接方法和功能入口。[操作手册](agent_manual.md)覆盖预检、运行和交付。[接入指南](agent.md)说明工具权限。[迁移表](agent_integration.md)列出旧路径与新实现。[打包说明](packaging.md)介绍平台依赖。

本说明对应源码分支的两端差异。安装包实际包含哪些功能，以该安装包的 `commands` 和 `workflows` 返回结果为准。

<a id="files"></a>

## 8　逐文件清单

每项只列一次。点文件名查看最终实现，点 A 栏查看公开仓库中的相应文件。兼容入口只负责转发，不能重复计为一套独立功能。

<details>
<summary><strong>序列处理与交付 · 15 项</strong></summary>

| 变动 | A · 原始文件 | B · 最终文件 | 用途 |
|---|---|---|---|
| 新增 | — | [`hoshicore/agent/alignment_probe.py`](https://github.com/minglinwang86/HoshinoWeaver/blob/1cb254606d6b7aaa3ddb3f137ae62d2d9bb4c6fd/hoshicore/agent/alignment_probe.py) | 按预算抽样试算对齐，报告残差、连通性和参数边界 |
| 新增 | — | [`hoshicore/agent/sequence_check.py`](https://github.com/minglinwang86/HoshinoWeaver/blob/1cb254606d6b7aaa3ddb3f137ae62d2d9bb4c6fd/hoshicore/agent/sequence_check.py) | 预检文件头、下载状态、焦距差异和时间断点 |
| 新增 | — | [`hoshicore/agent/sequence_service.py`](https://github.com/minglinwang86/HoshinoWeaver/blob/1cb254606d6b7aaa3ddb3f137ae62d2d9bb4c6fd/hoshicore/agent/sequence_service.py) | 复用路径权限、请求校验和摘要逻辑 |
| 新增 | — | [`hoshicore/agent/sequence_review.py`](https://github.com/minglinwang86/HoshinoWeaver/blob/1cb254606d6b7aaa3ddb3f137ae62d2d9bb4c6fd/hoshicore/agent/sequence_review.py) | 跨帧比对图像与星空位置，按预算检查局部像素 |
| 新增 | — | [`hoshicore/agent/sequence_output.py`](https://github.com/minglinwang86/HoshinoWeaver/blob/1cb254606d6b7aaa3ddb3f137ae62d2d9bb4c6fd/hoshicore/agent/sequence_output.py) | 排序底图，按多种格式编码并核对交付清单 |
| 新增 | — | [`hoshicore/agent/sequence_run.py`](https://github.com/minglinwang86/HoshinoWeaver/blob/1cb254606d6b7aaa3ddb3f137ae62d2d9bb4c6fd/hoshicore/agent/sequence_run.py) | 预演、输入指纹、阶段报告及校验续算 |
| 新增 | — | [`hoshicore/agent/sequence_render.py`](https://github.com/minglinwang86/HoshinoWeaver/blob/1cb254606d6b7aaa3ddb3f137ae62d2d9bb4c6fd/hoshicore/agent/sequence_render.py) | 全景投影、流星层微调与天空蒙版合成 |
| 新增 | — | [`hoshicore/agent/job_summary.py`](https://github.com/minglinwang86/HoshinoWeaver/blob/1cb254606d6b7aaa3ddb3f137ae62d2d9bb4c6fd/hoshicore/agent/job_summary.py) | 保留任务进度、错误样例及产物引用 |
| 新增 | — | [`hoshicore/agent/seam_check.py`](https://github.com/minglinwang86/HoshinoWeaver/blob/1cb254606d6b7aaa3ddb3f137ae62d2d9bb4c6fd/hoshicore/agent/seam_check.py) | 测量同一画布地景重叠区的错位，弱纹理保留未知 |
| 新增 | — | [`hoshicore/agent/sky_region.py`](https://github.com/minglinwang86/HoshinoWeaver/blob/1cb254606d6b7aaa3ddb3f137ae62d2d9bb4c6fd/hoshicore/agent/sky_region.py) | 天空分割、显式蒙版与无效边界识别 |
| 新增 | — | [`hoshicore/agent/radiant_check.py`](https://github.com/minglinwang86/HoshinoWeaver/blob/1cb254606d6b7aaa3ddb3f137ae62d2d9bb4c6fd/hoshicore/agent/radiant_check.py) | 比较轨迹方向与辐射点，区分人工保护和待核对项 |
| 新增 | — | [`hoshicore/agent/track_coordinates.py`](https://github.com/minglinwang86/HoshinoWeaver/blob/1cb254606d6b7aaa3ddb3f137ae62d2d9bb4c6fd/hoshicore/agent/track_coordinates.py) | 对照主图和参考相机方向，已标定时输出天球赤经赤纬 |
| 新增 | — | [`docs/sequence.md`](https://github.com/minglinwang86/HoshinoWeaver/blob/1cb254606d6b7aaa3ddb3f137ae62d2d9bb4c6fd/docs/sequence.md) | 序列工具的使用说明和权限示例 |
| 新增 | — | [`hoshicore/agent/sequence_report.py`](https://github.com/minglinwang86/HoshinoWeaver/blob/1cb254606d6b7aaa3ddb3f137ae62d2d9bb4c6fd/hoshicore/agent/sequence_report.py) | 原片编号、分段关联、重复目标与交付状态 |
| 新增 | — | [`hoshicore/agent/sequence_evidence.py`](https://github.com/minglinwang86/HoshinoWeaver/blob/1cb254606d6b7aaa3ddb3f137ae62d2d9bb4c6fd/hoshicore/agent/sequence_evidence.py) | 入画与出画核验、渲染文件检查 |

</details>

<details>
<summary><strong>Agent 服务与协议 · 15 项</strong></summary>

| 变动 | A · 原文件 | B · 最终文件 | 用途 |
|---|---|---|---|
| 修改 | [原文件](https://github.com/S-T-A-R-Laboratory/HoshinoWeaver/blob/6c9dd358dd521a45b1e491608655cb07ed4b7c66/launcher.py) | [`launcher.py`](https://github.com/minglinwang86/HoshinoWeaver/blob/1cb254606d6b7aaa3ddb3f137ae62d2d9bb4c6fd/launcher.py) | 保留 YAML 启动，分派 JSON 命令、参数发现和 MCP 服务 |
| 新增 | — | [`hoshicore/agent/__init__.py`](https://github.com/minglinwang86/HoshinoWeaver/blob/1cb254606d6b7aaa3ddb3f137ae62d2d9bb4c6fd/hoshicore/agent/__init__.py) | 定义独立的 Agent 接口包 |
| 新增 | — | [`hoshicore/agent/ai_protocol.py`](https://github.com/minglinwang86/HoshinoWeaver/blob/1cb254606d6b7aaa3ddb3f137ae62d2d9bb4c6fd/hoshicore/agent/ai_protocol.py) | 统一响应、错误字段和任务列表结构 |
| 新增 | — | [`hoshicore/agent/cli.py`](https://github.com/minglinwang86/HoshinoWeaver/blob/1cb254606d6b7aaa3ddb3f137ae62d2d9bb4c6fd/hoshicore/agent/cli.py) | 解析命令、请求文件、标准输入和运行标志 |
| 新增 | — | [`hoshicore/agent/cli_catalog.py`](https://github.com/minglinwang86/HoshinoWeaver/blob/1cb254606d6b7aaa3ddb3f137ae62d2d9bb4c6fd/hoshicore/agent/cli_catalog.py) | 描述可调用命令、参数类型和互斥规则 |
| 新增 | — | [`hoshicore/agent/service.py`](https://github.com/minglinwang86/HoshinoWeaver/blob/1cb254606d6b7aaa3ddb3f137ae62d2d9bb4c6fd/hoshicore/agent/service.py) | 管理路径授权、工作流、预检、执行、配置和任务状态 |
| 新增 | — | [`hoshicore/agent/mcp_server.py`](https://github.com/minglinwang86/HoshinoWeaver/blob/1cb254606d6b7aaa3ddb3f137ae62d2d9bb4c6fd/hoshicore/agent/mcp_server.py) | 注册本地工具并应用启动端权限 |
| 新增 | — | [`hoshicore/agent/job_events.py`](https://github.com/minglinwang86/HoshinoWeaver/blob/1cb254606d6b7aaa3ddb3f137ae62d2d9bb4c6fd/hoshicore/agent/job_events.py) | 记录任务进度和终态，支持按游标读取 |
| 修改 | [原文件](https://github.com/S-T-A-R-Laboratory/HoshinoWeaver/blob/6c9dd358dd521a45b1e491608655cb07ed4b7c66/hoshicore/component/progress.py) | [`hoshicore/component/progress.py`](https://github.com/minglinwang86/HoshinoWeaver/blob/1cb254606d6b7aaa3ddb3f137ae62d2d9bb4c6fd/hoshicore/component/progress.py) | 把执行节点进度转换成可查询的任务信息 |
| 新增 | — | [`hoshicore/agent/mask_actions.py`](https://github.com/minglinwang86/HoshinoWeaver/blob/1cb254606d6b7aaa3ddb3f137ae62d2d9bb4c6fd/hoshicore/agent/mask_actions.py) | 按原图坐标执行笔画、反相、撤销和重做 |
| 新增 | — | [`hoshicore/agent/frame_review.py`](https://github.com/minglinwang86/HoshinoWeaver/blob/1cb254606d6b7aaa3ddb3f137ae62d2d9bb4c6fd/hoshicore/agent/frame_review.py) | 整理逐帧审核记录和问题类别 |
| 新增 | — | [`hoshicore/agent/review_advice.py`](https://github.com/minglinwang86/HoshinoWeaver/blob/1cb254606d6b7aaa3ddb3f137ae62d2d9bb4c6fd/hoshicore/agent/review_advice.py) | 按阈值、时序证据和人工决定给候选排序 |
| 新增 | — | [`hoshicore/agent/review_box.py`](https://github.com/minglinwang86/HoshinoWeaver/blob/1cb254606d6b7aaa3ddb3f137ae62d2d9bb4c6fd/hoshicore/agent/review_box.py) | 从整帧或局部预览坐标生成选框草案 |
| 新增 | — | [`hoshicore/agent/review_metrics.py`](https://github.com/minglinwang86/HoshinoWeaver/blob/1cb254606d6b7aaa3ddb3f137ae62d2d9bb4c6fd/hoshicore/agent/review_metrics.py) | 按标注批次重新计算评估指标 |
| 新增 | — | [`hoshicore/agent/allsky_render.py`](https://github.com/minglinwang86/HoshinoWeaver/blob/1cb254606d6b7aaa3ddb3f137ae62d2d9bb4c6fd/hoshicore/agent/allsky_render.py) | 校验构图输入、载入独立图层并输出新文件 |

</details>

<details>
<summary><strong>工作流引擎与几何处理 · 16 项</strong></summary>

| 变动 | A · 原文件 | B · 最终文件 | 用途 |
|---|---|---|---|
| 修改 | [原文件](https://github.com/S-T-A-R-Laboratory/HoshinoWeaver/blob/6c9dd358dd521a45b1e491608655cb07ed4b7c66/hoshicore/engine/inspect.py) | [`hoshicore/engine/inspect.py`](https://github.com/minglinwang86/HoshinoWeaver/blob/1cb254606d6b7aaa3ddb3f137ae62d2d9bb4c6fd/hoshicore/engine/inspect.py) | 发现工作流并导出可用路线、输入、参数和输出约束 |
| 新增 | — | [`hoshicore/engine/launcher_inputs.py`](https://github.com/minglinwang86/HoshinoWeaver/blob/1cb254606d6b7aaa3ddb3f137ae62d2d9bb4c6fd/hoshicore/engine/launcher_inputs.py) | 共用路径、清单及序列输入解析 |
| 修改 | [原文件](https://github.com/S-T-A-R-Laboratory/HoshinoWeaver/blob/6c9dd358dd521a45b1e491608655cb07ed4b7c66/hoshicore/engine/preflight.py) | [`hoshicore/engine/preflight.py`](https://github.com/minglinwang86/HoshinoWeaver/blob/1cb254606d6b7aaa3ddb3f137ae62d2d9bb4c6fd/hoshicore/engine/preflight.py) | 检查参考帧、图像序列、校准输入和资源需求 |
| 修改 | [原文件](https://github.com/S-T-A-R-Laboratory/HoshinoWeaver/blob/6c9dd358dd521a45b1e491608655cb07ed4b7c66/hoshicore/engine/runtime_plan.py) | [`hoshicore/engine/runtime_plan.py`](https://github.com/minglinwang86/HoshinoWeaver/blob/1cb254606d6b7aaa3ddb3f137ae62d2d9bb4c6fd/hoshicore/engine/runtime_plan.py) | 把输入帧数与校准序列信息传给运行计划 |
| 修改 | [原文件](https://github.com/S-T-A-R-Laboratory/HoshinoWeaver/blob/6c9dd358dd521a45b1e491608655cb07ed4b7c66/hoshicore/engine/wiring.py) | [`hoshicore/engine/wiring.py`](https://github.com/minglinwang86/HoshinoWeaver/blob/1cb254606d6b7aaa3ddb3f137ae62d2d9bb4c6fd/hoshicore/engine/wiring.py) | 统一默认值、预检失败原因与启动前的输出检查 |
| 重命名 | [`ui/yaml_loader.py`](https://github.com/S-T-A-R-Laboratory/HoshinoWeaver/blob/6c9dd358dd521a45b1e491608655cb07ed4b7c66/ui/yaml_loader.py) | [`hoshicore/engine/yaml_loader.py`](https://github.com/minglinwang86/HoshinoWeaver/blob/1cb254606d6b7aaa3ddb3f137ae62d2d9bb4c6fd/hoshicore/engine/yaml_loader.py) | 从界面层迁入，复用配置加载与包含规则 |
| 重命名 | [`ui/output_presets.py`](https://github.com/S-T-A-R-Laboratory/HoshinoWeaver/blob/6c9dd358dd521a45b1e491608655cb07ed4b7c66/ui/output_presets.py) | [`hoshicore/engine/output_presets.py`](https://github.com/minglinwang86/HoshinoWeaver/blob/1cb254606d6b7aaa3ddb3f137ae62d2d9bb4c6fd/hoshicore/engine/output_presets.py) | 从界面层迁入，统一输出约束、扩展名和序列冲突检查 |
| 新增 | — | [`hoshicore/engine/allsky.py`](https://github.com/minglinwang86/HoshinoWeaver/blob/1cb254606d6b7aaa3ddb3f137ae62d2d9bb4c6fd/hoshicore/engine/allsky.py) | 计算两种全天域投影的视场与画幅 |
| 新增 | — | [`hoshicore/engine/meteor_placement.py`](https://github.com/minglinwang86/HoshinoWeaver/blob/1cb254606d6b7aaa3ddb3f137ae62d2d9bb4c6fd/hoshicore/engine/meteor_placement.py) | 换算位移、限制有效区域、合成图层并统计裁切 |
| 修改 | [原文件](https://github.com/S-T-A-R-Laboratory/HoshinoWeaver/blob/6c9dd358dd521a45b1e491608655cb07ed4b7c66/hoshicore/component/norma/bundle.py) | [`hoshicore/component/norma/bundle.py`](https://github.com/minglinwang86/HoshinoWeaver/blob/1cb254606d6b7aaa3ddb3f137ae62d2d9bb4c6fd/hoshicore/component/norma/bundle.py) | 修复跨段匹配遗漏并区分焦距估算失败 |
| 修改 | [原文件](https://github.com/S-T-A-R-Laboratory/HoshinoWeaver/blob/6c9dd358dd521a45b1e491608655cb07ed4b7c66/hoshicore/component/norma/frame_align.py) | [`hoshicore/component/norma/frame_align.py`](https://github.com/minglinwang86/HoshinoWeaver/blob/1cb254606d6b7aaa3ddb3f137ae62d2d9bb4c6fd/hoshicore/component/norma/frame_align.py) | 标记使用估算焦距的相机来源 |
| 修改 | [原文件](https://github.com/S-T-A-R-Laboratory/HoshinoWeaver/blob/6c9dd358dd521a45b1e491608655cb07ed4b7c66/hoshicore/component/norma/projection.py) | [`hoshicore/component/norma/projection.py`](https://github.com/minglinwang86/HoshinoWeaver/blob/1cb254606d6b7aaa3ddb3f137ae62d2d9bb4c6fd/hoshicore/component/norma/projection.py) | 计算透视和鱼眼模型有效映射范围 |
| 修改 | [原文件](https://github.com/S-T-A-R-Laboratory/HoshinoWeaver/blob/6c9dd358dd521a45b1e491608655cb07ed4b7c66/hoshicore/component/norma/types.py) | [`hoshicore/component/norma/types.py`](https://github.com/minglinwang86/HoshinoWeaver/blob/1cb254606d6b7aaa3ddb3f137ae62d2d9bb4c6fd/hoshicore/component/norma/types.py) | 按输出视场判断能否使用加速映射 |
| 修改 | [原文件](https://github.com/S-T-A-R-Laboratory/HoshinoWeaver/blob/6c9dd358dd521a45b1e491608655cb07ed4b7c66/hoshicore/ops/alignment_ops.py) | [`hoshicore/ops/alignment_ops.py`](https://github.com/minglinwang86/HoshinoWeaver/blob/1cb254606d6b7aaa3ddb3f137ae62d2d9bb4c6fd/hoshicore/ops/alignment_ops.py) | 逐帧对齐时提示参考图缺焦距及手工设置 |
| 修改 | [原文件](https://github.com/S-T-A-R-Laboratory/HoshinoWeaver/blob/6c9dd358dd521a45b1e491608655cb07ed4b7c66/hoshicore/ops/bundle_ops.py) | [`hoshicore/ops/bundle_ops.py`](https://github.com/minglinwang86/HoshinoWeaver/blob/1cb254606d6b7aaa3ddb3f137ae62d2d9bb4c6fd/hoshicore/ops/bundle_ops.py) | 联合求解时传递焦距来源及对齐失败原因 |
| 修改 | [原文件](https://github.com/S-T-A-R-Laboratory/HoshinoWeaver/blob/6c9dd358dd521a45b1e491608655cb07ed4b7c66/hoshicore/_custom_op/ops/star_shrink.py) | [`hoshicore/_custom_op/ops/star_shrink.py`](https://github.com/minglinwang86/HoshinoWeaver/blob/1cb254606d6b7aaa3ddb3f137ae62d2d9bb4c6fd/hoshicore/_custom_op/ops/star_shrink.py) | 调整整数彩图的亮度与色度换算 |

</details>

<details>
<summary><strong>图像读写与配置 · 9 项</strong></summary>

| 变动 | A · 原文件 | B · 最终文件 | 用途 |
|---|---|---|---|
| 修改 | [原文件](https://github.com/S-T-A-R-Laboratory/HoshinoWeaver/blob/6c9dd358dd521a45b1e491608655cb07ed4b7c66/hoshicore/component/image_io.py) | [`hoshicore/component/image_io.py`](https://github.com/minglinwang86/HoshinoWeaver/blob/1cb254606d6b7aaa3ddb3f137ae62d2d9bb4c6fd/hoshicore/component/image_io.py) | 统一格式识别、尺寸预检、解码回退、预览与导出元数据 |
| 修改 | [原文件](https://github.com/S-T-A-R-Laboratory/HoshinoWeaver/blob/6c9dd358dd521a45b1e491608655cb07ed4b7c66/hoshicore/component/dataloader.py) | [`hoshicore/component/dataloader.py`](https://github.com/minglinwang86/HoshinoWeaver/blob/1cb254606d6b7aaa3ddb3f137ae62d2d9bb4c6fd/hoshicore/component/dataloader.py) | 按策略处理解码失败，只对有效图像读拍摄信息 |
| 修改 | [原文件](https://github.com/S-T-A-R-Laboratory/HoshinoWeaver/blob/6c9dd358dd521a45b1e491608655cb07ed4b7c66/hoshicore/component/exif.py) | [`hoshicore/component/exif.py`](https://github.com/minglinwang86/HoshinoWeaver/blob/1cb254606d6b7aaa3ddb3f137ae62d2d9bb4c6fd/hoshicore/component/exif.py) | 处理元数据依赖缺失，保护基础像素读写 |
| 修改 | [原文件](https://github.com/S-T-A-R-Laboratory/HoshinoWeaver/blob/6c9dd358dd521a45b1e491608655cb07ed4b7c66/hoshicore/component/photoshop.py) | [`hoshicore/component/photoshop.py`](https://github.com/minglinwang86/HoshinoWeaver/blob/1cb254606d6b7aaa3ddb3f137ae62d2d9bb4c6fd/hoshicore/component/photoshop.py) | 外部解码路径按需检查元数据依赖 |
| 修改 | [原文件](https://github.com/S-T-A-R-Laboratory/HoshinoWeaver/blob/6c9dd358dd521a45b1e491608655cb07ed4b7c66/hoshicore/component/utils.py) | [`hoshicore/component/utils.py`](https://github.com/minglinwang86/HoshinoWeaver/blob/1cb254606d6b7aaa3ddb3f137ae62d2d9bb4c6fd/hoshicore/component/utils.py) | 提供用户级配置及日志目录回退 |
| 新增 | — | [`hoshicore/component/mask_document.py`](https://github.com/minglinwang86/HoshinoWeaver/blob/1cb254606d6b7aaa3ddb3f137ae62d2d9bb4c6fd/hoshicore/component/mask_document.py) | 分离蒙版数据、笔画和历史操作 |
| 修改 | [原文件](https://github.com/S-T-A-R-Laboratory/HoshinoWeaver/blob/6c9dd358dd521a45b1e491608655cb07ed4b7c66/hoshicore/ops/dataloader.py) | [`hoshicore/ops/dataloader.py`](https://github.com/minglinwang86/HoshinoWeaver/blob/1cb254606d6b7aaa3ddb3f137ae62d2d9bb4c6fd/hoshicore/ops/dataloader.py) | 声明坏片读取策略，记录跳过的文件 |
| 修改 | [原文件](https://github.com/S-T-A-R-Laboratory/HoshinoWeaver/blob/6c9dd358dd521a45b1e491608655cb07ed4b7c66/hoshicore/ops/image_saver.py) | [`hoshicore/ops/image_saver.py`](https://github.com/minglinwang86/HoshinoWeaver/blob/1cb254606d6b7aaa3ddb3f137ae62d2d9bb4c6fd/hoshicore/ops/image_saver.py) | 提前校验单图输出和序列模板 |
| 修改 | [原文件](https://github.com/S-T-A-R-Laboratory/HoshinoWeaver/blob/6c9dd358dd521a45b1e491608655cb07ed4b7c66/hoshicore/ops/simple_ops.py) | [`hoshicore/ops/simple_ops.py`](https://github.com/minglinwang86/HoshinoWeaver/blob/1cb254606d6b7aaa3ddb3f137ae62d2d9bb4c6fd/hoshicore/ops/simple_ops.py) | 显式报告读入失败，区分缺省蒙版和真实尺寸错误 |

</details>

<details>
<summary><strong>工作流声明与参数面板 · 13 项</strong></summary>

| 变动 | A · 原文件 | B · 最终文件 | 用途 |
|---|---|---|---|
| 修改 | [原文件](https://github.com/S-T-A-R-Laboratory/HoshinoWeaver/blob/6c9dd358dd521a45b1e491608655cb07ed4b7c66/hoshicore/dag/aligned_stack.meta.yaml) | [`hoshicore/dag/aligned_stack.meta.yaml`](https://github.com/minglinwang86/HoshinoWeaver/blob/1cb254606d6b7aaa3ddb3f137ae62d2d9bb4c6fd/hoshicore/dag/aligned_stack.meta.yaml) | 约束直接对齐的参考帧和参数传入 |
| 修改 | [原文件](https://github.com/S-T-A-R-Laboratory/HoshinoWeaver/blob/6c9dd358dd521a45b1e491608655cb07ed4b7c66/hoshicore/dag/aligned_stack.ui.yaml) | [`hoshicore/dag/aligned_stack.ui.yaml`](https://github.com/minglinwang86/HoshinoWeaver/blob/1cb254606d6b7aaa3ddb3f137ae62d2d9bb4c6fd/hoshicore/dag/aligned_stack.ui.yaml) | 更新对齐输入类型、匹配及焦距参数说明 |
| 新增 | — | [`hoshicore/dag/base/calibration_master.meta.yaml`](https://github.com/minglinwang86/HoshinoWeaver/blob/1cb254606d6b7aaa3ddb3f137ae62d2d9bb4c6fd/hoshicore/dag/base/calibration_master.meta.yaml) | 从一组校准素材计算母帧 |
| 修改 | [原文件](https://github.com/S-T-A-R-Laboratory/HoshinoWeaver/blob/6c9dd358dd521a45b1e491608655cb07ed4b7c66/hoshicore/dag/base/star_align_branch.yaml) | [`hoshicore/dag/base/star_align_branch.yaml`](https://github.com/minglinwang86/HoshinoWeaver/blob/1cb254606d6b7aaa3ddb3f137ae62d2d9bb4c6fd/hoshicore/dag/base/star_align_branch.yaml) | 传递直接对齐的缺省等效焦距 |
| 修改 | [原文件](https://github.com/S-T-A-R-Laboratory/HoshinoWeaver/blob/6c9dd358dd521a45b1e491608655cb07ed4b7c66/hoshicore/dag/calibration_stack.meta.yaml) | [`hoshicore/dag/calibration_stack.meta.yaml`](https://github.com/minglinwang86/HoshinoWeaver/blob/1cb254606d6b7aaa3ddb3f137ae62d2d9bb4c6fd/hoshicore/dag/calibration_stack.meta.yaml) | 按校准素材类型和母帧算法连接处理节点 |
| 修改 | [原文件](https://github.com/S-T-A-R-Laboratory/HoshinoWeaver/blob/6c9dd358dd521a45b1e491608655cb07ed4b7c66/hoshicore/dag/calibration_stack.ui.yaml) | [`hoshicore/dag/calibration_stack.ui.yaml`](https://github.com/minglinwang86/HoshinoWeaver/blob/1cb254606d6b7aaa3ddb3f137ae62d2d9bb4c6fd/hoshicore/dag/calibration_stack.ui.yaml) | 更新校准素材选择和参数说明 |
| 修改 | [原文件](https://github.com/S-T-A-R-Laboratory/HoshinoWeaver/blob/6c9dd358dd521a45b1e491608655cb07ed4b7c66/hoshicore/dag/fragments/stacker_route_configs.ui.yaml) | [`hoshicore/dag/fragments/stacker_route_configs.ui.yaml`](https://github.com/minglinwang86/HoshinoWeaver/blob/1cb254606d6b7aaa3ddb3f137ae62d2d9bb4c6fd/hoshicore/dag/fragments/stacker_route_configs.ui.yaml) | 细化统计叠加参数步长 |
| 修改 | [原文件](https://github.com/S-T-A-R-Laboratory/HoshinoWeaver/blob/6c9dd358dd521a45b1e491608655cb07ed4b7c66/hoshicore/dag/fragments/video_configs.ui.yaml) | [`hoshicore/dag/fragments/video_configs.ui.yaml`](https://github.com/minglinwang86/HoshinoWeaver/blob/1cb254606d6b7aaa3ddb3f137ae62d2d9bb4c6fd/hoshicore/dag/fragments/video_configs.ui.yaml) | 修正视频 Limited 范围提示 |
| 修改 | [原文件](https://github.com/S-T-A-R-Laboratory/HoshinoWeaver/blob/6c9dd358dd521a45b1e491608655cb07ed4b7c66/hoshicore/dag/norma_bundle_window.ui.yaml) | [`hoshicore/dag/norma_bundle_window.ui.yaml`](https://github.com/minglinwang86/HoshinoWeaver/blob/1cb254606d6b7aaa3ddb3f137ae62d2d9bb4c6fd/hoshicore/dag/norma_bundle_window.ui.yaml) | 补充延时窗口输入、匹配与缓冲说明 |
| 修改 | [原文件](https://github.com/S-T-A-R-Laboratory/HoshinoWeaver/blob/6c9dd358dd521a45b1e491608655cb07ed4b7c66/hoshicore/dag/stack.ui.yaml) | [`hoshicore/dag/stack.ui.yaml`](https://github.com/minglinwang86/HoshinoWeaver/blob/1cb254606d6b7aaa3ddb3f137ae62d2d9bb4c6fd/hoshicore/dag/stack.ui.yaml) | 扩展堆栈素材选择范围 |
| 修改 | [原文件](https://github.com/S-T-A-R-Laboratory/HoshinoWeaver/blob/6c9dd358dd521a45b1e491608655cb07ed4b7c66/hoshicore/dag/startrail.ui.yaml) | [`hoshicore/dag/startrail.ui.yaml`](https://github.com/minglinwang86/HoshinoWeaver/blob/1cb254606d6b7aaa3ddb3f137ae62d2d9bb4c6fd/hoshicore/dag/startrail.ui.yaml) | 补充星轨输入及淡入淡出参数说明 |
| 修改 | [原文件](https://github.com/S-T-A-R-Laboratory/HoshinoWeaver/blob/6c9dd358dd521a45b1e491608655cb07ed4b7c66/hoshicore/dag/timelapse_startrail.meta.yaml) | [`hoshicore/dag/timelapse_startrail.meta.yaml`](https://github.com/minglinwang86/HoshinoWeaver/blob/1cb254606d6b7aaa3ddb3f137ae62d2d9bb4c6fd/hoshicore/dag/timelapse_startrail.meta.yaml) | 传递星轨序列的质量与压缩设置 |
| 修改 | [原文件](https://github.com/S-T-A-R-Laboratory/HoshinoWeaver/blob/6c9dd358dd521a45b1e491608655cb07ed4b7c66/hoshicore/dag/timelapse_startrail.ui.yaml) | [`hoshicore/dag/timelapse_startrail.ui.yaml`](https://github.com/minglinwang86/HoshinoWeaver/blob/1cb254606d6b7aaa3ddb3f137ae62d2d9bb4c6fd/hoshicore/dag/timelapse_startrail.ui.yaml) | 同步延时星轨素材类型和渐变参数 |

</details>

<details>
<summary><strong>桌面与交互 · 9 项</strong></summary>

| 变动 | A · 原文件 | B · 最终文件 | 用途 |
|---|---|---|---|
| 修改 | [原文件](https://github.com/S-T-A-R-Laboratory/HoshinoWeaver/blob/6c9dd358dd521a45b1e491608655cb07ed4b7c66/HoshinoWeaver%20desktop.py) | [`HoshinoWeaver desktop.py`](https://github.com/minglinwang86/HoshinoWeaver/blob/1cb254606d6b7aaa3ddb3f137ae62d2d9bb4c6fd/HoshinoWeaver%20desktop.py) | 处理不可写目录，等待后台任务停止后关闭窗口 |
| 修改 | [原文件](https://github.com/S-T-A-R-Laboratory/HoshinoWeaver/blob/6c9dd358dd521a45b1e491608655cb07ed4b7c66/ui/UILibs.py) | [`ui/UILibs.py`](https://github.com/minglinwang86/HoshinoWeaver/blob/1cb254606d6b7aaa3ddb3f137ae62d2d9bb4c6fd/ui/UILibs.py) | 调整预览、树节点切换、缩放与可见区绘制 |
| 修改 | [原文件](https://github.com/S-T-A-R-Laboratory/HoshinoWeaver/blob/6c9dd358dd521a45b1e491608655cb07ed4b7c66/ui/UIUtils.py) | [`ui/UIUtils.py`](https://github.com/minglinwang86/HoshinoWeaver/blob/1cb254606d6b7aaa3ddb3f137ae62d2d9bb4c6fd/ui/UIUtils.py) | 改进导入、预览导航、预检、等价命令与任务收尾 |
| 修改 | [原文件](https://github.com/S-T-A-R-Laboratory/HoshinoWeaver/blob/6c9dd358dd521a45b1e491608655cb07ed4b7c66/ui/global_settings_dialog.py) | [`ui/global_settings_dialog.py`](https://github.com/minglinwang86/HoshinoWeaver/blob/1cb254606d6b7aaa3ddb3f137ae62d2d9bb4c6fd/ui/global_settings_dialog.py) | 调用共享设置保存逻辑 |
| 修改 | [原文件](https://github.com/S-T-A-R-Laboratory/HoshinoWeaver/blob/6c9dd358dd521a45b1e491608655cb07ed4b7c66/ui/mask_canvas.py) | [`ui/mask_canvas.py`](https://github.com/minglinwang86/HoshinoWeaver/blob/1cb254606d6b7aaa3ddb3f137ae62d2d9bb4c6fd/ui/mask_canvas.py) | 改进触控板缩放和可见范围 |
| 修改 | [原文件](https://github.com/S-T-A-R-Laboratory/HoshinoWeaver/blob/6c9dd358dd521a45b1e491608655cb07ed4b7c66/ui/mask_document.py) | [`ui/mask_document.py`](https://github.com/minglinwang86/HoshinoWeaver/blob/1cb254606d6b7aaa3ddb3f137ae62d2d9bb4c6fd/ui/mask_document.py) | 保留桌面导入入口并复用核心蒙版实现 |
| 修改 | [原文件](https://github.com/S-T-A-R-Laboratory/HoshinoWeaver/blob/6c9dd358dd521a45b1e491608655cb07ed4b7c66/ui/output_panel.py) | [`ui/output_panel.py`](https://github.com/minglinwang86/HoshinoWeaver/blob/1cb254606d6b7aaa3ddb3f137ae62d2d9bb4c6fd/ui/output_panel.py) | 检查已启用输出、同名文件和扩展名 |
| 修改 | [原文件](https://github.com/S-T-A-R-Laboratory/HoshinoWeaver/blob/6c9dd358dd521a45b1e491608655cb07ed4b7c66/ui/panel_builder.py) | [`ui/panel_builder.py`](https://github.com/minglinwang86/HoshinoWeaver/blob/1cb254606d6b7aaa3ddb3f137ae62d2d9bb4c6fd/ui/panel_builder.py) | 按当前路线回填参数，复用预设和 YAML 加载 |
| 修改 | [原文件](https://github.com/S-T-A-R-Laboratory/HoshinoWeaver/blob/6c9dd358dd521a45b1e491608655cb07ed4b7c66/ui/widgets.py) | [`ui/widgets.py`](https://github.com/minglinwang86/HoshinoWeaver/blob/1cb254606d6b7aaa3ddb3f137ae62d2d9bb4c6fd/ui/widgets.py) | 按浮点步长换算滑块刻度及显示精度 |

</details>

<details>
<summary><strong>构建与打包 · 11 项</strong></summary>

| 变动 | A · 原文件 | B · 最终文件 | 用途 |
|---|---|---|---|
| 新增 | — | [`.github/actions/build-rawpy/action.yml`](https://github.com/minglinwang86/HoshinoWeaver/blob/1cb254606d6b7aaa3ddb3f137ae62d2d9bb4c6fd/.github/actions/build-rawpy/action.yml) | 声明项目解码组件的构建动作 |
| 新增 | — | [`.github/actions/build-rawpy/build-macos.sh`](https://github.com/minglinwang86/HoshinoWeaver/blob/1cb254606d6b7aaa3ddb3f137ae62d2d9bb4c6fd/.github/actions/build-rawpy/build-macos.sh) | 准备 macOS 解码构建环境 |
| 新增 | — | [`.github/actions/build-rawpy/build-windows.ps1`](https://github.com/minglinwang86/HoshinoWeaver/blob/1cb254606d6b7aaa3ddb3f137ae62d2d9bb4c6fd/.github/actions/build-rawpy/build-windows.ps1) | 准备 Windows 解码构建环境 |
| 新增 | — | [`.github/actions/build-rawpy/build.py`](https://github.com/minglinwang86/HoshinoWeaver/blob/1cb254606d6b7aaa3ddb3f137ae62d2d9bb4c6fd/.github/actions/build-rawpy/build.py) | 固定 rawpy 与 LibRaw 来源，校验并构建 wheel |
| 新增 | — | [`.github/actions/build-rawpy/libraw-case-scope.patch`](https://github.com/minglinwang86/HoshinoWeaver/blob/1cb254606d6b7aaa3ddb3f137ae62d2d9bb4c6fd/.github/actions/build-rawpy/libraw-case-scope.patch) | 处理 LibRaw 构建时的分支作用域兼容问题 |
| 新增 | — | [`.github/workflows/build-rawpy-windows.yaml`](https://github.com/minglinwang86/HoshinoWeaver/blob/1cb254606d6b7aaa3ddb3f137ae62d2d9bb4c6fd/.github/workflows/build-rawpy-windows.yaml) | 提供 Windows 解码组件构建入口 |
| 修改 | [原文件](https://github.com/S-T-A-R-Laboratory/HoshinoWeaver/blob/6c9dd358dd521a45b1e491608655cb07ed4b7c66/.github/workflows/package-macos.yaml) | [`.github/workflows/package-macos.yaml`](https://github.com/minglinwang86/HoshinoWeaver/blob/1cb254606d6b7aaa3ddb3f137ae62d2d9bb4c6fd/.github/workflows/package-macos.yaml) | 选择原生架构、依赖与对应的 FFmpeg |
| 修改 | [原文件](https://github.com/S-T-A-R-Laboratory/HoshinoWeaver/blob/6c9dd358dd521a45b1e491608655cb07ed4b7c66/csrc/build_ops.py) | [`csrc/build_ops.py`](https://github.com/minglinwang86/HoshinoWeaver/blob/1cb254606d6b7aaa3ddb3f137ae62d2d9bb4c6fd/csrc/build_ops.py) | 按 macOS 架构决定是否默认启用 Metal |
| 修改 | [原文件](https://github.com/S-T-A-R-Laboratory/HoshinoWeaver/blob/6c9dd358dd521a45b1e491608655cb07ed4b7c66/hoshicore/packaging/common.py) | [`hoshicore/packaging/common.py`](https://github.com/minglinwang86/HoshinoWeaver/blob/1cb254606d6b7aaa3ddb3f137ae62d2d9bb4c6fd/hoshicore/packaging/common.py) | 区分产物架构，包含助手说明、MCP 依赖及启动校验 |
| 修改 | [原文件](https://github.com/S-T-A-R-Laboratory/HoshinoWeaver/blob/6c9dd358dd521a45b1e491608655cb07ed4b7c66/requirements-dev.txt) | [`requirements-dev.txt`](https://github.com/minglinwang86/HoshinoWeaver/blob/1cb254606d6b7aaa3ddb3f137ae62d2d9bb4c6fd/requirements-dev.txt) | 声明打包所需的 MCP 依赖 |
| 修改 | [原文件](https://github.com/S-T-A-R-Laboratory/HoshinoWeaver/blob/6c9dd358dd521a45b1e491608655cb07ed4b7c66/requirements.txt) | [`requirements.txt`](https://github.com/minglinwang86/HoshinoWeaver/blob/1cb254606d6b7aaa3ddb3f137ae62d2d9bb4c6fd/requirements.txt) | 单列 Intel macOS 的兼容依赖 |

</details>

<details>
<summary><strong>兼容入口 · 11 项</strong></summary>

| 变动 | A · 原文件 | B · 最终文件 | 用途 |
|---|---|---|---|
| 新增 | — | [`hoshicore/engine/ai_protocol.py`](https://github.com/minglinwang86/HoshinoWeaver/blob/1cb254606d6b7aaa3ddb3f137ae62d2d9bb4c6fd/hoshicore/engine/ai_protocol.py) | 协议与响应 |
| 新增 | — | [`hoshicore/engine/allsky_render.py`](https://github.com/minglinwang86/HoshinoWeaver/blob/1cb254606d6b7aaa3ddb3f137ae62d2d9bb4c6fd/hoshicore/engine/allsky_render.py) | 全天域请求 |
| 新增 | — | [`hoshicore/engine/cli_catalog.py`](https://github.com/minglinwang86/HoshinoWeaver/blob/1cb254606d6b7aaa3ddb3f137ae62d2d9bb4c6fd/hoshicore/engine/cli_catalog.py) | 命令目录 |
| 新增 | — | [`hoshicore/engine/frame_review.py`](https://github.com/minglinwang86/HoshinoWeaver/blob/1cb254606d6b7aaa3ddb3f137ae62d2d9bb4c6fd/hoshicore/engine/frame_review.py) | 逐帧复核 |
| 新增 | — | [`hoshicore/engine/job_events.py`](https://github.com/minglinwang86/HoshinoWeaver/blob/1cb254606d6b7aaa3ddb3f137ae62d2d9bb4c6fd/hoshicore/engine/job_events.py) | 任务事件 |
| 新增 | — | [`hoshicore/engine/mask_actions.py`](https://github.com/minglinwang86/HoshinoWeaver/blob/1cb254606d6b7aaa3ddb3f137ae62d2d9bb4c6fd/hoshicore/engine/mask_actions.py) | 蒙版操作 |
| 新增 | — | [`hoshicore/engine/review_advice.py`](https://github.com/minglinwang86/HoshinoWeaver/blob/1cb254606d6b7aaa3ddb3f137ae62d2d9bb4c6fd/hoshicore/engine/review_advice.py) | 审核建议 |
| 新增 | — | [`hoshicore/engine/review_box.py`](https://github.com/minglinwang86/HoshinoWeaver/blob/1cb254606d6b7aaa3ddb3f137ae62d2d9bb4c6fd/hoshicore/engine/review_box.py) | 框坐标换算 |
| 新增 | — | [`hoshicore/engine/review_metrics.py`](https://github.com/minglinwang86/HoshinoWeaver/blob/1cb254606d6b7aaa3ddb3f137ae62d2d9bb4c6fd/hoshicore/engine/review_metrics.py) | 标注评估 |
| 新增 | — | [`hoshicore/engine/service.py`](https://github.com/minglinwang86/HoshinoWeaver/blob/1cb254606d6b7aaa3ddb3f137ae62d2d9bb4c6fd/hoshicore/engine/service.py) | 运行服务 |
| 新增 | — | [`hoshicore/mcp_server.py`](https://github.com/minglinwang86/HoshinoWeaver/blob/1cb254606d6b7aaa3ddb3f137ae62d2d9bb4c6fd/hoshicore/mcp_server.py) | MCP 工具服务 |

</details>

<details>
<summary><strong>使用与维护文档 · 18 项</strong></summary>

| 变动 | A · 原文件 | B · 最终文件 | 用途 |
|---|---|---|---|
| 修改 | [原文件](https://github.com/S-T-A-R-Laboratory/HoshinoWeaver/blob/6c9dd358dd521a45b1e491608655cb07ed4b7c66/README.md) | [`README.md`](https://github.com/minglinwang86/HoshinoWeaver/blob/1cb254606d6b7aaa3ddb3f137ae62d2d9bb4c6fd/README.md) | 用户更新、两种接入方式和首次对话 |
| 修改 | [原文件](https://github.com/S-T-A-R-Laboratory/HoshinoWeaver/blob/6c9dd358dd521a45b1e491608655cb07ed4b7c66/CLAUDE.md) | [`CLAUDE.md`](https://github.com/minglinwang86/HoshinoWeaver/blob/1cb254606d6b7aaa3ddb3f137ae62d2d9bb4c6fd/CLAUDE.md) | 规定新增接口与核心算法的维护边界 |
| 修改 | [原文件](https://github.com/S-T-A-R-Laboratory/HoshinoWeaver/blob/6c9dd358dd521a45b1e491608655cb07ed4b7c66/csrc/README.md) | [`csrc/README.md`](https://github.com/minglinwang86/HoshinoWeaver/blob/1cb254606d6b7aaa3ddb3f137ae62d2d9bb4c6fd/csrc/README.md) | 说明各平台原生算子构建条件 |
| 修改 | [原文件](https://github.com/S-T-A-R-Laboratory/HoshinoWeaver/blob/6c9dd358dd521a45b1e491608655cb07ed4b7c66/docs/README.md) | [`docs/README.md`](https://github.com/minglinwang86/HoshinoWeaver/blob/1cb254606d6b7aaa3ddb3f137ae62d2d9bb4c6fd/docs/README.md) | 技术文档索引和自动化入口 |
| 新增 | — | [`docs/agent.md`](https://github.com/minglinwang86/HoshinoWeaver/blob/1cb254606d6b7aaa3ddb3f137ae62d2d9bb4c6fd/docs/agent.md) | 接入助手、授权目录与 MCP 配置 |
| 新增 | — | [`docs/agent_integration.md`](https://github.com/minglinwang86/HoshinoWeaver/blob/1cb254606d6b7aaa3ddb3f137ae62d2d9bb4c6fd/docs/agent_integration.md) | 接口模块职责和旧路径迁移表 |
| 新增 | — | [`docs/agent_manual.md`](https://github.com/minglinwang86/HoshinoWeaver/blob/1cb254606d6b7aaa3ddb3f137ae62d2d9bb4c6fd/docs/agent_manual.md) | 可执行的 CLI 任务和工程交接示例 |
| 新增 | — | [`docs/agent_release.md`](https://github.com/minglinwang86/HoshinoWeaver/blob/1cb254606d6b7aaa3ddb3f137ae62d2d9bb4c6fd/docs/agent_release.md) | 分支能力、兼容范围和使用说明 |
| 新增 | — | [`docs/allsky.md`](https://github.com/minglinwang86/HoshinoWeaver/blob/1cb254606d6b7aaa3ddb3f137ae62d2d9bb4c6fd/docs/allsky.md) | 全景投影、独立图层与偏移请求 |
| 新增 | — | [`docs/engineering_r18.md`](https://github.com/minglinwang86/HoshinoWeaver/blob/1cb254606d6b7aaa3ddb3f137ae62d2d9bb4c6fd/docs/engineering_r18.md) | 分支结构与工程审阅说明 |
| 修改 | [原文件](https://github.com/S-T-A-R-Laboratory/HoshinoWeaver/blob/6c9dd358dd521a45b1e491608655cb07ed4b7c66/docs/framework_refactor_notes.md) | [`docs/framework_refactor_notes.md`](https://github.com/minglinwang86/HoshinoWeaver/blob/1cb254606d6b7aaa3ddb3f137ae62d2d9bb4c6fd/docs/framework_refactor_notes.md) | 更新服务层的引用位置 |
| 修改 | [原文件](https://github.com/S-T-A-R-Laboratory/HoshinoWeaver/blob/6c9dd358dd521a45b1e491608655cb07ed4b7c66/docs/manual/manual_cn.md) | [`docs/manual/manual_cn.md`](https://github.com/minglinwang86/HoshinoWeaver/blob/1cb254606d6b7aaa3ddb3f137ae62d2d9bb4c6fd/docs/manual/manual_cn.md) | 说明缺失焦距时的手工处理 |
| 修改 | [原文件](https://github.com/S-T-A-R-Laboratory/HoshinoWeaver/blob/6c9dd358dd521a45b1e491608655cb07ed4b7c66/docs/meta_yaml_v2_spec.md) | [`docs/meta_yaml_v2_spec.md`](https://github.com/minglinwang86/HoshinoWeaver/blob/1cb254606d6b7aaa3ddb3f137ae62d2d9bb4c6fd/docs/meta_yaml_v2_spec.md) | 同步 YAML 加载和输出预设位置 |
| 修改 | [原文件](https://github.com/S-T-A-R-Laboratory/HoshinoWeaver/blob/6c9dd358dd521a45b1e491608655cb07ed4b7c66/docs/norma.md) | [`docs/norma.md`](https://github.com/minglinwang86/HoshinoWeaver/blob/1cb254606d6b7aaa3ddb3f137ae62d2d9bb4c6fd/docs/norma.md) | 说明对齐算法与异常处理 |
| 修改 | [原文件](https://github.com/S-T-A-R-Laboratory/HoshinoWeaver/blob/6c9dd358dd521a45b1e491608655cb07ed4b7c66/docs/packaging.md) | [`docs/packaging.md`](https://github.com/minglinwang86/HoshinoWeaver/blob/1cb254606d6b7aaa3ddb3f137ae62d2d9bb4c6fd/docs/packaging.md) | 补充构建、平台和命令行交付说明 |
| 修改 | [原文件](https://github.com/S-T-A-R-Laboratory/HoshinoWeaver/blob/6c9dd358dd521a45b1e491608655cb07ed4b7c66/docs/update_log.md) | [`docs/update_log.md`](https://github.com/minglinwang86/HoshinoWeaver/blob/1cb254606d6b7aaa3ddb3f137ae62d2d9bb4c6fd/docs/update_log.md) | 记录用户可见功能 |
| 修改 | [原文件](https://github.com/S-T-A-R-Laboratory/HoshinoWeaver/blob/6c9dd358dd521a45b1e491608655cb07ed4b7c66/docs/video_export.md) | [`docs/video_export.md`](https://github.com/minglinwang86/HoshinoWeaver/blob/1cb254606d6b7aaa3ddb3f137ae62d2d9bb4c6fd/docs/video_export.md) | 同步视频预设位置 |
| 新增 | — | [`skills/hoshinoweaver/SKILL.md`](https://github.com/minglinwang86/HoshinoWeaver/blob/1cb254606d6b7aaa3ddb3f137ae62d2d9bb4c6fd/skills/hoshinoweaver/SKILL.md) | 给助手的任务选择、权限与操作指引 |

</details>
