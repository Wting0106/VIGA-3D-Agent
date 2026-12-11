from pathlib import Path
import json,sys,shutil,zipfile
import numpy as np
from PIL import Image,ImageOps,ImageDraw,ImageFont
REPO=Path(__file__).resolve().parents[4];sys.path.insert(0,str(REPO))
from projects.gwm_asset.asset_metadata import write_metadata_pair,LIBRARY_SCHEMA
from projects.gwm_asset.data import sha256
r=Path(sys.argv[1]).resolve();f=r/'final';j=json.loads((r/'run.json').read_text());g=json.loads((r/'output/geometry.json').read_text());conv=json.loads((r/'output/convert/conversion.json').read_text());old=Path(j['old_final']);raw=json.loads((old/'metadata_raw.json').read_text())
font=ImageFont.truetype('/System/Library/Fonts/STHeiti Medium.ttc',24)
canvas=Image.new('RGB',(1536,570),'white');d=ImageDraw.Draw(canvas)
for i,(label,path) in enumerate([('原始实拍参考',r/'output/reference/photo.png'),('旧版：实际PLY',old/'previews/preview.png'),('测试版：实拍纹理实际PLY',f/'previews/preview.png')]):
 im=Image.open(path).convert('RGB');im.thumbnail((500,512));canvas.paste(im,(512*i+(512-im.width)//2,50+(512-im.height)//2));d.text((512*i+14,12),label,font=font,fill='#1b2530')
canvas.save(f/'comparison.jpg',quality=94)
aligned=Image.open(r/'output/rounds/4/aligned.png').convert('RGB');photo=Image.open(r/'output/reference/photo.png').convert('RGB');pair=Image.new('RGB',(1124,1050),'white');pair.paste(photo,(0,50));pair.paste(aligned,(562,50));dr=ImageDraw.Draw(pair);dr.text((12,10),'原图',font=font,fill='black');dr.text((574,10),'修正模型：估计相机下的实际渲染',font=font,fill='black');pair.save(f/'camera_alignment.jpg',quality=93)
# Preserve original file and review metadata; create separate experimental records.
raw.update(asset_id='photo_textured_unlit',variant_id='photo_texture_test_v001',run_id=r.name,status='experimental_candidate_pending_human_review',retrieval_schema=LIBRARY_SCHEMA,library_quality='')
raw['source']['baseline_run']=str(old.parent);raw['source']['photo_texture_test']=j;raw['source']['input_views']=str(r/'output/reference');raw['source']['note']='Dedicated local photo-texture reconstruction; does not replace baseline batch asset.'
raw['dimensions']={'unit':'m','source':'category-based approximate component dimensions, not measured','cabinet_xyz_estimated':j['cabinet'],'mesh_xyz':g['size_xyz'],'export_mesh_xyz':[g['size_xyz'][0],g['size_xyz'][2],g['size_xyz'][1]]}
raw['coordinates']={'up':'+Y','front':'+Z','handedness':'right','unit':'m','anchor':'cabinet_body_bottom_center','ground':'Y=0','default_yaw':0,'modeling_coordinate_system':{'up':'+Z','front':'-Y'},'origin_note':'cabinet/footing center; cable does not displace main-body anchor'}
raw['export']=conv;raw['export']['coordinate_normalization']={'rotation':'-90deg X','colors_preserved':True,'higher_sh_zero':True}
raw['appearance']['mode']='reference_unlit';raw['appearance']['texture_method']='real photograph planar rectification plus visible connector projection; inferred side/rear constant paint'
raw['quality']={'input':raw['quality']['input'],'automatic_pass':False,'human_review':{'status':'pending','note':'Experimental comparison only; appearance not accepted as production final'},'photo_texture_test':{'front_details_improved_by_agent_visual_inspection':True,'full_realism_pass':False,'limitations':['unseen rear/side has uniform inferred paint','connector side holster remains simplified','cable geometry and partial photo boundaries approximate','actual PLY text softened by Gaussian sampling','single-view camera/dimensions uncertain'],'camera_corner_rmse_px':j['camera_fit_corner_rmse_px']},'standard_preview':json.loads((r/'output/ply_preview.json').read_text()),'video':json.loads((r/'output/video_validation.json').read_text()),'rounds':[{'round':1,'status':'failed_default_cube_remained'},{'round':2,'status':'failed_default_cube_remained'},{'round':3,'status':'corrected_geometry_control'},{'round':4,'status':'photo_texture_candidate'}]}
for name in ['run.json'] :shutil.copy2(r/name,f/'preparation.json')
(f/'EXPERIMENTAL_NOT_ACCEPTED.txt').write_text('Experimental photo-texture candidate. Front detail improved; full appearance NOT accepted. Human review pending. Original batch output unchanged. Blend and video use internal Z-up; PLY is final right-handed Y-up/+Z forward, meters.\n')
with zipfile.ZipFile(f/'modeling_history.zip','w',zipfile.ZIP_DEFLATED) as z:
 for p in sorted((r/'output/rounds').glob('*/build_photo_test.py')):z.write(p,str(p.relative_to(r)))
 for p in Path(__file__).resolve().parent.glob('*.py'):z.write(p,'instance_scripts/'+p.name)
 for p in [r/'run.json',r/'video-timeline.json',r/'output/geometry.json',r/'output/convert/conversion.json',r/'output/ply_preview.json',r/'output/video_validation.json']:z.write(p,str(p.relative_to(r)))
raw['files']={str(p.relative_to(f)):{'path':str(p.relative_to(f)),'bytes':p.stat().st_size,'sha256':sha256(p)} for p in f.rglob('*') if p.is_file() and p.name not in ['metadata.json','metadata_raw.json']}
write_metadata_pair(f,raw)
timeline=json.loads((r/'video-timeline.json').read_text())
summary='\n'.join('- '+stage['label'] for stage in timeline)
(f/'README.md').write_text('实拍纹理无光照独立实验\n\ncomparison.jpg依次为原图、旧版实际PLY、测试版实际PLY。\n尺寸和相机为单图估计，非实测或标定。相机四角重投影RMSE像素：'+str(j['camera_fit_corner_rmse_px'])+'\n\n正面照片细节改善；侧背面、枪线及PLY小字仍有限制，未通过完整外观验收。\nrow.mp4左侧为最终候选360度网格转台（不是PLY转台），右侧为以下真实记录：\n'+summary+'\n\n原图和Mask、处理纹理保留在本运行output/reference；代码快照见modeling_history.zip。\n')
print('PACKAGED',f)
