"""Post-production benchmark: no generation, fitting, recoloring or source writes."""
import argparse
import csv
import hashlib
import html
import json
import math
import shutil
import subprocess
import sys
import tomllib
from pathlib import Path

import numpy as np

from . import PROTOCOL
from .cameras import load_cameras, prepare
from .metrics import LPIPS, evaluate_view, summarize
from .provenance import resolve_profile, verify_views

HERE = Path(__file__).resolve().parent


def digest(path):
    h = hashlib.sha256()
    with Path(path).open('rb') as stream:
        for chunk in iter(lambda: stream.read(1024*1024), b''):
            h.update(chunk)
    return h.hexdigest()


def save(path, value):
    Path(path).write_text(json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False)+'\n')


def load_case(path):
    path = Path(path).resolve()
    config = tomllib.loads(path.read_text())
    if config.get('lighting') != 'BAKED':
        raise ValueError('Set lighting="BAKED"; this evaluator compares baked PLY appearance, not relit meshes')
    for key in ['camera', 'baked_ply', 'metadata', 'bake_report', 'blender', 'spirula_path', 'lpips_cache']:
        if config.get(key):
            config[key] = str((path.parent / config[key]).resolve())
    for key in ['baked_ply', 'blender']:
        if not Path(config[key]).is_file():
            raise ValueError('Missing '+key+': '+config[key])
    if not (Path(config['spirula_path'])/'spirula_render').is_dir():
        raise ValueError('spirula_path must contain spirula_render')
    metadata = json.loads(Path(config['metadata']).read_text()) if config.get('metadata') else {}
    source = resolve_profile(config, metadata)
    ply = Path(config['baked_ply'])
    ply_hash = digest(ply)
    proof = metadata.get('export', {})
    if config.get('bake_report'):
        proof = json.loads(Path(config['bake_report']).read_text())
    record = metadata.get('files', {}).get(ply.name, {})
    expected_hash = config.get('baked_ply_sha256') or record.get('sha256') or proof.get('ply_sha256')
    if proof.get('lighting') != 'BAKED' or not expected_hash or expected_hash != ply_hash:
        raise ValueError('Require BAKED metadata/bake_report AND matching PLY SHA256 (metadata files or baked_ply_sha256)')
    # Reject ordinary mesh PLYs early, before opening Blender.
    with ply.open('rb') as stream:
        header = b''
        while not header.endswith(b'end_header\n'):
            line = stream.readline()
            if not line or len(header) > 65536:
                raise ValueError('Malformed PLY header')
            header += line
    if any(('property float '+name).encode() not in header for name in ['f_dc_0', 'opacity', 'scale_0', 'rot_0']):
        raise ValueError('Expected Gaussian PLY, not a polygon/point-only PLY')
    options = dict(background=[.5, .5, .5], alpha_threshold=.5, crop_padding=.1, boundary_radius=2)
    options.update(config.get('metrics', {}))
    bg = np.asarray(options['background'], dtype=float)
    if bg.shape != (3,) or not np.isfinite(bg).all() or np.any(bg < 0) or np.any(bg > 1):
        raise ValueError('background must contain three finite sRGB values in [0,1]')
    if not 0 < options['alpha_threshold'] < 1 or not 0 <= options['crop_padding'] <= 1:
        raise ValueError('Invalid alpha_threshold/crop_padding')
    if type(options['boundary_radius']) is not int or not 1 <= options['boundary_radius'] <= 32:
        raise ValueError('boundary_radius must be an integer in [1,32]')
    if type(config.get('max_side', 0)) is not int or config.get('max_side', 0) < 0:
        raise ValueError('max_side must be a nonnegative integer (0 preserves original resolution)')
    views = load_cameras(config['camera'], config, metadata)
    config['input_provenance'] = verify_views(config, source, views)
    inputs = [path, Path(config['camera']), ply]
    inputs += [Path(config[k]) for k in ['metadata', 'bake_report'] if config.get(k)]
    for view in views:
        inputs += [Path(view[k]) for k in ['rgb', 'mask', 'ignore'] if view.get(k)]
    hashes = {str(p): digest(p) for p in inputs}
    return config, views, options, hashes


def gates(records, thresholds):
    if not thresholds:
        return {'status': 'not_configured', 'note': 'Measurements only; no calibrated acceptance thresholds supplied'}
    allowed = {'fg_psnr_db', 'fg_mae', 'crop_ssim', 'crop_lpips', 'mask_iou', 'boundary_iou',
               'foreground_precision', 'foreground_recall', 'outside_alpha_per_gt_area'}
    violations = []
    for name, threshold in thresholds.items():
        key, direction = name.rsplit('_', 1)
        if key not in allowed or direction not in ['min', 'max'] or not math.isfinite(float(threshold)):
            raise ValueError('Invalid threshold: '+name)
        threshold = float(threshold)
        for record in records:
            value = record[key]
            if key == 'fg_psnr_db' and record['fg_psnr_identical']:
                value = math.inf
            failed = value is None or (value < threshold if direction == 'min' else value > threshold)
            if failed:
                violations.append({'view': record['index'], 'split': record['split'],
                                   'threshold': name, 'limit': threshold, 'actual': record[key]})
    return {'status': 'failed' if violations else 'passed', 'violations': violations}


def write_report(folder, report):
    save(folder/'report.json', report)
    with (folder/'per_view.csv').open('w', newline='') as stream:
        writer = csv.DictWriter(stream, fieldnames=list(report['per_view'][0]))
        writer.writeheader()
        writer.writerows(report['per_view'])
    rows = []
    for record in report['per_view']:
        i = record['index']
        images = ''.join(f'<figure><img src="views/{i:03d}/{name}.png"><figcaption>{label}</figcaption></figure>'
                         for name, label in [('crop_gt', 'GT crop'), ('crop_prediction', 'Baked PLY crop'),
                                             ('silhouette_overlay', 'GT green / prediction red')])
        condition = f'<div><figure><img src="views/{i:03d}/condition.png"><figcaption>Actual condition RGB (original file)</figcaption></figure>'
        condition += f'<figure><img src="views/{i:03d}/gt_composite.png"><figcaption>GT used for metrics</figcaption></figure>'
        condition += f'<figure><img src="views/{i:03d}/prediction_composite.png"><figcaption>Same-camera baked PLY</figcaption></figure></div>'
        rows.append(f'<h2>View {i}: {html.escape(record["split"])}</h2>{condition}<div>{images}</div><pre>'
                    +html.escape(json.dumps(record, indent=2))+'</pre>')
    (folder/'report.html').write_text('<!doctype html><meta charset="utf-8"><title>VIGA asset benchmark</title>'
        '<style>body{font:15px system-ui;margin:30px}div{display:flex;gap:10px}figure{margin:0;width:32%}'
        'img{width:100%}pre{background:#eee;padding:15px;white-space:pre-wrap}</style>'
        '<h1>Post-production baked asset evaluation</h1><pre>'
        +html.escape(json.dumps({k:report[k] for k in ['protocol', 'input_profile', 'input_provenance', 'camera_status', 'acceptance', 'limitations']}, indent=2))
        +'</pre>'+''.join(rows))


def evaluate(path, output, skip_lpips=False, timeout=1800):
    config, views, options, hashes = load_case(path)
    output = Path(output).resolve()
    # Never write to input/final directories, nor overwrite an old evaluation.
    if (any(output == Path(p).parent or output in Path(p).parents for p in hashes)
            or Path(config['baked_ply']).parent in output.parents):
        raise ValueError('Evaluation output cannot contain or replace input files')
    output.mkdir(parents=True, exist_ok=False)
    try:
        network = None if skip_lpips else LPIPS(config.get('lpips_cache', HERE.parents[1]/'.benchmark-cache'))
        snapshot = output/'source'
        snapshot.mkdir()
        for p in HERE.glob('*.py'):
            shutil.copy2(p, snapshot/p.name)
        shutil.copy2(path, snapshot/'case.toml')
        save(output/'input_hashes.json', hashes)
        prepared = [prepare(view, output/'views'/f'{view["index"]:03d}') for view in views]
        job = dict(ply=config['baked_ply'], spirula_path=config['spirula_path'], views=prepared,
                   render_report=str(output/'render_report.json'))
        save(output/'render_job.json', job)
        with (output/'render.log').open('w') as stream:
            process = subprocess.run([config['blender'], '-b', '--factory-startup', '--python-exit-code', '1',
                '-P', str(snapshot/'blender_worker.py'), '--', str(output/'render_job.json')],
                stdout=stream, stderr=subprocess.STDOUT, timeout=timeout)
        log = (output/'render.log').read_text(errors='replace')
        if process.returncode or any(s in log for s in ['vkCreateInstance failed', 'GPU allocation failed', 'out of GPU memory']):
            raise RuntimeError('Actual Gaussian renderer failed; see render.log')
        renderer = json.loads((output/'render_report.json').read_text())
        records = [evaluate_view(view, Path(view['prepared'])/'prediction.png', options, network) for view in prepared]
        changed = [p for p, value in hashes.items() if digest(p) != value]
        if changed:
            raise RuntimeError('Input changed during evaluation: '+str(changed))
        report = dict(protocol=PROTOCOL, status='measured', camera_status=views[0]['calibration'],
            input_profile=config['profile'], input_provenance=config['input_provenance'],
            appearance='actual_baked_gaussian_ply_no_relighting', metric_options=options,
            color_space='sRGB; fixed Standard transfer, exposure=0; no GT-driven color/lighting correction',
            lpips=network.versions if network else {'status': 'explicitly_skipped'},
            renderer=renderer, summary=summarize(records), per_view=records,
            acceptance=gates(records, config.get('thresholds', {})), inputs_unchanged=True,
            limitations=['Native calibration and tracked box poses are used as supplied, not independently re-calibrated.',
                'Virtual cameras, when explicitly enabled, are approximate and are never called GT calibration.',
                'RGB scores include residual source-lighting mismatch; baking does not recover true lighting.',
                'Visible-mask contours assume unoccluded objects outside explicitly supplied ignore masks.',
                'Test labels are declared by the caller; absence of test views is not a generalization pass.',
                'No GT 3D geometry or target-scene insertion is evaluated.'])
        write_report(output, report)
        print(json.dumps({'output': str(output), 'camera_status': report['camera_status'],
                          'summary': report['summary'], 'acceptance': report['acceptance']}, indent=2))
        return report
    except Exception as exc:
        save(output/'failure.json', {'status': 'failed', 'error': str(exc), 'protocol': PROTOCOL})
        raise


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest='command', required=True)
    inspect = sub.add_parser('inspect', help='Validate inputs and print fixed camera transforms; no render')
    inspect.add_argument('--config', required=True)
    run = sub.add_parser('evaluate', help='Render actual baked PLY then score against reference RGB/masks')
    run.add_argument('--config', required=True)
    run.add_argument('--output', required=True)
    batch = sub.add_parser('batch', help='Evaluate cases sequentially; preserve failures and continue')
    batch.add_argument('--configs', nargs='+', required=True)
    batch.add_argument('--output', required=True)
    for command in [run, batch]:
        command.add_argument('--skip-lpips', action='store_true', help='Explicitly omit LPIPS and mark it unavailable')
        command.add_argument('--timeout', type=int, default=1800)
    weights = sub.add_parser('prepare-lpips', help='Explicitly download pretrained AlexNet; evaluation itself is offline')
    weights.add_argument('--cache', required=True)
    args = parser.parse_args()
    if args.command == 'prepare-lpips':
        LPIPS(args.cache, download=True)
    elif args.command == 'inspect':
        config, views, options, hashes = load_case(args.config)
        print(json.dumps(dict(input_profile=config['profile'], input_provenance=config['input_provenance'],
                              views=views, metric_options=options, input_hashes=hashes), indent=2))
    elif args.command == 'evaluate':
        report = evaluate(args.config, args.output, args.skip_lpips, args.timeout)
        return int(report['acceptance']['status'] == 'failed')
    else:
        root = Path(args.output).resolve()
        root.mkdir(parents=True, exist_ok=False)
        if len({Path(p).stem for p in args.configs}) != len(args.configs):
            raise ValueError('Batch config filenames must have unique stems')
        records = []
        for path in args.configs:
            try:
                report = evaluate(path, root/Path(path).stem, args.skip_lpips, args.timeout)
                records.append(dict(config=path, status=report['status'], acceptance=report['acceptance']['status']))
            except Exception as exc:
                records.append(dict(config=path, status='failed', error=str(exc)))
        save(root/'batch.json', records)
        with (root/'batch.csv').open('w', newline='') as stream:
            writer = csv.DictWriter(stream, fieldnames=['config', 'status', 'acceptance', 'error'])
            writer.writeheader()
            writer.writerows(records)
        return int(any(r['status'] == 'failed' or r.get('acceptance') == 'failed' for r in records))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
