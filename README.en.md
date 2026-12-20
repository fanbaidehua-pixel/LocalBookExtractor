# LocalBookExtractor

[简体中文](README.md) · **English** · [User guide](docs/guide.en.md) · [Third-party licenses](THIRD_PARTY.md)

LocalBookExtractor is a Windows desktop app for indexing PDF textbooks and PowerPoint slides. Each result keeps its source, page number and element ID so you can check the original page before quoting it.

For example, search your notes and slides for `droplets`. The app shows direct matches separately from figures that happen to be nearby. Open the page preview to see whether the figure actually describes the passage.

[Download v0.17.0](https://github.com/fanbaidehua-pixel/LocalBookExtractor/archive/refs/tags/v0.17.0.zip) · [Offline setup and light mode](docs/offline.md#english) · [Maintaining a fork](CONTRIBUTING.md)

**This is a one-time community release.** The software is free to use, with no registration, subscription or paid API. The original author does not plan ongoing maintenance. You are welcome to modify, share and maintain a fork under AGPL-3.0-only. Keep private material and unredacted logs out of public discussions.

## Pick the smallest tool you need

| Goal | Open | Requires |
| --- | --- | --- |
| Try the reader or search TXT and JSONL | Extract the ZIP and open [Reader.html](Reader.html) | A modern browser, no Python |
| Extract text and tables from PPTX | Drop a file onto [Read.cmd](Read.cmd) or double-click to choose files | Python 3.10+, no Office, third-party packages or models |
| Preserve full page images, annotations, chapters and source records | [Install.cmd](Install.cmd), then [Start.cmd](Start.cmd) | Windows and Python 3.12, plus optional OCR |

**Sharing only a few passages?** Search and check them in the reader. Click **Selected only** to review the selection, then **Save reading page**. The downloaded `selected.reading.html` opens offline and works without the original documents. Plain TXT export is also available.

![A search for dew point with one of two passages selected](docs/reader-en.png)

The file created by `Read.cmd` under `reading/` contains the full extracted text. Share only your reviewed selection, with permission. Check the text for sensitive information before sending it.

## Windows desktop app · Try the two-page example

Use Windows 10 or 11 x64 and [CPython 3.12 x64](https://www.python.org/downloads/windows/) with Tcl/Tk, pip and the Python Launcher. **The desktop interface is in Simplified Chinese.** Choose a short, writable path with ASCII characters, such as `D:\LBE`. No administrator privileges, cloud API key or GPU are required for the basic workflow.

1. [Download the source ZIP](https://github.com/fanbaidehua-pixel/LocalBookExtractor/archive/refs/heads/main.zip) and extract it, or clone the repository.
2. Double-click **Install.cmd**. This usually requires a network connection. [Offline installation](docs/offline.md#english) is also available. Packages go into `runtime/appenv` inside the project.
3. Double-click **Start.cmd**. Select **进入软件** (Open app) after the core check passes. You can skip OCR and PowerPoint for PDFs with selectable text.
4. Choose **选择 PDF / PPT** (Choose file), then **开始解析资料** (Start). Open **查看与检索 → 全文与高级搜索** (Browse → Search) when processing finishes.

To try the app without using a personal document, open PowerShell in the project directory after installation and run

```powershell
.\Start.cmd --demo
```

This creates a two-page PDF, builds and checks a package, then searches for `droplets` without reading your library or downloading models. Expect the following line.

```text
PDF page 2  /  P0002-E0003  /  On a cool window, water vapour can turn into droplets.
```

Open the printed `Page preview` path to see the original page. You can also reopen the app and find the Water-cycle example in **我的资料** (My library).

## Choose a mode

| Input | Requirements | Output |
| --- | --- | --- |
| PDF with selectable text | Core installation, default mode | Text, rendered pages, image locations, detectable tables and CSV files, a document map and a search index |
| Scans or typeset formulas | Optional MinerU and model files | OCR, layout, formula and table candidates, with page or region review |
| PDF when the primary OCR fails | Optional PaddleOCR fallback | CPU inference and raw page records. Check the original if preprocessing shifts the coordinates |
| PPT / PPTX | A local desktop application providing PowerPoint COM automation | Slide previews, native text, tables, media and speaker notes. Animations remain in the original |

Search, collections and manual corrections work with the core installation. An image-only page is preserved and flagged for review. Core mode cannot search text inside an image.

### Optional OCR

Close the app. Run one of the following commands from the repository root. Each engine uses a separate virtual environment.

```powershell
# MinerU only
py -3.12 -I -X utf8 install.py --mineru

# MinerU and the PaddleOCR fallback
py -3.12 -I -X utf8 install.py --mineru --paddle
```

The installer installs software packages only. Open **解析与外观设置** (Settings), then check **启用 OCR（MinerU）**. If weights are missing and you agree to contact model hosts, clear **禁止下载模型（默认）** (Block downloads) and process a non-sensitive scan first. Check **失败时启用备用识别（PaddleOCR）** to use the fallback. A successful MinerU run does not preload PaddleOCR weights.

Weights can use several GB. Re-enable the download block once the required models are present. The app starts with downloads blocked and native PDF extraction selected each time. See the [offline and troubleshooting guide](docs/guide.en.md).

## Trace a result to the page

Individual jobs default to `data/books/` and collections to `data/collections/`. Open `ai_package/` inside a job.

| File | Purpose |
| --- | --- |
| `index.json` | Page count, source SHA-256, file locations and processing metadata |
| `elements.jsonl` | One record per element, including its ID, page, type and text |
| `pages/` and `source/pages/` | Markdown notes and full-page PNG previews |
| `annotated_layout.pdf` | PDF with numbered element boxes |
| `review/elements_effective.jsonl` | Corrected PDF records when available. The original records are kept separately |
| `integrity_report.json` | PDF package reference checks. Verify recognition accuracy against the page |

Combine keywords, phrases, page ranges and element types. Element IDs can repeat across books, so cite the source ID as well. You can pass selected, reviewed material to an AI tool yourself. The app does not automatically submit packages to a chat service.

## Before sharing

**Packages contain copies of original documents.** Slides may contain speaker notes, hidden pages and embedded files. Manifests and diagnostic logs may include file names, local paths or excerpts. Keep outputs, caches and unreviewed logs out of public repositories and issues.

This repository contains source, tests and interface assets. It does not distribute model weights, third-party runtimes, private books or extracted material. Process only trusted files you have permission to use. See the [data and privacy notes](docs/guide.en.md).

## Tests and contributions

Run these after the core install in an interactive Windows desktop session.

```powershell
.\Start.cmd --check
.\runtime\appenv\Scripts\python.exe -I -X utf8 app\portable_runtime.py appenv --tests discover -s tests -v
```

Use synthetic fixtures in your fork. See [Maintaining a fork](CONTRIBUTING.md) and the [verification notes](docs/verification.md) for real and simulated test coverage.

## License

The application source is licensed under [GNU AGPL v3.0 only](LICENSE). PyMuPDF, MinerU, PaddleOCR and their models have their own terms. Read [Third-party licenses and distribution](THIRD_PARTY.md) before redistributing applications or weights.

Copyright © 2026 LocalBookExtractor contributors.
