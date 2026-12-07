"""Fixed cameras; rectify references, never fit against the generated silhouette."""
import json
import math
from pathlib import Path

import numpy as np
from PIL import Image


def rigid(value, name):
    a = np.asarray(value, dtype=float)
    if (a.shape != (4, 4) or not np.isfinite(a).all()
            or not np.allclose(a[3], [0, 0, 0, 1], atol=1e-6)
            or not np.allclose(a[:3, :3].T @ a[:3, :3], np.eye(3), atol=1e-4)
            or not np.isclose(np.linalg.det(a[:3, :3]), 1, atol=1e-4)):
        raise ValueError(name + ' must be a finite rigid 4x4 transform (no scale/reflection)')
    return a


def relative_file(root, name):
    p = Path(name)
    if p.is_absolute() or '..' in p.parts:
        raise ValueError('Camera filenames must be relative without parent traversal')
    p = root / p
    if not p.is_file():
        raise ValueError('Missing input: ' + str(p))
    return p.resolve()


def rectified_intrinsics(K, distortion, model, w, h):
    """Keep the native field of view, including peripheral objects, without GT fitting.

    Inverse-distort a dense border sampling, then fit all forward rays in a pinhole
    canvas. A same-K fish-eye rectification would silently crop peripheral objects.
    """
    u = np.r_[np.linspace(0, w-1, 257), np.linspace(0, w-1, 257), np.zeros(257), np.full(257, w-1)]
    v = np.r_[np.zeros(257), np.full(257, h-1), np.linspace(0, h-1, 257), np.linspace(0, h-1, 257)]
    xd, yd = (u-K[0, 2])/K[0, 0], (v-K[1, 2])/K[1, 1]
    k1, k2, k3, k4, k5 = distortion
    if model == 'KANNALA_BRANDT':
        rd = np.hypot(xd, yd)
        theta = rd.copy()
        for _ in range(30):
            t2 = theta**2
            error = theta*(1+k1*t2+k2*t2**2+k3*t2**3+k4*t2**4)-rd
            derivative = 1+3*k1*t2+5*k2*t2**2+7*k3*t2**3+9*k4*t2**4
            if np.any(derivative <= 0):
                raise ValueError('Non-monotonic fish-eye calibration')
            theta -= error/derivative
        if np.max(np.abs(error)) > 1e-7 or np.any(theta < 0) or np.any(theta >= math.pi/2-.001):
            raise ValueError('Native FOV cannot be represented by one forward pinhole canvas')
        factor = np.divide(np.tan(theta), rd, out=np.ones_like(rd), where=rd > 1e-12)
        x, y = xd*factor, yd*factor
    else:
        x, y = xd.copy(), yd.copy()
        for _ in range(30):
            r2 = x*x+y*y
            radial = 1+k1*r2+k2*r2**2+k5*r2**3
            if np.any(np.abs(radial) < 1e-8):
                raise ValueError('Invalid radial distortion')
            x, y = ((xd-2*k3*x*y-k4*(r2+2*x*x))/radial,
                    (yd-k3*(r2+2*y*y)-2*k4*x*y)/radial)
        r2 = x*x+y*y
        radial = 1+k1*r2+k2*r2**2+k5*r2**3
        if (np.max(np.abs(x*radial+2*k3*x*y+k4*(r2+2*x*x)-xd)) > 1e-6
                or np.max(np.abs(y*radial+k3*(r2+2*y*y)+2*k4*x*y-yd)) > 1e-6):
            raise ValueError('Pinhole inverse distortion did not converge')
    if not np.isfinite(x).all() or not np.isfinite(y).all():
        raise ValueError('Invalid rectified border rays')
    scale = min((w-1)/(K[0, 0]*np.ptp(x)), (h-1)/(K[1, 1]*np.ptp(y)))
    fx, fy = K[0, 0]*scale, K[1, 1]*scale
    return np.array([[fx, 0, (w-1)/2-fx*(x.min()+x.max())/2],
                     [0, fy, (h-1)/2-fy*(y.min()+y.max())/2], [0, 0, 1.]])


def load_cameras(path, config, metadata):
    path = Path(path)
    data = json.loads(path.read_text())
    names = data['frame_filenames']
    n = len(names)
    native = 'camera_models' in data
    if data.get('representation') == 'native_full_resolution' and not native:
        raise ValueError('Native cameras require explicit camera_models')
    keys = ['mask_filenames'] + (['camera_models', 'camera_intrinsics', 'camera_to_world', 'obj_to_world']
                               if native else ['normalized_cam_positions', 'cam_dists', 'cam_fovs'])
    if not n or any(len(data.get(k, [])) != n for k in keys):
        raise ValueError('Missing or mismatched per-view camera arrays')
    if native:
        if config.get('camera_axes') != 'opencv':
            raise ValueError('Confirm native camera axes explicitly: camera_axes = "opencv" (+X right,+Y down,+Z forward)')
        transform = config.get('asset_to_box', metadata.get('coordinates', {}).get('asset_to_box_matrix'))
        if transform is None:
            raise ValueError('Native evaluation requires explicit asset_to_box or metadata coordinates')
        transform = rigid(transform, 'asset_to_box')
        convention = data.get('transform_convention', '')
        if 'local coordinates to world' not in convention:
            raise ValueError('Require declared camera_to_world / obj_to_world local-to-world convention')
    elif not config.get('allow_virtual', False):
        raise ValueError('Virtual FOV/look-at cameras are approximate; explicitly set allow_virtual=true to use them')
    elif data.get('not_valid_for_native_images') or data.get('reference_only'):
        raise ValueError('Cropped reference-only cameras cannot be paired with native RGB')
    splits = config.get('splits', ['reference'] * n)
    if len(splits) != n or any(s not in ['reference', 'test'] for s in splits):
        raise ValueError('splits must label every view reference or test; do not infer held-out status')
    ignores = config.get('ignore_masks', [''] * n)
    if len(ignores) != n:
        raise ValueError('ignore_masks must have one entry per camera (empty strings allowed)')
    result = []
    for i, name in enumerate(names):
        rgb = relative_file(path.parent, name)
        mask = relative_file(path.parent, data['mask_filenames'][i])
        with Image.open(rgb) as image:
            w, h = image.size
        with Image.open(mask) as image:
            if image.size != (w, h):
                raise ValueError('RGB/mask size mismatch')
            if not np.any(np.asarray(image.convert('L')) > 127):
                raise ValueError('Empty reference mask at view ' + str(i))
        ignore = str(relative_file(path.parent, ignores[i])) if ignores[i] else None
        if native:
            if 'image_sizes' in data and data['image_sizes'][i] != [w, h]:
                raise ValueError('Image size differs from calibrated image_sizes')
            model = data['camera_models'][i]
            if model not in ['KANNALA_BRANDT', 'PINHOLE']:
                raise ValueError('Unsupported camera model: ' + model)
            intr = np.asarray(data['camera_intrinsics'][i], dtype=float)
            if intr.shape != (9,) or not np.isfinite(intr).all() or np.any(intr[:2] <= 0):
                raise ValueError('Expected fx,fy,cx,cy and five distortion entries')
            K = np.array([[intr[0], 0, intr[2]], [0, intr[1], intr[3]], [0, 0, 1.]])
            pose = np.linalg.inv(rigid(data['obj_to_world'][i], 'obj_to_world') @ transform) @ rigid(data['camera_to_world'][i], 'camera_to_world')
            distortion = intr[4:].tolist()
        else:
            model, distortion = 'PINHOLE', [0.] * 5
            fov, distance = float(data['cam_fovs'][i]), float(data['cam_dists'][i])
            p = np.asarray(data['normalized_cam_positions'][i], dtype=float)
            if (p.shape != (3,) or not np.isfinite(p).all() or abs(np.linalg.norm(p)-1) > .03
                    or not 1 < fov < 175 or not math.isfinite(distance) or distance <= 0):
                raise ValueError('Invalid virtual camera')
            height = float(data['object_lwh'][2])
            aim = np.array([0., 0., height / 2])
            position = aim + np.array([p[1], -p[0], -p[2]]) / np.linalg.norm(p) * distance
            forward = (aim-position) / distance
            right = np.cross(forward, [0, 0, 1.])
            if np.linalg.norm(right) < 1e-6:
                raise ValueError('Virtual look-at direction parallel to up')
            right /= np.linalg.norm(right)
            pose = np.eye(4)
            pose[:3, :3] = np.column_stack([right, np.cross(forward, right), forward])
            pose[:3, 3] = position
            f = w / (2 * math.tan(math.radians(fov) / 2))
            K = np.array([[f, 0, (w-1)/2], [0, f, (h-1)/2], [0, 0, 1.]])
        max_side = config.get('max_side', 0)
        scale = min(1., max_side / max(w, h)) if max_side else 1.
        ow, oh = max(1, round(w*scale)), max(1, round(h*scale))
        rect = rectified_intrinsics(K, distortion, model, w, h) if native else K.copy()
        rect[0, 0] *= ow/w
        rect[1, 1] *= oh/h
        rect[0, 2] = (rect[0, 2]+.5)*ow/w-.5
        rect[1, 2] = (rect[1, 2]+.5)*oh/h-.5
        result.append(dict(index=i, split=splits[i], rgb=str(rgb), mask=str(mask), ignore=ignore,
                           source_size=[w, h], size=[ow, oh], K=rect.tolist(), source_K=K.tolist(),
                           distortion=distortion, camera_model=model, camera_to_asset_cv=pose.tolist(),
                           calibration='native_fixed' if native else 'virtual_approximate',
                           registration='none', source_filename=name))
    return result


def rectification_map(view):
    """Map each rectified output pixel to a distorted source pixel (no GT-dependent fit)."""
    w, h = view['size']
    K, original = np.asarray(view['K']), np.asarray(view['source_K'])
    yy, xx = np.indices((h, w), dtype=float)
    x, y = (xx-K[0, 2])/K[0, 0], (yy-K[1, 2])/K[1, 1]
    k1, k2, k3, k4, k5 = view['distortion']
    if view['camera_model'] == 'KANNALA_BRANDT':
        radius = np.hypot(x, y)
        theta = np.arctan(radius)
        t2 = theta**2
        theta_d = theta * (1 + k1*t2 + k2*t2**2 + k3*t2**3 + k4*t2**4)
        factor = np.divide(theta_d, radius, out=np.ones_like(radius), where=radius > 1e-12)
        xd, yd = x*factor, y*factor
    else:
        # PINHOLE convention: k1,k2,p1,p2,k3.
        r2 = x*x+y*y
        radial = 1+k1*r2+k2*r2*r2+k5*r2**3
        xd = x*radial+2*k3*x*y+k4*(r2+2*x*x)
        yd = y*radial+k3*(r2+2*y*y)+2*k4*x*y
    u, v = xd*original[0, 0]+original[0, 2], yd*original[1, 1]+original[1, 2]
    sw, sh = view['source_size']
    valid = np.isfinite(u) & np.isfinite(v) & (u >= -1e-6) & (v >= -1e-6) & (u <= sw-1+1e-6) & (v <= sh-1+1e-6)
    return u, v, valid


def remap(array, u, v, nearest=False):
    h, w = array.shape[:2]
    u, v = np.clip(u, 0, w-1), np.clip(v, 0, h-1)
    if nearest:
        return array[np.floor(v+.5).astype(int), np.floor(u+.5).astype(int)]
    x, y = np.floor(u).astype(int), np.floor(v).astype(int)
    a, b = u-x, v-y
    if array.ndim == 3:
        a, b = a[..., None], b[..., None]
    return ((1-a)*(1-b)*array[y, x] + a*(1-b)*array[y, np.minimum(x+1, w-1)]
            + (1-a)*b*array[np.minimum(y+1, h-1), x] + a*b*array[np.minimum(y+1, h-1), np.minimum(x+1, w-1)])


def prepare(view, folder):
    folder.mkdir(parents=True)
    # Show the actual condition image too, before masking/cropping/rectification.
    with Image.open(view['rgb']) as image:
        image.convert('RGB').save(folder/'condition.png')
    u, v, valid = rectification_map(view)
    rgb = remap(np.asarray(Image.open(view['rgb']).convert('RGB'), dtype=float), u, v)
    mask = remap(np.asarray(Image.open(view['mask']).convert('L')), u, v, True) > 127
    if view['ignore']:
        ignore = np.asarray(Image.open(view['ignore']).convert('L'))
        if ignore.shape != tuple(reversed(view['source_size'])):
            raise ValueError('Ignore mask must match original RGB dimensions')
        valid &= ~(remap(ignore, u, v, True) > 127)
    for name, value in [('gt', np.uint8(np.clip(np.rint(rgb), 0, 255))),
                        ('mask', mask.astype('uint8')*255), ('valid', valid.astype('uint8')*255)]:
        Image.fromarray(value).save(folder / (name+'.png'))
    return dict(view, prepared=str(folder))
