"""Train a non-YOLO count regressor on the authors' whole-plot soybean split."""
import argparse
from pathlib import Path
import json
from functools import lru_cache

import cv2
import numpy as np
import torch
from torch import nn

from rgb_illumination import capture_quality

ROOT = Path(__file__).resolve().parent
MODEL_ROOT = ROOT/'models/field_research'
TILES = 4
RESOLUTION = 96
INFERENCE_METHOD = 'tile_flip_average'
# The published training plots' 80th-percentile values were 95–104 on an 8-bit scale.
COUNT_EXPOSURE_RANGE = (90, 115)


def image_tiles(frame):
    ys = np.linspace(0, frame.shape[0], TILES+1, dtype=int)
    xs = np.linspace(0, frame.shape[1], TILES+1, dtype=int)
    tiles = []
    for row in range(TILES):
        for col in range(TILES):
            patch = frame[ys[row]:ys[row+1], xs[col]:xs[col+1]]
            small = cv2.resize(patch, (RESOLUTION,RESOLUTION), interpolation=cv2.INTER_AREA)
            tiles.append(cv2.cvtColor(small,cv2.COLOR_BGR2RGB).transpose(2,0,1).copy())
    return tiles


@lru_cache(maxsize=1)
def load_count_model(version):
    checkpoint = torch.load(MODEL_ROOT/'soybean_count.pt', map_location='cpu', weights_only=True)
    net = model()
    net.load_state_dict(checkpoint['state_dict'])
    return net.eval()


def estimate_seedling_plot(frame):
    path = MODEL_ROOT/'soybean_count.pt'
    if not path.is_file():
        return dict(status='model_unavailable')
    if min(frame.shape[:2]) < 384:
        return dict(status='insufficient_detail')
    quality = capture_quality(frame)
    if not quality['issues']:
        stride = max(1, max(frame.shape[:2]) // 360)
        value = frame[::stride, ::stride].max(axis=2)
        exposure = float(np.percentile(value, 80))
        quality['exposure_p80'] = round(exposure, 1)
        if not COUNT_EXPOSURE_RANGE[0] <= exposure <= COUNT_EXPOSURE_RANGE[1]:
            quality['issues'].append('outside_count_exposure_range')
    if quality['issues']:
        return dict(status='recapture_required', field_validated=False, quality=quality)
    net = load_count_model(path.stat().st_mtime_ns)
    tensor = torch.from_numpy(np.array(image_tiles(frame))).float().div_(255)
    with torch.inference_mode():
        count = max(0, round(predict_plot_counts(net, tensor).item()))
    return dict(status='research_estimate', seedlings=count, field_validated=False,
                inference_method=INFERENCE_METHOD,
                scope='Single top-down RGB seedling plot at a scale similar to training; not whole-field inventory')


def load_split(root, split):
    directory = root/'data/soybean_plot_xml'
    images, counts, plot_names = [], [], []
    for photo in sorted((directory/split/'images').glob('*.jpg')):
        labels = directory/'labels_yolo'/split/(photo.stem+'.txt')
        centers = np.loadtxt(labels, ndmin=2)[:, 1:3]
        frame = cv2.imread(str(photo))
        if frame is None or not np.isfinite(centers).all() or np.any((centers<0)|(centers>1)):
            raise ValueError(f'Invalid plot sample {photo.name}')
        rowcol = np.clip((centers[:, ::-1]*TILES).astype(int), 0, TILES-1)
        per_tile = np.zeros((TILES,TILES), dtype=np.float32)
        np.add.at(per_tile, (rowcol[:,0],rowcol[:,1]), 1)
        images.extend(image_tiles(frame))
        counts.extend(per_tile.ravel())
        plot_names.append(photo.name)
    if not plot_names:
        raise ValueError('No plots for '+split)
    return torch.from_numpy(np.array(images)).float().div_(255), torch.tensor(counts), plot_names


def model():
    return nn.Sequential(
        nn.Conv2d(3,16,5,stride=2,padding=2), nn.BatchNorm2d(16), nn.ReLU(),
        nn.Conv2d(16,32,3,stride=2,padding=1), nn.BatchNorm2d(32), nn.ReLU(),
        nn.Conv2d(32,48,3,stride=2,padding=1), nn.BatchNorm2d(48), nn.ReLU(),
        nn.Conv2d(48,64,3,stride=2,padding=1), nn.ReLU(),
        nn.AdaptiveAvgPool2d((2,2)), nn.Flatten(), nn.Linear(256,1), nn.Softplus())


def plot_counts(output):
    return output.view(-1,TILES*TILES).sum(1)


def predict_plot_counts(net, tiles):
    # Flips preserve the plot total and were used to augment training tiles.
    counts = [plot_counts(net(tiles))]
    for axes in ((-1,), (-2,), (-1, -2)):
        counts.append(plot_counts(net(tiles.flip(axes))))
    return torch.stack(counts).mean(0)


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('source', type=Path, help='Local copy of authors repository')
    parser.add_argument('--revision',required=True, help='Git revision of source data')
    args=parser.parse_args()
    torch.manual_seed(20261119)
    torch.set_num_threads(3)
    splits={name:load_split(args.source,name) for name in ('train','val','test')}
    ids=[set(names) for _,_,names in splits.values()]
    if any(ids[i]&ids[j] for i,j in [(0,1),(0,2),(1,2)]):
        raise ValueError('Dataset contains plot overlap between splits')
    train_x,train_y,_=splits['train']
    val_x,val_y,_=splits['val']
    net=model()
    optimizer=torch.optim.AdamW(net.parameters(),lr=.001)
    best_error=float('inf')
    for epoch in range(24):
        net.train()
        for i in torch.randperm(len(train_y)).split(32):
            x=train_x[i]
            if torch.rand(())<.5:
                x=x.flip(-1)
            if torch.rand(())<.5:
                x=x.flip(-2)
            optimizer.zero_grad()
            loss=nn.functional.smooth_l1_loss(net(x).view(-1),train_y[i],beta=2)
            loss.backward()
            optimizer.step()
        net.eval()
        with torch.inference_mode():
            error=(plot_counts(net(val_x))-plot_counts(val_y)).abs().mean().item()
        if error<best_error:
            best_error=error
            best_state={k:v.detach().clone() for k,v in net.state_dict().items()}
            best_epoch=epoch+1
        if epoch%4==0:
            print('Epoch',epoch+1,'validation plot MAE',round(error,2),flush=True)
    net.load_state_dict(best_state)
    test_x,test_y,names=splits['test']
    with torch.inference_mode():
        val_actual=plot_counts(val_y)
        val_error=(predict_plot_counts(net,val_x)-val_actual).abs().mean().item()
        predicted=predict_plot_counts(net,test_x)
        actual=plot_counts(test_y)
        single_orientation_error=plot_counts(net(test_x))-actual
    residual=predicted-actual
    baseline=plot_counts(train_y).mean()
    report=dict(
        source='https://github.com/2xuexiao/V-MTL-PlotCounter-Agent',
        paper='https://doi.org/10.3390/rs17152688', revision=args.revision,
        status='research_plot_count_trained', field_validated=False,
        plots={k:len(v[2]) for k,v in splits.items()}, best_epoch=best_epoch,
        inference_method=INFERENCE_METHOD, validation_mae=val_error,
        count_exposure_p80_range=list(COUNT_EXPOSURE_RANGE),
        test_mae=residual.abs().mean().item(), test_rmse=residual.square().mean().sqrt().item(),
        test_bias=residual.mean().item(),
        single_orientation_baseline=dict(
            validation_mae=best_error, test_mae=single_orientation_error.abs().mean().item(),
            test_rmse=single_orientation_error.square().mean().sqrt().item(),
            test_bias=single_orientation_error.mean().item(),
        ),
        train_mean_baseline_mae=(actual-baseline).abs().mean().item(),
        test_plots=[dict(file=n,predicted=round(float(p),2),label=int(a)) for n,p,a in zip(names,predicted,actual)],
        limits=['Published held-out plots from the same dataset. RGB top-down seedling plots only.',
                'Counts depend on scale, crop stage and framing. No independent Canadian farm validation.',
                'The model predicts plot totals, without individual plant locations.'])
    MODEL_ROOT.mkdir(parents=True,exist_ok=True)
    torch.save(dict(state_dict=best_state,tiles=TILES,resolution=RESOLUTION),MODEL_ROOT/'soybean_count.pt')
    (MODEL_ROOT/'soybean_count_evaluation.json').write_text(json.dumps(report,indent=2))
    print(json.dumps(report,ensure_ascii=False),flush=True)


if __name__=='__main__':
    main()
