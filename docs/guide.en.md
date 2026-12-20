# User guide and data handling

[English README](../README.en.md) · [简体中文](guide.zh-CN.md)

Full slide rendering requires a desktop Office application. For text and table cells only, see [PPTX without Office](offline.md#english).

## Trace a search result

Run `.\Start.cmd --demo` in the project folder. Reopen the app or click **刷新资料库** (Refresh). In **查看与检索** (Browse), search for `droplets`. Open the match and check the sentence on page 2. Each demo run creates a new job. Use the source filter if you have run it more than once.

- A direct match is text in an element, caption or structured record. Nearby and same-page figures are candidates. Check that a figure actually belongs to the paragraph before citing it.
- Search within one element, a page or a neighborhood. Try `water AND (surface OR droplets)`. Search uses recorded text and structure. It cannot recover words missing from the index.
- Use **文字复核 / 章节** (Review / Chapters) for corrections. The app keeps edits in a separate layer. If the underlying element changes, an old correction with a mismatched fingerprint is skipped. Cite the source and PDF page. Check the printed page label separately.
- Collections keep source IDs and previous revisions. They can duplicate originals and previews. Follow `package.json` to the current index. Semantically similar passages are not silently removed.

## Modes

**PDF with selectable text.** The core install preserves the original, page images, text and detectable tables. Check reading order, multicolumn layouts, rotation, merged cells, equations and unusual font encodings. Pages with no extracted text are retained and flagged.

**Scans.** Follow the [installation instructions](../README.en.md). Select **解析与外观设置 → 启用 OCR（MinerU） → 完成** (Settings → Enable OCR → Done). Import the original again to create a new job with a different mode. Resuming a job uses its saved mode with the current download preference.

**Presentations.** Close existing slide decks and PowerPoint first. The app opens an archived copy as read-only through Windows COM, exports static previews and reads OOXML elements. Encrypted files, macros or external media links can block conversion. Use a trusted macro-free copy or export to PDF locally. A PDF export loses native notes, media and animations. Do not open untrusted attachments with this tool.

## Recovery and corrections

Resume from the original job directory. The app checks the archived PDF and page images, writes per-page records to `quality/checkpoints/` and merges them into `manifest.json` at stage boundaries and orderly cancellation. Keep the folders together. A page with no elements can be viewed without retaining a previous edit target.

If a save is interrupted, keep `.review-pending` and the matching staging directory. Close applications holding the files and reopen review to attempt recovery. Back up `review/overrides.json` and the original job. Reload stale windows before applying corrections. A new collection snapshot becomes current only after validation. Resuming an existing queue retains recorded extraction options and honors the current network choice.

Previously exported HTML, annotation files, CSVs and collection snapshots are unchanged. To regenerate them, keep a backup and use a separate output folder. Corrections belong to their original job and do not automatically transfer to a fresh extraction.

## Network and privacy

| Operation | Behavior |
| --- | --- |
| Setup | pip downloads packages from your configured package index. Rebuild the separate environments on each machine |
| Core PDF and demo | Use local libraries. No model or chat account needed |
| OCR | Downloads are blocked by default. With permission, the engines can contact model hosts. For strict isolation, provision models in advance and verify without network access |
| Slides | Local Office handles conversion under its own network and privacy policies |

The download block sets engine flags and rejects ordinary Python socket connections in OCR subprocesses. It cannot enforce OS-level network isolation. No API key is required. The MinerU adapter refuses a configured remote vision endpoint or language-model-assisted processing.

**Treat these locations as private.** Other tools can sync data if you choose a shared or cloud-backed output folder.

- `data/` and custom output folders may contain full originals, text, images, notes, hidden slides, search settings and job state. A package may reproduce a whole book.
- `logs/` and per-job logs may reveal local paths, filenames and error details. Redact diagnostic excerpts before sharing.
- `runtime/` and `models/` contain machine-specific packages and caches. Ignore rules help with Git staging only.
- Keep original files. Check for corrections, past revisions and unfinished tasks before cleaning any output. **安全停止** (Stop safely) retains checkpoints.

## Troubleshooting

- **No py command.** Install the Python Launcher with CPython 3.12 x64, or run that interpreter by absolute path with `-I -X utf8 install.py`.
- **Path or encoding error.** Extract fresh sources under a short writable ASCII path such as `D:\LBE` and reinstall. Use a short output directory for nested slide packages. Preserve old jobs separately.
- **Core check passes but OCR fails.** Core readiness and model availability are separate. MinerU uses `models/mineru/models/` and PaddleOCR uses `models/paddlex/`. Complete a synthetic scan before processing sensitive material.
- **Interrupted task.** Select the original task or collection and click **继续中断任务** (Resume). If the source hash has changed, keep the old folder and import the correct copy as a new task.
- **Large output.** Page renders, annotated PDFs, assets and historical collections can take substantial space. Try a few pages first and check the actual output size.
