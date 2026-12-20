# LocalBookExtractor · 本地书籍解析器

**简体中文** · [English](README.en.md) · [使用指南](docs/guide.zh-CN.md) · [离线安装](docs/offline.md) · [版本与校验值](https://github.com/fanbaidehua-pixel/LocalBookExtractor/releases/tag/v0.17.1)

在电脑上搜索 PDF 教材和 PowerPoint 课件，找到关键词所在的原页。想和同学分享几段笔记时，可以把选中的文字保存成一个离线网页，对方用浏览器就能读。

软件免费，无需注册账号或申请 API 密钥。桌面版使用简体中文，阅读器支持中英文切换。

> **v0.17.1 最终修复版**　修复了 22 项问题，重点是校正保存、资料集合并、旋转页标注和精确检索。原作者已停止维护，欢迎 [Fork 接手](CONTRIBUTING.md)。[查看修复清单和验证结果](docs/verification.md)

## 选一个下载

| 我想做什么 | 下载 | 打开方式 |
| --- | --- | --- |
| 试读示例，搜索或摘选 TXT、JSONL 里的文字 | [离线阅读器 · HTML](https://github.com/fanbaidehua-pixel/LocalBookExtractor/releases/download/v0.17.1/Reader.html) | 下载后用浏览器打开，免安装 |
| 提取 PPTX 正文和表格 | [轻量版 · ZIP](https://github.com/fanbaidehua-pixel/LocalBookExtractor/releases/download/v0.17.1/LocalBookExtractor-Reader-0.17.1.zip) | Windows 下解压，双击 `Read.cmd` 选文件。需要 Python 3.10+，无需 Office |
| 跨教材检索、核对原页、校正识别结果，或处理扫描件 | [Windows 桌面版源码 · ZIP](https://github.com/fanbaidehua-pixel/LocalBookExtractor/archive/refs/tags/v0.17.1.zip) | 解压后依次运行 `Install.cmd` 和 `Start.cmd`。需要 Python 3.12 x64，OCR 按需安装 |

**第一次用，建议先试阅读器。** 它自带一篇关于窗上水珠的短文，不用准备文件。搜索“露点”，勾选解释水珠成因的那一段，点 **只看已选** 核对，再点 **保存阅读页**。重新打开下载的 `selected.reading.html`，就能看到你选中的内容。

![阅读器中搜索“露点”，两处命中里只勾选了解释水珠成因的一段](docs/reader-zh.png)

**分享前请看清文件名。** `Read.cmd` 生成的 `reading/` 文件夹里是提取出的全文。阅读器导出的 `selected.reading.html` 和 `selected.reading.txt` 只保留勾选的段落，并标明资料序号及页码或行号。请检查文字本身是否涉及隐私，并确认有权分享。

**从 v0.17.0 升级**　关闭旧程序，在新目录解压并安装新版。先备份重要资料，保留旧的任务目录和完整复核记录。使用新版的“选择任务并继续”打开已有任务，或把输出目录指向原有任务的上一级。无需复制旧的 Python 运行环境。旧版已经导出的独立网页不会自动更新，建议用新版阅读器重新打开原始 JSONL 再摘选。

## 用桌面版查回原页

例如，你在好几本教材里搜索“蒸发”。正文或图注中出现这个词，属于直接命中。旁边的插图可能相关，程序会单独标为候选。打开整页预览，就能核对这张图究竟说明了什么。

### 安装和首次运行

1. 使用 Windows 10 或 11 x64，安装 [Python 3.12 x64](https://www.python.org/downloads/windows/)，保留 Tcl/Tk、pip 和 Python Launcher。基础功能用 CPU 就能运行。
2. 将[桌面版源码](https://github.com/fanbaidehua-pixel/LocalBookExtractor/archive/refs/tags/v0.17.1.zip)完整解压到可写的短英文路径，例如 `D:\LBE`。双击 **Install.cmd**。安装器会把依赖放在项目内的 `runtime/appenv`。没有网络时可[提前准备离线安装包](docs/offline.md)。
3. 双击 **Start.cmd**，基础检测通过后点 **进入软件**。点 **选择 PDF / PPT** 选取文件，再点 **开始解析资料**。
4. 处理完成后，在 **查看与检索** 中选择 **全文与高级搜索**。可以按来源、页码和元素类型筛选，也可以组合关键词和短语。

<details>
<summary>没有现成教材？运行两页 PDF 示例</summary>

在安装目录打开 PowerShell，运行

```powershell
.\Start.cmd --demo
```

程序会在本地生成两页 PDF、建立索引、检查文件引用，再搜索 `droplets`。示例不读取个人文档，也不下载模型。预期结果如下。

```text
PDF page 2  /  P0002-E0003  /  On a cool window, water vapour can turn into droplets.
```

打开输出中的 `Page preview` 路径，即可看到原句所在的第 2 页。也可以在软件中点“刷新资料库”，找到 Water-cycle 示例。

</details>

### 不同文件需要哪些组件？

| 文件 | 处理方式 | 建议核对 |
| --- | --- | --- |
| 能用鼠标选中文字的 PDF | 默认读取文字层，保留页图和插图位置，识别出的表格可导出为 CSV | 多栏排版的阅读顺序和表格单元格 |
| 扫描 PDF 或复杂公式 | 安装 MinerU 和对应模型。无文字层的页面在基础模式下只保留页图并提示复核 | 数字、上下标、公式和图文对应关系 |
| 主引擎识别失败的 PDF | 可选 PaddleOCR，用 CPU 运行备用识别 | 预处理后的坐标和原页是否对齐 |
| 需要保留版式的 PPT / PPTX | 需要本机提供 PowerPoint COM 接口。转换前先关闭演示程序 | 输出为静态预览，动画和交互请查看原件 |

<details>
<summary>安装 OCR 和准备模型</summary>

关闭程序，在项目目录中选择一条命令执行。两个识别引擎使用各自的虚拟环境。

```powershell
# 仅安装 MinerU
py -3.12 -I -X utf8 install.py --mineru

# 同时安装 MinerU 和 PaddleOCR
py -3.12 -I -X utf8 install.py --mineru --paddle
```

这些命令只安装软件包。打开 **解析与外观设置**，勾选 **启用 OCR（MinerU）**。模型下载默认关闭。如果缺少权重且你同意连接模型站点，请取消勾选 **禁止下载模型（默认）**，先用不含隐私的扫描样例试跑。所需空间可能达到数 GB。

如需备用识别，请勾选 **失败时启用备用识别（PaddleOCR）**。主引擎成功时不会预下载备用权重。准备好模型后，重新勾选禁止下载。下次启动仍默认读取 PDF 文字层并禁止下载模型。

</details>

## 在哪里找结果？

单份任务默认放在 `data/books/`，合并后的资料集放在 `data/collections/`。下表列出单份任务中 `ai_package/` 下的主要文件。

| 想查看的内容 | 文件 |
| --- | --- |
| 页数、来源文件哈希和处理方式 | `index.json` |
| 按页码和编号排列的原始记录 | `elements.jsonl`，每行一个元素 |
| 逐页笔记和原页预览 | `pages/` 中的 Markdown 和 `source/pages/` 中的 PNG |
| PDF 元素编号及边界框 | `annotated_layout.pdf` |
| 人工校正后的 PDF 记录 | 如有 `review/elements_effective.jsonl`，优先读取它。原始记录仍保留 |
| PDF 资料包内的文件引用检查 | `integrity_report.json`。识别准确性需另行核对 |

跨书引用时请同时记录来源、页码和元素编号。不同教材可能使用相同的元素编号。同名教材可在来源栏按目录区分。

**表格导出**　CSV 用于查看，可能被表格软件当作公式的内容会添加文本前缀。保留原值时，PDF 请看 `tables/*.cells.json`，课件请看 `elements.jsonl` 的 `table_rows`。请按文本导入不熟悉的表格，并对照原件。

> **请将完整资料包留在本地。** 它包含原件副本，课件还可能带有隐藏页、讲者备注和嵌入文件。日志和任务清单可能有文件名、本机路径或摘录。只处理可信且有权使用的资料。详见[隐私与故障排查](docs/guide.zh-CN.md)。

## 验证、许可与后续维护

[查看测试记录](docs/verification.md) · [查看代码结构和接手说明](CONTRIBUTING.md) · [第三方许可](THIRD_PARTY.md)

安装基础版后，可在有图形桌面的 Windows 会话中运行自检和回归测试。

```powershell
.\Start.cmd --check
.\runtime\appenv\Scripts\python.exe -I -X utf8 app\portable_runtime.py appenv --tests discover -s tests -v
```

如果工具帮到了你，欢迎按 [AGPL-3.0-only](LICENSE) 分享、修改，或 Fork 一份继续维护。仓库不包含第三方运行环境、OCR 权重或个人教材。PyMuPDF、MinerU、PaddleOCR 及模型各有许可条款。

Copyright © 2026 LocalBookExtractor contributors.
