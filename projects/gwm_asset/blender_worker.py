"""Background Blender worker. Invoked only by the production orchestrator."""
import json
import math
import sys
from pathlib import Path

import bpy
import numpy as np
from mathutils import Matrix, Vector


def save(path, value):
    Path(path).write_text(json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False) + '\n')


def asset_objects():
    return [o for o in bpy.context.scene.objects if o.type in {'MESH', 'CURVE', 'FONT', 'SURFACE'}
            and not o.hide_render and not any(c.name == 'Presentation' for c in o.users_collection)]


def bounds(objects):
    dg = bpy.context.evaluated_depsgraph_get()
    chunks = []
    for ob in objects:
        ev = ob.evaluated_get(dg)
        mesh = ev.to_mesh()
        try:
            if mesh and len(mesh.vertices):
                coords = np.empty(len(mesh.vertices) * 3, dtype=float)
                mesh.vertices.foreach_get('co', coords)
                mat = np.asarray(ev.matrix_world)
                chunks.append(coords.reshape(-1, 3) @ mat[:3, :3].T + mat[:3, 3])
        finally:
            ev.to_mesh_clear()
    if not chunks:
        raise ValueError('No evaluated asset geometry')
    coords = np.concatenate(chunks)
    if not np.isfinite(coords).all():
        raise ValueError('Non-finite geometry')
    return coords.min(0), coords.max(0)


def setup(job):
    s = bpy.context.scene
    s.unit_settings.system = 'METRIC'
    s.unit_settings.scale_length = 1
    s.render.engine = 'CYCLES'
    s.cycles.device = 'CPU'
    s.cycles.samples = job.get('samples', 16)
    s.cycles.use_denoising = True
    s.render.threads_mode = 'FIXED'
    s.render.threads = job.get('threads', 4)
    s.render.resolution_percentage = 100
    s.render.film_transparent = True
    s.render.image_settings.file_format = 'PNG'
    s.render.image_settings.color_mode = 'RGBA'
    s.view_settings.view_transform = 'Standard'
    s.view_settings.look = 'None'
    s.view_settings.exposure = 0
    s.view_settings.gamma = 1
    presentation = bpy.data.collections.new('Presentation')
    s.collection.children.link(presentation)
    camera = bpy.data.objects.new('ProductionCamera', bpy.data.cameras.new('ProductionCamera'))
    presentation.objects.link(camera)
    s.camera = camera
    camera.data.sensor_width = 36
    camera.data.sensor_fit = 'HORIZONTAL'
    world = bpy.data.worlds.new('Production bake lighting')
    world.use_nodes = True
    world.node_tree.nodes['Background'].inputs['Color'].default_value = (1, 1, 1, 1)
    world.node_tree.nodes['Background'].inputs['Strength'].default_value = .45
    s.world = world
    if job.get('appearance_mode') == 'unlit':
        world.node_tree.nodes['Background'].inputs['Strength'].default_value = 0
        s.cycles.max_bounces = 0
        s['gwm_appearance_mode'] = 'unlit'
        return s
    span = max(job['target_xyz'])
    for name, pos, power, size in [('Key', (-2, -3, 4), 80, 3), ('Fill', (3, 1, 3), 40, 3)]:
        light = bpy.data.lights.new(name, 'AREA')
        light.energy = power * span ** 2
        light.size = size * span
        ob = bpy.data.objects.new(name, light)
        presentation.objects.link(ob)
        ob.location = Vector(pos) * span
        ob.rotation_euler = (Vector((0, 0, job['target_xyz'][2] / 2)) - ob.location).to_track_quat('-Z', 'Y').to_euler()
    return s


def shot(path, position, aim, fov, size):
    s = bpy.context.scene
    camera = s.camera
    camera.location = position
    camera.rotation_euler = (Vector(aim) - camera.location).to_track_quat('-Z', 'Y').to_euler()
    camera.data.lens = 36 / (2 * math.tan(math.radians(fov) / 2))
    camera.data.shift_x = camera.data.shift_y = 0
    s.render.resolution_x, s.render.resolution_y = size
    path.parent.mkdir(parents=True, exist_ok=True)
    s.render.filepath = str(path)
    bpy.ops.render.render(write_still=True)


def views(job, output):
    h = job['target_xyz'][2]
    aim = Vector((0, 0, h / 2))
    camera_reports = []
    camera_file = Path(job['blend']).parent / 'camera_registration.json' if job.get('blend') else None
    registered = json.loads(camera_file.read_text()) if camera_file and camera_file.exists() else None
    for view in job['views']:
        x, y, z = view['position']
        unit = Vector((y, -x, -z)).normalized()
        position = aim + unit * view['distance']
        dest = output / 'aligned' / f"view_{view['index']:02d}.png"
        if registered:
            record = next(r for r in registered if r['index'] == view['index'])
            shot(dest, position, aim, record['fov'], view['size'])
            bpy.context.scene.camera.data.shift_x, bpy.context.scene.camera.data.shift_y = record['shift_xy']
            bpy.context.scene.render.filepath = str(dest)
            bpy.ops.render.render(write_still=True)
        else:
            shot(output / 'nominal' / dest.name, position, aim, view['fov'], view['size'])
            # Render a wider diagnostic view to avoid clipped bounds during registration.
            wide_fov = min(170, view['fov'] * 1.4)
            shot(output / 'registration_probe' / dest.name, position, aim, wide_fov, view['size'])
            probe = bpy.data.images.load(str(output / 'registration_probe' / dest.name), check_existing=False)
            rgba = np.array(probe.pixels[:]).reshape(view['size'][1], view['size'][0], 4)[::-1]
            yy, xx = np.where(rgba[:, :, 3] > .5)
            bpy.data.images.remove(probe)
            if not len(xx):
                raise ValueError('Empty mesh registration render')
            predicted = np.array([xx.min(), yy.min(), xx.max() + 1, yy.max() + 1], dtype=float)
            target_box = np.asarray(view['stats']['bbox_xyxy'], dtype=float)
            extent = predicted[2:] - predicted[:2]
            desired = target_box[2:] - target_box[:2]
            ratio = float(extent @ desired / (extent @ extent))
            camera = bpy.context.scene.camera
            nominal_lens = 36 / (2 * math.tan(math.radians(view['fov']) / 2))
            camera.data.lens = max(.65 * nominal_lens, min(1.35 * nominal_lens, camera.data.lens * ratio))
            applied = camera.data.lens / (36 / (2 * math.tan(math.radians(wide_fov) / 2)))
            center = np.asarray(view['size']) / 2
            projected_center = center + ((predicted[:2] + predicted[2:]) / 2 - center) * applied
            target_center = (target_box[:2] + target_box[2:]) / 2
            shift = (projected_center - target_center) / view['size'][0]
            camera.data.shift_x = float(np.clip(shift[0], -.2, .2))
            camera.data.shift_y = float(np.clip(-shift[1], -.2, .2))
            record = {'index': view['index'], 'nominal_fov': view['fov'],
                      'fov': math.degrees(2 * math.atan(36 / (2 * camera.data.lens))),
                      'shift_xy': [camera.data.shift_x, camera.data.shift_y],
                      'lens_ratio_to_input': camera.data.lens / nominal_lens,
                      'method': 'bounded bbox image registration; no mesh scaling or pose fitting'}
            bpy.context.scene.render.filepath = str(dest)
            bpy.ops.render.render(write_still=True)
        camera_reports.append(record)
    save(output / 'camera_registration.json', camera_reports)
    span = max(job['target_xyz'])
    for name, unit in [('front', (0, -2.5, .8)), ('side', (2.5, 0, .8)),
                       ('back', (0, 2.5, .8)), ('oblique', (1.8, -1.8, 1.1))]:
        shot(output / 'previews' / (name + '.png'), aim + Vector(unit) * span, aim, 38, (512, 512))


def turntable(job, output):
    aim = Vector((0, 0, job['target_xyz'][2] / 2))
    span = max(job['target_xyz'])
    s = bpy.context.scene
    if s.render.engine == 'CYCLES':
        s.cycles.samples = 8
    for i in range(job.get('turntable_frames', 36)):
        a = -math.pi / 2 + math.tau * i / job.get('turntable_frames', 36)
        shot(output / f'{i:04d}.png', aim + span * Vector((2.5 * math.cos(a), 2.5 * math.sin(a), .8)),
             aim, 38, (512, 512))


def build(job):
    bpy.ops.object.select_all(action='SELECT')
    bpy.ops.object.delete(use_global=False)
    namespace = {'__name__': 'gwm_generated_geometry'}
    code = Path(job['code']).read_text()
    exec(compile(code, job['code'], 'exec'), namespace)
    namespace['build_asset'](tuple(job['target_xyz']))
    if any(o.type in {'LIGHT', 'CAMERA'} for o in bpy.context.scene.objects):
        raise ValueError('Generator added lighting/cameras instead of asset-only geometry')
    objects = asset_objects()
    bpy.context.view_layer.update()
    lo, hi = bounds(objects)
    # Translation only. Do not rescale the generated assembly.
    delta = Vector((-(lo[0] + hi[0]) / 2, -(lo[1] + hi[1]) / 2, -lo[2]))
    for ob in objects:
        if ob.parent is None:
            ob.location += delta
    for ob in bpy.context.scene.objects:
        if ob.type == 'EMPTY' and ob.parent is None:
            ob.location += delta
    bpy.context.view_layer.update()
    lo, hi = bounds(objects)
    target = np.asarray(job['target_xyz'])
    size = hi - lo
    tolerance = np.maximum(target * job.get('dimension_relative_tolerance', .03),
                           job.get('dimension_absolute_tolerance_m', .005))
    measured = {'mesh_xyz': size.tolist(), 'bounds': [lo.tolist(), hi.tolist()],
                'relative_error_xyz': (np.abs(size - target) / target).tolist(),
                'tolerance_xyz_m': tolerance.tolist(),
                'dimension_pass': bool(np.all(np.abs(size - target) <= tolerance)),
                'anchor_pass': bool(abs(lo[2]) < .00001), 'objects': [o.name for o in objects],
                'assembly_rescaled': False}
    output = Path(job['output'])
    output.mkdir(parents=True, exist_ok=True)
    save(output / 'measurements.json', measured)
    if job.get('appearance_mode') == 'unlit':
        sys.path.insert(0, str(Path(__file__).resolve().parent))
        from unlit import apply_unlit
        measured['unlit_materials'] = apply_unlit(objects)
        save(output / 'measurements.json', measured)
    setup(job)
    for image in bpy.data.images:
        if image.source == 'FILE' and not image.packed_file:
            image.pack()
    bpy.context.preferences.filepaths.save_version = 0
    bpy.ops.wm.save_as_mainfile(filepath=str(output / 'asset.blend'))
    views(job, output)


def load_spirula(job):
    if job.get('spirula_path'):
        sys.path.insert(0, job['spirula_path'])
    import spirula_render
    spirula_render.register()


def render_ply(job):
    load_spirula(job)
    bpy.ops.wm.open_mainfile(filepath=job['blend'])
    s = bpy.context.scene
    for ob in list(s.objects):
        if ob.type != 'CAMERA':
            bpy.data.objects.remove(ob, do_unlink=True)
    bpy.ops.wm.ply_import(filepath=job['ply'])
    cloud = bpy.context.object
    if cloud.type != 'POINTCLOUD' or not cloud.data.attributes.get('radiance:base'):
        raise ValueError('PLY import did not produce a Gaussian point cloud')
    s.render.engine = 'SPIRULA'
    s.spirula.use_relight = False
    s.view_settings.view_transform = 'Standard'
    s.view_settings.look = 'None'
    s.view_settings.exposure = 0
    s.view_settings.gamma = 1
    output = Path(job['output'])
    views(job, output)
    turntable(job, output / 'turntable')
    save(output / 'reimport.json', {'type': cloud.type, 'points': len(cloud.data.points),
                                   'renderer': 'Spirula', 'relighting': False})


def insert(job):
    load_spirula(job)
    bpy.ops.wm.open_mainfile(filepath=job['scene'])
    s = bpy.context.scene
    if s.camera is None:
        raise ValueError('Target scene must provide a camera for insertion review')
    s.render.engine = 'SPIRULA'
    s.spirula.use_relight = False
    output = Path(job['output'])
    output.mkdir(parents=True, exist_ok=True)
    s.render.resolution_percentage = 50
    s.render.filepath = str(output / 'before.png')
    bpy.ops.render.render(write_still=True)
    bpy.ops.wm.ply_import(filepath=job['ply'])
    ob = bpy.context.object
    ob.matrix_world = Matrix(job['asset_to_world'])
    s.render.filepath = str(output / 'after.png')
    bpy.ops.render.render(write_still=True)
    bpy.ops.wm.save_as_mainfile(filepath=str(output / 'insertion.blend'))


if __name__ == '__main__':
    job = json.loads(Path(sys.argv[sys.argv.index('--') + 1]).read_text())
    mode = job['mode']
    if mode == 'build':
        build(job)
    elif mode == 'ply':
        render_ply(job)
    elif mode == 'insert':
        insert(job)
    elif mode == 'turntable':
        bpy.ops.wm.open_mainfile(filepath=job['blend'])
        turntable(job, Path(job['output']))
    else:
        raise ValueError('Unknown Blender worker mode')
