# SPDX-License-Identifier: AGPL-3.0-only
import sys
import tempfile
import time
import tkinter as tk
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'app'))
from material_search import Entry, SearchIndex
from advanced_search import Conditions, Expression, search, save_preset, load_presets
from search_window import SearchWindow
from search_dialog import AdvancedDialog


class AdvancedTest(unittest.TestCase):
    def setUp(self):
        def item(key, text='', kind='text', page=1, order=1, source='a', structure=''):
            return Entry(key, key, '同名教材', source, page, order, kind, text, structure, None, None, Path('.'))
        self.index = SearchIndex([
            item('A', '精馏', order=1), item('B', '回流比', order=2), item('I', kind='image', order=3),
            item('X', '萃取', page=2), item('Y', '精馏 回流比', page=2, order=2),
            item('Z', '精馏 回流比 理论板', page=3), item('T', kind='table', page=3, order=2, structure='回流比 精馏效率'),
            item('P', '回流比', source='ppt'), item('Q', '精馏塔', page=4),
            item('E', 'steam pressure', page=5), item('F', 'steam', page=6), item('G', 'pressure', page=6, order=2),
        ])

    def ids(self, conditions):
        return {hit.entry.key for hit in search(self.index, conditions)}

    def test_boolean_groups_validation_and_literal_operators(self):
        expression = Expression('(精馏 OR 蒸馏) AND 回流比 NOT 萃取')
        self.assertTrue(expression.matches(['精馏', '回流比']))
        self.assertFalse(expression.matches(['精馏回流比萃取']))
        self.assertTrue(Expression('"AND"').matches(['and']))
        for value in ['精馏 OR', '(精馏', '精馏)', '()', '"回流比', '""']:
            with self.assertRaises(ValueError, msg=value):
                Expression(value)

    def test_required_optional_exclusion(self):
        ids = self.ids(Conditions(required='回流比', any_of='精馏 蒸馏', excluded='理论板', include_context=False))
        self.assertEqual(ids, {'Y', 'T'})
        self.assertEqual(self.ids(Conditions(expression='(精馏 OR 蒸馏) AND 回流比 NOT 理论板', include_context=False)), ids)

    def test_page_scope_not_book_scope_and_exclusion(self):
        ids = self.ids(Conditions(required='精馏 回流比', scope='page', excluded='萃取'))
        self.assertTrue({'A', 'B', 'I', 'Z', 'T'} <= ids)
        self.assertNotIn('Y', ids)
        self.assertNotIn('P', ids)
        hit = next(hit for hit in search(self.index, Conditions(required='精馏 回流比', scope='page')) if hit.entry.key == 'I')
        self.assertTrue(hit.candidate)
        self.assertIn('依据：A', hit.evidence)
        self.assertIn('依据：B', hit.evidence)

    def test_near_radius_and_context_off(self):
        conditions = Conditions(required='精馏 回流比', scope='near', radius=1)
        self.assertIn('A', self.ids(conditions))
        self.assertNotIn('I', self.ids(conditions))
        conditions.radius = 2
        self.assertIn('I', self.ids(conditions))
        conditions.include_context = False
        self.assertNotIn('I', self.ids(conditions))

    def test_sources_kinds_pages_and_fields(self):
        self.assertEqual(self.ids(Conditions(required='精馏', sources=['a'], kinds=['table'], page_start=3, page_end=3, include_context=False)), {'T'})
        self.assertEqual(self.ids(Conditions(required='精馏', field='structure', include_context=False)), {'T'})
        self.assertEqual(self.ids(Conditions(required='回流比', sources=['ppt'], include_context=False)), {'P'})
        self.assertEqual(self.ids(Conditions(required='回流比', sources=['missing'])), set())

    def test_phrases_do_not_cross_element_boundaries(self):
        self.assertEqual(self.ids(Conditions(phrase='steam pressure', scope='page', include_context=False)), {'E'})
        self.assertIn('Q', self.ids(Conditions(required='精馏', include_context=False)))

    def test_invalid_conditions(self):
        for conditions in [Conditions(excluded='萃取'), Conditions(required='精馏', page_start=5, page_end=1),
                           Conditions(required='精馏', radius=0), Conditions(required='精馏', field='bad'), Conditions(required='" "')]:
            with self.assertRaises(ValueError):
                search(self.index, conditions)

    def test_saved_criteria_preserve_previous_and_recompute(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'schemes.json'
            save_preset(path, '精馏', Conditions(required='精馏'))
            before = path.read_bytes()
            with self.assertRaises(ValueError):
                save_preset(path, '精馏', Conditions(required='回流比'))
            self.assertEqual(before, path.read_bytes())
            loaded = Conditions(**load_presets(path)['精馏'])
            self.assertEqual(self.ids(loaded), self.ids(Conditions(required='精馏')))
            self.assertEqual(list(Path(directory).glob('*.tmp')), [])

    def test_real_tk_editor_apply_highlight_and_cancel(self):
        root = tk.Tk()
        root.withdraw()
        window = SearchWindow(root, [])
        dialog = None
        try:
            for _ in range(20):
                root.update()
                time.sleep(.01)
            window.index = self.index
            dialog = AdvancedDialog(window)
            root.update()
            for geometry in ('820x690', '780x650'):
                dialog.geometry(geometry)
                root.update()
                def buttons(widget):
                    for child in widget.winfo_children():
                        if child.winfo_class() == 'TButton':
                            yield child
                        yield from buttons(child)
                for button in buttons(dialog):
                    self.assertTrue(button.winfo_viewable())
                    self.assertLessEqual(button.winfo_rootx()+button.winfo_width(), dialog.winfo_rootx()+dialog.winfo_width())
                    self.assertLessEqual(button.winfo_rooty()+button.winfo_height(), dialog.winfo_rooty()+dialog.winfo_height())
            dialog.vars['required'].set('精馏 回流比')
            dialog.scope_var.set('同一页')
            dialog.kind_list.selection_set(1)
            with tempfile.TemporaryDirectory() as directory:
                dialog.preset_path = Path(directory) / 'saved.json'
                with mock.patch('search_dialog.simpledialog.askstring', return_value='复习'):
                    dialog.save()
                self.assertIn('复习', load_presets(dialog.preset_path))
                dialog.preset_var.set('复习')
                dialog.load()
            dialog.apply()
            dialog = None
            deadline = time.monotonic() + 3
            while not window.hits and time.monotonic() < deadline:
                root.update()
                time.sleep(.01)
            self.assertEqual([hit.entry.key for hit in window.hits], ['I'])
            window.table.selection_set('0')
            window._select()
            self.assertTrue(window.detail.tag_ranges('match'))
            self.assertTrue(window.query_entry.instate(['disabled']))
            previous = window.advanced_conditions
            dialog = AdvancedDialog(window)
            dialog.vars['required'].set('无关')
            dialog.destroy()
            dialog = None
            self.assertIs(window.advanced_conditions, previous)
            window._basic()
            self.assertIsNone(window.advanced_conditions)
            self.assertFalse(window.query_entry.instate(['disabled']))
        finally:
            if dialog:
                dialog.destroy()
            window.destroy()
            root.destroy()
