"""Locally trained research classifier with explicit domain and uncertainty output."""
from pathlib import Path
import threading

import cv2
import numpy as np
from PIL import Image

_lock=threading.Lock()
_loaded=None
_version=None


def classify_frame(frame,domain):
    global _loaded,_version
    path=Path(__file__).parent/'models/field_research/model.pt'
    if not path.exists():
        return dict(status='model_unavailable',field_validated=False)
    if min(frame.shape[:2])<96:
        return dict(status='insufficient_detail',field_validated=False)
    if domain == 'apple_canopy':
        return dict(status='outside_training_domain',field_validated=False)
    gray=cv2.cvtColor(frame,cv2.COLOR_BGR2GRAY)
    if np.std(gray)<10 or cv2.Laplacian(gray,cv2.CV_32F).var()<12:
        return dict(status='insufficient_detail',field_validated=False)
    import torch
    from torch import nn
    from torchvision import models,transforms

    with _lock:
        version=path.stat().st_mtime_ns
        if version!=_version:
            ckpt=torch.load(path,map_location='cpu',weights_only=True)
            base=models.mobilenet_v3_small(weights=None)
            extractor=nn.Sequential(base.features,base.avgpool,nn.Flatten())
            extractor.load_state_dict(ckpt['extractor'])
            head=nn.Sequential(nn.Linear(576,256),nn.ReLU(),nn.Dropout(.25),nn.Linear(256,len(ckpt['labels'])))
            head.load_state_dict(ckpt['head'])
            model=nn.Sequential(extractor,head).eval()
            transform=transforms.Compose([transforms.Resize((192,192)),transforms.ToTensor(),transforms.Normalize([.485,.456,.406],[.229,.224,.225])])
            _loaded=(model,transform,ckpt);_version=version
        model,transform,ckpt=_loaded
        tensor=transform(Image.fromarray(cv2.cvtColor(frame,cv2.COLOR_BGR2RGB))).unsqueeze(0)
        with torch.inference_mode():
            scores=model(tensor).softmax(1)[0]
        score,index=scores.max(0)
        label=ckpt['labels'][int(index)]
        compatible=label.startswith(domain+'/')
        status='review_candidate' if compatible and float(score)>=ckpt['threshold'] else 'uncertain'
        if status == 'review_candidate' and label.rsplit('/', 1)[-1] in ('health','healthy'):
            status = 'low_observed_concern'
    return dict(status=status,label=label,score=round(float(score),4),field_validated=False,
                    domain=domain,domain_match=compatible,
                    limitation='Research classifier. Close-leaf training does not establish disease diagnosis from aerial crowns.')
