# SPDX-License-Identifier: AGPL-3.0-only
"""PaddleOCR page outputs to the shared evidence package, preserving raw results."""
import json
import math
from pathlib import Path
import pymupdf as fitz

from ai_package import build_ai_package


def paddle_results_ready(results, expected):
    try:
        records = [json.loads(path.read_text(encoding='utf-8')) for path in Path(results).rglob('*_res.json')]
        records = [record.get('res', record) for record in records]
        return len(records) == expected and {int(record['page_index']) for record in records} == set(range(expected)) and all(int(record['page_count']) == expected for record in records)
    except (OSError, ValueError, KeyError, TypeError):
        return False


def build_paddle_package(source, results, output, source_hash, progress, check_cancel):
    results = Path(results)
    with fitz.open(source) as document:
        page_count = document.page_count
    pages = {}
    for path in sorted(results.rglob('*_res.json')):
        check_cancel()
        record = json.loads(path.read_text(encoding='utf-8'))
        if 'res' in record:
            record = record['res']
        index = int(record.get('page_index', -1))
        if not 0 <= index < page_count or index in pages:
            raise ValueError('Paddle页码重复或越界，不能提交资料包')
        if int(record.get('page_count', page_count)) != page_count:
            raise ValueError('Paddle输出页数与原PDF不一致')
        width, height = float(record['width']), float(record['height'])
        if width <= 0 or height <= 0:
            raise ValueError('Paddle页面尺寸无效')
        blocks = []
        for item in record.get('parsing_res_list', []):
            label = item.get('block_label', 'unknown')
            kind = {'formula':'equation', 'paragraph_title':'paragraph_title', 'doc_title':'doc_title',
                    'image':'image', 'table':'table', 'chart':'chart', 'text':'text'}.get(label, 'text')
            raw = item.get('block_bbox')
            bbox = None
            if isinstance(raw, list) and len(raw) == 4:
                coords = [float(value)/size for value, size in zip(raw, (width, height, width, height))]
                if all(math.isfinite(value) for value in coords):
                    x0,y0,x1,y1 = [min(1.0, max(0.0, value)) for value in coords]
                    if x0 < x1 and y0 < y1:
                        bbox = [x0,y0,x1,y1]
            text = str(item.get('block_content', ''))
            blocks.append({'type':kind, 'bbox':bbox, 'content':[{'type':'text', 'content':text}],
                           'producer':'paddleocr', 'paddle_block':item,
                           'coordinate_note':'Paddle页面坐标归一化；预处理可能改变几何位置，裁切需对照原页。'})
        pages[index] = {'page_idx':index, 'blocks':blocks}
    if set(pages) != set(range(page_count)):
        raise ValueError(f'Paddle结果尚不完整：{len(pages)}/{page_count}页，不能当作完整资料包提交')
    export = results / 'package_export'
    export.mkdir(exist_ok=True)
    middle = export / 'middle_json.json'
    middle.write_text(json.dumps({'schema':'docvortex.middle', 'producer':'paddleocr',
                                 'pages':[pages[i] for i in range(page_count)]}, ensure_ascii=False), encoding='utf-8')
    # Embed the untouched original result records before shared-package validation/commit.
    return build_ai_package(source, middle, export, output, source_hash,
                            progress_callback=progress, cancel_check=check_cancel)
