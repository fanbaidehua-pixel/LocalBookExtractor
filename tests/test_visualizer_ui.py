# SPDX-License-Identifier: AGPL-3.0-only
import json
import math
import sys
import tempfile
import time
import tkinter as tk
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'app'))
from visualizer import BookMapWindow


class BookMapInteractionTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        root = Path(self.temp.name)
        (root / 'ai_package').mkdir()
        crop = root / 'ai_package' / 'crop.png'
        crop.write_bytes(b'local test file; opening is mocked')
        records = [
            {'id': 'P0001-E0001', 'page': 1, 'order': 1, 'type': 'text', 'text': '第一页正文', 'bbox_normalized': [0, 0, .8, .8], 'crop_path': 'crop.png'},
            {'id': 'P0002-E0001', 'page': 2, 'order': 1, 'type': 'text', 'text': '第二页正文', 'bbox_normalized': [0, 0, .8, .8], 'crop_path': 'crop.png'},
            {'id': 'P0002-E0002', 'page': 2, 'order': 2, 'type': 'image', 'caption': '第二页图片', 'bbox_normalized': [0, 0, .5, .5], 'crop_path': 'crop.png'},
        ]
        (root / 'ai_package' / 'elements.jsonl').write_text('\n'.join(json.dumps(row) for row in records), encoding='utf-8')
        manifest = root / 'manifest.json'
        manifest.write_text(json.dumps({'source': {'original_path': 'test-book.pdf'}}), encoding='utf-8')
        self.parent = tk.Tk()
        self.parent.withdraw()
        self.window = BookMapWindow(self.parent, manifest)
        self.parent.update()
        self.window._draw()

    def tearDown(self):
        self.window.destroy()
        self.parent.destroy()
        self.temp.cleanup()

    def point_for(self, element):
        window = self.window
        item = window._rect_by_element[id(element)][0]
        x1, y1, x2, y2 = window._hit_boxes[item]
        return SimpleNamespace(x=(x1 + x2) / 2, y=(y1 + y2) / 2)

    def test_resize_keeps_selection_details_and_open_target(self):
        window = self.window
        element = window.elements[1]
        window._select(self.point_for(element))
        details = window.detail_var.get()
        for size in ('900x660', '1180x760'):
            window.geometry(size)
            self.parent.update()
            window._draw()
            self.parent.update()
            self.assertIs(window._selected, element)
            self.assertEqual(window.detail_var.get(), details)
            self.assertTrue(window.open_button.instate(['!disabled']))
            self.assertEqual(window._list_elements[window.element_list.selection()[0]], element)
        with mock.patch('visualizer.os.startfile') as opened:
            window._open_selected()
            opened.assert_called_once_with(element.crop_path)

    def test_filter_excludes_selection_clears_details_and_open_button(self):
        window = self.window
        window._select(self.point_for(window.elements[0]))
        window.page_filter.set('2')
        window._apply_filters()
        self.parent.update()
        self.assertIsNone(window._selected)
        self.assertTrue(window.open_button.instate(['disabled']))
        self.assertNotIn('第一页正文', window.detail_var.get())
        self.assertEqual(window.element_list.selection(), ())
        with mock.patch('visualizer.os.startfile') as opened:
            window._open_selected()
            opened.assert_not_called()

    def test_filter_retains_visible_selection_and_unapplied_inputs_do_not_change_view(self):
        window = self.window
        element = window.elements[1]
        window._select(self.point_for(element))
        window.page_filter.set('1')
        window._draw()  # resize must not silently apply edited inputs
        self.assertIs(window._selected, element)
        self.assertEqual(window._applied_filter, (0, '全部类型'))
        window.page_filter.set('2')
        window._apply_filters()
        self.parent.update()
        self.assertIs(window._selected, element)
        self.assertIn(element.element_id, window.detail_var.get())
        window.type_filter.set('image')
        window._apply_filters()
        self.parent.update()
        self.assertIsNone(window._selected)
        self.assertTrue(window.open_button.instate(['disabled']))

    def test_invalid_filters_do_not_destroy_map_or_selection(self):
        window = self.window
        element = window.elements[0]
        window._select(self.point_for(element))
        old_items = tuple(window.canvas.find_all())
        for page in ('abc', '-1', '999'):
            window.page_filter.set(page)
            window._apply_filters()
            self.assertIs(window._selected, element)
            self.assertEqual(tuple(window.canvas.find_all()), old_items)

    def test_canvas_text_is_not_a_hit_target_and_double_click_does_not_open(self):
        window = self.window
        point = self.point_for(window.elements[0])
        window.canvas.create_text(point.x, point.y, text='overflowing label')
        self.assertIs(window._element_at(point), window.elements[0])
        self.assertEqual(window.canvas.bind('<Double-Button-1>'), '')
        with mock.patch('visualizer.os.startfile') as opened:
            window._select(point)
            window._select(point)
            opened.assert_not_called()
        item = window._rect_by_element[id(window.elements[0])][0]
        x1, y1, x2, y2 = window._hit_boxes[item]
        self.assertIsNot(window._element_at(SimpleNamespace(x=math.ceil(x2), y=int((y1+y2)/2))), window.elements[0])

    def test_click_lock_survives_hover_and_delayed_redraw(self):
        window = self.window
        selected = window.elements[0]
        window.canvas.event_generate('<Button-1>', x=int(self.point_for(selected).x), y=int(self.point_for(selected).y))
        self.parent.update()
        self.assertIs(window._selected, selected)
        window._schedule_draw()
        time.sleep(.18)
        self.parent.update()
        details = window.detail_var.get()
        for other in window.elements[1:]:
            point = self.point_for(other)
            window.canvas.event_generate('<Motion>', x=int(point.x), y=int(point.y))
            self.parent.update()
            self.assertIs(window._selected, selected)
            self.assertEqual(window.detail_var.get(), details)
        self.assertIsNone(window._hover_timer)
        window.canvas.event_generate('<Button-1>', x=int(point.x), y=int(point.y))
        self.parent.update()
        self.assertIs(window._selected, window.elements[-1])

    def test_blank_and_tiny_click_do_not_release_existing_lock(self):
        window = self.window
        element = window.elements[0]
        window._select(self.point_for(element))
        window._select(SimpleNamespace(x=0, y=0))
        self.assertIs(window._selected, element)
        other = window.elements[1]
        point = self.point_for(other)
        item = window._rect_by_element[id(other)][0]
        window._hit_boxes[item] = (point.x-2, point.y-2, point.x+2, point.y+2)
        window._select(point)
        self.assertIs(window._selected, element)
        self.assertTrue(window.open_button.instate(['!disabled']))
        window._hover(self.point_for(window.elements[-1]))
        self.assertIs(window._selected, element)
        window._clear_selection()
        self.assertIsNone(window._selected)
        self.assertTrue(window.open_button.instate(['disabled']))

    def test_tiny_targets_use_list_and_hover_is_cancelled_on_filter(self):
        window = self.window
        element = window.elements[0]
        point = self.point_for(element)
        item = window._rect_by_element[id(element)][0]
        window._hit_boxes[item] = (point.x-2, point.y-2, point.x+2, point.y+2)
        window._select(point)
        self.assertIsNone(window._selected)
        self.assertIn('太小', window.detail_var.get())
        window.element_list.selection_set('element-0')
        window._select_list()
        self.assertIs(window._selected, element)
        window._clear_selection()
        window._hover(point)
        self.assertIsNotNone(window._hover_timer)
        window.page_filter.set('2')
        window._apply_filters()
        self.assertIsNone(window._hover_timer)
        time.sleep(.25)
        self.parent.update()
        self.assertNotIn('第一页正文', window.detail_var.get())


if __name__ == '__main__':
    unittest.main()
