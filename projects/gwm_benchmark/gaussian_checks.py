"""Validate the actual Spirula rasterizer's half-pixel convention, not just bpy.

blender -b --factory-startup --python-exit-code 1 -P this.py -- /parent/of/spirula_render
"""
import sys
import numpy as np

sys.path.insert(0, sys.argv[sys.argv.index('--')+1])
from spirula_render import native

mean = np.array([[.1, -.08, 2]], dtype=np.float32)
native.set_splats(mean, np.array([[1, 0, 0, 0]], dtype=np.float32),
                  np.full((1, 3), np.log(.018), dtype=np.float32),
                  np.array([5], dtype=np.float32), np.zeros((1, 3), dtype=np.float32), None, 0)
fx, fy, cx, cy = 220., 230., 72.4, 97.6
_, alpha, _ = native.render(np.eye(4), fx, fy, cx+.5, cy+.5, 320, 200)
y, x = np.indices(alpha.shape)
center = np.array([(alpha*x).sum(), (alpha*y).sum()])/alpha.sum()
expected = np.array([fx*.1/2+cx, fy*(-.08)/2+cy])
if not np.allclose(center, expected, atol=.02):
    raise AssertionError((center, expected))
print('GAUSSIAN_PROJECTION_CHECK_PASSED', center, expected)
