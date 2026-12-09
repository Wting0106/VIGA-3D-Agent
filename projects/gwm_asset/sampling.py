"""Sample actual triangle area, independently of distortion in the color-bake UV map.

Conservative UV extrapolation and skinny projection groups can create detached,
very long Gaussians. The unlit adapter uses surface barycentrics and isotropic
physical footprints, keeping UVs only for looking up the EMIT-baked colors.
"""
import math

import numpy as np


def install(mc, state):

    if hasattr(mc, '_bake_uvs'):
        unwrap = mc._bake_uvs

        def bounded_unwrap(context, tmp, spacing):
            import bpy
            resolution = unwrap(context, tmp, spacing)
            # Broad projection groups collapse near-edge-on curved side faces.
            # A tighter normal-angle grouping preserves their physical texel scale.
            with context.temp_override(active_object=tmp, object=tmp, selected_objects=[tmp],
                                       selected_editable_objects=[tmp]):
                bpy.ops.object.mode_set(mode='EDIT')
                bpy.ops.mesh.select_all(action='SELECT')
                bpy.ops.uv.smart_project(angle_limit=math.radians(15),
                    island_margin=min(.05, 4 / resolution), area_weight=0.,
                    correct_aspect=True, scale_to_bounds=False)
                bpy.ops.object.mode_set(mode='OBJECT')
            mesh = tmp.data
            mesh.calc_loop_triangles()
            n = len(mesh.loop_triangles)
            loops = np.empty(n * 3, np.int32)
            vertices = np.empty(n * 3, np.int32)
            mesh.loop_triangles.foreach_get('loops', loops)
            mesh.loop_triangles.foreach_get('vertices', vertices)
            coords = np.empty(len(mesh.vertices) * 3, np.float32)
            mesh.vertices.foreach_get('co', coords)
            points = mc._to_world(np.array(tmp.matrix_world), pts=coords.reshape(-1, 3))[vertices].reshape(-1, 3, 3)
            area = .5 * np.linalg.norm(np.cross(points[:, 1] - points[:, 0], points[:, 2] - points[:, 0]), axis=1).sum()
            uv = np.empty(len(mesh.loops) * 2, np.float32)
            mesh.uv_layers['_gsp_bake'].data.foreach_get('uv', uv)
            triangles = uv.reshape(-1, 2)[loops].reshape(-1, 3, 2)
            a, b = triangles[:, 1] - triangles[:, 0], triangles[:, 2] - triangles[:, 0]
            uv_area = .5 * np.abs(a[:, 0] * b[:, 1] - a[:, 1] * b[:, 0]).sum()
            resolution = max(16, int(math.ceil(math.sqrt(area / max(uv_area, 1e-9)) / spacing)))
            if resolution > mc.MAX_RES:
                raise ValueError('Stable UV unwrap exceeds maximum bake resolution')
            return resolution

        mc._bake_uvs = bounded_unwrap

    def bounded_geometry(tmp, resolution):
        mesh = tmp.data
        mesh.calc_loop_triangles()
        n = len(mesh.loop_triangles)
        vertex_ids = np.empty(n * 3, np.int32)
        loop_ids = np.empty(n * 3, np.int32)
        mesh.loop_triangles.foreach_get('vertices', vertex_ids)
        mesh.loop_triangles.foreach_get('loops', loop_ids)
        coords = np.empty(len(mesh.vertices) * 3, np.float32)
        mesh.vertices.foreach_get('co', coords)
        world = mc._to_world(np.array(tmp.matrix_world), pts=coords.reshape(-1, 3))
        points = world[vertex_ids].reshape(-1, 3, 3)
        uv = np.empty(len(mesh.loops) * 2, np.float32)
        mesh.uv_layers['_gsp_bake'].data.foreach_get('uv', uv)
        triangles_uv = uv.reshape(-1, 2)[loop_ids].reshape(-1, 3, 2)
        tri, bary, frame, scale = surface_samples(points, state['spacing_m'])
        if len(tri) > mc.MAX_SPLATS:
            raise ValueError('Surface samples exceed converter point limit')
        pos = np.einsum('sk,skc->sc', bary, points[tri])
        coords_uv = np.einsum('sk,skc->sc', bary, triangles_uv[tri])
        texel = np.clip(np.floor(coords_uv * resolution).astype(int), 0, resolution - 1)
        _, uv_scale = mc.mesh_sh.triangle_frames(points, triangles_uv * resolution)
        state['max_original_sigma_m'] = max(state['max_original_sigma_m'], float(uv_scale.max()))
        state['bounded_footprints'] += int((uv_scale[:, :2].max(1) > 3 * state['spacing_m']).sum())
        return pos, frame[:, :, 2], frame, scale, texel[:, 0], texel[:, 1]

    mc._geometry = bounded_geometry


def surface_samples(points, spacing):
    """Sample actual triangles independently of UV distortion, with thin isotropic footprints."""
    edge1, edge2 = points[:, 1] - points[:, 0], points[:, 2] - points[:, 0]
    cross = np.cross(edge1, edge2)
    area2 = np.linalg.norm(cross, axis=1)
    valid = area2 > 1e-16
    count = np.where(valid, np.maximum(1, np.ceil(area2 / spacing ** 2)), 0).astype(np.int64)
    tri = np.repeat(np.arange(len(points)), count)
    if not len(tri):
        raise ValueError('No nondegenerate triangles for surface sampling')
    random = np.random.default_rng(20261210).random((len(tri), 2))
    root = np.sqrt(random[:, 0])
    bary = np.stack([1 - root, root * (1 - random[:, 1]), root * random[:, 1]], axis=1)
    u = edge1 / np.maximum(np.linalg.norm(edge1, axis=1, keepdims=True), 1e-20)
    normal = cross / np.maximum(area2[:, None], 1e-20)
    v = np.cross(normal, u)
    frame = np.stack([u, v, normal], axis=2)[tri]
    sigma = .7 * np.minimum(spacing, np.sqrt(area2[tri]))
    scale = np.stack([sigma, sigma, .02 * sigma], axis=1)
    return tri, bary, frame, scale
