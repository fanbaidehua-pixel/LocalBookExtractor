# SPDX-License-Identifier: AGPL-3.0-only
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'app'))
from main import BookExtractorApp
from moon_ui import load_preferences, save_preferences, DEFAULTS, MotionButton, ReadingArt, Wallpaper
from PIL import Image


class MoonUITest(unittest.TestCase):
    def setUp(self):
        self.app = BookExtractorApp()
        self.app.update()

    def tearDown(self):
        self.app.destroy()

    def settle(self):
        for _ in range(12):
            self.app.update()
            time.sleep(.02)

    def test_hover_is_visual_only_and_does_not_move_or_invoke(self):
        button = self.app.view_button
        calls = mock.Mock()
        button.configure(command=calls)
        bounds = (button.winfo_x(), button.winfo_y(), button.winfo_width(), button.winfo_height())
        selected = self.app.library_var.get()
        button.event_generate('<Enter>')
        self.settle()
        self.assertEqual(button._style.lookup(button._private_style, 'background'), button._active)
        button.event_generate('<Leave>')
        self.settle()
        self.assertEqual(bounds, (button.winfo_x(), button.winfo_y(), button.winfo_width(), button.winfo_height()))
        self.assertEqual(selected, self.app.library_var.get())
        calls.assert_not_called()
        button.invoke()
        calls.assert_called_once()
        button.configure(state='disabled')
        button.event_generate('<Enter>')
        self.app.update()
        button.invoke()
        calls.assert_called_once()
        self.assertIsNone(button._timer)

    def test_reduce_motion_focus_and_disposal(self):
        self.app.reduce_motion_var.set(True)
        button = self.app.view_button
        button.event_generate('<Enter>')
        self.assertIsNone(button._timer)
        button.event_generate('<FocusIn>')
        self.assertEqual(button._style.lookup(button._private_style, 'bordercolor'), '#b8c5ff')
        self.app.reduce_motion_var.set(False)
        disposable = MotionButton(self.app, text='test')
        disposable.event_generate('<Enter>')
        disposable.destroy()
        self.assertIsNone(disposable._timer)

    def test_native_pointer_cancel_and_keyboard_activation(self):
        app = self.app
        button = app.view_button
        calls = mock.Mock()
        button.configure(command=calls)
        button.event_generate('<Enter>', x=5, y=5)
        button.event_generate('<ButtonPress-1>', x=5, y=5)
        app.update()
        button.event_generate('<Leave>', x=-10, y=-10)
        button.event_generate('<ButtonRelease-1>', x=-10, y=-10)
        self.settle()
        calls.assert_not_called()
        app.focus_force()
        button.focus_set()
        app.update()
        button.event_generate('<KeyPress-space>')
        button.event_generate('<KeyRelease-space>')
        self.settle()
        calls.assert_called_once()

    def test_toggle_restore_and_minimum_layout(self):
        app = self.app
        for enabled in (False, True):
            app.moon_theme_var.set(enabled)
            app.background_var.set(enabled)
            app._apply_appearance(persist=False)
            app.update()
            self.assertEqual(app.reading_art.winfo_ismapped(), enabled)
            self.assertEqual(app.cget('bg'), '#10182d' if enabled else '#0c1220')
            self.assertEqual(app.start_button._normal, '#687de8' if enabled else '#3978f6')
        app.geometry('1000x750')
        self.settle()
        self.assertIsNotNone(app.reading_art._photo)
        self.assertLessEqual(app.reading_art._photo.width(), app.reading_art.winfo_width())
        self.assertLessEqual(app.reading_art._photo.height(), app.reading_art.winfo_height())
        for tab in (app.import_tab, app.browse_tab, app.merge_tab):
            app.workspace_tabs.select(tab)
            app.update()
            self.assertGreaterEqual(app.log.winfo_height(), 70)
        with tempfile.TemporaryDirectory() as temp:
            app._appearance_path = Path(temp) / 'preferences.json'
            app._apply_appearance()
            self.assertEqual(load_preferences(app._appearance_path)['moon_theme'], True)
        with mock.patch('main.save_preferences', side_effect=PermissionError('test denied')):
            app._apply_appearance()
        self.assertIn('无法保存偏好', app.log.get('1.0', 'end'))

    def test_missing_art_does_not_block_app(self):
        art = ReadingArt(self.app, Path('missing-moon-asset.png'))
        art.pack()
        self.settle()
        self.assertIsNone(art._source)
        art.destroy()

    def test_full_wallpaper_is_continuous_behind_layout_and_can_be_disabled(self):
        app = self.app
        app.background_var.set(True)
        app._apply_appearance(persist=False)
        self.settle()
        app.wallpaper.render()
        self.assertEqual(app.wallpaper._frame.size, (app.winfo_width(), app.winfo_height()))
        self.assertGreaterEqual(len(app.wallpaper.surfaces), 6)
        for surface in app.wallpaper.surfaces:
            self.assertIsNotNone(surface._photo)
            self.assertEqual(surface._photo.width(), surface.winfo_width())
            self.assertEqual(surface._photo.height(), surface.winfo_height())
            x, y = surface.winfo_rootx()-app.winfo_rootx(), surface.winfo_rooty()-app.winfo_rooty()
            actual = tuple(int(n) for n in app.tk.call(str(surface._photo), 'get', 0, 0))
            self.assertEqual(actual, app.wallpaper._frame.getpixel((x, y)))
        for size in ('1000x750', '1180x820'):
            app.geometry(size)
            self.settle()
            self.assertEqual(app.wallpaper._frame.size, (app.winfo_width(), app.winfo_height()))
            self.assertEqual(app.wallpaper_layer.winfo_width(), app.winfo_width())
            self.assertEqual(app.wallpaper_layer.winfo_height(), app.winfo_height())
        app.background_var.set(False)
        app._apply_appearance(persist=False)
        self.settle()
        self.assertTrue(all(surface._photo is None for surface in app.wallpaper.surfaces))
        app.background_var.set(True)
        app._apply_appearance(persist=False)
        self.settle()
        self.assertIsNotNone(app.wallpaper_layer._photo)

    def test_resize_matrix_reflows_controls_and_keeps_logs(self):
        app = self.app
        for size in ('900x680', '1000x750', '1180x820', '1500x850', '1500x1050', '900x1000', '1180x820'):
            app.geometry(size)
            self.settle()
            for tab, buttons in ((app.import_tab, [app.start_button, app.choose_button, app.settings_button]),
                                 (app.browse_tab, [app.search_button, app.review_button, app.visualize_button, app.open_button]),
                                 (app.merge_tab, [app.collection_button])):
                app.workspace_tabs.select(tab)
                app.update()
                for button in buttons:
                    self.assertLessEqual(button.winfo_rootx()+button.winfo_width(), app.winfo_rootx()+app.winfo_width(), f'{size}: {button["text"]}')
                    self.assertLessEqual(button.winfo_rooty()+button.winfo_height(), app.winfo_rooty()+app.winfo_height(), f'{size}: {button["text"]}')
                self.assertGreaterEqual(app.log.winfo_height(), 70, f'{size}: {tab}')
            self.assertEqual(app.wallpaper._frame.size, (app.winfo_width(), app.winfo_height()))
        self.assertTrue(all(label.winfo_manager() == 'pack' for label in app._responsive_labels))

    def test_aspect_fit_preserves_moon_and_character_landmarks(self):
        scene = Image.new('RGB', (140, 100), '#202040')
        scene.paste('#ff0000', (0, 0, 20, 20))
        scene.paste('#00ff00', (0, 80, 20, 100))
        for size in ((280, 100), (140, 200)):
            frame = Wallpaper.fit_frame(scene, size)
            self.assertEqual(frame.size, size)
            colors = {frame.getpixel((x, y)) for y in range(size[1]) for x in range(size[0])}
            self.assertIn((255, 0, 0), colors)
            self.assertIn((0, 255, 0), colors)

    def test_continuous_resize_does_not_starve_wallpaper_timer(self):
        app = self.app
        app.wallpaper.dispose()
        app.wallpaper.invalidate()
        timer = app.wallpaper._timer
        for _ in range(30):
            app.wallpaper.invalidate()
        self.assertEqual(app.wallpaper._timer, timer)
        self.settle()
        self.assertIsNone(app.wallpaper._timer)

    def test_preference_validation_and_atomic_roundtrip(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp)/'ui.json'
            self.assertEqual(load_preferences(path), DEFAULTS)
            for contents in ('bad-json', '[]', '{"background":"false"}'):
                path.write_text(contents, encoding='utf-8')
                self.assertEqual(load_preferences(path), DEFAULTS)
            values = {**DEFAULTS, 'background': False}
            save_preferences(path, values)
            self.assertEqual(load_preferences(path), values)
            self.assertEqual(list(path.parent.glob('*.tmp')), [])


if __name__ == '__main__':
    unittest.main()
