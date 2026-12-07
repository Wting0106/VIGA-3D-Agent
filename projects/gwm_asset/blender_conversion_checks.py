"""End-to-end multi-material bake regression with actual Gaussian PLY colors.

blender -b --factory-startup --python-exit-code 1 -P this.py -- /path/to/gs_patch
"""
import json
import sys
import tempfile
from pathlib import Path

import bpy
import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from projects.gwm_asset.convert import convert

addon = sys.argv[sys.argv.index('--') + 1]
with tempfile.TemporaryDirectory() as tmp:
    root = Path(tmp)
    bpy.ops.object.select_all(action='SELECT')
    bpy.ops.object.delete(use_global=False)
    bpy.ops.mesh.primitive_cube_add(size=.3)
    ob = bpy.context.object
    for name, color in [('Red', (1, 0, 0, 1)), ('Green', (0, 1, 0, 1))]:
        m = bpy.data.materials.new(name)
        m.use_nodes = True
        nodes = m.node_tree.nodes
        nodes.clear()
        emission = nodes.new('ShaderNodeEmission')
        emission.inputs['Color'].default_value = color
        output = nodes.new('ShaderNodeOutputMaterial')
        m.node_tree.links.new(emission.outputs[0], output.inputs['Surface'])
        ob.data.materials.append(m)
    for polygon in ob.data.polygons:
        polygon.material_index = polygon.index % 2
    bpy.ops.wm.save_as_mainfile(filepath=str(root / 'asset.blend'))
    convert({'blend': str(root / 'asset.blend'), 'output': str(root / 'converted'),
             'splat_patch': addon, 'sh_degree': 0, 'spacing_m': .02,
             'max_ply_bytes': 1_000_000, 'bake_samples': 2, 'threads': 2})
    ply = root / 'converted/asset.ply'
    with ply.open('rb') as f:
        head = b''
        while not head.endswith(b'end_header\n'):
            head += f.readline()
    report = json.loads((root / 'converted/conversion.json').read_text())
    points = np.memmap(ply, dtype='<f4', mode='r', offset=len(head), shape=(report['splats'], 17))
    colors = points[:, 6:9] * .28209479177387814 + .5
    red = int(((colors[:, 0] > .9) & (colors[:, 1] < .1)).sum())
    green = int(((colors[:, 1] > .9) & (colors[:, 0] < .1)).sum())
    if min(red, green) < 100:
        raise AssertionError(f'Multi-material color lost during actual Cycles bake: red={red}, green={green}')
    print('MULTIMATERIAL_CONVERSION_CHECK_PASSED', {'red_splats': red, 'green_splats': green}, flush=True)
