# LocalBookExtractor · 本地书籍解析器

**简体中文** · [English](README.en.md) · [常见问题与数据说明](docs/guide.zh-CN.md) · [第三方许可](THIRD_PARTY.md)

在 Windows 上把 PDF 教材和 PowerPoint 课件整理成可搜索、可逐页复核的本地资料包。搜索结果保留来源、页码和元素编号，方便你从一行笔记回到原文。

例如，你在英文课件和教材里搜索 `droplets`。程序会区分正文命中和同页插图候选。点开原页，就能判断找到的图是否真的在说明这段文字。

[下载 v0.17.0 源码包](https://github.com/fanbaidehua-pixel/LocalBookExtractor/archive/refs/tags/v0.17.0.zip) · [离线安装和轻量模式](docs/offline.md) · [接手维护](CONTRIBUTING.md)

**这是一次性公开的社区版本。** 软件免费，无需注册、订阅或购买 API。原作者不计划后续维护，欢迎按 AGPL-3.0-only 自行修改、分享或建立自己的维护分支。请勿在公开讨论中贴出私人文档或诊断日志。

## 先选最省事的入口

| 想做什么 | 打开什么 | 需要安装什么 |
| --- | --- | --- |
| 立即试读，搜索和摘选 TXT 或 JSONL | 解压后双击 [Reader.html](Reader.html) | 现代浏览器即可，不需要 Python |
| 提取 PPTX 文字和表格 | 把课件拖到 [Read.cmd](Read.cmd) 上，或双击选文件 | Python 3.10+，不需要 Office、pip 包或模型 |
| 制作带原页、标注、章节和索引的资料包 | 先运行 [Install.cmd](Install.cmd)，再运行 [Start.cmd](Start.cmd) | Windows 和 Python 3.12，模型按需安装 |

**只想给同学分享几段笔记？** 在阅读器里搜索并勾选段落，点“只看已选”逐段核对，再点“保存阅读页”。把下载的 `selected.reading.html` 发给对方即可，对方能离线阅读和搜索。也可以导出 TXT。

![阅读器搜索“露点”，从两段结果里只勾选一段](docs/reader-zh.png)

**请区分全文与摘选。** `Read.cmd` 在 `reading/` 生成的是完整文字副本。分享前请检查自己勾选的文字是否包含私人信息、是否有权转发。分享摘选不需要发送原书、整个资料包或任何软件环境。

## Windows 完整版 · 先用两页样例试一遍

使用 Windows 10 或 11 x64 和 [Python 3.12 x64](https://www.python.org/downloads/windows/)，安装 Python 时保留 Tcl/Tk、pip 和 Python Launcher。当前界面为简体中文。建议解压到短、可写的英文路径，如 `D:\LBE`。不需要管理员权限、云端 API 密钥或显卡。

1. 在 [Code → Download ZIP](https://github.com/fanbaidehua-pixel/LocalBookExtractor/archive/refs/heads/main.zip) 下载源码并完整解压，或用 Git 克隆。
2. 双击 **Install.cmd** 安装基础依赖。通常需要联网，也可使用[本地离线依赖包](docs/offline.md)。虚拟环境在项目内的 `runtime/appenv`。
3. 双击 **Start.cmd**。基础检测通过后点 **进入软件**。如果只处理有文字层的 PDF，可跳过 OCR 和 PowerPoint。
4. 选择 **选择 PDF / PPT → 开始解析资料**。结束后，在 **查看与检索 → 全文与高级搜索** 中输入关键词。

没有现成教材也能试。安装后在项目根目录打开 PowerShell，运行

```powershell
.\Start.cmd --demo
```

程序自行生成两页 PDF、建立索引、校验资料包，再搜索 `droplets`。它不会访问你的文档库或下载模型。你应看到

```text
PDF page 2  /  P0002-E0003  /  On a cool window, water vapour can turn into droplets.
```

打开命令输出的 `Page preview` 路径即可对照原页。也可以重新打开软件，在“我的资料”里找到 Water-cycle 示例。

## 如何选择处理方式

| 资料 | 需要什么 | 可以获得什么 |
| --- | --- | --- |
| 可选中文字的 PDF | 基础安装，默认模式 | 文字、页面图、插图位置、可检测的表格与 CSV、内容地图和检索索引 |
| 扫描 PDF 或复杂公式 | 可选 MinerU 及对应模型 | OCR 文字、版面、公式及表格候选，可按页或裁切区域复核 |
| 主识别失败的 PDF | 另装 PaddleOCR，启用备用识别 | CPU 识别与原始页记录。预处理可能改变坐标，需对照原图 |
| PPT / PPTX | 可提供 PowerPoint COM 接口的本机桌面软件 | 幻灯片预览、原生文字、表格、媒体和讲者备注，动画保留在原件中 |

**只装基础版就可以使用检索、合并和人工校对。** 扫描件没有可用的文字层时，基础版会保留页图并提示复核。图片内的文字不会自动变成可搜索文字。

### 可选 OCR

关闭程序，在项目目录选用以下一条命令。两个引擎分别使用独立环境。

```powershell
# 仅加装 MinerU
py -3.12 -I -X utf8 install.py --mineru

# 同时安装主引擎和备用引擎
py -3.12 -I -X utf8 install.py --mineru --paddle
```

安装命令只安装软件包。打开 **解析与外观设置**，勾选 **启用 OCR（MinerU）**。首次缺少模型时，如同意连接模型站点，请取消 **禁止下载模型（默认）**，用一份不敏感的扫描样例完成首次解析。需要备用引擎时再勾选 **失败时启用备用识别（PaddleOCR）**。主引擎成功时不会预下载备用权重。

模型下载可能需要数 GB 空间，具体取决于所选引擎。模型就绪后重新勾选禁止下载。软件下次启动也会恢复禁止下载，默认仍使用 PDF 文字层。详见[离线使用与故障排查](docs/guide.zh-CN.md)。

## 找到结果，核对出处

默认 PDF 和课件任务位于 `data/books/`，合并集合位于 `data/collections/`。打开任务中的 `ai_package/` 即可从索引回到原件。

| 文件 | 用法 |
| --- | --- |
| `index.json` | 查看页数、引擎、原件 SHA-256 和文件入口 |
| `elements.jsonl` | 一行一个元素，按编号、页码、文字和类型定位 |
| `pages/` 和 `source/pages/` | 对照逐页 Markdown 与整页 PNG |
| `annotated_layout.pdf` | 对照 PDF 页面上的元素编号和边界框 |
| `review/elements_effective.jsonl` | PDF 人工修正后的视图，如存在则优先读取。原始记录另存 |
| `integrity_report.json` | PDF 包内文件引用检查。识别准确性仍需人工复核 |

搜索可以组合关键词、短语、页码和元素类型。不同书里可能出现相同的元素编号，跨书引用时应一起记录来源编号。你也可以把已审核的材料交给自己选择的 AI 工具，程序不会自动将资料包提交给聊天服务。

## 分享前请检查

**资料包会包含原件副本。** 课件中还可能有讲者备注、隐藏页和嵌入文件。任务清单和诊断日志可能带有文件名、本机路径或摘录。请勿把完整输出目录、模型缓存或未经检查的日志直接提交到 GitHub。

本仓库只分发源码、测试和界面资源。模型、第三方运行时、个人教材和解析结果均不随仓库分发。仅处理你有权使用且来源可信的文件。更多说明见[隐私与数据边界](docs/guide.zh-CN.md)。

## 测试与贡献

基础安装后，在可显示桌面窗口的 Windows 会话中运行

```powershell
.\Start.cmd --check
.\runtime\appenv\Scripts\python.exe -I -X utf8 app\portable_runtime.py appenv --tests discover -s tests -v
```

可在自己的分支中用合成样例复现问题、补充测试或改进翻译。请先看[接手说明](CONTRIBUTING.md)。[验证记录](docs/verification.md)区分了真实运行、模拟测试和未验证的场景。

## 许可

项目源码采用 [GNU AGPL v3.0 only](LICENSE)。PyMuPDF、MinerU、PaddleOCR 和模型各自遵循上游许可。重新分发程序或模型前，请阅读[第三方许可与分发说明](THIRD_PARTY.md)。

Copyright © 2026 LocalBookExtractor contributors.
