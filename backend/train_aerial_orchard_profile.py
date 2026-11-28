"""
Calibrate the aerial orchard health profile from labeled drone images.

This writes an experimental profile for the offline AerialOrchardAnalyzer
benchmarks. It uses OpenCV and NumPy and runs without GPU dependencies.
"""

import argparse
import json
from datetime import datetime
from pathlib import Path
from typing import Dict, List

import cv2
import numpy as np

from image_processor import AerialOrchardAnalyzer


SUPPORTED_LABELS = {
    "healthy_canopy",
    "chlorosis_or_scab",
    "black_rot_or_necrosis",
    "cedar_rust_or_red_stress",
    "powdery_or_low_vigor",
}


def _load_manifest(path: Path) -> List[Dict]:
    data = json.loads(path.read_text(encoding="utf-8"))
    samples = data.get("samples", [])
    if not samples:
        raise ValueError(f"No samples found in {path}")
    for item in samples:
        label = item.get("label")
        if label not in SUPPORTED_LABELS:
            raise ValueError(f"Unsupported label {label!r}; expected one of {sorted(SUPPORTED_LABELS)}")
    return samples


def _class_means(values: Dict[str, List[float]]) -> Dict[str, float]:
    return {
        label: float(np.mean(items)) if items else 0.0
        for label, items in values.items()
    }


def calibrate(manifest_path: Path, output_path: Path) -> Dict:
    analyzer = AerialOrchardAnalyzer(profile_path=str(output_path.with_suffix(".bootstrap-missing.json")))
    samples = _load_manifest(manifest_path)
    base_dir = manifest_path.parent

    signal_by_label: Dict[str, Dict[str, List[float]]] = {
        label: {
            "chlorosis_or_scab": [],
            "black_rot_or_necrosis": [],
            "cedar_rust_or_red_stress": [],
            "powdery_or_low_vigor": [],
        }
        for label in SUPPORTED_LABELS
    }
    health_by_label: Dict[str, List[float]] = {label: [] for label in SUPPORTED_LABELS}
    usable_count = 0

    for item in samples:
        image_path = base_dir / item["image"]
        frame = cv2.imread(str(image_path))
        if frame is None:
            raise ValueError(f"Could not read labeled image: {image_path}")

        _, result = analyzer.analyze(frame)
        if result["estimated_tree_count"] <= 0:
            continue

        usable_count += 1
        label = item["label"]
        health_by_label[label].append(float(result["average_tree_health"]))
        pressure = result["disease_signal_summary"].get("average_signal_pressure", {})
        for signal in signal_by_label[label]:
            signal_by_label[label][signal].append(float(pressure.get(signal, 0.0)))

    if usable_count < max(3, len(samples) // 3):
        raise ValueError("Too few usable aerial orchard images; add clearer labeled drone images.")

    healthy_mean = float(np.mean(health_by_label["healthy_canopy"])) if health_by_label["healthy_canopy"] else 97.0
    target_health = {
        "healthy_canopy": 97.0,
        "chlorosis_or_scab": 42.0,
        "black_rot_or_necrosis": 30.0,
        "cedar_rust_or_red_stress": 34.0,
        "powdery_or_low_vigor": 78.0,
    }

    signal_weights = dict(analyzer.DEFAULT_PROFILE["signal_weights"])
    for label in SUPPORTED_LABELS - {"healthy_canopy"}:
        means = _class_means(signal_by_label[label])
        own_signal = means.get(label, 0.0)
        if own_signal <= 0:
            continue
        observed = float(np.mean(health_by_label[label])) if health_by_label[label] else target_health[label]
        needed_drop = max(healthy_mean - target_health[label], healthy_mean - observed, 1.0)
        signal_weights[label] = round(float(np.clip(needed_drop / max(own_signal, 1.0), 0.55, 2.8)), 3)

    profile = dict(analyzer.DEFAULT_PROFILE)
    profile["version"] = "aerial-orchard-rgb-profile-v1"
    profile["model_type"] = "calibrated_aerial_rgb_profile"
    profile["training_source"] = str(manifest_path)
    profile["trained_at"] = datetime.now().isoformat()
    profile["training_samples"] = len(samples)
    profile["usable_training_samples"] = usable_count
    profile["signal_weights"] = signal_weights
    profile["class_health_means"] = {
        label: round(float(np.mean(values)), 2) if values else None
        for label, values in health_by_label.items()
    }

    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(json.dumps(profile, indent=2), encoding="utf-8")
    return profile


def main():
    parser = argparse.ArgumentParser(description="Calibrate aerial apple orchard health profile")
    parser.add_argument("--manifest", type=Path, required=True, help="Path to aerial_training_dataset/manifest.json")
    parser.add_argument("--output", type=Path, default=Path("models/aerial_orchard_health_profile.json"))
    args = parser.parse_args()

    profile = calibrate(args.manifest, args.output)
    print(f"Wrote {args.output}")
    print(f"usable_training_samples={profile['usable_training_samples']}")
    print(f"signal_weights={profile['signal_weights']}")


if __name__ == "__main__":
    main()
