"""Reproducible transfer learning with duplicate-group holdouts and stored metrics."""
import hashlib
import json
from pathlib import Path
import random
import time

import cv2
import numpy as np
from PIL import Image
import torch
from torch import nn
from torchvision import models, transforms

ROOT=Path(__file__).resolve().parent
DATA=ROOT/'datasets/research'
OUT=ROOT/'models/field_research'


def main():
    torch.set_num_threads(3)
    torch.manual_seed(20261118);random.seed(20261118);np.random.seed(20261118)
    OUT.mkdir(parents=True,exist_ok=True)
    manifest=json.loads((DATA/'manifest.json').read_text())
    records=manifest['images'];labels=sorted({r['crop']+'/'+r['label'] for r in records})
    net=models.mobilenet_v3_small(weights=models.MobileNet_V3_Small_Weights.IMAGENET1K_V1).eval()
    extractor=nn.Sequential(net.features,net.avgpool,nn.Flatten()).eval()
    preprocess=transforms.Compose([transforms.Resize((192,192)),transforms.ToTensor(),transforms.Normalize([.485,.456,.406],[.229,.224,.225])])
    # Keep exact and perceptually close duplicates in a single fold.
    hashes=[];parent=list(range(len(records)))
    def root(i):
        while parent[i]!=i:
            parent[i]=parent[parent[i]];i=parent[i]
        return i
    for i,r in enumerate(records):
        with Image.open(DATA/r['file']) as im:
            a=np.array(im.convert('L').resize((9,8)))
        bits=np.packbits(a[:,1:]>a[:,:-1]).tobytes();value=int.from_bytes(bits,'big');hashes.append(value)
        for j,previous in enumerate(hashes[:-1]):
            if r['sha256']==records[j]['sha256'] or (value^previous).bit_count()<=4:
                parent[root(i)]=root(j)
    folds={}
    for i in range(len(records)):
        group=root(i)
        token=int(hashlib.sha256(str(hashes[group]).encode()).hexdigest()[:8],16)%100
        folds[i]='train' if token<70 else 'validation' if token<85 else 'test'
    features=[];targets=[]
    started=time.time()
    with torch.inference_mode():
        for start in range(0,len(records),24):
            batch=[]
            for r in records[start:start+24]:
                with Image.open(DATA/r['file']) as im:
                    batch.append(preprocess(im.convert('RGB')))
                targets.append(labels.index(r['crop']+'/'+r['label']))
            features.append(extractor(torch.stack(batch)))
            print('Features',min(start+24,len(records)),'/',len(records),flush=True)
    x=torch.cat(features);y=torch.tensor(targets)
    indices={fold:torch.tensor([i for i in range(len(records)) if folds[i]==fold]) for fold in ['train','validation','test']}
    for label in range(len(labels)):
        if any(int((y[idx]==label).sum())<3 for idx in indices.values()):
            raise RuntimeError('Too few independent samples for '+labels[label])
    head=nn.Sequential(nn.Linear(576,256),nn.ReLU(),nn.Dropout(.25),nn.Linear(256,len(labels)))
    optimizer=torch.optim.AdamW(head.parameters(),lr=.001,weight_decay=.01)
    counts=torch.bincount(y[indices['train']],minlength=len(labels)).float()
    criterion=nn.CrossEntropyLoss(weight=counts.sum()/counts.clamp_min(1)/len(labels))
    best=math_inf=float('inf');best_state=None
    history=[]
    for epoch in range(70):
        head.train()
        order=indices['train'][torch.randperm(len(indices['train']))]
        for batch in order.split(64):
            optimizer.zero_grad();loss=criterion(head(x[batch]),y[batch]);loss.backward();optimizer.step()
        head.eval()
        with torch.no_grad():
            val_loss=float(criterion(head(x[indices['validation']]),y[indices['validation']]))
        history.append(dict(epoch=epoch+1,validation_loss=val_loss))
        if val_loss<best:
            best=val_loss;best_state={k:v.detach().clone() for k,v in head.state_dict().items()}
        if epoch%10==0:print('Epoch',epoch+1,'validation loss',round(val_loss,4),flush=True)
    head.load_state_dict(best_state);head.eval()
    with torch.no_grad():
        logits=head(x[indices['test']]);prob=logits.softmax(1);confidence,pred=prob.max(1);truth=y[indices['test']]
    confusion=np.zeros((len(labels),len(labels)),int)
    for a,b in zip(truth.tolist(),pred.tolist()):confusion[a,b]+=1
    metrics=[]
    for i,label in enumerate(labels):
        tp=int(confusion[i,i]);support=int(confusion[i].sum());precision=tp/max(1,int(confusion[:,i].sum()));recall=tp/max(1,support)
        metrics.append(dict(label=label,support=support,precision=precision,recall=recall,f1=2*precision*recall/max(1e-9,precision+recall)))
    # A declared abstention threshold is evaluated, not described as calibrated probability.
    accepted=confidence>=.85
    checkpoint=dict(extractor=extractor.state_dict(),head=best_state,labels=labels,input_size=192,threshold=.85)
    temp=OUT/'model.tmp';torch.save(checkpoint,temp);temp.replace(OUT/'model.pt')
    report=dict(status='development_model_trained',field_validated=False,architecture='ImageNet MobileNetV3-small frozen features + trained MLP',
                training_seconds=time.time()-started,counts={k:len(v) for k,v in indices.items()},
                test_accuracy=float((pred==truth).float().mean()),macro_f1=float(np.mean([m['f1'] for m in metrics])),
                acceptance_coverage=float(accepted.float().mean()),accepted_accuracy=float((pred[accepted]==truth[accepted]).float().mean()) if accepted.any() else None,
                classes=metrics,confusion_matrix=confusion.tolist(),history=history,sources=manifest['sources'],
                limitations=['Development cohort, up to 220 source images per class.',
                             'Grouped by dHash distance <=4 and exact SHA256; no farm/site IDs supplied for independent farm holdout.',
                             'Apple and soybean leaf classes require close leaf imagery. Drone crown diagnoses and Canadian field generalization are unvalidated.',
                             'Softmax scores are uncalibrated. Disease names are review candidates.',
                             'No plant-instance count ground truth in these classification datasets.'])
    (OUT/'evaluation.json').write_text(json.dumps(report,indent=2))
    (OUT/'split_manifest.json').write_text(json.dumps([dict(file=r['file'],fold=folds[i],group=root(i),sha256=r['sha256']) for i,r in enumerate(records)],indent=2))
    print(json.dumps({k:report[k] for k in ['status','counts','test_accuracy','macro_f1','training_seconds']}),flush=True)


if __name__=='__main__':main()
