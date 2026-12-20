# SPDX-License-Identifier: AGPL-3.0-only
import json
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'app'))
from main import BookExtractorApp


class WorkbenchUITest(unittest.TestCase):
    def test_collection_worker_uses_current_network_choice(self):
        app = self.app
        for offline in (True, False):
            processor = mock.Mock()
            processor.create.return_value = Path('result')
            app.processor = processor
            app._run_collection_worker('create', None, (), offline)
            self.assertEqual(processor.offline_only, offline)
            while not app.events.empty():
                app.events.get_nowait()

    def test_append_to_single_book_creates_collection_without_editing_book(self):
        app = self.app
        with tempfile.TemporaryDirectory() as temp:
            book = Path(temp) / '原教材'
            (book/'ai_package').mkdir(parents=True)
            manifest = book/'manifest.json'
            manifest.write_text('{"status":"completed"}', encoding='utf-8')
            (book/'ai_package/index.json').write_text('{}', encoding='utf-8')
            pdf = Path(temp)/'新下载课件.pdf'
            pdf.write_bytes(b'%PDF-test')
            before = manifest.read_bytes()
            app._library_paths = {'原教材': manifest}
            app.library_var.set('原教材')
            with mock.patch('main.filedialog.askdirectory') as directory, mock.patch('main.filedialog.askopenfilenames', return_value=(str(pdf),)), mock.patch('main.messagebox.askyesno', return_value=True), mock.patch('main.threading.Thread') as thread:
                app._append_collection()
                directory.assert_not_called()
                self.assertEqual(thread.call_args.kwargs['args'], ('create', str(book), (str(pdf),), True))
                thread.return_value.start.assert_called_once()
                self.assertEqual(before, manifest.read_bytes())
            app._finish_controls()

    def test_append_book_conversion_cancel_is_non_mutating(self):
        app = self.app
        with tempfile.TemporaryDirectory() as temp:
            book = Path(temp)/'ai_package'
            book.mkdir()
            (book/'index.json').write_text('{}', encoding='utf-8')
            app._library_paths = {}
            app.library_var.set('手动选择其他任务…')
            with mock.patch('main.filedialog.askdirectory', return_value=str(book)), mock.patch('main.filedialog.askopenfilenames', return_value=('new.pdf',)), mock.patch('main.messagebox.askyesno', return_value=False), mock.patch('main.threading.Thread') as thread:
                app._append_collection()
                thread.assert_not_called()
                self.assertFalse(app._running)
                self.assertEqual((book/'index.json').read_text(encoding='utf-8'), '{}')

    def test_download_folder_is_not_mistaken_for_append_target(self):
        app = self.app
        app._library_paths = {}
        app.library_var.set('手动选择其他任务…')
        with tempfile.TemporaryDirectory() as temp:
            with mock.patch('main.filedialog.askdirectory', return_value=temp), mock.patch('main.messagebox.showerror') as error, mock.patch('main.filedialog.askopenfilenames') as files:
                app._append_collection()
                files.assert_not_called()
                self.assertIn('不是Downloads', error.call_args.args[1])
                self.assertFalse(app._running)

    def test_assisted_folder_selection_and_single_resume_suggestion(self):
        app = self.app
        with tempfile.TemporaryDirectory() as temp:
            book = Path(temp) / '中断教材'
            book.mkdir()
            manifest = book / 'manifest.json'
            manifest.write_text('{"status":"cancelled"}', encoding='utf-8')
            app.output_var.set(temp)
            with mock.patch('main.COLLECTION_ROOT', Path(temp)/'collections'):
                app._refresh_library()
            self.assertEqual(app._selected_manifest(), manifest)
            with mock.patch('main.filedialog.askdirectory', return_value=str(book)), mock.patch('main.filedialog.askopenfilename') as json_picker:
                self.assertEqual(app._choose_task_folder(), manifest)
                json_picker.assert_not_called()
            self.assertTrue(app.offline_var.get())
            self.assertFalse(app.mineru_var.get())

    def test_heartbeat_does_not_hide_long_silence_or_kill_task(self):
        app = self.app
        app._set_running()
        app._last_real_progress = 1
        with mock.patch('main.time.monotonic', return_value=700):
            app.events.put(('progress', 'MinerU进程存活（不代表有新进展）', 0.75))
            app._drain_events()
            self.assertEqual(app._last_real_progress, 1)
            app._update_elapsed()
            self.assertIn('不代表已卡死', app.activity_var.get())
            self.assertTrue(app._running)
            app.events.put(('progress', '版面分析 20%', 0.8))
            app._drain_events()
            self.assertEqual(app._last_real_progress, 700)
        app._finish_controls()

    def test_friendly_worker_failure_restores_controls(self):
        app = self.app
        app._set_running()
        with tempfile.TemporaryDirectory() as temp:
            with mock.patch('main.PROJECT_ROOT', Path(temp)), mock.patch('main.messagebox.showerror') as dialog:
                app._worker_error(PermissionError('locked test file'))
                app._drain_events()
                self.assertFalse(app._running)
                self.assertIn('文件暂时无法写入', app.status_var.get())
                self.assertIn('确认输出目录可写', dialog.call_args.args[1])
                self.assertEqual(len(list((Path(temp) / 'logs/diagnostics').glob('*.txt'))), 1)

    def setUp(self):
        self.app = BookExtractorApp()
        self.app.update()

    def tearDown(self):
        self.app.destroy()

    def test_reader_opens_only_the_static_template(self):
        with mock.patch("main.os.startfile") as launch:
            self.app.reader_button.invoke()
            launch.assert_called_once_with(str(Path(__file__).resolve().parents[1] / "Reader.html"))
        self.app._set_running()
        self.assertTrue(self.app.reader_button.instate(["disabled"]))
        self.app._finish_controls()
        self.assertFalse(self.app.reader_button.instate(["disabled"]))

    def test_actions_fit_default_and_minimum_window(self):
        app = self.app
        for size in ('1180x820', '1000x750'):
            app.geometry(size)
            app.update()
            groups = [(app.import_tab, [app.start_button, app.choose_button, app.settings_button]),
                      (app.browse_tab, [app.search_button, app.reader_button, app.review_button, app.visualize_button, app.open_button]),
                      (app.merge_tab, [app.collection_button])]
            for tab, buttons in groups:
                app.workspace_tabs.select(tab)
                app.update()
                for button in buttons + [app.process_button, app.view_button, app.cancel_button]:
                    self.assertTrue(button.winfo_viewable())
                    self.assertGreaterEqual(button.winfo_rootx(), app.winfo_rootx())
                    self.assertGreaterEqual(button.winfo_rooty(), app.winfo_rooty())
                    self.assertLessEqual(button.winfo_rootx() + button.winfo_width(), app.winfo_rootx() + app.winfo_width())
                    self.assertLessEqual(button.winfo_rooty() + button.winfo_height(), app.winfo_rooty() + app.winfo_height(), f"{size}: {button['text']}")
                self.assertGreaterEqual(app.log.winfo_height(), 70)

    def test_settings_toggle_and_task_lock_restore(self):
        app = self.app
        self.assertFalse(app.settings_frame.winfo_viewable())
        app._toggle_settings()
        app.update()
        self.assertTrue(app.settings_frame.winfo_viewable())
        app.geometry('1000x750')
        app.update()
        self.assertGreaterEqual(app.log.winfo_height(), 70)
        app._set_running()
        for button in [app.choose_button, app.output_button, app.settings_button,
                       app.append_button, app.collection_button, *app.option_buttons]:
            self.assertTrue(button.instate(['disabled']))
        self.assertEqual(str(app.library_box['state']), 'disabled')
        app._finish_controls()
        self.assertEqual(str(app.library_box['state']), 'readonly')
        self.assertTrue(app.settings_button.instate(['!disabled']))
        self.assertFalse(app._running)
        app._toggle_settings()
        app.update()
        self.assertFalse(app.settings_frame.winfo_viewable())

    def test_logs_are_readonly_timestamped_and_coloured(self):
        app = self.app
        app.follow_log_var.set(False)
        app._append_log('警告：需要复核')
        app._append_log('PermissionError: 拒绝访问')
        self.assertEqual(str(app.log['state']), 'disabled')
        self.assertTrue(app.log.tag_ranges('warning'))
        self.assertTrue(app.log.tag_ranges('error'))
        self.assertTrue(app.log.tag_ranges('time'))
        self.assertIn('PermissionError', app.log.get('1.0', 'end'))

    def test_merged_actions_route_by_state_without_reprocessing_ready_books(self):
        app = self.app
        self.assertIs(app.resume_button, app.package_button)
        self.assertIs(app.collection_button, app.append_button)
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            book = root / '教材'
            book.mkdir()
            manifest = book / 'manifest.json'
            app.output_var.set(str(root))
            cases = [({'status': 'cancelled'}, 'resume'),
                     ({'status': 'completed', 'ai_package': {'status': 'failed'}}, 'package'),
                     ({'status': 'completed_with_warnings', 'ai_package': {'status': 'completed'}}, 'view')]
            for data, action in cases:
                manifest.write_text(json.dumps(data), encoding='utf-8')
                if action == 'view':
                    (book / 'ai_package').mkdir()
                    (book / 'ai_package/index.json').write_text('{}', encoding='utf-8')
                app._refresh_library()
                app.library_var.set(next(label for label, path in app._library_paths.items() if path == manifest))
                app._library_selected()
                with mock.patch.object(app, '_resume') as resume, mock.patch.object(app, '_prepare_ai_package') as package:
                    app._continue_or_prepare()
                    self.assertEqual(resume.call_count, action == 'resume')
                    self.assertEqual(package.call_count, action == 'package')
                    if action == 'view':
                        self.assertEqual(app.workspace_tabs.select(), str(app.browse_tab))
            (book / 'ai_package/index.json').unlink()
            self.assertEqual(app._existing_action(cases[-1][0], manifest), 'package')
        with mock.patch.object(app, '_create_collection') as create, mock.patch.object(app, '_append_collection') as append:
            app.merge_mode_var.set('create')
            app._manage_collection()
            create.assert_called_once()
            app.merge_mode_var.set('append')
            app._manage_collection()
            append.assert_called_once()
            app._set_running()
            app._manage_collection()
            self.assertEqual(append.call_count, 1)

    def test_selected_collection_is_append_target_and_cancel_is_non_mutating(self):
        app = self.app
        with tempfile.TemporaryDirectory() as temp:
            folder = Path(temp) / '集合'
            folder.mkdir()
            manifest = folder / 'manifest.json'
            manifest.write_text(json.dumps({'kind': 'material_collection', 'status': 'completed'}), encoding='utf-8')
            (folder / 'package.json').write_text('{}', encoding='utf-8')
            app._library_paths = {'测试集合': manifest}
            app.library_var.set('测试集合')
            before = manifest.read_bytes()
            with mock.patch('main.filedialog.askdirectory') as directory, mock.patch('main.filedialog.askopenfilenames', return_value=()):
                app._append_collection()
                directory.assert_not_called()
            self.assertEqual(manifest.read_bytes(), before)
            self.assertFalse(app._running)

    def test_library_selection_opens_selected_not_previous_result(self):
        app = self.app
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            book = root / '教材甲'
            book.mkdir()
            manifest = book / 'manifest.json'
            manifest.write_text(json.dumps({'status': 'cancelled', 'review_required': True}), encoding='utf-8')
            app.output_var.set(str(root))
            app._refresh_library()
            label = next(label for label, path in app._library_paths.items() if path == manifest)
            app.library_var.set(label)
            app._library_selected()
            app.latest_output = root / '其他结果'
            self.assertIn('已中断', app.library_detail_var.get())
            with mock.patch('main.os.startfile') as opened:
                app._open_output()
                opened.assert_called_once_with(book)

    def test_completion_progress_and_error_recovery(self):
        app = self.app
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            manifest = root / 'manifest.json'
            manifest.write_text('{}', encoding='utf-8')
            result = SimpleNamespace(output_dir=root, manifest_path=manifest, page_count=2, status='completed')
            with mock.patch('main.messagebox.showinfo'), mock.patch('main.messagebox.showerror'):
                for event in [('done', result), ('package_done', result), ('collection_done', root)]:
                    app._set_running()
                    app.events.put(('progress', '识别阶段｜第 2 页', 0.5))
                    app.events.put(event)
                    app._drain_events()
                    self.assertEqual(float(app.progress['value']), 100)
                    self.assertEqual(app.percent_var.get(), '100%')
                    self.assertTrue(app.start_button.instate(['!disabled']))
                for event in [('error', '测试错误'), ('cancelled', '安全停止')]:
                    app._set_running()
                    app.events.put(event)
                    app._drain_events()
                    self.assertFalse(app._running)
                    self.assertTrue(app.cancel_button.instate(['disabled']))


if __name__ == '__main__':
    unittest.main()
