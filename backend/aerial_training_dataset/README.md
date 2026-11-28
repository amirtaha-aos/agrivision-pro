# Aerial Apple Orchard Training Dataset

Place real top-down or high-oblique drone images here when you have labeled orchard footage.

Expected structure:

```text
aerial_training_dataset/
  images/
    healthy_001.jpg
    scab_001.jpg
  manifest.json
```

Each `manifest.json` item should label the dominant tree-canopy condition:

```json
{
  "samples": [
    {
      "image": "images/healthy_001.jpg",
      "label": "healthy_canopy"
    },
    {
      "image": "images/scab_001.jpg",
      "label": "chlorosis_or_scab"
    }
  ]
}
```

Supported labels:

- `healthy_canopy`
- `chlorosis_or_scab`
- `black_rot_or_necrosis`
- `cedar_rust_or_red_stress`
- `powdery_or_low_vigor`

Train/calibrate the aerial profile:

```bash
python train_aerial_orchard_profile.py --manifest aerial_training_dataset/manifest.json --output models/aerial_orchard_health_profile.json
```
