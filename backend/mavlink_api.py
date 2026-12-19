"""
Agricultural Drone Backend API
FastAPI server for dashboard integration with Pixhawk/PX4 via MAVLink
Supports real-time telemetry streaming, mission control, and image processing
"""

from fastapi import FastAPI, WebSocket, WebSocketDisconnect, HTTPException, UploadFile, File, Form
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import StreamingResponse, JSONResponse
from pydantic import BaseModel
from typing import Optional, List, Dict
import asyncio
import json
import math
import os
import cv2
import numpy as np
from datetime import datetime
from pymavlink import mavutil, mavwp
import threading
import base64
import re
import time
try:
    from crop_health_detector import CropHealthDetector
    CROP_HEALTH_AVAILABLE = True
except ImportError as e:
    print(f"Warning: Crop health detector not available: {e}")
    CROP_HEALTH_AVAILABLE = False
    CropHealthDetector = None
from io import BytesIO
from PIL import Image
from pathlib import Path
from functools import lru_cache

from mission_session_store import MissionSessionStore

EARTH_RADIUS_M = 6378137.0
TELEMETRY_MAX_AGE_SEC = 3.0

# Initialize FastAPI
app = FastAPI(
    title="AgriVision Pro API",
    description="Backend API for agricultural drone operations with Pixhawk/PX4",
    version="1.0.0"
)

# CORS configuration for React dashboard
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],  # In production, specify your dashboard URL
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

def _direct_flight_enabled():
    return os.environ.get("AGRIVISION_ENABLE_DIRECT_FLIGHT") == "1"


@app.middleware("http")
async def guard_direct_flight(request, call_next):
    path = request.url.path.rstrip("/")
    if request.method == "POST" and path == "/api/mission/upload-active":
        return JSONResponse(status_code=409, content={"detail": "Legacy upload is disabled. Review each sortie in Farm Scanner and import its plan in QGroundControl."})
    if request.method == "POST" and path.startswith("/api/flight/"):
        if not _direct_flight_enabled():
            return JSONResponse(status_code=403, content={"detail": "Direct flight commands are disabled in this review build. Use QGroundControl for flight control."})
        origin = request.headers.get("origin")
        if origin and origin not in {"http://localhost:3000", "http://127.0.0.1:3000"}:
            return JSONResponse(status_code=403, content={"detail": "Untrusted flight-command origin"})
    return await call_next(request)


# =====================================================================
# MAVLINK CONNECTION MANAGER
# =====================================================================

class MAVLinkConnection:
    """
    Manages MAVLink connection to Pixhawk/PX4 flight controller
    """
    
    def __init__(self, connection_string='/dev/ttyACM0', baud=57600):
        """
        Initialize MAVLink connection
        
        Args:
            connection_string: Serial port or UDP address
                - Serial: '/dev/ttyACM0' (USB), '/dev/ttyAMA0' (UART on RPi)
                - SITL: 'udp:127.0.0.1:14550'
                - Telemetry Radio: '/dev/ttyUSB0'
            baud: Baud rate (57600 or 921600 recommended)
        """
        self.connection_string = connection_string
        self.baud = baud
        self.master = None
        self.connected = False
        self.recv_lock = threading.Lock()
        self.running = False
        self.gcs_heartbeat_thread = None
        self.connected_at = None
        self.last_message_at = None
        self.last_heartbeat_at = None
        self._last_telemetry_receipt = None
        self._last_heartbeat_receipt = None
        self.autopilot_name = 'UNKNOWN'
        self.vehicle_type = 'UNKNOWN'
        self.supported_modes = []
        self.home_position = None
        self.last_uploaded_mission = None
        
        # Latest telemetry data
        self.vehicle_source = None
        self.position_received_at = None
        self.battery_received_at = None
        self.telemetry = {
            'gps_status': 'No Fix',
            'satellites': 0,
            'battery_percentage': None,
            'battery_voltage': 0,
            'battery_current': 0,
            'latitude': 0,
            'longitude': 0,
            'altitude': 0,
            'altitude_relative': 0,
            'ground_speed': 0,
            'heading': 0,
            'roll': 0,
            'pitch': 0,
            'yaw': 0,
            'mode': 'UNKNOWN',
            'armed': False,
            'system_status': 'UNKNOWN',
            'timestamp': datetime.now().isoformat()
        }
    
    def connect(self):
        """
        Establish connection to flight controller
        """
        try:
            print(f"Connecting to flight controller at {self.connection_string}...")
            gcs_component = mavutil.mavlink.MAV_COMP_ID_MISSIONPLANNER
            
            if self.connection_string.startswith(('udp', 'tcp')):
                # Network connection (SITL or MAVLink bridge)
                self.master = mavutil.mavlink_connection(
                    self.connection_string,
                    source_system=255,
                    source_component=gcs_component,
                )
            else:
                # Serial connection (hardware)
                self.master = mavutil.mavlink_connection(
                    self.connection_string,
                    baud=self.baud,
                    source_system=255,
                    source_component=gcs_component,
                )
            
            # Wait for heartbeat
            print("Waiting for heartbeat...")
            heartbeat = self.wait_for_autopilot()
            if heartbeat is None:
                raise TimeoutError("No autopilot heartbeat within 10 seconds")
            self.vehicle_source = (heartbeat.get_srcSystem(), heartbeat.get_srcComponent())
            self.master.target_system, self.master.target_component = self.vehicle_source
            self.last_heartbeat_at = datetime.now()
            self._last_heartbeat_receipt = time.monotonic()
            self._update_vehicle_profile(heartbeat)

            print(f"✓ Connected! System ID: {self.master.target_system}, Component ID: {self.master.target_component}")
            
            self.connected = True
            self.connected_at = datetime.now()
            
            # Request data streams
            self._request_data_streams()
            
            # Start telemetry thread
            self.running = True
            self.telemetry_thread = threading.Thread(target=self._telemetry_loop, daemon=True)
            self.telemetry_thread.start()
            self.gcs_heartbeat_thread = threading.Thread(target=self._gcs_heartbeat_loop, daemon=True)
            self.gcs_heartbeat_thread.start()
            
            return True
            
        except Exception as e:
            print(f"✗ Connection failed: {e}")
            self.disconnect()
            return False

    def wait_for_autopilot(self, timeout=10):
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            remaining = max(0, deadline - time.monotonic())
            msg = self.master.recv_match(type='HEARTBEAT', blocking=True, timeout=remaining)
            if msg is None:
                break
            if (msg.get_srcSystem() > 0 and msg.get_srcComponent() == mavutil.mavlink.MAV_COMP_ID_AUTOPILOT1
                    and msg.autopilot != mavutil.mavlink.MAV_AUTOPILOT_INVALID
                    and msg.type != mavutil.mavlink.MAV_TYPE_GCS):
                return msg
        return None

    def from_selected_vehicle(self, message):
        return (message.get_srcSystem(), message.get_srcComponent()) == self.vehicle_source


    def _enum_name(self, enum_group, value, default='UNKNOWN'):
        try:
            entry = mavutil.mavlink.enums[enum_group][value]
            return entry.name
        except Exception:
            return default

    def _update_vehicle_profile(self, heartbeat_msg):
        """Infer firmware and airframe details from heartbeat messages."""
        self.autopilot_name = self._enum_name('MAV_AUTOPILOT', heartbeat_msg.autopilot)
        self.vehicle_type = self._enum_name('MAV_TYPE', heartbeat_msg.type)
        try:
            mode_mapping = self.master.mode_mapping() or {}
            self.supported_modes = sorted(mode_mapping.keys())
        except Exception:
            self.supported_modes = []

    def _resolve_mode_name(self, requested_mode):
        """Translate user-friendly mode names to the connected autopilot's mode map."""
        mode_mapping = self.master.mode_mapping() or {}
        requested = requested_mode.upper()
        if requested in mode_mapping:
            return requested

        aliases = {
            'GUIDED': ['GUIDED', 'OFFBOARD', 'POSCTL', 'LOITER'],
            'AUTO': ['AUTO', 'AUTO_MISSION', 'MISSION'],
            'RTL': ['RTL', 'AUTO_RTL', 'RETURN'],
            'LAND': ['LAND', 'AUTO_LAND'],
            'TAKEOFF': ['TAKEOFF', 'AUTO_TAKEOFF'],
            'LOITER': ['LOITER', 'AUTO_LOITER', 'POSCTL', 'HOLD'],
        }

        for candidate in aliases.get(requested, [requested]):
            if candidate in mode_mapping:
                return candidate

        supported = ', '.join(sorted(mode_mapping.keys())) or 'none reported'
        raise ValueError(
            f"Mode '{requested_mode}' is not supported by the connected autopilot. Supported modes: {supported}"
        )

    def _current_origin(self):
        """Use a real GPS anchor for local mission uploads."""
        lat = self.telemetry.get('latitude')
        lon = self.telemetry.get('longitude')
        if lat and lon and (abs(lat) > 1e-7 or abs(lon) > 1e-7):
            return {
                'latitude': float(lat),
                'longitude': float(lon),
                'altitude': float(self.telemetry.get('altitude_relative') or self.telemetry.get('altitude') or 0.0),
            }
        if self.home_position:
            return self.home_position.copy()
        raise RuntimeError("Live GPS origin is not available yet. Wait for a real position fix before uploading a mission.")

    def _offset_meters_to_latlon(self, origin_lat, origin_lon, x_meters, y_meters):
        """Convert local mission-grid meters to approximate global coordinates."""
        earth_radius = 6378137.0
        delta_lat = (y_meters / earth_radius) * (180.0 / np.pi)
        cos_lat = max(np.cos(np.radians(origin_lat)), 1e-6)
        delta_lon = (x_meters / (earth_radius * cos_lat)) * (180.0 / np.pi)
        return origin_lat + delta_lat, origin_lon + delta_lon
    
    def disconnect(self):
        """
        Close MAVLink connection
        """
        self.running = False
        self.connected = False
        self.connected_at = None
        self.last_message_at = None
        self.last_heartbeat_at = None
        self._last_telemetry_receipt = None
        self._last_heartbeat_receipt = None
        self.last_uploaded_mission = None
        if self.master:
            self.master.close()
        print("✓ Disconnected from flight controller")
    
    def _request_data_streams(self):
        """
        Request telemetry data streams from flight controller
        """
        # Request all data streams at 4 Hz
        for stream_id in range(13):
            self.master.mav.request_data_stream_send(
                self.master.target_system,
                self.master.target_component,
                stream_id,
                4,  # 4 Hz
                1   # Start streaming
            )
    
    def _telemetry_loop(self):
        """
        Background thread to continuously read telemetry
        """
        while self.running and self.connected:
            try:
                with self.recv_lock:
                    msg = self.master.recv_match(blocking=True, timeout=1)
                
                if msg is None or not self.from_selected_vehicle(msg):
                    continue
                
                msg_type = msg.get_type()
                received_at = datetime.now()
                receipt = time.monotonic()
                telemetry = self.telemetry.copy()
                
                # GPS data
                if msg_type == 'GPS_RAW_INT':
                    telemetry['latitude'] = msg.lat / 1e7
                    telemetry['longitude'] = msg.lon / 1e7
                    telemetry['altitude'] = msg.alt / 1000  # mm to meters
                    telemetry['satellites'] = msg.satellites_visible
                    
                    # GPS fix status
                    gps_fix = msg.fix_type
                    if gps_fix == 0:
                        telemetry['gps_status'] = 'No Fix'
                    elif gps_fix == 1:
                        telemetry['gps_status'] = 'No Fix'
                    elif gps_fix == 2:
                        telemetry['gps_status'] = '2D Fix'
                    elif gps_fix == 3:
                        telemetry['gps_status'] = '3D Fix'
                    elif gps_fix >= 4:
                        telemetry['gps_status'] = 'RTK Fixed'
                
                # Position data
                elif msg_type == 'GLOBAL_POSITION_INT':
                    self.position_received_at = receipt
                    telemetry['latitude'] = msg.lat / 1e7
                    telemetry['longitude'] = msg.lon / 1e7
                    telemetry['altitude'] = msg.alt / 1000
                    telemetry['altitude_relative'] = msg.relative_alt / 1000
                    telemetry['ground_speed'] = np.sqrt(msg.vx**2 + msg.vy**2) / 100  # cm/s to m/s
                    telemetry['heading'] = msg.hdg / 100  # centidegrees to degrees
                    if abs(telemetry['latitude']) > 1e-7 or abs(telemetry['longitude']) > 1e-7:
                        self.home_position = {
                            'latitude': telemetry['latitude'],
                            'longitude': telemetry['longitude'],
                            'altitude': telemetry['altitude_relative'],
                        }
                
                # Battery data
                elif msg_type == 'BATTERY_STATUS':
                    valid_remaining = 0 <= msg.battery_remaining <= 100
                    telemetry['battery_percentage'] = msg.battery_remaining if valid_remaining else None
                    self.battery_received_at = receipt if valid_remaining else None
                    telemetry['battery_voltage'] = msg.voltages[0] / 1000 if msg.voltages[0] != -1 else 0
                    telemetry['battery_current'] = msg.current_battery / 100 if msg.current_battery != -1 else 0
                
                # Attitude data
                elif msg_type == 'ATTITUDE':
                    telemetry['roll'] = np.degrees(msg.roll)
                    telemetry['pitch'] = np.degrees(msg.pitch)
                    telemetry['yaw'] = np.degrees(msg.yaw)
                
                # Heartbeat (system status, mode, armed)
                elif msg_type == 'HEARTBEAT':
                    telemetry['armed'] = bool(msg.base_mode & mavutil.mavlink.MAV_MODE_FLAG_SAFETY_ARMED)
                    self._update_vehicle_profile(msg)
                    telemetry['mode'] = self._get_mode_string(msg.custom_mode)
                    telemetry['system_status'] = mavutil.mavlink.enums['MAV_STATE'][msg.system_status].name
                
                # Publish the whole snapshot only after applying the packet.
                telemetry['timestamp'] = received_at.isoformat()
                self.telemetry = telemetry
                self.last_message_at = received_at
                self._last_telemetry_receipt = receipt
                if msg_type == 'HEARTBEAT':
                    self.last_heartbeat_at = received_at
                    self._last_heartbeat_receipt = receipt

            except Exception as e:
                print(f"Telemetry error: {e}")
                continue

    def _gcs_heartbeat_loop(self):
        """Announce this backend as an active GCS to keep the control link healthy."""
        while self.running and self.connected:
            try:
                self.master.mav.heartbeat_send(
                    mavutil.mavlink.MAV_TYPE_GCS,
                    mavutil.mavlink.MAV_AUTOPILOT_INVALID,
                    0,
                    0,
                    mavutil.mavlink.MAV_STATE_ACTIVE,
                )
            except Exception as e:
                print(f"GCS heartbeat error: {e}")
            time.sleep(1)
    
    def _get_mode_string(self, custom_mode):
        """
        Convert custom mode to a readable string when possible
        """
        try:
            if self.master and getattr(self.master, 'flightmode', None):
                return str(self.master.flightmode)
        except Exception:
            pass

        # PX4 mode mapping (simplified)
        px4_modes = {
            0: 'MANUAL',
            1: 'ALTCTL',
            2: 'POSCTL',
            3: 'AUTO_MISSION',
            4: 'AUTO_LOITER',
            5: 'AUTO_RTL',
            6: 'ACRO',
            7: 'OFFBOARD',
            8: 'STABILIZED',
            9: 'RATTITUDE',
            10: 'AUTO_TAKEOFF',
            11: 'AUTO_LAND',
            12: 'AUTO_FOLLOW_TARGET',
            13: 'AUTO_PRECLAND'
        }
        return px4_modes.get(custom_mode, f'UNKNOWN({custom_mode})')
    
    def get_telemetry(self):
        """
        Get latest telemetry data
        """
        return self.telemetry.copy()

    def telemetry_health(self):
        heartbeat = self._last_heartbeat_receipt
        telemetry = self._last_telemetry_receipt
        now = time.monotonic()
        heartbeat_age = now - heartbeat if heartbeat is not None else None
        telemetry_age = now - telemetry if telemetry is not None else None
        return {
            "heartbeat_age_sec": round(heartbeat_age, 3) if heartbeat_age is not None else None,
            "telemetry_age_sec": round(telemetry_age, 3) if telemetry_age is not None else None,
            "telemetry_fresh": all(
                age is not None and 0 <= age <= TELEMETRY_MAX_AGE_SEC
                for age in (heartbeat_age, telemetry_age)
            ),
        }

    def _relative_altitude(self, snapshot=None):
        sample = snapshot or self.telemetry
        relative_altitude = sample.get('altitude_relative')
        if relative_altitude is None:
            return float(sample.get('altitude') or 0.0)
        return float(relative_altitude)

    def _wait_for_telemetry(self, predicate, timeout, description, poll_interval=0.2):
        deadline = time.time() + timeout
        last_snapshot = self.get_telemetry()
        while time.time() < deadline:
            snapshot = self.get_telemetry()
            last_snapshot = snapshot
            if predicate(snapshot):
                return snapshot
            time.sleep(poll_interval)

        raise TimeoutError(
            f"{description} was not confirmed. "
            f"Last telemetry: mode={last_snapshot.get('mode')}, "
            f"armed={last_snapshot.get('armed')}, "
            f"rel_alt={self._relative_altitude(last_snapshot):.2f}m, "
            f"gps={last_snapshot.get('gps_status')}"
        )
    
    def arm(self):
        """
        Arm the drone
        """
        if not self.connected:
            raise Exception("Not connected to flight controller")
        
        self.master.mav.command_long_send(
            self.master.target_system,
            self.master.target_component,
            mavutil.mavlink.MAV_CMD_COMPONENT_ARM_DISARM,
            0,
            1, 0, 0, 0, 0, 0, 0
        )
        self._wait_for_telemetry(
            lambda telemetry: bool(telemetry.get('armed')),
            timeout=10,
            description="Armed state",
        )
        print("✓ Drone armed")
        return True
    
    def disarm(self):
        """
        Disarm the drone
        """
        if not self.connected:
            raise Exception("Not connected to flight controller")
        
        self.master.mav.command_long_send(
            self.master.target_system,
            self.master.target_component,
            mavutil.mavlink.MAV_CMD_COMPONENT_ARM_DISARM,
            0,
            0, 0, 0, 0, 0, 0, 0
        )
        self._wait_for_telemetry(
            lambda telemetry: not bool(telemetry.get('armed')),
            timeout=10,
            description="Disarmed state",
        )
        print("✓ Drone disarmed")
        return True
    
    def set_mode(self, mode_name):
        """
        Set flight mode
        
        Args:
            mode_name: 'GUIDED', 'AUTO', 'STABILIZE', 'LOITER', 'RTL', etc.
        """
        if not self.connected:
            raise Exception("Not connected to flight controller")
        
        resolved_mode = self._resolve_mode_name(mode_name)
        mode_id = self.master.mode_mapping()[resolved_mode]
        self.master.mav.set_mode_send(
            self.master.target_system,
            mavutil.mavlink.MAV_MODE_FLAG_CUSTOM_MODE_ENABLED,
            mode_id,
        )
        self.master.set_mode(mode_id)

        mode_deadline = time.time() + 8
        while time.time() < mode_deadline:
            current_mode = str(
                getattr(self.master, 'flightmode', None)
                or self.telemetry.get('mode')
                or ''
            ).upper()
            if current_mode == resolved_mode:
                print(f"✓ Mode set to {resolved_mode}")
                return True
            time.sleep(0.2)

        current_mode = str(
            getattr(self.master, 'flightmode', None)
            or self.telemetry.get('mode')
            or 'UNKNOWN'
        )
        raise TimeoutError(f"Flight mode change to {resolved_mode} was not confirmed. Current mode: {current_mode}")
    
    def takeoff(self, altitude):
        """
        Takeoff to specified altitude
        
        Args:
            altitude: Target altitude in meters
        """
        if not self.connected:
            raise Exception("Not connected to flight controller")

        if altitude <= 0:
            raise ValueError("Takeoff altitude must be greater than 0 meters")

        gps_status = str(self.telemetry.get('gps_status') or 'UNKNOWN')
        if gps_status in {'No Fix', '2D Fix', 'UNKNOWN'}:
            raise RuntimeError(
                f"Takeoff blocked because GPS is not ready for autonomous flight. Current GPS status: {gps_status}"
            )
        
        # Put the vehicle in the closest supported guided/autonomous control mode.
        self.set_mode('GUIDED')

        if not self.telemetry.get('armed'):
            self.arm()

        starting_altitude = self._relative_altitude()
        target_altitude = float(altitude)
        
        # Send takeoff command
        self.master.mav.command_long_send(
            self.master.target_system,
            self.master.target_component,
            mavutil.mavlink.MAV_CMD_NAV_TAKEOFF,
            0,  # confirmation
            0, 0, 0, 0,  # params 1-4
            0, 0,  # params 5-6 (lat, lon)
            altitude  # param 7 (altitude)
        )

        climb_confirmation_altitude = max(
            starting_altitude + 0.7,
            min(target_altitude * 0.25, target_altitude - 0.2),
        )
        climb_confirmation_altitude = min(climb_confirmation_altitude, target_altitude)
        target_confirmation_altitude = max(
            0.5,
            target_altitude - max(0.75, target_altitude * 0.15),
        )

        self._wait_for_telemetry(
            lambda telemetry: bool(telemetry.get('armed'))
            and self._relative_altitude(telemetry) >= climb_confirmation_altitude,
            timeout=20,
            description=f"Initial climb above {climb_confirmation_altitude:.1f}m",
        )

        reached_snapshot = self._wait_for_telemetry(
            lambda telemetry: bool(telemetry.get('armed'))
            and self._relative_altitude(telemetry) >= target_confirmation_altitude,
            timeout=max(25, min(60, int(target_altitude * 5))),
            description=f"Takeoff target altitude near {target_altitude:.1f}m",
        )

        print(
            f"✓ Takeoff confirmed: requested={target_altitude:.1f}m, "
            f"reached={self._relative_altitude(reached_snapshot):.1f}m"
        )
        return reached_snapshot
    
    def goto_position(self, lat, lon, alt):
        """
        Navigate to GPS position
        
        Args:
            lat: Latitude in degrees
            lon: Longitude in degrees
            alt: Altitude in meters (relative)
        """
        if not self.connected:
            raise Exception("Not connected to flight controller")

        self.set_mode('GUIDED')
        self.master.mav.set_position_target_global_int_send(
            0,  # timestamp
            self.master.target_system,
            self.master.target_component,
            mavutil.mavlink.MAV_FRAME_GLOBAL_RELATIVE_ALT_INT,
            0b0000111111111000,  # type_mask (only positions enabled)
            int(lat * 1e7),  # lat
            int(lon * 1e7),  # lon
            alt,  # alt
            0, 0, 0,  # vx, vy, vz
            0, 0, 0,  # afx, afy, afz
            0, 0  # yaw, yaw_rate
        )
        
        print(f"✓ Goto position: ({lat}, {lon}) at {alt}m")
        return True
    
    def land(self):
        """
        Initiate landing
        """
        if not self.connected:
            raise Exception("Not connected to flight controller")

        current_snapshot = self.get_telemetry()
        if not current_snapshot.get('armed') and self._relative_altitude(current_snapshot) <= 0.3:
            print("✓ Vehicle already landed and disarmed")
            return current_snapshot
        
        self.master.mav.command_long_send(
            self.master.target_system,
            self.master.target_component,
            mavutil.mavlink.MAV_CMD_NAV_LAND,
            0,  # confirmation
            0, 0, 0, 0, 0, 0, 0  # params
        )

        self._wait_for_telemetry(
            lambda telemetry: str(telemetry.get('mode') or '').upper() == 'LAND'
            or self._relative_altitude(telemetry) <= max(0.5, self._relative_altitude(current_snapshot) - 0.5),
            timeout=15,
            description="Landing descent",
        )

        landed_snapshot = self._wait_for_telemetry(
            lambda telemetry: not bool(telemetry.get('armed'))
            and self._relative_altitude(telemetry) <= 0.3,
            timeout=60,
            description="Landing touchdown",
        )

        print(
            f"✓ Landing confirmed: rel_alt={self._relative_altitude(landed_snapshot):.1f}m, "
            f"armed={landed_snapshot.get('armed')}"
        )
        return landed_snapshot
    
    def return_to_launch(self):
        """
        Return to launch position
        """
        if not self.connected:
            raise Exception("Not connected to flight controller")
        
        self.set_mode('RTL')
        print("✓ RTL activated")
        return True

    def upload_local_mission(self, local_waypoints):
        """Upload the active mission plan to the connected controller using current GPS as the origin."""
        if not self.connected:
            raise Exception("Not connected to flight controller")
        if not local_waypoints:
            raise ValueError("No mission waypoints were provided for upload")

        origin = self._current_origin()
        mission_items = []
        for waypoint in local_waypoints:
            if waypoint.get('lat') is not None and waypoint.get('lon') is not None:
                lat = float(waypoint['lat'])
                lon = float(waypoint['lon'])
            else:
                lat, lon = self._offset_meters_to_latlon(
                    origin['latitude'],
                    origin['longitude'],
                    float(waypoint.get('x', 0.0)),
                    float(waypoint.get('y', 0.0)),
                )
            mission_items.append({
                'lat': lat,
                'lon': lon,
                'alt': float(waypoint.get('z', self.telemetry.get('altitude_relative') or 10.0)),
            })

        mission_loader = mavwp.MAVWPLoader()
        mission_loader.add(
            mavutil.mavlink.MAVLink_mission_item_message(
                self.master.target_system,
                self.master.target_component,
                0,
                mavutil.mavlink.MAV_FRAME_GLOBAL_RELATIVE_ALT,
                mavutil.mavlink.MAV_CMD_NAV_WAYPOINT,
                0,
                1,
                0,
                0,
                0,
                0,
                origin['latitude'],
                origin['longitude'],
                0,
            )
        )

        for index, item in enumerate(mission_items, start=1):
            mission_loader.add(
                mavutil.mavlink.MAVLink_mission_item_message(
                    self.master.target_system,
                    self.master.target_component,
                    index,
                    mavutil.mavlink.MAV_FRAME_GLOBAL_RELATIVE_ALT,
                    mavutil.mavlink.MAV_CMD_NAV_WAYPOINT,
                    0,
                    1,
                    0,
                    2.0,
                    0,
                    0,
                    item['lat'],
                    item['lon'],
                    item['alt'],
                )
            )

        with self.recv_lock:
            self.master.waypoint_clear_all_send()
            time.sleep(0.25)
            self.master.waypoint_count_send(mission_loader.count())

            for _ in range(mission_loader.count()):
                request = None
                observed_types = []
                request_deadline = time.time() + 5
                while time.time() < request_deadline:
                    candidate = self.master.recv_match(
                        blocking=True,
                        timeout=min(1, max(request_deadline - time.time(), 0.1))
                    )
                    if candidate is None:
                        continue

                    candidate_type = candidate.get_type()
                    if candidate_type in {'MISSION_REQUEST_INT', 'MISSION_REQUEST', 'WAYPOINT_REQUEST'}:
                        request = candidate
                        break

                    if candidate_type not in observed_types:
                        observed_types.append(candidate_type)

                if request is None:
                    observed_text = ', '.join(observed_types) if observed_types else 'none'
                    raise TimeoutError(
                        "Mission upload timed out while waiting for waypoint requests. "
                        f"Observed MAVLink messages during upload: {observed_text}"
                    )

                seq = int(request.seq)
                if seq < 0 or seq >= mission_loader.count():
                    raise RuntimeError(f"Autopilot requested invalid mission sequence {seq}")

                self.master.mav.send(mission_loader.wp(seq))

            ack = None
            observed_ack_types = []
            ack_deadline = time.time() + 8
            while time.time() < ack_deadline:
                candidate = self.master.recv_match(
                    blocking=True,
                    timeout=min(1, max(ack_deadline - time.time(), 0.1))
                )
                if candidate is None:
                    continue

                candidate_type = candidate.get_type()
                if candidate_type in {'MISSION_ACK', 'WAYPOINT_ACK'}:
                    ack = candidate
                    break

                if candidate_type not in observed_ack_types:
                    observed_ack_types.append(candidate_type)

            if ack is None:
                observed_text = ', '.join(observed_ack_types) if observed_ack_types else 'none'
                raise TimeoutError(
                    "Mission upload finished sending waypoints but no MISSION_ACK arrived. "
                    f"Observed MAVLink messages after upload: {observed_text}"
                )
            if getattr(ack, 'type', None) != mavutil.mavlink.MAV_MISSION_ACCEPTED:
                ack_type = getattr(ack, 'type', None)
                raise RuntimeError(f"Mission upload rejected with ACK type {ack_type}")

        self.last_uploaded_mission = {
            'uploaded_waypoints': len(mission_items),
            'controller_items': mission_loader.count(),
            'origin': origin,
            'first_waypoint': mission_items[0],
            'last_waypoint': mission_items[-1],
            'uploaded_at': datetime.now().isoformat(),
        }
        print(f"✓ Uploaded {len(mission_items)} mission waypoints")
        return self.last_uploaded_mission


# Global MAVLink instance
mavlink_conn = None

# Global Crop Health Detector instance
crop_detector = None

CONNECTION_PROFILES = [
    {
        "id": "offline_replay",
        "label": "Offline Planning",
        "connection_mode": "offline",
        "connection_string": None,
        "baud": None,
        "description": "Plan missions and review reports without a live flight controller."
    },
    {
        "id": "hardware_usb",
        "label": "Pixhawk USB",
        "connection_mode": "hardware",
        "connection_string": "/dev/ttyACM0",
        "baud": 57600,
        "description": "Direct USB serial link to the flight controller."
    },
    {
        "id": "telemetry_radio",
        "label": "Telemetry Radio",
        "connection_mode": "hardware",
        "connection_string": "/dev/ttyUSB0",
        "baud": 57600,
        "description": "External telemetry radio or USB serial bridge."
    },
    {
        "id": "px4_sitl",
        "label": "PX4 SITL / X-Plane (companion)",
        "connection_mode": "sitl",
        "connection_string": "udpin:127.0.0.1:14540",
        "baud": 57600,
        "description": "PX4 companion port 14540. QGroundControl listens independently on UDP 14550."
    },
    {
        "id": "sitl_local",
        "label": "Local ArduCopter SITL",
        "connection_mode": "sitl",
        "connection_string": "tcp:127.0.0.1:5760",
        "baud": 57600,
        "description": "Software-in-the-loop simulator running on this machine."
    },
    {
        "id": "mavlink_router_udp",
        "label": "MAVLink Router UDP",
        "connection_mode": "sitl",
        "connection_string": "udp:127.0.0.1:14550",
        "baud": 57600,
        "description": "Local mavlink-router or QGroundControl-compatible UDP endpoint."
    },
    {
        "id": "companion_mavsdk",
        "label": "Companion MAVSDK",
        "connection_mode": "hardware",
        "connection_string": "udp:127.0.0.1:14540",
        "baud": 57600,
        "description": "Companion-computer sidecar endpoint used by MAVSDK/PixEagle-style stacks."
    }
]


def _infer_connection_mode(connection_string: Optional[str]) -> str:
    if not connection_string:
        return "offline"
    if connection_string.startswith(("udp:", "udpin:", "udpout:", "tcp:", "tcpin:")):
        return "sitl"
    if connection_string.startswith("/dev/"):
        return "hardware"
    return "custom"


def _offset_meters_to_latlon(origin_lat: float, origin_lon: float, north_m: float, east_m: float):
    delta_lat = (north_m / EARTH_RADIUS_M) * (180.0 / math.pi)
    cos_lat = max(math.cos(math.radians(origin_lat)), 1e-6)
    delta_lon = (east_m / (EARTH_RADIUS_M * cos_lat)) * (180.0 / math.pi)
    return origin_lat + delta_lat, origin_lon + delta_lon


def _body_to_ned(forward_m: float, right_m: float, heading_deg: float):
    heading_rad = math.radians(heading_deg)
    north = forward_m * math.cos(heading_rad) - right_m * math.sin(heading_rad)
    east = forward_m * math.sin(heading_rad) + right_m * math.cos(heading_rad)
    return north, east

# =====================================================================
# PYDANTIC MODELS
# =====================================================================

class MissionConfig(BaseModel):
    farmName: str
    hectares: float
    treeAge: Optional[float] = 5
    treeType: str
    terrainType: str = 'flat'

class FlightCommand(BaseModel):
    command: str  # 'arm', 'disarm', 'takeoff', 'land', 'rtl'
    altitude: Optional[float] = None

class WaypointCommand(BaseModel):
    latitude: float
    longitude: float
    altitude: float

class SmartNavigateCommand(BaseModel):
    frame: str = "body"  # body, offset/ned, or global
    forward: Optional[float] = 0
    right: Optional[float] = 0
    north: Optional[float] = 0
    east: Optional[float] = 0
    latitude: Optional[float] = None
    longitude: Optional[float] = None
    altitude: Optional[float] = None
    altitude_delta: Optional[float] = 0
    maintain_altitude: bool = True
    max_distance_m: float = 120
    execute: bool = False

# =====================================================================
# API ENDPOINTS
# =====================================================================

@app.on_event("startup")
async def startup_event():
    """
    Initialize on server startup
    """
    global crop_detector
    print("="*60)
    print("AgriVision Pro Backend API Starting...")
    print("="*60)

    # Initialize crop health detector
    if CROP_HEALTH_AVAILABLE:
        try:
            crop_detector = CropHealthDetector()
            print("✓ Crop Health Detector initialized")
        except Exception as e:
            print(f"⚠️ Warning: Crop Health Detector initialization failed: {e}")
            print("   Image analysis features may be limited")
    else:
        print("⚠️ Warning: Ultralytics not available. Crop health features disabled.")
        print("   Install ultralytics to enable crop health detection")

@app.on_event("shutdown")
async def shutdown_event():
    """
    Cleanup on server shutdown
    """
    global mavlink_conn
    if mavlink_conn and mavlink_conn.connected:
        mavlink_conn.disconnect()
    print("✓ API shutdown complete")

@app.get("/")
async def root():
    """
    API root endpoint
    """
    return {
        "name": "AgriVision Pro API",
        "version": "1.0.0",
        "status": "running",
        "endpoints": {
            "telemetry": "/api/telemetry",
            "websocket": "/ws/telemetry",
            "connection": "/api/connection/*",
            "flight": "/api/flight/*",
            "camera": "/api/camera/*"
        }
    }

# ===== CONNECTION ENDPOINTS =====

@app.get("/api/connection/profiles")
async def get_connection_profiles():
    """
    Return the supported connection profiles so the UI can stay honest about
    whether the operator selected hardware, SITL, or an offline workflow.
    """
    return {
        "success": True,
        "profiles": CONNECTION_PROFILES
    }

@app.post("/api/connection/connect")
async def connect_mavlink(connection_string: str = '/dev/ttyACM0', baud: int = 57600):
    """
    Connect to Pixhawk via MAVLink
    
    Query params:
        connection_string: Serial port or UDP (default: /dev/ttyACM0)
        baud: Baud rate (default: 57600)
    
    Examples:
        - Hardware: /dev/ttyACM0 or /dev/ttyUSB0
        - Raspberry Pi UART: /dev/ttyAMA0
        - SITL: udp:127.0.0.1:14550
    """
    global mavlink_conn
    
    try:
        if mavlink_conn and mavlink_conn.connected:
            return {"status": "error", "message": "Already connected"}
        
        mavlink_conn = MAVLinkConnection(connection_string, baud)
        success = mavlink_conn.connect()
        
        if success:
            return {
                "status": "success",
                "message": "Connected to flight controller",
                "connection": connection_string,
                "system_id": mavlink_conn.master.target_system,
                "connection_mode": _infer_connection_mode(connection_string),
                "baud": baud,
                "autopilot": mavlink_conn.autopilot_name,
                "vehicle_type": mavlink_conn.vehicle_type,
                "supported_modes": mavlink_conn.supported_modes,
            }
        else:
            return {"status": "error", "message": "Connection failed"}
            
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))

@app.post("/api/connection/disconnect")
async def disconnect_mavlink():
    """
    Disconnect from flight controller
    """
    global mavlink_conn
    
    try:
        if not mavlink_conn or not mavlink_conn.connected:
            return {"status": "error", "message": "Not connected"}
        
        mavlink_conn.disconnect()
        mavlink_conn = None
        
        return {"status": "success", "message": "Disconnected"}
        
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))

@app.get("/api/connection/status")
async def connection_status():
    """
    Get connection status
    """
    global mavlink_conn
    
    if mavlink_conn and mavlink_conn.connected:
        return {
            "connected": True,
            "connection_mode": _infer_connection_mode(mavlink_conn.connection_string),
            "connection_string": mavlink_conn.connection_string,
            "baud": mavlink_conn.baud,
            "system_id": mavlink_conn.master.target_system,
            "autopilot": mavlink_conn.autopilot_name,
            "vehicle_type": mavlink_conn.vehicle_type,
            "supported_modes": mavlink_conn.supported_modes,
            "connected_at": mavlink_conn.connected_at.isoformat() if mavlink_conn.connected_at else None,
            "last_heartbeat_at": mavlink_conn.last_heartbeat_at.isoformat() if mavlink_conn.last_heartbeat_at else None,
            "last_telemetry_at": mavlink_conn.last_message_at.isoformat() if mavlink_conn.last_message_at else None,
            **mavlink_conn.telemetry_health(),
            "direct_flight_enabled": _direct_flight_enabled(),
            "home_position": mavlink_conn.home_position,
            "last_uploaded_mission": mavlink_conn.last_uploaded_mission,
        }
    else:
        return {
            "connected": False,
            "connection_mode": "offline",
            "telemetry_fresh": False,
            "direct_flight_enabled": _direct_flight_enabled(),
        }

# ===== TELEMETRY ENDPOINTS =====

def _public_telemetry(connection):
    """Expose the same freshness rules on HTTP and the live stream."""
    if not connection or not connection.connected:
        return {"error": "Not connected to flight controller", "connected": False}
    snapshot = connection.get_telemetry()
    health = connection.telemetry_health()
    now = time.monotonic()
    position, battery = connection.position_received_at, connection.battery_received_at
    def fresh(stamp):
        return health['telemetry_fresh'] and stamp is not None and 0 <= now - stamp <= TELEMETRY_MAX_AGE_SEC

    snapshot.update(connected=True, telemetry_fresh=health['telemetry_fresh'],
                    position_fresh=fresh(position), battery_fresh=fresh(battery))
    # Preserve the last position for diagnostics, with an explicit validity flag.
    if not snapshot['battery_fresh']:
        snapshot['battery_percentage'] = None
    stamps = [position, battery, connection._last_heartbeat_receipt]
    snapshot['battery_position_age_seconds'] = (
        now - min(stamps) if all(t is not None and t <= now for t in stamps) else None
    )
    return snapshot


@app.get("/api/telemetry")
async def get_telemetry():
    return _public_telemetry(mavlink_conn)


@app.websocket("/ws/telemetry")
async def telemetry_websocket(websocket: WebSocket):
    """
    WebSocket for real-time telemetry streaming
    """
    global mavlink_conn
    
    await websocket.accept()
    print("✓ WebSocket client connected")
    
    try:
        while True:
            await websocket.send_json(_public_telemetry(mavlink_conn))
            await asyncio.sleep(0.25)  # 4 Hz update rate
            
    except WebSocketDisconnect:
        print("✓ WebSocket client disconnected")
    except Exception as e:
        print(f"WebSocket error: {e}")

# ===== FLIGHT CONTROL ENDPOINTS =====

@app.post("/api/flight/arm")
async def arm_drone():
    """
    Arm the drone
    """
    global mavlink_conn
    
    if not mavlink_conn or not mavlink_conn.connected:
        raise HTTPException(status_code=400, detail="Not connected")
    
    try:
        mavlink_conn.arm()
        return {"status": "success", "message": "Drone armed"}
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))

@app.post("/api/flight/disarm")
async def disarm_drone():
    """
    Disarm the drone
    """
    global mavlink_conn
    
    if not mavlink_conn or not mavlink_conn.connected:
        raise HTTPException(status_code=400, detail="Not connected")
    
    try:
        mavlink_conn.disarm()
        return {"status": "success", "message": "Drone disarmed"}
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))

@app.post("/api/flight/takeoff")
async def takeoff(altitude: float = 10.0):
    """
    Takeoff to specified altitude
    """
    global mavlink_conn
    
    if not mavlink_conn or not mavlink_conn.connected:
        raise HTTPException(status_code=400, detail="Not connected")
    
    try:
        reached_snapshot = mavlink_conn.takeoff(altitude)
        return {
            "status": "success",
            "message": f"Takeoff to {altitude}m confirmed",
            "telemetry": {
                "mode": reached_snapshot.get("mode"),
                "armed": reached_snapshot.get("armed"),
                "gps_status": reached_snapshot.get("gps_status"),
                "altitude_relative": reached_snapshot.get("altitude_relative"),
                "ground_speed": reached_snapshot.get("ground_speed"),
            },
        }
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))

@app.post("/api/flight/land")
async def land():
    """
    Initiate landing
    """
    global mavlink_conn
    
    if not mavlink_conn or not mavlink_conn.connected:
        raise HTTPException(status_code=400, detail="Not connected")
    
    try:
        landed_snapshot = mavlink_conn.land()
        return {
            "status": "success",
            "message": "Landing confirmed",
            "telemetry": {
                "mode": landed_snapshot.get("mode"),
                "armed": landed_snapshot.get("armed"),
                "gps_status": landed_snapshot.get("gps_status"),
                "altitude_relative": landed_snapshot.get("altitude_relative"),
                "ground_speed": landed_snapshot.get("ground_speed"),
            },
        }
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))

@app.post("/api/flight/rtl")
async def return_to_launch():
    """
    Return to launch position
    """
    global mavlink_conn
    
    if not mavlink_conn or not mavlink_conn.connected:
        raise HTTPException(status_code=400, detail="Not connected")
    
    try:
        mavlink_conn.return_to_launch()
        return {"status": "success", "message": "RTL activated"}
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))

@app.post("/api/flight/goto")
async def goto_position(waypoint: WaypointCommand):
    """
    Navigate to GPS position
    """
    global mavlink_conn
    
    if not mavlink_conn or not mavlink_conn.connected:
        raise HTTPException(status_code=400, detail="Not connected")
    
    try:
        mavlink_conn.goto_position(
            waypoint.latitude,
            waypoint.longitude,
            waypoint.altitude
        )
        return {
            "status": "success",
            "message": f"Navigating to ({waypoint.latitude}, {waypoint.longitude}) at {waypoint.altitude}m"
        }
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@app.post("/api/flight/smart-navigate")
async def smart_navigate(command: SmartNavigateCommand):
    """
    Convert body-frame, NED offset, or global navigation inputs into a safe GPS
    target. Inspired by DroneSphere's unified navigation tool, but kept
    deterministic for flight-safety review.
    """
    global mavlink_conn

    if not mavlink_conn or not mavlink_conn.connected:
        raise HTTPException(status_code=400, detail="Not connected")

    telemetry = mavlink_conn.get_telemetry()
    current_lat = float(telemetry.get("latitude") or 0.0)
    current_lon = float(telemetry.get("longitude") or 0.0)
    current_alt = float(telemetry.get("altitude_relative") or telemetry.get("altitude") or 0.0)
    heading = float(telemetry.get("heading") or telemetry.get("yaw") or 0.0)

    if abs(current_lat) <= 1e-7 and abs(current_lon) <= 1e-7:
        raise HTTPException(status_code=400, detail="Live GPS position is required for smart navigation")

    frame = (command.frame or "body").lower()
    max_distance = max(1.0, min(float(command.max_distance_m or 120), 500.0))
    north_m = 0.0
    east_m = 0.0

    if frame in ("body", "relative_body"):
        north_m, east_m = _body_to_ned(
            float(command.forward or 0.0),
            float(command.right or 0.0),
            heading,
        )
        target_lat, target_lon = _offset_meters_to_latlon(current_lat, current_lon, north_m, east_m)
    elif frame in ("offset", "ned", "local"):
        north_m = float(command.north or 0.0)
        east_m = float(command.east or 0.0)
        target_lat, target_lon = _offset_meters_to_latlon(current_lat, current_lon, north_m, east_m)
    elif frame in ("global", "gps"):
        if command.latitude is None or command.longitude is None:
            raise HTTPException(status_code=400, detail="Global navigation requires latitude and longitude")
        target_lat = float(command.latitude)
        target_lon = float(command.longitude)
        north_m = (math.radians(target_lat - current_lat) * EARTH_RADIUS_M)
        east_m = (
            math.radians(target_lon - current_lon)
            * EARTH_RADIUS_M
            * math.cos(math.radians(current_lat))
        )
    else:
        raise HTTPException(status_code=400, detail="frame must be one of: body, offset, ned, global")

    if not (-90 <= target_lat <= 90 and -180 <= target_lon <= 180):
        raise HTTPException(status_code=400, detail="Target latitude/longitude is invalid")

    distance_m = math.hypot(north_m, east_m)
    if distance_m > max_distance:
        raise HTTPException(
            status_code=400,
            detail=f"Requested move is {distance_m:.1f}m, above the {max_distance:.1f}m safety limit"
        )

    if command.altitude is not None:
        target_alt = float(command.altitude)
    elif command.maintain_altitude:
        target_alt = current_alt
    else:
        target_alt = current_alt + float(command.altitude_delta or 0.0)

    if not (0 <= target_alt <= 120):
        raise HTTPException(status_code=400, detail="Target altitude must be between 0m and 120m")

    result = {
        "status": "preview",
        "frame": frame,
        "execute": command.execute,
        "current": {
            "latitude": current_lat,
            "longitude": current_lon,
            "altitude": current_alt,
            "heading": heading,
        },
        "offset": {
            "north_m": round(north_m, 3),
            "east_m": round(east_m, 3),
            "distance_m": round(distance_m, 3),
        },
        "target": {
            "latitude": target_lat,
            "longitude": target_lon,
            "altitude": target_alt,
        },
        "safety": {
            "max_distance_m": max_distance,
            "altitude_limit_m": 120,
            "telemetry_fresh": mavlink_conn.telemetry_health()["telemetry_fresh"],
        },
    }

    if command.execute:
        if not result["safety"]["telemetry_fresh"]:
            raise HTTPException(status_code=400, detail="Telemetry is stale; refresh the controller link before executing")
        mavlink_conn.goto_position(target_lat, target_lon, target_alt)
        result["status"] = "executed"
        result["message"] = f"Smart navigation target sent: {target_lat:.7f}, {target_lon:.7f} at {target_alt:.1f}m"

    return result

@app.post("/api/flight/mode")
async def set_mode(mode: str):
    """
    Set flight mode
    
    Valid modes: MANUAL, STABILIZE, ACRO, ALTCTL, POSCTL, GUIDED, AUTO, RTL
    """
    global mavlink_conn
    
    if not mavlink_conn or not mavlink_conn.connected:
        raise HTTPException(status_code=400, detail="Not connected")
    
    try:
        mavlink_conn.set_mode(mode.upper())
        return {"status": "success", "message": f"Mode set to {mode}"}
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@app.post("/api/mission/upload-active")
async def upload_active_mission():
    """Upload the currently planned farm mission to the connected autopilot."""
    global mavlink_conn, farm_mission

    if not mavlink_conn or not mavlink_conn.connected:
        raise HTTPException(status_code=400, detail="Not connected")
    if not MISSION_CONTROLLER_AVAILABLE:
        raise HTTPException(status_code=503, detail="Mission controller not available")

    farm_mission = _get_active_mission_or_400()

    waypoints = farm_mission.mission_data.get("waypoints", [])
    if not waypoints:
        raise HTTPException(status_code=400, detail="The active mission has no waypoints to upload")

    try:
        upload_summary = mavlink_conn.upload_local_mission(waypoints)
        return {
            "status": "success",
            "uploaded_waypoints": upload_summary["uploaded_waypoints"],
            "origin": upload_summary["origin"],
            "first_waypoint": upload_summary["first_waypoint"],
            "last_waypoint": upload_summary["last_waypoint"],
            "uploaded_at": upload_summary["uploaded_at"],
            "recommended_mode": "AUTO",
        }
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))

# ===== MISSION PLANNING ENDPOINTS =====

@app.post("/api/mission/calculate")
async def calculate_mission_plan(config: MissionConfig):
    """
    Calculate optimal flight plan based on farm parameters
    """
    hectares = config.hectares
    tree_age = config.treeAge or 5
    terrain = config.terrainType
    
    # Calculate optimal altitude
    altitude = 20
    if tree_age < 3:
        altitude = 15
    elif tree_age < 7:
        altitude = 25
    else:
        altitude = 35
    
    # Estimate flight duration
    duration = int(hectares * 4)  # 4 min per hectare
    
    # Select algorithm
    algorithm = 'Lawnmower'
    if hectares > 10:
        algorithm = 'Adaptive Grid'
    if terrain == 'hilly':
        algorithm = 'Terrain Following'
    
    return {
        "status": "success",
        "plan": {
            "altitude": altitude,
            "duration": duration,
            "algorithm": algorithm,
            "battery_needed": int(duration / 20) * 100,
            "coverage": hectares * 10000,
            "passes": max(1, int(hectares / 2))
        }
    }

# ===== CROP HEALTH ANALYSIS ENDPOINTS =====

@app.post("/api/health/analyze")
async def analyze_crop_health(
    file: UploadFile = File(...),
    crop_type: str = "apple"
):
    """
    Analyze crop health from uploaded image

    Args:
        file: Image file from drone camera
        crop_type: Type of crop ('apple' or 'soybean')

    Returns:
        Complete health analysis with report and visualization data
    """
    global crop_detector

    if not crop_detector:
        raise HTTPException(status_code=503, detail="Crop detector not initialized")

    if crop_type not in ['apple', 'soybean']:
        raise HTTPException(status_code=400, detail="Crop type must be 'apple' or 'soybean'")

    try:
        # Read image file
        contents = await file.read()
        nparr = np.frombuffer(contents, np.uint8)
        image = cv2.imdecode(nparr, cv2.IMREAD_COLOR)

        if image is None:
            raise HTTPException(status_code=400, detail="Invalid image file")

        # Perform analysis
        results = crop_detector.analyze_farm_health(image, crop_type)

        # Convert visualizations to base64 for transmission
        def image_to_base64(img):
            _, buffer = cv2.imencode('.jpg', img)
            return base64.b64encode(buffer).decode('utf-8')

        response = {
            "status": "success",
            "report": results['report'],
            "visualizations": {
                "health_map": image_to_base64(results['visualizations']['health_map']),
                "contour_map": image_to_base64(results['visualizations']['contour_map']),
            }
        }

        return response

    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Analysis failed: {str(e)}")


@app.post("/api/health/detect")
async def detect_diseases(
    file: UploadFile = File(...),
    crop_type: str = "apple",
    confidence: float = 0.65
):
    """
    Detect diseases in crop image with HIGH ACCURACY (faster, detection only)

    Args:
        file: Image file
        crop_type: 'apple' or 'soybean'
        confidence: Detection confidence threshold (0.0-1.0, default: 0.65 for high precision)

    Returns:
        Disease detection results with high-accuracy YOLO detection
    """
    global crop_detector

    if not crop_detector:
        raise HTTPException(status_code=503, detail="Crop detector not initialized")

    if crop_type not in ['apple', 'soybean']:
        raise HTTPException(status_code=400, detail="Crop type must be 'apple' or 'soybean'")

    try:
        contents = await file.read()
        nparr = np.frombuffer(contents, np.uint8)
        image = cv2.imdecode(nparr, cv2.IMREAD_COLOR)

        if image is None:
            raise HTTPException(status_code=400, detail="Invalid image file")

        # Detect diseases
        results = crop_detector.detect_diseases(image, crop_type, confidence)

        return {
            "status": "success",
            "results": results
        }

    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Detection failed: {str(e)}")


@app.get("/api/health/models")
async def get_model_info():
    """
    Get information about loaded models
    """
    global crop_detector

    if not crop_detector:
        return {
            "status": "error",
            "message": "Crop detector not initialized"
        }

    return {
        "status": "success",
        "models": {
            "apple": {
                "loaded": crop_detector.models['apple'] is not None,
                "classes": crop_detector.disease_classes['apple'],
                "engine": crop_detector.model_metadata['apple']['engine'],
                "domain_specific": crop_detector.model_metadata['apple']['domain_specific'],
                "model_path": crop_detector.model_metadata['apple']['model_path']
            },
            "soybean": {
                "loaded": crop_detector.models['soybean'] is not None,
                "classes": crop_detector.disease_classes['soybean'],
                "engine": crop_detector.model_metadata['soybean']['engine'],
                "domain_specific": crop_detector.model_metadata['soybean']['domain_specific'],
                "model_path": crop_detector.model_metadata['soybean']['model_path']
            }
        }
    }


@app.post("/api/health/batch-analyze")
async def batch_analyze(
    files: List[UploadFile] = File(...),
    crop_type: str = "apple"
):
    """
    Analyze multiple images in batch

    Args:
        files: List of image files
        crop_type: 'apple' or 'soybean'

    Returns:
        Aggregated farm health report
    """
    global crop_detector

    if not crop_detector:
        raise HTTPException(status_code=503, detail="Crop detector not initialized")

    if crop_type not in ['apple', 'soybean']:
        raise HTTPException(status_code=400, detail="Crop type must be 'apple' or 'soybean'")

    try:
        all_results = []
        total_health = 0
        all_diseases = {}
        total_damaged_area = 0

        for file in files:
            contents = await file.read()
            nparr = np.frombuffer(contents, np.uint8)
            image = cv2.imdecode(nparr, cv2.IMREAD_COLOR)

            if image is None:
                continue

            # Analyze each image
            results = crop_detector.analyze_farm_health(image, crop_type)
            all_results.append({
                "filename": file.filename,
                "health": results['report']['overall_health'],
                "status": results['report']['status']
            })

            total_health += results['report']['overall_health']

            # Aggregate disease counts
            for disease, count in results['report']['disease_summary'].items():
                all_diseases[disease] = all_diseases.get(disease, 0) + count

            total_damaged_area += results['report']['damaged_area_stats']['damage_percentage']

        num_images = len(all_results)

        if num_images == 0:
            raise HTTPException(status_code=400, detail="No valid images provided")

        avg_health = total_health / num_images
        avg_damage = total_damaged_area / num_images

        # Determine overall farm status
        if avg_health >= 90:
            farm_status = "Excellent"
        elif avg_health >= 75:
            farm_status = "Good"
        elif avg_health >= 50:
            farm_status = "Fair"
        elif avg_health >= 25:
            farm_status = "Poor"
        else:
            farm_status = "Critical"

        return {
            "status": "success",
            "summary": {
                "images_analyzed": num_images,
                "average_health": round(avg_health, 2),
                "average_damage": round(avg_damage, 2),
                "farm_status": farm_status,
                "total_diseases_detected": all_diseases,
                "images": all_results
            }
        }

    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Batch analysis failed: {str(e)}")


# =====================================================================
# MODEL MANAGEMENT ENDPOINTS
# =====================================================================

@app.get("/api/models/list")
async def list_available_models():
    """
    Get list of available AI models for crop detection

    Returns:
        List of models with metadata (name, size, description)
    """
    from pathlib import Path

    models_dir = Path(__file__).resolve().parent / 'models'
    available_models = []

    if models_dir.exists():
        for model_file in models_dir.glob('*.pt'):
            if model_file.is_symlink() or not model_file.is_file():
                continue
            size_mb = model_file.stat().st_size / (1024 * 1024)

            # Determine model type and description
            if 'yolov8n' in model_file.name:
                desc = "Fast and lightweight - Good for real-time processing"
                model_type = "YOLOv8n"
            elif 'yolov8s' in model_file.name:
                desc = "Balanced speed and accuracy"
                model_type = "YOLOv8s"
            elif 'yolov8m' in model_file.name:
                desc = "High accuracy - Medium speed"
                model_type = "YOLOv8m"
            elif 'yolov8x' in model_file.name:
                desc = "Highest accuracy - Slower processing"
                model_type = "YOLOv8x"
            elif 'apple' in model_file.name:
                desc = "Apple disease detection model"
                model_type = "Custom Apple"
            elif 'soybean' in model_file.name:
                desc = "Soybean disease detection model"
                model_type = "Custom Soybean"
            else:
                desc = "Custom trained model"
                model_type = "Custom"

            available_models.append({
                'id': model_file.name,
                'name': model_file.stem,
                'type': model_type,
                'size_mb': round(size_mb, 1),
                'description': desc,
                'path': str(model_file)
            })

    # Sort by size (smaller first for faster models)
    available_models.sort(key=lambda x: x['size_mb'])

    return {
        'status': 'success',
        'models': available_models,
        'total': len(available_models)
    }


@app.post("/api/models/select")
async def select_model(model_id: str, crop_type: str = "apple"):
    """
    Switch to a different AI model for detection

    Args:
        model_id: Model filename (e.g., 'yolov8m_pretrained.pt')
        crop_type: Crop type ('apple' or 'soybean')

    Returns:
        Success status and model info
    """
    global crop_detector
    from pathlib import Path

    if not crop_detector:
        raise HTTPException(status_code=503, detail="Crop detector not initialized")

    models_dir = Path(__file__).resolve().parent / 'models'
    if crop_type not in ('apple', 'soybean'):
        raise HTTPException(422, 'Choose apple or soybean')
    if Path(model_id).name != model_id or Path(model_id).suffix != '.pt':
        raise HTTPException(422, 'Choose a checkpoint from the installed model list')
    model_path = models_dir / model_id
    if model_path.is_symlink() or not model_path.is_file():
        raise HTTPException(status_code=404, detail=f"Model not found: {model_id}")

    try:
        # Load new model
        crop_detector.load_model(crop_type, str(model_path))

        size_mb = model_path.stat().st_size / (1024 * 1024)

        return {
            'status': 'success',
            'message': f'Switched to model: {model_id}',
            'model': {
                'id': model_id,
                'name': model_path.stem,
                'size_mb': round(size_mb, 1),
                'crop_type': crop_type
            }
        }
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Failed to load model: {str(e)}")


# =====================================================================
# CUSTOM DISEASE DETECTION ENDPOINT
# =====================================================================

try:
    from custom_disease_detector import CustomDiseaseDetector
    CUSTOM_DETECTOR_AVAILABLE = True
    custom_detector = CustomDiseaseDetector()
    print("✓ Custom disease detector initialized")
except ImportError as e:
    print(f"Warning: Custom disease detector not available: {e}")
    CUSTOM_DETECTOR_AVAILABLE = False
    custom_detector = None


@app.post("/api/health/analyze-custom")
async def analyze_crop_custom(
    file: UploadFile = File(...),
    crop_type: str = "apple"
):
    """
    Analyze crop health using CUSTOM computer vision (no deep learning)

    This method uses classical image processing techniques:
    - Color analysis in HSV space
    - Texture feature extraction
    - Morphological operations
    - No training required, works immediately
    - Lightweight and fast

    Args:
        file: Image file
        crop_type: Type of crop ('apple' or 'soybean')

    Returns:
        Detection results with visualizations
    """
    if not CUSTOM_DETECTOR_AVAILABLE:
        raise HTTPException(status_code=503, detail="Custom detector not available")

    try:
        # Read image
        contents = await file.read()
        nparr = np.frombuffer(contents, np.uint8)
        image = cv2.imdecode(nparr, cv2.IMREAD_COLOR)

        if image is None:
            raise HTTPException(status_code=400, detail="Invalid image file")

        # Generate report
        report = custom_detector.generate_health_report(image, crop_type)

        # Encode visualization
        _, buffer = cv2.imencode('.jpg', report['detection_results']['visualization'])
        vis_base64 = base64.b64encode(buffer).decode('utf-8')

        return {
            'status': 'success',
            'method': 'Custom Computer Vision',
            'crop_type': crop_type,
            'health_percentage': report['detection_results']['health_percentage'],
            'status_label': report['detection_results']['status'],
            'total_detections': report['detection_results']['total_detections'],
            'healthy_count': report['detection_results']['healthy_count'],
            'diseased_count': report['detection_results']['diseased_count'],
            'disease_counts': report['detection_results']['disease_counts'],
            'detections': report['detection_results']['detections'],
            'recommendations': report['recommendations'],
            'visualization': vis_base64
        }

    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Analysis failed: {str(e)}")


# =====================================================================
# SIMPLE APPLE COUNTER
# =====================================================================

try:
    from simple_apple_detector import SimpleAppleDetector
    SIMPLE_DETECTOR_AVAILABLE = True
    simple_apple_detector = SimpleAppleDetector()
    print("✓ Simple apple detector initialized (apple counting)")
except ImportError as e:
    print(f"Warning: Simple apple detector not available: {e}")
    SIMPLE_DETECTOR_AVAILABLE = False
    simple_apple_detector = None


# =====================================================================
# SCIENTIFIC APPLE DETECTOR (Research-based)
# =====================================================================

try:
    from scientific_apple_detector import ScientificAppleDetector
    SCIENTIFIC_DETECTOR_AVAILABLE = True
    scientific_detector = ScientificAppleDetector()
    print("✓ Scientific apple detector initialized (research-based)")
except ImportError as e:
    print(f"Warning: Scientific detector not available: {e}")
    SCIENTIFIC_DETECTOR_AVAILABLE = False
    scientific_detector = None


@app.post("/api/health/analyze-scientific")
async def analyze_crop_scientific(
    file: UploadFile = File(...),
    crop_type: str = "apple"
):
    """
    Analyze crop health using SCIENTIFIC computer vision

    Based on peer-reviewed research papers on plant pathology.
    Uses validated color signatures and morphological patterns.

    Detects:
    - Apple Scab (Venturia inaequalis)
    - Cedar Apple Rust (Gymnosporangium)
    - Fire Blight (Erwinia amylovora)
    - Powdery Mildew (Podosphaera leucotricha)
    - Black Rot (Botryosphaeria obtusa)
    - Alternaria Blotch
    - Pests: Aphids, Spider Mites, Leaf Miners
    - Leaf Conditions: Chlorosis, Necrosis, Anthocyanosis

    Args:
        file: Image file
        crop_type: Type of crop (currently supports 'apple')

    Returns:
        Comprehensive analysis with diseases, pests, conditions, and recommendations
    """
    if not SCIENTIFIC_DETECTOR_AVAILABLE:
        raise HTTPException(status_code=503, detail="Scientific detector not available")

    try:
        # Read image
        contents = await file.read()
        nparr = np.frombuffer(contents, np.uint8)
        image = cv2.imdecode(nparr, cv2.IMREAD_COLOR)

        if image is None:
            raise HTTPException(status_code=400, detail="Invalid image file")

        # Analyze
        results = scientific_detector.analyze_image(image)
        summary = results['summary']
        recommendations = results['recommendations']
        if results['health_metrics'].get('error'):
            summary = {
                **summary,
                'status': 'No plant material detected',
                'message': 'No reliable plant material was detected; reacquire a crop-focused image before interpreting health.'
            }
            recommendations = [summary['message']]

        # Encode visualization
        _, buffer = cv2.imencode('.jpg', results['visualization'])
        vis_base64 = base64.b64encode(buffer).decode('utf-8')

        return {
            'status': 'success',
            'method': 'Scientific Analysis (Research-based)',
            'crop_type': crop_type,
            'health_metrics': results['health_metrics'],
            'diseases': results['diseases'],
            'pests': results['pests'],
            'leaf_conditions': results['leaf_conditions'],
            'recommendations': recommendations,
            'summary': summary,
            'visualization': vis_base64
        }

    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Scientific analysis failed: {str(e)}")


@app.get("/api/detection-methods")
async def get_detection_methods():
    """
    Get available detection methods

    Returns:
        List of detection methods with descriptions
    """
    methods = []

    # YOLO method (check if crop_detector is available)
    if crop_detector is not None:
        methods.append({
            'id': 'yolo',
            'name': 'YOLO Deep Learning',
            'description': 'State-of-the-art deep learning detection',
            'pros': ['Very high accuracy', 'Handles complex scenes', 'Robust to variations'],
            'cons': ['Requires trained model', 'Slower processing', 'GPU recommended'],
            'endpoint': '/api/health/analyze'
        })

    # Scientific method (NEW)
    if SCIENTIFIC_DETECTOR_AVAILABLE:
        methods.append({
            'id': 'scientific',
            'name': 'Scientific Analysis',
            'description': 'Research-based detection using validated signatures',
            'pros': ['Based on research papers', 'Detailed disease info', 'Treatment recommendations', 'No training needed'],
            'cons': ['Apple-specific', 'Requires good lighting'],
            'endpoint': '/api/health/analyze-scientific',
            'supported_diseases': [
                'Apple Scab', 'Cedar Apple Rust', 'Fire Blight',
                'Powdery Mildew', 'Black Rot', 'Alternaria Blotch'
            ],
            'supported_pests': ['Aphids', 'Spider Mites', 'Leaf Miners']
        })

    # Custom method
    if CUSTOM_DETECTOR_AVAILABLE:
        methods.append({
            'id': 'custom',
            'name': 'Custom Computer Vision',
            'description': 'Classical image processing techniques',
            'pros': ['No training required', 'Fast processing', 'Works on CPU', 'Interpretable'],
            'cons': ['Lower accuracy', 'Sensitive to lighting', 'Fixed disease signatures'],
            'endpoint': '/api/health/analyze-custom'
        })

    return {
        'status': 'success',
        'methods': methods,
        'total': len(methods)
    }


# =====================================================================
# APPLE COUNTING ENDPOINT (YOLO + Comprehensive Analysis)
# =====================================================================

@lru_cache(maxsize=1)
def load_legacy_apple_counter():
    """Load the optional COCO apple counter only when its endpoint is used."""
    from ultralytics import YOLO
    return YOLO('yolov8x.pt')


# Initialize comprehensive apple health analyzer
try:
    from apple_health_analyzer import AppleHealthAnalyzer, apple_analyzer
    APPLE_ANALYZER_AVAILABLE = True
    print("✓ Apple health analyzer initialized (disease database)")
except Exception as e:
    print(f"Warning: Apple health analyzer not available: {e}")
    APPLE_ANALYZER_AVAILABLE = False
    apple_analyzer = None


@app.post("/api/apple/count")
async def count_apples(file: UploadFile = File(...)):
    """
    Count apples and perform comprehensive health analysis

    Returns:
        - total_apples: Total number of apples detected
        - healthy_apples: Number of healthy apples
        - unhealthy_apples: Number of unhealthy apples
        - health_percentage: Overall health percentage
        - apples: Detailed analysis of each apple including:
            - Color (red/green/yellow)
            - Diseases detected
            - Health score
            - Ripeness
            - Recommendations
        - visualization: Base64 encoded image with annotations
    """
    if not APPLE_ANALYZER_AVAILABLE or apple_analyzer is None:
        raise HTTPException(status_code=503, detail="Apple surface analysis is unavailable")

    try:
        # Read image
        contents = await file.read()
        nparr = np.frombuffer(contents, np.uint8)
        image = cv2.imdecode(nparr, cv2.IMREAD_COLOR)

        if image is None:
            raise HTTPException(status_code=400, detail="Invalid image file")

        APPLE_CLASS = 47

        try:
            apple_counter_model = load_legacy_apple_counter()
        except Exception as error:
            raise HTTPException(status_code=503, detail="Legacy apple counter weights are unavailable") from error

        # Run YOLO detection with optimized parameters for counting
        results = apple_counter_model(
            image,
            conf=0.15,           # Very low confidence to catch all apples
            iou=0.3,             # Low IoU to prevent merging nearby apples
            classes=[APPLE_CLASS],
            imgsz=1280,          # Large image for better small object detection
            max_det=500,         # Allow many detections
            verbose=False
        )

        # Process detections
        detections = []
        for result in results:
            boxes = result.boxes
            for box in boxes:
                cls_id = int(box.cls[0])
                confidence = float(box.conf[0])
                bbox = box.xyxy[0].cpu().numpy()

                if cls_id != APPLE_CLASS or bbox[2] <= bbox[0] or bbox[3] <= bbox[1]:
                    continue
                detections.append({
                    'class_id': cls_id,
                    'confidence': confidence,
                    'bbox': bbox.tolist(),
                    'is_apple': cls_id == APPLE_CLASS
                })

        total_apples = len(detections)
        healthy_count = 0
        unhealthy_count = 0
        apples_detailed = []

        vis_image = image.copy()

        # Color mapping for visualization
        color_map = {
            'red': (0, 0, 255),
            'green': (0, 255, 0),
            'yellow': (0, 255, 255),
            'mixed_red_green': (0, 128, 255),
            'mixed_red_yellow': (0, 165, 255),
            'unknown': (128, 128, 128)
        }

        for i, det in enumerate(detections):
            bbox = det['bbox']
            x1, y1, x2, y2 = map(int, bbox)
            confidence = det['confidence']

            # Extract apple region
            apple_region = image[max(0, y1):min(image.shape[0], y2),
                                 max(0, x1):min(image.shape[1], x2)]

            # Perform comprehensive analysis
            if not apple_region.size:
                total_apples -= 1
                continue
            analysis = apple_analyzer.comprehensive_analysis(apple_region, apple_id=i+1)

            # Update counts
            if analysis['is_healthy']:
                healthy_count += 1
            else:
                unhealthy_count += 1

            # Get visualization color based on health
            if analysis['health_score'] >= 80:
                box_color = (0, 255, 0)  # Green - healthy
            elif analysis['health_score'] >= 50:
                box_color = (0, 255, 255)  # Yellow - fair
            else:
                box_color = (0, 0, 255)  # Red - poor

            # Draw bounding box
            cv2.rectangle(vis_image, (x1, y1), (x2, y2), box_color, 3)

            # Create detailed label
            color_name = analysis['color'].get('color_name', 'unknown')
            health_score = analysis['health_score']
            label = f"#{i+1} {color_name[:3].upper()} {health_score:.0f}%"

            (label_w, label_h), _ = cv2.getTextSize(label, cv2.FONT_HERSHEY_SIMPLEX, 0.5, 2)
            cv2.rectangle(vis_image, (x1, y1 - label_h - 8), (x1 + label_w + 6, y1), box_color, -1)
            cv2.putText(vis_image, label, (x1 + 3, y1 - 4),
                       cv2.FONT_HERSHEY_SIMPLEX, 0.5, (255, 255, 255), 2)

            # Add to detailed results
            area = (x2 - x1) * (y2 - y1)
            apples_detailed.append({
                'id': i + 1,
                'bbox': [x1, y1, x2, y2],
                'area': int(area),
                'detection_confidence': float(confidence),
                'is_healthy': bool(analysis['is_healthy']),  # Ensure native Python bool
                'health_score': float(analysis['health_score']),
                'health_status': analysis.get('health_status', 'unknown'),
                'color': analysis['color'],
                'diseases': analysis.get('diseases', []),
                'texture': analysis.get('texture', {}),
                'ripeness': analysis.get('ripeness', {}),
                'recommendations': analysis.get('recommendations', [])
            })

        # Calculate overall health
        if total_apples > 0:
            avg_health = sum(a['health_score'] for a in apples_detailed) / total_apples
            healthy_ratio = (healthy_count / total_apples) * 100
            # The dashboard uses health_percentage as the headline health
            # score. Keep the count-based ratio separately so one fair apple
            # does not render as 0% health.
            health_percentage = avg_health
        else:
            avg_health = 0
            health_percentage = 0
            healthy_ratio = 0

        # Get status text
        if total_apples == 0:
            status_text = "No apples detected"
        elif avg_health >= 90:
            status_text = "Excellent"
        elif avg_health >= 75:
            status_text = "Good"
        elif avg_health >= 50:
            status_text = "Fair"
        elif avg_health >= 25:
            status_text = "Poor"
        else:
            status_text = "Critical"

        # Count by color
        color_counts = {}
        for apple in apples_detailed:
            c = apple['color'].get('color_name', 'unknown')
            color_counts[c] = color_counts.get(c, 0) + 1

        # Disease summary
        disease_summary = {}
        for apple in apples_detailed:
            for disease in apple.get('diseases', []):
                d_name = disease.get('name', 'unknown')
                disease_summary[d_name] = disease_summary.get(d_name, 0) + 1

        # Add summary overlay to visualization
        cv2.rectangle(vis_image, (10, 10), (320, 180), (0, 0, 0), -1)
        cv2.rectangle(vis_image, (10, 10), (320, 180), (255, 255, 255), 2)

        cv2.putText(vis_image, f"Total Apples: {total_apples}", (20, 35),
                   cv2.FONT_HERSHEY_SIMPLEX, 0.6, (255, 255, 255), 2)
        cv2.putText(vis_image, f"Healthy: {healthy_count}", (20, 60),
                   cv2.FONT_HERSHEY_SIMPLEX, 0.6, (0, 255, 0), 2)
        cv2.putText(vis_image, f"Unhealthy: {unhealthy_count}", (20, 85),
                   cv2.FONT_HERSHEY_SIMPLEX, 0.6, (0, 0, 255), 2)
        cv2.putText(vis_image, f"Avg Health: {avg_health:.1f}%", (20, 110),
                   cv2.FONT_HERSHEY_SIMPLEX, 0.6, (0, 255, 255), 2)

        # Show color distribution
        y_pos = 135
        color_text = "Colors: "
        for c, cnt in list(color_counts.items())[:3]:
            color_text += f"{c[:3]}:{cnt} "
        cv2.putText(vis_image, color_text[:35], (20, y_pos),
                   cv2.FONT_HERSHEY_SIMPLEX, 0.5, (200, 200, 200), 1)

        # Show diseases if any
        if disease_summary:
            y_pos += 25
            disease_text = "Issues: " + ", ".join([f"{k[:6]}:{v}" for k, v in list(disease_summary.items())[:2]])
            cv2.putText(vis_image, disease_text[:35], (20, y_pos),
                       cv2.FONT_HERSHEY_SIMPLEX, 0.5, (100, 100, 255), 1)

        # Encode visualization
        _, buffer = cv2.imencode('.jpg', vis_image, [cv2.IMWRITE_JPEG_QUALITY, 90])
        vis_base64 = base64.b64encode(buffer).decode('utf-8')

        return {
            'status': 'success',
            'total_apples': total_apples,
            'healthy_apples': healthy_count,
            'unhealthy_apples': unhealthy_count,
            'health_percentage': float(health_percentage),
            'healthy_ratio': float(healthy_ratio),
            'average_health_score': float(avg_health),
            'status_text': status_text,
            'color_distribution': color_counts,
            'disease_summary': disease_summary,
            'apples': apples_detailed,
            'warnings': [] if total_apples > 0 else [
                'No apples were detected in this image. Use a closer, sharper orchard image before interpreting health.'
            ],
            'visualization': vis_base64
        }

    except Exception as e:
        import traceback
        traceback.print_exc()
        raise HTTPException(status_code=500, detail=f"Apple counting failed: {str(e)}")


# =====================================================================
# FARM MISSION ENDPOINTS
# =====================================================================

try:
    from farm_mission_controller import FarmMissionController
    MISSION_CONTROLLER_AVAILABLE = True
except ImportError as e:
    print(f"Warning: Farm mission controller not available: {e}")
    MISSION_CONTROLLER_AVAILABLE = False
    FarmMissionController = None

# Global mission controller instance
farm_mission = None
mission_store = MissionSessionStore(Path(__file__).parent / "data" / "mission_sessions")
mission_capture_root = Path(__file__).parent / "data" / "mission_captures"
mission_capture_root.mkdir(parents=True, exist_ok=True)


def _hydrate_active_mission():
    """Load the currently active mission session from persistent storage."""
    global farm_mission

    if farm_mission is not None:
        return farm_mission

    active_session_id = mission_store.get_active_session_id()
    if not active_session_id:
        return None

    try:
        farm_mission = mission_store.load(active_session_id)
    except FileNotFoundError:
        mission_store.clear_active_session()
        farm_mission = None

    return farm_mission


def _get_active_mission_or_400():
    mission = _hydrate_active_mission()
    if mission is None:
        raise HTTPException(status_code=400, detail="No active mission. Plan mission first.")
    return mission


def _persist_active_mission():
    """Persist the in-memory mission and mark it as active."""
    global farm_mission

    if farm_mission is None:
        return

    snapshot = mission_store.save(farm_mission)
    mission_store.set_active_session_id(snapshot["mission_data"]["mission_id"])


def _safe_capture_filename(original_name: Optional[str], fallback_stem: str) -> str:
    suffix = Path(original_name or "").suffix.lower()
    if suffix not in {".jpg", ".jpeg", ".png"}:
        suffix = ".jpg"

    stem = Path(original_name or fallback_stem).stem
    stem = re.sub(r"[^A-Za-z0-9._-]+", "-", stem).strip("-._") or fallback_stem
    return f"{stem}{suffix}"


def _store_capture_artifact(session_id: str, filename: str, payload: bytes) -> str:
    session_dir = mission_capture_root / session_id
    session_dir.mkdir(parents=True, exist_ok=True)
    artifact_path = session_dir / filename
    artifact_path.write_bytes(payload)
    return str(artifact_path)


def _parse_live_capture_metadata(raw_metadata: str) -> Dict:
    try:
        payload = json.loads(raw_metadata)
    except Exception as exc:
        raise HTTPException(status_code=400, detail=f"Invalid live capture metadata JSON: {exc}") from exc

    if not isinstance(payload, dict):
        raise HTTPException(status_code=400, detail="Live capture metadata must be a JSON object")

    telemetry = payload.get("telemetry", {})
    gps_location = payload.get("gps_location", {})

    lat = gps_location.get("lat", telemetry.get("latitude"))
    lon = gps_location.get("lon", telemetry.get("longitude"))

    if lat is None or lon is None:
        raise HTTPException(
            status_code=400,
            detail="Live capture requires telemetry latitude and longitude so the frame can be georeferenced."
        )

    try:
        lat = float(lat)
        lon = float(lon)
    except (TypeError, ValueError) as exc:
        raise HTTPException(status_code=400, detail="Live capture latitude/longitude must be numeric") from exc

    if lat == 0.0 and lon == 0.0:
        raise HTTPException(
            status_code=400,
            detail="Live capture received a zeroed GPS position. Wait for a real fix before storing frames."
        )

    payload["gps_location"] = {
        "x": lon,
        "y": lat,
        "lat": lat,
        "lon": lon,
        "altitude": telemetry.get("altitude")
    }
    payload["telemetry"] = telemetry if isinstance(telemetry, dict) else {}
    return payload


def _parse_mission_metadata(raw_metadata: bytes, files: List[UploadFile]) -> Dict:
    """
    Parse mission capture metadata and align it with uploaded files.

    Accepted JSON formats:
    1. {"coordinate_system":"latlon","captures":[...]}
    2. [{...}, {...}]

    Each capture supports either:
    - {"filename":"a.jpg","lat":..,"lon":..,"timestamp":"..."}
    - {"filename":"a.jpg","x":..,"y":..,"timestamp":"..."}
    """
    try:
        payload = json.loads(raw_metadata.decode("utf-8"))
    except Exception as exc:
        raise HTTPException(status_code=400, detail=f"Invalid metadata JSON: {exc}") from exc

    if isinstance(payload, dict):
        captures = payload.get("captures", [])
        coordinate_system = payload.get("coordinate_system", "grid_meters")
    elif isinstance(payload, list):
        captures = payload
        coordinate_system = "grid_meters"
    else:
        raise HTTPException(status_code=400, detail="Metadata must be a JSON object or array")

    if not captures:
        raise HTTPException(status_code=400, detail="Metadata file does not contain any captures")

    normalized_captures = []
    for index, capture in enumerate(captures):
        if not isinstance(capture, dict):
            raise HTTPException(status_code=400, detail=f"Capture #{index + 1} must be an object")

        filename = capture.get("filename")
        timestamp = capture.get("timestamp")

        if "lat" in capture and "lon" in capture:
            normalized_captures.append({
                "filename": filename,
                "timestamp": timestamp,
                "gps_location": {
                    "x": float(capture["lon"]),
                    "y": float(capture["lat"]),
                    "lat": float(capture["lat"]),
                    "lon": float(capture["lon"])
                },
                "coordinate_system": "latlon"
            })
        elif "x" in capture and "y" in capture:
            normalized_captures.append({
                "filename": filename,
                "timestamp": timestamp,
                "gps_location": {
                    "x": float(capture["x"]),
                    "y": float(capture["y"])
                },
                "coordinate_system": coordinate_system
            })
        else:
            raise HTTPException(
                status_code=400,
                detail=f"Capture #{index + 1} must contain either lat/lon or x/y coordinates"
            )

    captures_by_name = {
        capture["filename"]: capture for capture in normalized_captures if capture.get("filename")
    }
    ordered_without_name = [capture for capture in normalized_captures if not capture.get("filename")]

    aligned_captures = []
    unnamed_index = 0
    for file in files:
        if file.filename in captures_by_name:
            aligned_captures.append(captures_by_name[file.filename])
        elif unnamed_index < len(ordered_without_name):
            aligned_captures.append(ordered_without_name[unnamed_index])
            unnamed_index += 1
        else:
            raise HTTPException(
                status_code=400,
                detail=f"Missing GPS metadata for uploaded file: {file.filename}"
            )

    effective_coordinate_system = aligned_captures[0].get("coordinate_system", coordinate_system)
    return {
        "captures": aligned_captures,
        "coordinate_system": effective_coordinate_system
    }


@app.post("/api/mission/plan")
async def plan_farm_mission(
    hectares: float,
    crop_type: str = "apple",
    tree_spacing: float = 5.0,
    flight_altitude: float = 15.0,
    overlap: float = 0.3,
    farm_polygon: Optional[str] = None
):
    """
    Plan automated farm scanning mission

    Parameters:
    - hectares: Farm area in hectares
    - crop_type: 'apple' or 'soybean'
    - tree_spacing: Average distance between trees (meters)
    - flight_altitude: Drone flight altitude (meters)
    - overlap: Image overlap percentage (0.0-1.0)

    Returns mission plan with waypoints and estimated tree count
    """
    if not MISSION_CONTROLLER_AVAILABLE:
        raise HTTPException(status_code=503, detail="Mission controller not available")

    global farm_mission

    polygon_gps = []
    if farm_polygon:
        try:
            parsed_polygon = json.loads(farm_polygon)
            if isinstance(parsed_polygon, dict):
                parsed_polygon = parsed_polygon.get("coordinates") or parsed_polygon.get("polygon") or []
            polygon_gps = [
                {"lat": float(point["lat"]), "lon": float(point["lon"])}
                for point in parsed_polygon
            ]
        except Exception as exc:
            raise HTTPException(status_code=400, detail=f"Invalid farm polygon JSON: {exc}")

    if len(polygon_gps) < 3:
        raise HTTPException(status_code=400, detail="A farm boundary with at least three GPS points is required.")

    farm_params = {
        "hectares": hectares,
        "tree_spacing": tree_spacing,
        "flight_altitude": flight_altitude,
        "overlap": overlap,
        "polygon_gps": polygon_gps
    }

    try:
        controller = FarmMissionController(crop_type=crop_type)
        mission_plan = controller.plan_mission(farm_params)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    farm_mission = controller
    _persist_active_mission()

    return {
        "success": True,
        "mission_plan": mission_plan,
        "session_id": mission_plan["mission_id"]
    }


@app.get("/api/mission/sessions")
async def list_mission_sessions():
    """List persisted mission sessions so the UI can browse mission history."""
    return {
        "success": True,
        "active_session_id": mission_store.get_active_session_id(),
        "sessions": mission_store.list_sessions()
    }


@app.post("/api/mission/sessions/{session_id}/activate")
async def activate_mission_session(session_id: str):
    """Activate a stored mission session for reports, exports, or continued ingestion."""
    global farm_mission

    try:
        farm_mission = mission_store.load(session_id)
    except FileNotFoundError:
        raise HTTPException(status_code=404, detail=f"Mission session not found: {session_id}")

    mission_store.set_active_session_id(session_id)

    return {
        "success": True,
        "active_session_id": session_id,
        "summary": {
            "crop_type": farm_mission.crop_type,
            "total_trees": farm_mission.mission_data["total_trees"],
            "processed_images": farm_mission.mission_data["processed_images"]
        }
    }


@app.get("/api/mission/sessions/{session_id}")
async def get_mission_session(session_id: str):
    """Fetch a stored mission session report without switching the active mission."""
    try:
        mission = mission_store.load(session_id)
    except FileNotFoundError:
        raise HTTPException(status_code=404, detail=f"Mission session not found: {session_id}")

    report = mission.generate_mission_report()
    mission_data = mission.mission_data
    if mission.crop_type == "apple":
        mission_data = {**mission_data, "image_log": report["image_log"]}

    return {
        "success": True,
        "session_id": session_id,
        "report": report,
        "snapshot": {
            "crop_type": mission.crop_type,
            "mission_data": mission_data,
        }
    }


@app.post("/api/mission/process-image")
async def process_mission_image(
    file: UploadFile = File(...),
    gps_x: float = 0.0,
    gps_y: float = 0.0,
    timestamp: Optional[str] = None
):
    """
    Process a single image captured during mission
    Detects trees and analyzes their health

    Returns tree count and health data for this image
    """
    global farm_mission

    if not MISSION_CONTROLLER_AVAILABLE:
        raise HTTPException(status_code=503, detail="Mission controller not available")

    farm_mission = _get_active_mission_or_400()

    try:
        # Read image
        contents = await file.read()
        nparr = np.frombuffer(contents, np.uint8)
        image = cv2.imdecode(nparr, cv2.IMREAD_COLOR)

        if image is None:
            raise HTTPException(status_code=400, detail="Invalid image format")

        # Process image
        gps_location = {"x": gps_x, "y": gps_y}
        farm_mission.configure_capture_source(
            spatial_quality="real_metadata",
            coordinate_system="grid_meters"
        )

        result = farm_mission.process_captured_image(
            image,
            gps_location,
            capture_metadata={
                "filename": file.filename,
                "timestamp": timestamp,
                "position_source": "real_metadata"
            }
        )
        _persist_active_mission()

        return {
            "success": True,
            "session_id": farm_mission.mission_data["mission_id"],
            "trees_found": result["trees_found"],
            "total_trees_so_far": farm_mission.mission_data["total_trees"],
            "trees": result["trees"],
            "visible_canopy_candidates": result.get("visible_canopy_candidates"),
            "total_canopy_candidates": result.get("total_canopy_candidates"),
        }

    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Image processing failed: {str(e)}")


@app.post("/api/mission/live-capture")
async def capture_live_mission_frame(
    file: UploadFile = File(...),
    metadata: str = Form(...)
):
    """
    Ingest a single live frame into the active mission session.

    The frame must carry real telemetry metadata so downstream maps and reports
    can trace the capture to an actual flight position.
    """
    global farm_mission

    if not MISSION_CONTROLLER_AVAILABLE:
        raise HTTPException(status_code=503, detail="Mission controller not available")

    farm_mission = _get_active_mission_or_400()
    live_capture = _parse_live_capture_metadata(metadata)
    telemetry = live_capture.get("telemetry", {})

    if live_capture.get("telemetry_fresh") is False:
        raise HTTPException(
            status_code=400,
            detail="Live capture requires fresh telemetry. Wait for a healthy controller link before storing frames."
        )

    contents = await file.read()
    if not contents:
        raise HTTPException(status_code=400, detail="Uploaded live capture frame is empty")

    nparr = np.frombuffer(contents, np.uint8)
    image = cv2.imdecode(nparr, cv2.IMREAD_COLOR)
    if image is None:
        raise HTTPException(status_code=400, detail="Invalid live capture image format")

    capture_timestamp = (
        live_capture.get("timestamp")
        or telemetry.get("timestamp")
        or datetime.now().isoformat()
    )
    capture_basename = f"live-{datetime.now().strftime('%Y%m%d-%H%M%S-%f')}"
    capture_filename = _safe_capture_filename(file.filename, capture_basename)
    frame_path = _store_capture_artifact(
        farm_mission.mission_data["mission_id"],
        capture_filename,
        contents
    )

    warnings = []
    gps_status = telemetry.get("gps_status")
    if gps_status in {"No Fix", "2D Fix"}:
        warnings.append(
            f"Live capture {capture_filename} was stored with GPS status '{gps_status}'. "
            "Use spatial outputs cautiously until the aircraft has a stronger fix."
        )

    satellites = telemetry.get("satellites")
    if satellites is not None:
        try:
            if int(satellites) < 6:
                warnings.append(
                    f"Live capture {capture_filename} was stored with only {int(satellites)} satellites visible."
                )
        except (TypeError, ValueError):
            pass

    farm_mission.configure_capture_source(
        spatial_quality="live_telemetry",
        coordinate_system="latlon",
        warnings=warnings
    )

    capture_metadata = {
        "filename": capture_filename,
        "timestamp": capture_timestamp,
        "position_source": "live_telemetry",
        "capture_type": "live_camera",
        "source_camera": live_capture.get("source_camera", "camera_stream"),
        "frame_path": frame_path,
        "frame_dimensions": {
            "width": int(image.shape[1]),
            "height": int(image.shape[0])
        },
        "connection_mode": live_capture.get("connection_mode"),
        "processing_mode": live_capture.get("processing_mode"),
        "telemetry_timestamp": telemetry.get("timestamp"),
        "gps_status": gps_status,
        "satellites": satellites,
        "altitude_m": telemetry.get("altitude"),
        "ground_speed_mps": telemetry.get("speed"),
        "heading_deg": telemetry.get("heading"),
        "battery_percentage": telemetry.get("battery"),
        "flight_mode": telemetry.get("mode"),
        "armed": telemetry.get("armed"),
        "analysis_summary": live_capture.get("analysis_summary")
    }

    result = farm_mission.process_captured_image(
        image,
        live_capture["gps_location"],
        capture_metadata=capture_metadata
    )
    _persist_active_mission()

    return {
        "success": True,
        "session_id": farm_mission.mission_data["mission_id"],
        "capture_filename": capture_filename,
        "stored_frame": frame_path,
        "trees_found": result["trees_found"],
        "total_trees_so_far": farm_mission.mission_data["total_trees"],
        "processed_images": farm_mission.mission_data["processed_images"],
        "georeferenced_images": farm_mission.mission_data["georeferenced_images"],
        "analysis_summary": live_capture.get("analysis_summary") if farm_mission.crop_type != "apple" else None,
        "visible_canopy_candidates": result.get("visible_canopy_candidates"),
        "total_canopy_candidates": result.get("total_canopy_candidates"),
        "data_quality": {
            "spatial_mode": farm_mission.mission_data["spatial_quality"],
            "coordinate_system": farm_mission.mission_data["coordinate_system"],
            "warnings": farm_mission.mission_data["warnings"]
        }
    }


@app.post("/api/mission/batch-process")
async def batch_process_mission_images(
    files: List[UploadFile] = File(...),
    metadata_file: Optional[UploadFile] = File(None)
):
    """Process uploaded captures using their supplied positions."""
    if not MISSION_CONTROLLER_AVAILABLE:
        raise HTTPException(status_code=503, detail="Mission controller not available")

    if metadata_file is None:
        raise HTTPException(
            status_code=400,
            detail="GPS metadata is required to map uploaded farm captures."
        )

    farm_mission = _get_active_mission_or_400()

    try:
        all_results = []
        parsed_metadata = _parse_mission_metadata(await metadata_file.read(), files)
        metadata_captures = parsed_metadata["captures"]
        farm_mission.configure_capture_source(
            spatial_quality="real_metadata",
            coordinate_system=parsed_metadata["coordinate_system"]
        )

        for idx, file in enumerate(files):
            contents = await file.read()
            nparr = np.frombuffer(contents, np.uint8)
            image = cv2.imdecode(nparr, cv2.IMREAD_COLOR)

            if image is not None:
                capture = metadata_captures[idx]
                gps_location = capture["gps_location"]
                capture_timestamp = capture.get("timestamp")

                result = farm_mission.process_captured_image(
                    image,
                    gps_location,
                    capture_metadata={
                        "filename": file.filename,
                        "timestamp": capture_timestamp,
                        "position_source": "real_metadata"
                    }
                )
                all_results.append({
                    "image_index": idx,
                    "filename": file.filename,
                    "trees_found": result["trees_found"],
                    "visible_canopy_candidates": result.get("visible_canopy_candidates"),
                    "gps_location": gps_location,
                    "position_source": "real_metadata"
                })

        _persist_active_mission()

        return {
            "success": True,
            "session_id": farm_mission.mission_data["mission_id"],
            "images_processed": len(all_results),
            "total_trees_detected": farm_mission.mission_data["total_trees"],
            "healthy_trees": farm_mission.mission_data["healthy_trees"],
            "diseased_trees": farm_mission.mission_data["diseased_trees"],
            "data_quality": {
                "spatial_mode": farm_mission.mission_data["spatial_quality"],
                "coordinate_system": farm_mission.mission_data["coordinate_system"],
                "warnings": farm_mission.mission_data["warnings"]
            },
            "results": all_results
        }

    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Batch processing failed: {str(e)}")


@app.get("/api/mission/report")
async def get_mission_report():
    """
    Generate comprehensive mission report with:
    - Total tree count
    - Health statistics
    - Disease distribution
    - 2D health map
    - Contour map
    - Individual tree log
    - Treatment recommendations

    Returns complete farm health analysis
    """
    global farm_mission

    if not MISSION_CONTROLLER_AVAILABLE:
        raise HTTPException(status_code=503, detail="Mission controller not available")

    farm_mission = _get_active_mission_or_400()

    try:
        report = farm_mission.generate_mission_report()

        return {
            "success": True,
            "session_id": farm_mission.mission_data["mission_id"],
            "report": report
        }

    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Report generation failed: {str(e)}")


@app.get("/api/mission/export")
async def export_mission_data(format: str = "json"):
    """
    Export mission data in various formats

    Parameters:
    - format: 'json', 'csv', or 'pdf'

    Returns downloadable file
    """
    global farm_mission

    if not MISSION_CONTROLLER_AVAILABLE:
        raise HTTPException(status_code=503, detail="Mission controller not available")

    farm_mission = _get_active_mission_or_400()

    try:
        if format == "csv" and farm_mission.crop_type == "apple":
            import csv
            from io import StringIO

            output = StringIO()
            writer = csv.writer(output)
            writer.writerow([
                "Capture filename", "Timestamp", "X min normalized", "Y min normalized",
                "X max normalized", "Y max normalized", "Appearance", "Yellow foliage %",
                "Method", "Field validated"
            ])
            for capture in farm_mission.mission_data["image_log"]:
                observation = capture.get("canopy_observations", {})
                for candidate in observation.get("candidates", []):
                    writer.writerow([
                        capture.get("filename"), capture.get("timestamp"), *candidate["box"],
                        candidate["appearance"], candidate["yellow_percent"], observation["method"], False
                    ])
            return StreamingResponse(
                iter([output.getvalue()]),
                media_type="text/csv",
                headers={"Content-Disposition": f"attachment; filename=canopy_{farm_mission.mission_data['mission_id']}.csv"}
            )

        if format == "json":
            report = farm_mission.generate_mission_report()

            return JSONResponse(
                content=report,
                headers={
                    "Content-Disposition": f"attachment; filename=mission_{report['mission_id']}.json"
                }
            )

        elif format == "csv":
            # Generate CSV of tree log
            import csv
            from io import StringIO

            output = StringIO()
            writer = csv.writer(output)

            # Header
            writer.writerow([
                "Tree ID", "GPS X", "GPS Y", "Health Score",
                "Status", "Diseases", "Dominant Disease", "Disease Percentage",
                "Pest Risk Score", "Suspected Pests", "Recommended Action",
                "Canopy Area", "Confidence"
            ])

            # Data rows
            for tree in farm_mission.mission_data["trees"]:
                writer.writerow([
                    tree["tree_id"],
                    tree["gps_location"]["x"],
                    tree["gps_location"]["y"],
                    tree["health_score"],
                    tree["status"],
                    "; ".join(tree["diseases"]),
                    tree.get("dominant_disease", ""),
                    tree.get("disease_percentage", 0),
                    tree.get("pest_risk_score", 0),
                    "; ".join(tree.get("suspected_pests", [])),
                    tree.get("recommended_action", ""),
                    tree["canopy_area"],
                    tree["confidence"]
                ])

            csv_data = output.getvalue()

            return StreamingResponse(
                iter([csv_data]),
                media_type="text/csv",
                headers={
                    "Content-Disposition": f"attachment; filename=mission_trees_{farm_mission.mission_data['mission_id']}.csv"
                }
            )

        elif format == "pdf":
            pdf_bytes = farm_mission.generate_pdf_report()
            return StreamingResponse(
                BytesIO(pdf_bytes),
                media_type="application/pdf",
                headers={
                    "Content-Disposition": f"attachment; filename=mission_{farm_mission.mission_data['mission_id']}.pdf"
                }
            )

        else:
            raise HTTPException(status_code=400, detail="Invalid format. Use 'json', 'csv', or 'pdf'")

    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Export failed: {str(e)}")


@app.delete("/api/mission/reset")
async def reset_mission():
    """Clear the active mission pointer but keep session history on disk."""
    global farm_mission
    farm_mission = None
    mission_store.clear_active_session()

    return {
        "success": True,
        "message": "Active mission cleared"
    }


from operations_api import router as operations_router
app.include_router(operations_router)

# ===== RUN SERVER =====

if __name__ == "__main__":
    import uvicorn
    
    print("="*60)
    print("Starting AgriVision Pro Backend API")
    print("="*60)
    print("Dashboard API: http://localhost:8000")
    print("WebSocket: ws://localhost:8000/ws/telemetry")
    print("Docs: http://localhost:8000/docs")
    print("="*60)
    
    uvicorn.run(
        app,
        host="0.0.0.0",
        port=8000,
        log_level="info"
    )
