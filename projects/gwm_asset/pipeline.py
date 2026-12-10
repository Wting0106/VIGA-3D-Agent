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
from .asset_metadata import RAW_NAME, METADATA_NAMES, LIBRARY_SCHEMA, metadata_path, write_metadata_pair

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
    if previous_path is not None:
        previous = json.loads(previous_path.read_text())
        if previous.get('quality', {}).get('human_review', {}).get('status') == 'approved':
            raise ValueError('Do not mutate an approved run; create a new run')
        if previous.get('status') in {'human_review_pending', 'skipped', 'exported_unreviewed'}:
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
            fields['category_zh'] = {'type': 'string'}
            fields['brightness'] = {'type': 'string', 'enum': ['亮', '暗', '未知']}
            fields['brightness_reason'] = {'type': 'string'}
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
            if gate.get('brightness', '未知') not in {'亮', '暗', '未知'}:
                raise ValueError('Invalid library brightness label')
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
        meta['category_zh'] = gate.get('category_zh') or ''
        meta['display_name'] = gate['display_name']
        meta['category_confidence'] = gate['category_confidence']
        meta['appearance'].update(gate['appearance'])
        if isinstance(meta['appearance'].get('finish'), str):
            meta['appearance']['finish'] = [meta['appearance']['finish']]
        meta['appearance']['mode'] = 'reference_unlit' if args.appearance_mode == 'unlit' else 'reference_baked'
        generator_prompt, verifier_prompt = prompts.for_appearance(args.appearance_mode)
        meta['asset_id'] = f"{meta['category']}__{meta['instance_id']}__{args.variant}"
        views = [v for v in all_views if v['index'] in selected]
        meta['source']['selected_views'] = selected
        meta['quality']['unobserved_regions'] = gate.get('unobserved_regions', [])
        target = meta['dimensions']['target_xyz']
        base_job = {'target_xyz': target, 'views': views, 'threads': args.threads, 'samples': args.render_samples,
                    'turntable_frames': args.turntable_frames, 'spirula_path': args.spirula_path,
                    'dimension_relative_tolerance': args.dimension_tolerance,
                    'dimension_absolute_tolerance_m': args.dimension_absolute_tolerance,
                    'appearance_mode': args.appearance_mode}
        extra = Path(args.prompt_file).read_text() if args.prompt_file else ''
        save(run / 'output/prompt.json', {'generator': generator_prompt, 'verifier': verifier_prompt,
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
                        'generator_instructions': generator_prompt, 'verifier_instructions': verifier_prompt,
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
                        result, usage = client.ask(generator_prompt, content, 'build_instance',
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
                    review, usage = client.ask(verifier_prompt, content, 'submit_feedback',
                        {k: {'type': t} for k, t in [('pass', 'boolean'), ('silhouette_pass', 'boolean'),
                         ('appearance_pass', 'boolean'), ('feedback', 'string'), ('inferred_regions', 'array')]},
                        ['pass', 'silhouette_pass', 'appearance_pass', 'feedback', 'inferred_regions'], 3000)
                    review['usage'] = usage
                    save(review_path, review)
                require_boolean(review, ['pass', 'silhouette_pass', 'appearance_pass'])
                # Visual judgments and IoU guide iteration; they never veto export.
                passed = measured['dimension_pass'] and measured['anchor_pass']
                entry = {'round': n, 'pass': bool(passed), 'measurements': measured,
                         'reference_metrics': silhouette, 'visual_review': review}
                if (folder / 'camera_registration.json').exists():
                    entry['camera_registration'] = json.loads((folder / 'camera_registration.json').read_text())
                meta['quality']['rounds'].append(entry)
                timeline.append({'label': f'Round {n} | actual mesh render', 'image': str((folder / 'previews/front.png').relative_to(run))})
                feedback = json.dumps(entry, ensure_ascii=False)
                if passed:
                    accepted = folder
                    meta['quality']['mesh'] = entry
                    meta['dimensions'].update({k: measured[k] for k in ['mesh_xyz', 'relative_error_xyz']})
                    meta['quality']['mesh_selection'] = {
                        'policy': 'latest_dimension_and_anchor_valid',
                        'visual_checks': 'feedback_only',
                        'reason': 'visual_convergence' if review['pass'] else 'candidate_with_visual_feedback'}
                    # Overall visual approval can finish early, but is not an export gate.
                    if review['pass']:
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
            raise ValueError('No exportable mesh: all rounds failed execution, dimensions or anchor constraints')
        save(meta_path, meta)
        blend = accepted / 'asset.blend'
        before_hash = sha256(blend)
        print('STAGE unlit EMIT 3DGS conversion' if args.appearance_mode == 'unlit' else 'STAGE baked 3DGS conversion', flush=True)
        client.timing_context = {'accepted_round': meta['quality']['mesh']['round']}
        conversion = run / 'output/conversion'
        export_job = dict(base_job, blend=str(blend), output=str(conversion), splat_patch=str(Path(args.splat_patch).resolve()),
                          sh_degree=args.sh_degree, spacing_m=args.spacing, max_ply_bytes=args.max_ply_bytes,
                          bake_samples=args.bake_samples, budget_attempts=args.budget_attempts)
        if not (conversion / 'conversion.json').exists():
            worker(args, run, 'convert', export_job, 'convert.py')
        if sha256(blend) != before_hash:
            raise ValueError('Conversion modified the source Blend')
        conversion_report = json.loads((conversion / 'conversion.json').read_text())
        ply = conversion / 'asset.ply'
        if ply.stat().st_size > args.max_ply_bytes:
            raise ValueError('PLY exceeds current byte budget')
        meta['export'] = dict(conversion_report, source_sha256_unchanged=True, status='written')
        meta['quality']['ply'] = {'status': 'not_run', 'reason': 'export_only: no PLY render, visual review or numeric appearance check'}
        meta['quality']['scene_insertion'] = {'status': 'not_run', 'reason': 'export_only'}
        print('STAGE save exported files and mesh iteration video', flush=True)
        final = run / 'final'
        asset_id = meta['asset_id']
        shutil.copy2(blend, final / (asset_id + '.blend'))
        shutil.copy2(ply, final / (asset_id + '.ply'))
        reference_items = []
        for v in views:
            reference_items += [('Input ' + str(v['index']), v['rgb']),
                ('Mesh ' + str(v['index']), accepted / 'aligned' / f"view_{v['index']:02d}.png")]
        sheet(final / 'reference_comparison.jpg', reference_items, 'Input / registered source mesh (PLY not rendered)', columns=2)
        mesh_turn = run / 'output/final_turntable'
        if len(list(mesh_turn.glob('*.png'))) != args.turntable_frames:
            worker(args, run, 'final_turntable', dict(base_job, mode='turntable', blend=str(blend), output=str(mesh_turn)))
        timeline = chronological_timeline(run, timeline)
        save(run / 'video-timeline.json', timeline)
        worker(args, run, 'videos', {'run': str(run), 'mesh_frames': str(mesh_turn),
                                    'export_only': True}, 'video.py')
        meta['quality']['video'] = json.loads((run / 'output/video_validation.json').read_text())
        meta['status'] = 'exported_unreviewed'
        meta['quality']['automatic_pass'] = False
        meta['quality']['scope'] = 'export_only'
        meta['quality']['human_review'] = {'status': 'not_run', 'note': 'PLY exported without rendering or appearance acceptance. row.mp4 records only source-mesh iterations.'}
        (final / 'EXPORTED_UNREVIEWED.txt').write_text('Export only. PLY was NOT rendered or reviewed; no automatic PLY acceptance is claimed.\n')
        report = export_timings(run)
        if report:
            meta['timing'] = {k: v for k, v in report.items() if k != 'events'}
            meta['timing']['details_file'] = 'timing.json'
        for p in sorted(final.iterdir()):
            if p.is_file() and p.name not in METADATA_NAMES:
                meta['files'][p.name] = {'path': p.name, 'bytes': p.stat().st_size, 'sha256': sha256(p)}
        meta['retrieval_schema'] = LIBRARY_SCHEMA
        save(meta_path, meta)
        write_metadata_pair(final, meta)
        save(meta_path, meta)
        if not getattr(args, 'keep_intermediates', False):
            from .delivery import compact_run
            compact_run(run)
        print('EXPORTED_UNREVIEWED', final, flush=True)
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
