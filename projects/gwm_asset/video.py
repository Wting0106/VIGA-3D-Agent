"""Blender VSE double-column video and actual encoded-video readback.

Layout/iteration contract follows workspace projects/make_row.py. No fallback imagery.
"""
import json
import sys
from pathlib import Path

import bpy


def make(job):
    run = Path(job['run'])
    mesh = sorted(Path(job['mesh_frames']).glob('[0-9]*.png'))
    export_only = job.get('export_only', False)
    ply = [] if export_only else sorted(Path(job['ply_frames']).glob('[0-9]*.png'))
    stages = json.loads((run / 'video-timeline.json').read_text())
    if len(mesh) < 12 or (not export_only and len(ply) < 12) or not stages:
        raise ValueError('Missing actual final-model/PLY turntable frames or iteration timeline')
    final = run / 'final'
    s = bpy.context.scene
    s.view_settings.view_transform = 'Standard'
    s.view_settings.look = 'None'
    s.view_settings.exposure = 0
    s.view_settings.gamma = 1
    seq = s.sequence_editor_create().strips
    r = s.render
    r.fps = 30
    r.resolution_percentage = 100
    r.image_settings.media_type = 'VIDEO'
    r.image_settings.file_format = 'FFMPEG'
    r.ffmpeg.format = 'MPEG4'
    r.ffmpeg.codec = 'H264'
    r.ffmpeg.constant_rate_factor = 'HIGH'

    def clear():
        for strip in list(seq):
            seq.remove(strip)

    def frames(paths, channel, total, x=0, fit=512):
        strip = seq.new_image('Turntable', str(paths[0]), channel, 1, fit_method='ORIGINAL')
        strip.transform.scale_x = strip.transform.scale_y = fit / strip.elements[0].orig_width
        strip.transform.offset_x = x
        for i in range(1, total):
            strip.elements.append(paths[i * len(paths) // total].name)
        strip.duration = total
        return strip

    def export(path, total, size):
        r.resolution_x, r.resolution_y = size
        s.frame_start, s.frame_end = 1, total
        r.filepath = str(path)
        bpy.ops.render.render(animation=True)
        clear()
        movie = seq.new_movie('Encoded video readback', str(path), 1, 1)
        if movie.content_duration != total or (movie.elements[0].orig_width, movie.elements[0].orig_height) != size:
            raise ValueError('Encoded video dimensions/duration mismatch')
        r.image_settings.media_type = 'IMAGE'
        r.image_settings.file_format = 'PNG'
        readback = run / 'output/video_readback'
        readback.mkdir(parents=True, exist_ok=True)
        samples = {1, total // 2, total}
        if path.stem == 'row':
            samples.update(1 + (2 * i + 1) * total // (2 * len(stages)) for i in range(len(stages)))
        for i in sorted(samples):
            s.frame_set(i)
            r.filepath = str(readback / f'{path.stem}_{i:04d}.png')
            bpy.ops.render.render(write_still=True)
        r.image_settings.media_type = 'VIDEO'
        r.image_settings.file_format = 'FFMPEG'
        clear()

    total = max(300, 45 * len(stages))
    frames(mesh, 1, total, -540, 1080)
    for i, stage in enumerate(stages):
        start = 1 + i * total // len(stages)
        end = 1 + (i + 1) * total // len(stages)
        if stage.get('image'):
            p = run / stage['image']
            if not p.is_file():
                raise ValueError('Missing real iteration image: ' + str(p))
            strip = seq.new_image('Actual iteration', str(p), 2, start, fit_method='ORIGINAL')
            el = strip.elements[0]
            strip.transform.scale_x = strip.transform.scale_y = min(1080 / el.orig_width, 920 / el.orig_height)
            strip.transform.offset_x = 540
            strip.duration = end - start
        label = seq.new_effect(name='Iteration label', type='TEXT', channel=3, frame_start=start, length=end - start)
        label.text = stage['label'] if stage.get('image') else stage['label'] + ' | No render recorded'
        label.font_size = 30
        label.location = (.75, .05)
    label = seq.new_effect(name='Review state', type='TEXT', channel=4, frame_start=1, length=total)
    label.text = 'Source mesh | PLY exported, not reviewed' if export_only else 'Final candidate | pending human review'
    label.font_size = 28
    label.location = (.25, .04)
    export(final / 'row.mp4', total, (2160, 1080))
    if not export_only:
        frames(ply, 1, 180, 0, 640)
        export(final / 'ply_turntable.mp4', 180, (640, 640))
    (run / 'output/video_validation.json').write_text(json.dumps({
        'row_dimensions': [2160, 1080], 'row_frames': total,
        'left_source': job['mesh_frames'], 'right_stages': stages,
        'ply_dimensions': None if export_only else [640, 640], 'ply_frames': 0 if export_only else 180,
        'row_readback_frames': sorted({1, total // 2, total} | {1 + (2 * i + 1) * total // (2 * len(stages)) for i in range(len(stages))}),
        'ply_readback_frames': [] if export_only else [1, 90, 180], 'readback_directory': 'output/video_readback',
        'human_review': 'not_run' if export_only else 'pending', 'ply_rendered': not export_only}, indent=2))


if __name__ == '__main__':
    make(json.loads(Path(sys.argv[sys.argv.index('--') + 1]).read_text()))
