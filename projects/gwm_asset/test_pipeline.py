"""Offline regression checks: input rejection, identity, constraints and real render metrics.

python -m unittest projects.gwm_asset.test_pipeline -v
"""
import copy
import json
import struct
import tempfile
import unittest
from types import SimpleNamespace
from unittest.mock import patch
from pathlib import Path

import numpy as np
from PIL import Image

from .client import Client, validate_code
from .data import metadata, read_input, save
from .pipeline import chronological_timeline, compare_ply, metrics


class InputTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name) / 'dataset/train/incorrect-label/object-track-1/input_views'
        self.root.mkdir(parents=True)
        Image.new('RGB', (64, 64), (120, 100, 80)).save(self.root / 'rgb.png')
        mask = np.zeros((64, 64), dtype=np.uint8)
        mask[8:56, 8:56] = 255
        Image.fromarray(mask).save(self.root / 'mask.png')
        self.camera = {'frame_filenames': ['rgb.png'], 'mask_filenames': ['mask.png'],
                       'normalized_cam_positions': [[1, 0, 0]], 'cam_dists': [2], 'cam_fovs': [30],
                       'object_lwh': [.8, .4, 1.2]}
        save(self.root / 'camera.json', self.camera)

    def tearDown(self):
        self.temp.cleanup()

    def test_axis_mapping_and_visible_pixels(self):
        source, camera, views = read_input(self.root.parent)
        m = metadata(source, camera, views, self.root, 'v001')
        self.assertEqual(m['dimensions']['target_xyz'], [.4, .8, 1.2])
        self.assertEqual(views[0]['stats']['foreground_pixels'], 48 * 48)
        self.assertEqual(m['quality']['scene_insertion']['status'], 'not_run')
        # Bottom-center asset origin maps to box bottom, never to box center.
        matrix = np.array(m['coordinates']['asset_to_box_matrix'])
        self.assertTrue(np.allclose(matrix @ [0, 0, .6, 1], [0, 0, 0, 1]))

    def test_bad_box_and_camera_arrays(self):
        for update in [{'object_lwh': [1, 0, 2]}, {'object_lwh': [1, float('nan'), 2]},
                       {'cam_dists': []}, {'normalized_cam_positions': [[0, 0, 0]]}, {'cam_fovs': [180]}]:
            c = copy.deepcopy(self.camera)
            c.update(update)
            (self.root / 'camera.json').write_text(json.dumps(c))
            with self.assertRaises(ValueError):
                read_input(self.root)

    def test_raw_camera_is_not_silently_treated_as_virtual(self):
        self.camera['camera_models'] = ['KANNALA_BRANDT']
        save(self.root / 'camera.json', self.camera)
        with self.assertRaisesRegex(ValueError, 'Raw/distorted'):
            read_input(self.root)

    def test_mask_mismatch_and_empty_mask(self):
        Image.new('L', (32, 32), 255).save(self.root / 'mask.png')
        with self.assertRaisesRegex(ValueError, 'size mismatch'):
            read_input(self.root)
        Image.new('L', (64, 64), 0).save(self.root / 'mask.png')
        self.assertEqual(read_input(self.root)[2][0]['hard_reject_reasons'], ['too_small'])

    def test_path_traversal(self):
        self.camera['frame_filenames'] = ['../rgb.png']
        save(self.root / 'camera.json', self.camera)
        with self.assertRaises(ValueError):
            read_input(self.root)

    def test_identity_does_not_depend_on_installation_root(self):
        source, camera, views = read_input(self.root)
        other = Path('/another/machine/dataset/train/incorrect-label/object-track-1/input_views')
        # Supply the same camera path through a second real root.
        root2 = Path(self.temp.name) / 'second/dataset/train/incorrect-label/object-track-1/input_views'
        root2.mkdir(parents=True)
        save(root2 / 'camera.json', camera)
        self.assertEqual(metadata(source, camera, views, source, 'v001')['instance_id'],
                         metadata(root2, camera, views, other, 'v001')['instance_id'])

    def test_render_metrics_detect_missing_geometry_and_color_shift(self):
        a, b = self.root / 'a', self.root / 'b'
        for folder in [a, b]:
            (folder / 'previews').mkdir(parents=True)
        full = Image.new('RGBA', (64, 64), (120, 100, 80, 255))
        empty = Image.new('RGBA', (64, 64), (0, 0, 0, 0))
        for name in ['front', 'side', 'back', 'oblique']:
            full.save(a / 'previews' / (name + '.png'))
            full.save(b / 'previews' / (name + '.png'))
        self.assertTrue(all(v['silhouette_iou'] == 1 and v['rgb_mae'] == 0 for v in compare_ply(a, b)))
        empty.save(b / 'previews/front.png')
        self.assertEqual(compare_ply(a, b)[0]['silhouette_iou'], 0)

    def test_unusable_instance_is_skipped_without_model_credentials(self):
        from .__main__ import parser
        from .pipeline import run_instance
        Image.new('L', (64, 64), 0).save(self.root / 'mask.png')
        args = parser().parse_args(['run', '--input', str(self.root), '--results-root', str(Path(self.temp.name) / 'results'),
                                   '--splat-patch', '/unused', '--spirula-path', '/unused'])
        run = run_instance(args, self.root)
        result = json.loads((run / 'metadata_raw.json').read_text())
        self.assertEqual(result['status'], 'skipped')
        self.assertEqual(result['quality']['input']['reason_codes'], ['too_small'])
        self.assertFalse(list((run / 'output/rounds').iterdir()))

    def test_export_only_never_renders_or_reviews_ply(self):
        self._check_export_only()

    def test_visual_failure_and_low_iou_export_at_round_limit(self):
        self._check_export_only(review_pass=False, rounds=2)

    def _check_export_only(self, review_pass=True, rounds=1):
        from .__main__ import parser
        from .pipeline import run_instance
        args = parser().parse_args(['run', '--input', str(self.root), '--results-root', str(Path(self.temp.name) / 'exports'),
                                   '--splat-patch', '/unused', '--max-rounds', str(rounds)])
        self.assertEqual(args.sh_degree, 3)
        self.assertEqual(args.max_ply_bytes, 60_000_000)
        calls = []
        def ask(prompt, content, name, *unused):
            calls.append(name)
            if name == 'submit_input_review':
                self.assertEqual(unused[0]['brightness']['enum'], ['亮', '暗', '未知'])
                self.assertIn('category_zh', unused[0])
                return {'decision': 'accept', 'selected_views': [0], 'per_view': [{'index': 0, 'decision': 'accept'}],
                        'category': 'box', 'category_zh': '箱体', 'brightness': '暗',
                        'brightness_reason': 'Reference foreground appears dim',
                        'display_name': 'Box', 'category_confidence': .9,
                        'appearance': {'colors': ['brown']}}, {}
            if name == 'build_instance':
                return {'code': 'def build_asset(target_xyz): pass', 'design': 'test', 'inferred_regions': []}, {}
            self.assertEqual(name, 'submit_feedback')
            return {'pass': review_pass, 'silhouette_pass': False, 'appearance_pass': False, 'feedback': 'needs improvement', 'inferred_regions': []}, {}
        def worker(args, run, name, job, script='blender_worker.py'):
            self.assertNotIn(job.get('mode'), ['ply', 'insert'])
            if script == 'video.py':
                self.assertTrue(job['export_only'])
                self.assertNotIn('ply_frames', job)
                (run / 'final/row.mp4').write_bytes(b'encoded mesh history fixture')
                save(run / 'output/video_validation.json', {'right_stages': [], 'ply_rendered': False})
                return
            folder = Path(job['output']);folder.mkdir(parents=True, exist_ok=True)
            if script == 'convert.py':
                (folder / 'asset.ply').write_bytes(
                    b'ply\nformat binary_little_endian 1.0\nelement vertex 2\n'
                    b'property float x\nproperty float y\nproperty float z\nend_header\n'
                    + struct.pack('<6f', 0, 0, 0, .4, .8, 1.2))
                save(folder / 'conversion.json', {'bytes': 23, 'splats': 1})
                return
            if job['mode'] == 'turntable':
                return
            (folder / 'previews').mkdir();(folder / 'aligned').mkdir()
            rgba = np.zeros((64, 64, 4), dtype=np.uint8);rgba[8:16,8:16] = [120,100,80,255]
            for n in ['front','side','back','oblique']:Image.fromarray(rgba).save(folder / 'previews' / (n+'.png'))
            Image.fromarray(rgba).save(folder / 'aligned/view_00.png')
            (folder / 'asset.blend').write_bytes(b'Blend fixture')
            save(folder / 'measurements.json', {'dimension_pass': True, 'anchor_pass': True,
                 'mesh_xyz': [.4,.8,1.2], 'relative_error_xyz': [0,0,0]})
        with patch('projects.gwm_asset.pipeline.Client', return_value=SimpleNamespace(ask=ask)), \
             patch('projects.gwm_asset.pipeline.worker', side_effect=worker):
            run = run_instance(args, self.root)
        final = run / 'final';m = json.loads((final / 'metadata_raw.json').read_text())
        self.assertEqual([p.name for p in run.iterdir()], ['final'])
        self.assertEqual(m['status'], 'exported_unreviewed')
        self.assertFalse(m['quality']['automatic_pass'])
        self.assertEqual(m['quality']['ply']['status'], 'not_run')
        index = json.loads((final / 'metadata.json').read_text())
        self.assertEqual(index['source'], 'gpt')
        self.assertEqual(index['asset_id'], '')
        self.assertEqual(index['sub_category'], '')
        self.assertEqual(index['brightness'], '暗')
        self.assertFalse((final / 'ply_turntable.mp4').exists())
        self.assertFalse((final / 'mesh_ply_comparison.jpg').exists())
        self.assertTrue((final / 'row.mp4').is_file())
        self.assertEqual(calls, ['submit_input_review'] + ['build_instance', 'submit_feedback'] * rounds)
        self.assertEqual(m['quality']['mesh']['round'], rounds)
        self.assertLess(m['quality']['mesh']['reference_metrics'][0]['silhouette_iou'], .60)
        self.assertFalse(m['quality']['mesh']['visual_review']['silhouette_pass'])

    def test_conversion_failure_keeps_true_order_before_later_model_repair(self):
        stages = [{'label': 'model 1', 'image': None, 'timestamp': 1},
                  {'label': 'model 2 after conversion repair', 'image': None, 'timestamp': 3},
                  {'label': 'failed conversion without render', 'image': None, 'timestamp': 2}]
        ordered = chronological_timeline(self.root, stages)
        self.assertEqual([s['timestamp'] for s in ordered], [1, 2, 3])

    def test_invalid_instance_still_records_failure_metadata(self):
        from .__main__ import parser
        from .pipeline import run_instance
        self.camera['object_lwh'] = [0, 1, 1]
        save(self.root / 'camera.json', self.camera)
        results = Path(self.temp.name) / 'results'
        args = parser().parse_args(['run', '--input', str(self.root), '--results-root', str(results),
                                   '--splat-patch', '/unused', '--spirula-path', '/unused'])
        with self.assertRaises(ValueError):
            run_instance(args, self.root)
        records = list(results.glob('viga/*/*/metadata_raw.json'))
        self.assertEqual(len(records), 1)
        result = json.loads(records[0].read_text())
        self.assertEqual(result['status'], 'failed')
        self.assertTrue(result['errors'])


class CodeTests(unittest.TestCase):
    def test_geometry_only_contract(self):
        validate_code('import bpy\ndef build_asset(target_xyz):\n    bpy.ops.mesh.primitive_cube_add()\n')
        for code in ['import os\ndef build_asset(x): pass',
                     'def build_asset(x): open("secret")',
                     'import bpy\ndef build_asset(x): bpy.ops.wm.save_as_mainfile(filepath="a")',
                     'print("no function")']:
            with self.assertRaises(ValueError):
                validate_code(code)

    def test_api_failure_does_not_expose_server_body_or_key(self):
        response = SimpleNamespace(status=403)
        with patch.dict('os.environ', {'OPENAI_API_KEY': 'private-test-value'}), \
             patch('http.client.HTTPSConnection') as connection:
            connection.return_value.getresponse.return_value = response
            client = Client(SimpleNamespace(model='test', api_base_url='https://example.invalid/v1', credential_file=None))
            with self.assertRaisesRegex(RuntimeError, 'HTTP 403') as error:
                client.ask('test', [], 'test_result', {'pass': {'type': 'boolean'}}, ['pass'])
            self.assertNotIn('private-test-value', str(error.exception))
            connection.return_value.close.assert_called_once()

    def test_malformed_tool_response_is_not_treated_as_acceptance(self):
        import io
        payload = {'output': [{'type': 'function_call', 'name': 'review', 'arguments': '{"unexpected":true}'}]}
        response = io.BytesIO(json.dumps(payload).encode())
        response.status = 200
        with patch.dict('os.environ', {'OPENAI_API_KEY': 'private-test-value'}), \
             patch('http.client.HTTPSConnection') as connection:
            connection.return_value.getresponse.return_value = response
            client = Client(SimpleNamespace(model='test', api_base_url='https://example.invalid/v1', credential_file=None))
            with self.assertRaisesRegex(ValueError, 'Incomplete'):
                client.ask('test', [], 'review', {'pass': {'type': 'boolean'}}, ['pass'])


if __name__ == '__main__':
    unittest.main()
