"""Full provenance stays raw; retrieval is a small projection of observed attributes."""
import json
import math
import re
from pathlib import Path, PurePosixPath

import numpy as np

from .data import save, sha256

RAW_NAME = 'metadata_raw.json'
METADATA_NAMES = {RAW_NAME, 'metadata.json'}

LIBRARY_SCHEMA = 'asset_library_v1'
LIBRARY_SCHEMAS = {LIBRARY_SCHEMA, 'asset_output_v1'}


def ply_bbox_size(path):
    """Measure final Gaussian center XYZ bounds, without infinite Gaussian support."""
    with Path(path).open('rb') as stream:
        header = b''
        while not header.endswith(b'end_header\n'):
            line = stream.readline()
            if not line or len(header) + len(line) > 65536:
                raise ValueError('Invalid PLY header for bounding-box measurement')
            header += line
    lines = header.decode('ascii').splitlines()
    elements = [line for line in lines if line.startswith('element ')]
    props = [line.split() for line in lines if line.startswith('property ')]
    if ('format binary_little_endian 1.0' not in lines or len(elements) != 1
            or not elements[0].startswith('element vertex ')
            or any(len(prop) != 3 or prop[1] not in {'float', 'float32'} for prop in props)):
        raise ValueError('Expected binary little-endian float32 vertex PLY')
    names = [prop[2] for prop in props]
    count = int(elements[0].split()[-1])
    if count <= 0 or len(set(names)) != len(names) or not {'x', 'y', 'z'}.issubset(names):
        raise ValueError('PLY lacks valid XYZ vertices')
    if Path(path).stat().st_size != len(header) + count * len(names) * 4:
        raise ValueError('PLY payload length differs from header')
    values = np.memmap(path, dtype='<f4', offset=len(header), mode='r', shape=(count, len(names)))
    xyz = values[:, [names.index(axis) for axis in 'xyz']]
    size = xyz.max(0).astype(float) - xyz.min(0).astype(float)
    if not np.isfinite(xyz).all() or np.any(size <= 0):
        raise ValueError('PLY requires finite positive XYZ extents')
    return [round(float(value), 6) for value in size]


def library_brightness(raw):
    """Use recorded AI observations, never filenames, category or pixel thresholds."""
    gate = raw.get('quality', {}).get('input') or {}
    value = gate.get('brightness')
    if isinstance(value, str) and value in {'亮', '暗', '未知'}:
        return value
    # Compatibility for historical VLM labels; medium does not establish bright/dark.
    observed = gate.get('retrieval_appearance') or {}
    legacy = observed.get('brightness') or raw.get('appearance', {}).get('brightness')
    return {'bright': '亮', 'dim': '暗', 'medium': '未知', '亮': '亮', '暗': '暗'}.get(legacy, '未知') if isinstance(legacy, str) else '未知'


def library_category(raw):
    gate = raw.get('quality', {}).get('input') or {}
    value = gate.get('category_zh') or raw.get('category_zh')
    if isinstance(value, str) and re.search(r'[\u4e00-\u9fff]', value):
        return value.strip()
    # Conservative compatibility mapping only; new reviews supply category_zh.
    return {'traffic_cone': '锥桶', 'cone': '锥桶', 'retractable_bollard': '升降柱',
            'lifting_bollard': '升降柱', 'bollard': '柱桩', 'traffic_barrel': '交通桶',
            'wheeled_fire_extinguisher': '灭火器', 'fire_extinguisher': '灭火器',
            'fire_cabinet': '消防箱', 'fire_box': '消防箱', 'parking_lock': '地锁',
            'floor_lock': '地锁', 'barrier': '护栏', 'warning_triangle': '警示三角牌',
            'warning_post': '警示柱', 'charging_pile': '充电桩'}.get(raw.get('category'), '未知类别')


def metadata_path(run):
    """Read new raw files first, with a fallback for pre-split runs. Never read an index as raw."""
    run = Path(run)
    for p in [run / RAW_NAME, run / 'metadata.json', run / 'final' / RAW_NAME, run / 'final/metadata.json']:
        if p.is_file():
            value = json.loads(p.read_text())
            if 'quality' in value or 'source' in value:
                return p
    raise ValueError('Full asset metadata not found; a retrieval index cannot restore provenance')


def _term(value, limit=100):
    if not isinstance(value, str):
        return None
    value = ' '.join(value.split()).strip(' ;,.')
    if not value or len(value) > limit or re.search(
            r'\b(unknown|uncertain|possibly|perhaps|maybe|appears?|seems?|unobserved|not visible|not observed|not known|not identifiable|cannot determine)\b|未知|不确定|可能|无法判断', value, re.I):
        return None
    return value


def _terms(values, limit=5):
    if isinstance(values, str):
        values = [values]
    if not isinstance(values, list):
        return []
    result, seen = [], set()
    for value in values:
        term = _term(value)
        if term and term.casefold() not in seen:
            result.append(term)
            seen.add(term.casefold())
    return result[:limit]


def _legacy_appearance(raw):
    """Conservative vocabulary extraction for old records; never invent unseen attributes."""
    appearance = raw.get('appearance', {})
    colors = _terms(appearance.get('colors', []))
    color_text = ' '.join(colors).lower().replace('off-white', 'off_white').replace('off white', 'off_white')
    palette = re.findall(r'\b(?:off_white|yellow|red|orange|green|blue|black|white|gr[ae]y|silver|brown|beige|purple|pink|gold)\b', color_text)
    result = {'colors': list(dict.fromkeys(c.replace('grey', 'gray') for c in palette))}
    if not palette:
        result['colors'] = [c for c in colors if len(c) <= 30]
    shape = str(appearance.get('shape_state', ''))
    # Only short, affirmative source phrases are used for known legacy forms.
    first_clause = re.split(r',?\s+with\s+|[;.]', shape, maxsplit=1)[0]
    if _term(first_clause):
        match = re.search(r'\b(nearly cylindrical|cylindrical|spherical|conical|rectangular|box-shaped|U-shaped|arch-shaped)\b', first_clause, re.I)
        if match:
            result['shape'] = match.group(0).lower().replace(' ', '_').replace('-', '_')
    finishes = appearance.get('finish', [])
    if isinstance(finishes, str):
        finishes = [finishes]
    material_text = ' '.join(t for f in finishes if isinstance(f, str) if (t := _term(f.split(';')[0])))
    match = re.search(r'\b(stainless steel|plastic|rubber|concrete|stone|wood|glass|metal|steel|aluminum)\b', material_text, re.I)
    if match:
        result['material'] = match.group(0).lower().replace(' ', '_')
    brightness = _term(str(appearance.get('brightness', '')).split(',')[0])
    if brightness:
        if re.search(r'\b(dim|dimly|dark)\b', brightness, re.I):
            result['brightness'] = 'dim'
        elif re.search(r'\b(bright|light)\b', brightness, re.I):
            result['brightness'] = 'bright'
        elif re.search(r'\b(medium|moderate)\b', brightness, re.I):
            result['brightness'] = 'medium'
    features = []
    for color in colors:
        if re.search(r'checker|stripe|band|pattern|格|纹|条', color, re.I):
            features.append(color)
    for clause in re.split(r'[,;.]', shape):
        if re.search(r'notch|wear|raised|folded|upright|缺口|磨损|竖立', clause, re.I):
            term = _term(re.sub(r'^\s*and\s+', '', clause, flags=re.I), 70)
            # Geometry is already described in shape; keep only additional short observations.
            if term and not re.search(r'cylindrical|spherical|conical', term, re.I):
                features.append(term)
    result['features'] = _terms(features)
    return {k: v for k, v in result.items() if v}


def retrieval_appearance(raw):
    observed = (raw.get('quality', {}).get('input') or {}).get('retrieval_appearance')
    if not isinstance(observed, dict):
        return _legacy_appearance(raw)
    result = {}
    for key in ['colors', 'features']:
        terms = _terms(observed.get(key, []), 5 if key == 'features' else 6)
        if terms:
            result[key] = terms
    for key in ['shape', 'material', 'brightness']:
        term = _term(observed.get(key), 80)
        if term:
            result[key] = term
    return result


def retrieval_metadata(raw, final):
    final = Path(final).resolve()
    asset_id = raw.get('asset_id')
    if not isinstance(asset_id, str) or not asset_id.strip():
        raise ValueError('Cannot index an asset without asset_id')
    dims = raw.get('dimensions', {})
    exported = 'export_mesh_xyz' in dims
    xyz = dims.get('export_mesh_xyz') if exported else dims.get('mesh_xyz')
    if not isinstance(xyz, list) or len(xyz) != 3 or any(
            isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v) or v <= 0 for v in xyz):
        raise ValueError('Retrieval dimensions require measured positive finite mesh_xyz, not input Box dimensions')
    if not dims.get('unit'):
        raise ValueError('Measured dimensions must specify a unit')
    paths = []
    for name, record in raw.get('files', {}).items():
        path = record.get('path', name)
        if not isinstance(path, str):
            continue
        relative = PurePosixPath(path)
        if relative.suffix.lower() != '.ply':
            continue
        if relative.is_absolute() or '..' in relative.parts or '\\' in path or ':' in path:
            raise ValueError('PLY path must be relative to the Metadata directory')
        p = (final / path).resolve()
        if not p.is_relative_to(final) or not p.is_file():
            raise ValueError('Referenced PLY is missing or outside the asset package')
        if record.get('sha256') and sha256(p) != record['sha256']:
            raise ValueError('Referenced PLY hash differs from raw metadata')
        paths.append(relative.as_posix())
    paths = list(dict.fromkeys(paths))
    expected = asset_id + '.ply'
    if expected in paths:
        path = expected
    elif len(paths) == 1:
        path = paths[0]
    else:
        raise ValueError('Cannot unambiguously associate this asset with one exported PLY')
    if '__i_' in PurePosixPath(path).stem and PurePosixPath(path).stem != asset_id:
        raise ValueError('PLY filename asset_id does not match the raw record')
    confidence = raw.get('category_confidence')
    if confidence is not None and (isinstance(confidence, bool) or not isinstance(confidence, (int, float)) or
                                    not math.isfinite(confidence) or not 0 <= confidence <= 1):
        raise ValueError('Invalid category_confidence')
    track = raw.get('source', {}).get('track_id')
    if raw.get('retrieval_schema') in LIBRARY_SCHEMAS:
        if raw.get('retrieval_schema') == 'asset_output_v1' and (not exported or raw.get('coordinates', {}).get('up') != '+Y'):
            raise ValueError('New delivery metadata requires measured final Y-up dimensions')
        appearance = retrieval_appearance(raw)
        category = raw.get('category') or 'unknown'
        official_id = raw.get('library_asset_id', '')
        if not isinstance(official_id, str):
            raise ValueError('Library asset_id must be a string')
        shape = _term(appearance.get('shape')) or ''
        material = _term(appearance.get('material')) or ''
        return {
            'asset_id': official_id, 'category': library_category(raw), 'sub_category': '',
            'brightness': library_brightness(raw),
            'bbox_size': ply_bbox_size(final / path),
            'ground_anchor': 'bottom_face', 'default_yaw': 0.0,
            'source': 'gpt', 'quality': raw.get('library_quality') or '',
            'semantic_label': category, 'display_name': raw.get('display_name') or category,
            'appearance': {'colors': appearance.get('colors') or [],
                           'shape': shape, 'material': material,
                           'features': appearance.get('features') or []}}
    return {
        'asset_id': asset_id, 'track_id': str(track) if track is not None else None,
        'category': raw.get('category'), 'display_name': raw.get('display_name'),
        'appearance': retrieval_appearance(raw), 'category_confidence': confidence,
        'dimensions': {'unit': dims['unit'], 'length': round(xyz[2] if exported else xyz[1], 6), 'width': round(xyz[0], 6),
                       'height': round(xyz[1] if exported else xyz[2], 6),
                       'axes': {'length': 'Z' if exported else 'Y', 'width': 'X', 'height': 'Y' if exported else 'Z'}},
        'ply': {'file_name': PurePosixPath(path).name, 'path': path},
        'status': raw.get('status'),
    }


def write_metadata_pair(final, raw):
    """Save the full record before replacing a legacy metadata.json with its compact index."""
    final = Path(final)
    index = retrieval_metadata(raw, final)  # Validate first; do not damage legacy records on failure.
    save(final / RAW_NAME, raw)
    save(final / 'metadata.json', index)
    raw.setdefault('files', {})['metadata.json'] = {
        'path': 'metadata.json', 'bytes': (final / 'metadata.json').stat().st_size,
        'sha256': sha256(final / 'metadata.json')}
    save(final / RAW_NAME, raw)
    return index


def refresh_metadata(run):
    """Migrate an existing package without API calls, rendering or altering asset binaries."""
    run = Path(run).resolve()
    source = metadata_path(run)
    raw = json.loads(source.read_text())
    if raw.get('status') not in {'human_review_pending', 'approved', 'rejected', 'exported_unreviewed'}:
        raise ValueError('Only completed asset packages have retrieval metadata')
    index = write_metadata_pair(run / 'final', raw)
    if source.parent == run:
        save(run / RAW_NAME, raw)
        if source.name == 'metadata.json':
            source.unlink()
    return index
