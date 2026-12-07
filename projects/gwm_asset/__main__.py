"""Run with python -m projects.gwm_asset. No changes to original VIGA CLI."""
import argparse
import json
import os
import sys
from pathlib import Path

from .data import read_input, save, sha256
from .delivery import compact_run, metadata_path
from .asset_metadata import RAW_NAME, refresh_metadata, write_metadata_pair


def parser():
    p = argparse.ArgumentParser(description='VIGA GWM masked-instance asset production')
    sub = p.add_subparsers(dest='command', required=True)
    inspect = sub.add_parser('inspect', help='Validate and measure inputs without API calls or modeling')
    inspect.add_argument('--input', required=True)
    run = sub.add_parser('run', help='Produce review candidates; never auto-approve human review')
    sources = run.add_mutually_exclusive_group(required=True)
    sources.add_argument('--input', help='Instance directory or its input_views directory')
    sources.add_argument('--batch-root', help='Discover input_views/camera.json below this directory; sequential execution')
    run.add_argument('--results-root', required=True)
    run.add_argument('--resume', help='Resume an incomplete run with unchanged inputs/settings')
    run.add_argument('--keep-intermediates', action='store_true', help='Debug only: retain completed intermediate files; default leaves only final/')
    run.add_argument('--blender', default=os.getenv('BLENDER_BIN', '/Applications/Blender.app/Contents/MacOS/Blender'))
    run.add_argument('--splat-patch', required=True, help='Path to gs_patch package containing mesh_convert.py')
    run.add_argument('--spirula-path', required=True, help='Parent folder containing spirula_render package')
    run.add_argument('--model', default=os.getenv('VIGA_MODEL', 'gpt-6.1-sol'))
    run.add_argument('--api-base-url', default=os.getenv('OPENAI_BASE_URL', 'https://api.openai.com/v1'))
    run.add_argument('--credential-file', help='Optional explicitly supplied JSON with OPENAI_API_KEY; never copied or logged')
    run.add_argument('--prompt-file', help='UTF-8 additional instance requirements (cannot override numeric gates)')
    run.add_argument('--variant', default='v001')
    run.add_argument('--max-rounds', type=int, default=4)
    run.add_argument('--dimension-tolerance', type=float, default=.03)
    run.add_argument('--dimension-absolute-tolerance', type=float, default=.005)
    run.add_argument('--min-reference-iou', type=float, default=.60)
    run.add_argument('--min-ply-iou', type=float, default=.90)
    run.add_argument('--max-ply-mae', type=float, default=.12)
    run.add_argument('--spacing', type=float, default=.006, help='Initial common spacing in meters')
    run.add_argument('--max-ply-bytes', type=int, default=30_000_000)
    run.add_argument('--budget-attempts', type=int, default=3)
    run.add_argument('--sh-degree', type=int, choices=range(4), default=0)
    run.add_argument('--bake-samples', type=int, default=64)
    run.add_argument('--render-samples', type=int, default=16)
    run.add_argument('--threads', type=int, default=4)
    run.add_argument('--turntable-frames', type=int, default=36)
    run.add_argument('--blender-timeout', type=int, default=1800)
    run.add_argument('--scene', help='Optional Blender scene containing target 3DGS and an active camera')
    run.add_argument('--placement', help='JSON with rigid asset_to_world matrix, required with --scene')
    review = sub.add_parser('review', help='Record a HUMAN decision after inspecting candidate artifacts')
    review.add_argument('--run', required=True)
    review.add_argument('--decision', choices=['approved', 'rejected'], required=True)
    review.add_argument('--reviewer', required=True)
    review.add_argument('--note', required=True)
    compact = sub.add_parser('compact', help='Verify and remove intermediates from a completed run, leaving only final/')
    compact.add_argument('--run', required=True)
    metadata = sub.add_parser('metadata', help='Split/refresh an existing package into raw provenance and a retrieval index; no API calls')
    metadata.add_argument('--run', required=True)
    return p


def main():
    p = parser()
    args = p.parse_args()
    if args.command == 'metadata':
        index = refresh_metadata(args.run)
        print('METADATA_READY', index['asset_id'], Path(args.run).resolve() / 'final')
        return 0
    if args.command == 'compact':
        print('COMPACTED', compact_run(args.run))
        return 0
    if args.command == 'inspect':
        source, camera, views = read_input(args.input)
        l, w, h = camera['object_lwh']
        print(json.dumps({'input_views': str(source), 'input_box_lwh': [l, w, h], 'target_xyz': [w, l, h], 'views': views}, ensure_ascii=False, indent=2))
        return 0
    if args.command == 'review':
        run = Path(args.run).resolve()
        meta = json.loads(metadata_path(run).read_text())
        if meta.get('status') not in {'human_review_pending', 'approved', 'rejected'}:
            raise ValueError('Run does not contain a completed review package')
        if args.decision == 'approved':
            if not meta['quality'].get('automatic_pass'):
                raise ValueError('Automatic gates did not pass')
            for name, record in meta['files'].items():
                if name == 'PENDING_HUMAN_REVIEW.txt':
                    continue
                if sha256(run / 'final' / name) != record['sha256']:
                    raise ValueError('Artifact changed since automatic review: ' + name)
        from datetime import datetime, timezone
        meta['quality']['human_review'] = {'status': args.decision, 'reviewer': args.reviewer,
            'note': args.note, 'timestamp': datetime.now(timezone.utc).isoformat()}
        meta['status'] = args.decision
        pending = run / 'final/PENDING_HUMAN_REVIEW.txt'
        if pending.exists():
            pending.unlink()
        meta['files'].pop('PENDING_HUMAN_REVIEW.txt', None)
        # Write both files from the same raw record so review status and asset association stay synchronized.
        write_metadata_pair(run / 'final', meta)
        if (run / RAW_NAME).exists() or (run / 'metadata.json').exists():
            save(run / RAW_NAME, meta)
            if (run / 'metadata.json').exists():
                (run / 'metadata.json').unlink()
        print(args.decision, run)
        return 0
    if args.resume and not args.input:
        p.error('--resume is only available with --input')
    if bool(args.scene) != bool(args.placement):
        p.error('--scene and --placement must be supplied together')
    for name in ['max_rounds', 'max_ply_bytes', 'budget_attempts', 'bake_samples', 'render_samples', 'threads', 'blender_timeout']:
        if getattr(args, name) <= 0:
            p.error(name + ' must be positive')
    for name in ['min_reference_iou', 'min_ply_iou', 'max_ply_mae']:
        if not 0 <= getattr(args, name) <= 1:
            p.error(name + ' must be in [0,1]')
    if args.spacing <= 0 or args.dimension_tolerance < 0 or args.dimension_absolute_tolerance < 0 or args.turntable_frames < 12:
        p.error('Invalid spacing, dimension tolerance or turntable frame count')
    import re
    if not re.fullmatch(r'v[0-9]{3,}', args.variant):
        p.error('--variant must be v001, v002, ...')
    if not Path(args.blender).is_file() or not (Path(args.splat_patch) / 'mesh_convert.py').is_file() or not (Path(args.spirula_path) / 'spirula_render').is_dir():
        p.error('Check --blender, --splat-patch and --spirula-path installation paths')
    from .pipeline import run_instance
    sources = [Path(args.input)] if args.input else sorted({p.parent for p in Path(args.batch_root).rglob('input_views/camera.json')})
    if not sources:
        p.error('No instances found')
    summary = []
    initial_resume = args.resume
    for source in sources:
        args.resume = initial_resume
        for retry in range(args.budget_attempts):
            try:
                run = run_instance(args, source)
                state = json.loads(metadata_path(run).read_text())['status']
                summary.append({'input': str(source), 'run': str(run), 'status': state})
                break
            except Exception as exc:
                run_path = getattr(exc, 'run_directory', None)
                can_retry = False
                if run_path and 'actual PLY failed render-quality gates' in str(exc):
                    run = Path(run_path)
                    failed_attempts = len(list((run / 'output/conversion_failures').glob('*'))) + 1
                    can_retry = failed_attempts < args.budget_attempts and retry + 1 < args.budget_attempts
                if can_retry:
                    args.resume = run_path
                    print('RETRY denser PLY sampling within byte budget; preserve failed render', flush=True)
                    continue
                print(f'FAILED {source}: {exc}', file=sys.stderr, flush=True)
                summary.append({'input': str(source), 'run': run_path, 'status': 'failed', 'error': str(exc)})
                break
    if args.batch_root:
        from datetime import datetime
        out = Path(args.results_root) / ('batch_' + datetime.now().strftime('%Y%m%d_%H%M%S') + '.json')
        save(out, summary)
        print('BATCH_SUMMARY', out)
    return int(any(v['status'] == 'failed' for v in summary))


if __name__ == '__main__':
    raise SystemExit(main())
