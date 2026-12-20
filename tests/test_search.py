# SPDX-License-Identifier: AGPL-3.0-only
import json
import sys
import tempfile
import time
import tkinter as tk
import unittest
from pathlib import Path
from unittest import mock

from PIL import Image
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'app'))
from material_search import SearchIndex
from search_window import SearchWindow, hit_summary


class SearchTest(unittest.TestCase):
    def test_near_title_suggestion_is_manual_and_has_actual_evidence(self):
        index = SearchIndex.load([self.manifest])
        before = self.raw.read_bytes()
        self.assertEqual(index.search('回留比'), [])
        suggestions = index.spelling_suggestions('回留比')
        self.assertIn('回流比', {item['term'] for item in suggestions})
        self.assertTrue(all(item['term'] in index.heading_terms for item in suggestions))
        self.assertTrue(all('需手动确认' in item['reason'] for item in suggestions))
        self.assertEqual(index.spelling_suggestions('完全无关词'), [])
        self.assertEqual(index.spelling_suggestions('回留比 精馏'), [])
        self.assertEqual(before, self.raw.read_bytes())

    def test_summary_and_context_keep_original_ids_and_source_boundary(self):
        index = SearchIndex.load([self.manifest])
        hits = {hit.entry.element_id: hit for hit in index.search('精馏')}
        self.assertIn('精馏', hit_summary(hits['T1'], ['精馏']))
        neighbors = index.context_for(hits['I1'].entry)
        self.assertIn('T1', {item.element_id for item in neighbors})
        self.assertNotIn('T2', {item.element_id for item in neighbors})
        self.assertTrue(all(item.source_key == hits['I1'].entry.source_key and item.page == 1 for item in neighbors))

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.manifest = self.root / 'manifest.json'
        self.manifest.write_text(json.dumps({'source': {'original_path': '教材甲.pdf'}}), encoding='utf-8')
        self.package = self.root / 'ai_package'
        self.package.mkdir()
        (self.package / 'source' / 'pages').mkdir(parents=True)
        Image.new('RGB', (40, 40), 'blue').save(self.package / 'crop.png')
        Image.new('RGB', (40, 40), 'white').save(self.package / 'source/pages/page_0001.png')
        self.records = [
            {'id': 'T1', 'page': 1, 'order': 1, 'type': 'text', 'text': '精馏涉及回流比及理论板。回流比决定精馏操作。'},
            {'id': 'I1', 'page': 1, 'order': 2, 'type': 'image', 'crop_path': 'crop.png'},
            {'id': 'E1', 'page': 1, 'order': 3, 'type': 'equation', 'source_block': {'latex': 'Re = rho u d / mu'}},
            {'id': 'B1', 'page': 1, 'order': 4, 'type': 'table', 'table_rows': [['回流比', '精馏效率'], ['2', '80%']]},
            {'id': 'H1', 'page': 1, 'order': 5, 'type': 'paragraph_title', 'text': '回流比'},
            {'id': 'T2', 'page': 2, 'order': 1, 'type': 'text', 'text': '精馏与回流比的关系及理论板。'},
            {'id': 'I2', 'page': 2, 'order': 2, 'type': 'image', 'caption': '精馏塔结构图'},
            {'id': 'I3', 'page': 3, 'order': 1, 'type': 'image', 'caption': '无关图片'},
        ]
        self.raw = self.package / 'elements.jsonl'
        self.raw.write_text('\n'.join(json.dumps(row, ensure_ascii=False) for row in self.records), encoding='utf-8')
        (self.package / 'index.json').write_text(json.dumps({'files': {'elements': 'elements.jsonl'}}), encoding='utf-8')

    def tearDown(self):
        self.temp.cleanup()

    def test_all_modalities_and_evidence_reasons(self):
        before = self.raw.read_bytes()
        index = SearchIndex.load([self.manifest])
        hits = {hit.entry.element_id: hit for hit in index.search('精馏')}
        self.assertEqual(set(hits), {'T1', 'I1', 'E1', 'B1', 'T2', 'I2'})
        self.assertTrue(hits['I1'].candidate)
        self.assertFalse(hits['I2'].candidate)
        self.assertFalse(hits['B1'].candidate)
        self.assertIn('T1', hits['I1'].evidence)
        self.assertEqual(hits['I1'].entry.crop, self.package / 'crop.png')
        self.assertTrue(hits['I1'].entry.preview.is_file())
        self.assertEqual(self.raw.read_bytes(), before)

    def test_context_toggle_math_normalization_and_all_terms(self):
        index = SearchIndex.load([self.manifest])
        hits = {hit.entry.element_id for hit in index.search('精馏', False)}
        self.assertNotIn('I1', hits)
        self.assertEqual([hit.entry.element_id for hit in index.search('Ｒｅ', False)], ['E1'])
        self.assertIn('B1', {hit.entry.element_id for hit in index.search('精馏 回流比', False)})
        self.assertEqual(index.search('不存在的主题'), [])
        self.assertEqual(index.search(''), [])

    def test_effective_view_and_path_guard(self):
        effective = self.package / 'review/elements_effective.jsonl'
        effective.parent.mkdir()
        effective.write_text(json.dumps({'id': 'T1', 'page': 1, 'type': 'text', 'text': '人工修正词'}), encoding='utf-8')
        config = self.package / 'index.json'
        config.write_text(json.dumps({'files': {'elements': 'elements.jsonl', 'effective_elements': 'review/elements_effective.jsonl'}}), encoding='utf-8')
        self.assertEqual(len(SearchIndex.load([self.manifest]).search('人工修正词')), 1)
        config.write_text(json.dumps({'files': {'elements': '../manifest.json'}}), encoding='utf-8')
        index = SearchIndex.load([self.manifest])
        self.assertEqual(index.entries, [])
        self.assertIn('越界', index.warnings[0])

    def test_suggestions_are_evidence_derived_and_click_expansion_not_automatic(self):
        index = SearchIndex.load([self.manifest])
        hits = index.search('精馏')
        suggestions = index.suggest('精馏', hits)
        self.assertIn('回流比', {item['term'] for item in suggestions})
        for item in suggestions:
            self.assertTrue(any(item['term'] in hit.evidence for hit in hits if not hit.candidate))
        self.assertEqual(index.suggest('未命中', []), [])

    def test_collection_pointer_source_isolation_and_relocation(self):
        collection = self.root / 'collection'
        (collection / 'versions/v1').mkdir(parents=True)
        (collection / 'sources/BOOK001').mkdir(parents=True)
        (collection / 'sources/PPT001').mkdir(parents=True)
        (collection / 'manifest.json').write_text(json.dumps({'kind': 'material_collection'}), encoding='utf-8')
        (collection / 'package.json').write_text(json.dumps({'index': 'versions/v1/index.json', 'elements': 'versions/v1/elements.jsonl'}), encoding='utf-8')
        (collection / 'versions/v1/index.json').write_text(json.dumps({'sources': [
            {'id': 'BOOK001', 'path': 'sources/BOOK001', 'title': '教材'},
            {'id': 'PPT001', 'path': 'sources/PPT001', 'title': '课件'}]}), encoding='utf-8')
        records = [
            {'id': 'BOOK001-T1', 'page': 1, 'order': 1, 'type': 'text', 'text': '精馏', 'source_id': 'BOOK001'},
            {'id': 'PPT001-I1', 'page': 1, 'order': 2, 'type': 'image', 'source_id': 'PPT001'},
        ]
        (collection / 'versions/v1/elements.jsonl').write_text('\n'.join(json.dumps(row) for row in records), encoding='utf-8')
        hits = SearchIndex.load([collection / 'manifest.json']).search('精馏')
        self.assertEqual([hit.entry.element_id for hit in hits], ['BOOK001-T1'])
        moved = self.root / 'moved'
        collection.rename(moved)
        hits = SearchIndex.load([moved / 'manifest.json']).search('精馏')
        self.assertEqual(hits[0].entry.package, moved / 'sources/BOOK001')

    def test_window_stale_events_paging_filters_and_explicit_open(self):
        parent = tk.Tk()
        parent.withdraw()
        window = SearchWindow(parent, [self.manifest])
        try:
            deadline = time.monotonic()+5
            while window.index is None and time.monotonic() < deadline:
                parent.update()
                time.sleep(.01)
            self.assertIsNotNone(window.index)
            for size in ('1180x800', '1000x720'):
                window.geometry(size)
                parent.update()
                for button in (window.search_button, window.reload_button, window.crop_button, window.original_button):
                    self.assertTrue(button.winfo_viewable())
                    self.assertLessEqual(button.winfo_rootx()+button.winfo_width(), window.winfo_rootx()+window.winfo_width())
                    self.assertLessEqual(button.winfo_rooty()+button.winfo_height(), window.winfo_rooty()+window.winfo_height())
            window.query_var.set('精馏')
            window._search()
            while not window.hits and time.monotonic() < deadline:
                parent.update()
                time.sleep(.01)
            self.assertTrue(window.hits)
            full_count = len(window.filtered)
            window.direct_only_var.set(True)
            window._filter()
            self.assertTrue(all(not item.candidate for item in window.filtered))
            self.assertLess(len(window.filtered), full_count)
            self.assertIn('精馏', window.table.item('0', 'text'))
            window.direct_only_var.set(False)
            window._filter()
            hit = next(hit for hit in window.hits if hit.entry.element_id == 'I1')
            window.hits = [hit] * 401
            window._filter()
            self.assertEqual(len(window.table.get_children()), 200)
            window._page(1)
            self.assertEqual(window.offset, 200)
            window._page(1)
            self.assertEqual(len(window.table.get_children()), 1)
            window.table.selection_set('0')
            window._select()
            self.assertIs(window.selected_hit, hit)
            self.assertIsNotNone(window._photo)
            with mock.patch('search_window.os.startfile') as opened:
                window._open('crop')
                opened.assert_called_once_with(hit.entry.crop)
            window._events.put((window._generation-1, 'results', ([], [])))
            # Manual polling replaces, rather than duplicates, the scheduled poll.
            window.after_cancel(window._timer)
            window._timer = None
            window._poll()
            self.assertEqual(len(window.hits), 401)
            window.kind_var.set('公式')
            window._filter()
            self.assertEqual(window.table.get_children(), ())
            self.assertTrue(window.crop_button.instate(['disabled']))
            self.assertIsNone(window.selected_hit)
        finally:
            window.destroy()
            parent.destroy()


if __name__ == '__main__':
    unittest.main()
