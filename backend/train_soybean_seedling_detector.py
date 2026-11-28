"""Train an instance detector on the published train/val/test soybean plot split."""
import argparse
from dataclasses import dataclass
import hashlib
import json
from pathlib import Path
from statistics import mean
from time import perf_counter
from xml.etree import ElementTree

import cv2
import numpy as np
import torch

from apple_detection_evaluation import score_boxes, summarize
from apple_fruit_detector import AppleFruitNet, predict_boxes
from live_foliage import foliage_candidates
from refine_apple_fruit_uav import augmented_batch, loss_with_localization
from rgb_illumination import capture_quality
from soybean_seedling_detector import SOY_MAX_SIDE
from train_apple_fruit_uav import make_training_tiles
from train_soybean_plot_count import estimate_seedling_plot


@dataclass
class Plot:
    image: Path
    sha256: str
    size: tuple
    boxes: list

    def pixels(self):
        frame = cv2.imread(str(self.image))
        if frame is None or frame.shape[1::-1] != self.size:
            raise ValueError(f'Image and XML dimensions disagree: {self.image}')
        return frame


def read_plots(dataset, split):
    folder = dataset / 'data' / 'soybean_plot_xml' / split
    plots = []
    for path in sorted((folder / 'images').glob('*.jpg')):
        xml = ElementTree.parse(folder / 'labels' / f'{path.stem}.xml')
        width = int(xml.findtext('size/width'))
        height = int(xml.findtext('size/height'))
        boxes = []
        for obj in xml.findall('object'):
            if obj.findtext('name') != 's':
                raise ValueError(f'Unexpected object category: {path}')
            x1,y1,x2,y2 = [int(obj.findtext(f'bndbox/{coordinate}')) for coordinate in ('xmin','ymin','xmax','ymax')]
            if split == 'train' and (x1 == x2 or y1 == y2):
                print(f'Skipping degenerate training box in {path.name}', flush=True)
                continue
            if not (0 <= x1 < x2 <= width and 0 <= y1 < y2 <= height):
                raise ValueError(f'Out-of-bounds box: {path}')
            boxes.append([x1, y1, x2-x1, y2-y1])
        plots.append(Plot(path, hashlib.sha256(path.read_bytes()).hexdigest(), (width,height), boxes))
    if not plots:
        raise ValueError(f'Empty plot split: {split}')
    return plots


def evaluate(plots, model, thresholds, compare=False):
    records = []
    for plot in plots:
        raw = plot.pixels()
        width, height = plot.size
        start = perf_counter()
        proposed = predict_boxes(model, raw, min(thresholds), max_side=SOY_MAX_SIDE)
        duration = 1000 * (perf_counter()-start)
        modes = {
            str(threshold): dict(score_boxes([dict(box=box) for box, score in proposed if score>=threshold],
                                             plot.boxes, width, height), ms=duration)
            for threshold in thresholds
        }
        row = dict(file=plot.image.name, sha256=plot.sha256, modes=modes, quality_issues=capture_quality(raw)['issues'])
        if compare:
            start = perf_counter()
            previous = foliage_candidates(raw, tree=False)
            modes['previous_live'] = dict(score_boxes(previous, plot.boxes, width, height), ms=1000*(perf_counter()-start))
            regression = estimate_seedling_plot(raw)
            row['previous_plot_regressor'] = regression.get('seedlings')
        records.append(row)
    return records


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument('dataset', type=Path)
    cli.add_argument('--output', type=Path, required=True)
    cli.add_argument('--init', type=Path)
    cli.add_argument('--epochs', type=int, default=18)
    cli.add_argument('--device', default='cpu')
    cfg = cli.parse_args()
    cv2.setNumThreads(2)
    torch.set_num_threads(4)
    torch.manual_seed(1109)
    rng = np.random.default_rng(1109)
    train, val, test = [read_plots(cfg.dataset, label) for label in ('train','val','test')]
    if len({row.sha256 for row in train+val+test}) != len(train+val+test):
        cli.error('Repeated source image in the plot splits')
    tiles = make_training_tiles(train, max_side=SOY_MAX_SIDE)
    model = AppleFruitNet()
    if cfg.init:
        data = torch.load(cfg.init, map_location='cpu', weights_only=True)
        backbone = {key: value for key,value in data['state_dict'].items() if key.startswith(('stem.','context.'))}
        model.load_state_dict(backbone, strict=False)
    model.to(cfg.device)
    optimizer = torch.optim.AdamW(model.parameters(), lr=.0018)
    scheduler = torch.optim.lr_scheduler.CosineAnnealingLR(optimizer, cfg.epochs, eta_min=.00025)
    start = perf_counter()
    losses = []
    print('training',len(train),'plots',sum(len(row.boxes) for row in train),'seedling boxes',len(tiles),'tiles',flush=True)
    for epoch in range(cfg.epochs):
        model.train()
        permutation = rng.permutation(len(tiles))
        batch_losses = []
        for begin in range(0,len(tiles),24):
            imgs, heat, geometry = augmented_batch([tiles[i] for i in permutation[begin:begin+24]],rng,cfg.device)
            loss = loss_with_localization(*model(imgs),heat,geometry)
            optimizer.zero_grad()
            loss.backward()
            optimizer.step()
            batch_losses.append(float(loss.detach()))
        scheduler.step()
        losses.append(mean(batch_losses))
        print(f'epoch {epoch+1}/{cfg.epochs} loss {losses[-1]:.3f}',flush=True)
    training_seconds = perf_counter()-start
    model = model.cpu().eval()
    scores = [.12,.18,.22,.26,.30,.34,.40,.48,.56,.64]
    val_rows = evaluate(val,model,scores)
    selection = {score:summarize(val_rows,str(score)) for score in scores}
    best=max(scores,key=lambda score:(selection[score]['f1'] or 0, -selection[score]['count_mae']))
    rows = evaluate(test, model, [best], compare=True)
    report = {
        'source':'https://github.com/2xuexiao/V-MTL-PlotCounter-Agent',
        'paper':'https://www.mdpi.com/2072-4292/17/15/2688',
        'scope':'Published overhead RGB plot photos and XML boxes. Separate plots from the same study; no temporal identities.',
        'splits':{name:[dict(file=row.image.name, sha256=row.sha256, labels=len(row.boxes)) for row in plots]
                  for name,plots in [('train',train),('validation',val),('test',test)]},
        'training_seconds':training_seconds,'training_losses':losses,'score_threshold':best,'box_match_iou':.5,
        'validation_selection':selection,'test_rows':rows,
        'test': {'detector':summarize(rows,str(best)),'previous_live':summarize(rows,'previous_live'),
                 'previous_plot_regressor_mae':mean(abs(r['previous_plot_regressor']-r['modes'][str(best)]['annotated'])
                                                    for r in rows if r['previous_plot_regressor'] is not None)}
    }
    cfg.output.mkdir(parents=True,exist_ok=True)
    path = cfg.output/'soybean_seedlings_uav.pt'
    torch.save(dict(state_dict=model.state_dict(),score_threshold=best),path)
    report['weights_sha256']=hashlib.sha256(path.read_bytes()).hexdigest()
    (cfg.output/'soybean_seedlings_uav_evaluation.json').write_text(json.dumps(report,indent=2)+'\n')
    print(json.dumps(report['test'],indent=2),flush=True)


if __name__=='__main__':
    main()
