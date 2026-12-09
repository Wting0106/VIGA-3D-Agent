"""Real Blender test: texture graph, light independence and SH3 emission colors.

blender -b --factory-startup --python-exit-code 1 -P this.py -- /path/to/gs_patch
"""
import json
import sys
import tempfile
from pathlib import Path

import bpy
import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from projects.gwm_asset import blender_worker as worker
from projects.gwm_asset.convert import convert
from projects.gwm_asset.unlit import apply_unlit


addon = sys.argv[sys.argv.index('--') + 1]
with tempfile.TemporaryDirectory() as tmp:
    root = Path(tmp)
    bpy.ops.object.select_all(action='SELECT')
    bpy.ops.object.delete(use_global=False)
    bpy.ops.mesh.primitive_cube_add(size=.3, location=(0, 0, .15))
    cube = bpy.context.object
    colors = np.array([[.25, .05, .02], [.03, .3, .06]])
    for i, color in enumerate(colors):
        mat = bpy.data.materials.new('Texture' if i == 0 else 'Constant')
        mat.use_nodes = True
        bsdf = mat.node_tree.nodes.get('Principled BSDF')
        if i == 0:
            image = bpy.data.images.new('Packed linear texture', width=2, height=2)
            image.colorspace_settings.name = 'Non-Color'
            image.pixels[:] = (list(color) + [1]) * 4
            image.pack()
            texture = mat.node_tree.nodes.new('ShaderNodeTexImage')
            texture.image = image
            mat.node_tree.links.new(texture.outputs['Color'], bsdf.inputs['Base Color'])
        else:
            bsdf.inputs['Base Color'].default_value = (*color, 1)
        cube.data.materials.append(mat)
    for polygon in cube.data.polygons:
        polygon.material_index = polygon.index % 2
    apply_unlit([cube])
    job = {'target_xyz': [.3, .3, .3], 'appearance_mode': 'unlit', 'samples': 4, 'threads': 2}
    scene = worker.setup(job)
    assert not any(ob.type == 'LIGHT' for ob in scene.objects)
    worker.shot(root / 'dark.png', (1, -1, .8), (0, 0, .15), 40, (64, 64))
    image = bpy.data.images.load(str(root / 'dark.png'))
    dark = np.array(image.pixels[:])
    bpy.data.images.remove(image)
    scene.world.node_tree.nodes['Background'].inputs['Strength'].default_value = 1000
    worker.shot(root / 'bright.png', (1, -1, .8), (0, 0, .15), 40, (64, 64))
    image = bpy.data.images.load(str(root / 'bright.png'))
    assert np.max(np.abs(dark - np.array(image.pixels[:]))) < 1e-6
    bpy.data.images.remove(image)
    scene.world.node_tree.nodes['Background'].inputs['Strength'].default_value = 0
    bpy.ops.wm.save_as_mainfile(filepath=str(root / 'asset.blend'))
    convert({'blend': str(root / 'asset.blend'), 'output': str(root / 'converted'),
             'splat_patch': addon, 'sh_degree': 3, 'spacing_m': .02,
             'max_ply_bytes': 2_000_000, 'bake_samples': 4, 'threads': 2,
             'appearance_mode': 'unlit'})
    ply = root / 'converted/asset.ply'
    with ply.open('rb') as f:
        head = b''
        while not head.endswith(b'end_header\n'):
            head += f.readline()
    report = json.loads((root / 'converted/conversion.json').read_text())
    assert report['bake_pass'] == 'EMIT' and report['sh_degree'] == 3
    values = np.memmap(ply, dtype='<f4', mode='r', offset=len(head), shape=(report['splats'], 62))
    actual = values[:, 6:9] * .28209479177387814 + .5
    expected = np.where(colors <= .0031308, 12.92 * colors, 1.055 * colors ** (1 / 2.4) - .055)
    counts = [int((np.max(np.abs(actual - color), axis=1) < .015).sum()) for color in expected]
    assert min(counts) > 100, (counts, expected, actual[:5])
    assert np.all(values[:, 9:54] == 0)
    print('UNLIT_CHECKS_PASSED', {'light_independent': True, 'packed_texture_preserved': True,
                                   'sh3': True, 'linear_to_srgb_once': True, 'matched_color_counts': counts})
