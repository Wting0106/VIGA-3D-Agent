"""Blender worker: Splat Patch conversion, bounded size retries, binary validation."""
import importlib.util
import json
import math
import sys
from pathlib import Path

import bpy
import numpy as np


def convert(job):
    addon = Path(job['splat_patch'])
    spec = importlib.util.spec_from_file_location('gwm_splat_patch', addon / '__init__.py',
                                                 submodule_search_locations=[str(addon)])
    pkg = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = pkg
    spec.loader.exec_module(pkg)
    from gwm_splat_patch import mesh_convert as mc
    from gwm_splat_patch.splats import SplatSet
    from gwm_splat_patch.ply_io import write_splat_ply
    # Blender clears polygon material_index when Mesh.materials.clear() is called.
    # Splat Patch 0.2.2 rebuilds temp-copy slots using clear(), losing multi-material assignments.
    # Preserve evaluated indices in this adapter; leave the external add-on and source Blend untouched.
    original_temp_copy = mc._temp_copy

    def temp_copy_preserving_materials(context, ob):
        evaluated = ob.evaluated_get(context.evaluated_depsgraph_get())
        mesh = evaluated.to_mesh()
        try:
            indices = np.empty(len(mesh.polygons), dtype=np.int32)
            mesh.polygons.foreach_get('material_index', indices)
        finally:
            evaluated.to_mesh_clear()
        temp = original_temp_copy(context, ob)
        if len(temp.data.polygons) != len(indices):
            raise ValueError('Evaluated topology changed while copying material assignments')
        temp.data.polygons.foreach_set('material_index', indices)
        temp.data.update()
        return temp

    mc._temp_copy = temp_copy_preserving_materials
    bpy.ops.wm.open_mainfile(filepath=job['blend'])
    s = bpy.context.scene
    unlit = job.get('appearance_mode') == 'unlit'
    if unlit and s.get('gwm_appearance_mode') != 'unlit':
        raise ValueError('Unlit export requires the actual unlit feedback Blend')
    if abs(s.unit_settings.scale_length - 1) > 1e-8:
        raise ValueError('Conversion requires meter scene units')
    s.render.threads_mode = 'FIXED'
    s.render.threads = job.get('threads', 4)
    objects = []
    for ob in list(s.objects):
        if ob.type not in {'MESH', 'CURVE', 'FONT', 'SURFACE'}:
            continue
        if ob.hide_render or any(c.name == 'Presentation' for c in ob.users_collection):
            ob.hide_render = True
            continue
        if ob.type != 'MESH':
            dg = bpy.context.evaluated_depsgraph_get()
            mesh = bpy.data.meshes.new_from_object(ob.evaluated_get(dg), preserve_all_data_layers=True, depsgraph=dg)
            copy = bpy.data.objects.new(ob.name + '_conversion', mesh)
            s.collection.objects.link(copy)
            copy.matrix_world = ob.matrix_world
            ob.hide_render = True
            ob = copy
        objects.append(ob)
    if not objects:
        raise ValueError('No visible asset meshes')
    sampling = {'spacing_m': job['spacing_m'], 'projected_border_samples': 0,
                'bounded_footprints': 0, 'max_original_sigma_m': 0.0}
    if unlit:
        sys.path.insert(0, str(Path(__file__).resolve().parent))
        from unlit import apply_unlit
        from sampling import install
        install(mc, sampling)
        apply_unlit(objects)
        original_bake = mc._Baker.bake
        def emission_bake(baker, kind, px, py, samples=4, **kwargs):
            return original_bake(baker, 'EMIT' if kind == 'COMBINED' else kind, px, py, samples=samples, **kwargs)
        mc._Baker.bake = emission_bake
    output = Path(job['output'])
    output.mkdir(parents=True, exist_ok=True)
    spacing = job['spacing_m']
    attempts = []
    ply = output / 'asset.ply'
    for attempt in range(job.get('budget_attempts', 3)):
        sampling['spacing_m'] = spacing
        settings = mc.Settings(spacing=spacing, degree=job['sh_degree'], lighting='BAKED',
                               bake_samples=job.get('bake_samples', 64))
        chunks, types, parts = {}, {}, []
        for i, ob in enumerate(objects):
            print(f'Convert attempt {attempt + 1}, part {i + 1}/{len(objects)}: {ob.name}', flush=True)
            rows, info = mc.convert(bpy.context, ob, settings, report=lambda msg: print(msg, flush=True))
            parts.append({'object': ob.name, 'splats': info['splats'], 'bake_resolution': info['res']})
            for key, (dtype, arr) in rows.items():
                chunks.setdefault(key, []).append(arr)
                types[key] = dtype
        rows = {k: [types[k], np.concatenate(v)] for k, v in chunks.items()}
        cloud = SplatSet(len(rows['position'][1]), rows)
        dest = output / f'attempt_{attempt + 1:02d}.ply'
        n = write_splat_ply(str(dest), cloud)
        item = {'attempt': attempt + 1, 'spacing_m': spacing, 'splats': n,
                'bytes': dest.stat().st_size, 'parts': parts, 'file': dest.name}
        attempts.append(item)
        (output / 'budget_attempts.json').write_text(json.dumps(attempts, indent=2))
        if dest.stat().st_size <= job['max_ply_bytes']:
            # Keep attempt artifacts and copy the selected representation, never silently discard failures.
            import shutil
            shutil.copyfile(dest, ply)
            break
        spacing *= max(1.15, math.sqrt(dest.stat().st_size / job['max_ply_bytes']) * 1.05)
    else:
        raise ValueError('budget_quality_conflict: no candidate met the byte budget')
    with ply.open('rb') as f:
        header = b''
        while not header.endswith(b'end_header\n'):
            line = f.readline()
            if not line or len(header) > 65536:
                raise ValueError('Malformed PLY header')
            header += line
    properties = [l.split()[-1] for l in header.decode().splitlines() if l.startswith('property ')]
    width = 17 + 3 * ((job['sh_degree'] + 1) ** 2 - 1)
    if len(properties) != width or ply.stat().st_size != len(header) + n * width * 4 or n <= 0:
        raise ValueError('Invalid Gaussian PLY layout/length')
    values = np.memmap(ply, dtype='<f4', offset=len(header), mode='r', shape=(n, width))
    if not np.isfinite(values).all() or np.max(np.abs(np.linalg.norm(values[:, -4:], axis=1) - 1)) > 1e-4:
        raise ValueError('Non-finite Gaussian values or invalid quaternion')
    scale = np.exp(values[:, [properties.index('scale_' + str(i)) for i in range(3)]])
    if not np.isfinite(scale).all() or np.any(scale <= 0):
        raise ValueError('Invalid Gaussian scale')
    opacity_logits = values[:, properties.index('opacity')]
    opacity = 1 / (1 + np.exp(-np.clip(opacity_logits, -80, 80)))
    if not np.all((opacity > 0) & (opacity <= 1)):
        raise ValueError('Invalid Gaussian opacity')
    rest = [i for i, name in enumerate(properties) if name.startswith('f_rest_')]
    if rest and np.any(values[:, rest] != 0):
        raise ValueError('BAKED mode unexpectedly produced view-dependent SH')
    report = {'lighting': 'UNLIT_EMISSION' if unlit else 'BAKED',
              'bake_pass': 'EMIT' if unlit else 'COMBINED',
              'appearance_mode': 'reference_unlit' if unlit else 'reference_baked', 'sh_degree': job['sh_degree'],
              'splats': n, 'bytes': ply.stat().st_size, 'max_ply_bytes': job['max_ply_bytes'],
              'spacing_m': spacing, 'bake_samples': job.get('bake_samples', 64),
              'center_bounds': [values[:, :3].min(0).tolist(), values[:, :3].max(0).tolist()],
              'bounds_semantics': 'Gaussian center bounds; finite splat support is checked by rendering',
              'finite_values': True, 'normalized_quaternions': True, 'budget_pass': True,
              'attempts': attempts, 'blender_version': bpy.app.version_string,
              'splat_patch': str(addon), 'higher_sh_zero': True,
              'sh_encoding': 'fixed_unlit_dc_with_zero_higher_coefficients' if unlit else 'fixed_baked_dc_with_zero_higher_coefficients',
              'ply_layout': {'format': 'binary_little_endian', 'scalar_type': 'float32',
                             'property_count': width, 'properties': properties}}
    report['adapter_fixes'] = ['preserve evaluated polygon material indices across temp material-slot rebuild']
    if unlit:
        report['sampling_adapter'] = dict(sampling, max_tangent_sigma_m=3 * spacing,
            method='area-weighted surface samples; isotropic tangent sigma <= 0.7x spacing; EMIT UV color lookup',
            actual_max_tangent_sigma_m=.7 * spacing, unwrap_angle_degrees=15)
        report['adapter_fixes'] += ['sample actual triangle area independently of UV distortion', 'use stable 15-degree UV projection groups']
    (output / 'conversion.json').write_text(json.dumps(report, indent=2))
    print('CONVERSION_COMPLETE', n, ply.stat().st_size, flush=True)


if __name__ == '__main__':
    convert(json.loads(Path(sys.argv[sys.argv.index('--') + 1]).read_text()))
