"""Local photo-texture experiment. No external service; no scene lighting."""
import bpy,sys,json,math,numpy as np
from pathlib import Path
from mathutils import Matrix,Vector
from bpy_extras.object_utils import world_to_camera_view
run=Path(sys.argv[sys.argv.index('--')+1]);job=json.loads((run/'run.json').read_text());REPO=Path(__file__).resolve().parents[4];sys.path.insert(0,str(REPO/'projects/gwm_asset'))
from blender_worker import setup,shot,bounds
bpy.ops.object.select_all(action='SELECT');bpy.ops.object.delete(use_global=False)
s=setup({'appearance_mode':'unlit','samples':16,'threads':4});cam=s.camera
W,D,H=job['cabinet'];z0=job['white_bottom'];im=bpy.data.images.load(str(run/'output/reference/front_texture.png'));im.pack();photo=bpy.data.images.load(str(run/'output/reference/photo.png'));photo.pack()
def linear(v):return v/12.92 if v<=.04045 else ((v+.055)/1.055)**2.4
def material(name,color,image=None):
 m=bpy.data.materials.new(name);m.use_nodes=True;n=m.node_tree.nodes;n.clear();out=n.new('ShaderNodeOutputMaterial');em=n.new('ShaderNodeEmission');em.inputs['Color'].default_value=(*[linear(v) for v in color],1);em.inputs['Strength'].default_value=1;m.node_tree.links.new(em.outputs[0],out.inputs[0])
 if image:
  tx=n.new('ShaderNodeTexImage');tx.image=image;tx.interpolation='Linear';tx.extension='EXTEND';m.node_tree.links.new(tx.outputs['Color'],em.inputs['Color'])
 return m
paint=material('Observed cool enamel - inferred side continuation',(.69,.72,.71));front=material('RECTIFIED REAL photograph - cabinet face',(.7,.7,.7),im);plugmat=material('REAL photograph projection - connector visible surface',(.76,.76,.66),photo);base=material('Concrete estimated side color',(.33,.34,.31));rubber=material('Observed cable rubber',(.055,.058,.05));ivory=material('Inferred rear of connector',(.76,.76,.66))
objects=[]
def box(name,loc,dim,ma,bevel=0):
 bpy.ops.mesh.primitive_cube_add(size=1,location=loc);o=bpy.context.object;o.name=name;o.dimensions=dim;bpy.ops.object.transform_apply(location=False,rotation=False,scale=True);o.data.materials.append(ma)
 if bevel:
  md=o.modifiers.new('Small manufactured edge radius','BEVEL');md.width=bevel;md.segments=3;o.modifiers.new('Corner normals','WEIGHTED_NORMAL')
 objects.append(o);return o
body=box('Cabinet body .82 x .42 x 1.50m',(0,0,z0+H/2),(W,D,H),paint,.005)
body.data.materials.append(front)
for layer in list(body.data.uv_layers):body.data.uv_layers.remove(layer)
uv=body.data.uv_layers.new(name='PhotoFace')
for p in body.data.polygons:
 if p.normal.y<-.5:p.material_index=1
 for li in p.loop_indices:
  co=body.data.vertices[body.data.loops[li].vertex_index].co;uv.data[li].uv=((co.x+W/2)/W,(co.z+H/2)/H)
skirt=box('Black recessed skirt',(0,0,.1775),(.80,.405,.075),rubber,.004)
baseob=box('Independent stepped footing',(0,0,.07),(.90,.52,.14),base,.015)
# UV-project physical base from its observed quadrilateral, preserving real mineral texture.
baseimg=bpy.data.images.load(str(run/'output/reference/photo.png'));baseimg.pack();basetex=material('Real concrete face photograph',(.3,.3,.3),baseimg)
baseob.data.materials.append(basetex);uvb=baseob.data.uv_layers.active
for p in baseob.data.polygons:
 if p.normal.y<-.5:
  p.material_index=1
  for li in p.loop_indices:
   co=baseob.data.vertices[baseob.data.loops[li].vertex_index].co;u=(co.x+.45)/.9;v=(co.z+.07)/.14
   # Source base face at photo y754..819. Four-corner bilinear mapping.
   top=Vector((112+(412-112)*u,754));bottom=Vector((115+(405-115)*u,815));p2=bottom.lerp(top,v);uvb.data[li].uv=(p2.x/562,1-p2.y/1000)
# Geometric connector, projected photograph colors. Position from photo homography.
gx,gz=job['gun_anchor_xz'];sections=[(-.13,.033,.018),(-.10,.048,.027),(.02,.052,.032),(.09,.042,.035),(.125,.025,.023)]
verts=[];faces=[]
for zz,ww,dd in sections:
 for k in range(32):
  a=k*math.tau/32;verts.append((gx+ww*math.cos(a),-D/2-.045+dd*math.sin(a),gz+zz))
for j in range(len(sections)-1):
 for k in range(32):faces.append((j*32+k,j*32+(k+1)%32,(j+1)*32+(k+1)%32,(j+1)*32+k))
faces.extend([tuple(range(31,-1,-1)),tuple((len(sections)-1)*32+k for k in range(32))]);me=bpy.data.meshes.new('Connector loft');me.from_pydata(verts,[],faces);ob=bpy.data.objects.new('Shaped charging gun',me);s.collection.objects.link(ob);ob.data.materials.append(plugmat);objects.append(ob)
cam.matrix_world=Matrix(job['camera_matrix_world']);cam.data.lens=36/(2*math.tan(math.radians(20)));s.render.resolution_x=562;s.render.resolution_y=1000
uvg=me.uv_layers.new(name='PhotoProjection')
for p in me.polygons:
 p.use_smooth=True
 for li in p.loop_indices:
  co=world_to_camera_view(s,cam,ob.matrix_world@me.vertices[me.loops[li].vertex_index].co);uvg.data[li].uv=(co.x,co.y)
box('Connector side holster',(W/2+.012,-.12,gz+.02),(.045,.12,.18),ivory,.012)
# Smooth cable path inferred in depth, matching selected visible descending right-side segment.
coords=[(gx,-D/2-.045,gz-.13),(gx+.01,-.27,.56),(.39,-.28,.32),(.53,-.30,.22),(.66,-.32,.11),(.69,-.34,.055),(.60,-.36,.032),(.48,-.35,.035)]
curve=bpy.data.curves.new('Selected cable path','CURVE');curve.dimensions='3D';curve.resolution_u=18;curve.bevel_depth=.013;curve.bevel_resolution=3;sp=curve.splines.new('BEZIER');sp.bezier_points.add(len(coords)-1)
for p,co in zip(sp.bezier_points,coords):p.co=co;p.handle_left_type=p.handle_right_type='AUTO'
cab=bpy.data.objects.new('Selected charging cable',curve);s.collection.objects.link(cab);cab.data.materials.append(rubber);bpy.context.view_layer.objects.active=cab;cab.select_set(True)
for o in objects:o.select_set(False)
bpy.ops.object.convert(target='MESH');objects.append(bpy.context.object)
low,high=bounds(objects);size=high-low
# Center over the physical cabinet/footing, rather than displaced cable extremities.
s['gwm_appearance_mode']='unlit';s['photo_test']='real rectified front photograph, no relighting';s.unit_settings.scale_length=1
# Round 1 isolates corrected geometry; round 2 uses the actual source-photo textures.
for roundno in [3,4]:
 for o in [body,baseob]:
  for p in o.data.polygons:
   if p.normal.y<-.5:p.material_index=0 if roundno==3 else 1
 cam.matrix_world=Matrix(job['camera_matrix_world']);cam.data.lens=36/(2*math.tan(math.radians(20)));cam.data.shift_x=cam.data.shift_y=0;s.render.resolution_x=562;s.render.resolution_y=1000;s.render.filepath=str(run/f'output/rounds/{roundno}/aligned.png');bpy.ops.render.render(write_still=True)
 aim=Vector((0,0,.86));back=Vector((math.sin(math.pi/4)*math.cos(math.radians(12)),-math.cos(math.pi/4)*math.cos(math.radians(12)),math.sin(math.radians(12))))
 dist=float(np.linalg.norm(size)/2/math.sin(math.radians(20))*1.15)
 shot(run/f'output/rounds/{roundno}/previews/front.png',aim+dist*back,aim,40,(512,512))
 bpy.ops.wm.save_as_mainfile(filepath=str(run/f'output/rounds/{roundno}/model.blend'))
# Corrected model final, no alternative version substituted in the video.
bpy.ops.wm.save_as_mainfile(filepath=str(run/'final/photo_textured_unlit.blend'))
for i in range(36):
 a=math.tau*i/36-math.pi/2;v=Vector((math.cos(a)*math.cos(math.radians(12)),math.sin(a)*math.cos(math.radians(12)),math.sin(math.radians(12))))
 shot(run/f'output/turntable/{i:04d}.png',aim+dist*v,aim,40,(512,512))
report={'bounds':[list(low),list(high)],'size_xyz':list(size),'cabinet_m':[W,D,H],'camera_matrix_world':job['camera_matrix_world'],'mode':'unlit','texture_source':job['source_image'],'rear_inferred':True,'objects':[o.name for o in objects]}
(run/'output/geometry.json').write_text(json.dumps(report,indent=2));print('PHOTO_TEST_RENDERED',run,flush=True)
