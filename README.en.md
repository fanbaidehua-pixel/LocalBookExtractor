# LocalBookExtractor

[简体中文](README.md) · **English** · [User guide](docs/guide.en.md) · [Offline setup](docs/offline.md#english) · [Release and checksums](https://github.com/fanbaidehua-pixel/LocalBookExtractor/releases/tag/v0.17.1)

Search PDF textbooks and PowerPoint slides on your own computer, then open the original page to check a match. To share a few passages with a classmate, save your selection as a single web page they can read offline.

The software is free. No account or paid API is required. The Windows app is in Simplified Chinese. The browser reader supports English and Chinese.

> **v0.17.1 · Final patch** — 22 fixes covering review saves, collection updates, rotated PDF annotations, search and offline sharing. The original author has ended maintenance. [Forks are welcome](CONTRIBUTING.md). [Changes and verification](docs/verification.md).

## Choose a download

| What you want to do | Download | Getting started |
| --- | --- | --- |
| Try the sample or select passages from TXT and JSONL files | [Offline reader · HTML](https://github.com/fanbaidehua-pixel/LocalBookExtractor/releases/download/v0.17.1/Reader.html) | Open the downloaded file in a modern browser. No installation needed |
| Extract text and table cells from PPTX slides | [Lightweight reader · ZIP](https://github.com/fanbaidehua-pixel/LocalBookExtractor/releases/download/v0.17.1/LocalBookExtractor-Reader-0.17.1.zip) | Extract the ZIP on Windows and run `Read.cmd`. Requires Python 3.10+ and works without Office |
| Search across books, check pages, correct records or process scans | [Windows desktop source · ZIP](https://github.com/fanbaidehua-pixel/LocalBookExtractor/archive/refs/tags/v0.17.1.zip) | Extract the ZIP, run `Install.cmd`, then `Start.cmd`. Requires Python 3.12 x64. OCR is optional |

**Try the reader first.** Open the built-in example about water droplets on a window. Search for “dew point” and select the sentence that explains how droplets form. Click **Selected only**, review the passage, then click **Save reading page**. Open the downloaded `selected.reading.html` to see what your reader will receive.

![Searching for dew point in the offline reader, with one of two matches selected](docs/reader-en.png)

**Check the filename before sharing.** The files that `Read.cmd` creates under `reading/` contain all the extracted text. The reader exports `selected.reading.html` and `selected.reading.txt` with only the selected passages, source numbers and page or line numbers. Review the text for private information and make sure you have permission to share it.

**Upgrading from v0.17.0?** Stop the old app and install this release in a fresh directory. Back up important jobs with their review records. Use the task picker to open an existing folder, or point the output directory at its parent. Leave the old Python environment in place. Previously exported standalone HTML pages keep their old code. Open the original JSONL in the new reader to create fresh excerpts.

## Trace a result to the original page

Suppose you search several textbooks for “evaporation”. A paragraph or caption containing the word is a direct match. The desktop app lists nearby figures separately as possible matches. Open the page preview to see whether a figure actually illustrates the passage.

### Install and run the desktop app

1. On Windows 10 or 11 x64, install [CPython 3.12 x64](https://www.python.org/downloads/windows/) with Tcl/Tk, pip and the Python Launcher. The core workflow runs on a CPU.
2. Extract the [desktop source ZIP](https://github.com/fanbaidehua-pixel/LocalBookExtractor/archive/refs/tags/v0.17.1.zip) to a short, writable ASCII path such as `D:\LBE`. Run **Install.cmd**. It installs dependencies under `runtime/appenv` inside the project. You can also [prepare an offline installation](docs/offline.md#english).
3. Run **Start.cmd**. Click **进入软件** (Open app) after the core check passes. Click **选择 PDF / PPT** (Choose file), then **开始解析资料** (Start).
4. When the job finishes, open **查看与检索 → 全文与高级搜索** (Browse → Search). Combine keywords and phrases, or filter by source, page range and element type.

<details>
<summary>Run a two-page PDF example without using a personal document</summary>

Open PowerShell in the project folder after installation and run

```powershell
.\Start.cmd --demo
```

The demo generates a two-page PDF, builds an index, checks file references and searches for `droplets`. It runs locally without reading your documents or downloading models. Expect this result.

```text
PDF page 2  /  P0002-E0003  /  On a cool window, water vapour can turn into droplets.
```

Open the printed `Page preview` path to check page 2. You can also click **刷新资料库** (Refresh) in the app and find the Water-cycle example.

</details>

### Which components do you need?

| Input | Processing mode | What to check |
| --- | --- | --- |
| PDF with selectable text | The core app reads embedded text and preserves page images, figure locations and detectable tables. Tables can be exported as CSV | Column order and table cells |
| Scans or typeset equations | Install MinerU and its models. Core mode preserves pages without extractable text and flags them for review | Numbers, subscripts, formulas and figure captions |
| PDF that the primary OCR engine could not process | Optionally run PaddleOCR as a CPU fallback | Preprocessing can shift coordinates. Check the original page |
| PPT or PPTX with slide layout | Requires a desktop application providing PowerPoint COM automation. Close the presentation application first | Previews are static. Open the original for animations and interactive content |

<details>
<summary>Install OCR and prepare models</summary>

Close the app. Run one of these commands from the project folder. Each engine has its own virtual environment.

```powershell
# MinerU only
py -3.12 -I -X utf8 install.py --mineru

# MinerU and the PaddleOCR fallback
py -3.12 -I -X utf8 install.py --mineru --paddle
```

These commands install software packages only. Open **解析与外观设置** (Settings) and check **启用 OCR（MinerU）** (Enable OCR). Model downloads are blocked by default. If weights are missing and you agree to contact model hosts, clear **禁止下载模型（默认）** (Block downloads). Start with a non-sensitive scan. Weights can require several GB of disk space.

For fallback processing, check **失败时启用备用识别（PaddleOCR）**. A successful MinerU run does not preload PaddleOCR weights. Re-enable the download block once models are ready. Each new session starts in native PDF mode with downloads blocked.

</details>

## Find your results

Individual jobs default to `data/books/` and collections to `data/collections/`. Open `ai_package/` inside an individual job.

| What you need | Where to look |
| --- | --- |
| Page count, source hash and processing metadata | `index.json` |
| Original records with page numbers and element IDs | `elements.jsonl`, one element per line |
| Page notes and original page previews | Markdown in `pages/` and PNGs in `source/pages/` |
| Numbered PDF elements and bounding boxes | `annotated_layout.pdf` |
| Corrected PDF records | Prefer `review/elements_effective.jsonl` when present. The original records are kept |
| PDF package reference checks | `integrity_report.json`. Verify recognition accuracy separately |

When citing multiple books, include the source and page number alongside each element ID. IDs can repeat across books.

> **Keep the full package private.** It contains a copy of the original. Slides may include hidden pages, speaker notes and embedded files. Logs and manifests may reveal filenames, local paths or excerpts. Process only trusted files you have permission to use. See the [privacy and troubleshooting guide](docs/guide.en.md).

**Tables.** CSV output quotes fields and adds a text prefix to cells that may be treated as formulas. The original extracted values are in `tables/*.cells.json` for PDFs and in the `table_rows` field of `elements.jsonl` for slides. Import unfamiliar CSVs as text and compare them with the original.

## Verification, licensing and maintenance

[Verification notes](docs/verification.md) · [Code map and fork guide](CONTRIBUTING.md) · [Third-party terms](THIRD_PARTY.md)

Run the checks below in an interactive Windows desktop session after installing the core app.

```powershell
.\Start.cmd --check
.\runtime\appenv\Scripts\python.exe -I -X utf8 app\portable_runtime.py appenv --tests discover -s tests -v
```

You're welcome to share the software, adapt it or maintain a fork under [AGPL-3.0-only](LICENSE). This repository excludes third-party runtimes, model weights and personal documents. PyMuPDF, MinerU, PaddleOCR and models have their own terms.

Copyright © 2026 LocalBookExtractor contributors.
