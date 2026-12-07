"""Independent bpy projection check: unequal fx/fy, off-center principal point, rotated pose.

blender -b --factory-startup --python-exit-code 1 -P projects/gwm_benchmark/blender_checks.py
"""
import sys
from pathlib import Path

import bpy
import numpy as np
from bpy_extras.object_utils import world_to_camera_view
from mathutils import Matrix, Vector

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from projects.gwm_benchmark.blender_worker import set_camera

scene = bpy.context.scene
camera = scene.camera
pose = Matrix.Translation((2, -3, 1)) @ Matrix.Rotation(.37, 4, 'Z') @ Matrix.Rotation(-.2, 4, 'X')
for width, height, fx, fy, cx, cy in [(640, 360, 431., 517., 231., 146.),
                                    (360, 640, 517., 431., 146., 231.),
                                    (512, 512, 330., 330., 255.5, 255.5)]:
    view = dict(size=[width, height], K=[[fx, 0, cx], [0, fy, cy], [0, 0, 1]], camera_to_asset_cv=[list(r) for r in pose])
    set_camera(scene, camera, view)
    for point in [(.1, .2, 2), (-.3, -.1, 3), (0, 0, 1), (.5, -.25, 4)]:
        world = pose @ Vector((*point, 1))
        uv = world_to_camera_view(scene, camera, world.to_3d())
        actual = [uv.x*width-.5, (1-uv.y)*height-.5]
        expected = [fx*point[0]/point[2]+cx, fy*point[1]/point[2]+cy]
        if not np.allclose(actual, expected, atol=1e-3):
            raise AssertionError((view, point, actual, expected))
print('BENCHMARK_CAMERA_CHECKS_PASSED: 12 off-center/non-square/rotated projections')
