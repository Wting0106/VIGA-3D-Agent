"""Mask-derived cuboid width correction with depth/height fixed; no source mutation."""
import copy
import numpy as np


def projected_ratio(width, depth, height, view):
    x,y,z=view['position'];back=np.array([y,-x,-z],float);back/=np.linalg.norm(back)
    right=np.cross([0,0,1],back);right/=np.linalg.norm(right);up=np.cross(back,right)
    pts=np.array([[x,y,z] for x in [-width/2,width/2] for y in [-depth/2,depth/2] for z in [-height/2,height/2]])
    distance=view['distance']-pts@back
    if distance.min()<=.01:raise ValueError('Camera inside candidate box')
    return float(np.ptp(pts@right/distance)/np.ptp(pts@up/distance))


def correct(camera, views, excluded=(), max_error=.08):
    depth,width,height=map(float,camera['object_lwh'])
    eligible=[v for v in views if v['index'] not in excluded and not v['hard_reject_reasons'] and not v['stats']['touches_border']]
    if not eligible:raise ValueError('No complete eligible mask views for box correction')
    targets=np.array([(v['stats']['bbox_xyxy'][2]-v['stats']['bbox_xyxy'][0])/(v['stats']['bbox_xyxy'][3]-v['stats']['bbox_xyxy'][1]) for v in eligible])
    def ratios(w):return np.array([projected_ratio(w,depth,height,v) for v in eligible])
    def loss(w):
        e=np.log(ratios(w)/targets);d=.08
        return float(np.mean(np.where(abs(e)<=d,.5*e**2,d*(abs(e)-.5*d))))
    a,b=.1*height,1.5*height;phi=(1+np.sqrt(5))/2;c=b-(b-a)/phi;d=a+(b-a)/phi
    for _ in range(100):
        if loss(c)<loss(d):b=d;d=c;c=b-(b-a)/phi
        else:a=c;c=d;d=a+(b-a)/phi
    fitted=(a+b)/2;errors=ratios(fitted)/targets-1
    report={'method':'cuboid projected bbox aspect robust fit; not calibrated or measured','original_object_lwh':[depth,width,height],'corrected_object_lwh':[depth,fitted,height],'fixed':['depth','height'],'used_views':[v['index'] for v in eligible],'excluded_views':[v['index'] for v in views if v not in eligible],'old_relative_ratio_errors':(ratios(width)/targets-1).tolist(),'new_relative_ratio_errors':errors.tolist(),'max_allowed_error':max_error,'pass':bool(np.max(abs(errors))<=max_error),'limitations':['only suitable for complete cuboid cabinet masks','height is inherited scale; depth remains unverified','camera pose, occlusion and mask errors can bias width']}
    result=copy.deepcopy(camera);result['object_lwh']=report['corrected_object_lwh'];result['box_aspect_correction']=report
    return result,report
