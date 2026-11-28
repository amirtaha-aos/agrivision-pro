import copy
import unittest

from fastapi import HTTPException
from pydantic import ValidationError

from monitoring_api import make_monitoring_router
from monitoring_history import CompareRequest, ImportedReport, MergeRequest, compare_reports, merge_reports


def fixture(day='2026-08-01', drone='D1', digest='a', green=60, yellow=5, **context):
    return dict(version='1.1', context=dict(crop='soybean', stage='R6', observed_on=day,
                field_id='farm-A', plot_id='plot-1', mission_id='M1', drone_id=drone,
                acquisition_profile='camera1-nadir-route1', **context), frames=[dict(
                    frame_index=0, image_sha256=digest*64, usable=True,
                    metrics=dict(green_pixel_pct=green, yellow_pixel_pct=yellow,
                                 valid_colour_pct=90, normalized_excess_green=.2))])


class MonitoringHistoryTests(unittest.TestCase):
    def test_swarm_merge_deduplicates_same_image_and_retains_both_origins(self):
        result = merge_reports(MergeRequest(reports=[fixture(), fixture(drone='D2')]))
        self.assertEqual(result['input_frames'], 2)
        self.assertEqual(result['unique_image_views'], 1)
        self.assertEqual(result['duplicate_image_views_removed'], 1)
        self.assertEqual(len(result['observations'][0]['provenance']), 2)
        self.assertIsNone(result['unique_plant_count'])
        self.assertIsNone(result['yield_kg_ha'])
        self.assertEqual(result['reconstruction_status'], 'not_reconstructed')

    def test_nearby_but_different_views_are_not_claimed_as_unique_plants(self):
        result = merge_reports(MergeRequest(reports=[fixture(), fixture(drone='D2', digest='b')]))
        self.assertEqual(result['unique_image_views'], 2)
        self.assertIsNone(result['unique_plant_count'])

    def test_distinct_plots_are_summarized_separately(self):
        other = fixture(drone='D2', digest='b', green=20)
        other['context']['plot_id'] = 'plot-2'
        result = merge_reports(MergeRequest(reports=[fixture(), other]))
        self.assertEqual(len(result['groups']), 2)

    def test_mixed_fields_dates_and_crops_cannot_merge(self):
        for key, value in [('field_id', 'different'), ('observed_on', '2026-08-02'), ('cultivar', 'different')]:
            other = fixture()
            other['context'][key] = value
            with self.assertRaises(ValueError): merge_reports(MergeRequest(reports=[fixture(), other]))

    def test_missing_provenance_cannot_merge(self):
        other = fixture()
        other['context']['plot_id'] = ''
        with self.assertRaises(ValueError): merge_reports(MergeRequest(reports=[fixture(), other]))

    def test_capture_id_cannot_point_to_different_images(self):
        first, second = fixture(), fixture(digest='b')
        location = dict(frame_index=0, capture_id='c1', captured_at='2026-08-01T12:00:00Z',
                        latitude=45, longitude=-80, horizontal_accuracy_m=1)
        first['context']['frame_locations'] = [location]
        second['context']['frame_locations'] = [location]
        with self.assertRaises(ValueError): merge_reports(MergeRequest(reports=[first, second]))

    def test_conflicting_metrics_for_same_image_rejected(self):
        with self.assertRaises(ValueError):
            merge_reports(MergeRequest(reports=[fixture(), fixture(green=20)]))
        data = fixture()
        data['frames'].append(dict(fixture(green=20)['frames'][0], frame_index=1))
        with self.assertRaises(ValidationError): ImportedReport.model_validate(data)

    def test_bad_hash_nonfinite_and_false_usable_flags_rejected(self):
        for update in [dict(image_sha256='bad'), dict(usable='false'), dict(usable=False)]:
            data = fixture(); data['frames'][0].update(update)
            with self.assertRaises(ValidationError): ImportedReport.model_validate(data)
        data = fixture(green=float('nan'))
        with self.assertRaises(ValidationError): ImportedReport.model_validate(data)

    def test_comparison_requires_operator_check_of_footprint_and_light(self):
        result = compare_reports(CompareRequest(baseline=fixture(), current=fixture(day='2026-08-04', digest='b', green=20)))
        self.assertEqual(result['status'], 'capture_confirmation_required')
        self.assertEqual(result['changes'], {})

    def compare(self, current, **kwargs):
        return compare_reports(CompareRequest(baseline=fixture(), current=current,
                                             comparable_capture_confirmed=True, **kwargs))

    def test_negative_canopy_change_triggers_inspection_not_diagnosis(self):
        result = self.compare(fixture(day='2026-08-04', digest='b', green=35, yellow=20))
        self.assertEqual(result['status'], 'ground_inspection_suggested')
        self.assertEqual(result['changes']['green_pixel_pct'], -25)
        self.assertIsNone(result['pest'])
        self.assertIsNone(result['yield_kg_ha'])

    def test_senescence_has_distinct_maturity_review(self):
        current = fixture(day='2026-09-04', digest='b', green=30, yellow=35)
        current['context']['stage'] = 'R7_R8'
        result = self.compare(current)
        self.assertEqual(result['status'], 'maturity_review')
        self.assertIsNone(result['disease'])

    def test_small_change_does_not_rule_out_pests(self):
        result = self.compare(fixture(day='2026-08-04', digest='b', green=58, yellow=7))
        self.assertEqual(result['status'], 'no_threshold_crossing')
        self.assertIn('does not rule out', result['action'])

    def test_changed_profile_reverse_date_or_reused_image_cannot_compare(self):
        for key, value in [('acquisition_profile', 'other'), ('plot_id', 'other'), ('view', 'closeup'),
                           ('observed_on', '2026-07-31'), ('roi', [.1,.1,.9,.9])]:
            current = fixture(day='2026-08-04', digest='b'); current['context'][key] = value
            with self.assertRaises(ValueError): self.compare(current)
        with self.assertRaises(ValueError): self.compare(fixture(day='2026-08-04'))

    def test_unusable_visit_abstains(self):
        current = fixture(day='2026-08-04', digest='b')
        current['frames'][0].update(usable=False, metrics=None)
        result = self.compare(current)
        self.assertEqual(result['status'], 'insufficient_quality')
        self.assertEqual(result['changes'], {})

    def test_repeated_frames_do_not_bias_visit_median(self):
        current = fixture(day='2026-08-04', digest='b', green=40)
        for i in range(1, 10):
            current['frames'].append(dict(copy.deepcopy(current['frames'][0]), frame_index=i))
        current['frames'].append(dict(fixture(digest='c', green=60)['frames'][0], frame_index=10))
        result = self.compare(current)
        self.assertEqual(result['current_summary']['sampled_frames'], 2)
        self.assertEqual(result['changes']['green_pixel_pct'], -10)

    def test_merge_validation_error_is_http_422(self):
        routes = {r.path:r.endpoint for r in make_monitoring_router(lambda: None).routes}
        other = fixture(); other['context']['field_id'] = 'other'
        with self.assertRaises(HTTPException) as raised:
            routes['/api/monitoring/merge'](MergeRequest(reports=[fixture(), other]))
        self.assertEqual(raised.exception.status_code, 422)


if __name__ == '__main__':
    unittest.main()
