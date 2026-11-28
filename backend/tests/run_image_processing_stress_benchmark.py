"""
Standalone heavy stress benchmark for AgriVision image processing.

This intentionally does not run in normal unittest discovery. Use it when you
want a heavier practical check:

    python tests/run_image_processing_stress_benchmark.py --frames 600
"""

import argparse
import json
import sys
import time
from pathlib import Path

import cv2
import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from image_processor import ImageProcessor


def synthetic_canopy(width, height, stress, necrosis, blur, brightness, noise, seed):
    rng = np.random.default_rng(seed)
    image = np.zeros((height, width, 3), dtype=np.uint8)
    image[:] = (45, 72, 59)

    canopy_count = max(8, int((width * height) / 12000))
    for _ in range(canopy_count):
        cx = int(rng.integers(35, width - 35))
        cy = int(rng.integers(35, height - 35))
        ax = int(rng.integers(max(18, width // 24), max(24, width // 10)))
        ay = int(rng.integers(max(14, height // 28), max(20, height // 10)))
        color = (
            int(48 + rng.integers(-10, 10)),
            int(150 + rng.integers(-14, 30)),
            int(58 + rng.integers(-10, 10)),
        )
        cv2.ellipse(image, (cx, cy), (ax, ay), float(rng.integers(0, 180)), 0, 360, color, -1)

    for _ in range(int(stress * canopy_count * 2.4)):
        cv2.circle(
            image,
            (int(rng.integers(20, width - 20)), int(rng.integers(20, height - 20))),
            int(rng.integers(max(7, width // 60), max(10, width // 22))),
            (38, 178, 198),
            -1,
        )

    for _ in range(int(necrosis * canopy_count * 2.0)):
        cv2.circle(
            image,
            (int(rng.integers(20, width - 20)), int(rng.integers(20, height - 20))),
            int(rng.integers(max(6, width // 70), max(9, width // 24))),
            (28, 70, 105),
            -1,
        )

    if noise:
        image = np.clip(image.astype(np.int16) + rng.normal(0, noise, image.shape), 0, 255).astype(np.uint8)
    if blur:
        kernel = blur if blur % 2 else blur + 1
        image = cv2.GaussianBlur(image, (kernel, kernel), 0)
    if brightness != 1.0:
        image = np.clip(image.astype(np.float32) * brightness, 0, 255).astype(np.uint8)

    return image


def percentile(values, p):
    if not values:
        return None
    return float(np.percentile(np.array(values, dtype=np.float64), p))


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--frames", type=int, default=600)
    parser.add_argument("--mode", choices=["cv", "both"], default="cv")
    parser.add_argument("--out", default="test_artifacts/image_processing_stress_benchmark.json")
    args = parser.parse_args()

    processor = ImageProcessor()
    processor.set_mode(args.mode)

    latencies = []
    health_scores = []
    yield_risks = []
    disease_risks = []
    failures = []
    severe_scores = []
    healthy_scores = []

    sizes = [(320, 240), (480, 360), (640, 480), (960, 540)]
    started = time.perf_counter()

    for idx in range(args.frames):
        width, height = sizes[idx % len(sizes)]
        severity_phase = idx % 12
        stress = min(0.85, severity_phase / 11.0)
        necrosis = min(0.65, max(0.0, (severity_phase - 3) / 12.0))
        blur = 0 if idx % 7 else 17
        brightness = 0.62 + (idx % 9) * 0.09
        noise = float((idx % 5) * 2.5)

        image = synthetic_canopy(width, height, stress, necrosis, blur, brightness, noise, seed=10_000 + idx)
        frame_started = time.perf_counter()
        try:
            _, results = processor.process_frame(image)
            cv_results = results.get("cv") or {}
            risk = cv_results.get("agronomic_risk", {})
            health = float(cv_results["overall_health_score"])
            yield_risk = float(risk["yield_risk_score"])
            disease_risk = float(risk["disease_risk_score"])
            health_scores.append(health)
            yield_risks.append(yield_risk)
            disease_risks.append(disease_risk)
            if stress < 0.15 and necrosis < 0.05:
                healthy_scores.append(health)
            if stress > 0.65 and necrosis > 0.25:
                severe_scores.append(health)
        except Exception as exc:  # pragma: no cover - benchmark output path
            failures.append({"frame": idx, "error": repr(exc)})
        finally:
            latencies.append((time.perf_counter() - frame_started) * 1000.0)

    elapsed = time.perf_counter() - started
    summary = {
        "frames_requested": args.frames,
        "frames_processed": len(health_scores),
        "failures": failures,
        "mode": args.mode,
        "elapsed_seconds": round(elapsed, 3),
        "latency_ms": {
            "mean": round(float(np.mean(latencies)), 3) if latencies else None,
            "p50": round(percentile(latencies, 50), 3) if latencies else None,
            "p95": round(percentile(latencies, 95), 3) if latencies else None,
            "max": round(float(np.max(latencies)), 3) if latencies else None,
        },
        "health_score": {
            "min": round(float(np.min(health_scores)), 3) if health_scores else None,
            "mean": round(float(np.mean(health_scores)), 3) if health_scores else None,
            "max": round(float(np.max(health_scores)), 3) if health_scores else None,
        },
        "risk_score": {
            "disease_max": round(float(np.max(disease_risks)), 3) if disease_risks else None,
            "yield_max": round(float(np.max(yield_risks)), 3) if yield_risks else None,
            "yield_mean": round(float(np.mean(yield_risks)), 3) if yield_risks else None,
        },
        "ranking_check": {
            "healthy_mean": round(float(np.mean(healthy_scores)), 3) if healthy_scores else None,
            "severe_mean": round(float(np.mean(severe_scores)), 3) if severe_scores else None,
            "healthy_above_severe": bool(healthy_scores and severe_scores and np.mean(healthy_scores) > np.mean(severe_scores)),
        },
    }

    if failures:
        raise SystemExit(json.dumps(summary, indent=2))
    if not summary["ranking_check"]["healthy_above_severe"]:
        raise SystemExit(json.dumps(summary, indent=2))

    out_path = Path(args.out)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(summary, indent=2), encoding="utf-8")
    print(json.dumps(summary, indent=2))


if __name__ == "__main__":
    main()
