"""Normalize a completed unlit test, render its preview, and compact the delivery.

This is a delivery step, not a PLY appearance comparison or acceptance loop.
"""
import argparse
from datetime import datetime, timezone
import json
from pathlib import Path
import shutil
import subprocess

import numpy as np
from PIL import Image

from .asset_metadata import LIBRARY_SCHEMA, write_metadata_pair
from .data import save, sha256
from .delivery import compact_run

HERE = Path(__file__).resolve().parent


def finalize(run, blender, spirula_path):
    run = Path(run).resolve()
    final = run / 'final'
    meta = json.loads((final / 'metadata_raw.json').read_text())
    if meta['appearance']['mode'] != 'reference_unlit':
        raise ValueError('Only the unlit test delivery is supported')
    if meta['status'] != 'exported_unreviewed':
        raise ValueError('Only completed exports can be finalized')
    aid = meta['asset_id']
    ply = final / (aid + '.ply')
    normalization = run / 'output/unlit_delivery'
    normalization.mkdir(parents=True, exist_ok=True)
    snapshot = run / 'output/source_history' / datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%fZ')
    snapshot.mkdir(parents=True)
    for name in ['unlit_delivery.py', 'standard_preview.py', 'asset_metadata.py']:
        shutil.copy2(HERE / name, snapshot / name)
    if not meta['export'].get('coordinate_normalization'):
        backup = normalization / 'internal_z_up.ply'
        if not backup.exists():
            shutil.copy2(ply, backup)
        if sha256(backup) != meta['files'][ply.name]['sha256']:
            raise ValueError('Internal PLY backup differs from original export')
        with backup.open('rb') as f:
            head = b''
            while not head.endswith(b'end_header\n'):
                line = f.readline()
                if not line or len(head) > 65536:
                    raise ValueError('Malformed PLY header')
                head += line
        names = [line.split()[-1] for line in head.decode().splitlines() if line.startswith('property ')]
        values = np.fromfile(backup, dtype='<f4', offset=len(head)).reshape(-1, len(names))
        original = values.copy()
        rotation = np.array([[1., 0, 0], [0, 0, 1], [0, -1, 0]])
        # Ground derives from measured geometry, not from Gaussian tails or outliers.
        low, high = np.array(meta['quality']['mesh']['measurements']['bounds'])
        old_anchor = np.array([(low[0] + high[0]) / 2, (low[1] + high[1]) / 2, low[2]])
        translation = -rotation @ old_anchor
        xyz = [names.index(k) for k in ['x', 'y', 'z']]
        values[:, xyz] = values[:, xyz] @ rotation.T + translation
        normals = [names.index(k) for k in ['nx', 'ny', 'nz']]
        values[:, normals] = values[:, normals] @ rotation.T
        indices = [names.index('rot_' + str(i)) for i in range(4)]
        q = values[:, indices].astype(float)
        q /= np.linalg.norm(q, axis=1, keepdims=True)
        w, x, y, z = q.T
        # q_export = q_rotation * q_internal, rotation = -90 degrees about X.
        root = np.sqrt(.5)
        values[:, indices] = np.stack([root * (w + x), root * (x - w),
                                      root * (y + z), root * (z - y)], axis=1)
        rest = [i for i, name in enumerate(names) if name.startswith('f_rest_')]
        if len(rest) != 45 or np.any(values[:, rest] != 0):
            raise ValueError('Expected SH3 fixed unlit coefficients; nonzero SH needs basis rotation')
        keep = [i for i, name in enumerate(names) if name.startswith(('f_dc_', 'scale_')) or name == 'opacity']
        assert np.array_equal(values[:, keep], original[:, keep])
        assert np.isfinite(values).all()
        assert np.max(np.abs(np.linalg.norm(values[:, indices], axis=1) - 1)) < 1e-5
        temp = ply.with_suffix('.tmp')
        with temp.open('wb') as f:
            f.write(head)
            f.write(values.astype('<f4').tobytes())
        temp.replace(ply)
        matrix = np.eye(4)
        matrix[:3, :3] = rotation
        matrix[:3, 3] = translation
        meta['coordinates']['modeling_coordinate_system'] = dict(meta['coordinates'])
        old_matrix = np.array(meta['coordinates']['asset_to_box_matrix'])
        meta['coordinates'].update({'up': '+Y', 'front': '+Z', 'handedness': 'right',
            'ground': 'Y=0', 'anchor': 'bottom_center', 'default_yaw': 0.,
            'yaw_unit': 'radian', 'yaw_axis': '+Y', 'internal_to_export': matrix.tolist(),
            'asset_to_box_matrix': (old_matrix @ np.linalg.inv(matrix)).tolist(),
            'ground_method': 'measured mesh bottom; Gaussian tails not clipped',
            'front_basis': 'modeling -Y semantic front; estimated phone cameras'})
        size = high - low
        meta['dimensions']['export_mesh_xyz'] = [float(size[0]), float(size[2]), float(size[1])]
        meta['export']['internal_center_bounds'] = meta['export']['center_bounds']
        meta['export']['center_bounds'] = [values[:, xyz].min(0).tolist(), values[:, xyz].max(0).tolist()]
        meta['export']['coordinate_normalization'] = {'matrix': matrix.tolist(),
            'source_sha256': sha256(backup), 'colors_preserved': True, 'geometry_scale': 1,
            'ground_reference': 'measured_mesh', 'normalized_sha256': sha256(ply)}
        meta['files'][ply.name] = {'path': ply.name, 'bytes': ply.stat().st_size, 'sha256': sha256(ply)}
        # Persist the completed transform before launching an independently fallible renderer.
        write_metadata_pair(final, meta)
        save(run / 'metadata_raw.json', meta)
    size = meta['dimensions']['export_mesh_xyz']
    job = {'ply': str(ply), 'output': str(final / 'previews/preview.png'),
           'report': str(normalization / 'preview.json'), 'spirula_path': spirula_path,
           'size': size, 'center': [0, size[1] / 2, 0]}
    save(normalization / 'preview_job.json', job)
    with (normalization / 'preview.log').open('w') as stream:
        subprocess.run([blender, '-b', '--factory-startup', '--python-exit-code', '1',
                        '-P', str(snapshot / 'standard_preview.py'), '--', str(normalization / 'preview_job.json')],
                       stdout=stream, stderr=subprocess.STDOUT, check=True, timeout=600)
    im = Image.open(job['output']).convert('RGBA')
    if im.size != (512, 512) or (np.array(im)[:, :, 3] > 128).sum() < 1000:
        raise ValueError('Empty or invalid PLY preview')
    white = Image.new('RGBA', im.size, 'white')
    white.alpha_composite(im)
    white.convert('RGB').save(job['output'])
    meta['quality']['standard_preview'] = dict(json.loads(Path(job['report']).read_text()), file='previews/preview.png')
    meta['quality']['ply']['reason'] = 'No appearance acceptance; actual PLY rendered only for standard delivery preview'
    meta['quality']['human_review']['note'] = 'Unlit test export with actual PLY preview; pending human inspection, no automatic appearance acceptance.'
    meta['quality']['video']['ply_rendered'] = False  # row.mp4 is source-mesh history, not PLY video.
    source = Path(meta['source']['input_views']).parent
    for name in ['preparation.json', 'camera_annotations.json']:
        if (source / name).is_file():
            meta['source'][name.removesuffix('.json')] = json.loads((source / name).read_text())
    meta['source']['estimated_camera'] = json.loads((source / 'input_views/camera.json').read_text())
    meta['retrieval_schema'] = LIBRARY_SCHEMA
    meta['quality']['scope'] = 'unlit_export_with_standard_preview'
    # Inspect real encoded-video readbacks before compaction removes the frames.
    readbacks = sorted((run / 'output/video_readback').glob('row_*.png'))
    if not readbacks and not (meta['quality']['video'].get('readback_frames_retained') is False
            and sha256(final / 'row.mp4') == meta['files']['row.mp4']['sha256']):
        raise ValueError('Missing actual row.mp4 readback frames or unchanged verified video')
    contact = Image.new('RGB', (1080, max(270, 270 * ((len(readbacks) + 1) // 2))), 'white')
    for i, path in enumerate(readbacks):
        frame = Image.open(path).convert('RGB')
        frame.thumbnail((540, 270))
        contact.paste(frame, ((i % 2) * 540, (i // 2) * 270))
    contact_path = Path('/private/tmp') / (run.parent.name + '-' + run.name + '-video-readback.jpg')
    if readbacks:
        contact.save(contact_path)
        print('VIDEO_READBACK_CONTACT', contact_path, flush=True)
    else:
        print('UNCHANGED_VERIFIED_VIDEO', final / 'row.mp4', flush=True)
    (final / 'EXPORTED_UNREVIEWED.txt').write_text('Unlit SH3 export; actual PLY preview supplied. No automatic appearance acceptance. Human inspection required. Blend and row.mp4 use internal Z-up; PLY uses final Y-up.\n')
    meta['files'] = {str(p.relative_to(final)): {'path': str(p.relative_to(final)), 'bytes': p.stat().st_size,
                     'sha256': sha256(p)} for p in final.rglob('*') if p.is_file() and p.name not in {'metadata.json', 'metadata_raw.json'}}
    write_metadata_pair(final, meta)
    save(run / 'metadata_raw.json', meta)
    compact_run(run)
    print('UNLIT_DELIVERY_READY', final, flush=True)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--run', required=True)
    parser.add_argument('--blender', default='/Applications/Blender.app/Contents/MacOS/Blender')
    parser.add_argument('--spirula-path', required=True)
    args = parser.parse_args()
    finalize(args.run, args.blender, args.spirula_path)
