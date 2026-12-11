from pathlib import Path
from datetime import datetime
from zoneinfo import ZoneInfo
import argparse,json,shutil,numpy as np
from PIL import Image,ImageOps
parser=argparse.ArgumentParser(description='Prepare this charger-specific photo-texture experiment; requires original local assets.')
parser.add_argument('--workspace',type=Path,required=True)
args=parser.parse_args()
ROOT=args.workspace.resolve(); parent=ROOT/'results/viga/20261210正式实例/网图数据/web-e3a84c39c9a9-instance-001'
for n in range(2,1000):
 run=parent/(datetime.now(ZoneInfo('Asia/Shanghai')).strftime('%Y%m%d')+f'-{n:03d}')
 if not run.exists():run.mkdir();break
for d in ['final','output/reference','output/rounds/1/previews','output/rounds/2/previews','output/rounds/3/previews','output/rounds/4/previews','output/logs','output/source','output/turntable','output/convert','output/readback']:(run/d).mkdir(parents=True,exist_ok=True)
old=parent/'20261211-001/final';src=ROOT/'input/网图数据/充电桩/东莞_南方电网直流充电桩.jpg'
im=ImageOps.exif_transpose(Image.open(src)).convert('RGB');im=im.resize((562,1000),Image.Resampling.LANCZOS);im.save(run/'output/reference/photo.png')
mask=Image.open(ROOT/'input/网图预处理/web-unlit-20261211/web-e3a84c39c9a9/masks/mask_001.png').convert('L').resize(im.size,Image.Resampling.NEAREST);mask.save(run/'output/reference/mask.png')
# Four manually inspected corners of the physical white cabinet face, at 562x1000.
quad=np.array([[100,124],[442,130],[393,728],[133,724]],float)
W,D,H=.82,.42,1.50;z0=.215
plane=np.array([[-W/2,H+z0],[W/2,H+z0],[W/2,z0],[-W/2,z0]])
def homography(a,b):
 A=[];B=[]
 for (x,y),(u,v) in zip(a,b):A.extend([[x,y,1,0,0,0,-u*x,-u*y],[0,0,0,x,y,1,-v*x,-v*y]]);B.extend([u,v])
 return np.append(np.linalg.solve(A,B),1).reshape(3,3)
M=homography(plane,quad)
# Rectification from physical planar coordinates to photo pixels.
uv=np.array([[0,0],[1023,0],[1023,2047],[0,2047]],float);T=homography(uv,quad)
texture=im.transform((1024,2048),Image.Transform.PERSPECTIVE,tuple(T.ravel()[:8]),Image.Resampling.BICUBIC)
texture.save(run/'output/reference/front_rectified_original.png')
# Remove only the plug/cable occluder from the backing face. Keep printed art outside it.
a=np.array(texture);inv=np.linalg.inv(M)
def xz(px,py):
 p=inv@np.array([px,py,1.]);return (p[:2]/p[2]).tolist()
# Plug coordinates in rectified UV. Neighboring paint used behind the separate real 3D connector.
for y in range(990,1775):
 # White right margin; avoid lower diagonal printed stripes where practical.
 a[y,850:1024,:]=np.median(a[y,810:840,:],axis=0).astype('uint8')
Image.fromarray(a).save(run/'output/reference/front_texture.png')
# Approximate planar pose decomposition (FOV assumed, not measured).
f=562/(2*np.tan(np.deg2rad(20)));K=np.array([[f,0,281],[0,f,500],[0,0,1.]])
B=np.linalg.inv(K)@M;scale=2/(np.linalg.norm(B[:,0])+np.linalg.norm(B[:,1]));rx=B[:,0]*scale;rz=B[:,1]*scale;t=B[:,2]*scale
R=np.stack([rx,np.cross(rz,rx),rz],axis=1);u,_,v=np.linalg.svd(R);R=u@v
if np.linalg.det(R)<0:R[:,1]*=-1
# Refit pose by finite-difference Gauss Newton, preserving a rigid camera.
def rotation(w):
 angle=np.linalg.norm(w)
 if angle<1e-12:return np.eye(3)
 q=w/angle;Q=np.array([[0,-q[2],q[1]],[q[2],0,-q[0]],[-q[1],q[0],0]])
 return np.eye(3)+np.sin(angle)*Q+(1-np.cos(angle))*(Q@Q)
points=np.array([[x,0,z] for x,z in plane]);params=np.r_[np.zeros(3),t]
def project(p):
 r=rotation(p[:3])@R;v=points@r.T+p[3:];return v[:,:2]/v[:,2,None]*f+np.array([281,500])
for _ in range(100):
 residual=(project(params)-quad).ravel();J=[]
 for j in range(6):
  q=params.copy();q[j]+=1e-6;J.append(((project(q)-project(params))/1e-6).ravel())
 J=np.array(J).T;delta=np.linalg.lstsq(J.T@J+np.eye(6)*1e-5,-J.T@residual,rcond=None)[0]
 best=params;loss=np.linalg.norm(residual)
 for amount in [1,.5,.1,.01]:
  q=params+delta*amount
  if np.linalg.norm(project(q)-quad)<loss:best=q;break
 if np.linalg.norm(best-params)<1e-9:break
 params=best
R=rotation(params[:3])@R;t=params[3:]
# Measure fitted camera in exactly the final world-space convention.
fit_camera_points=points@R.T+params[3:]
fit_pixels=fit_camera_points[:,:2]/fit_camera_points[:,2,None]*f+np.array([281,500])
fit_rmse=float(np.sqrt(np.mean((fit_pixels-quad)**2)))
# Physical white face is y=-D/2: t_world = t_plane + R[:,1]*D/2.
t=t+R[:,1]*D/2
matrix=np.eye(4);matrix[:3,:3]=R.T@np.diag([1,-1,-1]);matrix[:3,3]=-R.T@t
job={'run':str(run),'old_final':str(old),'source_image':str(src),'cabinet':[W,D,H],'white_bottom':z0,'homography_world_xz_to_photo':M.tolist(),'photo_quad':quad.tolist(),'camera_matrix_world':matrix.tolist(),'camera_fov':40,'camera_fit_corner_rmse_px':fit_rmse,'gun_anchor_xz':xz(381,485),'assumptions':['single-view dimensions estimated, not measured','FOV40 assumed, rigid pose fitted to four manually annotated cabinet-face corners','white cabinet .82m wide, .42m deep, 1.50m tall; separate .075m skirt and .14m base','unseen sides/rear inferred; front paint behind connector filled from neighboring paint','only mask-selected descending cable is modeled; no foreground unselected loops']}
(run/'run.json').write_text(json.dumps(job,ensure_ascii=False,indent=2)+'\n')
shutil.copy2(old/'previews/preview.png',run/'output/reference/old_ply.png')
print(run);print('rigid-camera corner RMSE pixels',job['camera_fit_corner_rmse_px'])
