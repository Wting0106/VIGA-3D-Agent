"""Rigid foreground embedding distance; independent Asset Harvester-style implementation.

Reference algorithm: NVIDIA/asset-harvester, benchmark/embedding_metrics.py.
Our version records empty foreground as unavailable (upstream assigns zero),
and respects the evaluation valid/ignore domain. It is a versioned local protocol,
not a claim of numerically identical leaderboard scores.
"""
import hashlib
import json
from importlib.metadata import version
from pathlib import Path

import numpy as np
from PIL import Image

MODEL_ID = 'facebook/dinov3-vith16plus-pretrain-lvd1689m'
ALGORITHM = 'asset-harvester-style-ed-r-v1'


def file_hash(path):
    h = hashlib.sha256()
    with Path(path).open('rb') as stream:
        for block in iter(lambda: stream.read(1024*1024), b''):
            h.update(block)
    return h.hexdigest()


def prepare_weights(destination, revision='main'):
    """Explicit download only; HF gated-model access must already be granted."""
    from huggingface_hub import snapshot_download
    from huggingface_hub.errors import GatedRepoError
    destination = Path(destination).resolve()
    try:
        snapshot_download(MODEL_ID, revision=revision, local_dir=str(destination),
                          allow_patterns=['config.json', '*.safetensors', '*.safetensors.index.json'])
    except GatedRepoError as exc:
        raise ValueError('ED-R official DINOv3 weights require access approval at '
                         f'https://huggingface.co/{MODEL_ID} and `hf auth login`; '
                         'then rerun prepare-ed-r. No substitute/random weights will be used.') from exc
    files = sorted([destination/'config.json', *destination.glob('*.safetensors'),
                    *destination.glob('*.safetensors.index.json')])
    if len(files) < 2:
        raise ValueError('DINOv3 download incomplete: config and pretrained weights required')
    manifest = dict(model_id=MODEL_ID, requested_revision=revision,
                    files={p.name: file_hash(p) for p in files})
    (destination/'benchmark_model.json').write_text(json.dumps(manifest, indent=2)+'\n')


def foreground_crop(rgb, mask):
    """Five-percent bbox padding, square when the frame permits; no pose fitting."""
    y, x = np.where(mask)
    if not len(x):
        return None
    h, w = mask.shape
    x0, x1, y0, y1 = int(x.min()), int(x.max()+1), int(y.min()), int(y.max()+1)
    pad = int(max(x1-x0, y1-y0)*.05)
    x0, x1, y0, y1 = max(0, x0-pad), min(w, x1+pad), max(0, y0-pad), min(h, y1+pad)
    width, height = x1-x0, y1-y0
    if height > width:
        x0 = max(0, x0-(height-width)//2)
        x1 = min(w, x0+height)
        x0 = max(0, x1-height)
    elif width > height:
        y0 = max(0, y0-(width-height)//2)
        y1 = min(h, y0+width)
        y0 = max(0, y1-width)
    image = Image.fromarray(np.uint8(np.clip(rgb*255, 0, 255))[y0:y1, x0:x1])
    silhouette = Image.fromarray(mask[y0:y1, x0:x1].astype('uint8')*255)
    return (np.array(image.resize((256, 256), Image.Resampling.BILINEAR)),
            np.array(silhouette.resize((256, 256), Image.Resampling.NEAREST)) > 127)


def prepare_pair(pred, gt, predicted_mask, gt_mask, valid, background):
    import cv2
    gm = cv2.erode(gt_mask.astype('uint8'), cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (11, 11))) > 0
    gm &= valid
    pm = predicted_mask & valid
    if not gm.any():
        return None, 'empty_gt_after_erosion'
    if not pm.any():
        return None, 'empty_prediction'
    gt = np.where(gm[..., None], gt, background)
    pred = np.where(valid[..., None], pred, background)
    # Match the reference edge-padding policy for the rendered foreground.
    y, x = np.where(pm)
    need = int(max(y.max()-y.min()+1, x.max()-x.min()+1)*.05)+1
    h, w = pm.shape
    if min(y.min(), x.min(), h-1-y.max(), w-1-x.max()) < need:
        padded = np.empty((h+2*need, w+2*need, 3), dtype=pred.dtype)
        padded[:] = background
        padded[need:need+h, need:need+w] = pred
        pred = padded
        pm = np.pad(pm, need)
    return (foreground_crop(pred, pm), foreground_crop(gt, gm)), 'prepared'


class EDR:
    def __init__(self, model_path):
        import torch
        from transformers import AutoModel
        root = Path(model_path).resolve()
        manifest_path = root/'benchmark_model.json'
        if not manifest_path.is_file():
            raise ValueError('ED-R weights missing; run prepare-ed-r after obtaining HF DINOv3 access, '
                             'or explicitly --skip-ed-r for a partial evaluation')
        manifest = json.loads(manifest_path.read_text())
        files = manifest.get('files', {})
        if (manifest.get('model_id') != MODEL_ID or 'config.json' not in files
                or not any(name.endswith('.safetensors') for name in files)):
            raise ValueError('ED-R requires the official DINOv3 ViT-H+ pretrained manifest')
        for name, expected in files.items():
            if Path(name).name != name or file_hash(root/name) != expected:
                raise ValueError('ED-R checkpoint checksum mismatch: '+name)
        torch.set_num_threads(2)
        self.torch = torch
        self.model = AutoModel.from_pretrained(root, local_files_only=True, use_safetensors=True).cpu().eval()
        if self.model.config.model_type != 'dinov3_vit' or self.model.config.patch_size != 16:
            raise ValueError('ED-R expected DINOv3 ViT with 16-pixel patches')
        self.versions = dict(algorithm=ALGORITHM, model_id=MODEL_ID, checkpoint=manifest,
                             input_size=256, gt_erosion='11x11 ellipse', crop_padding=.05,
                             pooling='foreground mean of final patch tokens; CLS/register tokens excluded',
                             device='cpu', torch=version('torch'), transformers=version('transformers'),
                             opencv=version('opencv-python-headless'))

    def embedding(self, image, mask):
        import cv2
        torch = self.torch
        x = torch.from_numpy(np.ascontiguousarray(image.transpose(2, 0, 1), dtype=np.float32))/255
        x = (x-torch.tensor([.485, .456, .406])[:, None, None])/torch.tensor([.229, .224, .225])[:, None, None]
        with torch.inference_mode():
            tokens = self.model(pixel_values=x.unsqueeze(0)).last_hidden_state[0]
        tokens = tokens[1+getattr(self.model.config, 'num_register_tokens', 0):]
        side = 256//self.model.config.patch_size
        if tokens.shape[0] != side*side:
            raise ValueError('Unexpected DINOv3 patch layout')
        reduced = cv2.resize(mask.astype('uint8'), (side, side), interpolation=cv2.INTER_NEAREST).astype(bool).ravel()
        if not reduced.any():
            return None
        return tokens[torch.from_numpy(reduced)].mean(dim=0).float()

    def __call__(self, pred, gt, pm, gm, valid, background, folder):
        pair, status = prepare_pair(pred, gt, pm, gm, valid, background)
        if pair is None:
            return None, status
        for name, (rgb, mask) in zip(['prediction', 'gt'], pair):
            Image.fromarray(rgb).save(Path(folder)/f'ed_r_{name}.png')
            Image.fromarray(mask.astype('uint8')*255).save(Path(folder)/f'ed_r_{name}_mask.png')
        a, b = [self.embedding(*item) for item in pair]
        if a is None or b is None:
            return None, 'empty_patch_foreground'
        if a.norm().item() == 0 or b.norm().item() == 0:
            return None, 'zero_feature_norm'
        distance = float(1-self.torch.nn.functional.cosine_similarity(a[None], b[None]).item())
        if not np.isfinite(distance):
            raise ValueError('Nonfinite ED-R feature distance')
        return min(2., max(0., distance)), 'measured'
