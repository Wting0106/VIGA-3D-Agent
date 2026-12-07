"""Real bpy regression: evaluated modifiers, dimensions and no forced scaling.

blender -b --factory-startup --python-exit-code 1 -P projects/gwm_asset/blender_checks.py
This creates disposable geometry fixtures in a temporary directory, not production assets.
"""
import json
import sys
import tempfile
from pathlib import Path

import bpy
import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from projects.gwm_asset import blender_worker as worker


with tempfile.TemporaryDirectory() as tmp:
    folder = Path(tmp)
    code = folder / 'geometry.py'
    code.write_text('''import bpy
def build_asset(target_xyz):
    bpy.ops.mesh.primitive_cube_add(size=1, location=(2,3,4))
    ob = bpy.context.object
    ob.dimensions = (0.4, 0.8, 1.2)
    bpy.ops.object.transform_apply(location=False, rotation=False, scale=True)
    mod = ob.modifiers.new('Evaluated array', 'ARRAY')
    mod.count = 2
    mod.relative_offset_displace = (1,0,0)
''')
    # Suppress rendering only; use real build, scene setup, evaluated measurement and Blend saving.
    worker.views = lambda job, output: None
    worker.build({'target_xyz': [.4, .8, 1.2], 'views': [], 'code': str(code), 'output': str(folder)})
    result = json.loads((folder / 'measurements.json').read_text())
    if not np.allclose(result['mesh_xyz'], [.8, .8, 1.2], atol=1e-6):
        raise AssertionError('Evaluated array modifier was not included in dimensions')
    if result['dimension_pass'] or result['assembly_rescaled'] or not result['anchor_pass']:
        raise AssertionError('Oversized model was silently scaled or incorrectly passed')
    bpy.ops.wm.open_mainfile(filepath=str(folder / 'asset.blend'))
    lo, hi = worker.bounds(worker.asset_objects())
    if not np.allclose(hi - lo, [.8, .8, 1.2], atol=1e-6) or abs(lo[2]) > 1e-6:
        raise AssertionError('Saved Blend no longer preserves measured size/anchor')
print('BLENDER_CHECKS_PASSED: evaluated modifiers, no forced scaling, bottom anchor, saved Blend round trip')
