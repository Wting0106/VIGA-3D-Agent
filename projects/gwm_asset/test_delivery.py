"""Cleanup safeguards, compacted-package review and persisted stage timing."""
import json
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch

from .data import save, sha256
from .delivery import compact_run
from .timing import measure, export_timings


class DeliveryTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.run = Path(self.tmp.name)
        self.final = self.run / 'final'
        self.final.mkdir()
        rounds = self.run / 'output/rounds/1'
        rounds.mkdir(parents=True)
        (rounds / 'build_asset.py').write_text('def build_asset(size): pass\n')
        (rounds / 'large-frame.png').write_bytes(b'unneeded temporary frame')
        for name in ['asset.blend', 'asset.ply', 'row.mp4']:
            (self.final / name).write_bytes(('verified fixture: ' + name).encode())
        self.meta = {'asset_id': 'fixture', 'category': 'box', 'category_confidence': .9,
                     'display_name': 'Fixture box', 'appearance': {},
                     'dimensions': {'unit': 'm', 'mesh_xyz': [.4, .6, .8]},
                     'status': 'human_review_pending', 'source': {'views': [], 'track_id': '1'},
                     'quality': {'automatic_pass': True, 'video': {'right_stages': [{'label': 'Round 1', 'image': 'output/a.png'}]},
                                 'human_review': {'status': 'pending'}},
                     'files': {p.name: {'sha256': sha256(p)} for p in self.final.iterdir()}}
        save(self.run / 'metadata.json', self.meta)
        save(self.final / 'metadata.json', self.meta)
        save(self.run / 'run.json', {'config': {}})

    def tearDown(self):
        self.tmp.cleanup()

    def test_only_final_survives_with_code_and_video(self):
        compact_run(self.run)
        self.assertEqual([p.name for p in self.run.iterdir()], ['final'])
        with zipfile.ZipFile(self.final / 'modeling_history.zip') as archive:
            self.assertIn('output/rounds/1/build_asset.py', archive.namelist())
            self.assertFalse(any(p.endswith('.png') for p in archive.namelist()))
        meta = json.loads((self.final / 'metadata_raw.json').read_text())
        self.assertFalse(meta['storage']['resumable'])
        self.assertNotIn('image', meta['quality']['video']['right_stages'][0])
        compact_run(self.run)  # Repeated cleanup must not erase provenance or recreate root files.
        self.assertEqual([p.name for p in self.run.iterdir()], ['final'])

    def test_standard_preview_is_preserved_and_registered_after_cleanup(self):
        preview = self.final / 'previews/fixture.png'
        preview.parent.mkdir()
        preview.write_bytes(b'preview fixture')
        self.meta['quality']['ply_reference'] = {'pass': False, 'metrics': [{'index': 0, 'silhouette_iou': .7}]}
        self.meta['quality']['reference_repairs'] = [{'after_round': 2, 'resume_at_round': 3}]
        save(self.run / 'metadata.json', self.meta)
        review = self.run / 'output/ply_review'
        review.mkdir()
        save(review / 'reference_visual_review.json', {'review': {'feedback': 'Existing evidence'}})
        save(review / 'reference_metrics.json', [{'index': 0, 'silhouette_iou': .7}])
        compact_run(self.run)
        raw = json.loads((self.final / 'metadata_raw.json').read_text())
        self.assertEqual(raw['files']['previews/fixture.png']['sha256'], sha256(preview))
        self.assertEqual(raw['quality']['ply_reference'], self.meta['quality']['ply_reference'])
        self.assertEqual(raw['quality']['reference_repairs'], self.meta['quality']['reference_repairs'])
        with zipfile.ZipFile(self.final / 'modeling_history.zip') as archive:
            self.assertIn('output/ply_review/reference_visual_review.json', archive.namelist())
            self.assertIn('output/ply_review/reference_metrics.json', archive.namelist())
        compact_run(self.run)
        self.assertTrue(preview.is_file())

    def test_corrupt_final_blocks_deletion(self):
        (self.final / 'asset.ply').write_bytes(b'changed')
        with self.assertRaisesRegex(ValueError, 'changed'):
            compact_run(self.run)
        self.assertTrue((self.run / 'output/rounds/1/build_asset.py').is_file())

    def test_failed_runs_remain_resumable(self):
        self.meta['status'] = 'failed'
        save(self.run / 'metadata.json', self.meta)
        with self.assertRaisesRegex(ValueError, 'completed'):
            compact_run(self.run)
        self.assertTrue((self.run / 'output').exists())

    def test_unknown_user_files_block_deletion(self):
        (self.run / 'personal-note.txt').write_text('preserve')
        with self.assertRaisesRegex(ValueError, 'Unexpected'):
            compact_run(self.run)
        self.assertTrue((self.run / 'personal-note.txt').exists())

    def test_review_works_after_root_metadata_removed(self):
        compact_run(self.run)
        from .__main__ import main
        with patch('sys.argv', ['gwm_asset', 'review', '--run', str(self.run), '--decision', 'approved',
                                '--reviewer', 'fixture reviewer', '--note', 'fixture reviewed']):
            self.assertEqual(main(), 0)
        self.assertEqual(json.loads((self.final / 'metadata.json').read_text())['status'], 'approved')
        self.assertEqual(json.loads((self.final / 'metadata_raw.json').read_text())['quality']['human_review']['status'], 'approved')
        self.assertFalse((self.run / 'metadata.json').exists())

    def test_timing_survives_compaction_and_records_failures(self):
        ledger = self.run / 'output/timings.jsonl'
        with measure(ledger, 'api.build_instance', round=1):
            pass
        with self.assertRaises(RuntimeError):
            with measure(ledger, 'blender.convert'):
                raise RuntimeError('fixture')
        compact_run(self.run)
        report = json.loads((self.final / 'timing.json').read_text())
        self.assertEqual([e['status'] for e in report['events']], ['ok', 'failed'])
        self.assertGreaterEqual(report['stage_totals_seconds']['api.build_instance'], 0)
        self.assertEqual(json.loads((self.final / 'metadata_raw.json').read_text())['timing']['details_file'], 'timing.json')

    def test_run_summary_reads_final_only_metadata(self):
        compact_run(self.run)
        from .__main__ import main
        with tempfile.TemporaryDirectory() as dependencies:
            root = Path(dependencies)
            (root / 'blender').touch()
            (root / 'mesh_convert.py').touch()
            (root / 'spirula_render').mkdir()
            argv = ['gwm_asset', 'run', '--input', str(root), '--results-root', str(root / 'results'),
                    '--blender', str(root / 'blender'), '--splat-patch', str(root), '--spirula-path', str(root)]
            with patch('sys.argv', argv), patch('projects.gwm_asset.pipeline.run_instance', return_value=self.run):
                self.assertEqual(main(), 0)


if __name__ == '__main__':
    unittest.main()
