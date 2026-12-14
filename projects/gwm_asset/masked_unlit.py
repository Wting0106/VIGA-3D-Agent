"""Prepare corrected cuboid inputs, then invoke existing unlit modeling explicitly."""
import argparse,json,shutil,subprocess,sys
from pathlib import Path
from .data import read_input,save
from .mask_box import correct


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--input',required=True,type=Path)
    p.add_argument('--prepared-root',required=True,type=Path)
    p.add_argument('--shape',required=True,choices=['cuboid'],help='Explicit confirmation that masks describe a cabinet-like cuboid')
    p.add_argument('--exclude-view',type=int,action='append',default=[],help='Exclude truncated/occluded views from BOTH fitting and modeling')
    p.add_argument('--max-aspect-error',type=float,default=.08)
    p.add_argument('--start-modeling',action='store_true',help='Launch only after local correction passes; remaining args go to existing run CLI')
    args,forward=p.parse_known_args()
    if not 0<args.max_aspect_error<1:p.error('max-aspect-error must be in (0,1)')
    if not args.start_modeling and forward:p.error('Unexpected arguments without --start-modeling')
    source,camera,views=read_input(args.input)
    if any(i not in {v['index'] for v in views} for i in args.exclude_view):p.error('Unknown excluded view')
    corrected,report=correct(camera,views,args.exclude_view,args.max_aspect_error)
    dest=args.prepared_root.resolve()/source.parent.name/'input_views'
    if dest.exists():raise ValueError('Prepared input already exists; use a new prepared-root')
    if dest==source or source.is_relative_to(dest):raise ValueError('Prepared destination overlaps original input')
    dest.mkdir(parents=True)
    keep=[i for i in range(len(views)) if i not in args.exclude_view]
    for key in ['frame_filenames','mask_filenames','normalized_cam_positions','cam_dists','cam_fovs']:corrected[key]=[corrected[key][i] for i in keep]
    for name in set(corrected['frame_filenames']+corrected['mask_filenames']):
        (dest/name).parent.mkdir(parents=True,exist_ok=True);shutil.copy2(source/name,dest/name)
    save(dest/'camera.json',corrected)
    save(dest.parent/'preparation.json',dict(report,original_input=str(source),source_view_indices=keep))
    if (source.parent/'metadata.json').exists():shutil.copy2(source.parent/'metadata.json',dest.parent/'metadata.json')
    print(json.dumps(dict(report,prepared_input=str(dest)),ensure_ascii=False,indent=2))
    if not report['pass']:raise SystemExit('BOX_MASK_ASPECT_MISMATCH: inspect masks/cameras before modeling')
    if args.start_modeling:
        if any(v in forward for v in ['--input','--batch-root','--appearance-mode']):p.error('Input and unlit mode are controlled by this entry point')
        if '--prompt-file' not in forward:forward += ['--prompt-file', str(Path(__file__).with_name('mask_box_prompt.txt'))]
        subprocess.run([sys.executable,'-m','projects.gwm_asset','run','--input',str(dest),'--appearance-mode','unlit',*forward],check=True)

if __name__=='__main__':main()
