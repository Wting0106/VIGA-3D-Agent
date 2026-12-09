"""Verify final artifacts, retain small code provenance, remove completed intermediates."""
import json
import shutil
import zipfile
from pathlib import Path

from .data import save, sha256
from .timing import export_timings
from .asset_metadata import RAW_NAME, METADATA_NAMES, metadata_path, write_metadata_pair


def compact_run(run):
    run = Path(run).resolve()
    final = run / 'final'
    meta = json.loads(metadata_path(run).read_text())
    exported = meta.get('status') == 'exported_unreviewed' and meta.get('export', {}).get('status') == 'written'
    reviewed = meta.get('status') in {'human_review_pending', 'approved', 'rejected'} and meta['quality'].get('automatic_pass')
    if not (exported or reviewed):
        raise ValueError('Only a completed export or automatically validated review package can be compacted; failed runs remain resumable')
    allowed = {'final', 'output', 'metadata.json', RAW_NAME, 'run.json', 'video-timeline.json', '.DS_Store'}
    unknown = {p.name for p in run.iterdir()} - allowed
    if unknown or (run / 'output').is_symlink() or final.is_symlink():
        raise ValueError('Unexpected files or linked output directory; refusing cleanup: ' + str(unknown))
    for name, record in meta['files'].items():
        p = final / name
        if not p.is_file() or sha256(p) != record['sha256']:
            raise ValueError('Final artifact missing or changed: ' + name)
    if not (final / 'row.mp4').is_file() or not meta['quality'].get('video'):
        raise ValueError('Verified row.mp4 is required before cleanup')
    if not any(final.glob('*.blend')) or not any(final.glob('*.ply')):
        raise ValueError('Blend and Gaussian PLY are required before cleanup')
    output = run / 'output'
    if output.exists():
        export_timings(run)
        history = final / 'modeling_history.zip'
        temp = final / 'modeling_history.zip.partial'
        with zipfile.ZipFile(temp, 'w', compression=zipfile.ZIP_DEFLATED) as archive:
            # Code snapshots and compact decisions only: never raw frames, meshes or PLY attempts.
            files = list((output / 'rounds').glob('*/build_asset.py'))
            files += list((output / 'rounds').glob('*/generator.json'))
            files += list((output / 'rounds').glob('*/verifier.json'))
            files += list((output / 'ply_review').glob('*review.json'))
            files += list((output / 'ply_review').glob('reference_metrics.json'))
            files += list((output / 'source_history').glob('*/*.py'))
            files += [output / 'prompt.json', output / 'input_quality.json', run / 'run.json', run / 'video-timeline.json']
            for p in sorted(set(files)):
                if p.is_file():
                    archive.write(p, str(p.relative_to(run)))
        with zipfile.ZipFile(temp) as archive:
            if archive.testzip():
                raise ValueError('Code provenance archive verification failed')
        temp.replace(history)
        scene = output / 'scene_insertion'
        if scene.is_dir():
            for name in ['before.png', 'after.png', 'insertion.blend']:
                if (scene / name).is_file():
                    shutil.copy2(scene / name, final / ('scene_' + name))
        camera = output / 'reference/camera.json'
        if camera.exists():
            source_camera = json.loads(camera.read_text())
            for view in meta['source']['views']:
                for key, array in [('rgb', 'frame_filenames'), ('mask', 'mask_filenames')]:
                    view[key] = str(Path(meta['source']['input_views']) / source_camera[array][view['index']])
        video = meta['quality']['video']
        video['left_source'] = next(p.name for p in final.glob('*.blend'))
        for stage in video.get('right_stages', []):
            stage.pop('image', None)
            stage['render_embedded_in'] = 'row.mp4'
        video.pop('readback_directory', None)
        video['readback_frames_retained'] = False
        meta['source']['reference_copies_retained'] = False
    meta['storage'] = {'layout': 'final_only', 'intermediates_retained': False,
                       'code_provenance': 'modeling_history.zip',
                       'iterations_video': 'row.mp4', 'resumable': False}
    if (final / 'timing.json').exists():
        report = json.loads((final / 'timing.json').read_text())
        meta['timing'] = {k: v for k, v in report.items() if k not in {'events', 'rounds', 'blender_processes'}}
        meta['timing']['details_file'] = 'timing.json'
    meta['files'] = {str(p.relative_to(final)): {'path': str(p.relative_to(final)), 'bytes': p.stat().st_size, 'sha256': sha256(p)}
                     for p in sorted(final.rglob('*')) if p.is_file() and p.name not in METADATA_NAMES}
    write_metadata_pair(final, meta)
    # All verification and archival precedes destructive operations. Input data is outside this whitelist.
    if output.exists():
        shutil.rmtree(output)
    for name in ['metadata.json', RAW_NAME, 'run.json', 'video-timeline.json', '.DS_Store']:
        p = run / name
        if p.exists():
            p.unlink()
    return final
