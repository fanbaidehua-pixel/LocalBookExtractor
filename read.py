# SPDX-License-Identifier: AGPL-3.0-only
"""Text-only reading copies. PPTX needs just Python. PDF also needs PyMuPDF."""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import posixpath
import re
import sys
import tempfile
import xml.etree.ElementTree as ET
import zipfile

ROOT = Path(__file__).resolve().parent
SLOT = '<script id="book" type="application/json">[]</script>'
LIMIT = 64 * 1024 * 1024
P = "{http://schemas.openxmlformats.org/presentationml/2006/main}"
A = "{http://schemas.openxmlformats.org/drawingml/2006/main}"
R = "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}"


def _xml(archive, name):
    info = archive.getinfo(name)
    if info.file_size > 16 * 1024 * 1024 or info.flag_bits & 1:
        raise ValueError("Oversized or encrypted slide XML / XML 过大或已加密")
    raw = archive.read(info).decode("utf-8-sig")
    if "\x00" in raw or re.search(r"<!\s*(DOCTYPE|ENTITY)", raw, re.I):
        raise ValueError("Unsupported XML declaration / 不支持该 XML 声明")
    for component, uri in (("presentationml/main", P), ("drawingml/main", A),
                            ("officeDocument/relationships", R)):
        raw = raw.replace("http://purl.oclc.org/ooxml/" + component, uri[1:-1])
    return ET.fromstring(raw)


def _visible_shapes(tree):
    for shape in tree:
        if shape.tag not in {P + "sp", P + "graphicFrame", P + "grpSp", P + "cxnSp"}:
            continue
        props = shape.find("./*/" + P + "cNvPr")
        if props is not None and props.get("hidden", "0").lower() in {"1", "true", "on"}:
            continue
        if shape.tag == P + "grpSp":
            yield from _visible_shapes(shape)
        else:
            yield shape


def _paragraph(node):
    return "".join((part.text or "") if part.tag == A + "t" else "\n"
                   for part in node.iter() if part.tag in {A + "t", A + "br"}).strip()


def slides(path: Path):
    """Read native text in slide order, never execute Office or follow linked data."""
    with zipfile.ZipFile(path) as archive:
        names = archive.namelist()
        if len(names) > 50000 or len(names) != len(set(names)):
            raise ValueError("Unexpected package structure / 课件结构异常")
        if any("vbaproject" in name.lower() for name in names):
            raise ValueError("Please save a macro-free PPTX / 请使用无宏 PPTX")
        presentation = _xml(archive, "ppt/presentation.xml")
        rels = _xml(archive, "ppt/_rels/presentation.xml.rels")
        targets = {rel.get("Id"): rel.get("Target", "") for rel in rels
                   if rel.get("Type", "").endswith("/slide") and
                   rel.get("TargetMode", "Internal").lower() == "internal"}
        consumed = 0
        seen = set()
        for page, ref in enumerate(presentation.findall(P + "sldIdLst/" + P + "sldId"), 1):
            target = targets[ref.attrib[R + "id"]]
            part = posixpath.normpath(posixpath.join("ppt", target)).lstrip("/")
            if not re.fullmatch(r"ppt/slides/[^/\\:]+\.xml", part) or part in seen:
                raise ValueError("Invalid slide reference / 幻灯片引用异常")
            seen.add(part)
            consumed += archive.getinfo(part).file_size
            if consumed > 4 * LIMIT:
                raise ValueError("Split this large deck first / 请先拆分大型课件")
            slide = _xml(archive, part)
            if slide.get("show", "1").lower() in {"false", "0", "off"}:
                continue
            tree = slide.find(P + "cSld/" + P + "spTree")
            if tree is None:
                continue
            for shape in _visible_shapes(tree):
                table = shape.find(".//" + A + "tbl")
                if table is not None:
                    for row in table.findall(A + "tr"):
                        cells = [" ".join(_paragraph(p) for p in cell.iter(A + "p"))
                                 for cell in row.findall(A + "tc")]
                        yield page, "  |  ".join(cells)
                else:
                    for item in shape.iter(A + "p"):
                        yield page, _paragraph(item)


def pdf_blocks(path: Path):
    try:
        import pymupdf
    except ImportError:
        raise ValueError("PDF needs PyMuPDF. Run Install.cmd first / 解析 PDF 请先安装基础版。") from None
    with pymupdf.open(path) as doc:
        if doc.needs_pass:
            raise ValueError("Password-protected PDF / 需要无密码的 PDF 副本")
        for page, sheet in enumerate(doc, 1):
            for block in sheet.get_text("blocks", sort=True):
                if block[6] == 0:
                    yield page, block[4]


def make_reader(paths, output):
    items, size = [], 0
    for source, filename in enumerate(paths, 1):
        path = Path(filename)
        extension = path.suffix.lower()
        if extension not in {".pptx", ".pdf"}:
            raise ValueError("Use PPTX or PDF. For JSONL and TXT, open Reader.html directly.")
        start = len(items)
        for page, text in (slides(path) if extension == ".pptx" else pdf_blocks(path)):
            text = text.strip()
            if not text:
                continue
            size += len(text.encode("utf-8"))
            if size > LIMIT or len(items) >= 100000:
                raise ValueError("Please split into smaller documents / 请拆分后再试")
            items.append([source, page, text])
        if len(items) == start:
            raise ValueError(f"#{source}: No native text. Use OCR for scans / 未找到可提取文字，扫描件请使用 OCR。")
    if not items:
        raise ValueError("No input / 没有输入")
    template = (ROOT / "Reader.html").read_text(encoding="utf-8")
    if template.count(SLOT) != 1:
        raise ValueError("The reader template is missing or incompatible.")
    payload = json.dumps(items, ensure_ascii=False, separators=(",", ":")).replace("<", r"\u003c")
    html = template.replace(SLOT, SLOT.replace("[]", payload))
    output.mkdir(exist_ok=True, parents=True)
    with tempfile.NamedTemporaryFile("w", suffix=".reading.html", prefix="book-",
                                     dir=output, encoding="utf-8", delete=False) as target:
        target.write(html)
    return Path(target.name), len(items)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("files", type=Path, nargs="*")
    parser.add_argument("-o", "--out", type=Path, default=ROOT / "reading")
    args = parser.parse_args()
    paths = args.files
    if not paths:
        import tkinter as tk
        from tkinter import filedialog
        window = tk.Tk()
        window.withdraw()
        try:
            paths = filedialog.askopenfilenames(title="选择课件或 PDF · Select files",
                                                filetypes=[("PPTX / PDF", "*.pptx *.pdf")])
        finally:
            window.destroy()
        if not paths:
            return
    try:
        target, count = make_reader(paths, args.out)
    except (ValueError, RuntimeError, OSError, KeyError, zipfile.BadZipFile, ET.ParseError) as exc:
        parser.exit(1, f"Error / 读取失败: {exc}\n")
    print(f"{count} 段 / passages\n{target}")
    print("这是全文副本。分享前先逐段确认。 / Full text copy. Review before sharing.")


if __name__ == "__main__":
    main()
