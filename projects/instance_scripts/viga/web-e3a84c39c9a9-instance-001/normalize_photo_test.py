from pathlib import Path
import sys,json,numpy as np,shutil
from PIL import Image
if len(sys.argv)!=3:raise SystemExit('Usage: normalize_photo_test.py RUN SPIRULA_EXTENSIONS_DIR')
run=Path(sys.argv[1]).resolve();src=run/'output/convert/asset.ply'
with src.open('rb') as f:
 header=b''
 while not header.endswith(b'end_header\n'):header+=f.readline()
names=[r.split()[-1] for r in header.decode().splitlines() if r.startswith('property ')]
a=np.fromfile(src,dtype='<f4',offset=len(header)).reshape(-1,len(names));R=np.array([[1.,0,0],[0,0,1],[0,-1,0]])
for fields in [['x','y','z'],['nx','ny','nz']]:
 idx=[names.index(k) for k in fields];a[:,idx]=a[:,idx]@R.T
idx=[names.index('rot_'+str(i)) for i in range(4)];w,x,y,z=a[:,idx].T.copy();q=np.sqrt(.5);a[:,idx]=np.stack([q*(w+x),q*(x-w),q*(y+z),q*(z-y)],axis=1)
assert np.isfinite(a).all();assert np.max(np.abs(np.linalg.norm(a[:,idx],axis=1)-1))<1e-5
assert not np.any(a[:,[i for i,n in enumerate(names) if n.startswith('f_rest_')]])
ply=run/'final/photo_textured_unlit.ply'
with ply.open('wb') as f:f.write(header);f.write(a.astype('<f4').tobytes())
g=json.loads((run/'output/geometry.json').read_text());size=g['size_xyz'];job={'ply':str(ply),'output':str(run/'final/previews/preview.png'),'report':str(run/'output/ply_preview.json'),'spirula_path':str(Path(sys.argv[2]).expanduser().resolve()),'size':[size[0],size[2],size[1]],'center':[0,size[2]/2,0]}
(run/'output/preview_job.json').write_text(json.dumps(job,indent=2))
for p in [*run.glob('output/turntable/*.png'),*run.glob('output/rounds/*/previews/*.png'),*run.glob('output/rounds/*/aligned.png')]:
 im=Image.open(p).convert('RGBA');white=Image.new('RGBA',im.size,'white');white.alpha_composite(im);white.convert('RGB').save(p)
# Timeline is supplied by the caller and must list only real attempts; never relabel history.
(run/'output/video_job.json').write_text(json.dumps({'run':str(run),'mesh_frames':str(run/'output/turntable'),'export_only':True}))
for p in (run/'final').glob('*.blend1'):shutil.move(str(p),run/'output'/p.name)
print(ply,ply.stat().st_size)
