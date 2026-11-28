import unittest
from unittest.mock import patch
from types import SimpleNamespace
from shapely.geometry import box, shape, Polygon
import numpy as np
from field_reporting import FieldReportRequest, Observation, field_report
from orthomosaic_report import ImageBounds, report_from_orthomosaic
from survey_operations import SurveyRequest, GPS, plan_survey, qgc_plan
from survey_geometry import _latlon_to_local


class FieldReadinessTests(unittest.TestCase):
    def test_outside_imagery_and_unassessable_crowns_remain_unknown(self):
        boundary = [GPS(lat=y, lon=x) for x,y in [(5.7,51.93),(5.702,51.93),(5.702,51.932),(5.7,51.932)]]
        bounds = ImageBounds(west=5.7, south=51.93, east=5.701, north=51.932)
        request = FieldReportRequest(boundary=boundary, grid_m=10, radius_m=100)
        detections = [dict(box=[.5,.3,.6,.4],yellow_percent=0),dict(box=[.6,.6,.7,.7],yellow_percent=None)]
        with patch('orthomosaic_report.foliage_candidates', return_value=detections):
            report = report_from_orthomosaic(np.zeros((240,240,3),dtype=np.uint8),'test.png','apple',bounds,request)
        footprint = box(bounds.west,bounds.south,bounds.east,bounds.north)
        outside = [f for f in report['contour']['features'] if not shape(f['geometry']).intersects(footprint)]
        self.assertGreater(len(outside),0)
        self.assertTrue(all(f['properties']['status']=='no_data' for f in outside))
        self.assertEqual(report['candidate_regions_inside_boundary'],2)
        self.assertEqual(report['observed_unique_plants'],1)
        self.assertEqual(report['unassessable_candidates'],1)
        self.assertLess(report['supported_area_percent'],3)
        self.assertEqual(report['boundary'],[p.model_dump() for p in boundary])

    def test_rgb_scouting_queue_keeps_origin_and_excludes_unreadable_crowns(self):
        boundary = [GPS(lat=y, lon=x) for x,y in [(5.7,51.93),(5.702,51.93),(5.702,51.932),(5.7,51.932)]]
        bounds = ImageBounds(west=5.7, south=51.93, east=5.701, north=51.932)
        request = FieldReportRequest(boundary=boundary, grid_m=10)
        detections = [
            dict(box=[.1,.1,.2,.2], yellow_percent=18),
            dict(box=[.4,.3,.5,.4], yellow_percent=17.99),
            dict(box=[.7,.6,.8,.7], yellow_percent=None),
        ]
        source_hash = 'a' * 64
        with patch('orthomosaic_report.foliage_candidates', return_value=detections):
            report = report_from_orthomosaic(
                np.zeros((240,240,3), dtype=np.uint8), 'path/test.png', 'apple', bounds, request,
                source_sha256=source_hash,
            )
        self.assertEqual(report['candidate_regions_inside_boundary'], 3)
        self.assertEqual(report['assessable_candidates'], 2)
        self.assertEqual(report['unassessable_candidates'], 1)
        queue = report['scouting_points']
        self.assertEqual(len(queue['features']), 1)
        point = queue['features'][0]
        self.assertEqual(point['geometry']['type'], 'Point')
        self.assertEqual(point['properties']['reason'], 'visible_foliage_yellowing')
        self.assertEqual(point['properties']['visible_yellow_percent'], 18)
        self.assertEqual(point['properties']['source_images'], ['test.png'])
        self.assertEqual(point['properties']['location_methods'], ['orthomosaic'])
        self.assertEqual(queue['provenance']['source']['sha256'], source_hash)
        self.assertEqual(queue['provenance'], report['contour']['provenance'])

    def test_manual_scouting_pin_uses_the_same_observation_as_evidence(self):
        boundary = [GPS(lat=y, lon=x) for x,y in [(5.7,51.93),(5.702,51.93),(5.702,51.932),(5.7,51.932)]]
        observations = [
            Observation(plant_id='row-a', lat=51.93101, lon=5.701, concern=.5,
                        source_image='lower.jpg', location_method='orthomosaic'),
            Observation(plant_id='row-a', lat=51.931, lon=5.701, concern=.9,
                        source_image='priority.jpg', location_method='surveyed'),
            Observation(plant_id='row-b', lat=51.931, lon=5.7005, concern=.649,
                        source_image='watch.jpg', location_method='surveyed'),
        ]
        report = field_report(FieldReportRequest(boundary=boundary, observations=observations, grid_m=10))
        point, = report['scouting_points']['features']
        self.assertEqual(report['observed_unique_plants'], 2)
        self.assertEqual(point['geometry']['coordinates'], [5.701, 51.931])
        self.assertEqual(point['properties']['source_images'], ['priority.jpg'])
        self.assertEqual(point['properties']['location_methods'], ['surveyed'])
        self.assertEqual(point['properties']['ground_verification'], 'required')
        self.assertEqual(point['properties']['reason'], 'reported_concern')

    def test_export_fence_schema_and_positive_clearance(self):
        boundary=[GPS(lat=y,lon=x) for x,y in [(5.7,51.93),(5.704,51.93),(5.704,51.934),(5.7,51.934)]]
        home=GPS(lat=51.932,lon=5.702)
        result=plan_survey(SurveyRequest(boundary=boundary,home=home,boundary_clearance_m=5))
        polygon=Polygon([_latlon_to_local(p.lat,p.lon,home.lat,home.lon) for p in boundary])
        from shapely.geometry import LineString
        for sortie in result['sorties']:
            route=LineString([(p['x'],p['y']) for p in sortie['points']])
            self.assertGreaterEqual(polygon.boundary.distance(route),4.999)
        fence=qgc_plan(result,1)['geoFence']
        self.assertEqual(fence['version'],2)
        item=fence['polygons'][0]
        self.assertEqual(item['version'],1)
        self.assertNotEqual(item['polygon'][0],item['polygon'][-1])
        self.assertFalse(Polygon([(lon,lat) for lat,lon in item['polygon']]).exterior.is_ccw)

    def test_heartbeat_selects_autopilot_and_filters_other_sources(self):
        from mavlink_api import MAVLinkConnection
        from pymavlink import mavutil
        ids=mavutil.mavlink
        def message(system,component,vehicle,autopilot):
            return SimpleNamespace(get_srcSystem=lambda:system,get_srcComponent=lambda:component,
                                   type=vehicle,autopilot=autopilot)
        gcs=message(255,190,ids.MAV_TYPE_GCS,ids.MAV_AUTOPILOT_INVALID)
        quad=message(2,1,ids.MAV_TYPE_QUADROTOR,ids.MAV_AUTOPILOT_PX4)
        other=message(3,1,ids.MAV_TYPE_QUADROTOR,ids.MAV_AUTOPILOT_PX4)
        connection=MAVLinkConnection('udpin:127.0.0.1:14541')
        messages=iter([gcs,quad,None])
        connection.master=SimpleNamespace(recv_match=lambda **kw:next(messages))
        self.assertIs(connection.wait_for_autopilot(),quad)
        connection.vehicle_source=(2,1)
        self.assertTrue(connection.from_selected_vehicle(quad))
        self.assertFalse(connection.from_selected_vehicle(other))
        self.assertFalse(connection.from_selected_vehicle(gcs))
        self.assertIsNone(connection.wait_for_autopilot())
        self.assertIsNone(connection.telemetry['battery_percentage'])
