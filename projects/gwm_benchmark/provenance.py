"""Match the image/camera representation to the recorded generation inputs."""
import hashlib
import json
from pathlib import Path

from PIL import Image


def digest(path):
    with Path(path).open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def profile_of(camera):
    data = json.loads(Path(camera).read_text())
    return 'native' if 'camera_models' in data or data.get('representation') == 'native_full_resolution' else 'cropped'


def resolve_profile(config, metadata):
    source = metadata.get('source', {})
    if not source.get('input_views') or not source.get('camera_sha256') or not source.get('views'):
        raise ValueError('Matched evaluation requires metadata.source with input_views, camera_sha256 and per-view RGB/mask hashes')
    if not config.get('camera'):
        config['camera'] = str(Path(source['input_views'])/'camera.json')
    camera = Path(config['camera'])
    if not camera.is_file():
        raise ValueError('Generation camera not found; provide --camera with an unchanged relocated copy of the generation inputs')
    requested = config.get('profile', 'auto')
    actual = profile_of(camera)
    if requested not in ['auto', 'cropped', 'native']:
        raise ValueError('profile must be auto, cropped or native')
    if requested != 'auto' and requested != actual:
        raise ValueError(f'profile={requested} conflicts with {actual} camera representation')
    if digest(camera) != source['camera_sha256']:
        raise ValueError('Evaluation camera differs from generation camera: cropped modeling must use cropped RGB/masks/camera; native modeling must use native inputs')
    config['profile'] = actual
    # Cropped profile explicitly selects the supplied nominal virtual camera, never fitted cameras.
    config['allow_virtual'] = actual == 'cropped'
    return source


def verify_views(config, source, views):
    expected = {v['index']: v for v in source['views']}
    if set(expected) != {v['index'] for v in views}:
        raise ValueError('Evaluation view list differs from recorded generation input set')
    for view in views:
        record = expected[view['index']]
        if record.get('size') != view['source_size']:
            raise ValueError('Image dimensions differ from recorded generation input')
        for kind in ['rgb', 'mask']:
            checksum = record.get(kind+'_sha256')
            if not checksum or digest(view[kind]) != checksum:
                raise ValueError(f'View {view["index"]} {kind} differs from generation input; do not mix original/cropped or edited files')
        if view['split'] == 'test' and view['index'] in source.get('selected_views', []):
            raise ValueError('A view selected for generation cannot be labeled test')
    return dict(profile=config['profile'], verified=True,
                generation_input_views=source['input_views'], evaluation_camera=config['camera'],
                camera_sha256=source['camera_sha256'], verified_views=len(views),
                generation_selected_views=source.get('selected_views'),
                note='Same recorded image bytes, masks and camera file; calibration accuracy is reported separately.')
