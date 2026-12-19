import asyncio
import json
from tempfile import TemporaryDirectory
import math
import time
import unittest
from unittest.mock import patch
from pathlib import Path

import cv2
import numpy as np

from crop_health_detector import CropHealthDetector
from farm_mission_controller import FarmMissionController
from image_processor import (
    AerialOrchardAnalyzer,
    FramePreprocessor,
    FrameQualityAnalyzer,
    ImageProcessor,
    TraditionalCVAnalyzer,
    _clamp,
    _aerial_profile_result,
    get_aerial_model_info,
    run_aerial_test_samples,
)


def synthetic_canopy(
    width=640,
    height=480,
    stress=0.0,
    necrosis=0.0,
    blur=0,
    brightness=1.0,
    noise=0.0,
    seed=7,
):
    """Create deterministic field-like RGB/BGR imagery for repeatable stress tests."""
    rng = np.random.default_rng(seed)
    image = np.zeros((height, width, 3), dtype=np.uint8)
    image[:] = (48, 76, 62)

    for _ in range(22):
        cx = int(rng.integers(45, width - 45))
        cy = int(rng.integers(45, height - 45))
        ax = int(rng.integers(35, 85))
        ay = int(rng.integers(24, 64))
        color = (
            int(48 + rng.integers(-8, 8)),
            int(148 + rng.integers(-10, 28)),
            int(56 + rng.integers(-8, 8)),
        )
        cv2.ellipse(image, (cx, cy), (ax, ay), float(rng.integers(0, 180)), 0, 360, color, -1)

    for _ in range(int(stress * 48)):
        cx = int(rng.integers(30, width - 30))
        cy = int(rng.integers(30, height - 30))
        radius = int(rng.integers(12, 34))
        cv2.circle(image, (cx, cy), radius, (38, 178, 198), -1)

    for _ in range(int(necrosis * 42)):
        cx = int(rng.integers(30, width - 30))
        cy = int(rng.integers(30, height - 30))
        radius = int(rng.integers(10, 32))
        cv2.circle(image, (cx, cy), radius, (28, 70, 105), -1)

    if noise:
        image = np.clip(image.astype(np.int16) + rng.normal(0, noise, image.shape), 0, 255).astype(np.uint8)
    if blur:
        kernel = blur if blur % 2 else blur + 1
        image = cv2.GaussianBlur(image, (kernel, kernel), 0)
    if brightness != 1.0:
        image = np.clip(image.astype(np.float32) * brightness, 0, 255).astype(np.uint8)

    return image


def synthetic_high_altitude_orchard(
    width=960,
    height=640,
    stress=0.0,
    seed=42,
    disease="mixed",
    severity=None,
    brightness=1.0,
    altitude_scale=1.0,
):
    """Create deterministic top-down orchard footage with small apple-tree crowns."""
    rng = np.random.default_rng(seed)
    severity = float(stress if severity is None else severity)
    image = np.zeros((height, width, 3), dtype=np.uint8)
    image[:] = (74, 96, 84)

    crown_radius = max(20, int(38 * altitude_scale))
    row_step = max(78, int(112 * altitude_scale))
    col_step = max(84, int(120 * altitude_scale))
    spot_palette = {
        "chlorosis_or_scab": [(38, 178, 205), (42, 160, 190)],
        "black_rot_or_necrosis": [(24, 42, 58), (18, 34, 48)],
        "cedar_rust_or_red_stress": [(20, 96, 220), (35, 135, 235)],
        "powdery_or_low_vigor": [(168, 184, 166), (142, 162, 142)],
        "mixed": [(38, 178, 205), (22, 58, 95), (20, 96, 220), (168, 184, 166)],
    }
    colors = spot_palette.get(disease, spot_palette["mixed"])

    for row_y in range(90, height - 70, row_step):
        for col_x in range(90, width - 70, col_step):
            cx = col_x + int(rng.integers(-7, 8))
            cy = row_y + int(rng.integers(-7, 8))
            cv2.circle(image, (cx, cy), crown_radius, (42, 145, 54), -1)
            cv2.circle(image, (cx - 8, cy - 8), max(12, int(crown_radius * 0.63)), (48, 170, 60), -1)

            affected = disease != "healthy" and rng.random() < max(0.08, severity)
            for idx in range(1 + int(severity * 7)):
                if not affected:
                    break
                color = colors[idx % len(colors)]
                center = (
                    cx + int(rng.integers(-int(crown_radius * 0.68), int(crown_radius * 0.68) + 1)),
                    cy + int(rng.integers(-int(crown_radius * 0.68), int(crown_radius * 0.68) + 1)),
                )
                cv2.circle(image, center, int(rng.integers(max(5, crown_radius // 5), max(7, crown_radius // 2))), color, -1)

    image = cv2.GaussianBlur(image, (3, 3), 0)
    if brightness != 1.0:
        image = np.clip(image.astype(np.float32) * brightness, 0, 255).astype(np.uint8)
    return image


class ImageProcessingHeavyTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.preprocessor = FramePreprocessor()
        cls.quality = FrameQualityAnalyzer()
        cls.cv_analyzer = TraditionalCVAnalyzer()

    def analyze_cv(self, image):
        quality = self.quality.analyze(image)
        enhanced, metadata = self.preprocessor.enhance(image)
        _, result = self.cv_analyzer.analyze(enhanced, quality_metrics=quality, preprocessing_metadata=metadata)
        return quality, result

    def test_health_and_risk_rank_severe_canopy_below_healthy(self):
        healthy = synthetic_canopy(seed=11)
        severe = synthetic_canopy(stress=0.60, necrosis=0.38, seed=11)

        _, healthy_result = self.analyze_cv(healthy)
        _, severe_result = self.analyze_cv(severe)

        self.assertGreater(
            healthy_result["overall_health_score"],
            severe_result["overall_health_score"] + 20,
            (healthy_result, severe_result),
        )
        self.assertGreater(
            severe_result["agronomic_risk"]["disease_risk_score"],
            healthy_result["agronomic_risk"]["disease_risk_score"] + 25,
            (healthy_result, severe_result),
        )
        self.assertGreaterEqual(severe_result["vegetation_analysis"]["stress_hotspot_count"], 3)
        self.assertIn(severe_result["agronomic_risk"]["yield_risk_level"], {"Moderate", "High", "Very High"})

    def test_quality_analyzer_penalizes_blur_and_bad_exposure(self):
        crisp = synthetic_canopy(seed=13)
        blurred = synthetic_canopy(seed=13, blur=31)
        underexposed = synthetic_canopy(seed=13, brightness=0.34)

        crisp_quality = self.quality.analyze(crisp)
        blur_quality = self.quality.analyze(blurred)
        dark_quality = self.quality.analyze(underexposed)

        self.assertGreater(crisp_quality["blur_score"], blur_quality["blur_score"] * 3)
        self.assertLess(blur_quality["quality_score"], crisp_quality["quality_score"])
        self.assertIn("underexposed", dark_quality["issues"])
        self.assertLess(dark_quality["quality_score"], crisp_quality["quality_score"])

    def test_unified_processor_both_mode_returns_fusion_and_risk(self):
        processor = ImageProcessor()
        processor.set_mode("cv")
        image = synthetic_canopy(stress=0.45, necrosis=0.22, seed=17)

        processed, results = processor.process_frame(image, mode="both")
        self.assertEqual(processor.mode, "cv")

        self.assertEqual(processed.shape[0], image.shape[0])
        self.assertEqual(processed.shape[1], image.shape[1] * 2)
        self.assertIn("fusion", results)
        self.assertIn("agronomic_risk", results["cv"])
        self.assertGreaterEqual(results["fusion"]["analysis_confidence"], 0)
        self.assertLessEqual(results["fusion"]["analysis_confidence"], 100)

    def test_crop_health_detector_fallback_reports_agronomic_risk(self):
        detector = CropHealthDetector()
        healthy = synthetic_canopy(seed=23)
        severe = synthetic_canopy(stress=0.65, necrosis=0.42, seed=23)

        healthy_result = detector.detect_diseases(healthy, "apple", use_preprocessing=True)
        severe_result = detector.detect_diseases(severe, "apple", use_preprocessing=True)

        self.assertTrue(healthy_result["fallback_used"])
        self.assertTrue(severe_result["fallback_used"])
        self.assertIn("agronomic_risk", severe_result)
        self.assertGreater(
            severe_result["agronomic_risk"]["disease_risk_score"],
            healthy_result["agronomic_risk"]["disease_risk_score"] + 20,
            (healthy_result, severe_result),
        )
        self.assertLess(severe_result["health_percentage"], healthy_result["health_percentage"])

    def test_batch_stress_no_nan_or_out_of_range(self):
        processor = ImageProcessor()
        processor.set_mode("cv")
        started = time.perf_counter()
        scores = []

        for idx in range(80):
            image = synthetic_canopy(
                width=320,
                height=240,
                stress=(idx % 9) / 12.0,
                necrosis=(idx % 7) / 15.0,
                blur=0 if idx % 5 else 13,
                brightness=0.72 + (idx % 6) * 0.11,
                noise=(idx % 4) * 3.0,
                seed=1000 + idx,
            )
            _, results = processor.process_frame(image)
            score = results["cv"]["overall_health_score"]
            risk = results["cv"]["agronomic_risk"]["yield_risk_score"]
            confidence = results["cv"]["analysis_confidence"]
            for value in (score, risk, confidence):
                self.assertTrue(math.isfinite(value))
                self.assertGreaterEqual(value, 0)
                self.assertLessEqual(value, 100)
            scores.append(score)

        elapsed = time.perf_counter() - started
        self.assertLess(elapsed, 45.0, f"Batch CV stress test too slow: {elapsed:.2f}s")
        self.assertGreater(max(scores) - min(scores), 15.0, "Synthetic stress ladder should move health scores")

    def test_operational_aerial_samples_use_rgb_observations(self):
        with patch.object(AerialOrchardAnalyzer, "analyze", side_effect=AssertionError("offline calibration called")):
            samples = asyncio.run(run_aerial_test_samples())
            model = asyncio.run(get_aerial_model_info())

        self.assertEqual(model["model"]["method"], "rgb_canopy_candidates")
        self.assertIsNone(model["model"]["trained_model"])
        self.assertGreaterEqual(len(samples["results"]), 4)
        for item in samples["results"]:
            result = item["results"]
            self.assertFalse(result["field_validated"])
            self.assertIsNone(result["diagnosis"])
            self.assertEqual(result["visible_candidates"], len(result["candidates"]))
            self.assertGreater(result["visible_candidates"], 0)
            self.assertNotIn("average_tree_health", result)

        dark_frame = np.zeros((100, 120, 3), dtype=np.uint8)
        self.assertEqual(_aerial_profile_result(dark_frame, profile="off"), (None, None))
        annotated, result = _aerial_profile_result(dark_frame, profile="on")
        self.assertIsNone(annotated)
        self.assertEqual(result["status"], "insufficient_detail")
        self.assertEqual(result["visible_candidates"], 0)
        self.assertIn("underexposed", result["image_quality"]["issues"])

    def test_aerial_orchard_analyzer_runs_real_high_view_samples(self):
        analyzer = AerialOrchardAnalyzer()
        base = Path(__file__).resolve().parents[1] / "test_assets" / "real_aerial_orchard"
        sample_paths = sorted(base.glob("*.jpg"))
        self.assertGreaterEqual(len(sample_paths), 4)

        usable = 0
        for path in sample_paths:
            frame = cv2.imread(str(path))
            self.assertIsNotNone(frame, path)
            _, result = analyzer.analyze(frame)
            for value in (
                result["average_tree_health"],
                result["analysis_confidence"],
                result["canopy_coverage_percentage"],
            ):
                self.assertTrue(math.isfinite(value), (path.name, result))
                self.assertGreaterEqual(value, 0)
                self.assertLessEqual(value, 100)
            if analyzer.is_reliable_aerial_scene(result, profile="auto"):
                usable += 1

        self.assertGreaterEqual(usable, 3, "Most real orchard samples should trigger aerial health mode")

    def test_missing_or_invalid_calibration_keeps_offline_defaults_unloaded(self):
        with TemporaryDirectory() as directory:
            path = Path(directory) / "orchard.json"
            bad_weights = {**AerialOrchardAnalyzer.DEFAULT_PROFILE, "signal_weights": []}
            for data in (None, b"{", b"[]", b"{}", b"\xff", json.dumps(bad_weights).encode(),
                         json.dumps(dict(AerialOrchardAnalyzer.DEFAULT_PROFILE, health_bias=float("nan"))).encode()):
                with self.subTest(data=data):
                    if data is not None:
                        path.write_bytes(data)
                    analyzer = AerialOrchardAnalyzer(str(path))
                    self.assertFalse(analyzer.model_info["loaded"])
                    self.assertIsNone(analyzer.model_info["path"])
                    self.assertEqual(analyzer.profile, AerialOrchardAnalyzer.DEFAULT_PROFILE)

    def test_aerial_orchard_profile_model_is_loaded(self):
        # Exercise the offline loader independently of any locally installed weights.
        with TemporaryDirectory() as directory:
            path = Path(directory) / "orchard.json"
            path.write_text(json.dumps(dict(AerialOrchardAnalyzer.DEFAULT_PROFILE,
                                            training_source="offline-test", health_bias=53.0)))
            analyzer = AerialOrchardAnalyzer(str(path))
        self.assertEqual(analyzer.model_info["training_source"], "offline-test")
        self.assertEqual(analyzer.profile["health_bias"], 53.0)
        image = synthetic_high_altitude_orchard(disease="black_rot_or_necrosis", severity=0.7, seed=9150)
        _, result = analyzer.analyze(image)

        self.assertTrue(result["model"]["loaded"])
        self.assertEqual(result["model"]["model_type"], "calibrated_aerial_rgb_profile")
        self.assertIn("disease_signal_summary", result)
        self.assertIn(
            result["disease_signal_summary"]["dominant_signature"],
            {"black_rot_or_necrosis", "chlorosis_or_scab", "cedar_rust_or_red_stress", "powdery_or_low_vigor"}
        )

    def test_apple_mission_report_preserves_observations_without_fake_diagnosis_or_contour(self):
        controller = FarmMissionController(crop_type="apple")
        controller.mission_data["mission_id"] = "TEST_APPLE_MISSION"
        controller.mission_data["flight_altitude"] = 18
        controller.mission_data["farm_area_hectares"] = 1.0
        controller.configure_capture_source("real_metadata", "grid_meters")

        path = Path(__file__).resolve().parents[1] / "test_assets" / "real_aerial_orchard" / "apple_orchard_geograph.jpg"
        image = cv2.imread(str(path))
        self.assertIsNotNone(image)
        result = controller.process_captured_image(
            image,
            {"x": 50.0, "y": 75.0},
            capture_metadata={
                "filename": "apple-flight-001.jpg",
                "position_source": "real_metadata",
                "timestamp": "2026-05-24T00:00:00",
                "analysis_summary": {"health_score": 100}
            }
        )
        report = controller.generate_mission_report()

        self.assertIsNone(result["trees_found"])
        self.assertIsNone(report["farm_summary"]["total_trees"])
        self.assertGreater(result["visible_canopy_candidates"], 0)
        self.assertEqual(report["farm_summary"]["visible_canopy_candidates"], result["visible_canopy_candidates"])
        self.assertIsNone(report["visualizations"]["contour_3d"])
        self.assertEqual(report["disease_distribution"], {})
        self.assertEqual(report["recommendations"], [])
        self.assertEqual(report["tree_log"], [])
        self.assertNotIn("analysis_summary", report["image_log"][0])
        observation = report["image_log"][0]["canopy_observations"]
        self.assertFalse(observation["georeferenced"])
        self.assertTrue(controller.generate_pdf_report().endswith(b"%%EOF\n"))

        old_tree_log = [{"dominant_disease": "black_rot_or_necrosis"}]
        snapshot = controller.to_snapshot()
        snapshot["mission_data"] = {**snapshot["mission_data"], "trees": old_tree_log, "total_trees": 1}
        reopened = FarmMissionController.from_snapshot(snapshot)
        self.assertEqual(reopened.generate_mission_report()["tree_log"], [])
        self.assertEqual(reopened.to_snapshot()["historical_apple_estimates"]["trees"], old_tree_log)

    def test_fifty_high_altitude_apple_disease_scenarios_hit_expected_health_bands(self):
        analyzer = AerialOrchardAnalyzer()
        disease_cases = [
            ("healthy", "healthy_canopy", 0.0),
            ("chlorosis_or_scab", "chlorosis_or_scab", 0.55),
            ("black_rot_or_necrosis", "black_rot_or_necrosis", 0.62),
            ("cedar_rust_or_red_stress", "cedar_rust_or_red_stress", 0.58),
            ("powdery_or_low_vigor", "powdery_or_low_vigor", 0.50),
        ]
        pass_count = 0
        failures = []

        for disease_index, (disease, expected_signature, base_severity) in enumerate(disease_cases):
            for sample_index in range(10):
                severity = _clamp(base_severity + (sample_index % 4) * 0.08, 0.0, 0.9)
                frame = synthetic_high_altitude_orchard(
                    disease=disease,
                    severity=severity,
                    seed=7000 + disease_index * 100 + sample_index,
                    brightness=0.86 + (sample_index % 5) * 0.07,
                    altitude_scale=0.82 + (sample_index % 3) * 0.16,
                )
                _, result = analyzer.analyze(frame)
                summary = result["disease_signal_summary"]
                dominant = summary["dominant_signature"]
                avg_health = result["average_tree_health"]
                tree_count = result["estimated_tree_count"]
                stressed_or_moderate = result["stressed_trees"] + result["moderate_trees"]

                if disease == "healthy":
                    ok = (
                        tree_count >= 20 and
                        avg_health >= 94.0 and
                        stressed_or_moderate == 0 and
                        dominant == "healthy_canopy"
                    )
                else:
                    ok = (
                        tree_count >= 20 and
                        avg_health <= 88.0 and
                        stressed_or_moderate >= 4 and
                        dominant == expected_signature
                    )

                if ok:
                    pass_count += 1
                else:
                    failures.append({
                        "disease": disease,
                        "sample_index": sample_index,
                        "tree_count": tree_count,
                        "avg_health": avg_health,
                        "stressed_or_moderate": stressed_or_moderate,
                        "dominant": dominant,
                        "summary": summary,
                    })

        self.assertEqual(pass_count, 50, failures[:5])


if __name__ == "__main__":
    unittest.main(verbosity=2)
