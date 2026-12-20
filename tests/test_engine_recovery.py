# SPDX-License-Identifier: AGPL-3.0-only
import json
import os
import shutil
from pathlib import Path
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'app'))
import pymupdf as fitz
from portable_runtime import recognition_environment, mineru_required_models, mineru_missing_models
from engine_support import paddle_progress, failure_reason
from paddle_package import build_paddle_package, paddle_results_ready
from pipeline import BookProcessor, ProcessOptions, CancelledError, _sha256
from ai_package import validate_package
from material_collection import CollectionProcessor, validate_collection


def result_record(page, total=2):
    return {'page_index':page, 'page_count':total, 'width':600, 'height':800,
            'parsing_res_list':[
                {'block_label':'text', 'block_content':'Water and flow', 'block_bbox':[20,20,500,100]},
                {'block_label':'image', 'block_content':'Diagram', 'block_bbox':[20,110,200,230]},
                {'block_label':'table', 'block_content':'<table><tr><td>Flow</td></tr></table>', 'block_bbox':[20,240,500,400]},
                {'block_label':'formula', 'block_content':'Re=1', 'block_bbox':[20,410,400,460]}]}


class RecoveryTest(unittest.TestCase):
    def test_formula_and_table_files_are_part_of_model_inventory(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            required = mineru_required_models(root)
            formula = 'MinerU-4_models_onnx/MFR/pp_formulanet_plus_m/PP-FormulaNet_plus-M.onnx'
            self.assertIn(formula, required)
            self.assertTrue(any('Table/' in name for name in required))
            for relative in required:
                file = root/'models/mineru/models'/relative
                file.parent.mkdir(parents=True, exist_ok=True)
                file.write_bytes(b'model fixture')
            self.assertEqual(mineru_missing_models(root), [])
            self.assertEqual(recognition_environment('mineruenv',False,root)['MINERU_MODEL_SOURCE'],'local')
            (root/'models/mineru/models'/formula).unlink()
            self.assertEqual(mineru_missing_models(root), [formula])
            self.assertEqual(recognition_environment('mineruenv',False,root)['MINERU_MODEL_SOURCE'],'auto')
            self.assertEqual(recognition_environment('mineruenv',True,root)['MINERU_MODEL_SOURCE'],'local')

    def test_online_choice_clears_inherited_offline_switches(self):
        with mock.patch.dict(os.environ, {'HF_HUB_OFFLINE':'1', 'TRANSFORMERS_OFFLINE':'1'}):
            env = recognition_environment('mineruenv', False)
            self.assertNotIn('HF_HUB_OFFLINE', env)
            self.assertNotIn('TRANSFORMERS_OFFLINE', env)
            self.assertEqual(env['MINERU_MODEL_SOURCE'], 'auto' if mineru_missing_models() else 'local')
            self.assertEqual(recognition_environment('mineruenv', True)['HF_HUB_OFFLINE'], '1')
        with tempfile.TemporaryDirectory() as temp:
            self.assertEqual(recognition_environment('mineruenv', False, Path(temp))['MINERU_MODEL_SOURCE'], 'auto')
            self.assertEqual(recognition_environment('mineruenv', True, Path(temp))['MINERU_MODEL_SOURCE'], 'local')

    def test_page_progress_and_failure_categories(self):
        self.assertEqual(paddle_progress("{'page_index': 7, 'page_count': 47}", 47), (8,47))
        self.assertIsNone(paddle_progress('model loading, no page yet', 47))
        self.assertIn('离线', failure_reason('offline mode is enabled HF_HUB_OFFLINE'))
        self.assertIn('站点访问失败', failure_reason('Cannot reach huggingface'))
        self.assertIn('本地模型不完整', failure_reason('model files missing'))

    def test_cancelled_fallback_resumes_primary_first_and_builds_real_package(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            source = root/'sample.pdf'
            with fitz.open() as doc:
                for _ in range(2):
                    doc.new_page(width=600,height=800).insert_text((40,80),'Water and flow')
                doc.save(source)
            calls = []
            def primary(processor, pdf, directory, options, manifest):
                calls.append(('mineru', options.offline_only))
                manifest['engines']['mineru'] = 'failed_exit_1'
            def stop_fallback(processor, pdf, directory, options, manifest):
                directory.mkdir(exist_ok=True)
                (directory/'original_0_res.json').write_text(json.dumps(result_record(0)), encoding='utf-8')
                raise CancelledError('test safe stop')
            with mock.patch.object(BookProcessor,'_run_mineru',primary), mock.patch.object(BookProcessor,'_run_paddle',stop_fallback):
                with self.assertRaises(CancelledError):
                    BookProcessor().process(source, root/'jobs', ProcessOptions(offline_only=True))
            manifest_path = next((root/'jobs').glob('*/manifest.json'))
            page_files = list((manifest_path.parent/'pages').glob('*.png'))
            hashes = {_sha256(path) for path in page_files}
            def finish_fallback(processor, pdf, directory, options, manifest):
                calls.append(('paddle', options.offline_only))
                (directory/'original_1_res.json').write_text(json.dumps(result_record(1)), encoding='utf-8')
                manifest['engines']['paddleocr'] = 'completed'
            processor = BookProcessor()
            processor.resume_offline_only = False
            with mock.patch.object(BookProcessor,'_run_mineru',primary), mock.patch.object(BookProcessor,'_run_paddle',finish_fallback):
                processor.resume(manifest_path)
            self.assertEqual(calls[-2:], [('mineru',False), ('paddle',False)])
            data = json.loads(manifest_path.read_text(encoding='utf-8'))
            self.assertEqual(data['resume_from'], 'mineru')
            self.assertFalse(data['settings']['offline_only'])
            package = manifest_path.parent/'ai_package'
            self.assertTrue(validate_package(package)['passed'])
            index = json.loads((package/'index.json').read_text(encoding='utf-8'))
            self.assertEqual(index['recognition_engine'],'paddleocr')
            self.assertEqual(index['element_count'],8)
            self.assertTrue(index['review']['required'])
            self.assertEqual(len(list((package/'metadata/paddleocr_raw').glob('*_res.json'))),2)
            self.assertEqual(hashes, {_sha256(path) for path in page_files})
            self.assertTrue(paddle_results_ready(manifest_path.parent/'paddleocr',2))
            group = root/'group'
            (group/'work/PDF001').mkdir(parents=True)
            checkpoint = group/'work/PDF001/job'
            shutil.copytree(manifest_path.parent, checkpoint)
            (group/'sources').mkdir()
            shutil.copytree(package, group/'sources/PDF001')
            state = {'schema_version':1,'kind':'material_collection','status':'cancelled','revision':0,'sources':[],
                     'operations':[{'id':'PDF001','mode':'file','input':str(source),'sha256':_sha256(source),
                                    'kind':'PDF','title':'sample','status':'pending','job_manifest':'work/PDF001/job/manifest.json'}]}
            (group/'manifest.json').write_text(json.dumps(state), encoding='utf-8')
            with mock.patch.object(BookProcessor,'_run_mineru',primary), mock.patch.object(BookProcessor,'_run_paddle') as unused:
                collection = CollectionProcessor()
                collection.offline_only = False  # Explicitly opt into downloading during this mock retry.
                collection.resume(group/'manifest.json')
                unused.assert_not_called()
            self.assertEqual(calls[-1], ('mineru',False))
            self.assertEqual(len(list((group/'sources').glob('.PDF001.previous_*'))),1)
            self.assertTrue(validate_collection(group)['passed'])
            (manifest_path.parent/'paddleocr/original_1_res.json').unlink()
            self.assertFalse(paddle_results_ready(manifest_path.parent/'paddleocr',2))
            with self.assertRaises(ValueError):
                build_paddle_package(source, manifest_path.parent/'paddleocr',root/'incomplete',_sha256(source),lambda *args: None, lambda: None)
