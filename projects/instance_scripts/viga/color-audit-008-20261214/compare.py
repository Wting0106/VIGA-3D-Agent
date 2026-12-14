from pathlib import Path
import json
import numpy as np
from PIL import Image,ImageDraw,ImageFont,ImageFilter
import argparse
p=argparse.ArgumentParser();p.add_argument('output',type=Path);OUT=p.parse_args().output.resolve();records=json.loads((OUT/'render_manifest.json').read_text());metrics=[];canvas=Image.new('RGB',(2048,3*580),'#eef0f3');d=ImageDraw.Draw(canvas);font=ImageFont.truetype('/System/Library/Fonts/STHeiti Medium.ttc',21)
def white(im):
 bg=Image.new('RGBA',im.size,'white');bg.alpha_composite(im.convert('RGBA'));return bg.convert('RGB')
for i in range(3):
 row=next(r for r in records if r['index']==i and r['kind']=='mesh');pr=next(r for r in records if r['index']==i and r['kind']=='ply');rgb=np.array(Image.open(row['rgb']).convert('RGB'));mask=np.array(Image.open(row['mask']).convert('L'))>127;mesh=np.array(Image.open(row['render']).convert('RGBA'));ply=np.array(Image.open(pr['render']).convert('RGBA'));assert mesh[:,:,3].max()>128 and ply[:,:,3].max()>128
 common=mask&(mesh[:,:,3]>245)&(ply[:,:,3]>245);inner=np.array(Image.fromarray(common.astype('uint8')*255).filter(ImageFilter.MinFilter(7)))>127
 def stats(a,b):
  delta=a[inner].astype(float)-b[inner].astype(float);return {'mae_rgb_0_255':float(abs(delta).mean()),'signed_rgb_mean_0_255':delta.mean(0).tolist(),'median_rgb_a':np.median(a[inner],axis=0).tolist(),'median_rgb_b':np.median(b[inner],axis=0).tolist()}
 m={'view':i,'inner_common_pixels':int(inner.sum()),'reference_mask_pixels':int(mask.sum()),'common_fraction_of_reference':float(common.sum()/mask.sum()),'mesh_minus_reference':stats(mesh[:,:,:3],rgb),'ply_minus_mesh':stats(ply[:,:,:3],mesh[:,:,:3]),'ply_minus_reference':stats(ply[:,:,:3],rgb)};metrics.append(m)
 ref=Image.new('RGB',(512,512),'white');ref.paste(Image.fromarray(rgb),(0,0),Image.fromarray(mask.astype('uint8')*255));heat=np.zeros((512,512,3),dtype='uint8');err=np.abs(ply[:,:,:3].astype(float)-rgb).mean(2);heat[:,:,0]=np.where(inner,np.clip(err*4,0,255),0).astype('uint8');heat[:,:,1]=np.where(inner,30,0)
 for j,(label,im) in enumerate([('参考RGB（白底）',ref),('同机位源网格',white(Image.fromarray(mesh))),('同机位实际PLY',white(Image.fromarray(ply))),('共同前景颜色误差（红）',Image.fromarray(heat))]):
  canvas.paste(im,(j*512,i*580+38));d.text((j*512+10,i*580+7),f'视角{i} '+label,font=font,fill='#172030')
 d.text((12,i*580+550),f"共同区域覆盖Mask {m['common_fraction_of_reference']:.1%} | 输入→网格MAE {m['mesh_minus_reference']['mae_rgb_0_255']:.1f}/255 | 网格→PLY {m['ply_minus_mesh']['mae_rgb_0_255']:.1f}/255",font=font,fill='#172030')
canvas.save(OUT/'参考_同机位网格_实际PLY_误差.jpg',quality=95);(OUT/'color_metrics.json').write_text(json.dumps(metrics,ensure_ascii=False,indent=2));print(json.dumps(metrics,ensure_ascii=False,indent=2))
