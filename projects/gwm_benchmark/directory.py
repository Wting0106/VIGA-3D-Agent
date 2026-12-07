"""Evaluate latest completed VIGA assets, preserving unscorable/incomplete inventory.

Legacy diagnostics are explicit and never masquerade as generation-hash verified
cases. No model, camera, mask or color fitting is performed.
"""
import argparse
import csv
import html
import json
import shutil
import subprocess
from pathlib import Path

from PIL import Image

from .__main__ import HERE, digest, evaluate, save, write_report
from .cameras import load_cameras, prepare
from .metrics import CORE_METRICS, LPIPS, evaluate_view, summarize

KEYS = [k for k, _, _ in CORE_METRICS if k != 'ed_r']


def read(path):
    return json.loads(Path(path).read_text())


def inventory(root):
    """Exclude all_instance collection duplicates; one latest completed run per instance."""
    rows = []
    for instance in sorted(root.iterdir()):
        if not instance.is_dir() or instance.name == 'all_instance' or instance.name.startswith('batch-'):
            continue
        runs = sorted(p for p in instance.iterdir() if p.is_dir() and
                      ((p/'final').is_dir() or (p/'run.json').is_file()))
        completed = [p for p in runs if any((p/'final').glob('*.ply')) or (p/'final/asset.glb').is_file()]
        if not runs:
            continue
        run = completed[-1] if completed else runs[-1]
        row = dict(instance=instance.name, run=str(run), status='pending' if completed else 'no_final_asset')
        row['newer_incomplete_runs'] = [str(p) for p in runs if p > run]
        rows.append(row)
    return rows


def strict_metadata(run):
    for name in ['metadata.json', 'metadata_raw.json']:
        path = run/'final'/name
        if path.is_file():
            data = read(path)
            if isinstance(data.get('source'), dict) and data['source'].get('camera_sha256'):
                return path, data
    return None, None


def selected_reference_report(destination, report, indices):
    """Keep all-condition evidence, but make the main report match the requested reference set."""
    subset = [r for r in report['per_view'] if r['index'] in indices]
    if len(subset) != len(set(indices)) or not subset:
        raise ValueError('Selected reference view indices are missing or empty')
    if len(subset) == len(report['per_view']):
        return report, subset
    selected = dict(report, per_view=subset, summary=summarize(subset),
                    reference_selection=dict(indices=indices, all_conditions_report='all_conditions.html'))
    selected['limitations'] = report['limitations']+[
        'Main report includes generation-selected reference views only; all supplied conditions preserved in all_conditions.html.']
    for name in ['report.html', 'report.json', 'per_view.csv']:
        suffix = Path(name).suffix
        (destination/name).rename(destination/('all_conditions'+suffix))
    write_report(destination, selected)
    return selected, subset


def legacy_evaluate(run, output, workspace, root, network, blender, spirula):
    """Render nominal cameras only where retained reference bytes and camera arrays agree."""
    if not (run/'run.json').is_file():
        raise ValueError('No recorded reference camera and masks for this final run')
    recorded = read(run/'run.json')
    if not recorded.get('source') or not recorded.get('normalized_cam_positions'):
        raise ValueError('No recorded generation camera/source for this legacy asset')
    source = Path(recorded['source'])
    source = source if source.is_absolute() else workspace/source
    camera = source/'camera.json'
    camera_data = read(camera)
    for key in ['frame_filenames', 'mask_filenames', 'normalized_cam_positions', 'cam_dists', 'cam_fovs', 'object_lwh']:
        if recorded.get(key) != camera_data.get(key):
            raise ValueError('Legacy run and source camera disagree: '+key)
    for name in camera_data['frame_filenames']+camera_data['mask_filenames']:
        retained = run/'output/reference'/name
        if not retained.is_file() or digest(retained) != digest(source/name):
            raise ValueError('Legacy reference is missing or differs from recorded source: '+name)
    plys = sorted((run/'final').glob('*.ply'))
    if plys:
        ply = plys[0]
    else:
        ply = root/'all_instance/3dgs_ply'/f'{run.parent.name}.ply'
        raw = root/'all_instance/metadata'/run.parent.name/'metadata_raw.json'
        if not ply.is_file() or not raw.is_file():
            raise ValueError('No final Gaussian PLY')
        migrated = read(raw)
        collection_run = (raw.parent/migrated['source']['source_run']).resolve()
        if collection_run != run.resolve():
            raise ValueError('Collection PLY is not tied to the selected final run')
        matches = [v for k,v in migrated['files'].items() if k.endswith('.ply')]
        if len(matches) != 1 or matches[0]['sha256'] != digest(ply):
            raise ValueError('Collection PLY checksum mismatch')
    bake_path = run/'final/asset_3dgs.json'
    bake = read(bake_path) if bake_path.is_file() else {}
    bake_status = 'legacy_bake_record' if str(bake.get('lighting', '')).startswith('BAKED') else 'not_recorded'
    if bake and bake_status != 'legacy_bake_record':
        raise ValueError('Legacy PLY bake record does not declare baked appearance')
    output.mkdir(parents=True, exist_ok=False)
    snapshot = output/'source'
    snapshot.mkdir()
    for p in HERE.glob('*.py'):
        shutil.copy2(p, snapshot/p.name)
    inputs = [camera, run/'run.json', ply]
    inputs += [source/name for name in camera_data['frame_filenames']+camera_data['mask_filenames']]
    inputs += [run/'output/reference'/name for name in camera_data['frame_filenames']+camera_data['mask_filenames']]
    if bake_path.is_file(): inputs.append(bake_path)
    hashes = {str(p):digest(p) for p in inputs}
    save(output/'input_hashes.json', hashes)
    views = load_cameras(camera, {'allow_virtual':True, 'max_side':0}, {})
    for v in views:
        v['calibration'] = 'legacy_nominal_virtual_coordinate_mapping_unverified'
    prepared = [prepare(v, output/'views'/f'{v["index"]:03d}') for v in views]
    job = dict(ply=str(ply), spirula_path=spirula, views=prepared, render_report=str(output/'render_report.json'))
    save(output/'render_job.json', job)
    with (output/'render.log').open('w') as stream:
        process = subprocess.run([blender,'-b','--factory-startup','--python-exit-code','1',
                                  '-P',str(snapshot/'blender_worker.py'),'--',str(output/'render_job.json')],
                                 stdout=stream, stderr=subprocess.STDOUT, timeout=1800)
    log = (output/'render.log').read_text(errors='replace')
    if process.returncode or any(s in log for s in ['vkCreateInstance failed','GPU allocation failed','out of GPU memory']):
        raise RuntimeError('Actual Gaussian renderer failed; see render.log')
    options = dict(background=[.5,.5,.5], alpha_threshold=.5, crop_padding=.1, boundary_radius=2)
    records = [evaluate_view(v, Path(v['prepared'])/'prediction.png', options, network) for v in prepared]
    if any(digest(p) != h for p,h in hashes.items()):
        raise RuntimeError('Input changed during evaluation')
    report = dict(protocol='gwm-benchmark-1.2-legacy-diagnostic',status='measured',input_profile='cropped',
        input_provenance=dict(verified=False, retained_rgb_mask_match=True, run_camera_arrays_match=True,
                              generation_time_hashes_available=False, bake_provenance=bake_status,
                              ply=str(ply), camera=str(camera)), camera_status=views[0]['calibration'],
        appearance='actual_gaussian_ply_no_relighting', metric_options=options,lpips=network.versions,
        ed_r=dict(status='not_requested'),metric_completeness='five_requested_metrics_measured',
        summary=summarize(records), per_view=records, acceptance=dict(status='not_configured'),
        renderer=read(output/'render_report.json'), inputs_unchanged=True,
        limitations=['Legacy diagnostic only: no generation-time camera/RGB/mask hash manifest.',
                     'Retained reference bytes and recorded run camera arrays match current source.',
                     'Nominal mapping (x,y,z)->(y,-x,-z); historical generation coordinate correspondence is NOT verified.',
                     'No per-asset pose, scale, exposure or mask fitting; scores mix model and projection errors.',
                     'No explicit occluder ignore masks. Visible-mask errors include unknown/occluded regions.',
                     'Bake provenance: '+bake_status, 'No independent test views or GT 3D geometry.'])
    write_report(output, report)
    return report


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--root', required=True)
    parser.add_argument('--output', required=True)
    parser.add_argument('--include-legacy-diagnostics', action='store_true')
    parser.add_argument('--blender',default='/Applications/Blender.app/Contents/MacOS/Blender')
    parser.add_argument('--spirula-path',required=True)
    args=parser.parse_args()
    root=Path(args.root).resolve(); output=Path(args.output).resolve(); workspace=root.parents[1]
    if output == root or root in output.parents or output in root.parents:
        raise ValueError('Output must be separate from the source VIGA tree')
    output.mkdir(parents=True,exist_ok=False)
    rows=inventory(root)
    save(output/'inventory.json',rows)
    network=None
    for row in rows:
        if row['status'] != 'pending': continue
        run=Path(row['run']); destination=output/row['instance']
        try:
            path,metadata=strict_metadata(run)
            if path:
                ply=next((run/'final').glob('*.ply'))
                config=output/(row['instance']+'.toml')
                fields=dict(profile='auto',lighting='BAKED',metadata=str(path),baked_ply=str(ply),
                            blender=args.blender,spirula_path=args.spirula_path,
                            lpips_cache=str(HERE.parents[1]/'.benchmark-cache'),max_side=0)
                config.write_text('\n'.join(k+' = '+json.dumps(v) for k,v in fields.items())+'\n')
                report=evaluate(config,destination,skip_ed_r=True)
                selected=metadata['source'].get('selected_views')
                if not selected: raise ValueError('No generation-selected reference view indices')
                all_indices=[r['index'] for r in report['per_view']]
                report,subset=selected_reference_report(destination, report, selected)
                row['excluded_condition_indices']=[i for i in all_indices if i not in selected]
                row['evaluation_basis']='generation_hash_verified_nominal_camera'
            elif args.include_legacy_diagnostics:
                if network is None: network=LPIPS(HERE.parents[1]/'.benchmark-cache')
                report=legacy_evaluate(run,destination,workspace,root,network,args.blender,args.spirula_path)
                subset=report['per_view']
                row['evaluation_basis']='legacy_nominal_camera_diagnostic_only'
            else:
                raise ValueError('Missing generation provenance; explicit legacy diagnostics required')
            selected_summary=summarize(subset)['reference']
            row.update(status='measured',reference_views=len(subset),
                       reference_indices=[r['index'] for r in subset],
                       excluded_condition_indices=row.get('excluded_condition_indices', []),
                       camera_status=report['camera_status'],report=str(destination/'report.html'))
            for key in KEYS:
                item=selected_summary['metrics'][key]
                row[key]=item.get('mean')
                row[key+'_worst']=item.get('worst')
            save(destination/'selected_reference_summary.json',dict(selection=row['reference_indices'],summary=selected_summary))
        except Exception as exc:
            row.update(status='failed' if destination.exists() else 'not_evaluable',reason=str(exc))
            if destination.exists():save(destination/'directory_failure.json',dict(error=str(exc)))
        save(output/'summary.json',rows)
        print(json.dumps(row,ensure_ascii=False),flush=True)
    fields=['instance','status','evaluation_basis','reference_views',*KEYS,*[k+'_worst' for k in KEYS],
            'camera_status','reason','report','run','reference_indices','excluded_condition_indices','newer_incomplete_runs']
    with (output/'summary.csv').open('w',newline='') as stream:
        writer=csv.DictWriter(stream,fieldnames=fields);writer.writeheader();writer.writerows(rows)
    headers=''.join('<th>'+label+'</th>' for key,label,_ in CORE_METRICS if key in KEYS)
    body=[]
    for row in rows:
        cells=''.join('<td>'+('—' if row.get(k) is None else f'{row[k]:.4f}')+'</td>' for k in KEYS)
        name=html.escape(row['instance'])
        if row.get('report'):name=f'<a href="{html.escape(row["instance"])}/report.html">{name}</a>'
        body.append('<tr><td>'+name+'</td><td>'+html.escape(row['status'])+'</td><td>'+str(row.get('reference_views','—'))+'</td>'+cells+
                    '<td>'+html.escape(row.get('evaluation_basis',row.get('reason','No completed asset')) )+'</td></tr>')
    page='<!doctype html><meta charset="utf-8"><title>VIGA reference-view evaluation</title><style>body{font:14px system-ui;margin:24px}table{border-collapse:collapse}td,th{border:1px solid #ccc;padding:8px}</style>'
    page+='<h1>VIGA 实例参考视角五项评测</h1><p>每实例取最新成品；all_instance 为集合副本，不重复计数。新资产仅汇总实际 selected_views；旧资产汇总留存参考图。</p>'
    page+='<p>所有数值来自实际 Gaussian PLY 渲染。固定灰背景、原分辨率、Alpha=0.5、轮廓带宽2px。不拟合相机、尺度或颜色。近似相机分数不等于纯建模误差。</p>'
    page+='<p>legacy_nominal_camera_diagnostic_only：旧资产相机坐标映射尚未核实，仅供诊断；不与来源完整的新资产合并为质量排名。缺测不计0分；未设合格阈值。点击实例可看所有条件视图，选中视图汇总另存 selected_reference_summary.json。</p>'
    page+='<table><tr><th>实例</th><th>状态</th><th>参考数</th>'+headers+'<th>依据／原因</th></tr>'+''.join(body)+'</table>'
    (output/'index.html').write_text(page)
    save(output/'completion.json',dict(instances=len(rows),measured=sum(r['status']=='measured' for r in rows),
                                     requested_metrics=KEYS,source_models_modified=False))


if __name__=='__main__':main()
