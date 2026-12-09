"""Render one actual normalized PLY; no acceptance gate and no appearance repair."""
import json
import math
from pathlib import Path
import sys

import bpy
from mathutils import Matrix, Vector
import numpy as np


def render(job):
    sys.path.insert(0, job['spirula_path'])
    import spirula_render
    spirula_render.register()
    bpy.ops.wm.read_factory_settings(use_empty=True)
    bpy.ops.wm.ply_import(filepath=job['ply'], forward_axis='Y', up_axis='Z')
    cloud = bpy.context.object
    if cloud.type != 'POINTCLOUD' or not np.allclose(np.array(cloud.matrix_world), np.eye(4)):
        raise ValueError('PLY must import without implicit axis conversion')
    s = bpy.context.scene
    s.render.engine = 'SPIRULA'
    s.spirula.use_relight = False
    s.view_settings.view_transform = 'Standard'
    s.view_settings.look = 'None'
    s.view_settings.exposure = 0
    s.view_settings.gamma = 1
    s.render.film_transparent = True
    s.render.resolution_x = s.render.resolution_y = 512
    s.render.resolution_percentage = 100
    s.render.image_settings.file_format = 'PNG'
    s.render.image_settings.color_mode = 'RGBA'
    camera = bpy.data.objects.new('Standard PLY preview', bpy.data.cameras.new('Standard PLY preview'))
    s.collection.objects.link(camera)
    s.camera = camera
    camera.data.sensor_fit = 'HORIZONTAL'
    camera.data.sensor_width = 36
    camera.data.lens = 36 / (2 * math.tan(math.radians(20)))
    aim = Vector(job['center'])
    az, el = math.radians(45), math.radians(12)
    back = Vector((math.sin(az) * math.cos(el), math.sin(el), math.cos(az) * math.cos(el)))
    right = Vector((0, 1, 0)).cross(back).normalized()
    up = back.cross(right)
    distance = float(np.linalg.norm(job['size']) / 2 / math.sin(math.radians(20)) * 1.15)
    camera.location = aim + distance * back
    camera.rotation_euler = Matrix((right, up, back)).transposed().to_euler()
    Path(job['output']).parent.mkdir(parents=True, exist_ok=True)
    s.render.filepath = job['output']
    bpy.ops.render.render(write_still=True)
    Path(job['report']).write_text(json.dumps({
        'renderer': 'Spirula', 'source': 'actual_exported_ply', 'size': [512, 512],
        'horizontal_fov_degrees': 40, 'azimuth_degrees': 45, 'elevation_degrees': 12,
        'background': 'white_composited_after_render', 'relighting': False,
        'exposure': 0, 'gamma': 1, 'camera_position': list(camera.location), 'look_at': list(aim),
        'identity_import': True, 'acceptance_performed': False}, indent=2) + '\n')


if __name__ == '__main__':
    render(json.loads(Path(sys.argv[sys.argv.index('--') + 1]).read_text()))
