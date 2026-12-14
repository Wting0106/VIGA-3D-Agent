"""Read-only same-camera mesh/actual-PLY rendering; does not alter asset colors."""
import bpy,json,sys,math
from pathlib import Path
from mathutils import Vector,Matrix
import argparse
p=argparse.ArgumentParser();p.add_argument('--workspace',type=Path,required=True);args=p.parse_args(sys.argv[sys.argv.index('--')+1:]);ROOT=args.workspace.resolve();RUN=ROOT/'results/viga/20261213-001/数采车数据/instances/cone-yr-c01-902-20260926-233542-track-72/20261213-002';OUT=ROOT/'results/viga/20261213-001/_review/008同机位颜色诊断';OUT.mkdir(exist_ok=True)
meta=json.loads((RUN/'final/metadata_raw.json').read_text());views=[v for v in meta['source']['views'] if v['index'] in meta['source']['selected_views']];regs={r['index']:r for r in meta['quality']['mesh']['camera_registration']};report=[]
for mode in ['mesh','ply']:
 bpy.ops.wm.open_mainfile(filepath=str(next((RUN/'final').glob('*.blend'))));scene=bpy.context.scene
 if mode=='ply':
  sys.path.insert(0,str(Path.home()/'Library/Application Support/Blender/5.3/extensions/user_default'));import spirula_render;spirula_render.register()
  for ob in list(scene.objects):
   if ob.type!='CAMERA':bpy.data.objects.remove(ob,do_unlink=True)
  bpy.ops.wm.ply_import(filepath=str(next((RUN/'final').glob('*.ply'))),forward_axis='Y',up_axis='Z');scene.render.engine='SPIRULA';scene.spirula.use_relight=False
 else:scene.render.engine='CYCLES';scene.cycles.samples=16;scene.cycles.device='CPU';scene.render.threads_mode='FIXED';scene.render.threads=4
 scene.view_settings.view_transform='Standard';scene.view_settings.look='None';scene.view_settings.exposure=0;scene.view_settings.gamma=1;scene.render.film_transparent=True;scene.render.resolution_percentage=100;scene.render.image_settings.file_format='PNG';scene.render.image_settings.color_mode='RGBA';cam=scene.camera;cam.data.sensor_fit='HORIZONTAL';cam.data.sensor_width=36
 rotation=Matrix(((1,0,0,0),(0,0,1,0),(0,-1,0,0),(0,0,0,1)))
 for v in views:
  x,y,z=v['position'];aim=Vector((0,0,meta['dimensions']['mesh_xyz'][2]/2));back=Vector((y,-x,-z)).normalized();cam.location=aim+back*v['distance'];cam.rotation_euler=(aim-cam.location).to_track_quat('-Z','Y').to_euler();bpy.context.view_layer.update();internal=cam.matrix_world.copy()
  if mode=='ply':cam.matrix_world=rotation@internal
  reg=regs[v['index']];cam.data.lens=36/(2*math.tan(math.radians(reg['fov'])/2));cam.data.shift_x,cam.data.shift_y=reg['shift_xy'];scene.render.resolution_x,scene.render.resolution_y=v['size'];path=OUT/f"{mode}_{v['index']:02d}.png";scene.render.filepath=str(path);bpy.ops.render.render(write_still=True)
  report.append({'kind':mode,'index':v['index'],'rgb':v['rgb'],'mask':v['mask'],'render':str(path),'camera_matrix_world':[list(r) for r in cam.matrix_world],'fov':reg['fov'],'shift_xy':reg['shift_xy'],'size':v['size'],'source_mesh_or_ply':str(next((RUN/'final').glob('*.blend' if mode=='mesh' else '*.ply'))),'relighting':False,'exposure':0,'gamma':1})
(OUT/'render_manifest.json').write_text(json.dumps(report,ensure_ascii=False,indent=2));print('SAME_CAMERA_RENDERED',OUT)
