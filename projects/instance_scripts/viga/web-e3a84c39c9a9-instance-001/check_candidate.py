"""Evidence gate for this experiment; does not grant visual/human approval."""
import json
from pathlib import Path

import numpy as np
from PIL import Image


def check_candidate(final):
    final = Path(final)
    required = ['photo_textured_unlit.blend', 'photo_textured_unlit.ply',
                'row.mp4', 'metadata.json', 'metadata_raw.json', 'previews/preview.png']
    for name in required:
        if not (final / name).is_file() or (final / name).stat().st_size == 0:
            raise ValueError('Missing candidate evidence: ' + name)
    ply = final / 'photo_textured_unlit.ply'
    if ply.stat().st_size > 60_000_000:
        raise ValueError('PLY exceeds byte budget')
    with ply.open('rb') as stream:
        header = b''
        while not header.endswith(b'end_header\n'):
            line = stream.readline()
            if not line or len(header) > 65536:
                raise ValueError('Malformed PLY')
            header += line
    lines = header.decode('ascii').splitlines()
    names = [line.split()[-1] for line in lines if line.startswith('property ')]
    count = int(next(line.split()[-1] for line in lines if line.startswith('element vertex ')))
    if len(names) != 62 or len([n for n in names if n.startswith('f_rest_')]) != 45:
        raise ValueError('Expected SH3 PLY layout')
    if count <= 0 or ply.stat().st_size != len(header) + count * 62 * 4:
        raise ValueError('PLY payload size mismatch')
    values = np.memmap(ply, dtype='<f4', mode='r', offset=len(header), shape=(count, 62))
    if not np.isfinite(values).all() or np.any(values[:, [i for i,n in enumerate(names) if n.startswith('f_rest_')]]):
        raise ValueError('Invalid fixed-color SH3 values')
    rgba = np.asarray(Image.open(final / 'previews/preview.png').convert('RGBA'))
    if rgba.shape != (512,512,4) or (rgba[:,:,3] > 128).sum() < 1000:
        raise ValueError('Empty/invalid actual PLY preview')
    if (rgba[:,:,:3].max(2) - rgba[:,:,:3].min(2)).max() == 0:
        raise ValueError('Blank preview')
    raw = json.loads((final / 'metadata_raw.json').read_text())
    if raw['quality'].get('automatic_pass') is not False:
        raise ValueError('Experimental candidate cannot claim automatic acceptance')
    if raw['coordinates'].get('up') != '+Y' or raw['coordinates'].get('front') != '+Z':
        raise ValueError('Wrong exported coordinate convention')
    video = raw['quality']['video']
    if video.get('row_dimensions') != [2160,1080] or not video.get('row_readback_frames'):
        raise ValueError('Missing encoded-video readback')
    if raw['quality'].get('photo_texture_test',{}).get('full_realism_pass') is not False:
        raise ValueError('Must preserve unresolved visual limitations')
    return {'artifact_checks_pass': True, 'visual_accepted': False,
            'human_review': 'pending', 'ply_bytes': ply.stat().st_size}


if __name__ == '__main__':
    import argparse
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('final', type=Path)
    print(json.dumps(check_candidate(parser.parse_args().final), indent=2))
