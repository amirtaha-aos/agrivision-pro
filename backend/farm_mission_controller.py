"""
Farm Mission Controller - Automated Farm Scanning and Health Mapping
Coordinates drone flight, image capture, tree detection, and farm-wide health analysis
"""

import asyncio
import math
import numpy as np
import cv2
import json
from datetime import datetime
from pathlib import Path
from typing import List, Dict, Tuple, Optional
import base64
from io import BytesIO
from PIL import Image

try:
    from ultralytics import YOLO
    YOLO_AVAILABLE = True
except ImportError:
    YOLO_AVAILABLE = False
    YOLO = None


from aerial_orchard_observations import orchard_observations
from survey_geometry import (EARTH_RADIUS_M, _clamp, _polygon_area, _route_distance, _rotate_point, _line_intervals_at_y, _centroid_latlon, _latlon_to_local, _local_to_latlon)

class FarmMissionController:
    """
    Controls automated farm scanning missions:
    1. Plans grid pattern flight over farm area
    2. Captures images at waypoints
    3. Detects and counts trees
    4. Analyzes tree health
    5. Generates farm-wide 2D contour map
    6. Produces comprehensive health report
    """

    def __init__(self, crop_type: str = "apple"):
        self.crop_type = crop_type
        self._historical_apple_estimates = {}
        self.mission_data = {
            "trees": [],
            "total_trees": 0,
            "healthy_trees": 0,
            "diseased_trees": 0,
            "mission_id": None,
            "start_time": None,
            "end_time": None,
            "farm_area_hectares": 0,
            "coverage_percentage": 0,
            "waypoints": [],
            "processed_images": 0,
            "georeferenced_images": 0,
            "coordinate_system": "grid_meters",
            "spatial_quality": "unknown",
            "warnings": [],
            "image_log": [],
            "flight_altitude": 0,
            "overlap": 0
        }

        # Load YOLO models
        self.detector = None
        if YOLO_AVAILABLE:
            try:
                model_path = Path(__file__).parent / "models" / f"{crop_type}_disease_detector.pt"
                if model_path.exists():
                    self.detector = YOLO(str(model_path))
                    print(f"✓ Loaded {crop_type} disease detector")
            except Exception as e:
                print(f"Warning: Could not load disease detector: {e}")

    def _add_warning(self, message: str):
        """Store mission warnings once so reports stay readable."""
        if message not in self.mission_data["warnings"]:
            self.mission_data["warnings"].append(message)

    def configure_capture_source(
        self,
        spatial_quality: str,
        coordinate_system: str = "grid_meters",
        warnings: Optional[List[str]] = None
    ):
        """Describe whether the mission uses real geospatial data or a demo fallback."""
        self.mission_data["spatial_quality"] = spatial_quality
        self.mission_data["coordinate_system"] = coordinate_system
        for warning in warnings or []:
            self._add_warning(warning)

    def _build_polygon_from_params(self, hectares: float, polygon_gps: Optional[List[Dict]]) -> Tuple[List[Tuple[float, float]], Optional[Tuple[float, float]], List[Dict]]:
        """Return local polygon points plus optional GPS origin and original polygon."""
        if polygon_gps and len(polygon_gps) >= 3:
            clean_polygon = []
            for point in polygon_gps:
                lat = float(point.get("lat"))
                lon = float(point.get("lon"))
                if not (-90 <= lat <= 90 and -180 <= lon <= 180):
                    raise ValueError("Farm polygon contains an invalid latitude/longitude")
                clean_polygon.append({"lat": lat, "lon": lon})

            origin_lat, origin_lon = _centroid_latlon(clean_polygon)
            local_polygon = [
                _latlon_to_local(point["lat"], point["lon"], origin_lat, origin_lon)
                for point in clean_polygon
            ]
            if _polygon_area(local_polygon) < 25:
                raise ValueError("Farm polygon is too small or degenerate")
            return local_polygon, (origin_lat, origin_lon), clean_polygon

        area_m2 = hectares * 10000
        side_length = math.sqrt(area_m2)
        local_polygon = [
            (0.0, 0.0),
            (side_length, 0.0),
            (side_length, side_length),
            (0.0, side_length),
        ]
        return local_polygon, None, []

    def _candidate_angles(self, polygon: List[Tuple[float, float]]) -> List[float]:
        angles = set(range(0, 180, 5))
        for index, point in enumerate(polygon):
            next_point = polygon[(index + 1) % len(polygon)]
            edge_angle = math.degrees(math.atan2(next_point[1] - point[1], next_point[0] - point[0])) % 180
            angles.add(int(round(edge_angle / 5) * 5) % 180)
            angles.add(int(round((edge_angle + 90) / 5) * 5) % 180)
        return sorted(angles)

    def _generate_lawnmower_for_angle(
        self,
        polygon: List[Tuple[float, float]],
        angle_deg: float,
        line_spacing: float,
        altitude: float,
    ) -> Optional[Dict]:
        angle_rad = math.radians(angle_deg)
        rotated = [_rotate_point(point, -angle_rad) for point in polygon]
        min_y = min(point[1] for point in rotated)
        max_y = max(point[1] for point in rotated)

        if max_y - min_y <= 0:
            return None

        scan_ys = []
        y = min_y + line_spacing / 2
        while y < max_y:
            scan_ys.append(y)
            y += line_spacing
        if not scan_ys or scan_ys[-1] < max_y - line_spacing / 2:
            scan_ys.append(max_y - 0.01)

        route_rotated = []
        passes = []
        reverse = False
        swath_length = 0.0
        for y_value in scan_ys:
            intervals = _line_intervals_at_y(rotated, y_value)
            for left, right in intervals:
                start = (right, y_value) if reverse else (left, y_value)
                end = (left, y_value) if reverse else (right, y_value)
                route_rotated.extend([start, end])
                passes.append({
                    "start": start,
                    "end": end,
                    "length_m": right - left,
                    "scan_y": y_value,
                })
                swath_length += right - left
                reverse = not reverse

        if len(route_rotated) < 2:
            return None

        route = [_rotate_point(point, angle_rad) for point in route_rotated]
        route_distance = _route_distance(route)
        scan_distance = sum(pass_item["length_m"] for pass_item in passes)
        deadhead_distance = max(0.0, route_distance - scan_distance)
        covered_area = swath_length * line_spacing
        polygon_area = _polygon_area(polygon)
        redundancy_ratio = max(0.0, (covered_area - polygon_area) / polygon_area) if polygon_area else 0.0
        score = route_distance + deadhead_distance * 0.75 + redundancy_ratio * polygon_area * 0.03

        waypoints = []
        for index, (x, y) in enumerate(route):
            waypoints.append({
                "x": round(x, 3),
                "y": round(y, 3),
                "z": altitude,
                "sequence": index + 1,
                "action": "capture" if index % 2 == 1 else "turn",
            })

        return {
            "angle_deg": angle_deg,
            "waypoints": waypoints,
            "passes": passes,
            "route_distance_m": route_distance,
            "scan_distance_m": scan_distance,
            "deadhead_distance_m": deadhead_distance,
            "redundancy_ratio": redundancy_ratio,
            "covered_area_m2": covered_area,
            "score": score,
        }

    def _optimize_flight_lines(
        self,
        polygon: List[Tuple[float, float]],
        line_spacing: float,
        altitude: float,
    ) -> Dict:
        candidates = []
        for angle in self._candidate_angles(polygon):
            candidate = self._generate_lawnmower_for_angle(polygon, angle, line_spacing, altitude)
            if candidate:
                candidates.append(candidate)

        if not candidates:
            raise ValueError("Could not generate a valid flight path for this polygon")

        return min(candidates, key=lambda item: item["score"])

    def plan_mission(self, farm_params: Dict) -> Dict:
        """
        Plan a grid pattern mission over the farm area

        Parameters:
        - farm_params: {
            "hectares": float,
            "tree_spacing": float (meters between trees),
            "flight_altitude": float (meters),
            "overlap": float (percentage, e.g., 0.3 for 30%)
          }

        Returns mission plan with waypoints
        """
        hectares = float(farm_params.get("hectares", 1.0))
        tree_spacing = farm_params.get("tree_spacing", 5.0)
        altitude = float(farm_params.get("flight_altitude", 15.0))
        overlap = float(farm_params.get("overlap", 0.3))
        polygon_gps = farm_params.get("polygon_gps") or []

        if altitude <= 0:
            raise ValueError("Flight altitude must be positive")
        if not 0 <= overlap < 0.85:
            raise ValueError("Overlap must be between 0 and 0.85")

        local_polygon, gps_origin, gps_polygon = self._build_polygon_from_params(hectares, polygon_gps)
        area_m2 = _polygon_area(local_polygon)
        hectares = area_m2 / 10000

        # Conservative camera model: a typical wide drone camera with 70° horizontal
        # and 52° vertical FOV. Side overlap controls line spacing; forward overlap
        # controls recommended capture interval along each pass.
        horizontal_fov_deg = float(farm_params.get("camera_horizontal_fov", 70.0))
        vertical_fov_deg = float(farm_params.get("camera_vertical_fov", 52.0))
        footprint_width = 2 * altitude * math.tan(math.radians(horizontal_fov_deg / 2))
        footprint_length = 2 * altitude * math.tan(math.radians(vertical_fov_deg / 2))

        line_spacing = max(1.0, footprint_width * (1 - overlap))
        capture_spacing = max(1.0, footprint_length * (1 - overlap))

        best_plan = self._optimize_flight_lines(local_polygon, line_spacing, altitude)
        waypoints = best_plan["waypoints"]

        gps_waypoints = []
        if gps_origin:
            origin_lat, origin_lon = gps_origin
            for waypoint in waypoints:
                lat, lon = _local_to_latlon(waypoint["x"], waypoint["y"], origin_lat, origin_lon)
                waypoint["lat"] = lat
                waypoint["lon"] = lon
                gps_waypoints.append({
                    "lat": lat,
                    "lon": lon,
                    "alt": waypoint["z"],
                    "sequence": waypoint["sequence"],
                    "action": waypoint["action"],
                })

        estimated_images = max(
            len(waypoints),
            int(math.ceil(best_plan["scan_distance_m"] / capture_spacing))
        )

        mission_plan = {
            "mission_id": f"FARM_SCAN_{datetime.now().strftime('%Y%m%d_%H%M%S')}",
            "farm_area_hectares": round(hectares, 3),
            "flight_altitude": altitude,
            "waypoints": waypoints,
            "estimated_trees": int(area_m2 / (tree_spacing ** 2)),
            "coverage_pattern": "optimized_boustrophedon_lawnmower",
            "total_waypoints": len(waypoints),
            "line_spacing_m": round(line_spacing, 2),
            "image_trigger_distance_m": round(capture_spacing, 2),
            "camera_footprint_m": {
                "width": round(footprint_width, 2),
                "length": round(footprint_length, 2),
            },
            "optimized_heading_deg": round(best_plan["angle_deg"], 1),
            "flight_distance_m": round(best_plan["route_distance_m"], 1),
            "scan_distance_m": round(best_plan["scan_distance_m"], 1),
            "deadhead_distance_m": round(best_plan["deadhead_distance_m"], 1),
            "estimated_images": estimated_images,
            "coverage_efficiency": round(max(0.0, 1 - best_plan["redundancy_ratio"]) * 100, 1),
            "redundancy_ratio": round(best_plan["redundancy_ratio"], 4),
            "passes": len(best_plan["passes"]),
            "polygon_local_m": [
                {"x": round(point[0], 3), "y": round(point[1], 3)}
                for point in local_polygon
            ],
            "gps_origin": (
                {"lat": gps_origin[0], "lon": gps_origin[1]}
                if gps_origin else None
            ),
            "polygon_gps": gps_polygon,
            "gps_waypoints": gps_waypoints,
            "planner_notes": [
                "Coverage lines are clipped to the farm polygon.",
                "Planner tests multiple sweep angles and selects the route with the lowest distance/deadhead/redundancy score.",
                "Side overlap controls flight-line spacing; the same overlap controls recommended image trigger distance.",
            ]
        }

        self.mission_data["mission_id"] = mission_plan["mission_id"]
        self.mission_data["farm_area_hectares"] = hectares
        self.mission_data["waypoints"] = waypoints
        self.mission_data["flight_altitude"] = altitude
        self.mission_data["overlap"] = overlap
        self.mission_data["coverage_percentage"] = mission_plan["coverage_efficiency"]
        self.mission_data["coordinate_system"] = "latlon_polygon" if gps_origin else "grid_meters"
        self.mission_data["start_time"] = datetime.now().isoformat()

        return mission_plan

    def detect_trees_in_image(self, image: np.ndarray) -> List[Dict]:
        """
        Detect individual trees in an aerial image
        Uses color-based segmentation to identify tree canopies

        Returns list of detected trees with bounding boxes and center coordinates
        """
        trees = []

        # Convert to HSV for better vegetation detection
        hsv = cv2.cvtColor(image, cv2.COLOR_BGR2HSV)

        # Define range for green vegetation (tree canopies)
        lower_green = np.array([25, 40, 40])
        upper_green = np.array([90, 255, 255])

        # Create mask for green areas
        mask = cv2.inRange(hsv, lower_green, upper_green)

        # Remove noise
        kernel = np.ones((5, 5), np.uint8)
        mask = cv2.morphologyEx(mask, cv2.MORPH_OPEN, kernel)
        mask = cv2.morphologyEx(mask, cv2.MORPH_CLOSE, kernel)

        # Find contours (tree canopies)
        contours, _ = cv2.findContours(mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)

        # Filter contours by area to get individual trees
        min_tree_area = 500  # pixels
        max_tree_area = 50000  # pixels

        tree_id = 0
        for contour in contours:
            area = cv2.contourArea(contour)
            if min_tree_area < area < max_tree_area:
                x, y, w, h = cv2.boundingRect(contour)
                center_x = x + w // 2
                center_y = y + h // 2

                trees.append({
                    "tree_id": tree_id,
                    "bbox": {"x": x, "y": y, "w": w, "h": h},
                    "center": {"x": center_x, "y": center_y},
                    "canopy_area": area
                })
                tree_id += 1

        return trees

    def analyze_tree_health(self, image: np.ndarray, tree_bbox: Dict) -> Dict:
        """
        Analyze health of a single tree using disease detection model

        Returns health status: {
            "health_score": 0-100,
            "status": "Healthy" | "Diseased",
            "diseases": [],
            "confidence": 0-1
        }
        """
        if not self.detector:
            # Fallback: simple color-based health estimation
            x, y, w, h = tree_bbox["x"], tree_bbox["y"], tree_bbox["w"], tree_bbox["h"]
            tree_crop = image[y:y+h, x:x+w]

            hsv = cv2.cvtColor(tree_crop, cv2.COLOR_BGR2HSV)
            green_mask = cv2.inRange(hsv, np.array([25, 40, 40]), np.array([90, 255, 255]))
            green_percentage = (np.sum(green_mask > 0) / green_mask.size) * 100

            health_score = min(green_percentage * 1.2, 100)

            return {
                "health_score": health_score,
                "status": "Healthy" if health_score > 70 else "Diseased",
                "diseases": [],
                "confidence": 0.6
            }

        # Use YOLO model for detection
        x, y, w, h = tree_bbox["x"], tree_bbox["y"], tree_bbox["w"], tree_bbox["h"]
        tree_crop = image[y:y+h, x:x+w]

        results = self.detector(tree_crop, conf=0.5)

        diseases = []
        total_confidence = 0

        for result in results:
            for box in result.boxes:
                class_id = int(box.cls[0])
                confidence = float(box.conf[0])
                class_name = self.detector.names[class_id]

                diseases.append({
                    "disease": class_name,
                    "confidence": confidence
                })
                total_confidence += confidence

        # Calculate health score
        if len(diseases) == 0:
            health_score = 95
            status = "Healthy"
        else:
            avg_confidence = total_confidence / len(diseases)
            healthy_count = sum(1 for d in diseases if "healthy" in d["disease"].lower())
            diseased_count = len(diseases) - healthy_count

            if diseased_count == 0:
                health_score = 95
                status = "Healthy"
            else:
                health_score = max(0, 100 - (diseased_count * 15 + avg_confidence * 30))
                status = "Diseased" if health_score < 70 else "Fair"

        return {
            "health_score": health_score,
            "status": status,
            "diseases": [d["disease"] for d in diseases],
            "confidence": total_confidence / len(diseases) if diseases else 0.5
        }

    def process_captured_image(
        self,
        image: np.ndarray,
        gps_location: Dict,
        capture_metadata: Optional[Dict] = None
    ) -> Dict:
        """
        Process a single captured image:
        1. Detect trees
        2. Analyze health of each tree
        3. Store results

        Returns summary of trees found in this image
        """
        capture_metadata = capture_metadata or {}
        position_source = capture_metadata.get("position_source", "unknown")

        self.mission_data["processed_images"] += 1
        if position_source in {"real_metadata", "live_telemetry"}:
            self.mission_data["georeferenced_images"] += 1

        self.mission_data["image_log"].append({
            "filename": capture_metadata.get("filename"),
            "timestamp": capture_metadata.get("timestamp"),
            "gps_location": gps_location,
            "position_source": position_source,
            **{
                key: value
                for key, value in capture_metadata.items()
                if key not in {"filename", "timestamp", "position_source"}
                and (self.crop_type != "apple" or key != "analysis_summary")
            }
        })

        if self.crop_type == "apple":
            observation = orchard_observations(image)
            self.mission_data["image_log"][-1]["canopy_observations"] = observation
            return {
                "trees_found": None,
                "trees": [],
                "visible_canopy_candidates": observation["visible_candidates"],
                "total_canopy_candidates": self.visible_canopy_candidates,
                "aerial_summary": observation
            }

        processed_trees = []
        for tree in self.detect_trees_in_image(image):
            health_analysis = self.analyze_tree_health(image, tree["bbox"])

            tree_data = {
                "tree_id": f"T{self.mission_data['total_trees'] + 1:04d}",
                "gps_location": gps_location,
                "capture_gps_location": gps_location,
                "bbox": tree["bbox"],
                "center": tree["center"],
                "canopy_area": tree["canopy_area"],
                "health_score": health_analysis["health_score"],
                "status": health_analysis["status"],
                "diseases": health_analysis["diseases"],
                "dominant_disease": tree.get("dominant_disease", health_analysis["diseases"][0] if health_analysis["diseases"] else "healthy"),
                "disease_percentage": tree.get("disease_percentage", max(0.0, 100.0 - float(health_analysis["health_score"]))),
                "disease_signals": tree.get("disease_signals", {}),
                "pest_risk_score": tree.get("pest_risk_score", 0.0),
                "suspected_pests": tree.get("suspected_pests", []),
                "recommended_action": tree.get("recommended_action", "Continue monitoring."),
                "confidence": health_analysis["confidence"],
                "capture_filename": capture_metadata.get("filename"),
                "capture_timestamp": capture_metadata.get("timestamp"),
                "position_source": position_source
            }

            processed_trees.append(tree_data)
            self.mission_data["trees"].append(tree_data)
            self.mission_data["total_trees"] += 1

            if health_analysis["status"] == "Healthy":
                self.mission_data["healthy_trees"] += 1
            else:
                self.mission_data["diseased_trees"] += 1

        return {
            "trees_found": len(processed_trees),
            "trees": processed_trees,
            "aerial_summary": None
        }

    def generate_farm_health_map(self, width: int = 1200, height: int = 800) -> Tuple[np.ndarray, np.ndarray]:
        """
        Generate 2D contour map of entire farm health distribution

        Returns:
        - health_map: Color-coded map (green=healthy, red=diseased)
        - contour_map: Filled contour visualization
        """
        # Create empty canvas
        farm_map = np.ones((height, width, 3), dtype=np.uint8) * 255
        health_grid = np.zeros((height, width), dtype=np.float32)
        count_grid = np.zeros((height, width), dtype=np.int32)

        if len(self.mission_data["trees"]) == 0:
            return farm_map, farm_map

        # Find bounds of all tree locations
        all_x = [t["gps_location"]["x"] for t in self.mission_data["trees"]]
        all_y = [t["gps_location"]["y"] for t in self.mission_data["trees"]]

        min_x, max_x = min(all_x), max(all_x)
        min_y, max_y = min(all_y), max(all_y)
        x_range = max(max_x - min_x, 1.0)
        y_range = max(max_y - min_y, 1.0)

        if max_x == min_x or max_y == min_y:
            self._add_warning(
                "Spatial spread is too small for a precise contour map. "
                "Add more georeferenced images across the farm for better interpolation."
            )

        # Normalize coordinates to image size
        for tree in self.mission_data["trees"]:
            norm_x = int((tree["gps_location"]["x"] - min_x) / x_range * (width - 1))
            norm_y = int((tree["gps_location"]["y"] - min_y) / y_range * (height - 1))

            # Add health value to grid
            health_grid[norm_y, norm_x] += tree["health_score"]
            count_grid[norm_y, norm_x] += 1

        # Average health values
        mask = count_grid > 0
        health_grid[mask] = health_grid[mask] / count_grid[mask]

        # Interpolate to fill gaps
        from scipy.ndimage import gaussian_filter
        health_grid_smooth = gaussian_filter(health_grid, sigma=20)

        # Create color-coded health map
        health_map = np.zeros((height, width, 3), dtype=np.uint8)

        for y in range(height):
            for x in range(width):
                health = health_grid_smooth[y, x]

                if health >= 80:
                    # Green (healthy)
                    health_map[y, x] = [0, int(255 * (health / 100)), 0]
                elif health >= 60:
                    # Yellow-green (fair)
                    health_map[y, x] = [0, int(255 * (health / 100)), int(255 * (1 - health / 100))]
                elif health >= 40:
                    # Orange (concerning)
                    health_map[y, x] = [0, int(128 * (health / 100)), int(255 * (1 - health / 100))]
                elif health > 0:
                    # Red (diseased)
                    health_map[y, x] = [0, 0, int(255 * (1 - health / 100))]
                else:
                    # White (no data)
                    health_map[y, x] = [255, 255, 255]

        # Create contour map
        contour_map = health_map.copy()

        # Find contours for different health levels
        levels = [20, 40, 60, 80]
        colors = [(0, 0, 200), (0, 100, 200), (0, 200, 100), (0, 200, 0)]

        for level, color in zip(levels, colors):
            threshold = (health_grid_smooth > level).astype(np.uint8) * 255
            contours, _ = cv2.findContours(threshold, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
            cv2.drawContours(contour_map, contours, -1, color, 2)

        # Overlay tree positions
        for tree in self.mission_data["trees"]:
            norm_x = int((tree["gps_location"]["x"] - min_x) / x_range * (width - 1))
            norm_y = int((tree["gps_location"]["y"] - min_y) / y_range * (height - 1))

            color = (0, 255, 0) if tree["status"] == "Healthy" else (0, 0, 255)
            cv2.circle(contour_map, (norm_x, norm_y), 5, color, -1)

        return health_map, contour_map

    def _mission_bounds(self) -> Dict:
        if not self.mission_data["trees"]:
            return {"min_x": 0.0, "max_x": 1.0, "min_y": 0.0, "max_y": 1.0, "x_range": 1.0, "y_range": 1.0}
        all_x = [float(t["gps_location"]["x"]) for t in self.mission_data["trees"]]
        all_y = [float(t["gps_location"]["y"]) for t in self.mission_data["trees"]]
        min_x, max_x = min(all_x), max(all_x)
        min_y, max_y = min(all_y), max(all_y)
        return {
            "min_x": min_x,
            "max_x": max_x,
            "min_y": min_y,
            "max_y": max_y,
            "x_range": max(max_x - min_x, 1.0),
            "y_range": max(max_y - min_y, 1.0),
        }

    def _build_health_surface(self, width: int = 80, height: int = 60) -> Tuple[np.ndarray, Dict]:
        grid = np.zeros((height, width), dtype=np.float32)
        counts = np.zeros((height, width), dtype=np.int32)
        bounds = self._mission_bounds()
        if not self.mission_data["trees"]:
            return grid, bounds

        for tree in self.mission_data["trees"]:
            x = int((float(tree["gps_location"]["x"]) - bounds["min_x"]) / bounds["x_range"] * (width - 1))
            y = int((float(tree["gps_location"]["y"]) - bounds["min_y"]) / bounds["y_range"] * (height - 1))
            grid[y, x] += float(tree["health_score"])
            counts[y, x] += 1

        mask = counts > 0
        grid[mask] = grid[mask] / counts[mask]

        try:
            from scipy.ndimage import gaussian_filter
            surface = gaussian_filter(grid, sigma=4)
        except Exception:
            surface = grid

        if np.max(surface) <= 0:
            surface[mask] = grid[mask]
        return surface, bounds

    def generate_3d_contour_map(self) -> Tuple[str, Dict]:
        """Generate a 3D health surface image and lightweight mesh data."""
        surface, bounds = self._build_health_surface()
        mesh_rows = []
        height, width = surface.shape
        for y_idx in range(0, height, 3):
            row = []
            for x_idx in range(0, width, 3):
                x = bounds["min_x"] + (x_idx / max(width - 1, 1)) * bounds["x_range"]
                y = bounds["min_y"] + (y_idx / max(height - 1, 1)) * bounds["y_range"]
                health = float(surface[y_idx, x_idx])
                row.append({
                    "x": round(float(x), 2),
                    "y": round(float(y), 2),
                    "z": round(float(health), 2)
                })
            mesh_rows.append(row)

        try:
            import matplotlib
            matplotlib.use("Agg")
            import matplotlib.pyplot as plt
            from mpl_toolkits.mplot3d import Axes3D  # noqa: F401

            xs = np.linspace(bounds["min_x"], bounds["max_x"], width)
            ys = np.linspace(bounds["min_y"], bounds["max_y"], height)
            X, Y = np.meshgrid(xs, ys)

            fig = plt.figure(figsize=(10, 7), dpi=140)
            ax = fig.add_subplot(111, projection="3d")
            ax.plot_surface(X, Y, surface, cmap="RdYlGn", linewidth=0, antialiased=True, alpha=0.92)
            if self.mission_data["trees"]:
                tree_x = [float(t["gps_location"]["x"]) for t in self.mission_data["trees"]]
                tree_y = [float(t["gps_location"]["y"]) for t in self.mission_data["trees"]]
                tree_z = [float(t["health_score"]) for t in self.mission_data["trees"]]
                ax.scatter(tree_x, tree_y, tree_z, c=tree_z, cmap="RdYlGn", edgecolors="black", s=18)
            ax.set_title("3D Apple Orchard Health Contour")
            ax.set_xlabel("Farm X / longitude offset")
            ax.set_ylabel("Farm Y / latitude offset")
            ax.set_zlabel("Health %")
            ax.set_zlim(0, 100)
            ax.view_init(elev=34, azim=-126)
            buffer = BytesIO()
            fig.tight_layout()
            fig.savefig(buffer, format="png", bbox_inches="tight")
            plt.close(fig)
            contour_3d_b64 = base64.b64encode(buffer.getvalue()).decode("utf-8")
        except Exception as exc:
            contour_3d_b64 = ""
            self._add_warning(f"3D contour rendering failed: {exc}")

        return contour_3d_b64, {
            "type": "apple_orchard_health_surface",
            "z_axis": "health_percentage",
            "bounds": bounds,
            "rows": mesh_rows
        }

    def generate_mission_report(self) -> Dict:
        """
        Generate comprehensive mission report with:
        - Tree count and health statistics
        - Disease distribution
        - Farm-wide health map
        - Individual tree log
        - Export-ready data
        """
        if self.crop_type == "apple":
            return self._apple_observation_report()

        health_map, contour_map = self.generate_farm_health_map()
        contour_3d_b64, contour_3d_mesh = self.generate_3d_contour_map()

        # Convert maps to base64 for transmission
        _, health_buffer = cv2.imencode('.jpg', health_map)
        health_map_b64 = base64.b64encode(health_buffer).decode('utf-8')

        _, contour_buffer = cv2.imencode('.jpg', contour_map)
        contour_map_b64 = base64.b64encode(contour_buffer).decode('utf-8')

        # Calculate statistics
        avg_health = np.mean([t["health_score"] for t in self.mission_data["trees"]]) if self.mission_data["trees"] else 0

        disease_distribution = {}
        for tree in self.mission_data["trees"]:
            for disease in tree["diseases"]:
                disease_distribution[disease] = disease_distribution.get(disease, 0) + 1

        health_percentage = round(
            (self.mission_data["healthy_trees"] / max(self.mission_data["total_trees"], 1)) * 100,
            2
        )

        report = {
            "mission_id": self.mission_data["mission_id"],
            "timestamp": datetime.now().isoformat(),
            "mission_parameters": {
                "crop_type": self.crop_type,
                "flight_altitude": self.mission_data["flight_altitude"],
                "overlap": self.mission_data["overlap"],
                "planned_waypoints": len(self.mission_data["waypoints"])
            },
            "farm_summary": {
                "total_trees": self.mission_data["total_trees"],
                "healthy_trees": self.mission_data["healthy_trees"],
                "diseased_trees": self.mission_data["diseased_trees"],
                "farm_area_hectares": self.mission_data["farm_area_hectares"],
                "average_health_score": round(avg_health, 2),
                "health_percentage": health_percentage
            },
            "data_quality": {
                "spatial_mode": self.mission_data["spatial_quality"],
                "coordinate_system": self.mission_data["coordinate_system"],
                "processed_images": self.mission_data["processed_images"],
                "georeferenced_images": self.mission_data["georeferenced_images"],
                "warnings": self.mission_data["warnings"]
            },
            "disease_distribution": disease_distribution,
            "tree_log": self.mission_data["trees"],
            "image_log": self.mission_data["image_log"],
            "visualizations": {
                "health_map": health_map_b64,
                "contour_map": contour_map_b64,
                "contour_3d": contour_3d_b64,
                "contour_3d_mesh": contour_3d_mesh
            },
            "recommendations": self._generate_recommendations()
        }

        return report

    @property
    def visible_canopy_candidates(self) -> int:
        return sum(
            capture.get("canopy_observations", {}).get("visible_candidates", 0)
            for capture in self.mission_data["image_log"]
        )

    def _apple_observation_report(self) -> Dict:
        warnings = [
            *self.mission_data["warnings"],
            "A crown may appear in multiple frames. Visible candidates may include other vegetation.",
            "A geographic contour requires a georeferenced orthomosaic."
        ]
        image_log = [
            {key: value for key, value in capture.items() if key != "analysis_summary"}
            for capture in self.mission_data["image_log"]
        ]
        return {
            "mission_id": self.mission_data["mission_id"],
            "timestamp": datetime.now().isoformat(),
            "mission_parameters": {
                "crop_type": self.crop_type,
                "flight_altitude": self.mission_data["flight_altitude"],
                "overlap": self.mission_data["overlap"],
                "planned_waypoints": len(self.mission_data["waypoints"])
            },
            "farm_summary": {
                "total_trees": None,
                "healthy_trees": None,
                "diseased_trees": None,
                "farm_area_hectares": self.mission_data["farm_area_hectares"],
                "average_health_score": None,
                "health_percentage": None,
                "visible_canopy_candidates": self.visible_canopy_candidates
            },
            "data_quality": {
                "spatial_mode": self.mission_data["spatial_quality"],
                "coordinate_system": self.mission_data["coordinate_system"],
                "processed_images": self.mission_data["processed_images"],
                "georeferenced_images": self.mission_data["georeferenced_images"],
                "field_validated": False,
                "warnings": warnings
            },
            "disease_distribution": {},
            "tree_log": [],
            "image_log": image_log,
            "visualizations": {"health_map": None, "contour_map": None, "contour_3d": None, "contour_3d_mesh": None},
            "recommendations": []
        }

    def generate_pdf_report(self) -> bytes:
        """Render a printable PDF report with summary, maps, and tree samples."""
        import matplotlib.pyplot as plt
        from matplotlib.backends.backend_pdf import PdfPages

        report = self.generate_mission_report()

        pdf_buffer = BytesIO()

        with PdfPages(pdf_buffer) as pdf:
            # Summary page
            fig = plt.figure(figsize=(11.69, 8.27))
            fig.patch.set_facecolor("white")
            ax_text = fig.add_axes([0.05, 0.08, 0.52, 0.84])
            ax_text.axis("off")

            summary = report["farm_summary"]
            quality = report["data_quality"]
            lines = [
                f"Mission ID: {report['mission_id']}",
                f"Generated: {report['timestamp']}",
                f"Crop: {report['mission_parameters']['crop_type']}",
                f"Farm Area: {summary['farm_area_hectares']} ha",
                f"Processed Images: {quality['processed_images']}",
                f"Georeferenced Images: {quality['georeferenced_images']}",
                f"Spatial Mode: {quality['spatial_mode']}",
                f"Coordinate System: {quality['coordinate_system']}",
                "",
            ]
            if self.crop_type == "apple":
                lines.append(f"Visible canopy candidates: {summary['visible_canopy_candidates']}")
            else:
                lines.extend([
                    f"Total Trees: {summary['total_trees']}",
                    f"Healthy Trees: {summary['healthy_trees']}",
                    f"Diseased Trees: {summary['diseased_trees']}",
                    f"Average Health Score: {summary['average_health_score']}%",
                    f"Healthy Tree Ratio: {summary['health_percentage']}%"
                ])

            ax_text.text(
                0,
                1,
                "AgriVision Pro Mission Report",
                fontsize=22,
                fontweight="bold",
                va="top"
            )
            ax_text.text(0, 0.92, "\n".join(lines), fontsize=11, va="top")

            warnings = quality.get("warnings", [])
            if warnings:
                warning_block = "\n".join(f"- {item}" for item in warnings[:6])
                ax_text.text(
                    0,
                    0.46,
                    "Data Quality Warnings\n" + warning_block,
                    fontsize=10,
                    va="top",
                    bbox={"facecolor": "#fff3cd", "edgecolor": "#e0a800", "boxstyle": "round,pad=0.4"}
                )

            recommendations = report.get("recommendations", [])
            if recommendations:
                rec_block = "\n".join(f"- {item}" for item in recommendations[:6])
                ax_text.text(
                    0,
                    0.2,
                    "Recommendations\n" + rec_block,
                    fontsize=10,
                    va="top",
                    bbox={"facecolor": "#e8f5e9", "edgecolor": "#43a047", "boxstyle": "round,pad=0.4"}
                )

            if self.crop_type == "apple":
                pdf.savefig(fig, bbox_inches="tight")
                plt.close(fig)
            else:
                self._render_tree_report_pages(pdf, plt, fig, report)

        return pdf_buffer.getvalue()

    def _render_tree_report_pages(self, pdf, plt, fig, report):
        summary = report["farm_summary"]
        health_map, contour_map = self.generate_farm_health_map()

        ax_chart = fig.add_axes([0.62, 0.56, 0.33, 0.3])
        ax_chart.bar(
            ["Healthy", "Diseased"],
            [summary["healthy_trees"], summary["diseased_trees"]],
            color=["#2e7d32", "#c62828"]
        )
        ax_chart.set_title("Tree Health Distribution")
        ax_chart.set_ylabel("Count")

        disease_items = report["disease_distribution"]
        ax_disease = fig.add_axes([0.62, 0.14, 0.33, 0.3])
        if disease_items:
            names = list(disease_items.keys())[:8]
            counts = [disease_items[name] for name in names]
            ax_disease.barh([name.replace("_", " ") for name in names], counts, color="#ef6c00")
            ax_disease.set_title("Detected Issues")
        else:
            ax_disease.text(0.5, 0.5, "No disease detections", ha="center", va="center")
            ax_disease.set_axis_off()

        pdf.savefig(fig, bbox_inches="tight")
        plt.close(fig)

        # Map page
        fig, axes = plt.subplots(1, 2, figsize=(11.69, 8.27))
        axes[0].imshow(cv2.cvtColor(health_map, cv2.COLOR_BGR2RGB))
        axes[0].set_title("Health Distribution Map")
        axes[0].axis("off")
        axes[1].imshow(cv2.cvtColor(contour_map, cv2.COLOR_BGR2RGB))
        axes[1].set_title("Contour and Tree Position Map")
        axes[1].axis("off")
        pdf.savefig(fig, bbox_inches="tight")
        plt.close(fig)

        # Tree log sample page
        fig, ax = plt.subplots(figsize=(11.69, 8.27))
        ax.axis("off")
        tree_rows = [
            [
                tree["tree_id"],
                f"{tree['gps_location']['x']:.5f}",
                f"{tree['gps_location']['y']:.5f}",
                f"{tree['health_score']:.1f}%",
                tree["status"],
                ", ".join(tree["diseases"])[:40] or "-"
            ]
            for tree in report["tree_log"][:25]
        ]
        if tree_rows:
            table = ax.table(
                cellText=tree_rows,
                colLabels=["Tree ID", "X/Lon", "Y/Lat", "Health", "Status", "Diseases"],
                loc="center",
                cellLoc="left"
            )
            table.auto_set_font_size(False)
            table.set_fontsize(8)
            table.scale(1, 1.4)
            ax.set_title("Tree Log Sample", fontsize=16, fontweight="bold", pad=20)
        else:
            ax.text(0.5, 0.5, "No tree detections available for tabular export.", ha="center", va="center")
        pdf.savefig(fig, bbox_inches="tight")
        plt.close(fig)

    def to_snapshot(self) -> Dict:
        """Serialize mission state for persistence."""
        return {
            "version": 1,
            "crop_type": self.crop_type,
            "mission_data": self.mission_data,
            **({"historical_apple_estimates": self._historical_apple_estimates}
               if self._historical_apple_estimates else {})
        }

    @classmethod
    def from_snapshot(cls, snapshot: Dict) -> "FarmMissionController":
        """Rehydrate a mission session from stored JSON data."""
        controller = cls(crop_type=snapshot.get("crop_type", "apple"))
        controller.mission_data.update(snapshot.get("mission_data", {}))
        controller._historical_apple_estimates = snapshot.get("historical_apple_estimates", {})
        if controller.crop_type == "apple" and controller.mission_data["trees"]:
            controller._historical_apple_estimates = {
                key: controller.mission_data[key]
                for key in ("trees", "total_trees", "healthy_trees", "diseased_trees")
            }
            controller.mission_data.update(trees=[], total_trees=0, healthy_trees=0, diseased_trees=0)
            controller._add_warning("Historical orchard health estimates are excluded. Reprocess the source imagery for canopy observations.")
        return controller

    def _generate_recommendations(self) -> List[str]:
        """Generate treatment recommendations based on findings"""
        recommendations = []

        diseased_percentage = (self.mission_data["diseased_trees"] / max(self.mission_data["total_trees"], 1)) * 100

        if diseased_percentage > 50:
            recommendations.append("URGENT: Over 50% of trees show disease symptoms. Immediate farm-wide treatment recommended.")
        elif diseased_percentage > 25:
            recommendations.append("WARNING: 25-50% of trees are diseased. Schedule treatment within 1 week.")
        elif diseased_percentage > 10:
            recommendations.append("ATTENTION: 10-25% disease rate detected. Monitor closely and treat affected areas.")
        else:
            recommendations.append("Farm health is good. Continue regular monitoring.")

        # Disease-specific recommendations
        disease_dist = {}
        for tree in self.mission_data["trees"]:
            for disease in tree["diseases"]:
                disease_dist[disease] = disease_dist.get(disease, 0) + 1

        for disease, count in disease_dist.items():
            if "healthy" not in disease.lower() and count > 5:
                recommendations.append(f"Detected {count} cases of {disease}. Consult treatment protocols.")

        return recommendations

    async def execute_mission(self, drone_controller, farm_params: Dict) -> Dict:
        """
        Execute complete automated mission:
        1. Plan flight path
        2. Fly drone along waypoints
        3. Capture images
        4. Process images
        5. Generate report

        Note: This is a simulation framework. Real implementation would
        interface with actual drone hardware via MAVLink.
        """
        self.mission_data["start_time"] = datetime.now().isoformat()

        # Plan mission
        mission_plan = self.plan_mission(farm_params)

        # Simulate mission execution
        # In production, this would:
        # - ARM drone
        # - Takeoff
        # - Navigate waypoints
        # - Capture real images
        # - Process in real-time

        print(f"Mission {mission_plan['mission_id']} started")
        print(f"Scanning {farm_params['hectares']} hectares")
        print(f"Estimated trees: {mission_plan['estimated_trees']}")

        # For now, return mission plan
        # Real implementation would await drone operations

        self.mission_data["end_time"] = datetime.now().isoformat()

        return mission_plan
