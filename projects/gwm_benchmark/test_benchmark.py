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
from .metrics import evaluate_view, ssim, summarize
from .__main__ import gates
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

    def test_batch_preserves_failure_and_continues_to_next_asset(self):
        from .__main__ import main
        output = self.root/'batch'
        with patch('sys.argv', ['benchmark', 'batch', '--configs', 'broken.toml', 'valid.toml',
                                '--output', str(output), '--skip-lpips']), \
                patch('projects.gwm_benchmark.__main__.evaluate', side_effect=[ValueError('bad calibration'),
                      {'status': 'measured', 'acceptance': {'status': 'not_configured'}}]) as run:
            self.assertEqual(main(), 1)
            self.assertEqual(run.call_count, 2)
        records = json.loads((output/'batch.json').read_text())
        self.assertEqual([r['status'] for r in records], ['failed', 'measured'])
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
