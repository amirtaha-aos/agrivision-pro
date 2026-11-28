import unittest
from shapely.geometry import Polygon,LineString
from survey_operations import GPS,SurveyRequest,plan_survey,qgc_plan,resume_survey
from battery_supervisor import BatteryAssessment,assess_battery
from field_reporting import FieldReportRequest,Observation,field_report
from survey_geometry import _local_to_latlon,_latlon_to_local


def gps(x,y):
    lat,lon=_local_to_latlon(x,y,45,-75)
    return GPS(lat=lat,lon=lon)

class SurveyTests(unittest.TestCase):
    def test_concave_geofence_and_battery_returns(self):
        corners=[(0,0),(600,0),(600,200),(200,200),(200,600),(0,600)]
        req=SurveyRequest(boundary=[gps(*p) for p in corners],home=gps(50,50),endurance_min=12)
        plan=plan_survey(req); self.assertGreater(len(plan['sorties']),1)
        poly=Polygon([_latlon_to_local(p.lat,p.lon,req.home.lat,req.home.lon) for p in req.boundary]).buffer(.002)
        for s in plan['sorties']:
            self.assertGreaterEqual(s['battery_on_landing_percent'],req.reserve_percent-.1)
            self.assertAlmostEqual(s['points'][-1]['lat'],req.home.lat)
            for a,b in zip(s['points'],s['points'][1:]):
                self.assertTrue(poly.covers(LineString([(a['x'],a['y']),(b['x'],b['y'])])))
        export=qgc_plan(plan,1)
        self.assertEqual(export['mission']['firmwareType'],12)
        self.assertEqual(export['mission']['items'][0]['command'],22)
        self.assertEqual(export['mission']['items'][-1]['command'],21)

    def test_unflyable_wind_and_invalid_polygon_rejected(self):
        for points,wind in [([(0,0),(100,100),(0,100),(100,0)],0), ([(0,0),(100,0),(100,100),(0,100)],4)]:
            with self.assertRaises(ValueError):plan_survey(SurveyRequest(boundary=[gps(*p) for p in points],home=gps(10,10),headwind_mps=wind))

    def test_resume_preserves_only_unfinished_sections(self):
        corners = [(0,0),(130,0),(130,40),(55,40),(55,140),(0,140)]
        request = SurveyRequest(boundary=[gps(*p) for p in corners], home=gps(28,27))
        plan = plan_survey(request)
        self.assertGreater(plan['candidate_headings'], 1)

        def scans(survey):
            return [(a['x'],a['y'],b['x'],b['y'])
                    for sortie in survey['sorties']
                    for a,b in zip(sortie['points'],sortie['points'][1:])
                    if a['action']=='scan_start' and b['action']=='scan_end']

        original = scans(plan)
        self.assertGreater(len(original), 1)
        resumed = resume_survey(plan, 1, 1)
        self.assertEqual(scans(resumed), original[1:])
        self.assertEqual(resumed['sorties'][0]['points'][0]['action'], 'takeoff')
        self.assertEqual(resumed['sorties'][-1]['points'][-1]['action'], 'return')

    def test_battery_return_and_stale_telemetry(self):
        req=BatteryAssessment(boundary=[gps(*p) for p in [(0,0),(200,0),(200,200),(0,200)]],home=gps(10,10),position=gps(100,100),battery_percent=28,telemetry_age_seconds=1,observed_drain_percent_per_minute=5,altitude_m=30,return_groundspeed_mps=4)
        self.assertEqual(assess_battery(req)['action'],'return_now')
        self.assertEqual(assess_battery(req.model_copy(update={'battery_percent':80}))['action'],'continue')
        self.assertEqual(assess_battery(req.model_copy(update={'telemetry_age_seconds':8}))['action'],'telemetry_unavailable')

    def test_reports_deduplicate_and_preserve_no_data(self):
        boundary=[gps(*p) for p in [(0,0),(100,0),(100,100),(0,100)]]
        loc=gps(10,10)
        a=Observation(plant_id='tree-1',lat=loc.lat,lon=loc.lon,concern=.9,source_image='survey.jpg',location_method='surveyed')
        report=field_report(FieldReportRequest(boundary=boundary,observations=[a,a],radius_m=10))
        self.assertEqual(report['observed_unique_plants'],1)
        self.assertEqual(report['plants_needing_review'],1)
        self.assertIsNone(report['yield_estimate'])
        self.assertTrue(any(f['properties']['concern'] is None for f in report['contour']['features']))

if __name__=='__main__':unittest.main()
