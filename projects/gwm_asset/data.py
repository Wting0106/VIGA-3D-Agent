"""Validated Harvester virtual-camera input and versioned asset metadata."""
import hashlib
import json
import math
import re
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import numpy as np
from PIL import Image, ImageFilter


def save(path, value):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + '.tmp')
    tmp.write_text(json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False) + '\n')
    tmp.replace(path)


def sha256(path):
    h = hashlib.sha256()
    with Path(path).open('rb') as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b''):
            h.update(chunk)
    return h.hexdigest()


def read_input(source):
    source = Path(source).resolve()
    source = source if (source / 'camera.json').is_file() else source / 'input_views'
    camera = json.loads((source / 'camera.json').read_text())
    if camera.get('representation') == 'native_full_resolution' or 'camera_models' in camera:
        raise ValueError('Raw/distorted cameras are not supported by this adapter. Supply the virtual-camera input_views format, not cropped intrinsics with raw RGB.')
    keys = ['frame_filenames', 'mask_filenames', 'normalized_cam_positions', 'cam_dists', 'cam_fovs']
    n = len(camera.get(keys[0], []))
    if not n or any(len(camera.get(k, [])) != n for k in keys):
        raise ValueError('Missing or mismatched per-view camera arrays')
    lwh = np.asarray(camera.get('object_lwh'), dtype=float)
    if lwh.shape != (3,) or not np.isfinite(lwh).all() or np.any(lwh <= 0):
        raise ValueError('object_lwh must contain three positive finite dimensions in meters')
    views = []
    for i in range(n):
        files = []
        for key in keys[:2]:
            name = camera[key][i]
            if not isinstance(name, str):
                raise ValueError('Frame and mask filenames must be strings')
            p = (source / name).resolve()
            # Filenames must stay inside input_views; linked datasets are allowed.
            if Path(name).is_absolute() or '..' in Path(name).parts:
                raise ValueError('Input filenames must be relative without parent traversal')
            if not p.is_file():
                raise ValueError('Missing input file: ' + name)
            files.append(p)
        rgb = Image.open(files[0]).convert('RGB')
        mask_im = Image.open(files[1]).convert('L')
        if rgb.size != mask_im.size:
            raise ValueError('RGB/mask size mismatch at view ' + str(i))
        mask = np.asarray(mask_im) > 127
        pos = np.asarray(camera['normalized_cam_positions'][i], dtype=float)
        dist, fov = float(camera['cam_dists'][i]), float(camera['cam_fovs'][i])
        if pos.shape != (3,) or not np.isfinite(pos).all() or abs(np.linalg.norm(pos) - 1) > .03:
            raise ValueError('Invalid normalized camera position at view ' + str(i))
        if not math.isfinite(dist) or dist <= 0 or not math.isfinite(fov) or not 1 < fov < 175:
            raise ValueError('Invalid camera distance or FOV')
        ys, xs = np.where(mask)
        count = int(mask.sum())
        box = [int(xs.min()), int(ys.min()), int(xs.max() + 1), int(ys.max() + 1)] if count else None
        gray = np.asarray(rgb.convert('L'), dtype=float)
        # Erode to keep background edges out of foreground texture measurements.
        inner = np.asarray(mask_im.filter(ImageFilter.MinFilter(5))) > 127
        lap = -4 * gray + np.roll(gray, 1, 0) + np.roll(gray, -1, 0) + np.roll(gray, 1, 1) + np.roll(gray, -1, 1)
        stats = {
            'foreground_pixels': count, 'bbox_xyxy': box,
            'foreground_fraction': count / mask.size,
            'foreground_laplacian_variance': float(lap[inner].var()) if inner.any() else 0,
            'dark_fraction': float((gray[mask] < 8).mean()) if count else 1,
            'saturated_fraction': float((gray[mask] > 248).mean()) if count else 1,
            'touches_border': bool(mask[0].any() or mask[-1].any() or mask[:, 0].any() or mask[:, -1].any()),
        }
        reasons = []
        if count < 1024 or not box or min(box[2] - box[0], box[3] - box[1]) < 40:
            reasons.append('too_small')
        views.append(dict(index=i, rgb=str(files[0]), mask=str(files[1]), size=list(rgb.size),
                          position=pos.tolist(), distance=dist, fov=fov,
                          stats=stats, hard_reject_reasons=reasons))
    return source, camera, views


def allocate(results, instance):
    parent = Path(results).resolve() / 'viga' / instance
    parent.mkdir(parents=True, exist_ok=True)
    date = datetime.now(ZoneInfo('Asia/Shanghai')).strftime('%Y%m%d')
    for i in range(1, 1000):
        run = parent / f'{date}-{i:03d}'
        try:
            run.mkdir()
            for sub in ['final', 'output/reference', 'output/rounds', 'output/logs', 'output/source']:
                (run / sub).mkdir(parents=True)
            return run
        except FileExistsError:
            continue
    raise RuntimeError('Daily run IDs exhausted')


def metadata(source, camera, views, run, variant):
    original = source.parent / 'metadata.json'
    source_metadata = json.loads(original.read_text()) if original.is_file() else {}
    identity = source_metadata.get('instance_key') or source.parent.name
    dataset = source.parents[3].name if len(source.parents) > 3 else 'dataset'
    instance_id = 'i_' + hashlib.sha256((dataset + '/' + identity).encode()).hexdigest()[:12]
    l, w, h = map(float, camera['object_lwh'])
    return {
        'schema_version': '1.0', 'asset_id': None, 'instance_id': instance_id,
        'variant_id': variant, 'run_id': run.name, 'status': 'validating',
        'category': 'unknown', 'category_confidence': None, 'display_name': None,
        'source': {'input_views': str(source), 'source_label': source.parent.parent.name,
                   'dataset': dataset, 'instance_key': identity,
                   'sequence': source_metadata.get('clip_id'), 'track_id': source_metadata.get('obj_id'),
                   'camera_sha256': sha256(source / 'camera.json'), 'views': views},
        'dimensions': {'unit': 'm', 'input_box_lwh': [l, w, h], 'target_xyz': [w, l, h],
                       'mesh_xyz': None, 'relative_error_xyz': None, 'source': 'camera.object_lwh'},
        'coordinates': {'up': '+Z', 'front': '-Y', 'anchor': 'bottom_center',
                        'box_to_asset_rotation': [[0, 1, 0], [-1, 0, 0], [0, 0, 1]],
                        'asset_to_box_matrix': [[0, -1, 0, 0], [1, 0, 0, 0], [0, 0, 1, -h / 2], [0, 0, 0, 1]],
                        'box_origin_assumption': 'box center',
                        'camera_convention': 'harvester_virtual: (x,y,z) -> (y,-x,-z), camera looks at box center; fov is horizontal'},
        'appearance': {'mode': 'reference_baked', 'colors': [], 'brightness': 'unknown',
                       'finish': [], 'shape_state': 'unknown', 'confidence': None},
        'quality': {'input': None, 'rounds': [], 'mesh': None, 'ply': None,
                    'scene_insertion': {'status': 'not_run', 'reason': 'no_target_scene'},
                    'human_review': {'status': 'pending', 'note': None}},
        'export': {}, 'files': {}, 'errors': [],
    }


def safe_category(value):
    return re.sub(r'[^a-z0-9]+', '_', str(value).lower()).strip('_') or 'unknown'
