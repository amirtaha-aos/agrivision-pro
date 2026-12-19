"""Geofenced coverage planning with explicit battery sorties and QGC export."""
import csv
import heapq
from io import BytesIO, StringIO
from zipfile import ZipFile, ZIP_DEFLATED
import math
from typing import Literal

from pydantic import BaseModel, Field, ConfigDict
from shapely import prepare
from shapely.geometry import LineString, Point, Polygon, box
from shapely.ops import unary_union
from shapely.affinity import rotate
from shapely.validation import explain_validity
from shapely.geometry.polygon import orient

from survey_geometry import (_latlon_to_local, _local_to_latlon,
                                     _line_intervals_at_y, _rotate_point)


class GPS(BaseModel):
    model_config = ConfigDict(allow_inf_nan=False, extra='forbid')
    lat: float = Field(ge=-80, le=80)
    lon: float = Field(ge=-180, le=180)


class SurveyRequest(BaseModel):
    model_config = ConfigDict(allow_inf_nan=False, extra='forbid')
    boundary: list[GPS] = Field(min_length=3, max_length=80)
    home: GPS
    boundary_clearance_m: float = Field(default=3, ge=2, le=25)
    home_amsl_m: float = Field(default=0, ge=-500, le=8000)
    altitude_m: float = Field(default=30, ge=5, le=120)
    speed_mps: float = Field(default=4, ge=1, le=15)
    endurance_min: float = Field(default=20, ge=3, le=120)
    reserve_percent: float = Field(default=30, ge=15, le=70)
    headwind_mps: float = Field(default=0, ge=0, le=12)
    horizontal_fov_deg: float = Field(default=70, ge=10, le=150)
    vertical_fov_deg: float = Field(default=52, ge=10, le=150)
    side_overlap: float = Field(default=.7, ge=.1, le=.85)
    forward_overlap: float = Field(default=.8, ge=.1, le=.9)
    turnaround_seconds: float = Field(default=3, ge=0, le=30)
    swap_minutes: float = Field(default=5, ge=1, le=60)


class InsideRoutes:
    def __init__(self, polygon):
        self.polygon = polygon.buffer(.001)
        prepare(self.polygon)
        self.vertices = list(polygon.exterior.coords)[:-1]
        self.vertex_set = set(self.vertices)
        self.visibility = {}
        self.cache = {}

    def _visible(self, a, b):
        # Reuse visibility tests between fixed vertices across all headings.
        if a not in self.vertex_set or b not in self.vertex_set:
            return self.polygon.covers(LineString([a, b]))
        key = (a, b) if a < b else (b, a)
        if key not in self.visibility:
            self.visibility[key] = self.polygon.covers(LineString([a, b]))
        return self.visibility[key]

    def route(self, start, end):
        start, end = tuple(start), tuple(end)
        key = (start, end)
        if key in self.cache:
            return self.cache[key]
        if start == end:
            return [start], 0
        if self.polygon.covers(LineString([start,end])):
            result = ([start,end], math.dist(start,end))
        else:
            points = [start,end]+self.vertices
            costs = [math.inf]*len(points)
            costs[0] = 0
            previous = {}
            queue = [(0,0)]
            while queue:
                distance,i = heapq.heappop(queue)
                if distance != costs[i]:
                    continue
                if i == 1:
                    break
                for j,p in enumerate(points):
                    trial = distance + math.dist(points[i],p)
                    if trial < costs[j] and self._visible(points[i], p):
                        costs[j] = trial
                        previous[j] = i
                        heapq.heappush(queue,(trial,j))
            if not math.isfinite(costs[1]):
                raise ValueError('No inside-boundary transit path to a survey point')
            indices = [1]
            while indices[-1] != 0:
                indices.append(previous[indices[-1]])
            result = ([points[i] for i in reversed(indices)],costs[1])
        self.cache[key] = result
        return result



def _split_sorties(lines, routing, speed, budget, overhead, turnaround, swap_seconds):
    """Minimize total time over the possible battery breaks in this sweep order."""
    home = (0.0, 0.0)
    segment_limit = min(100.0, max(10.0, (budget - overhead) * speed / 5))
    segments = []
    swath_ids = []
    for swath_id, (start, end) in enumerate(lines):
        count = max(1, math.ceil(math.dist(start, end) / segment_limit))
        cuts = [start] + [
            tuple(a + (b - a) * i / count for a, b in zip(start, end))
            for i in range(1, count)
        ] + [end]
        segments.extend(zip(cuts, cuts[1:]))
        swath_ids.extend([swath_id] * count)

    def leg_time(leg):
        path, distance = leg
        return distance / speed + turnaround * (len(path) - 1)

    departures = [routing.route(home, start) for start, _ in segments]
    returns = [routing.route(end, home) for _, end in segments]
    connections = [routing.route(segments[i - 1][1], start) if i else ([home], 0.0)
                   for i, (start, _) in enumerate(segments)]
    scan_distances = [math.dist(start, end) for start, end in segments]
    return_times = [leg_time(leg) for leg in returns]

    best = [0.0] + [math.inf] * len(segments)
    previous = {}
    for start_index in range(len(segments)):
        if not math.isfinite(best[start_index]):
            continue
        elapsed = overhead + leg_time(departures[start_index])
        for end_index in range(start_index, len(segments)):
            if end_index > start_index:
                elapsed += leg_time(connections[end_index])
            elapsed += scan_distances[end_index] / speed
            if elapsed > budget:
                break
            duration = elapsed + return_times[end_index]
            cost = best[start_index] + duration + (swap_seconds if start_index else 0)
            if duration <= budget and cost < best[end_index + 1]:
                best[end_index + 1] = cost
                previous[end_index + 1] = (start_index, duration)

    if not segments or not math.isfinite(best[-1]):
        return None

    sorties = []
    end_index = len(segments)
    while end_index:
        start_index, duration = previous[end_index]
        points = [home]
        actions = ['takeoff']
        distance = 0.0
        for i in range(start_index, end_index):
            transit, transit_distance = departures[i] if i == start_index else connections[i]
            if i > start_index and swath_ids[i] == swath_ids[i - 1]:
                # Merge contiguous pieces unless a battery break separates them.
                points[-1] = segments[i][1]
            else:
                points.extend(transit[1:])
                actions.extend(['transit'] * (len(transit) - 1))
                points.extend(segments[i])
                actions.extend(['scan_start', 'scan_end'])
            distance += transit_distance + scan_distances[i]
        back, back_distance = returns[end_index - 1]
        points.extend(back[1:])
        actions.extend(['return'] * (len(back) - 1))
        sorties.append((points, actions, duration, distance + back_distance))
        end_index = start_index
    return best[-1], list(reversed(sorties))

def plan_survey(request: SurveyRequest):
    origin = (request.home.lat,request.home.lon)
    local = [_latlon_to_local(p.lat,p.lon,*origin) for p in request.boundary]
    polygon = Polygon(local)
    if not polygon.is_valid or polygon.area < 25:
        raise ValueError('Invalid farm boundary: '+explain_validity(polygon))
    flight_envelope = polygon.buffer(-request.boundary_clearance_m, join_style=2)
    if flight_envelope.geom_type != 'Polygon' or flight_envelope.is_empty:
        raise ValueError('Boundary clearance leaves no connected flight area')
    if not flight_envelope.covers(Point(0,0)):
        raise ValueError('Select a home station inside the boundary clearance')
    flight_outline = list(flight_envelope.exterior.coords)[:-1]
    if max(math.dist((0,0),p) for p in local)>10000:
        raise ValueError('Split farms larger than 10 km from home into separate operations')
    speed = request.speed_mps-request.headwind_mps
    if speed < 1:
        raise ValueError('Wind leaves less than 1 m/s conservative ground speed')
    image_width = 2 * request.altitude_m * math.tan(math.radians(request.horizontal_fov_deg / 2))
    image_length = 2 * request.altitude_m * math.tan(math.radians(request.vertical_fov_deg / 2))
    spacing = image_width * (1 - request.side_overlap)
    trigger = image_length * (1 - request.forward_overlap)
    budget = request.endurance_min * 60 * (1 - request.reserve_percent / 100)
    overhead = request.altitude_m / 2 + request.altitude_m + 30
    routing = InsideRoutes(flight_envelope)
    solutions = []
    feasible_variants = 0
    best_coverage = 0.0
    headings = set(range(0, 180, 10))
    # Include the actual edges of a simplified outline and the minimum-area rectangle.
    edges = [
        list(flight_envelope.simplify(2, preserve_topology=True).exterior.coords),
        list(flight_envelope.minimum_rotated_rectangle.exterior.coords),
    ]
    for outline in edges:
        for a, b in zip(outline, outline[1:]):
            if math.dist(a, b) >= 10:
                headings.add(round(math.degrees(math.atan2(b[1]-a[1], b[0]-a[0])) % 180, 1) % 180)

    for heading in sorted(headings):
        # Endpoints repeat within the four variants of a heading, rarely across headings.
        routing.cache.clear()
        angle = math.radians(heading)
        rotated = [_rotate_point(p, -angle) for p in flight_outline]
        low, high = min(p[1] for p in rotated), max(p[1] for p in rotated)
        count = max(1, math.ceil((high - low) / spacing))
        if count > 1000:
            continue
        rows = []
        footprints = []
        for i in range(count):
            y = low + (i + .5) * (high - low) / count
            intervals = _line_intervals_at_y(rotated, y)
            for left, right in intervals:
                footprints.append(box(left-image_length/2, y-image_width/2,
                                      right+image_length/2, y+image_width/2))
            rows.append([(left, right, y) for left, right in intervals])
        if not footprints:
            continue
        covered = rotate(unary_union(footprints), heading, origin=(0, 0))
        coverage = min(1.0, polygon.intersection(covered).area / polygon.area)

        for start_right in (False, True):
            lines = []
            for i, row in enumerate(rows):
                reverse = bool(i % 2) != start_right
                for left, right, y in (reversed(row) if reverse else row):
                    points = [(right, y), (left, y)] if reverse else [(left, y), (right, y)]
                    lines.append(tuple(_rotate_point(point, angle) for point in points))
            for sweep in (lines, [(b, a) for a, b in reversed(lines)]):
                result = _split_sorties(sweep, routing, speed, budget, overhead,
                                         request.turnaround_seconds, request.swap_minutes * 60)
                if result:
                    score, sorties = result
                    feasible_variants += 1
                    # Keep only contenders and the best variant for each heading.
                    if coverage > best_coverage:
                        best_coverage = coverage
                        solutions = [s for s in solutions if s[3] >= best_coverage - .005]
                    if coverage >= best_coverage - .005:
                        if solutions and solutions[-1][1] == heading:
                            if solutions[-1][0] <= score:
                                continue
                            solutions.pop()
                        solutions.append((score, heading, sorties, coverage))
    if not solutions:
        raise ValueError('Battery budget cannot cover and return from this farm. Move home, reduce the area or revise measured endurance.')
    # A shorter route must not win by omitting a significant part of the field.
    score, heading, sorties, coverage = min(
        (s for s in solutions if s[3] >= best_coverage - .005),
        key=lambda s: (s[0], -s[3], s[1]),
    )
    result = _sortie_points(request, sorties)
    return dict(boundary=[p.model_dump() for p in request.boundary],home=request.home.model_dump(),
                altitude_m=request.altitude_m,area_ha=round(polygon.area/10000,3),heading_deg=heading,
                line_spacing_m=round(spacing,2),trigger_distance_m=round(trigger,2),sorties=result,
                total_minutes=round(score/60,1),inputs=request.model_dump(),
                estimated_image_coverage_percent=round(coverage*100, 2),
                candidate_headings=len(headings), feasible_route_variants=feasible_variants,
                assumptions=[f'{request.boundary_clearance_m:g} m planned horizontal boundary clearance.',
                             'Level terrain, verified clear flight volume and measured endurance at survey payload.',
                             'Estimated coverage uses the camera footprint on flat terrain; check imagery and terrain separately.',
                             'Headwind is applied conservatively to every horizontal leg.',
                             'Battery swap and rest happen at the operator-selected home station.',
                             'Geofence is checked in 2D. Terrain, obstacles and legal airspace need site data.'])


def _sortie_points(request, sorties):
    origin = (request.home.lat, request.home.lon)
    result = []
    for i,(points,actions,seconds,distance) in enumerate(sorties):
        gps = []
        for (x,y),action in zip(points,actions):
            lat,lon = _local_to_latlon(x,y,*origin)
            gps.append(dict(lat=lat,lon=lon,x=x,y=y,alt=request.altitude_m,action=action))
        result.append(dict(number=i+1,points=gps,flight_seconds=round(seconds,1),distance_m=round(distance,1),
                           battery_on_landing_percent=round(100-seconds/(request.endurance_min*60)*100,1),
                           swap_after=i<len(sorties)-1))
    return result


def resume_survey(plan, sortie_number, completed_sections):
    """Replan from the first unfinished scan after a documented battery swap."""
    if not 1 <= sortie_number <= len(plan['sorties']) or completed_sections < 0:
        raise ValueError('Invalid sortie progress')
    request = SurveyRequest(**plan['inputs'])
    origin = (request.home.lat, request.home.lon)
    polygon = Polygon([_latlon_to_local(p.lat, p.lon, *origin) for p in request.boundary])
    envelope = polygon.buffer(-request.boundary_clearance_m, join_style=2)

    def scan_lines(sortie):
        points = sortie['points']
        return [((a['x'], a['y']), (b['x'], b['y'])) for a, b in zip(points, points[1:])
                if a['action'] == 'scan_start' and b['action'] == 'scan_end']

    pending = scan_lines(plan['sorties'][sortie_number - 1])
    if completed_sections > len(pending):
        raise ValueError('Completed scan count exceeds the selected sortie')
    pending = pending[completed_sections:]
    for sortie in plan['sorties'][sortie_number:]:
        pending.extend(scan_lines(sortie))
    if not pending:
        return {**plan, 'sorties': [], 'total_minutes': 0}

    budget = request.endurance_min * 60 * (1 - request.reserve_percent / 100)
    result = _split_sorties(pending, InsideRoutes(envelope), request.speed_mps - request.headwind_mps,
                            budget, request.altitude_m / 2 + request.altitude_m + 30,
                            request.turnaround_seconds, request.swap_minutes * 60)
    if result is None:
        raise ValueError('Remaining survey cannot be completed within the battery budget')
    score, sorties = result
    return {**plan, 'sorties': _sortie_points(request, sorties), 'total_minutes': round(score / 60, 1)}


def qgc_plan(plan, number):
    sortie = plan['sorties'][number-1]
    home = plan['home']
    items = []
    def item(command, params, frame=3):
        items.append(dict(type='SimpleItem',autoContinue=True,command=command,doJumpId=len(items)+1,
                          frame=frame,params=params,AltitudeMode=1,Altitude=plan['altitude_m'],AMSLAltAboveTerrain=None))
    item(22,[0,0,0,None,home['lat'],home['lon'],plan['altitude_m']])
    item(178,[1,plan['inputs']['speed_mps'],-1,0,0,0,0],2)
    for point in sortie['points'][1:]:
        item(16,[0,1,0,None,point['lat'],point['lon'],point['alt']])
        if point['action']=='scan_start':
            item(206,[plan['trigger_distance_m'],0,1,0,0,0,0],2)
        if point['action']=='scan_end':
            item(206,[0,0,0,0,0,0,0],2)
    item(21,[0,0,0,None,home['lat'],home['lon'],0])
    boundary = [(p['lon'],p['lat']) for p in plan['boundary']]
    clockwise = orient(Polygon(boundary), sign=-1)
    fence_points = [[lat,lon] for lon,lat in list(clockwise.exterior.coords)[:-1]]
    return dict(fileType='Plan',version=1,groundStation='QGroundControl',
                geoFence=dict(version=2,circles=[],polygons=[dict(version=1,inclusion=True,polygon=fence_points)]),
                rallyPoints=dict(version=2,points=[]),mission=dict(version=2,firmwareType=12,vehicleType=2,
                cruiseSpeed=plan['inputs']['speed_mps'],hoverSpeed=plan['inputs']['speed_mps'],
                plannedHomePosition=[home['lat'],home['lon'],plan['inputs']['home_amsl_m']],items=items,globalPlanAltitudeMode=1))


def trajectory_csv(plan, number):
    output = StringIO()
    writer = csv.writer(output)
    writer.writerow(['sequence','latitude','longitude','altitude_relative_m','east_m','north_m','action'])
    for i,p in enumerate(plan['sorties'][number-1]['points']):
        writer.writerow([i,p['lat'],p['lon'],p['alt'],p['x'],p['y'],p['action']])
    return output.getvalue()


def skybrush_preview(plan, number):
    """Sample the planned flight as a Blender/Skybrush animation."""
    sortie = plan['sorties'][number-1]
    speed = plan['inputs']['speed_mps'] - plan['inputs']['headwind_mps']
    waypoints = [(0.0, 0.0, 0.0)] + [(p['x'], p['y'], p['alt']) for p in sortie['points']] + [(0.0, 0.0, 0.0)]
    phases = [0.0]
    for i, (a,b) in enumerate(zip(waypoints, waypoints[1:])):
        distance = math.dist(a,b)
        segment_speed = 2 if i == 0 else 1 if i == len(waypoints)-2 else speed
        phases.append(phases[-1]+distance/segment_speed)
    data = StringIO()
    fields = ['Time_msec','x_m','y_m','z_m','Red','Green','Blue']
    writer = csv.writer(data)
    writer.writerow(fields)
    segment = 0
    samples = math.ceil(phases[-1]*5)
    for i in range(samples+1):
        elapsed = min(i/5, phases[-1])
        while segment < len(phases)-2 and phases[segment+1] <= elapsed:
            segment += 1
        start, end = phases[segment:segment+2]
        fraction = (elapsed-start)/max(end-start,1e-9)
        start_xyz, end_xyz = waypoints[segment:segment+2]
        xyz = [round(a+(b-a)*fraction,3) for a,b in zip(start_xyz,end_xyz)]
        writer.writerow([round(elapsed*1000),*xyz,255,255,255])
    archive = BytesIO()
    with ZipFile(archive,'w',compression=ZIP_DEFLATED) as zip_file:
        zip_file.writestr('survey-drone.csv',data.getvalue())
    return archive.getvalue()
