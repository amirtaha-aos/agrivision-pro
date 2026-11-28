import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from tests.test_image_processing_heavy import synthetic_high_altitude_orchard
from image_processor import AerialOrchardAnalyzer, _clamp


def main():
    analyzer = AerialOrchardAnalyzer()
    cases = [
        ("healthy", "healthy_canopy", 0.0),
        ("chlorosis_or_scab", "chlorosis_or_scab", 0.55),
        ("black_rot_or_necrosis", "black_rot_or_necrosis", 0.62),
        ("cedar_rust_or_red_stress", "cedar_rust_or_red_stress", 0.58),
        ("powdery_or_low_vigor", "powdery_or_low_vigor", 0.50),
    ]
    total = 0
    passed = 0
    groups = {}

    for disease_index, (disease, expected, base_severity) in enumerate(cases):
        groups[disease] = []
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
            dominant = result["disease_signal_summary"]["dominant_signature"]
            stressed_or_moderate = result["stressed_trees"] + result["moderate_trees"]
            health = result["average_tree_health"]
            tree_count = result["estimated_tree_count"]
            if disease == "healthy":
                ok = (
                    tree_count >= 20
                    and health >= 94.0
                    and stressed_or_moderate == 0
                    and dominant == "healthy_canopy"
                )
            else:
                ok = (
                    tree_count >= 20
                    and health <= 88.0
                    and stressed_or_moderate >= 4
                    and dominant == expected
                )
            total += 1
            passed += int(ok)
            groups[disease].append((health, tree_count, stressed_or_moderate, dominant, ok))

    print(f"PASS_RATE {passed}/{total} ({passed / max(total, 1) * 100:.1f}%)")
    for disease, rows in groups.items():
        avg_health = sum(row[0] for row in rows) / len(rows)
        avg_flagged = sum(row[2] for row in rows) / len(rows)
        signatures = sorted(set(row[3] for row in rows))
        print(
            f"{disease}: avg_health={avg_health:.2f}, "
            f"min_trees={min(row[1] for row in rows)}, "
            f"avg_flagged_trees={avg_flagged:.1f}, "
            f"signatures={signatures}"
        )


if __name__ == "__main__":
    main()
