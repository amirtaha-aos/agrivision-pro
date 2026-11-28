"""Evaluate held-out count/yield predictions; never treat synthetic tests as field accuracy.

Input JSON: {"training_groups": [...], "quantity": "yield_kg_ha" or "object_count",
"records": [{"group": "field-season", "crop": "apple", "actual": 123,
"predicted": 120 or null}]}. Null predictions are abstentions.
"""
import argparse
import json
import math
from pathlib import Path

def evaluate(payload):
    if payload.get('quantity') not in {'yield_kg_ha', 'object_count'}:
        raise ValueError('Declare quantity as yield_kg_ha or object_count')
    if 'training_groups' not in payload:
        raise ValueError('Declare training_groups so field-season leakage can be checked')
    training = set(payload['training_groups'])
    records = payload.get('records', [])
    if not records:
        raise ValueError('No independent validation records supplied')
    for r in records:
        if not r.get('group') or r['group'] in training:
            raise ValueError('Validation groups must be independent of training groups')
        if r.get('crop') not in {'apple','soybean'}:
            raise ValueError('Invalid crop')
        for key in ['actual','predicted']:
            value=r[key]
            if key == 'predicted' and value is None:
                continue
            if isinstance(value,bool) or not isinstance(value,(int,float)) or not math.isfinite(value) or value < 0:
                raise ValueError(f'{key} must be a finite non-negative number')
    def metrics(rows):
        accepted=[r for r in rows if r['predicted'] is not None]
        errors=[r['predicted']-r['actual'] for r in accepted]
        return dict(n=len(rows), predicted_n=len(accepted), coverage=len(accepted)/len(rows),
            independent_groups=len({r['group'] for r in rows}),
            mae=sum(abs(e) for e in errors)/len(errors) if errors else None,
            rmse=math.sqrt(sum(e*e for e in errors)/len(errors)) if errors else None,
            bias=sum(errors)/len(errors) if errors else None,
            note='Accuracy on accepted observations only; report coverage alongside errors. Adjacent video frames are not independent validation plots.')
    return dict(quantity=payload['quantity'], by_crop={crop:metrics([r for r in records if r['crop']==crop]) for crop in sorted({r['crop'] for r in records})})

if __name__ == '__main__':
    parser=argparse.ArgumentParser()
    parser.add_argument('validation_json',type=Path)
    args=parser.parse_args()
    print(json.dumps(evaluate(json.loads(args.validation_json.read_text())),indent=2,allow_nan=False))
