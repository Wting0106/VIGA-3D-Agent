"""Render the actual baked Gaussian PLY with fixed calibrated cameras; never save source."""
import json
import sys
from pathlib import Path

import bpy
from mathutils import Matrix


def set_camera(scene, camera, view):
    w, h = view['size']
    K = view['K']
    fx, fy, cx, cy = K[0][0], K[1][1], K[0][2], K[1][2]
    aspect = fx/fy
    scene.render.resolution_x, scene.render.resolution_y = w, h
    scene.render.resolution_percentage = 100
    # Blender clamps each pixel-aspect component to >=1, so normalize the pair.
    scene.render.pixel_aspect_x = max(1., 1/aspect)
    scene.render.pixel_aspect_y = max(1., aspect)
    camera.data.type = 'PERSP'
    camera.data.sensor_fit = 'HORIZONTAL'
    camera.data.sensor_width = 36
    camera.data.lens = fx*36/w
    # K refers to centers indexed 0..w-1; Blender screen coordinates refer to pixel edges.
    camera.data.shift_x = (w/2-(cx+.5))/w
    camera.data.shift_y = ((cy+.5)-h/2)*aspect/w
    camera.data.clip_start, camera.data.clip_end = .001, 10000
    camera.data.dof.use_dof = False
    camera.matrix_world = Matrix(view['camera_to_asset_cv']) @ Matrix.Diagonal((1., -1., -1., 1.))
    scene.camera = camera
    bpy.context.view_layer.update()


def render(job):
    sys.path.insert(0, job['spirula_path'])
    import spirula_render
    spirula_render.register()
    from spirula_render import scene_data
    # Spirula 0.13.1 derives shifts using max(W,H) and omits pixel aspect from cy.
    # Supply calibrated intrinsics at runtime; do not edit the installed add-on.
    def calibrated_intrinsics(scene, camera):
        fx, fy, cx, cy = camera['benchmark_intrinsics']
        return scene.render.resolution_x, scene.render.resolution_y, fx, fy, cx+.5, cy+.5
    scene_data.camera_intrinsics = calibrated_intrinsics
    bpy.ops.wm.read_factory_settings(use_empty=True)
    scene = bpy.context.scene
    bpy.ops.wm.ply_import(filepath=job['ply'])
    cloud = bpy.context.object
    if cloud.type != 'POINTCLOUD' or not cloud.data.attributes.get('radiance:base'):
        raise ValueError('Expected actual Gaussian PLY; ordinary mesh PLY is not accepted')
    camera = bpy.data.objects.new('BenchmarkCamera', bpy.data.cameras.new('BenchmarkCamera'))
    scene.collection.objects.link(camera)
    scene.render.engine = 'SPIRULA'
    scene.spirula.use_relight = False
    scene.render.film_transparent = True
    scene.render.image_settings.file_format = 'PNG'
    scene.render.image_settings.color_mode = 'RGBA'
    scene.render.image_settings.color_depth = '8'
    scene.render.use_compositing = False
    scene.render.use_sequencer = False
    scene.view_settings.view_transform = 'Standard'
    scene.view_settings.look = 'None'
    scene.view_settings.exposure = 0
    scene.view_settings.gamma = 1
    scene.world = None
    for view in job['views']:
        set_camera(scene, camera, view)
        K = view['K']
        camera['benchmark_intrinsics'] = [K[0][0], K[1][1], K[0][2], K[1][2]]
        scene.render.filepath = str(Path(view['prepared'])/'prediction.png')
        bpy.ops.render.render(write_still=True)
    report = {'renderer': 'SPIRULA', 'blender_version': bpy.app.version_string,
              'point_count': len(cloud.data.points), 'relighting': False,
              'view_transform': 'Standard', 'exposure': 0, 'source_saved': False,
              'intrinsics_adapter': 'explicit fixed K; pixel-edge principal point = K center + 0.5'}
    Path(job['render_report']).write_text(json.dumps(report, indent=2))


if __name__ == '__main__':
    render(json.loads(Path(sys.argv[sys.argv.index('--')+1]).read_text()))
