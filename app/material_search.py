# SPDX-License-Identifier: AGPL-3.0-only
"""Read-only lexical multimodal search. Context and co-occurrence are candidates, not semantics."""
from __future__ import annotations

import json
import re
import unicodedata
from difflib import SequenceMatcher
from collections import Counter, defaultdict
from dataclasses import dataclass
from pathlib import Path
from bisect import bisect_left
from record_io import checked_view, json_rows

VISUAL = {'image', 'chart', 'table', 'equation', 'shape', 'group'}
TEXT_FIELDS = {'text', 'caption', 'content', 'latex', 'formula', 'table_rows', 'notes', 'title', 'label'}


def normalized(text):
    return re.sub(r'\s+', '', unicodedata.normalize('NFKC', str(text))).casefold()


def nested_text(value, depth=0, *, cell=False):
    """Index content fields, not coordinates, page indices or arbitrary arrays."""
    if depth > 20:
        return ''
    if isinstance(value, dict):
        parts = []
        for key, item in value.items():
            if key in TEXT_FIELDS:
                parts.append(nested_text(item, depth+1, cell=key == 'table_rows'))
            elif key in {'source_block', 'blocks', 'lines', 'spans', 'children', 'cells', 'rows', 'paddle_block'}:
                if isinstance(item, (dict, list)):
                    parts.append(nested_text(item, depth+1))
        return '\n'.join(part for part in parts if part)
    if isinstance(value, list):
        fields = (nested_text(item, depth+1, cell=cell) for item in value)
        return '\n'.join(part for part in fields if part)
    if isinstance(value, str) or (cell and type(value) in (int, float)):
        return str(value)
    return ''


def structure_for(record):
    # If a human replaced the visible text, its raw OCR payload remains
    # available for audit but cannot silently re-enter normal search.
    original = record.get('original_values') or {}
    if any(k in original and original[k] != record.get(k) for k in ('text', 'caption')):
        return ''
    keys = ('source_block', 'table_rows', 'latex', 'formula', 'notes')
    return nested_text({k: record[k] for k in keys if k in record})


def source_warning(source):
    issues = source.get('warnings') or []
    if not issues:
        return ''
    pages = sorted({issue['page'] for issue in issues
                    if isinstance(issue, dict) and type(issue.get('page')) is int})
    label = '、'.join(map(str, pages[:10])) + ('…' if len(pages) > 10 else '')
    details = f'，涉及第 {label} 页' if pages else ''
    return f"{source['id']} · {source.get('title', '')}：{len(issues)} 项来源警告{details}，请复核原件。"


def contained(root, relative):
    if not relative:
        return None
    path = (root / str(relative)).resolve()
    if not path.is_relative_to(root.resolve()):
        raise ValueError('索引引用越界：' + str(relative))
    return path


@dataclass
class Entry:
    key: str
    element_id: str
    source: str
    source_key: str
    page: int
    order: int
    kind: str
    text: str
    structure: str
    crop: Path | None
    preview: Path | None
    package: Path


@dataclass
class Hit:
    entry: Entry
    reason: str
    evidence: str
    score: int
    candidate: bool = False


class SearchIndex:
    def context_for(self, entry, radius=2):
        """Neighboring evidence, bounded to the same source and page."""
        page = self.by_page.get((entry.source_key, entry.page), [])
        position = next((i for i, other in enumerate(page) if other.key == entry.key), None)
        if position is None:
            return []
        return [other for other in page[max(0, position-radius):position+radius+1]
                if other.key != entry.key and (other.text or other.structure)]

    def spelling_suggestions(self, query, limit=6):
        """Possible typos/OCR variants from actual headings, never silent expansion."""
        term = normalized(query)
        if not 2 <= len(term) <= 20 or len(query.split()) != 1:
            return []
        candidates = []
        for heading, count in self.heading_terms.items():
            target = normalized(heading)
            if term == target or len(target) < 2:
                continue
            ratio = SequenceMatcher(None, term, target).ratio()
            if ratio >= 0.65:
                candidates.append((ratio, count, heading))
        candidates.sort(key=lambda row: (-row[0], -row[1], row[2]))
        return [{'term': heading, 'count': count, 'reason': '近似标题词；可能是输入/OCR差异，需手动确认'}
                for _, count, heading in candidates[:limit]]

    def __init__(self, entries, warnings=None):
        self.entries = entries
        self.warnings = warnings or []
        self.by_page = defaultdict(list)
        self.direct_text = {}
        self.structure_text = {}
        self.heading_terms = Counter()
        for entry in entries:
            self.by_page[(entry.source_key, entry.page)].append(entry)
            self.direct_text[entry.key] = normalized(entry.text)
            self.structure_text[entry.key] = normalized(entry.structure)
            if entry.kind in {'doc_title', 'paragraph_title', 'title'}:
                for term in re.findall(r'[\u4e00-\u9fff]{2,14}|[a-zA-Z][a-zA-Z-]{2,30}', entry.text):
                    if len(term) <= 14:
                        self.heading_terms[term] += 1
        for page in self.by_page.values():
            page.sort(key=lambda item: item.order)

    @classmethod
    def load(cls, manifests, progress=None):
        entries, warnings = [], []
        for manifest_path in dict.fromkeys(Path(p).resolve() for p in manifests):
            if progress:
                progress(f'正在读取 {manifest_path.parent.name}；已载入 {len(entries)} 个元素')
            try:
                manifest = json.loads(manifest_path.read_text(encoding='utf-8'))
                job = manifest_path.parent
                collection = manifest.get('kind') == 'material_collection'
                package = job if collection else job / 'ai_package'
                if collection:
                    pointer = json.loads((package / 'package.json').read_text(encoding='utf-8'))
                    index_path = contained(package, pointer['index'])
                    index = json.loads(index_path.read_text(encoding='utf-8'))
                    elements_path = contained(package, pointer['elements'])
                    rows = json_rows(elements_path)
                    sources = {s['id']: s for s in index['sources']}
                else:
                    index = json.loads((package / 'index.json').read_text(encoding='utf-8'))
                    rows = checked_view(package, index)
                    sources = {}
                title = Path(manifest.get('source', {}).get('original_path') or job.name).stem
                local_entries = []
                order_by_page = Counter()
                for record in rows:
                    source = sources.get(record.get('source_id'), {})
                    if collection and not source:
                        raise ValueError('集合元素的来源不存在')
                    base = contained(package, source['path']) if source else package
                    page = int(record.get('page') or 0)
                    order_by_page[(base, page)] += 1
                    preview = contained(package, record.get('preview_path'))
                    if not preview:
                        for pattern in ('page', 'slide'):
                            path = contained(base, f'source/pages/{pattern}_{page:04d}.png')
                            if path.is_file():
                                preview = path
                                break
                    text = '\n'.join(str(record.get(k) or '') for k in ('text', 'caption'))
                    local_entries.append(Entry(
                        key=str(package) + '::' + str(record['id']), element_id=str(record['id']),
                        source=source.get('title') or title, source_key=str(base), page=page,
                        order=int(record.get('order') or order_by_page[(base, page)]),
                        kind=str(record.get('type') or 'unknown'), text=text, structure=structure_for(record),
                        crop=contained(package, record.get('crop_path') or record.get('mineru_asset_path')),
                        preview=preview, package=base))
                    if progress and len(local_entries) % 500 == 0:
                        progress(f'正在读取 {title}；当前已读取 {len(entries)+len(local_entries)} 个元素')
                if 'element_count' in index and len(local_entries) != index['element_count']:
                    raise ValueError('检索视图与声明的元素数量不一致')
                if collection:
                    warnings.extend(msg for msg in map(source_warning, sources.values()) if msg)
                entries.extend(local_entries)
                if manifest.get('review_required') or index.get('review', {}).get('required'):
                    warnings.append(title + '：有OCR/模型待复核警告，搜索不能证明全文识别完整。')
            except (OSError, ValueError, KeyError, TypeError) as exc:
                warnings.append(str(manifest_path.parent.name) + '：未载入（' + str(exc) + '）')
        return cls(entries, warnings)

    def search(self, query, include_context=True):
        terms = [normalized(term) for term in re.split(r'[\s,，]+', query.strip()) if normalized(term)]
        if not terms:
            return []
        matches = lambda text: all(term in text for term in terms)
        hits, direct_keys, matching_pages = {}, set(), defaultdict(list)
        for entry in self.entries:
            direct, structure = self.direct_text[entry.key], self.structure_text[entry.key]
            if matches(direct):
                hit = Hit(entry, '正文 / 图注直接命中', entry.text, 100)
            elif all(term in direct or term in structure for term in terms):
                hit = Hit(entry, '公式 / 表格 / 结构文字命中', entry.text + '\n' + entry.structure, 90)
            else:
                continue
            hits[entry.key] = hit
            direct_keys.add(entry.key)
            matching_pages[(entry.source_key, entry.page)].append(entry)
        if include_context:
            for page_key, matched in matching_pages.items():
                matched.sort(key=lambda other: other.order)
                orders = [other.order for other in matched]
                for entry in self.by_page[page_key]:
                    if entry.kind not in VISUAL or entry.key in direct_keys:
                        continue
                    pos = bisect_left(orders, entry.order)
                    evidence = min(matched[max(0, pos-1):pos+1], key=lambda other: abs(other.order-entry.order))
                    near = abs(evidence.order-entry.order) <= 3
                    hits[entry.key] = Hit(entry, '邻近正文候选' if near else '同页内容候选',
                                          f'依据：{evidence.element_id}\n{evidence.text}\n{evidence.structure}',
                                          50 if near else 25, True)
        return sorted(hits.values(), key=lambda hit: (-hit.score, hit.entry.source, hit.entry.page, hit.entry.order))

    def suggest(self, query, hits, limit=8):
        # Mine only matched evidence. Do not call a model or treat these as synonyms.
        eligible = [hit for hit in hits if not hit.candidate and hit.entry.kind not in {'index', 'header', 'footer', 'page_number', 'doc_title'}]
        sample = eligible if len(eligible) <= 80 else [eligible[i*len(eligible)//80] for i in range(80)]
        if not sample:
            return []
        query_norm = normalized(query)
        contexts = [re.sub(r'\\[A-Za-z]+|<[^>]+>', ' ', (hit.entry.text + '\n' + hit.entry.structure)[:4000]) for hit in sample]
        counts = Counter()
        english_stop = {'the', 'and', 'or', 'for', 'with', 'from', 'that', 'this', 'these', 'those', 'are', 'was', 'were',
                        'which', 'not', 'but', 'can', 'has', 'have', 'into', 'their', 'than', 'such', 'also', 'mathrm',
                        'left', 'right', 'frac', 'operatorname', 'begin', 'end', 'text', 'mathbf', 'mathit',
                        'all', 'them', 'use', 'com', 'www', 'http', 'https', 'page', 'figure', 'table'}
        generic = {'操作', '计算', '表示', '进行', '方法', '根据', '可以', '过程', '情况', '采用', '得到', '关系', '因此', '不同', '一般'}
        for text in contexts:
            text_norm = normalized(text)
            seen = set()
            for run in re.findall(r'[\u4e00-\u9fff]{2,40}|[A-Za-z][A-Za-z-]{2,30}', text):
                if run.isascii():
                    if run.casefold() not in english_stop:
                        seen.add(run.casefold())
                else:
                    for length in range(2, 7):
                        seen.update(run[i:i+length] for i in range(len(run)-length+1))
            for term in self.heading_terms:
                if normalized(term) in text_norm and normalized(term) not in english_stop:
                    seen.add(term)
            counts.update(seen)
        stop = set('的了是在为与和及或有由对将可其于中以从把当但则所也很更这那本该者一个')
        fragments = set()
        for longer, count in counts.items():
            for length in range(2, len(longer)):
                for i in range(len(longer)-length+1):
                    fragment = longer[i:i+length]
                    if counts.get(fragment) == count:
                        fragments.add(fragment)
        candidates = []
        for term, count in counts.items():
            norm = normalized(term)
            if norm == query_norm or term in generic or norm in english_stop or len(term) < 2 or (not term.isascii() and (term[0] in stop or term[-1] in stop)):
                continue
            if count < 2 and term not in self.heading_terms and query_norm not in norm:
                continue
            # Discard fragments when a longer phrase has equal support.
            if term in fragments:
                continue
            score = count * (1 + len(term)/6) + (8 if term in self.heading_terms else 0) + (6 if query_norm in norm else 0)
            candidates.append((score, term, count))
        candidates.sort(key=lambda row: (-row[0], row[1]))
        result = []
        for _, term, count in candidates:
            if any(normalized(term) in normalized(item['term']) or normalized(item['term']) in normalized(term) for item in result):
                continue
            result.append({'term': term, 'count': count, 'reason': '标题词 / 命中证据共现' if term in self.heading_terms else '命中证据共现候选'})
            if len(result) >= limit:
                break
        return result
