"""Real file migration and retrieval contract; no API or Blender required."""
import copy
import json
import struct
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from .asset_metadata import metadata_path, refresh_metadata, retrieval_metadata, write_metadata_pair
from .data import save, sha256


class MetadataTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.run = Path(self.tmp.name)
        self.final = self.run / 'final'
        self.final.mkdir()
        self.ply = self.final / 'traffic_barrel__i_test__v001.ply'
        self.ply.write_bytes(b'unchanged Gaussian file fixture')
        self.raw = {
            'schema_version': '1.0', 'asset_id': self.ply.stem, 'status': 'human_review_pending',
            'category': 'traffic_barrel', 'display_name': 'Yellow barrel with red/off-white checks',
            'category_confidence': .96, 'source': {'track_id': '201', 'source_label': 'parking_lock'},
            'dimensions': {'unit': 'm', 'input_box_lwh': [9, 8, 7], 'mesh_xyz': [.60717, .68915, .92959]},
            'appearance': {'colors': ['yellow upper and lower bands', 'red and off-white checkerboard center'],
                           'shape_state': 'Upright, nearly cylindrical drum with small upper-rim notches; minor surface wear.',
                           'finish': ['Molded plastic with mild sheen; band appears reflective.'],
                           'brightness': 'Dimly lit, but colors remain readable.'},
            'quality': {'input': {}, 'rounds': [{'code_feedback': 'preserve this full original record'}]},
            'custom_original_field': {'nested': [1, 2, 'must survive']},
            'files': {self.ply.name: {'path': self.ply.name, 'sha256': sha256(self.ply)}},
        }

    def tearDown(self):
        self.tmp.cleanup()

    def test_legacy_migration_preserves_original_fields_and_asset(self):
        original = copy.deepcopy(self.raw)
        save(self.final / 'metadata.json', original)
        original_hash = sha256(self.ply)
        index = refresh_metadata(self.run)
        raw = json.loads((self.final / 'metadata_raw.json').read_text())
        for key in original:
            if key != 'files':
                self.assertEqual(raw[key], original[key], key)
        self.assertEqual(raw['files'][self.ply.name], original['files'][self.ply.name])
        self.assertEqual(sha256(self.ply), original_hash)
        self.assertEqual(index['track_id'], '201')
        self.assertEqual(index['category'], 'traffic_barrel')
        self.assertEqual(index['asset_id'], raw['asset_id'])
        self.assertNotIn('source', index)
        self.assertNotIn('quality', index)
        self.assertLess((self.final / 'metadata.json').stat().st_size, (self.final / 'metadata_raw.json').stat().st_size)
        self.assertEqual(metadata_path(self.run), self.final / 'metadata_raw.json')

    def test_measured_dimensions_not_input_box(self):
        index = retrieval_metadata(self.raw, self.final)
        self.assertEqual(index['dimensions']['length'], .68915)
        self.assertEqual(index['dimensions']['width'], .60717)
        self.assertEqual(index['dimensions']['height'], .92959)
        self.assertEqual(index['dimensions']['axes'], {'length': 'Y', 'width': 'X', 'height': 'Z'})

    def test_normalized_y_up_dimensions_survive_metadata_refresh(self):
        self.raw['dimensions']['export_mesh_xyz'] = [.60717, .92959, .68915]
        index = write_metadata_pair(self.final, self.raw)
        self.assertEqual(index['dimensions']['width'], .60717)
        self.assertEqual(index['dimensions']['height'], .92959)
        self.assertEqual(index['dimensions']['length'], .68915)
        self.assertEqual(index['dimensions']['axes'], {'length': 'Z', 'width': 'X', 'height': 'Y'})
        self.assertEqual(refresh_metadata(self.run)['dimensions'], index['dimensions'])

    def library_fixture(self):
        header = (b'ply\nformat binary_little_endian 1.0\nelement vertex 2\n'
                  b'property float x\nproperty float y\nproperty float z\nend_header\n')
        self.ply.write_bytes(header + struct.pack('<6f', 0, .1, -.2, .6, 1., .5))
        self.raw['files'][self.ply.name]['sha256'] = sha256(self.ply)
        self.raw['retrieval_schema'] = 'asset_library_v1'
        self.raw['coordinates'] = {'up': '+Y'}
        self.raw['dimensions']['export_mesh_xyz'] = [.60717, .92959, .68915]
        return self.raw

    def test_library_schema_measures_ply_and_survives_refresh(self):
        self.library_fixture()
        self.raw['quality']['input'].update(category_zh='交通桶', brightness='暗', brightness_reason='主体在参考图中照明偏弱')
        index = write_metadata_pair(self.final, self.raw)
        self.assertEqual(index['bbox_size'], [.6, .9, .7])  # Actual PLY, not the mesh or Box.
        self.assertEqual(index['ground_anchor'], 'bottom_face')
        self.assertEqual(index['default_yaw'], 0.)
        self.assertEqual(index['quality'], '')
        self.assertEqual(index['asset_id'], '')
        self.assertEqual(index['source'], 'gpt')
        self.assertEqual(index['category'], '交通桶')
        self.assertEqual(index['sub_category'], '')
        self.assertEqual(index['brightness'], '暗')
        self.assertNotIn('brightness', index['appearance'])
        self.assertEqual(set(index), {'asset_id', 'category', 'sub_category', 'brightness', 'bbox_size',
            'ground_anchor', 'default_yaw', 'source', 'quality', 'semantic_label', 'display_name', 'appearance'})
        self.assertEqual(refresh_metadata(self.run), index)
        saved = json.loads((self.final / 'metadata_raw.json').read_text())
        self.assertEqual(saved['asset_id'], self.ply.stem)
        self.assertEqual(saved['custom_original_field'], self.raw['custom_original_field'])

    def test_library_brightness_unknowns_official_id_and_empty_attributes(self):
        self.library_fixture()
        self.raw['library_asset_id'] = '01_2_001'
        self.raw['quality']['input']['retrieval_appearance'] = {'brightness': 'medium'}
        index = write_metadata_pair(self.final, self.raw)
        self.assertEqual(index['brightness'], '未知')
        self.assertEqual(index['asset_id'], '01_2_001')
        self.assertEqual(index['appearance'], {'colors': [], 'shape': '', 'material': '', 'features': []})
        for observed, expected in [('bright', '亮'), ('dim', '暗'), ('medium', '未知'), ('invalid', '未知')]:
            self.raw['quality']['input']['retrieval_appearance']['brightness'] = observed
            self.assertEqual(write_metadata_pair(self.final, self.raw)['brightness'], expected)
        self.raw['quality']['input']['brightness'] = '未知'
        self.assertEqual(write_metadata_pair(self.final, self.raw)['brightness'], '未知')

    def test_legacy_output_schema_upgrades_to_library_fields(self):
        self.library_fixture()
        self.raw['retrieval_schema'] = 'asset_output_v1'
        self.raw['coordinates']['up'] = '+Z'
        with self.assertRaisesRegex(ValueError, 'Y-up'):
            write_metadata_pair(self.final, self.raw)
        self.raw['coordinates']['up'] = '+Y'
        self.assertEqual(write_metadata_pair(self.final, self.raw)['source'], 'gpt')

    def test_new_observed_attributes_are_short_and_omit_uncertainty(self):
        self.raw['quality']['input']['retrieval_appearance'] = {
            'colors': ['red', 'Red', 'unknown'], 'shape': 'cylindrical',
            'material': 'possibly metal', 'brightness': 'dim',
            'features': ['checkerboard band', 'checkerboard band', 'not visible'],
            'irrelevant_camera': 'must not enter index'}
        appearance = retrieval_metadata(self.raw, self.final)['appearance']
        self.assertEqual(appearance, {'colors': ['red'], 'features': ['checkerboard band'], 'shape': 'cylindrical', 'brightness': 'dim'})

    def test_legacy_extraction_is_conservative(self):
        appearance = retrieval_metadata(self.raw, self.final)['appearance']
        self.assertEqual(appearance['colors'], ['yellow', 'red', 'off_white'])
        self.assertEqual(appearance['material'], 'plastic')
        self.assertNotIn('reflective', json.dumps(appearance))
        self.assertEqual(appearance['shape'], 'nearly_cylindrical')

    def test_missing_or_bad_measured_dimensions_never_overwrite_legacy(self):
        save(self.final / 'metadata.json', self.raw)
        old = (self.final / 'metadata.json').read_bytes()
        for xyz in [None, [1, -1, 2], [1, float('nan'), 2]]:
            bad = copy.deepcopy(self.raw)
            bad['dimensions']['mesh_xyz'] = xyz
            with self.assertRaisesRegex(ValueError, 'measured'):
                write_metadata_pair(self.final, bad)
            self.assertEqual((self.final / 'metadata.json').read_bytes(), old)
            self.assertFalse((self.final / 'metadata_raw.json').exists())

    def test_ambiguous_missing_or_escaping_ply_is_rejected(self):
        for path in ['../escape.ply', '/absolute.ply', 'missing.ply', 'dir\\escape.ply']:
            raw = copy.deepcopy(self.raw)
            raw['files'] = {'bad.ply': {'path': path}}
            with self.assertRaises(ValueError):
                retrieval_metadata(raw, self.final)
        self.raw['asset_id'] = 'unrelated'
        other = self.final / 'other.ply'
        other.write_bytes(b'other')
        self.raw['files'][other.name] = {'path': other.name}
        with self.assertRaisesRegex(ValueError, 'unambiguously'):
            retrieval_metadata(self.raw, self.final)

    def test_corrupt_ply_is_not_silently_associated(self):
        self.ply.write_bytes(b'tampered')
        with self.assertRaisesRegex(ValueError, 'hash'):
            write_metadata_pair(self.final, self.raw)

    def test_ply_filename_cannot_claim_a_different_asset_identity(self):
        self.raw['asset_id'] = 'traffic_barrel__i_other__v001'
        with self.assertRaisesRegex(ValueError, 'asset_id'):
            write_metadata_pair(self.final, self.raw)

    def test_modified_retrieval_index_is_detected_by_human_review(self):
        self.raw['quality']['automatic_pass'] = True
        write_metadata_pair(self.final, self.raw)
        index = json.loads((self.final / 'metadata.json').read_text())
        index['track_id'] = 'incorrect'
        save(self.final / 'metadata.json', index)
        from .__main__ import main
        with patch('sys.argv', ['gwm_asset', 'review', '--run', str(self.run), '--decision', 'approved',
                                '--reviewer', 'test', '--note', 'test']):
            with self.assertRaisesRegex(ValueError, 'Artifact changed'):
                main()

    def test_repeated_refresh_is_stable_and_status_syncs(self):
        save(self.final / 'metadata.json', self.raw)
        refresh_metadata(self.run)
        before = (self.final / 'metadata.json').read_bytes()
        refresh_metadata(self.run)
        self.assertEqual((self.final / 'metadata.json').read_bytes(), before)
        raw = json.loads(metadata_path(self.run).read_text())
        raw['status'] = 'rejected'
        write_metadata_pair(self.final, raw)
        self.assertEqual(json.loads((self.final / 'metadata.json').read_text())['status'], 'rejected')
        self.assertEqual(raw['files']['metadata.json']['sha256'], sha256(self.final / 'metadata.json'))

    def test_retrieval_index_alone_cannot_be_used_as_raw(self):
        save(self.final / 'metadata.json', retrieval_metadata(self.raw, self.final))
        with self.assertRaisesRegex(ValueError, 'provenance'):
            metadata_path(self.run)

    def test_cli_migration_uses_existing_asset_without_model(self):
        save(self.final / 'metadata.json', self.raw)
        from .__main__ import main
        with patch('sys.argv', ['gwm_asset', 'metadata', '--run', str(self.run)]):
            self.assertEqual(main(), 0)
        self.assertTrue((self.final / 'metadata_raw.json').exists())


if __name__ == '__main__':
    unittest.main()
