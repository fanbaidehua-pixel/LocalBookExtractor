# 离线使用与轻量阅读 · Offline use and reading

[中文首页](../README.md) · [English](#english)

## 不装 Python，直接阅读和摘选

v0.17.1 阅读器跳过明确标记的隐藏形状和隐藏组合的子元素。对旧版 JSONL，也会读取保留下来的形状 XML 中的隐藏属性。完整课件包仍保留原文、讲者备注和隐藏内容。旧版已导出的网页只含明文时，无法恢复丢失的隐藏标记。分享前请核对全部已选内容。

1. 完整解压下载的源代码，双击 `Reader.html`。也可以只保存该 HTML 文件，始终用可信来源的副本。在浏览器打开后，先试着搜索“露点”。
2. 点“打开本地文件”，选择一份 UTF-8 编码的 TXT、`ai_package/elements.jsonl` 或人工校正后的 `review/elements_effective.jsonl`。后者保留在资料包内。单次最多读取 64 MiB、10 万段。TXT 按原始行号显示；JSONL 使用记录的页码。
3. 点击需要的段落。跨页、搜索和清除搜索词都不会清空勾选项。“只看已选”会清除搜索条件，显示全部勾选项。先审阅一遍，再保存为单文件 HTML 或纯文本。关闭网页会丢失未导出的选择。
4. 从下载目录打开刚保存的文件，确认范围。HTML 版可搜索、调字号、切换中英文和再次摘选。浏览器负责下载，文件可能保存在系统默认下载目录。

只提取明文、图注、资料序号与页码，不复制原始路径、图片、嵌入文件或修改历史。阅读器跳过明确标记的讲者备注、隐藏记录。旧索引可能没有隐藏标记，PDF 文本层也可能包含视觉上不可见的文字。任何文字都可能含个人信息，摘选不能代替人工脱敏。只打开可信来源的 HTML，若只需文字可优先选 TXT。

## 不装 Office，读取 PPTX 正文

在 Windows 将 PPTX 拖放到 `Read.cmd`，也可以在项目目录运行以下命令。直接给出路径时不需要图形界面。

```powershell
py -3.12 -I -X utf8 read.py "slides.pptx"
.\runtime\appenv\Scripts\python.exe -I -X utf8 read.py "slides.pptx" "book.pdf" -o "reading"
```

第一条只用 Python 标准库。第二条使用已安装基础版的解释器，支持带文字层的 PDF。按输入顺序标识“资料 1、资料 2”，每次新建不同文件。不会覆盖原件。`reading/` 中的文件包含本次提取的全部文字，适合自己使用。

PPTX 轻量读取按演示顺序处理原生文字与表格，跳过标记为隐藏的幻灯片及形状，不展开备注、媒体、母版、动画、截图文字和复杂公式。不要假定所有视觉隐藏内容都能识别。旧式 PPT 需先另存为 PPTX 或在桌面版转换。轻量模式不运行 OCR，也不生成完整的证据资料包。

## 给另一台离线 Windows 电脑安装基础版

两台电脑均需预装 Windows x64 版 Python 3.12，包含 Tcl/Tk 和 pip。使用相同源码版本。以下操作供自己准备本地依赖缓存，不要将第三方依赖、PowerPoint 或模型一起放进公开仓库。

1. 在联网电脑上解压新的源码副本。打开 PowerShell，在项目根目录运行 `.\Install.cmd --prepare-offline`。此操作从 pip 软件源准备依赖，在 `wheelhouse/` 写入安装包和 `checksums.json`。已有非空目录会被保留并拒绝写入。请保留一份可信的清单。
2. 将**干净的源代码及刚生成的 wheelhouse 文件夹**一起复制到目标电脑的短英文目录，例如 `D:\LBE`。不要复制 `data/`、`logs/`、`runtime/` 和个人配置。
3. 在目标电脑的该目录下依次执行

```powershell
.\Install.cmd --offline
.\Start.cmd --check
.\Start.cmd --demo
```

安装器检查依赖包的文件名和 SHA-256。缺失、额外或变动的 wheel 会使安装停止。哈希只能检查与本地清单的一致性，不能证明清单来源可信。基础环境不含 OCR 引擎、权重或 Office。离线模式不能和 `--mineru` 或 `--paddle` 同用。

## English

The v0.17.1 reader skips marked hidden shapes and descendants of hidden groups. It also checks the retained shape XML in older JSONL exports. Full desktop packages still retain hidden content and notes. A previously flattened text or HTML file may lack the information needed to identify hidden text. Review every selected passage before sharing.

### Read and select without installing Python

Open the trusted `Reader.html` in a modern browser. Try the dew-point example or choose a UTF-8 TXT file, `ai_package/elements.jsonl` or the corrected `review/elements_effective.jsonl` inside a package. The limit per import is 64 MiB and 100,000 passages. TXT uses line numbers. JSONL uses recorded page numbers.

Check passages across searches and pages. **Selected only** clears the search and shows all checked passages. Review them, then save HTML or TXT. Selections are lost when you close the tab. Open the downloaded file to verify it. The HTML includes search, text sizing, language switching and further selection. Files go to your browser's download location.

Exports retain selected text, captions if present, numeric source labels and page or line numbers. They omit original paths, images, attached documents and edit history. The reader ignores records marked as hidden or as speaker notes. Older indexes may omit hidden flags. PDF text can include invisible material. Review sensitive content manually. Open HTML only from a trusted source. Choose TXT when sharing plain text is enough.

### PPTX without Office

Drop a PPTX file onto `Read.cmd` or use the commands below. Supplying paths avoids the graphical file chooser.

```powershell
py -3.12 -I -X utf8 read.py "slides.pptx"
.\runtime\appenv\Scripts\python.exe -I -X utf8 read.py "slides.pptx" "book.pdf" -o "reading"
```

The first command requires only Python's standard library. The second uses the desktop core environment for PDFs with a text layer. Sources are numbered in input order. Each run creates a new file. Files in `reading/` are personal copies containing **all extracted text**.

This mode reads native text and table cells in presentation order. It skips slides and shapes marked hidden. It does not render media, speaker notes, masters, animations, scanned text or complex formulas. Convert legacy PPT to PPTX first or use the desktop converter. The light reader does not produce a full evidence package or run OCR.

### Prepare a Windows core installation for offline use

Both PCs need Windows x64 and CPython 3.12 with pip and Tcl/Tk. Use the same source version on both. The local wheelhouse is for personal setup. Do not publish it with the repository.

1. On the connected PC, unpack a clean copy and run `.\Install.cmd --prepare-offline`. It uses your pip package index and writes wheels and `checksums.json` under `wheelhouse/`. Keep a trusted copy of the manifest. An existing nonempty directory is never replaced.
2. Copy the clean source and the prepared `wheelhouse/` to a short writable path on the offline PC, such as `D:\LBE`. Leave out virtual environments, private data, logs and settings.
3. In the destination folder run

```powershell
.\Install.cmd --offline
.\Start.cmd --check
.\Start.cmd --demo
```

Missing, extra or modified wheels stop installation before pip runs. A digest verifies consistency with the manifest, not who produced it. This procedure excludes Office, OCR packages and model weights. Offline flags cannot be combined with `--mineru` or `--paddle`.
