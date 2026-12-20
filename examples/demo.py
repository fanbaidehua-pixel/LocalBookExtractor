# SPDX-License-Identifier: AGPL-3.0-only
"""Create two original PDF pages, index them locally and point to a source."""
from pathlib import Path
import sys
import tempfile

import pymupdf

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "app"))

from ai_package import validate_package
from material_search import SearchIndex
from pipeline import BookProcessor, ProcessOptions


def make_pdf(target: Path) -> None:
    with pymupdf.open() as doc:
        for number, (title, body) in enumerate([
            ("Evaporation", "At the surface, some water molecules escape into the air."),
            ("Condensation", "On a cool window, water vapour can turn into droplets."),
        ], 1):
            page = doc.new_page(width=480, height=320)
            page.draw_rect((0, 0, 480, 54), color=None, fill=(0.08, 0.19, 0.29))
            page.insert_text((26, 35), "FIELD NOTES     /     WATER CYCLE", fontsize=12, color=(1,1,1))
            page.insert_text((26, 115), title, fontsize=27, color=(0.04, 0.38, 0.42))
            page.insert_text((26, 154), body, fontsize=13)
            page.insert_text((26, 290), f"LocalBookExtractor    |    Example {number} / 2", fontsize=10)
        doc.save(target)


def main() -> None:
    output = ROOT / "data" / "books"
    output.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=output) as temp:
        source = Path(temp) / "Water-cycle.pdf"
        make_pdf(source)
        job = BookProcessor().process(
            source, output, ProcessOptions(run_mineru=False, native_package=True,
                                           paddle_fallback=False, offline_only=True)
        )
    package = job.output_dir / "ai_package"
    verified = validate_package(package)
    if not verified["passed"]:
        raise RuntimeError(verified["errors"])
    hits = SearchIndex.load([job.manifest_path]).search("droplets", include_context=False)
    if len(hits) != 1 or hits[0].entry.page != 2:
        raise RuntimeError("Expected one direct match on page 2.")
    entry = hits[0].entry
    print(f"PDF page {entry.page}  /  {entry.element_id}  /  {entry.text.strip()}")
    print("Page preview:", entry.preview)
    print("Package:", package)


if __name__ == "__main__":
    main()
