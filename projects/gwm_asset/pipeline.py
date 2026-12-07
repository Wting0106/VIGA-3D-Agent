"""Resumable, instance-isolated orchestration around VIGA generator/verifier roles."""
import json
import math
import shutil
import subprocess
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw

from . import prompts
from .client import Client, image, text, validate_code
from .data import allocate, metadata, read_input, safe_category, save, sha256
from .timing import measure, export_timings
from .asset_metadata import RAW_NAME, METADATA_NAMES, metadata_path, write_metadata_pair

HERE = Path(__file__).resolve().parent


def worker(args, run, name, job, script='blender_worker.py'):
    folder = run / 'output/jobs'
    folder.mkdir(exist_ok=True)
    path = folder / (name + '.json')
    save(path, job)
    log = run / 'output/logs' / (name + '.log')
    if log.exists():
        log.rename(log.with_name(log.stem + '.' + datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%fZ') + '.log'))
    command = [args.blender, '-b', '--factory-startup', '--python-exit-code', '1',
               '-P', str(run / 'output/source' / script), '--', str(path)]
    with measure(run / 'output/timings.jsonl', 'blender.' + job.get('mode', script.removesuffix('.py')), job=name):
        with log.open('w') as f:
            result = subprocess.run(command, stdout=f, stderr=subprocess.STDOUT, timeout=args.blender_timeout)
        if result.returncode:
            raise RuntimeError(f'Blender {name} failed; see {log}')
        if job.get('mode') in {'ply', 'insert'}:
            output_log = log.read_text(errors='replace')
            if any(message in output_log for message in ['vkCreateInstance failed', 'GPU allocation failed', 'out of GPU memory']):
                raise RuntimeError(f'Gaussian renderer could not initialize the GPU; see {log}')


def require_boolean(value, keys):
    if any(type(value.get(k)) is not bool for k in keys):
        raise ValueError('Model response has non-boolean acceptance fields')


def chronological_timeline(run, stages):
    def timestamp(stage):
        if stage.get('timestamp') is not None:
            return stage['timestamp']
        if stage.get('image'):
            return (run / stage['image']).stat().st_mtime
        raise ValueError('No timestamp for unrendered attempt')
    return sorted(stages, key=timestamp)


def reference_content(views):
    content = []
    for v in views:
        content += [text(f"Input view {v['index']} RGB (masked instance only; do not model the background):"),
                    image(v['rgb']), text('Corresponding mask (localization only):'), image(v['mask'])]
    return content


def metrics(views, folder):
    out = []
    for v in views:
        p = folder / 'aligned' / f"view_{v['index']:02d}.png"
        rgba = np.asarray(Image.open(p).convert('RGBA'))
        rgb = np.asarray(Image.open(v['rgb']).convert('RGB')) / 255
        mask = np.asarray(Image.open(v['mask']).convert('L')) > 127
        pred = rgba[:, :, 3] > 127
        union, shared = mask | pred, mask & pred
        out.append({'index': v['index'], 'silhouette_iou': float(shared.sum() / max(union.sum(), 1)),
                    'rgb_mae_on_overlap': float(np.abs(rgba[:, :, :3] / 255 - rgb)[shared].mean()) if shared.any() else 1})
    return out


def compare_ply(mesh, ply):
    out = []
    for name in ['front', 'side', 'back', 'oblique']:
        a = np.asarray(Image.open(mesh / 'previews' / (name + '.png')).convert('RGBA')) / 255
        b = np.asarray(Image.open(ply / 'previews' / (name + '.png')).convert('RGBA')) / 255
        ma, mb = a[:, :, 3] > .5, b[:, :, 3] > .5
        overlap, union = ma & mb, ma | mb
        # White-composited RGB is included so transparency changes count as appearance loss.
        ca = a[:, :, :3] * a[:, :, 3:] + 1 - a[:, :, 3:]
        cb = b[:, :, :3] * b[:, :, 3:] + 1 - b[:, :, 3:]
        out.append({'view': name, 'silhouette_iou': float(overlap.sum() / max(union.sum(), 1)),
                    'rgb_mae': float(np.abs(ca - cb)[union].mean()) if union.any() else 1})
    return out


def sheet(path, items, title, columns=4):
    width, height = 380, 420
    cols = min(columns, max(1, len(items)))
    canvas = Image.new('RGB', (cols * width, 44 + math.ceil(len(items) / cols) * height), '#dedede')
    draw = ImageDraw.Draw(canvas)
    draw.text((12, 10), title, fill='black')
    for i, (label, p) in enumerate(items):
        im = Image.open(p).convert('RGBA')
        bg = Image.new('RGBA', im.size, '#777777')
        bg.alpha_composite(im)
        im = bg.convert('RGB')
        im.thumbnail((width - 12, height - 42))
        x, y = (i % cols) * width, 44 + (i // cols) * height
        canvas.paste(im, (x + (width - im.width) // 2, y + 28))
        draw.text((x + 8, y + 4), label, fill='black')
    canvas.save(path)


def run_instance(args, source):
    raw = Path(source).resolve()
    instance_name = raw.parent.name if raw.name == 'input_views' else raw.name
    # Stable source identity is kept separate from reviewed semantic category.
    instance_name = safe_category(instance_name).replace('_', '-')
    run = Path(args.resume).resolve() if args.resume else allocate(args.results_root, instance_name)
    if args.resume and not (run / 'run.json').exists():
        raise ValueError('Completed final-only packages cannot be resumed; create a new run')
    previous_path = metadata_path(run) if args.resume else None
    meta_path = run / RAW_NAME
    print('RUN', run, flush=True)
    public_config = {k: v for k, v in vars(args).items() if k not in {'credential_file', 'resume', 'keep_intermediates'}}
    previous_config = None
    if args.resume:
        recorded = json.loads((run / 'run.json').read_text())['config']
        previous_config = recorded
        expected = dict(recorded, max_rounds=public_config['max_rounds'])
        if public_config != expected or public_config['max_rounds'] < recorded['max_rounds']:
            raise ValueError('Resume settings differ from run.json; create a new run')
        if public_config['max_rounds'] != recorded['max_rounds']:
            history = run / 'output/config_history' / (datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%fZ') + '.json')
            save(history, recorded)
    source_history = run / 'output/source_history' / datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%fZ')
    source_history.mkdir(parents=True)
    for p in HERE.glob('*.py'):
        shutil.copy2(p, run / 'output/source' / p.name)
        shutil.copy2(p, source_history / p.name)
    save(run / 'run.json', {'project': 'viga', 'instance': instance_name, 'run': run.name, 'config': public_config,
                           'active_source_snapshot': str(source_history.relative_to(run))})
    meta = {'schema_version': '1.0', 'status': 'validating', 'source': {'input_views': str(raw)}, 'errors': [],
            'quality': {'human_review': {'status': 'pending'}}}
    conversion_repair = None
    repair_after_round = 0
    if previous_path is not None:
        previous = json.loads(previous_path.read_text())
        if (previous.get('quality', {}).get('ply') or {}).get('pass') is False and args.max_rounds > previous_config['max_rounds']:
            conversion_repair = previous['quality']['ply']
            repair_after_round = previous['quality']['mesh']['round']
        if previous.get('quality', {}).get('human_review', {}).get('status') == 'approved':
            raise ValueError('Do not mutate an approved run; create a new run')
        if previous.get('status') in {'human_review_pending', 'skipped'}:
            raise ValueError('This run is complete or skipped; create a new run to change settings')
        history = run / 'output/metadata_history' / (datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%fZ') + '.json')
        save(history, previous)
    save(meta_path, meta)
    if previous_path == run / 'metadata.json':
        previous_path.unlink()  # Legacy raw content was preserved in metadata_history above.
    try:
        with measure(run / 'output/timings.jsonl', 'input_validation'):
            source, camera, all_views = read_input(raw)
        if args.resume:
            old_camera = run / 'output/reference/camera.json'
            if old_camera.exists() and sha256(old_camera) != sha256(source / 'camera.json'):
                raise ValueError('Resume input changed; create a new run')
        meta = metadata(source, camera, all_views, run, args.variant)
        # Reproduce the exact selected inputs, independent of later source edits.
        for v in all_views:
            for key in ['rgb', 'mask']:
                dest = run / 'output/reference' / f"{key}_{v['index']:02d}{Path(v[key]).suffix}"
                if not dest.exists():
                    shutil.copy2(v[key], dest)
                elif sha256(dest) != sha256(v[key]):
                    raise ValueError('Resume image/mask changed; create a new run')
                v[key + '_sha256'] = sha256(dest)
                v[key] = str(dest)
        shutil.copy2(source / 'camera.json', run / 'output/reference/camera.json')
        save(meta_path, meta)
        print('STAGE input quality review', flush=True)
        gate_path = run / 'output/input_quality.json'
        eligible = [v for v in all_views if not v['hard_reject_reasons']]
        if not eligible:
            gate = {'decision': 'skip', 'selected_views': [], 'reason_codes': ['too_small'], 'per_view': []}
        elif gate_path.exists():
            gate = json.loads(gate_path.read_text())
        else:
            client = Client(args)
            client.timing_path = run / 'output/timings.jsonl'
            fields = {k: {'type': t} for k, t in [('decision', 'string'), ('selected_views', 'array'),
                      ('per_view', 'array'), ('category', 'string'), ('display_name', 'string'),
                      ('category_confidence', 'number'), ('appearance', 'object'),
                      ('unobserved_regions', 'array'), ('reason_codes', 'array')]}
            fields['retrieval_appearance'] = {'type': 'object', 'properties': {
                'colors': {'type': 'array', 'items': {'type': 'string'}, 'maxItems': 6},
                'shape': {'type': 'string'}, 'material': {'type': 'string'},
                'brightness': {'type': 'string', 'enum': ['dim', 'medium', 'bright']},
                'features': {'type': 'array', 'items': {'type': 'string'}, 'maxItems': 5}},
                'additionalProperties': False}
            gate, usage = client.ask(prompts.GATE, [text('Image statistics: ' + json.dumps(eligible))] + reference_content(eligible),
                                     'submit_input_review', fields, list(fields), 4500)
            gate['usage'] = usage
        if gate.get('decision') not in {'accept', 'skip'}:
            raise ValueError('Invalid input review decision')
        selected = gate.get('selected_views', [])
        if any(type(i) is not int for i in selected) or not set(selected).issubset({v['index'] for v in eligible}):
            raise ValueError('Reviewer selected nonexistent or hard-rejected input views')
        if gate['decision'] == 'accept' and not selected:
            raise ValueError('Accept requires at least one valid selected view')
        if len(set(selected)) != len(selected):
            raise ValueError('Duplicate selected view indices')
        if gate['decision'] == 'accept':
            per_view = gate.get('per_view', [])
            by_index = {v.get('index'): v for v in per_view if isinstance(v, dict)}
            if set(by_index) != {v['index'] for v in eligible} or len(by_index) != len(per_view):
                raise ValueError('Input reviewer must assess each eligible view exactly once')
            if any(by_index[i].get('decision') != 'accept' for i in selected):
                raise ValueError('Selected view was rejected in its per-view assessment')
            if not isinstance(gate.get('category_confidence'), (int, float)) or not 0 <= gate['category_confidence'] <= 1:
                raise ValueError('Invalid category confidence')
            if not isinstance(gate.get('appearance'), dict) or not isinstance(gate['appearance'].get('colors'), list):
                raise ValueError('Missing structured appearance attributes')
        save(gate_path, gate)
        meta['quality']['input'] = gate
        if gate['decision'] == 'skip':
            meta['status'] = 'skipped'
            save(meta_path, meta)
            print('SKIP', gate.get('reason_codes'), flush=True)
            return run
        client = Client(args)
        client.timing_path = run / 'output/timings.jsonl'
        meta['category'] = safe_category(gate['category'])
        meta['display_name'] = gate['display_name']
        meta['category_confidence'] = gate['category_confidence']
        meta['appearance'].update(gate['appearance'])
        if isinstance(meta['appearance'].get('finish'), str):
            meta['appearance']['finish'] = [meta['appearance']['finish']]
        meta['appearance']['mode'] = 'reference_baked'
        meta['asset_id'] = f"{meta['category']}__{meta['instance_id']}__{args.variant}"
        views = [v for v in all_views if v['index'] in selected]
        meta['source']['selected_views'] = selected
        meta['quality']['unobserved_regions'] = gate.get('unobserved_regions', [])
        target = meta['dimensions']['target_xyz']
        base_job = {'target_xyz': target, 'views': views, 'threads': args.threads, 'samples': args.render_samples,
                    'turntable_frames': args.turntable_frames, 'spirula_path': args.spirula_path,
                    'dimension_relative_tolerance': args.dimension_tolerance,
                    'dimension_absolute_tolerance_m': args.dimension_absolute_tolerance}
        extra = Path(args.prompt_file).read_text() if args.prompt_file else ''
        save(run / 'output/prompt.json', {'generator': prompts.GENERATOR, 'verifier': prompts.VERIFIER,
                                         'input_reviewer': prompts.GATE, 'extra': extra})
        feedback = 'First modeling round.'
        accepted = None
        timeline = []
        for n in range(1, args.max_rounds + 1):
            client.timing_context = {'round': n}
            folder = run / 'output/rounds' / str(n)
            folder.mkdir(exist_ok=True)
            print('STAGE modeling round', n, flush=True)
            code_path = folder / 'build_asset.py'
            try:
                if not code_path.exists():
                    save(folder / 'request_context.json', {'model': args.model, 'target_xyz': target,
                        'generator_instructions': prompts.GENERATOR, 'verifier_instructions': prompts.VERIFIER,
                        'previous_feedback': feedback, 'additional_prompt': extra,
                        'source_snapshot': str(source_history.relative_to(run))})
                    content = reference_content(views) + [text('IDENTIFICATION: ' + json.dumps(gate, ensure_ascii=False)),
                        text('EXACT target_xyz meters: ' + str(target) + '\nPrevious feedback: ' + feedback + '\nAdditional instructions: ' + extra)]
                    if n > 1:
                        previous = run / 'output/rounds' / str(n - 1) / 'build_asset.py'
                        if previous.exists():
                            content += [text('Previous complete code (revise its parameters):\n' + previous.read_text())]
                        for p in sorted((previous.parent / 'previews').glob('*.png')):
                            content += [image(p)]
                    if (folder / 'generator.json').exists():
                        result = json.loads((folder / 'generator.json').read_text())['result']
                    else:
                        result, usage = client.ask(prompts.GENERATOR, content, 'build_instance',
                            {'code': {'type': 'string'}, 'design': {'type': 'string'}, 'inferred_regions': {'type': 'array'}},
                            ['code', 'design', 'inferred_regions'], 12500)
                        save(folder / 'generator.json', {'result': result, 'usage': usage})
                    validate_code(result['code'])
                    code_path.write_text(result['code'])
                validate_code(code_path.read_text())
                if not (folder / 'previews/oblique.png').exists():
                    worker(args, run, f'round_{n}', dict(base_job, mode='build', code=str(code_path), output=str(folder)))
                measured = json.loads((folder / 'measurements.json').read_text())
                silhouette = metrics(views, folder)
                save(folder / 'reference_metrics.json', silhouette)
                review_path = folder / 'verifier.json'
                if review_path.exists():
                    review = json.loads(review_path.read_text())
                else:
                    registration = json.loads((folder / 'camera_registration.json').read_text()) if (folder / 'camera_registration.json').exists() else []
                    content = reference_content(views) + [text('Measurements: ' + json.dumps(measured) + '\nCamera-aligned metrics: ' + json.dumps(silhouette) + '\nBounded image registration (input camera diagnostics retained in nominal/): ' + json.dumps(registration))]
                    for v in views:
                        content += [text(f"Actual render aligned to view {v['index']}"), image(folder / 'aligned' / f"view_{v['index']:02d}.png")]
                    for p in sorted((folder / 'previews').glob('*.png')):
                        content += [text(p.stem), image(p)]
                    review, usage = client.ask(prompts.VERIFIER, content, 'submit_feedback',
                        {k: {'type': t} for k, t in [('pass', 'boolean'), ('silhouette_pass', 'boolean'),
                         ('appearance_pass', 'boolean'), ('feedback', 'string'), ('inferred_regions', 'array')]},
                        ['pass', 'silhouette_pass', 'appearance_pass', 'feedback', 'inferred_regions'], 3000)
                    review['usage'] = usage
                    save(review_path, review)
                require_boolean(review, ['pass', 'silhouette_pass', 'appearance_pass'])
                enough_iou = float(np.mean([v['silhouette_iou'] for v in silhouette])) >= args.min_reference_iou
                passed = measured['dimension_pass'] and measured['anchor_pass'] and enough_iou and all(
                    review[k] for k in ['pass', 'silhouette_pass', 'appearance_pass'])
                entry = {'round': n, 'pass': bool(passed), 'measurements': measured,
                         'reference_metrics': silhouette, 'visual_review': review}
                if (folder / 'camera_registration.json').exists():
                    entry['camera_registration'] = json.loads((folder / 'camera_registration.json').read_text())
                meta['quality']['rounds'].append(entry)
                timeline.append({'label': f'Round {n} | actual mesh render', 'image': str((folder / 'previews/front.png').relative_to(run))})
                feedback = json.dumps(entry, ensure_ascii=False)
                if passed and n <= repair_after_round:
                    feedback = ('DOWNSTREAM CONVERSION FAILURE: ' + json.dumps(conversion_repair, ensure_ascii=False) +
                        '\nRepair the bakeability of the model while preserving accepted dimensions, geometry and dominant colors. '
                        'Small painted marks represented by nearly coplanar separate stroke meshes become opaque, dark and enlarged splats. '
                        'Replace these marks with a packed in-memory UV image texture or an equivalent body-surface shader. '
                        'No separate geometry for paint, decals, text or subpixel strokes. Keep the same faint observed marking, not invented readable letters. '
                        'Keep all previously accepted shape and appearance. Return complete code with build_asset(target_xyz).')
                    entry['downstream_repair_requested'] = True
                elif passed:
                    accepted = folder
                    meta['quality']['mesh'] = entry
                    meta['dimensions'].update({k: measured[k] for k in ['mesh_xyz', 'relative_error_xyz']})
                    break
            except Exception as exc:
                reason = f'{type(exc).__name__}: {exc}'
                (folder / 'failed_attempt.txt').write_text(reason)
                timeline.append({'label': f'Round {n} | failed: see log', 'image': None,
                                 'timestamp': (folder / 'failed_attempt.txt').stat().st_mtime})
                # If a failed review had real rendered output, also retain it in the timeline.
                p = folder / 'previews/front.png'
                if p.exists():
                    timeline.append({'label': f'Round {n} | actual output before failure', 'image': str(p.relative_to(run))})
                meta['quality']['rounds'].append({'round': n, 'pass': False, 'error': reason})
                feedback = reason
            save(meta_path, meta)
            save(run / 'video-timeline.json', timeline)
        if accepted is None:
            raise ValueError('No modeling round passed dimensions, reference silhouette and visual review')
        save(meta_path, meta)
        blend = accepted / 'asset.blend'
        before_hash = sha256(blend)
        print('STAGE baked 3DGS conversion', flush=True)
        client.timing_context = {'accepted_round': meta['quality']['mesh']['round']}
        conversion = run / 'output/conversion'
        prior_review = run / 'output/ply_review/visual_review.json'
        retry_spacing = args.spacing
        if prior_review.exists() and json.loads(prior_review.read_text()).get('pass') is False:
            previous_conversion = json.loads((conversion / 'conversion.json').read_text())
            if previous_conversion['bytes'] >= args.max_ply_bytes * .85:
                raise ValueError('budget_quality_conflict: failed rendering already uses most of the byte budget')
            retry_spacing = previous_conversion['spacing_m'] * max(.5, math.sqrt(previous_conversion['bytes'] / (args.max_ply_bytes * .85)))
            failure_root = run / 'output/conversion_failures'
            failure_root.mkdir(exist_ok=True)
            archive = failure_root / datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%fZ')
            archive.mkdir()
            for name in ['conversion', 'ply_review', 'mesh_ply_comparison.jpg']:
                old = run / 'output' / name
                if old.exists():
                    shutil.move(str(old), str(archive / name))
        for archive in sorted((run / 'output/conversion_failures').glob('*')):
            preview = archive / 'ply_review/previews/front.png'
            timeline.append({'label': 'PLY conversion | failed review (archived)',
                             'image': str(preview.relative_to(run)) if preview.exists() else None,
                             'timestamp': preview.stat().st_mtime if preview.exists() else archive.stat().st_mtime})
        timeline = chronological_timeline(run, timeline)
        save(run / 'video-timeline.json', timeline)
        export_job = dict(base_job, blend=str(blend), output=str(conversion), splat_patch=str(Path(args.splat_patch).resolve()),
                          sh_degree=args.sh_degree, spacing_m=retry_spacing, max_ply_bytes=args.max_ply_bytes,
                          bake_samples=args.bake_samples, budget_attempts=args.budget_attempts)
        if not (conversion / 'conversion.json').exists():
            worker(args, run, 'convert', export_job, 'convert.py')
        if sha256(blend) != before_hash:
            raise ValueError('Conversion modified the source Blend')
        conversion_report = json.loads((conversion / 'conversion.json').read_text())
        ply = conversion / 'asset.ply'
        if ply.stat().st_size > args.max_ply_bytes:
            raise ValueError('PLY exceeds current byte budget')
        ply_views = run / 'output/ply_review'
        if not (ply_views / 'reimport.json').exists():
            worker(args, run, 'ply_review', dict(base_job, mode='ply', blend=str(blend), ply=str(ply), output=str(ply_views)))
        differences = compare_ply(accepted, ply_views)
        comparisons = []
        content = reference_content(views)
        for name in ['front', 'side', 'back', 'oblique']:
            for label, directory in [('Source mesh', accepted), ('Actual PLY', ply_views)]:
                p = directory / 'previews' / (name + '.png')
                content += [text(label + ' ' + name), image(p)]
                comparisons.append((label + ' ' + name, p))
        ply_review_path = ply_views / 'visual_review.json'
        if ply_review_path.exists():
            ply_review = json.loads(ply_review_path.read_text())
        else:
            ply_review, usage = client.ask(prompts.PLY_REVIEW, content + [text(json.dumps(differences))], 'submit_ply_review',
                {'pass': {'type': 'boolean'}, 'feedback': {'type': 'string'}, 'limitations': {'type': 'array'}},
                ['pass', 'feedback', 'limitations'], 2500)
            ply_review['usage'] = usage
            save(ply_review_path, ply_review)
        require_boolean(ply_review, ['pass'])
        numeric_pass = min(v['silhouette_iou'] for v in differences) >= args.min_ply_iou and max(v['rgb_mae'] for v in differences) <= args.max_ply_mae
        meta['quality']['ply'] = {'pass': bool(numeric_pass and ply_review['pass']), 'metrics': differences,
                                  'visual_review': ply_review, 'reimport': json.loads((ply_views / 'reimport.json').read_text())}
        meta['export'] = conversion_report
        meta['export']['source_sha256_unchanged'] = True
        save(meta_path, meta)
        sheet(run / 'output/mesh_ply_comparison.jpg', comparisons, 'Source mesh vs actual Gaussian PLY (same cameras / exposure)')
        if not meta['quality']['ply']['pass']:
            raise ValueError('budget_quality_conflict: actual PLY failed render-quality gates; inspect output/ply_review')
        if args.scene:
            print('STAGE scene insertion preview', flush=True)
            placement = json.loads(Path(args.placement).read_text())
            matrix = np.asarray(placement['asset_to_world'], dtype=float)
            if matrix.shape != (4, 4) or not np.isfinite(matrix).all() or not np.allclose(matrix[3], [0, 0, 0, 1]):
                raise ValueError('Invalid asset_to_world matrix')
            if not np.allclose(matrix[:3, :3].T @ matrix[:3, :3], np.eye(3), atol=1e-4) or np.linalg.det(matrix[:3, :3]) < 0:
                raise ValueError('Insertion transform must be a rigid rotation + translation; preserve physical size')
            insertion = run / 'output/scene_insertion'
            worker(args, run, 'scene_insertion', dict(base_job, mode='insert', scene=str(Path(args.scene).resolve()),
                   ply=str(ply), asset_to_world=matrix.tolist(), output=str(insertion)))
            scene_review, usage = client.ask('Review before/after insertion of a baked Gaussian asset into a scene. Check placement, scale, floating, intersections and illumination mismatch. Return pass boolean, feedback string. This is a visual check, not a proof of collision freedom.',
                [text('Before'), image(insertion / 'before.png'), text('After'), image(insertion / 'after.png')],
                'submit_insertion_review', {'pass': {'type': 'boolean'}, 'feedback': {'type': 'string'}}, ['pass', 'feedback'], 1800)
            require_boolean(scene_review, ['pass'])
            meta['quality']['scene_insertion'] = {'status': 'automatic_pass' if scene_review['pass'] else 'automatic_fail',
                'review': scene_review, 'usage': usage, 'scene': str(Path(args.scene).resolve()), 'asset_to_world': matrix.tolist()}
            save(meta_path, meta)
            if not scene_review['pass']:
                raise ValueError('Scene insertion preview failed; see output/scene_insertion')
        print('STAGE human-review package and videos', flush=True)
        final = run / 'final'
        asset_id = meta['asset_id']
        shutil.copy2(blend, final / (asset_id + '.blend'))
        shutil.copy2(ply, final / (asset_id + '.ply'))
        shutil.copy2(run / 'output/mesh_ply_comparison.jpg', final / 'mesh_ply_comparison.jpg')
        reference_items = []
        for v in views:
            reference_items += [('Input ' + str(v['index']), v['rgb']),
                ('Mesh ' + str(v['index']), accepted / 'aligned' / f"view_{v['index']:02d}.png"),
                ('PLY ' + str(v['index']), ply_views / 'aligned' / f"view_{v['index']:02d}.png")]
        sheet(final / 'reference_comparison.jpg', reference_items, 'Each row: input / registered mesh / actual Gaussian PLY', columns=3)
        mesh_turn = run / 'output/final_turntable'
        if len(list(mesh_turn.glob('*.png'))) != args.turntable_frames:
            worker(args, run, 'final_turntable', dict(base_job, mode='turntable', blend=str(blend), output=str(mesh_turn)))
        timeline.append({'label': 'Actual exported PLY | bake and reimport', 'image': 'output/ply_review/previews/front.png'})
        timeline = chronological_timeline(run, timeline)
        save(run / 'video-timeline.json', timeline)
        worker(args, run, 'videos', {'run': str(run), 'mesh_frames': str(mesh_turn),
                                    'ply_frames': str(ply_views / 'turntable')}, 'video.py')
        meta['quality']['video'] = json.loads((run / 'output/video_validation.json').read_text())
        meta['status'] = 'human_review_pending'
        meta['quality']['automatic_pass'] = True
        meta['quality']['scope'] = 'scene_validated' if args.scene else 'standalone_asset_only'
        meta['quality']['human_review'] = {'status': 'pending', 'note': 'Inspect reference_comparison.jpg, mesh_ply_comparison.jpg, row.mp4 and ply_turntable.mp4. Source Box accuracy and inferred surfaces require human judgment.'}
        (final / 'PENDING_HUMAN_REVIEW.txt').write_text('Candidate only. Automatic gates passed. Human review has NOT been performed.\n')
        report = export_timings(run)
        if report:
            meta['timing'] = {k: v for k, v in report.items() if k != 'events'}
            meta['timing']['details_file'] = 'timing.json'
        for p in sorted(final.iterdir()):
            if p.is_file() and p.name not in METADATA_NAMES:
                meta['files'][p.name] = {'path': p.name, 'bytes': p.stat().st_size, 'sha256': sha256(p)}
        save(meta_path, meta)
        write_metadata_pair(final, meta)
        save(meta_path, meta)
        if not getattr(args, 'keep_intermediates', False):
            from .delivery import compact_run
            compact_run(run)
        print('HUMAN_REVIEW_PENDING', final, flush=True)
        return run
    except Exception as exc:
        meta['status'] = 'failed'
        meta['errors'].append({'type': type(exc).__name__, 'message': str(exc)})
        save(meta_path, meta)
        if (run / 'final' / RAW_NAME).exists():
            # An invalidated candidate must not retain a success status in its retrieval index.
            save(run / 'final' / RAW_NAME, meta)
            index = run / 'final/metadata.json'
            if index.exists():
                retrieval = json.loads(index.read_text())
                retrieval['status'] = 'failed'
                save(index, retrieval)
                meta.setdefault('files', {})['metadata.json'] = {'path': 'metadata.json', 'bytes': index.stat().st_size,
                                                                 'sha256': sha256(index)}
                save(meta_path, meta)
                save(run / 'final' / RAW_NAME, meta)
        exc.run_directory = str(run)
        raise
