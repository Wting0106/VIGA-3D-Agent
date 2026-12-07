"""Documented sRGB image metrics and independent silhouette checks."""
import math
from pathlib import Path

import numpy as np
from PIL import Image, ImageFilter

CORE_METRICS = [('fg_psnr_db', 'PSNR ↑', True), ('crop_ssim', 'SSIM ↑', True),
                ('crop_lpips', 'LPIPS ↓', False), ('ed_r', 'ED-R ↓', False),
                ('mask_iou', 'mask IoU ↑', True), ('boundary_iou', 'boundary IoU ↑', True)]


def morph(mask, radius, dilate=False):
    if not radius:
        return mask.copy()
    image = Image.fromarray(np.pad(mask, radius).astype('uint8')*255)
    filtered = np.asarray(image.filter((ImageFilter.MaxFilter if dilate else ImageFilter.MinFilter)(2*radius+1)))
    return filtered[radius:-radius, radius:-radius] > 127


def crop_box(mask, padding):
    y, x = np.where(mask)
    if not len(x):
        raise ValueError('No valid GT foreground pixels')
    margin = max(1, math.ceil(max(x.max()-x.min()+1, y.max()-y.min()+1)*padding))
    return [max(0, int(x.min())-margin), max(0, int(y.min())-margin),
            min(mask.shape[1], int(x.max())+1+margin), min(mask.shape[0], int(y.max())+1+margin)]


def ssim(a, b):
    """RGB SSIM, Gaussian 11x11 sigma=1.5, population covariance, valid windows."""
    if min(a.shape[:2]) < 11:
        raise ValueError('SSIM crop must be at least 11x11')
    g = np.exp(-np.arange(-5, 6, dtype=float)**2/(2*1.5**2))
    g /= g.sum()
    def blur(x):
        x = sum(g[i]*x[i:x.shape[0]-10+i] for i in range(11))
        return sum(g[i]*x[:, i:x.shape[1]-10+i] for i in range(11))
    ma, mb = blur(a), blur(b)
    va, vb = blur(a*a)-ma*ma, blur(b*b)-mb*mb
    covariance = blur(a*b)-ma*mb
    return float((((2*ma*mb+.01**2)*(2*covariance+.03**2)) /
                  ((ma*ma+mb*mb+.01**2)*(va+vb+.03**2))).mean())


class LPIPS:
    def __init__(self, cache, download=False):
        import torch
        import torchvision
        import lpips
        torch.set_num_threads(2)
        torch.hub.set_dir(str(Path(cache).resolve()))
        weights = torchvision.models.AlexNet_Weights.IMAGENET1K_V1
        checkpoint = Path(cache) / 'checkpoints' / weights.url.rsplit('/', 1)[1]
        if download:
            torch.hub.load_state_dict_from_url(weights.url, check_hash=True, progress=True)
        elif not checkpoint.is_file():
            raise ValueError('LPIPS backbone missing; run prepare-lpips first, or explicitly --skip-lpips')
        self.torch = torch
        self.network = lpips.LPIPS(net='alex', version='0.1').cpu().eval()
        from importlib.metadata import version
        self.versions = {name: version(name) for name in ['torch', 'torchvision', 'lpips']}
        self.versions.update(network='alex', lpips_version='0.1', backbone='IMAGENET1K_V1', device='cpu')

    def __call__(self, a, b):
        torch = self.torch
        def tensor(x):
            return torch.from_numpy(np.ascontiguousarray(x.transpose(2, 0, 1), dtype=np.float32)).unsqueeze(0)*2-1
        if min(a.shape[:2]) < 64:
            raise ValueError('LPIPS object crop must be at least 64x64; increase evaluation resolution')
        with torch.no_grad():
            return float(self.network(tensor(a), tensor(b)).item())


def evaluate_view(view, render_path, options, lpips=None, ed_r=None):
    folder = Path(view['prepared'])
    gt = np.asarray(Image.open(folder/'gt.png').convert('RGB'), dtype=float)/255
    mask = np.asarray(Image.open(folder/'mask.png').convert('L')) > 127
    valid = np.asarray(Image.open(folder/'valid.png').convert('L')) > 127
    rgba = np.asarray(Image.open(render_path).convert('RGBA'), dtype=float)/255
    if rgba.shape[:2] != gt.shape[:2]:
        raise ValueError('Render resolution mismatch')
    background = np.asarray(options.get('background', [.5, .5, .5]), dtype=float)
    pred = rgba[:, :, :3]*rgba[:, :, 3:] + background*(1-rgba[:, :, 3:])
    target = np.where(mask[..., None], gt, background)
    # Missing prediction is background inside GT, and therefore remains penalized.
    fg = mask & valid
    if fg.sum() < 16:
        raise ValueError('Fewer than 16 evaluable GT foreground pixels')
    difference = pred-target
    mse = float((difference[fg]**2).mean())
    pm = rgba[:, :, 3] >= options.get('alpha_threshold', .5)
    intersection = int((pm & mask & valid).sum())
    union = int(((pm | mask) & valid).sum())
    predicted = int((pm & valid).sum())
    actual = int(fg.sum())
    # Padding is based on GT alone and cannot shrink around a failed prediction.
    box = crop_box(fg, options.get('crop_padding', .1))
    x0, y0, x1, y1 = box
    # Invalid pixels (rectification border/explicit occluder) have identical neutral fill.
    pc = np.where(valid[..., None], pred, background)[y0:y1, x0:x1]
    tc = np.where(valid[..., None], target, background)[y0:y1, x0:x1]
    band = options.get('boundary_radius', 2)
    leak = valid & ~morph(mask, band, True)
    result = dict(index=view['index'], split=view['split'], source_filename=view['source_filename'],
                  calibration=view['calibration'], foreground_pixels=actual,
                  foreground_mse=mse, fg_psnr_db=None if mse == 0 else -10*math.log10(mse),
                  fg_psnr_identical=mse == 0, fg_mae=float(np.abs(difference[fg]).mean()),
                  mask_iou=intersection/union, foreground_recall=intersection/actual,
                  foreground_precision=intersection/predicted if predicted else 0.,
                  outside_alpha_per_gt_area=float(rgba[:, :, 3][leak].sum()/actual),
                  crop_xyxy=box, crop_ssim=ssim(pc, tc),
                  crop_lpips=lpips(pc, tc) if lpips else None,
                  lpips_status='measured' if lpips else 'explicitly_skipped',
                  valid_fraction=float(valid.mean()))
    pb = (pm & ~morph(pm, band)) & valid
    gb = (mask & ~morph(mask, band)) & valid
    bu = (pb | gb).sum()
    result['boundary_iou'] = float((pb & gb).sum()/bu) if bu else None
    result['ed_r'], result['ed_r_status'] = (ed_r(pred, gt, pm, mask, valid, background, folder)
                                            if ed_r else (None, 'explicitly_skipped'))
    # Store the exact comparisons used for metrics, plus a silhouette overlay.
    def save(name, a):
        Image.fromarray(np.uint8(np.clip(a*255+.5, 0, 255))).save(folder/name)
    save('prediction_composite.png', pred)
    save('gt_composite.png', target)
    save('crop_prediction.png', pc)
    save('crop_gt.png', tc)
    overlay = gt*.4
    overlay[mask & valid] += np.array([0, .5, 0])
    overlay[pm & valid] += np.array([.5, 0, 0])
    save('silhouette_overlay.png', overlay)
    return result


def summarize(records):
    result = {}
    for split in ['reference', 'test']:
        rows = [r for r in records if r['split'] == split]
        if not rows:
            result[split] = {'status': 'not_available', 'views': 0}
            continue
        group = {'status': 'measured', 'views': len(rows), 'metrics': {}}
        for key, higher in [('fg_psnr_db', True), ('fg_mae', False), ('mask_iou', True),
                            ('foreground_precision', True), ('foreground_recall', True),
                            ('outside_alpha_per_gt_area', False), ('boundary_iou', True),
                            ('crop_ssim', True), ('crop_lpips', False), ('ed_r', False)]:
            values = [(r['index'], math.inf if key == 'fg_psnr_db' and r['fg_psnr_identical'] else r[key]) for r in rows]
            values = [(i, v) for i, v in values if v is not None]
            if not values:
                group['metrics'][key] = {'status': 'not_measured', 'measured_views': 0,
                                         'missing_views': len(rows)}
                continue
            worst = min(values, key=lambda x:x[1]) if higher else max(values, key=lambda x:x[1])
            mean = float(np.mean([v for _, v in values]))
            group['metrics'][key] = {'status': 'measured' if len(values) == len(rows) else 'partial',
                'missing_views': len(rows)-len(values), 'mean': mean if math.isfinite(mean) else None,
                'mean_is_infinite': not math.isfinite(mean), 'worst': worst[1] if math.isfinite(worst[1]) else None,
                'worst_is_infinite': not math.isfinite(worst[1]), 'worst_view': worst[0], 'measured_views': len(values)}
        result[split] = group
    return result
