"""Offline regressions for calibrated projection preparation and metric failure modes."""
import copy
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import numpy as np
from PIL import Image

from .cameras import load_cameras, prepare, rectification_map, remap, rigid
from .metrics import CORE_METRICS, evaluate_view, ssim, summarize
from .embedding import EDR, prepare_pair
from .__main__ import gates, write_report
from .provenance import digest, resolve_profile, verify_views


class BenchmarkTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.mask = np.zeros((96, 128), dtype='uint8')
        self.mask[20:76, 30:98] = 255
        self.rgb = np.zeros((96, 128, 3), dtype='uint8')
        yy, xx = np.indices(self.mask.shape)
        self.rgb[:] = np.stack([xx*2, yy*2, (xx+yy)], -1)
        Image.fromarray(self.rgb).save(self.root/'rgb.png')
        Image.fromarray(self.mask).save(self.root/'mask.png')
        self.camera = dict(frame_filenames=['rgb.png'], mask_filenames=['mask.png'], image_sizes=[[128, 96]],
            camera_models=['PINHOLE'], camera_intrinsics=[[100, 120, 54, 38, 0, 0, 0, 0, 0]],
            camera_to_world=[np.eye(4).tolist()], obj_to_world=[np.eye(4).tolist()],
            transform_convention='camera_to_world and obj_to_world map local coordinates to world')
        self.config = {'camera_axes': 'opencv', 'asset_to_box': np.eye(4).tolist(), 'splits': ['test']}

    def tearDown(self):
        self.temp.cleanup()

    def load(self):
        path = self.root/'camera.json'
        path.write_text(json.dumps(self.camera))
        return load_cameras(path, self.config, {})[0]

    def fixture(self, rgba=None):
        view = prepare(self.load(), self.root/'prepared')
        if rgba is None:
            rgba = np.dstack([self.rgb, self.mask])
        Image.fromarray(rgba).save(self.root/'render.png')
        return view, self.root/'render.png'

    def test_identity_rectification_preserves_offcenter_intrinsics_and_pixels(self):
        view = self.load()
        # Test distortion mapping on a fixed K separately from full-FOV rectification.
        view['K'] = view['source_K']
        u, v, valid = rectification_map(view)
        y, x = np.indices(self.mask.shape)
        np.testing.assert_allclose(u, x, atol=1e-12)
        np.testing.assert_allclose(v, y, atol=1e-12)
        np.testing.assert_allclose(remap(self.rgb, u, v), self.rgb, atol=1e-12)
        self.assertTrue(valid[1:-1, 1:-1].all())

    def test_asset_box_and_camera_transforms_are_composed_not_fitted(self):
        self.camera['camera_to_world'][0][0][3] = 5
        self.camera['obj_to_world'][0][0][3] = 2
        self.config['asset_to_box'][0][3] = 1
        view = self.load()
        view['K'] = view['source_K']
        self.assertAlmostEqual(view['camera_to_asset_cv'][0][3], 2)
        self.assertEqual(view['K'][0][2], 54)
        self.assertEqual(view['registration'], 'none')

    def test_kannala_brandt_rays_and_half_pixel_resize(self):
        self.camera['camera_models'] = ['KANNALA_BRANDT']
        self.camera['camera_intrinsics'][0][4:8] = [.1, -.01, .001, 0]
        view = self.load()
        view['K'] = view['source_K']
        u, v, _ = rectification_map(view)
        radius = .5
        theta = np.arctan(radius)
        expected = 54+100*theta*(1+.1*theta**2-.01*theta**4+.001*theta**6)
        self.assertAlmostEqual(u[38, 104], expected)
        self.assertAlmostEqual(v[38, 104], 38)
        self.config['max_side'] = 64
        scaled = self.load()
        self.assertEqual(scaled['size'], [64, 48])
        self.config['max_side'] = 0
        full = self.load()
        self.assertAlmostEqual(scaled['K'][0][2], (full['K'][0][2]+.5)/2-.5)

    def test_undeclared_axes_scaled_transform_bad_image_size_are_rejected(self):
        for edit in ['axes', 'transform', 'size']:
            config, camera = copy.deepcopy(self.config), copy.deepcopy(self.camera)
            if edit == 'axes': self.config.pop('camera_axes')
            if edit == 'transform': self.config['asset_to_box'][0][0] = 2
            if edit == 'size': self.camera['image_sizes'][0] = [512, 512]
            with self.assertRaises(ValueError): self.load()
            self.config, self.camera = config, camera
        with self.assertRaises(ValueError): rigid(np.diag([-1, 1, 1, 1]), 'reflection')

    def test_full_fov_rectification_keeps_peripheral_instance_without_mask_fitting(self):
        self.camera['camera_models'] = ['KANNALA_BRANDT']
        self.mask[:] = 0
        self.mask[24:72, 0:10] = 255
        Image.fromarray(self.mask).save(self.root/'mask.png')
        first = self.load()
        prepared = prepare(first, self.root/'peripheral')
        self.assertGreater((np.asarray(Image.open(Path(prepared['prepared'])/'mask.png')) > 127).sum(), 20)
        # Changing the silhouette cannot change rectified intrinsics.
        self.mask[:] = 255
        Image.fromarray(self.mask).save(self.root/'mask.png')
        self.assertEqual(first['K'], self.load()['K'])

    def test_raw_data_cannot_use_reference_only_virtual_camera(self):
        self.camera = dict(frame_filenames=['rgb.png'], mask_filenames=['mask.png'],
            normalized_cam_positions=[[1, 0, 0]], cam_dists=[2], cam_fovs=[40], object_lwh=[1, 1, 1])
        with self.assertRaisesRegex(ValueError, 'approximate'): self.load()
        self.config['allow_virtual'] = True
        self.assertEqual(self.load()['calibration'], 'virtual_approximate')
        self.camera['reference_only'] = True
        with self.assertRaisesRegex(ValueError, 'reference-only'): self.load()

    def test_identical_and_empty_predictions(self):
        view, path = self.fixture()
        result = evaluate_view(view, path, {})
        self.assertEqual(result['mask_iou'], 1)
        self.assertAlmostEqual(result['crop_ssim'], 1)
        self.assertTrue(result['fg_psnr_identical'])
        self.assertIsNone(result['fg_psnr_db'])  # JSON-safe explicit +infinity.
        Image.fromarray(np.zeros((96, 128, 4), dtype='uint8')).save(path)
        missing = evaluate_view(view, path, {})
        self.assertEqual(missing['foreground_recall'], 0)
        self.assertGreater(missing['foreground_mse'], .01)
        self.assertLess(missing['crop_ssim'], result['crop_ssim'])

    def test_color_error_is_not_diluted_by_background_and_spill_is_separate(self):
        view, path = self.fixture()
        a = np.dstack([self.rgb, self.mask])
        a[20:76, 30:98, 0] = 0
        Image.fromarray(a).save(path)
        first = evaluate_view(view, path, {})
        # A far-away float is outside the appearance crop but must lower IoU and increase spill.
        a[3:10, 3:10] = [255, 0, 0, 255]
        Image.fromarray(a).save(path)
        second = evaluate_view(view, path, {})
        self.assertEqual(first['foreground_mse'], second['foreground_mse'])
        self.assertLess(second['mask_iou'], first['mask_iou'])
        self.assertGreater(second['outside_alpha_per_gt_area'], 0)

    def test_occluder_ignore_excludes_only_declared_region(self):
        view, path = self.fixture()
        valid = np.ones(self.mask.shape, dtype='uint8')*255
        valid[:, 60:80] = 0
        Image.fromarray(valid).save(Path(view['prepared'])/'valid.png')
        a = np.dstack([self.rgb, self.mask])
        a[:, 60:80] = 0
        Image.fromarray(a).save(path)
        result = evaluate_view(view, path, {})
        self.assertEqual(result['mask_iou'], 1)
        self.assertTrue(result['fg_psnr_identical'])

    def test_no_test_views_is_unavailable_and_skipped_lpips_cannot_pass_gate(self):
        view, path = self.fixture()
        result = evaluate_view(view, path, {})
        result['split'] = 'reference'
        summary = summarize([result])
        self.assertEqual(summary['test']['status'], 'not_available')
        self.assertTrue(summary['reference']['metrics']['fg_psnr_db']['mean_is_infinite'])
        self.assertEqual(gates([result], {'crop_lpips_max': .3})['status'], 'failed')
        self.assertEqual(gates([result], {})['status'], 'not_configured')

    def test_ed_r_empty_prediction_is_missing_and_cannot_pass_gate(self):
        view, path = self.fixture(np.zeros((96, 128, 4), dtype='uint8'))
        import torch
        network = EDR.__new__(EDR)
        network.torch = torch
        # Empty foreground must be rejected before any model inference.
        result = evaluate_view(view, path, {}, ed_r=network)
        self.assertIsNone(result['ed_r'])
        self.assertEqual(result['ed_r_status'], 'empty_prediction')
        self.assertEqual(gates([result], {'ed_r_max': .5})['status'], 'failed')
        self.assertEqual(summarize([result])['test']['metrics']['ed_r']['measured_views'], 0)

    def test_ed_r_semantic_crop_normalizes_translation_without_changing_iou(self):
        mask = self.mask > 127
        rgb = self.rgb/255
        valid = np.ones(mask.shape, dtype=bool)
        background = np.array([.5]*3)
        pred = np.where(mask[..., None], rgb, background)
        first, _ = prepare_pair(pred, rgb, mask, mask, valid, background)
        shifted, _ = prepare_pair(np.roll(pred, 8, axis=1), rgb, np.roll(mask, 8, axis=1), mask, valid, background)
        np.testing.assert_array_equal(first[0][0], shifted[0][0])
        np.testing.assert_array_equal(first[0][1], shifted[0][1])
        # This is why independently cropped ED-R must be paired with fixed-camera IoU.
        view, path = self.fixture(np.roll(np.dstack([self.rgb, self.mask]), 8, axis=1))
        self.assertLess(evaluate_view(view, path, {})['mask_iou'], 1)

    def test_ed_r_respects_ignore_and_rejects_thin_eroded_gt(self):
        mask = self.mask > 127
        valid = np.ones(mask.shape, dtype=bool)
        valid[:, 60:80] = False
        pair, status = prepare_pair(self.rgb/255, self.rgb/255, mask, mask, valid, np.array([.5]*3))
        self.assertEqual(status, 'prepared')
        self.assertEqual(pair[0][0].shape, (256, 256, 3))
        thin = np.zeros_like(mask)
        thin[30:33, 30:98] = True
        self.assertEqual(prepare_pair(self.rgb/255, self.rgb/255, mask, thin, valid,
                                     np.array([.5]*3))[1], 'empty_gt_after_erosion')

    def test_ed_r_excludes_cls_and_register_tokens_and_pools_only_foreground(self):
        import torch
        from types import SimpleNamespace
        network = EDR.__new__(EDR)
        network.torch = torch
        class Model:
            config = SimpleNamespace(patch_size=16, num_register_tokens=4)
            def __call__(self, pixel_values):
                self.pixels = pixel_values
                # Prefix has deliberately huge features; foreground has only the top half.
                tokens = torch.full((1, 261, 2), 999.)
                tokens[:, 5:133] = torch.tensor([1., 2.])
                tokens[:, 133:] = torch.tensor([3., 4.])
                return SimpleNamespace(last_hidden_state=tokens)
        network.model = Model()
        mask = np.zeros((256, 256), dtype=bool)
        mask[:128] = True
        vector = network.embedding(np.zeros((256, 256, 3), dtype='uint8'), mask)
        np.testing.assert_allclose(vector.numpy(), [1., 2.])
        self.assertEqual(network.model.pixels.shape, (1, 3, 256, 256))

    def test_ed_r_transformers_architecture_smoke_without_pretrained_scores(self):
        # Small random network verifies the HF interface only; never used in an asset report.
        import torch
        from transformers import AutoModel, DINOv3ViTConfig
        network = EDR.__new__(EDR)
        network.torch = torch
        config = DINOv3ViTConfig(hidden_size=32, intermediate_size=64, num_hidden_layers=1,
                               num_attention_heads=4, num_register_tokens=4, patch_size=16)
        network.model = AutoModel.from_config(config).eval()
        image = np.zeros((256, 256, 3), dtype='uint8')
        vector = network.embedding(image, np.ones((256, 256), dtype=bool))
        self.assertEqual(tuple(vector.shape), (32,))
        self.assertTrue(torch.isfinite(vector).all())
        with self.assertRaisesRegex(ValueError, 'weights missing'):
            EDR(self.root/'no-checkpoint')

    def test_report_exposes_six_metrics_and_partial_measurement_counts(self):
        view, path = self.fixture()
        first = evaluate_view(view, path, {})
        second = dict(first, index=1, ed_r=.2, ed_r_status='measured')
        group = summarize([first, second])
        self.assertEqual(group['test']['metrics']['ed_r']['status'], 'partial')
        self.assertEqual(group['test']['metrics']['ed_r']['missing_views'], 1)
        report = dict(protocol='test', input_profile='native', input_provenance={}, camera_status='fixed',
                      acceptance={}, limitations=[], summary=group, per_view=[first, second])
        write_report(self.root, report)
        page = (self.root/'report.html').read_text()
        for _, label, _ in CORE_METRICS:
            self.assertIn(label, page)
        self.assertIn('N/A', page)

    def test_directory_inventory_deduplicates_collection_and_tracks_incomplete_runs(self):
        from .directory import inventory
        (self.root/'all_instance/3dgs_ply').mkdir(parents=True)
        first=self.root/'object-a/001/final'
        first.mkdir(parents=True)
        (first/'asset.glb').touch()
        second=self.root/'object-a/002'
        second.mkdir()
        (second/'run.json').write_text('{}')
        unfinished=self.root/'object-b/001'
        unfinished.mkdir(parents=True)
        (unfinished/'run.json').write_text('{}')
        rows=inventory(self.root)
        self.assertEqual(len(rows),2)
        self.assertEqual(Path(rows[0]['run']).name,'001')
        self.assertEqual(rows[0]['newer_incomplete_runs'],[str(second)])
        self.assertEqual(rows[1]['status'],'no_final_asset')

    def test_directory_selected_reference_report_preserves_rejected_condition_evidence(self):
        from .directory import selected_reference_report
        view,path=self.fixture()
        first=evaluate_view(view,path,{})
        first['split']='reference'
        second=dict(first,index=1,mask_iou=.2)
        report=dict(protocol='test',input_profile='cropped',input_provenance={},camera_status='approximate',
                    acceptance={},limitations=[],summary=summarize([first,second]),per_view=[first,second])
        write_report(self.root,report)
        selected,rows=selected_reference_report(self.root,report,[0])
        self.assertEqual(selected['summary']['reference']['views'],1)
        self.assertEqual(selected['summary']['reference']['metrics']['mask_iou']['mean'],1)
        self.assertEqual(len(json.loads((self.root/'all_conditions.json').read_text())['per_view']),2)
        self.assertEqual(len(json.loads((self.root/'report.json').read_text())['per_view']),1)

    def test_legacy_diagnostic_rejects_changed_retained_mask_before_rendering(self):
        from .directory import legacy_evaluate
        camera=dict(self.camera, object_lwh=[1,1,1],normalized_cam_positions=[[1,0,0]],
                    cam_dists=[2],cam_fovs=[40])
        (self.root/'camera.json').write_text(json.dumps(camera))
        run=self.root/'legacy/001'
        ref=run/'output/reference'
        ref.mkdir(parents=True)
        Image.fromarray(self.rgb).save(ref/'rgb.png')
        Image.new('L',(128,96),0).save(ref/'mask.png')
        (run/'run.json').write_text(json.dumps(dict(camera,source=str(self.root))))
        with self.assertRaisesRegex(ValueError,'reference is missing or differs'):
            legacy_evaluate(run,self.root/'eval',self.root,self.root,None,'unused','unused')

    def test_batch_preserves_failure_and_continues_to_next_asset(self):
        from .__main__ import main
        output = self.root/'batch'
        with patch('sys.argv', ['benchmark', 'batch', '--configs', 'broken.toml', 'valid.toml',
                                '--output', str(output), '--skip-lpips']), \
                patch('projects.gwm_benchmark.__main__.evaluate', side_effect=[ValueError('bad calibration'),
                      {'status': 'measured', 'acceptance': {'status': 'not_configured'},
                       'summary': {'reference': {'views': 2, 'metrics': {'ed_r': {
                           'mean': .25, 'worst': .3, 'worst_view': 1, 'measured_views': 2, 'missing_views': 0}}}}}]) as run:
            self.assertEqual(main(), 1)
            self.assertEqual(run.call_count, 2)
        records = json.loads((output/'batch.json').read_text())
        self.assertEqual([r['status'] for r in records], ['failed', 'measured'])
        self.assertEqual(records[1]['reference_ed_r_mean'], .25)
        self.assertEqual(records[1]['reference_ed_r_worst_view'], 1)
        self.assertTrue((output/'batch.csv').is_file())

    def source(self):
        return dict(input_views=str(self.root), camera_sha256=digest(self.root/'camera.json'),
                    selected_views=[0], views=[dict(index=0, size=[128, 96],
                        rgb_sha256=digest(self.root/'rgb.png'), mask_sha256=digest(self.root/'mask.png'))])

    def test_native_profile_requires_same_generation_camera_and_images(self):
        view = self.load()
        view['split'] = 'reference'
        source = self.source()
        config = {'profile': 'auto'}
        self.assertEqual(resolve_profile(config, {'source':source}), source)
        self.assertEqual(config['profile'], 'native')
        self.assertTrue(verify_views(config, source, [view])['verified'])
        Image.new('RGB', (128, 96), 'red').save(self.root/'rgb.png')
        with self.assertRaisesRegex(ValueError, 'rgb differs'):
            verify_views(config, source, [view])

    def test_cropped_profile_automatically_uses_the_recorded_virtual_camera(self):
        self.camera = dict(frame_filenames=['rgb.png'], mask_filenames=['mask.png'],
            normalized_cam_positions=[[1, 0, 0]], cam_dists=[2], cam_fovs=[40], object_lwh=[1, 1, 1])
        self.config['allow_virtual'] = True
        self.config['splits'] = ['reference']
        view = self.load()
        source = self.source()
        config = {'profile':'cropped'}
        resolve_profile(config, {'source':source})
        self.assertTrue(config['allow_virtual'])
        self.assertEqual(verify_views(config, source, [view])['profile'], 'cropped')
        config['profile'] = 'native'
        with self.assertRaisesRegex(ValueError, 'conflicts'):
            resolve_profile(config, {'source':source})

    def test_camera_switch_mask_switch_and_training_as_test_are_rejected(self):
        view = self.load()
        source = self.source()
        config = {'profile': 'native'}
        resolve_profile(config, {'source':source})
        with self.assertRaisesRegex(ValueError, 'selected for generation'):
            verify_views(config, source, [view])
        view['split'] = 'reference'
        Image.new('L', (128, 96), 255).save(self.root/'mask.png')
        with self.assertRaisesRegex(ValueError, 'mask differs'):
            verify_views(config, source, [view])
        self.camera['camera_intrinsics'][0][0] = 101
        self.load()
        with self.assertRaisesRegex(ValueError, 'differs from generation camera'):
            resolve_profile(config, {'source':source})


if __name__ == '__main__':
    unittest.main()
