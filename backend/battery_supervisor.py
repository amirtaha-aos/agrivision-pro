"""Return margin assessment; unknown/stale telemetry cannot authorize continuing."""
import math
from pydantic import BaseModel, Field, ConfigDict
from survey_operations import GPS,InsideRoutes
from survey_geometry import _latlon_to_local
from shapely.geometry import Polygon,Point

class BatteryAssessment(BaseModel):
    model_config=ConfigDict(allow_inf_nan=False,extra='forbid')
    boundary:list[GPS]=Field(min_length=3,max_length=80)
    home:GPS
    position:GPS
    battery_percent:float=Field(ge=0,le=100)
    telemetry_age_seconds:float=Field(ge=0)
    observed_drain_percent_per_minute:float=Field(gt=0,le=100)
    altitude_m:float=Field(ge=0,le=500)
    return_groundspeed_mps:float=Field(gt=0,le=25)
    reserve_percent:float=Field(default=25,ge=15,le=70)
    next_segment_seconds:float=Field(default=30,ge=0,le=600)


def assess_battery(request):
    if request.telemetry_age_seconds>3:
        return dict(action='telemetry_unavailable',return_margin_seconds=None)
    origin=(request.home.lat,request.home.lon)
    polygon=Polygon([_latlon_to_local(p.lat,p.lon,*origin) for p in request.boundary])
    if not polygon.is_valid or not polygon.covers(Point(0,0)):
        raise ValueError('Invalid boundary or home')
    position=_latlon_to_local(request.position.lat,request.position.lon,*origin)
    if not polygon.covers(Point(position)):
        return dict(action='outside_geofence',return_margin_seconds=None)
    route,distance=InsideRoutes(polygon).route(position,(0,0))
    return_seconds=distance/request.return_groundspeed_mps+request.altitude_m+30+3*len(route)
    available=(request.battery_percent-request.reserve_percent)/request.observed_drain_percent_per_minute*60
    margin=available-return_seconds
    action='return_now' if margin<=request.next_segment_seconds else 'continue'
    return dict(action=action,return_seconds=round(return_seconds,1),return_margin_seconds=round(margin,1),
                return_path_local_m=route,land_at_home=True,
                note='Companion estimate; PX4 onboard battery, link-loss and geofence failsafes remain authoritative.')
