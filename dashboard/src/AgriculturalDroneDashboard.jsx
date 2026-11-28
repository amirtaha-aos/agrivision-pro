// src/AgriculturalDroneDashboard.jsx

import React, { useState, useEffect } from 'react';
import {
  Sprout,
  Battery,
  Satellite,
  Navigation,
  MapPin,
  Plane,
  TrendingUp,
  Leaf,
  Settings,
  Radio,
  AlertCircle,
  CheckCircle2,
  Camera,
} from 'lucide-react';

import { mavlinkAPI } from './api/mavlink';
import { imageAPI } from './api/imageProcessor';
import { API_CONFIG } from './api/config';

// === Tree growth database for mission config (height in meters, age in years) ===
const TREE_GROWTH_DB = {
  Oak: { maxHeight: 25, maturityAge: 20 },
  Pine: { maxHeight: 30, maturityAge: 15 },
  Maple: { maxHeight: 22, maturityAge: 18 },
  Birch: { maxHeight: 18, maturityAge: 12 },
  Willow: { maxHeight: 20, maturityAge: 10 },
  Cedar: { maxHeight: 35, maturityAge: 20 },
  Spruce: { maxHeight: 28, maturityAge: 18 },
  Elm: { maxHeight: 24, maturityAge: 16 },
  Ash: { maxHeight: 23, maturityAge: 17 },
  Poplar: { maxHeight: 26, maturityAge: 8 },
  Cherry: { maxHeight: 12, maturityAge: 10 },
  Apple: { maxHeight: 8, maturityAge: 8 },
  Walnut: { maxHeight: 20, maturityAge: 15 },
  Beech: { maxHeight: 25, maturityAge: 20 },
  Cypress: { maxHeight: 30, maturityAge: 20 },
  Sequoia: { maxHeight: 80, maturityAge: 50 },
  Redwood: { maxHeight: 90, maturityAge: 60 },
  Fir: { maxHeight: 32, maturityAge: 18 },
  Magnolia: { maxHeight: 15, maturityAge: 12 },
  Sycamore: { maxHeight: 27, maturityAge: 15 },
};

// Estimate tree height in meters based on age and species
const estimateTreeHeight = (species, ageYears) => {
  const plant = TREE_GROWTH_DB[species];
  if (!plant || !ageYears || ageYears <= 0) return null;

  const { maxHeight, maturityAge } = plant;
  const age = Number(ageYears);
  if (Number.isNaN(age) || age <= 0) return null;

  let estimatedHeight;

  if (age <= maturityAge) {
    // Growing phase – sigmoid-like growth
    const growthProgress = age / maturityAge;
    estimatedHeight = maxHeight * (1 - Math.exp(-3 * growthProgress));
  } else {
    // Mature phase – asymptotic growth slightly above maxHeight
    const yearsOverMaturity = age - maturityAge;
    const additionalGrowth = maxHeight * 0.15 * (1 - Math.exp(-0.1 * yearsOverMaturity));
    estimatedHeight = maxHeight + additionalGrowth;
  }

  return estimatedHeight;
};

// From canopy height to recommended flight altitude
const getRecommendedFlightAltitude = (canopyHeight) => {
  if (!canopyHeight) return null;
  // Canopy + 10m margin, clamped between 15m and 80m
  const raw = canopyHeight + 10;
  return Math.min(Math.max(raw, 15), 80);
};

const DEFAULT_CONNECTION_PROFILES = [
  {
    id: 'offline_replay',
    label: 'Offline Planning',
    connection_mode: 'offline',
    connection_string: null,
    baud: null,
    description: 'Plan missions and generate reports without a live controller.',
  },
  {
    id: 'hardware_usb',
    label: 'Pixhawk USB',
    connection_mode: 'hardware',
    connection_string: '/dev/ttyACM0',
    baud: 57600,
    description: 'Direct USB link to the flight controller.',
  },
  {
    id: 'telemetry_radio',
    label: 'Telemetry Radio',
    connection_mode: 'hardware',
    connection_string: '/dev/ttyUSB0',
    baud: 57600,
    description: 'External telemetry radio or serial bridge.',
  },
  {
    id: 'sitl_local',
    label: 'Local ArduCopter SITL',
    connection_mode: 'sitl',
    connection_string: 'tcp:127.0.0.1:5760',
    baud: 57600,
    description: 'Software-in-the-loop simulator on localhost.',
  },
  {
    id: 'mavlink_router_udp',
    label: 'MAVLink Router UDP',
    connection_mode: 'sitl',
    connection_string: 'udp:127.0.0.1:14550',
    baud: 57600,
    description: 'Local mavlink-router or QGroundControl-compatible UDP endpoint.',
  },
  {
    id: 'companion_mavsdk',
    label: 'Companion MAVSDK',
    connection_mode: 'hardware',
    connection_string: 'udp:127.0.0.1:14540',
    baud: 57600,
    description: 'Companion-computer sidecar endpoint used by MAVSDK/PixEagle-style stacks.',
  },
];

const getErrorDetail = (error, fallback) =>
  error?.response?.data?.detail ||
  error?.response?.data?.message ||
  error?.message ||
  fallback;

const formatQualityIssue = (issue, t) => {
  const labels = {
    soft_focus: t('quality_issue_soft_focus'),
    underexposed: t('quality_issue_underexposed'),
    overexposed: t('quality_issue_overexposed'),
    glare: t('quality_issue_glare'),
    heavy_shadow: t('quality_issue_heavy_shadow'),
    low_contrast: t('quality_issue_low_contrast'),
  };

  return labels[issue] || issue.replace(/_/g, ' ');
};

const mergeFlightPlanData = (plan, missionPlan, hectares) => ({
  altitude: Number(plan?.altitude ?? missionPlan?.flight_altitude ?? 0),
  duration: Number(plan?.duration ?? 0),
  algorithm: plan?.algorithm || missionPlan?.coverage_pattern || 'grid_lawn_mower',
  batteryNeeded: Number(plan?.batteryNeeded ?? plan?.battery_needed ?? 0),
  coverage: Number(plan?.coverage ?? missionPlan?.farm_area_hectares * 10000 ?? Number(hectares) * 10000),
  passes: Number(plan?.passes ?? Math.max(1, Math.ceil((missionPlan?.total_waypoints ?? 0) / 2))),
  missionId: missionPlan?.mission_id || null,
  totalWaypoints: Number(missionPlan?.total_waypoints ?? missionPlan?.waypoints?.length ?? 0),
  estimatedTrees: Number(missionPlan?.estimated_trees ?? 0),
  coveragePattern: missionPlan?.coverage_pattern || null,
  waypoints: Array.isArray(missionPlan?.waypoints) ? missionPlan.waypoints : [],
});

const buildFlightDataFromSnapshot = (snapshot) => {
  const missionData = snapshot?.mission_data || {};
  const waypoints = Array.isArray(missionData.waypoints) ? missionData.waypoints : [];
  return {
    altitude: Number(missionData.flight_altitude ?? 0),
    duration: 0,
    algorithm: missionData.coordinate_system === 'latlon' ? 'Geo Referenced Grid' : 'grid_lawn_mower',
    batteryNeeded: 0,
    coverage: Number(missionData.farm_area_hectares ?? 0) * 10000,
    passes: Math.max(1, Math.ceil(waypoints.length / 2)),
    missionId: missionData.mission_id || null,
    totalWaypoints: waypoints.length,
    estimatedTrees: Number(missionData.total_trees ?? 0),
    coveragePattern: missionData.coordinate_system || 'grid_meters',
    waypoints,
  };
};

const getMissionBounds = (waypoints) => {
  if (!waypoints.length) {
    return null;
  }

  const xs = waypoints.map((point) => Number(point.x ?? 0));
  const ys = waypoints.map((point) => Number(point.y ?? 0));
  const minX = Math.min(...xs);
  const maxX = Math.max(...xs);
  const minY = Math.min(...ys);
  const maxY = Math.max(...ys);

  return {
    minX,
    maxX,
    minY,
    maxY,
    width: Math.max(maxX - minX, 1),
    height: Math.max(maxY - minY, 1),
  };
};

const projectMissionPoint = (point, bounds, canvasWidth = 640, canvasHeight = 320, padding = 28) => {
  const usableWidth = canvasWidth - padding * 2;
  const usableHeight = canvasHeight - padding * 2;
  const x = padding + ((Number(point.x ?? 0) - bounds.minX) / bounds.width) * usableWidth;
  const y = canvasHeight - padding - ((Number(point.y ?? 0) - bounds.minY) / bounds.height) * usableHeight;
  return { x, y };
};

const latLonToMissionMeters = (lat, lon, origin) => {
  if (!origin) {
    return null;
  }
  const earthRadius = 6378137;
  const deltaLat = ((lat - origin.latitude) * Math.PI) / 180;
  const deltaLon = ((lon - origin.longitude) * Math.PI) / 180;
  const x = deltaLon * earthRadius * Math.cos((origin.latitude * Math.PI) / 180);
  const y = deltaLat * earthRadius;
  return { x, y };
};

const AgriculturalDroneDashboard = ({ darkMode = false, t = (key) => key }) => {
  const textClass = darkMode ? 'text-gray-100' : 'text-gray-800';

  const [activeTab, setActiveTab] = useState('mission'); // mission, telemetry, flight, analysis, camera

  // Mission config
  const [formData, setFormData] = useState({
    farmName: '',
    hectares: '',
    treeAge: '',
    treeType: '',
    terrainType: 'flat',
  });
  const [flightData, setFlightData] = useState(null);
  const [activeMissionSessionId, setActiveMissionSessionId] = useState(null);

  // Estimated tree height & recommended altitude
  const [estimatedTreeHeight, setEstimatedTreeHeight] = useState(null);
  const [recommendedAltitude, setRecommendedAltitude] = useState(null);

  // Connection & telemetry state
  const [isConnected, setIsConnected] = useState(false);
  const [telemetry, setTelemetry] = useState({
    gps: 'No Fix',
    satellites: 0,
    battery: 100,
    lat: 0,
    lon: 0,
    altitude: 0,
    speed: 0,
    heading: 0,
    mode: 'UNKNOWN',
    armed: false,
    timestamp: null,
  });
  const [connectionProfiles, setConnectionProfiles] = useState(DEFAULT_CONNECTION_PROFILES);
  const [selectedConnectionProfileId, setSelectedConnectionProfileId] = useState('offline_replay');
  const [connectionStatus, setConnectionStatus] = useState({
    connected: false,
    connection_mode: 'offline',
    telemetry_fresh: false,
    supported_modes: [],
    autopilot: null,
    vehicle_type: null,
  });
  const [connectionFeedback, setConnectionFeedback] = useState('');
  const [missionFeedback, setMissionFeedback] = useState('');
  const [isConnecting, setIsConnecting] = useState(false);
  const [isPlanningMission, setIsPlanningMission] = useState(false);
  const [flightActionFeedback, setFlightActionFeedback] = useState('');
  const [smartNavCommand, setSmartNavCommand] = useState({
    frame: 'body',
    forward: '10',
    right: '0',
    north: '10',
    east: '0',
    altitude: '',
    maxDistance: '120',
  });
  const [smartNavPreview, setSmartNavPreview] = useState(null);
  const [isSmartNavigating, setIsSmartNavigating] = useState(false);

  // Camera / image backend
  const [isCameraOn, setIsCameraOn] = useState(false);
  const [cameraError, setCameraError] = useState('');
  const [cameraSource, setCameraSource] = useState('0');
  const [cameraStatus, setCameraStatus] = useState({
    processing: false,
    source: null,
    mode: 'both',
    last_frame_timestamp: null,
  });
  const [captureFeedback, setCaptureFeedback] = useState('');
  const [lastCaptureResult, setLastCaptureResult] = useState(null);
  const [isCapturingFrame, setIsCapturingFrame] = useState(false);

  // Analysis (YOLO / CV) state
  const [yoloStats, setYoloStats] = useState({
    healthy_count: 0,
    defective_count: 0,
    total_processed: 0,
  });
  const [healthOverview, setHealthOverview] = useState({
    score: null,
    status: '—',
  });
  const [analysisDetails, setAnalysisDetails] = useState({
    confidence: null,
    qualityScore: null,
    engine: 'cv_region_fallback',
    customModelActive: false,
    detectionsConsidered: 0,
    issues: [],
    hotspots: 0,
    canopyDensity: null,
  });

  // Theme is controlled once by the app-level settings panel.
  const activeDarkMode = darkMode;
  const linkLabel = !isConnected ? t('disconnected')
    : connectionStatus.telemetry_fresh ? t('telemetry_live') : t('telemetry_stale');
  const linkBadgeColor = !isConnected
    ? (activeDarkMode ? 'bg-red-900/50 text-red-300' : 'bg-red-100 text-red-700')
    : connectionStatus.telemetry_fresh
      ? (activeDarkMode ? 'bg-emerald-900/50 text-emerald-300' : 'bg-emerald-100 text-emerald-800')
      : (activeDarkMode ? 'bg-amber-900/50 text-amber-200' : 'bg-amber-100 text-amber-900');
  const selectedConnectionProfile =
    connectionProfiles.find((profile) => profile.id === selectedConnectionProfileId) ||
    DEFAULT_CONNECTION_PROFILES[0];
  const isOfflineProfile = selectedConnectionProfile.connection_mode === 'offline';
  const profileMismatch =
    connectionStatus.connected &&
    selectedConnectionProfile.connection_string &&
    connectionStatus.connection_string !== selectedConnectionProfile.connection_string;
  const directFlightEnabled = connectionStatus.direct_flight_enabled === true;
  const flightControlsEnabled = directFlightEnabled && isConnected && connectionStatus.telemetry_fresh;
  let flightControlStatusText = t('flight_controls_ready_message');
  if (!directFlightEnabled) {
    flightControlStatusText = t('use_qgroundcontrol_for_flight');
  } else if (!isConnected) {
    flightControlStatusText = t('flight_controls_require_connection');
  } else if (!connectionStatus.telemetry_fresh) {
    flightControlStatusText = t('flight_controls_require_fresh_telemetry');
  }
  const takeoffEnabled = flightControlsEnabled && Boolean(flightData);
  const hasLiveGeolocation = Number.isFinite(telemetry.lat) &&
    Number.isFinite(telemetry.lon) &&
    (Math.abs(telemetry.lat) > 0.000001 || Math.abs(telemetry.lon) > 0.000001);
  const canCaptureLiveFrame =
    isCameraOn &&
    Boolean(activeMissionSessionId) &&
    connectionStatus.telemetry_fresh &&
    hasLiveGeolocation &&
    !isCapturingFrame;
  const liveCaptureStatusText = !activeMissionSessionId
    ? t('capture_requires_session')
    : !isCameraOn
      ? t('capture_requires_camera')
    : !connectionStatus.telemetry_fresh || !hasLiveGeolocation
        ? t('capture_requires_live_telemetry')
        : t('capture_ready_message');

  const refreshConnectionStatus = async (profiles = DEFAULT_CONNECTION_PROFILES) => {
    try {
      const status = await mavlinkAPI.getStatus();
      setConnectionStatus(status);
      setIsConnected(Boolean(status.connected));

      if (status.connected && status.connection_string) {
        const matchedProfile = profiles.find(
          (profile) => profile.connection_string === status.connection_string
        );

        if (matchedProfile) {
          setSelectedConnectionProfileId(matchedProfile.id);
        }
      }
    } catch (error) {
      setConnectionStatus({
        connected: false,
        connection_mode: 'offline',
        telemetry_fresh: false,
      });
      setIsConnected(false);
    }
  };

  const refreshCameraStatus = async () => {
    try {
      const status = await imageAPI.getCameraStatus();
      setCameraStatus(status);
      setIsCameraOn(Boolean(status.processing));
      if (status.source !== null && status.source !== undefined) {
        setCameraSource(String(status.source));
      }
    } catch (error) {
      console.warn('Unable to refresh camera status', error);
    }
  };

  useEffect(() => {
    let cancelled = false;

    const initializeConnectionContext = async () => {
      let profiles = DEFAULT_CONNECTION_PROFILES;

      try {
        const response = await mavlinkAPI.getConnectionProfiles();
        if (response?.profiles?.length) {
          profiles = response.profiles;
        }
      } catch (error) {
        console.warn('Falling back to local connection profiles', error);
      }

      if (cancelled) {
        return;
      }

      setConnectionProfiles(profiles);
      await refreshConnectionStatus(profiles);
      await refreshCameraStatus();

      try {
        const sessionState = await mavlinkAPI.listMissionSessions();
        if (sessionState?.active_session_id) {
          setActiveMissionSessionId(sessionState.active_session_id);
          try {
            await mavlinkAPI.activateMissionSession(sessionState.active_session_id);
            const sessionDetails = await mavlinkAPI.getMissionSession(sessionState.active_session_id);
            if (sessionDetails?.snapshot?.mission_data?.waypoints?.length) {
              setFlightData(buildFlightDataFromSnapshot(sessionDetails.snapshot));
            }
          } catch (sessionError) {
            console.warn('Unable to restore active mission plan snapshot', sessionError);
          }
        }
      } catch (error) {
        console.warn('Unable to restore active mission session', error);
      }
    };

    initializeConnectionContext();

    const interval = setInterval(() => {
      refreshConnectionStatus();
    }, 3000);

    return () => {
      cancelled = true;
      clearInterval(interval);
    };
  }, []);

  // =========================
  // Telemetry WebSocket (real backend data)
  // =========================
  useEffect(() => {
    if (!isConnected) return;

    const ws = new WebSocket(API_CONFIG.MAVLINK_WS);

    ws.onopen = () => {
      console.log('Telemetry WebSocket connected');
    };

    ws.onmessage = (event) => {
      try {
        const data = JSON.parse(event.data);

        // Ignore error messages from backend
        if (data.error || data.connected === false) {
          return;
        }

        setTelemetry((prev) => ({
          ...prev,
          gps: data.gps_status || prev.gps,
          satellites: data.satellites ?? prev.satellites,
          battery: data.battery_percentage ?? prev.battery,
          lat: data.latitude ?? prev.lat,
          lon: data.longitude ?? prev.lon,
          altitude: data.altitude_relative ?? data.altitude ?? prev.altitude,
          speed: data.ground_speed ?? prev.speed,
          heading: data.heading ?? prev.heading,
          mode: data.mode ?? prev.mode,
          armed: data.armed ?? prev.armed,
          timestamp: data.timestamp ?? prev.timestamp,
        }));
      } catch (e) {
        console.error('Error parsing telemetry', e);
      }
    };

    ws.onerror = (e) => {
      console.error('Telemetry WebSocket error', e);
    };

    ws.onclose = () => {
      console.log('Telemetry WebSocket closed');
    };

    return () => {
      ws.close();
    };
  }, [isConnected]);

  // =========================
  // Analysis WebSocket (YOLO + CV) – active while camera is on
  // =========================
  useEffect(() => {
    if (!isCameraOn) return;

    const ws = new WebSocket(API_CONFIG.ANALYSIS_WS);

    ws.onopen = () => {
      console.log('Analysis WebSocket connected');
    };

    ws.onmessage = (event) => {
      try {
        const data = JSON.parse(event.data);

        if (data.yolo_stats) {
          setYoloStats(data.yolo_stats);
        }

        const results = data.results;
        if (results) {
          const fusion = results.fusion || null;
          const cv = results.cv || (typeof results.overall_health_score === 'number' ? results : null);
          const yolo = results.yolo || null;
          const quality = results.quality || cv?.quality_metrics || null;

          if (fusion && typeof fusion.health_score === 'number') {
            setHealthOverview({
              score: fusion.health_score,
              status: fusion.health_status || cv?.health_status || '—',
            });
          } else if (cv && typeof cv.overall_health_score === 'number') {
            setHealthOverview({
              score: cv.overall_health_score,
              status: cv.health_status || '—',
            });
          }

          setAnalysisDetails({
            confidence: typeof (fusion?.analysis_confidence ?? cv?.analysis_confidence) === 'number'
              ? (fusion?.analysis_confidence ?? cv?.analysis_confidence)
              : null,
            qualityScore: typeof quality?.quality_score === 'number' ? quality.quality_score : null,
            engine: fusion?.yolo_engine || yolo?.engine || 'cv_region_fallback',
            customModelActive: Boolean(fusion?.custom_model_active ?? yolo?.domain_specific),
            detectionsConsidered: fusion?.detections_considered ?? yolo?.detections?.length ?? 0,
            issues: Array.isArray(quality?.issues) ? quality.issues : [],
            hotspots: cv?.vegetation_analysis?.stress_hotspot_count ?? 0,
            canopyDensity: typeof cv?.canopy_density === 'number'
              ? cv.canopy_density
              : cv?.vegetation_analysis?.vegetation_percentage ?? null,
          });
        }
      } catch (e) {
        console.error('Error parsing analysis data', e);
      }
    };

    ws.onerror = (e) => {
      console.error('Analysis WebSocket error', e);
    };

    ws.onclose = () => {
      console.log('Analysis WebSocket closed');
    };

    return () => {
      ws.close();
    };
  }, [isCameraOn]);

  // =========================
  // Auto-estimate tree height & recommended flight altitude
  // =========================
  useEffect(() => {
    const species = formData.treeType;
    const ageYears = parseFloat(formData.treeAge);

    if (!species || Number.isNaN(ageYears) || ageYears <= 0) {
      setEstimatedTreeHeight(null);
      setRecommendedAltitude(null);
      return;
    }

    if (!TREE_GROWTH_DB[species]) {
      setEstimatedTreeHeight(null);
      setRecommendedAltitude(null);
      return;
    }

    const height = estimateTreeHeight(species, ageYears);
    if (!height) {
      setEstimatedTreeHeight(null);
      setRecommendedAltitude(null);
      return;
    }

    const altitude = getRecommendedFlightAltitude(height);
    setEstimatedTreeHeight(height);
    setRecommendedAltitude(altitude);
  }, [formData.treeType, formData.treeAge]);

  // =========================
  // Mission planning + explicit connection management
  // =========================
  const handleConnectProfile = async () => {
    if (isOfflineProfile) {
      setConnectionFeedback(t('offline_profile_hint'));
      return;
    }

    setConnectionFeedback('');
    setIsConnecting(true);

    try {
      const status = await mavlinkAPI.getStatus().catch(() => ({ connected: false }));

      if (
        status.connected &&
        status.connection_string &&
        status.connection_string !== selectedConnectionProfile.connection_string
      ) {
        setConnectionFeedback(t('disconnect_before_switching_profile'));
        return;
      }

      if (
        status.connected &&
        status.connection_string === selectedConnectionProfile.connection_string
      ) {
        setConnectionFeedback(t('already_connected_to_profile'));
        await refreshConnectionStatus(connectionProfiles);
        return;
      }

      await mavlinkAPI.connect(
        selectedConnectionProfile.connection_string,
        selectedConnectionProfile.baud || 57600
      );
      await refreshConnectionStatus(connectionProfiles);
      setConnectionFeedback(t('connection_established'));
    } catch (error) {
      setConnectionFeedback(
        `${t('connection_failed_label')}: ${getErrorDetail(error, t('error_mission_api'))}`
      );
    } finally {
      setIsConnecting(false);
    }
  };

  const handleStartMission = async () => {
    if (!formData.farmName || !formData.hectares || !formData.treeAge || !formData.treeType) {
      setMissionFeedback(t('complete_mission_fields'));
      return;
    }

    setMissionFeedback('');
    setCaptureFeedback('');
    setFlightActionFeedback('');
    setLastCaptureResult(null);
    setIsPlanningMission(true);

    try {
      const response = await mavlinkAPI.calculateMissionPlan(formData);
      if (response && response.plan) {
        const liveMission = await mavlinkAPI.planFarmMission({
          hectares: Number(formData.hectares),
          cropType: (formData.treeType || 'apple').toLowerCase(),
          treeSpacing: 5,
          flightAltitude: response.plan.altitude || recommendedAltitude || 15,
          overlap: 0.3,
        });
        setFlightData(
          mergeFlightPlanData(response.plan, liveMission?.mission_plan, formData.hectares)
        );
        setActiveMissionSessionId(liveMission.session_id);
        setMissionFeedback(
          `${t('mission_plan_ready_feedback')} ${t('mission_session_ready')} ${liveMission.session_id}`
        );
      } else {
        throw new Error('Invalid mission plan response');
      }
    } catch (error) {
      console.error('Failed to start mission:', error);
      setMissionFeedback(getErrorDetail(error, t('error_mission_api')));
    } finally {
      setIsPlanningMission(false);
    }
  };

  const handleDisconnect = async () => {
    setConnectionFeedback('');
    try {
      await mavlinkAPI.disconnect();
    } catch (e) {
      console.warn('disconnect error (ignored):', e);
    }
    await refreshConnectionStatus(connectionProfiles);
  };

  // =========================
  // Flight control buttons
  // =========================
  const handleArm = async () => {
    try {
      setFlightActionFeedback('');
      await mavlinkAPI.arm();
      alert(t('drone_armed'));
    } catch (e) {
      alert(t('error_arming') + ': ' + getErrorDetail(e, t('error_arming')));
    }
  };

  const handleTakeoff = async () => {
    try {
      setFlightActionFeedback('');
      const alt = flightData?.altitude || recommendedAltitude || 10;
      await mavlinkAPI.takeoff(alt);
      alert(t('takeoff_command_sent') + ` ${alt} m.`);
    } catch (e) {
      alert(t('error_takeoff') + ': ' + getErrorDetail(e, t('error_takeoff')));
    }
  };

  const handleLand = async () => {
    try {
      setFlightActionFeedback('');
      await mavlinkAPI.land();
      alert(t('land_command_sent'));
    } catch (e) {
      alert(t('error_landing') + ': ' + getErrorDetail(e, t('error_landing')));
    }
  };

  const handleRTL = async () => {
    try {
      setFlightActionFeedback('');
      await mavlinkAPI.returnToLaunch();
      alert(t('rtl_command_sent'));
    } catch (e) {
      alert(t('error_rtl') + ': ' + getErrorDetail(e, t('error_rtl')));
    }
  };

  const handleAutoMode = async () => {
    try {
      await mavlinkAPI.setMode('AUTO');
      setFlightActionFeedback(t('auto_mode_command_sent'));
    } catch (e) {
      setFlightActionFeedback(`${t('auto_mode_failed')}: ${getErrorDetail(e, t('auto_mode_failed'))}`);
    }
  };

  const buildSmartNavPayload = (execute = false) => {
    const payload = {
      frame: smartNavCommand.frame,
      max_distance_m: Number(smartNavCommand.maxDistance) || 120,
      execute,
      maintain_altitude: smartNavCommand.altitude === '',
    };

    if (smartNavCommand.frame === 'body') {
      payload.forward = Number(smartNavCommand.forward) || 0;
      payload.right = Number(smartNavCommand.right) || 0;
    } else {
      payload.north = Number(smartNavCommand.north) || 0;
      payload.east = Number(smartNavCommand.east) || 0;
    }

    if (smartNavCommand.altitude !== '') {
      payload.altitude = Number(smartNavCommand.altitude);
    }

    return payload;
  };

  const handleSmartNavigate = async (execute = false) => {
    setIsSmartNavigating(true);
    setFlightActionFeedback('');

    try {
      const response = await mavlinkAPI.smartNavigate(buildSmartNavPayload(execute));
      setSmartNavPreview(response);
      setFlightActionFeedback(
        execute
          ? response.message || t('smart_nav_executed')
          : `${t('smart_nav_preview_ready')}: ${response.offset.distance_m} m`
      );
    } catch (e) {
      setFlightActionFeedback(`${t('smart_nav_failed')}: ${getErrorDetail(e, t('smart_nav_failed'))}`);
    } finally {
      setIsSmartNavigating(false);
    }
  };

  // =========================
  // Camera control (backend, not browser webcam)
  // =========================
  const startCamera = async () => {
    try {
      setCameraError('');
      setCaptureFeedback('');
      await imageAPI.startCamera(cameraSource);
      // Make sure detector mode is active (both YOLO and CV)
      await imageAPI.setMode('both');
      await refreshCameraStatus();
    } catch (err) {
      console.error(err);
      setCameraError(
        err.response?.data?.message || err.message || t('error_camera_stream')
      );
      setIsCameraOn(false);
    }
  };

  const stopCamera = async () => {
    try {
      await imageAPI.stopCamera();
    } catch (err) {
      console.error('stopCamera error:', err);
    }
    await refreshCameraStatus();
  };

  const handleCaptureLiveFrame = async () => {
    if (!activeMissionSessionId) {
      setCaptureFeedback(t('capture_requires_session'));
      return;
    }

    if (!connectionStatus.telemetry_fresh || !hasLiveGeolocation) {
      setCaptureFeedback(t('capture_requires_live_telemetry'));
      return;
    }

    setCaptureFeedback('');
    setIsCapturingFrame(true);

    try {
      const captureResponse = await imageAPI.captureFrame(false);
      const captureTimestamp =
        captureResponse.headers['x-capture-timestamp'] || new Date().toISOString();
      const healthScoreHeader = captureResponse.headers['x-health-score'];
      const analysisConfidenceHeader = captureResponse.headers['x-analysis-confidence'];
      const qualityScoreHeader = captureResponse.headers['x-quality-score'];
      const yoloEngineHeader = captureResponse.headers['x-yolo-engine'];

      const captureFile = new File(
        [captureResponse.data],
        `live-${captureTimestamp.replace(/[:.]/g, '-')}.jpg`,
        { type: captureResponse.data.type || 'image/jpeg' }
      );

      const metadata = {
        timestamp: captureTimestamp,
        telemetry_fresh: connectionStatus.telemetry_fresh,
        connection_mode: connectionStatus.connection_mode,
        processing_mode: cameraStatus.mode || 'both',
        source_camera: 'camera_stream',
        gps_location: {
          lat: telemetry.lat,
          lon: telemetry.lon,
        },
        telemetry: {
          latitude: telemetry.lat,
          longitude: telemetry.lon,
          altitude: telemetry.altitude,
          speed: telemetry.speed,
          heading: telemetry.heading,
          battery: telemetry.battery,
          satellites: telemetry.satellites,
          gps_status: telemetry.gps,
          mode: telemetry.mode,
          armed: telemetry.armed,
          timestamp: telemetry.timestamp,
        },
        analysis_summary: healthScoreHeader
          ? {
            health_score: Number(healthScoreHeader),
            analysis_confidence: analysisConfidenceHeader ? Number(analysisConfidenceHeader) : null,
            quality_score: qualityScoreHeader ? Number(qualityScoreHeader) : null,
            yolo_engine: yoloEngineHeader || null,
          }
          : null,
      };

      const formData = new FormData();
      formData.append('file', captureFile);
      formData.append('metadata', JSON.stringify(metadata));

      const response = await mavlinkAPI.captureLiveFrame(formData);
      setLastCaptureResult(response);
      const captureCount = response.visible_canopy_candidates == null
        ? `${response.trees_found} ${t('trees_found_label')}`
        : `${response.visible_canopy_candidates} canopy candidates`;
      setCaptureFeedback(
        `${t('capture_saved_success')} ${response.capture_filename} · ${captureCount}`
      );
    } catch (error) {
      setCaptureFeedback(getErrorDetail(error, t('capture_failed')));
    } finally {
      setIsCapturingFrame(false);
    }
  };

  const rootBg = activeDarkMode
    ? 'bg-gradient-to-br from-slate-950 via-slate-900 to-emerald-950 text-slate-100'
    : 'bg-gradient-to-br from-stone-50 via-amber-50 to-green-50 text-slate-900';

  const cardBase = 'rounded-xl shadow-lg p-6 transition-all duration-300 border';
  const cardBg = activeDarkMode ? 'bg-slate-900/70 backdrop-blur border-gray-700' : 'bg-white border-white/10';

  const navItemClasses = (tab) =>
    `flex items-center gap-3 px-4 py-2 rounded-lg text-sm font-medium cursor-pointer transition-all ${
      activeTab === tab
        ? activeDarkMode
          ? 'bg-emerald-500/20 text-emerald-300 border border-emerald-500/40'
          : 'bg-emerald-50 text-emerald-700 border border-emerald-200'
        : activeDarkMode
        ? 'text-slate-300 hover:bg-slate-800'
        : 'text-slate-600 hover:bg-slate-100'
    }`;

  // ===== Mission Config TAB =====
  const renderMissionConfig = () => (
    <div className="space-y-6">
      <div className={`${cardBase} ${cardBg}`}>
        <div className="flex items-center justify-between mb-4">
          <h3 className={`text-lg font-bold ${activeDarkMode ? 'text-emerald-200' : 'text-green-800'} flex items-center gap-2`}>
            <Settings className="w-5 h-5" />
            {t('mission_configuration')}
          </h3>
          <span className={`px-3 py-1 rounded-full text-xs font-semibold flex items-center gap-2 ${linkBadgeColor}`}>
            <Radio className="w-3 h-3" />
            {linkLabel}
          </span>
        </div>

        <p className={`text-xs ${activeDarkMode ? 'text-gray-300' : 'text-gray-500'} mb-4`}>
          {t('mission_config_description')}
        </p>

        <div className="space-y-4">
          <div className={`${activeDarkMode ? 'bg-slate-950/40 border-slate-700' : 'bg-slate-50 border-slate-200'} border rounded-xl p-4 space-y-4`}>
            <div className="flex flex-col gap-3 md:flex-row md:items-start md:justify-between">
              <div>
                <div className={`font-semibold ${activeDarkMode ? 'text-emerald-200' : 'text-slate-800'}`}>
                  {t('flight_link_profile')}
                </div>
                <p className={`text-xs mt-1 ${activeDarkMode ? 'text-gray-300' : 'text-slate-500'}`}>
                  {t('flight_link_profile_description')}
                </p>
              </div>
              <span
                className={`px-3 py-1 rounded-full text-xs font-semibold ${
                  selectedConnectionProfile.connection_mode === 'hardware'
                    ? activeDarkMode
                      ? 'bg-blue-900/50 text-blue-200'
                      : 'bg-blue-100 text-blue-700'
                    : selectedConnectionProfile.connection_mode === 'sitl'
                      ? activeDarkMode
                        ? 'bg-amber-900/50 text-amber-200'
                        : 'bg-amber-100 text-amber-700'
                      : activeDarkMode
                        ? 'bg-slate-800 text-slate-200'
                        : 'bg-slate-200 text-slate-700'
                }`}
              >
                {selectedConnectionProfile.connection_mode === 'hardware'
                  ? t('hardware_mode_label')
                  : selectedConnectionProfile.connection_mode === 'sitl'
                    ? t('sitl_mode_label')
                    : t('offline_mode_label')}
              </span>
            </div>

            <div className="grid grid-cols-1 lg:grid-cols-2 gap-4">
              <div>
                <label className={`block ${activeDarkMode ? 'text-emerald-200' : 'text-green-700'} font-semibold mb-2`}>
                  {t('connection_target')}
                </label>
                <select
                  value={selectedConnectionProfileId}
                  onChange={(e) => {
                    setSelectedConnectionProfileId(e.target.value);
                    setConnectionFeedback('');
                  }}
                  className={`w-full px-4 py-3 border-2 ${activeDarkMode ? 'border-gray-600 bg-gray-700 text-white focus:border-emerald-500' : 'border-green-200 bg-white focus:border-green-500'} rounded-lg focus:outline-none`}
                >
                  {connectionProfiles.map((profile) => (
                    <option key={profile.id} value={profile.id}>
                      {profile.label}
                    </option>
                  ))}
                </select>
                <p className={`text-xs mt-2 ${activeDarkMode ? 'text-gray-300' : 'text-slate-500'}`}>
                  {selectedConnectionProfile.description}
                </p>
              </div>

              <div className={`${activeDarkMode ? 'bg-slate-900 border-slate-700' : 'bg-white border-slate-200'} border rounded-lg p-4`}>
                <div className={`text-xs mb-1 ${activeDarkMode ? 'text-gray-400' : 'text-slate-500'}`}>
                  {t('active_link_status')}
                </div>
                <div className={`font-semibold ${activeDarkMode ? 'text-slate-100' : 'text-slate-800'}`}>
                  {connectionStatus.connected
                    ? `${t('connected')} · ${
                        connectionStatus.connection_mode === 'hardware'
                          ? t('hardware_mode_label')
                          : connectionStatus.connection_mode === 'sitl'
                            ? t('sitl_mode_label')
                            : t('offline_mode_label')
                      }`
                    : t('no_live_controller_connected')}
                </div>
                <div className={`text-xs mt-2 ${activeDarkMode ? 'text-gray-300' : 'text-slate-500'}`}>
                  {connectionStatus.connected
                    ? connectionStatus.connection_string
                    : t('offline_planning_only_message')}
                </div>
                {connectionStatus.connected && (
                  <div className={`text-xs mt-2 ${connectionStatus.telemetry_fresh ? (activeDarkMode ? 'text-emerald-300' : 'text-emerald-700') : (activeDarkMode ? 'text-amber-300' : 'text-amber-700')}`}>
                    {connectionStatus.telemetry_fresh
                      ? t('telemetry_live')
                      : t('telemetry_stale')}
                    {typeof connectionStatus.heartbeat_age_sec === 'number'
                      ? ` · ${connectionStatus.heartbeat_age_sec.toFixed(1)}s`
                      : ''}
                  </div>
                )}
              </div>
            </div>

            {profileMismatch && (
              <div className={`${activeDarkMode ? 'bg-amber-900/30 border-amber-700 text-amber-100' : 'bg-amber-50 border-amber-200 text-amber-800'} border rounded-lg p-3 text-sm flex items-start gap-2`}>
                <AlertCircle className="w-4 h-4 mt-0.5 flex-shrink-0" />
                <span>{t('disconnect_before_switching_profile')}</span>
              </div>
            )}

            {connectionFeedback && (
              <div className={`${activeDarkMode ? 'bg-slate-900 border-slate-700 text-slate-200' : 'bg-slate-50 border-slate-200 text-slate-700'} border rounded-lg p-3 text-sm`}>
                {connectionFeedback}
              </div>
            )}

            <div className="flex flex-wrap gap-3">
              <button
                type="button"
                onClick={handleConnectProfile}
                disabled={isConnecting || isOfflineProfile}
                className={`px-5 py-2.5 rounded-lg text-sm font-semibold transition-all ${
                  isConnecting || isOfflineProfile
                    ? activeDarkMode
                      ? 'bg-gray-700 text-gray-400 cursor-not-allowed'
                      : 'bg-gray-200 text-gray-500 cursor-not-allowed'
                    : activeDarkMode
                      ? 'bg-blue-600 hover:bg-blue-700 text-white'
                      : 'bg-blue-600 hover:bg-blue-700 text-white'
                }`}
              >
                {isConnecting ? t('connecting_profile') : t('connect_selected_profile')}
              </button>
              <button
                type="button"
                onClick={() => refreshConnectionStatus(connectionProfiles)}
                className={`px-5 py-2.5 rounded-lg text-sm font-semibold border transition-all ${
                  activeDarkMode
                    ? 'border-slate-600 text-slate-200 hover:bg-slate-800'
                    : 'border-slate-300 text-slate-700 hover:bg-slate-100'
                }`}
              >
                {t('refresh_link_status')}
              </button>
            </div>
          </div>

          <div>
            <label className={`block ${activeDarkMode ? 'text-emerald-200' : 'text-green-700'} font-semibold mb-2`}>
              {t('farm_name')} *
            </label>
            <input
              type="text"
              required
              value={formData.farmName}
              onChange={(e) => setFormData({ ...formData, farmName: e.target.value })}
              className={`w-full px-4 py-3 border-2 ${activeDarkMode ? 'border-gray-600 bg-gray-700 text-white focus:border-emerald-500' : 'border-green-200 bg-white focus:border-green-500'} rounded-lg focus:outline-none`}
              placeholder={t('farm_name_placeholder')}
            />
          </div>
          <div className="grid grid-cols-2 gap-4">
            <div>
              <label className={`block ${activeDarkMode ? 'text-emerald-200' : 'text-green-700'} font-semibold mb-2`}>
                {t('farm_size_hectares')} *
              </label>
              <input
                type="number"
                required
                step="0.1"
                value={formData.hectares}
                onChange={(e) => setFormData({ ...formData, hectares: e.target.value })}
                className={`w-full px-4 py-3 border-2 ${activeDarkMode ? 'border-gray-600 bg-gray-700 text-white focus:border-emerald-500' : 'border-green-200 bg-white focus:border-green-500'} rounded-lg focus:outline-none`}
                placeholder={t('hectares_placeholder')}
              />
            </div>
            <div>
              <label className={`block ${activeDarkMode ? 'text-emerald-200' : 'text-green-700'} font-semibold mb-2`}>
                {t('tree_age_years')} *
              </label>
              <input
                type="number"
                required
                value={formData.treeAge}
                onChange={(e) => setFormData({ ...formData, treeAge: e.target.value })}
                className={`w-full px-4 py-3 border-2 ${activeDarkMode ? 'border-gray-600 bg-gray-700 text-white focus:border-emerald-500' : 'border-green-200 bg-white focus:border-green-500'} rounded-lg focus:outline-none`}
                placeholder={t('tree_age_placeholder')}
              />
            </div>
          </div>
          <div>
            <label className={`block ${activeDarkMode ? 'text-emerald-200' : 'text-green-700'} font-semibold mb-2`}>
              {t('tree_species')} *
            </label>
            <select
              required
              value={formData.treeType}
              onChange={(e) => {
                setFormData({ ...formData, treeType: e.target.value });
              }}
              className={`w-full px-4 py-3 border-2 ${activeDarkMode ? 'border-gray-600 bg-gray-700 text-white focus:border-emerald-500' : 'border-green-200 bg-white focus:border-green-500'} rounded-lg focus:outline-none`}
            >
              <option value="">{t('select_tree_species')}</option>
              {Object.keys(TREE_GROWTH_DB)
                .sort()
                .map((name) => (
                  <option key={name} value={name}>
                    {name}
                  </option>
                ))}
            </select>
          </div>

          {estimatedTreeHeight && recommendedAltitude && (
            <div className="mt-4 grid grid-cols-1 md:grid-cols-2 gap-4">
              <div className={`${activeDarkMode ? 'bg-emerald-900 bg-opacity-30 border-emerald-700' : 'bg-green-50 border-green-200'} border rounded-lg p-4`}>
                <p className={`text-xs ${activeDarkMode ? 'text-emerald-200' : 'text-green-700'} mb-1`}>
                  {t('estimated_tree_height')}
                </p>
                <p className={`text-2xl font-bold ${activeDarkMode ? 'text-emerald-100' : 'text-green-700'}`}>
                  {estimatedTreeHeight.toFixed(2)} m
                </p>
                <p className={`text-xs ${activeDarkMode ? 'text-gray-300' : 'text-gray-600'} mt-1`}>
                  {t('based_on_species')} <span className="font-semibold">{formData.treeType}</span> {t('and_age')}{' '}
                  <span className="font-semibold">{formData.treeAge} {t('years')}</span>.
                </p>
              </div>
              <div className={`${activeDarkMode ? 'bg-emerald-900 bg-opacity-40 border-emerald-700' : 'bg-emerald-50 border-emerald-300'} border rounded-lg p-4`}>
                <p className={`text-xs ${activeDarkMode ? 'text-emerald-100' : 'text-emerald-800'} mb-1`}>
                  {t('recommended_flight_altitude')}
                </p>
                <p className={`text-2xl font-bold ${activeDarkMode ? 'text-emerald-50' : 'text-emerald-700'}`}>
                  {recommendedAltitude.toFixed(1)} m
                </p>
                <p className={`text-xs ${activeDarkMode ? 'text-gray-300' : 'text-gray-600'} mt-1`}>
                  {t('canopy_height_safety_margin')}
                </p>
              </div>
            </div>
          )}

          {missionFeedback && (
            <div className={`${activeDarkMode ? 'bg-slate-900 border-slate-700 text-slate-200' : 'bg-slate-50 border-slate-200 text-slate-700'} border rounded-lg p-3 text-sm`}>
              {missionFeedback}
            </div>
          )}

          <div className="flex flex-wrap gap-4 pt-4">
            <button
              type="button"
              onClick={handleDisconnect}
              className={`px-6 py-3 rounded-lg font-semibold text-sm border-2 transition-all ${
                isConnected
                  ? activeDarkMode
                    ? 'border-red-500 text-red-400 hover:bg-red-900 hover:bg-opacity-30'
                    : 'border-red-500 text-red-600 hover:bg-red-50'
                  : activeDarkMode
                    ? 'border-gray-600 text-gray-500 cursor-not-allowed'
                    : 'border-gray-300 text-gray-400 cursor-not-allowed'
              }`}
              disabled={!isConnected}
            >
              {t('disconnect')}
            </button>
            <button
              type="button"
              onClick={handleStartMission}
              className={`flex-1 min-w-[160px] px-6 py-3 ${activeDarkMode ? 'bg-emerald-600 hover:bg-emerald-700' : 'bg-green-600 hover:bg-green-700'} text-white rounded-lg font-semibold text-sm transition-all transform hover:scale-105 disabled:opacity-70`}
              disabled={isPlanningMission}
            >
              {isPlanningMission
                ? t('planning_mission_feedback')
                : flightData
                  ? t('update_mission_plan')
                  : t('start_mission')}
            </button>
          </div>
        </div>
      </div>

      {flightData && (
        <div className={`${cardBase} ${cardBg}`}>
          <h3 className={`text-lg font-bold flex items-center gap-2 mb-4 ${activeDarkMode ? 'text-emerald-200' : 'text-green-800'}`}>
            <Plane className={`w-5 h-5 ${activeDarkMode ? 'text-emerald-400' : 'text-green-500'}`} />
            {t('current_mission_summary')}
          </h3>
          <div className="grid grid-cols-1 md:grid-cols-3 gap-4 text-sm">
            <div>
              <div className={`${activeDarkMode ? 'text-gray-300' : 'text-gray-500'} text-xs mb-1`}>{t('farm')}</div>
              <div className={`font-semibold ${textClass}`}>{formData.farmName || '—'}</div>
              <div className={`text-xs ${activeDarkMode ? 'text-gray-400' : 'text-gray-500'} mt-1`}>
                {formData.hectares || '—'} {t('ha')} · {formData.treeType || t('unknown')} {t('trees')}
              </div>
              {activeMissionSessionId && (
                <div className={`text-xs ${activeDarkMode ? 'text-gray-400' : 'text-gray-500'} mt-1`}>
                  {t('mission_session_label')}: <span className="font-mono">{activeMissionSessionId}</span>
                </div>
              )}
            </div>
            <div>
              <div className={`${activeDarkMode ? 'text-gray-300' : 'text-gray-500'} text-xs mb-1`}>{t('flight_profile')}</div>
              <div className={`text-sm ${textClass}`}>
                {flightData.altitude} m · {flightData.duration} {t('min')}
              </div>
              <div className={`text-xs ${activeDarkMode ? 'text-gray-400' : 'text-gray-500'} mt-1`}>
                {flightData.algorithm} {t('pattern')} · {flightData.passes} {t('passes')}
              </div>
            </div>
            <div>
              <div className={`${activeDarkMode ? 'text-gray-300' : 'text-gray-500'} text-xs mb-1`}>{t('status')}</div>
              <div className="flex items-center gap-2 text-sm">
                <span className={`px-2 py-1 rounded-full text-[11px] font-semibold ${linkBadgeColor}`}>
                  {linkLabel}
                </span>
              </div>
              <div className={`text-xs mt-2 ${activeDarkMode ? 'text-gray-300' : 'text-gray-500'}`}>
                {connectionStatus.connected
                  ? `${connectionStatus.connection_mode === 'hardware' ? t('hardware_mode_label') : t('sitl_mode_label')} · ${connectionStatus.telemetry_fresh ? t('telemetry_live') : t('telemetry_stale')}`
                  : t('offline_planning_only_message')}
              </div>
              <div className={`text-xs mt-1 ${activeDarkMode ? 'text-gray-300' : 'text-gray-500'}`}>
                {t('battery')} {telemetry.battery.toFixed(0)}%
              </div>
            </div>
          </div>
        </div>
      )}
    </div>
  );

  // ===== Telemetry TAB =====
  const renderTelemetry = () => (
    <div className="grid grid-cols-1 md:grid-cols-2 xl:grid-cols-3 gap-6">
      {/* GPS Status */}
      <div className={`${cardBase} ${cardBg} border-l-4 ${activeDarkMode ? 'border-l-emerald-500' : 'border-l-green-500'}`}>
        <div className="flex items-center justify-between mb-4">
          <h3 className={`text-lg font-bold flex items-center gap-2 ${textClass}`}>
            <Satellite className={`w-5 h-5 ${activeDarkMode ? 'text-emerald-400' : 'text-green-500'}`} />
            {t('gps_status')}
          </h3>
          <span
            className={`px-3 py-1 rounded-full text-sm font-semibold ${
              telemetry.gps === 'RTK Fixed'
                ? activeDarkMode
                  ? 'bg-green-900 bg-opacity-50 text-green-300'
                  : 'bg-green-100 text-green-700'
                : activeDarkMode
                  ? 'bg-red-900 bg-opacity-50 text-red-300'
                  : 'bg-red-100 text-red-700'
            }`}
          >
            {telemetry.gps}
          </span>
        </div>
        <div className="space-y-3 text-sm">
          <div className="flex justify-between items-center">
            <span className={activeDarkMode ? 'text-gray-400' : 'text-gray-500'}>{t('satellites')}</span>
            <span className={`font-bold ${activeDarkMode ? 'text-green-300' : 'text-green-700'}`}>{telemetry.satellites}</span>
          </div>
          <div className="flex justify-between items-center">
            <span className={activeDarkMode ? 'text-gray-400' : 'text-gray-500'}>{t('latitude')}</span>
            <span className={`font-mono text-sm font-bold ${activeDarkMode ? 'text-green-300' : 'text-green-700'}`}>
              {telemetry.lat.toFixed(6)}°
            </span>
          </div>
          <div className="flex justify-between items-center">
            <span className={activeDarkMode ? 'text-gray-400' : 'text-gray-500'}>{t('longitude')}</span>
            <span className={`font-mono text-sm font-bold ${activeDarkMode ? 'text-green-300' : 'text-green-700'}`}>
              {telemetry.lon.toFixed(6)}°
            </span>
          </div>
        </div>
      </div>

      {/* Battery */}
      <div className={`${cardBase} ${cardBg} border-l-4 ${activeDarkMode ? 'border-l-amber-400' : 'border-l-amber-500'}`}>
        <div className="flex items-center justify-between mb-4">
          <h3 className={`text-lg font-bold flex items-center gap-2 ${textClass}`}>
            <Battery className={`w-5 h-5 ${activeDarkMode ? 'text-amber-400' : 'text-amber-500'}`} />
            {t('battery')}
          </h3>
          <span className={`text-2xl font-bold ${activeDarkMode ? 'text-green-300' : 'text-green-700'}`}>
            {telemetry.battery.toFixed(1)}%
          </span>
        </div>
        <div className={`w-full ${activeDarkMode ? 'bg-gray-700' : 'bg-gray-200'} rounded-full h-3 overflow-hidden`}>
          <div
            className={`h-full transition-all duration-500 ${
              telemetry.battery > 50 ? 'bg-green-500' : telemetry.battery > 20 ? 'bg-amber-500' : 'bg-red-500'
            }`}
            style={{ width: `${telemetry.battery}%` }}
          />
        </div>
      </div>

      {/* Flight Data */}
      <div className={`${cardBase} ${cardBg} border-l-4 ${activeDarkMode ? 'border-l-blue-400' : 'border-l-blue-500'}`}>
        <h3 className={`text-lg font-bold flex items-center gap-2 mb-4 ${textClass}`}>
          <Navigation className={`w-5 h-5 ${activeDarkMode ? 'text-blue-400' : 'text-blue-500'}`} />
          {t('flight_data')}
        </h3>
        <div className="space-y-3 text-sm">
          <div className="flex justify-between items-center">
            <span className={activeDarkMode ? 'text-gray-400' : 'text-gray-500'}>{t('altitude')}</span>
            <span className={`font-bold ${activeDarkMode ? 'text-blue-300' : 'text-blue-600'}`}>
              {telemetry.altitude.toFixed(1)} m
            </span>
          </div>
          <div className="flex justify-between items-center">
            <span className={activeDarkMode ? 'text-gray-400' : 'text-gray-500'}>{t('ground_speed')}</span>
            <span className={`font-bold ${activeDarkMode ? 'text-blue-300' : 'text-blue-600'}`}>
              {telemetry.speed.toFixed(1)} m/s
            </span>
          </div>
        </div>
      </div>

      {/* Mission Plan summary */}
      {flightData && (
        <div className={`${cardBase} ${activeDarkMode ? 'bg-gradient-to-br from-emerald-800 to-emerald-900 border-emerald-700' : 'bg-gradient-to-br from-green-600 to-green-700 border-green-500'} text-white md:col-span-2 xl:col-span-3`}>
          <h3 className="text-lg font-bold flex items-center gap-2 mb-4">
            <Plane className="w-5 h-5" />
            {t('mission_plan')}
          </h3>
          <div className="grid grid-cols-2 md:grid-cols-3 gap-4 text-sm">
            <div className="space-y-1">
              <span className={`${activeDarkMode ? 'text-emerald-200' : 'text-green-100'} text-xs`}>{t('farm')}</span>
              <div className="font-bold truncate">{formData.farmName || '—'}</div>
            </div>
            <div className="space-y-1">
              <span className={`${activeDarkMode ? 'text-emerald-200' : 'text-green-100'} text-xs`}>{t('optimal_altitude')}</span>
              <div className="font-bold">{flightData.altitude} m</div>
            </div>
            <div className="space-y-1">
              <span className={`${activeDarkMode ? 'text-emerald-200' : 'text-green-100'} text-xs`}>{t('est_duration')}</span>
              <div className="font-bold">{flightData.duration} {t('min')}</div>
            </div>
            <div className="space-y-1">
              <span className={`${activeDarkMode ? 'text-emerald-200' : 'text-green-100'} text-xs`}>{t('algorithm')}</span>
              <div className="font-bold">{flightData.algorithm}</div>
            </div>
            <div className="space-y-1">
              <span className={`${activeDarkMode ? 'text-emerald-200' : 'text-green-100'} text-xs`}>{t('coverage')}</span>
              <div className="font-bold">{(flightData.coverage / 10000).toFixed(1)} {t('ha')}</div>
            </div>
            <div className="space-y-1">
              <span className={`${activeDarkMode ? 'text-emerald-200' : 'text-green-100'} text-xs`}>{t('passes')}</span>
              <div className="font-bold">{flightData.passes}</div>
            </div>
          </div>
        </div>
      )}
    </div>
  );

  // ===== Flight TAB =====
  const renderFlight = () => {
    const missionWaypoints = flightData?.waypoints || [];
    const missionBounds = getMissionBounds(missionWaypoints);
    const missionPolyline = missionBounds
      ? missionWaypoints
        .map((point) => projectMissionPoint(point, missionBounds))
        .map((point) => `${point.x},${point.y}`)
        .join(' ')
      : '';
    const sampledWaypoints = missionBounds
      ? missionWaypoints.filter((_, index) => {
        const sampleRate = missionWaypoints.length > 40 ? Math.ceil(missionWaypoints.length / 40) : 1;
        return index === 0 || index === missionWaypoints.length - 1 || index % sampleRate === 0;
      })
      : [];
    const uploadedOrigin = connectionStatus.last_uploaded_mission?.origin || null;
    const liveMissionOffset = uploadedOrigin && hasLiveGeolocation
      ? latLonToMissionMeters(telemetry.lat, telemetry.lon, uploadedOrigin)
      : null;
    const liveMissionPoint = missionBounds && liveMissionOffset
      ? projectMissionPoint(liveMissionOffset, missionBounds)
      : null;
    const autoModeEnabled = flightControlsEnabled && Boolean(connectionStatus.last_uploaded_mission);

    return (
      <div className="space-y-6">
        <div className={`${cardBase} ${cardBg}`}>
          <h3 className={`text-lg font-bold flex items-center gap-2 mb-4 ${activeDarkMode ? 'text-emerald-200' : 'text-green-800'}`}>
            <MapPin className={`w-5 h-5 ${activeDarkMode ? 'text-emerald-400' : 'text-green-500'}`} />
            {t('field_map_flight_path')}
          </h3>

          {missionBounds ? (
            <div className="grid grid-cols-1 xl:grid-cols-[minmax(0,1.6fr)_minmax(280px,0.9fr)] gap-4">
              <div className={`${activeDarkMode ? 'bg-slate-950 border-emerald-700' : 'bg-stone-50 border-emerald-200'} border rounded-xl overflow-hidden`}>
                <svg viewBox="0 0 640 320" className="w-full h-80">
                  <defs>
                    <linearGradient id="missionGridBg" x1="0" y1="0" x2="1" y2="1">
                      <stop offset="0%" stopColor={activeDarkMode ? '#052e2b' : '#ecfdf5'} />
                      <stop offset="100%" stopColor={activeDarkMode ? '#111827' : '#fffbeb'} />
                    </linearGradient>
                  </defs>
                  <rect x="0" y="0" width="640" height="320" fill="url(#missionGridBg)" />
                  <rect
                    x="28"
                    y="28"
                    width="584"
                    height="264"
                    rx="16"
                    fill="none"
                    stroke={activeDarkMode ? '#34d399' : '#16a34a'}
                    strokeOpacity="0.4"
                    strokeDasharray="10 10"
                  />
                  <polyline
                    fill="none"
                    stroke={activeDarkMode ? '#f59e0b' : '#ea580c'}
                    strokeWidth="4"
                    strokeLinejoin="round"
                    strokeLinecap="round"
                    points={missionPolyline}
                  />
                  {sampledWaypoints.map((waypoint, index) => {
                    const projected = projectMissionPoint(waypoint, missionBounds);
                    return (
                      <circle
                        key={`${waypoint.x}-${waypoint.y}-${index}`}
                        cx={projected.x}
                        cy={projected.y}
                        r="3.5"
                        fill={activeDarkMode ? '#e2e8f0' : '#1f2937'}
                        opacity="0.9"
                      />
                    );
                  })}
                  {missionWaypoints[0] && (() => {
                    const start = projectMissionPoint(missionWaypoints[0], missionBounds);
                    return (
                      <g>
                        <circle cx={start.x} cy={start.y} r="8" fill="#22c55e" />
                        <text x={start.x + 12} y={start.y - 10} fill={activeDarkMode ? '#bbf7d0' : '#166534'} fontSize="12" fontWeight="700">START</text>
                      </g>
                    );
                  })()}
                  {missionWaypoints.length > 1 && (() => {
                    const end = projectMissionPoint(missionWaypoints[missionWaypoints.length - 1], missionBounds);
                    return (
                      <g>
                        <circle cx={end.x} cy={end.y} r="8" fill="#ef4444" />
                        <text x={end.x + 12} y={end.y - 10} fill={activeDarkMode ? '#fecaca' : '#991b1b'} fontSize="12" fontWeight="700">END</text>
                      </g>
                    );
                  })()}
                  {liveMissionPoint && (
                    <g>
                      <circle cx={liveMissionPoint.x} cy={liveMissionPoint.y} r="10" fill="#38bdf8" opacity="0.25" />
                      <circle cx={liveMissionPoint.x} cy={liveMissionPoint.y} r="5.5" fill="#38bdf8" />
                      <text x={liveMissionPoint.x + 12} y={liveMissionPoint.y + 4} fill={activeDarkMode ? '#bfdbfe' : '#1d4ed8'} fontSize="12" fontWeight="700">LIVE</text>
                    </g>
                  )}
                </svg>
              </div>

              <div className="grid grid-cols-1 sm:grid-cols-2 xl:grid-cols-1 gap-4">
                <div className={`${activeDarkMode ? 'bg-slate-950 border-slate-800' : 'bg-stone-50 border-stone-200'} border rounded-xl p-4`}>
                  <div className={`text-xs ${activeDarkMode ? 'text-gray-400' : 'text-gray-500'}`}>{t('mission_grid_local_coordinates')}</div>
                  <div className={`mt-2 text-2xl font-bold ${textClass}`}>
                    {missionBounds.width.toFixed(0)}m × {missionBounds.height.toFixed(0)}m
                  </div>
                  <div className={`mt-1 text-sm ${activeDarkMode ? 'text-gray-300' : 'text-gray-600'}`}>
                    {flightData.totalWaypoints} {t('waypoints')} · {flightData.estimatedTrees} {t('trees')}
                  </div>
                </div>

                <div className={`${activeDarkMode ? 'bg-slate-950 border-slate-800' : 'bg-stone-50 border-stone-200'} border rounded-xl p-4`}>
                  <div className={`text-xs ${activeDarkMode ? 'text-gray-400' : 'text-gray-500'}`}>{t('controller_profile_label')}</div>
                  <div className={`mt-2 text-sm font-semibold ${textClass}`}>
                    {connectionStatus.autopilot || t('not_ready_label')}
                  </div>
                  <div className={`text-xs mt-1 ${activeDarkMode ? 'text-gray-400' : 'text-gray-500'}`}>
                    {connectionStatus.vehicle_type || t('not_ready_label')}
                  </div>
                  <div className={`text-xs mt-2 ${activeDarkMode ? 'text-gray-400' : 'text-gray-500'}`}>
                    {connectionStatus.supported_modes?.length
                      ? connectionStatus.supported_modes.slice(0, 6).join(' · ')
                      : t('connect_to_visualize')}
                  </div>
                </div>

                <div className={`${activeDarkMode ? 'bg-slate-950 border-slate-800' : 'bg-stone-50 border-stone-200'} border rounded-xl p-4 sm:col-span-2 xl:col-span-1`}>
                  <div className={`text-xs ${activeDarkMode ? 'text-gray-400' : 'text-gray-500'}`}>{t('mission_origin_label')}</div>
                  {uploadedOrigin ? (
                    <>
                      <div className={`mt-2 font-mono text-sm ${textClass}`}>
                        {uploadedOrigin.latitude.toFixed(6)}, {uploadedOrigin.longitude.toFixed(6)}
                      </div>
                      <div className={`text-xs mt-1 ${activeDarkMode ? 'text-gray-400' : 'text-gray-500'}`}>
                        {t('live_aircraft_position')}: {telemetry.lat.toFixed(6)}, {telemetry.lon.toFixed(6)}
                      </div>
                    </>
                  ) : (
                    <div className={`mt-2 text-sm ${activeDarkMode ? 'text-amber-300' : 'text-amber-700'}`}>
                      {t('mission_not_uploaded_hint')}
                    </div>
                  )}
                </div>
              </div>
            </div>
          ) : (
            <div className={`${activeDarkMode ? 'bg-gradient-to-br from-slate-800 to-emerald-900 border-emerald-500' : 'bg-gradient-to-br from-green-50 to-amber-50 border-green-300'} rounded-lg h-80 flex items-center justify-center border-2 border-dashed`}>
              <div className="text-center">
                <MapPin className={`w-16 h-16 ${activeDarkMode ? 'text-emerald-400' : 'text-green-500'} mx-auto mb-4 animate-bounce`} />
                <p className={`${activeDarkMode ? 'text-emerald-200' : 'text-green-700'} font-semibold text-lg`}>
                  {t('map_integration_ready')}
                </p>
                <p className={`${activeDarkMode ? 'text-gray-300' : 'text-gray-500'} text-sm mt-2`}>
                  {t('connect_to_visualize')}
                </p>
              </div>
            </div>
          )}
        </div>

        <div className={`${cardBase} ${cardBg}`}>
          <h3 className={`text-lg font-bold ${activeDarkMode ? 'text-emerald-200' : 'text-green-800'} flex items-center gap-2 mb-4`}>
            <Plane className={`w-5 h-5 ${activeDarkMode ? 'text-emerald-400' : 'text-green-500'}`} />
            {t('flight_controls')}
          </h3>
          <div className={`${flightControlsEnabled ? (activeDarkMode ? 'bg-emerald-900/30 border-emerald-700 text-emerald-100' : 'bg-emerald-50 border-emerald-200 text-emerald-800') : (activeDarkMode ? 'bg-amber-900/30 border-amber-700 text-amber-100' : 'bg-amber-50 border-amber-200 text-amber-800')} border rounded-lg p-3 text-sm flex items-start gap-2 mb-4`}>
            <AlertCircle className="w-4 h-4 mt-0.5 flex-shrink-0" />
            <div>
              <div className="font-semibold">
                {flightControlsEnabled ? t('flight_controls_unlocked') : t('flight_controls_locked')}
              </div>
              <div className="text-xs mt-1">
                {flightControlStatusText}
                {!flightData ? ` ${t('mission_plan_required_for_takeoff')}` : ''}
              </div>
              {connectionStatus.last_uploaded_mission?.uploaded_at && (
                <div className="text-xs mt-2">
                  {t('mission_uploaded_feedback')} {new Date(connectionStatus.last_uploaded_mission.uploaded_at).toLocaleTimeString()}
                </div>
              )}
            </div>
          </div>

          {flightActionFeedback && (
            <div className={`${activeDarkMode ? 'bg-slate-950 border-slate-800 text-slate-200' : 'bg-slate-50 border-slate-200 text-slate-700'} border rounded-lg p-3 text-sm mb-4`}>
              {flightActionFeedback}
            </div>
          )}

          <div className="flex flex-wrap gap-4">
            <button
              onClick={handleArm}
              disabled={!flightControlsEnabled}
              className={`px-4 py-2 rounded-lg text-sm font-semibold ${activeDarkMode ? 'bg-emerald-600 hover:bg-emerald-700 disabled:bg-gray-700 disabled:text-gray-500' : 'bg-emerald-600 hover:bg-emerald-700 disabled:bg-gray-300 disabled:text-gray-500'} text-white transition-all`}
            >
              {t('arm')}
            </button>
            <button
              onClick={handleTakeoff}
              disabled={!takeoffEnabled}
              className={`px-4 py-2 rounded-lg text-sm font-semibold ${activeDarkMode ? 'bg-blue-600 hover:bg-blue-700 disabled:bg-gray-700 disabled:text-gray-500' : 'bg-blue-600 hover:bg-blue-700 disabled:bg-gray-300 disabled:text-gray-500'} text-white transition-all`}
            >
              {t('takeoff')}
            </button>
            <button
              onClick={handleAutoMode}
              disabled={!autoModeEnabled}
              className={`px-4 py-2 rounded-lg text-sm font-semibold ${activeDarkMode ? 'bg-cyan-600 hover:bg-cyan-700 disabled:bg-gray-700 disabled:text-gray-500' : 'bg-cyan-600 hover:bg-cyan-700 disabled:bg-gray-300 disabled:text-gray-500'} text-white transition-all`}
            >
              {t('auto_mode')}
            </button>
            <button
              onClick={handleLand}
              disabled={!flightControlsEnabled}
              className={`px-4 py-2 rounded-lg text-sm font-semibold ${activeDarkMode ? 'bg-red-600 hover:bg-red-700 disabled:bg-gray-700 disabled:text-gray-500' : 'bg-red-600 hover:bg-red-700 disabled:bg-gray-300 disabled:text-gray-500'} text-white transition-all`}
            >
              {t('land')}
            </button>
            <button
              onClick={handleRTL}
              disabled={!flightControlsEnabled}
              className={`px-4 py-2 rounded-lg text-sm font-semibold ${activeDarkMode ? 'bg-amber-500 hover:bg-amber-600 disabled:bg-gray-700 disabled:text-gray-500' : 'bg-amber-500 hover:bg-amber-600 disabled:bg-gray-300 disabled:text-gray-500'} text-white transition-all`}
            >
              {t('rtl')}
            </button>
          </div>
        </div>

        <div className={`${cardBase} ${cardBg}`}>
          <h3 className={`text-lg font-bold ${activeDarkMode ? 'text-emerald-200' : 'text-green-800'} flex items-center gap-2 mb-4`}>
            <Navigation className={`w-5 h-5 ${activeDarkMode ? 'text-emerald-400' : 'text-green-500'}`} />
            {t('smart_navigation')}
          </h3>
          <div className={`${activeDarkMode ? 'bg-slate-950 border-slate-800' : 'bg-stone-50 border-stone-200'} border rounded-xl p-4`}>
            <div className="grid grid-cols-1 md:grid-cols-[180px_1fr_1fr_1fr] gap-3">
              <label className="text-sm">
                <span className={`block mb-1 ${activeDarkMode ? 'text-gray-300' : 'text-gray-600'}`}>
                  {t('smart_nav_frame')}
                </span>
                <select
                  value={smartNavCommand.frame}
                  onChange={(event) => setSmartNavCommand((current) => ({ ...current, frame: event.target.value }))}
                  className={`${activeDarkMode ? 'bg-slate-900 border-slate-700 text-white' : 'bg-white border-stone-300 text-gray-800'} w-full rounded-lg border px-3 py-2`}
                >
                  <option value="body">{t('smart_nav_body_frame')}</option>
                  <option value="offset">{t('smart_nav_offset_frame')}</option>
                </select>
              </label>

              {smartNavCommand.frame === 'body' ? (
                <>
                  <label className="text-sm">
                    <span className={`block mb-1 ${activeDarkMode ? 'text-gray-300' : 'text-gray-600'}`}>{t('smart_nav_forward_m')}</span>
                    <input
                      value={smartNavCommand.forward}
                      onChange={(event) => setSmartNavCommand((current) => ({ ...current, forward: event.target.value }))}
                      type="number"
                      className={`${activeDarkMode ? 'bg-slate-900 border-slate-700 text-white' : 'bg-white border-stone-300 text-gray-800'} w-full rounded-lg border px-3 py-2`}
                    />
                  </label>
                  <label className="text-sm">
                    <span className={`block mb-1 ${activeDarkMode ? 'text-gray-300' : 'text-gray-600'}`}>{t('smart_nav_right_m')}</span>
                    <input
                      value={smartNavCommand.right}
                      onChange={(event) => setSmartNavCommand((current) => ({ ...current, right: event.target.value }))}
                      type="number"
                      className={`${activeDarkMode ? 'bg-slate-900 border-slate-700 text-white' : 'bg-white border-stone-300 text-gray-800'} w-full rounded-lg border px-3 py-2`}
                    />
                  </label>
                </>
              ) : (
                <>
                  <label className="text-sm">
                    <span className={`block mb-1 ${activeDarkMode ? 'text-gray-300' : 'text-gray-600'}`}>{t('smart_nav_north_m')}</span>
                    <input
                      value={smartNavCommand.north}
                      onChange={(event) => setSmartNavCommand((current) => ({ ...current, north: event.target.value }))}
                      type="number"
                      className={`${activeDarkMode ? 'bg-slate-900 border-slate-700 text-white' : 'bg-white border-stone-300 text-gray-800'} w-full rounded-lg border px-3 py-2`}
                    />
                  </label>
                  <label className="text-sm">
                    <span className={`block mb-1 ${activeDarkMode ? 'text-gray-300' : 'text-gray-600'}`}>{t('smart_nav_east_m')}</span>
                    <input
                      value={smartNavCommand.east}
                      onChange={(event) => setSmartNavCommand((current) => ({ ...current, east: event.target.value }))}
                      type="number"
                      className={`${activeDarkMode ? 'bg-slate-900 border-slate-700 text-white' : 'bg-white border-stone-300 text-gray-800'} w-full rounded-lg border px-3 py-2`}
                    />
                  </label>
                </>
              )}

              <label className="text-sm">
                <span className={`block mb-1 ${activeDarkMode ? 'text-gray-300' : 'text-gray-600'}`}>{t('smart_nav_altitude_m')}</span>
                <input
                  value={smartNavCommand.altitude}
                  onChange={(event) => setSmartNavCommand((current) => ({ ...current, altitude: event.target.value }))}
                  type="number"
                  placeholder={t('smart_nav_hold_altitude')}
                  className={`${activeDarkMode ? 'bg-slate-900 border-slate-700 text-white placeholder:text-gray-500' : 'bg-white border-stone-300 text-gray-800 placeholder:text-gray-400'} w-full rounded-lg border px-3 py-2`}
                />
              </label>
            </div>

            <div className="mt-4 flex flex-col md:flex-row md:items-end gap-3">
              <label className="text-sm md:w-48">
                <span className={`block mb-1 ${activeDarkMode ? 'text-gray-300' : 'text-gray-600'}`}>{t('smart_nav_safety_radius')}</span>
                <input
                  value={smartNavCommand.maxDistance}
                  onChange={(event) => setSmartNavCommand((current) => ({ ...current, maxDistance: event.target.value }))}
                  type="number"
                  className={`${activeDarkMode ? 'bg-slate-900 border-slate-700 text-white' : 'bg-white border-stone-300 text-gray-800'} w-full rounded-lg border px-3 py-2`}
                />
              </label>
              <button
                onClick={() => handleSmartNavigate(false)}
                disabled={!flightControlsEnabled || isSmartNavigating}
                className={`px-4 py-2 rounded-lg text-sm font-semibold ${activeDarkMode ? 'bg-slate-700 hover:bg-slate-600 disabled:bg-gray-700 disabled:text-gray-500' : 'bg-slate-700 hover:bg-slate-800 disabled:bg-gray-300 disabled:text-gray-500'} text-white transition-all`}
              >
                {isSmartNavigating ? t('loading') : t('smart_nav_preview')}
              </button>
              <button
                onClick={() => handleSmartNavigate(true)}
                disabled={!flightControlsEnabled || isSmartNavigating}
                className={`px-4 py-2 rounded-lg text-sm font-semibold ${activeDarkMode ? 'bg-indigo-600 hover:bg-indigo-700 disabled:bg-gray-700 disabled:text-gray-500' : 'bg-indigo-600 hover:bg-indigo-700 disabled:bg-gray-300 disabled:text-gray-500'} text-white transition-all`}
              >
                {t('smart_nav_execute')}
              </button>
            </div>

            {smartNavPreview && (
              <div className={`${activeDarkMode ? 'bg-emerald-900/20 border-emerald-800 text-emerald-100' : 'bg-emerald-50 border-emerald-200 text-emerald-900'} border rounded-lg mt-4 p-3 text-sm`}>
                {t('smart_nav_target')}: {smartNavPreview.target.latitude.toFixed(6)}, {smartNavPreview.target.longitude.toFixed(6)} · {smartNavPreview.target.altitude.toFixed(1)}m · {smartNavPreview.offset.distance_m}m
              </div>
            )}
          </div>
        </div>

        {flightData && (
          <div className={`${cardBase} ${cardBg}`}>
            <h3 className={`text-lg font-bold ${activeDarkMode ? 'text-emerald-200' : 'text-green-800'} flex items-center gap-2 mb-4`}>
              <TrendingUp className={`w-5 h-5 ${activeDarkMode ? 'text-emerald-400' : 'text-green-500'}`} />
              {t('recommended_flight_strategy')}
            </h3>
            <div className={`${activeDarkMode ? 'bg-gradient-to-r from-slate-800 to-emerald-900' : 'bg-gradient-to-r from-green-50 to-amber-50'} rounded-lg p-6`}>
              <div className="flex flex-col md:flex-row items-start gap-4">
                <CheckCircle2 className={`w-8 h-8 ${activeDarkMode ? 'text-emerald-400' : 'text-green-600'} flex-shrink-0 mt-1`} />
                <div>
                  <h4 className={`text-xl font-bold ${activeDarkMode ? 'text-emerald-200' : 'text-green-800'} mb-2`}>
                    {flightData.algorithm} {t('pattern')}
                  </h4>
                  <p className={`${activeDarkMode ? 'text-gray-200' : 'text-gray-700'} mb-4 text-sm`}>
                    {t('based_on_farm_size')} {formData.hectares || '—'} {t('hectares')} {t('and')}{' '}
                    {formData.terrainType} {t('terrain')}, {t('algorithm_provides')} {flightData.passes} {t('flight_passes')}.
                  </p>
                  <div className="grid grid-cols-1 sm:grid-cols-4 gap-4">
                    <div className={`${activeDarkMode ? 'bg-slate-900 border border-gray-700' : 'bg-white/80'} rounded-lg p-3 text-center`}>
                      <div className={`text-2xl font-bold ${activeDarkMode ? 'text-emerald-300' : 'text-green-600'}`}>
                        {flightData.altitude}m
                      </div>
                      <div className={`text-xs ${activeDarkMode ? 'text-gray-300' : 'text-gray-600'}`}>{t('flight_height')}</div>
                    </div>
                    <div className={`${activeDarkMode ? 'bg-slate-900 border border-gray-700' : 'bg-white/80'} rounded-lg p-3 text-center`}>
                      <div className={`text-2xl font-bold ${activeDarkMode ? 'text-amber-400' : 'text-amber-600'}`}>{flightData.duration}{t('min')}</div>
                      <div className={`text-xs ${activeDarkMode ? 'text-gray-300' : 'text-gray-600'}`}>{t('flight_time')}</div>
                    </div>
                    <div className={`${activeDarkMode ? 'bg-slate-900 border border-gray-700' : 'bg-white/80'} rounded-lg p-3 text-center`}>
                      <div className={`text-2xl font-bold ${activeDarkMode ? 'text-blue-400' : 'text-blue-600'}`}>
                        {Math.max(1, Math.ceil((flightData.batteryNeeded || 0) / 100))}
                      </div>
                      <div className={`text-xs ${activeDarkMode ? 'text-gray-300' : 'text-gray-600'}`}>{t('batteries_needed')}</div>
                    </div>
                    <div className={`${activeDarkMode ? 'bg-slate-900 border border-gray-700' : 'bg-white/80'} rounded-lg p-3 text-center`}>
                      <div className={`text-2xl font-bold ${activeDarkMode ? 'text-violet-300' : 'text-violet-700'}`}>
                        {flightData.totalWaypoints}
                      </div>
                      <div className={`text-xs ${activeDarkMode ? 'text-gray-300' : 'text-gray-600'}`}>{t('waypoints')}</div>
                    </div>
                  </div>
                </div>
              </div>
            </div>
          </div>
        )}

        {!flightData && (
          <p className={`text-sm ${activeDarkMode ? 'text-gray-300' : 'text-gray-500'}`}>
            {t('configure_mission_to_see_strategy')}
          </p>
        )}
      </div>
    );
  };

  // ===== Analysis TAB =====
  const renderAnalysis = () => {
    const total = yoloStats.total_processed || 0;
    const healthy = yoloStats.healthy_count || 0;
    const defective = yoloStats.defective_count || 0;
    const healthScore = healthOverview.score;
    const engineLabel = analysisDetails.customModelActive
      ? t('custom_crop_model')
      : analysisDetails.engine === 'cv_region_fallback'
        ? t('cv_stress_engine')
        : t('generic_detector_disabled');
    const qualityTone = (analysisDetails.qualityScore ?? 0) >= 70
      ? (activeDarkMode ? 'text-emerald-300' : 'text-emerald-700')
      : (activeDarkMode ? 'text-amber-300' : 'text-amber-700');

    return (
      <div className="space-y-6">
        <div className={`${cardBase} ${cardBg}`}>
          <h3 className={`text-lg font-bold ${activeDarkMode ? 'text-emerald-200' : 'text-green-800'} flex items-center gap-2 mb-4`}>
            <Leaf className={`w-5 h-5 ${activeDarkMode ? 'text-emerald-400' : 'text-green-500'}`} />
            {t('tree_health_analysis')}
          </h3>
          <div className="grid grid-cols-1 sm:grid-cols-3 gap-4">
            <div className={`${activeDarkMode ? 'bg-emerald-900 bg-opacity-40 border-emerald-600' : 'bg-green-50 border-green-200'} rounded-lg p-4 text-center border-2`}>
              <div className={`text-3xl font-bold ${activeDarkMode ? 'text-emerald-300' : 'text-green-600'}`}>{healthy}</div>
              <div className={`text-sm ${activeDarkMode ? 'text-emerald-200' : 'text-green-700'} mt-1`}>{t('healthy')}</div>
            </div>
            <div className={`${activeDarkMode ? 'bg-amber-900 bg-opacity-40 border-amber-500' : 'bg-amber-50 border-amber-200'} rounded-lg p-4 text-center border-2`}>
              <div className={`text-3xl font-bold ${activeDarkMode ? 'text-amber-400' : 'text-amber-600'}`}>{defective}</div>
              <div className={`text-sm ${activeDarkMode ? 'text-amber-200' : 'text-amber-700'} mt-1`}>
                {t('defective_stressed')}
              </div>
            </div>
            <div className={`${activeDarkMode ? 'bg-slate-800 border-slate-600' : 'bg-slate-50 border-slate-200'} rounded-lg p-4 text-center border-2`}>
              <div className={`text-3xl font-bold ${activeDarkMode ? 'text-slate-100' : 'text-slate-700'}`}>{total}</div>
              <div className={`text-sm ${activeDarkMode ? 'text-slate-200' : 'text-slate-700'} mt-1`}>{t('total_detections')}</div>
            </div>
          </div>

          <div className="mt-6 grid grid-cols-1 md:grid-cols-2 gap-4">
            <div className={`${activeDarkMode ? 'bg-emerald-900 bg-opacity-30 border-emerald-700' : 'bg-emerald-50 border-emerald-200'} rounded-lg p-4 border`}>
              <div className={`text-xs ${activeDarkMode ? 'text-emerald-200' : 'text-emerald-700'} mb-1`}>
                {t('overall_health_score')}
              </div>
              <div className="flex items-baseline gap-2">
                <span className={`text-3xl font-bold ${activeDarkMode ? 'text-emerald-200' : 'text-emerald-700'}`}>
                  {healthScore != null ? healthScore.toFixed(1) : '—'}
                </span>
                <span className={`text-sm ${activeDarkMode ? 'text-emerald-100' : 'text-emerald-800'}`}>/ 100</span>
              </div>
              <div className={`text-sm mt-2 ${activeDarkMode ? 'text-emerald-100' : 'text-emerald-800'}`}>
                {t('status')}: <span className="font-semibold">{healthOverview.status}</span>
              </div>
            </div>

            <div className={`${activeDarkMode ? 'bg-slate-900 border-slate-700' : 'bg-slate-50 border-slate-200'} rounded-lg p-4 border`}>
              <div className="grid grid-cols-1 sm:grid-cols-2 gap-4 text-sm">
                <div>
                  <div className={`${activeDarkMode ? 'text-gray-400' : 'text-gray-500'} text-xs`}>
                    {t('analysis_confidence_label')}
                  </div>
                  <div className={`text-2xl font-bold ${textClass}`}>
                    {analysisDetails.confidence != null ? `${analysisDetails.confidence.toFixed(1)}%` : '—'}
                  </div>
                </div>
                <div>
                  <div className={`${activeDarkMode ? 'text-gray-400' : 'text-gray-500'} text-xs`}>
                    {t('analysis_quality_label')}
                  </div>
                  <div className={`text-2xl font-bold ${qualityTone}`}>
                    {analysisDetails.qualityScore != null ? `${analysisDetails.qualityScore.toFixed(1)}/100` : '—'}
                  </div>
                </div>
                <div>
                  <div className={`${activeDarkMode ? 'text-gray-400' : 'text-gray-500'} text-xs`}>
                    {t('inference_engine')}
                  </div>
                  <div className={`font-semibold ${textClass}`}>{engineLabel}</div>
                </div>
                <div>
                  <div className={`${activeDarkMode ? 'text-gray-400' : 'text-gray-500'} text-xs`}>
                    {t('hotspot_count')}
                  </div>
                  <div className={`font-semibold ${textClass}`}>{analysisDetails.hotspots}</div>
                </div>
                <div>
                  <div className={`${activeDarkMode ? 'text-gray-400' : 'text-gray-500'} text-xs`}>
                    {t('canopy_density_label')}
                  </div>
                  <div className={`font-semibold ${textClass}`}>
                    {analysisDetails.canopyDensity != null ? `${analysisDetails.canopyDensity.toFixed(1)}%` : '—'}
                  </div>
                </div>
                <div>
                  <div className={`${activeDarkMode ? 'text-gray-400' : 'text-gray-500'} text-xs`}>
                    {t('total_detections')}
                  </div>
                  <div className={`font-semibold ${textClass}`}>{analysisDetails.detectionsConsidered}</div>
                </div>
              </div>
              <p className={`mt-4 text-sm ${activeDarkMode ? 'text-gray-300' : 'text-gray-600'}`}>
                {t('health_panel_description')}
              </p>
              <p className={`mt-2 text-xs ${activeDarkMode ? 'text-gray-400' : 'text-gray-500'}`}>
                {t('for_live_data_turn_camera_on')} <strong>{t('camera')}</strong> {t('tab_for_live_processing')}.
              </p>
            </div>
          </div>
        </div>

        <div className={`${cardBase} ${cardBg}`}>
          <h3 className={`text-lg font-bold flex items-center gap-2 mb-2 ${textClass}`}>
            <TrendingUp className={`w-5 h-5 ${activeDarkMode ? 'text-emerald-400' : 'text-emerald-500'}`} />
            {t('yield_health_insights')}
          </h3>
          <div className="grid grid-cols-1 lg:grid-cols-2 gap-4">
            <div>
              <p className={`text-sm ${activeDarkMode ? 'text-gray-300' : 'text-gray-600'}`}>
                {t('future_area_description')}
              </p>
            </div>
            <div className={`${activeDarkMode ? 'bg-slate-900 border-slate-700' : 'bg-slate-50 border-slate-200'} border rounded-lg p-4`}>
              <div className={`text-xs mb-2 ${activeDarkMode ? 'text-gray-400' : 'text-gray-500'}`}>
                {t('quality_issues')}
              </div>
              {analysisDetails.issues.length > 0 ? (
                <div className="flex flex-wrap gap-2">
                  {analysisDetails.issues.map((issue) => (
                    <span
                      key={issue}
                      className={`px-2 py-1 rounded-full text-xs ${
                        activeDarkMode
                          ? 'bg-amber-900/40 text-amber-200 border border-amber-700'
                          : 'bg-amber-50 text-amber-700 border border-amber-200'
                      }`}
                    >
                      {formatQualityIssue(issue, t)}
                    </span>
                  ))}
                </div>
              ) : (
                <div className={`text-sm ${activeDarkMode ? 'text-emerald-300' : 'text-emerald-700'}`}>
                  {t('no_major_frame_issues')}
                </div>
              )}
            </div>
          </div>
        </div>
      </div>
    );
  };

  // ===== Camera TAB =====
  const renderCamera = () => (
    <div className="space-y-6">
      <div className={`${cardBase} ${cardBg}`}>
        <div className="flex items-center justify-between mb-4">
          <h3 className={`text-lg font-bold flex items-center gap-2 ${textClass}`}>
            <Camera className={`w-5 h-5 ${activeDarkMode ? 'text-emerald-400' : 'text-green-500'}`} />
            {t('live_drone_camera')}
          </h3>
          <span
            className={`px-3 py-1 rounded-full text-xs font-semibold ${
              isCameraOn
                ? activeDarkMode
                  ? 'bg-green-900 bg-opacity-50 text-green-300'
                  : 'bg-green-100 text-green-700'
                : activeDarkMode
                  ? 'bg-gray-700 text-gray-300'
                  : 'bg-gray-200 text-gray-600'
            }`}
          >
            {isCameraOn ? t('streaming') : t('idle')}
          </span>
        </div>

        <p className={`text-sm ${activeDarkMode ? 'text-gray-300' : 'text-gray-600'} mb-4`}>
          {t('camera_description')}
          (<code className="mx-1">/api/camera/stream</code>) {t('while_yolo_cv_run')}.
        </p>

        <div className="mb-4">
          <label className={`block ${activeDarkMode ? 'text-emerald-200' : 'text-green-700'} font-semibold mb-2`}>
            {t('camera_source_label')}
          </label>
          <input
            type="text"
            value={cameraSource}
            onChange={(e) => setCameraSource(e.target.value)}
            className={`w-full px-4 py-3 border-2 ${activeDarkMode ? 'border-gray-600 bg-gray-700 text-white focus:border-emerald-500' : 'border-green-200 bg-white focus:border-green-500'} rounded-lg focus:outline-none`}
            placeholder={t('camera_source_placeholder')}
            disabled={isCameraOn}
          />
        </div>

        <div className="flex flex-wrap gap-4 mb-4">
          <button
            type="button"
            onClick={startCamera}
            className={`px-5 py-2 rounded-lg text-sm font-semibold ${activeDarkMode ? 'bg-emerald-600 hover:bg-emerald-700' : 'bg-green-600 hover:bg-green-700'} text-white transition-all disabled:opacity-50`}
            disabled={isCameraOn}
          >
            {t('start_drone_camera')}
          </button>
          <button
            type="button"
            onClick={stopCamera}
            className={`px-5 py-2 rounded-lg text-sm font-semibold border ${activeDarkMode ? 'border-red-500 text-red-400 hover:bg-red-900 hover:bg-opacity-30' : 'border-red-500 text-red-600 hover:bg-red-50'} transition-all disabled:opacity-50`}
            disabled={!isCameraOn}
          >
            {t('stop_camera')}
          </button>
          <button
            type="button"
            onClick={handleCaptureLiveFrame}
            className={`px-5 py-2 rounded-lg text-sm font-semibold ${activeDarkMode ? 'bg-blue-600 hover:bg-blue-700 disabled:bg-gray-700 disabled:text-gray-500' : 'bg-blue-600 hover:bg-blue-700 disabled:bg-gray-200 disabled:text-gray-500'} text-white transition-all`}
            disabled={!canCaptureLiveFrame}
          >
            {isCapturingFrame ? t('capturing_frame') : t('capture_live_frame')}
          </button>
        </div>

        <div className={`${canCaptureLiveFrame ? (activeDarkMode ? 'bg-emerald-900/30 border-emerald-700 text-emerald-100' : 'bg-emerald-50 border-emerald-200 text-emerald-800') : (activeDarkMode ? 'bg-amber-900/30 border-amber-700 text-amber-100' : 'bg-amber-50 border-amber-200 text-amber-800')} border rounded-lg p-4 text-sm mb-4`}>
          <div className="font-semibold">{t('live_capture_status')}</div>
          <div className="mt-1 text-xs">{liveCaptureStatusText}</div>
          <div className="mt-3 grid grid-cols-1 md:grid-cols-2 gap-3 text-xs">
            <div>
              {t('mission_session_label')}: {activeMissionSessionId ? (
                <span className="font-mono">{activeMissionSessionId}</span>
              ) : t('not_ready_label')}
            </div>
            <div>
              {t('telemetry_label')}: {connectionStatus.telemetry_fresh ? t('telemetry_live') : t('telemetry_stale')}
            </div>
            <div>
              GPS: {telemetry.lat.toFixed(6)}, {telemetry.lon.toFixed(6)}
            </div>
            <div>
              {t('camera_mode_label')}: {cameraStatus.mode || 'both'}
            </div>
            <div>
              {t('camera_source_label')}: {cameraStatus.source ?? cameraSource}
            </div>
          </div>
        </div>

        {captureFeedback && (
          <div className={`${activeDarkMode ? 'bg-slate-900 border-slate-700 text-slate-200' : 'bg-slate-50 border-slate-200 text-slate-700'} border rounded-lg p-3 text-sm mb-4`}>
            {captureFeedback}
          </div>
        )}

        {cameraError && (
          <div className="mb-4 text-sm text-red-500 flex items-center gap-2">
            <AlertCircle className="w-4 h-4" />
            <span>{cameraError}</span>
          </div>
        )}

        {lastCaptureResult && (
          <div className={`${activeDarkMode ? 'bg-slate-900 border-slate-700' : 'bg-slate-50 border-slate-200'} border rounded-xl p-4 mb-4`}>
            <div className={`text-sm font-semibold ${textClass}`}>{t('last_live_capture')}</div>
            <div className="grid grid-cols-2 md:grid-cols-4 gap-3 mt-3 text-sm">
              <div>
                <div className={`${activeDarkMode ? 'text-gray-400' : 'text-gray-500'} text-xs`}>{t('capture_file_label')}</div>
                <div className={`font-medium ${textClass}`}>{lastCaptureResult.capture_filename}</div>
              </div>
              <div>
                <div className={`${activeDarkMode ? 'text-gray-400' : 'text-gray-500'} text-xs`}>
                  {lastCaptureResult.visible_canopy_candidates == null ? t('trees_found_label') : 'Canopy candidates'}
                </div>
                <div className={`font-medium ${textClass}`}>{lastCaptureResult.visible_canopy_candidates ?? lastCaptureResult.trees_found}</div>
              </div>
              <div>
                <div className={`${activeDarkMode ? 'text-gray-400' : 'text-gray-500'} text-xs`}>
                  {lastCaptureResult.total_canopy_candidates == null ? t('total_trees') : 'Canopy candidates across captures'}
                </div>
                <div className={`font-medium ${textClass}`}>{lastCaptureResult.total_canopy_candidates ?? lastCaptureResult.total_trees_so_far}</div>
              </div>
              <div>
                <div className={`${activeDarkMode ? 'text-gray-400' : 'text-gray-500'} text-xs`}>{t('images')}</div>
                <div className={`font-medium ${textClass}`}>{lastCaptureResult.processed_images}</div>
              </div>
            </div>
            {lastCaptureResult.analysis_summary && (
              <div className="grid grid-cols-1 md:grid-cols-3 gap-3 mt-4 text-sm">
                <div>
                  <div className={`${activeDarkMode ? 'text-gray-400' : 'text-gray-500'} text-xs`}>{t('overall_health_score')}</div>
                  <div className={`font-medium ${textClass}`}>
                    {typeof lastCaptureResult.analysis_summary.health_score === 'number'
                      ? lastCaptureResult.analysis_summary.health_score.toFixed(1)
                      : '—'}
                  </div>
                </div>
                <div>
                  <div className={`${activeDarkMode ? 'text-gray-400' : 'text-gray-500'} text-xs`}>{t('analysis_confidence_label')}</div>
                  <div className={`font-medium ${textClass}`}>
                    {typeof lastCaptureResult.analysis_summary.analysis_confidence === 'number'
                      ? `${lastCaptureResult.analysis_summary.analysis_confidence.toFixed(1)}%`
                      : '—'}
                  </div>
                </div>
                <div>
                  <div className={`${activeDarkMode ? 'text-gray-400' : 'text-gray-500'} text-xs`}>{t('analysis_quality_label')}</div>
                  <div className={`font-medium ${textClass}`}>
                    {typeof lastCaptureResult.analysis_summary.quality_score === 'number'
                      ? `${lastCaptureResult.analysis_summary.quality_score.toFixed(1)}/100`
                      : '—'}
                  </div>
                </div>
              </div>
            )}
          </div>
        )}

        <div className={`rounded-xl overflow-hidden border ${activeDarkMode ? 'border-emerald-600 bg-black' : 'border-green-300 bg-black/80'} flex items-center justify-center h-80`}>
          {isCameraOn ? (
            <img
              src={imageAPI.getStreamURL()}
              alt={t('drone_camera_stream')}
              className="w-full h-full object-contain bg-black"
            />
          ) : (
            <div className={`${activeDarkMode ? 'text-gray-400' : 'text-gray-500'} text-sm`}>
              {t('camera_off_message')} <strong>{t('start_drone_camera')}</strong> {t('to_begin_streaming')}.
            </div>
          )}
        </div>
      </div>
    </div>
  );

  return (
    <div className={`min-h-screen p-6 animate-fade-in ${rootBg}`}>
      {/* Header */}
      <header className={`${activeDarkMode ? 'bg-gradient-to-r from-emerald-800 to-emerald-700' : 'bg-gradient-to-r from-green-700 to-green-600'} rounded-2xl shadow-2xl p-6 mb-6 animate-slide-down`}>
        <div className="flex items-center justify-between">
          <div className="flex items-center gap-4">
            <div className={`${activeDarkMode ? 'bg-emerald-900/50' : 'bg-amber-100/90'} p-3 rounded-xl`}>
              <Sprout className={`w-8 h-8 ${activeDarkMode ? 'text-emerald-300' : 'text-green-700'}`} />
            </div>
            <div>
              <h1 className="text-3xl font-bold text-white">{t('droneControl')}</h1>
              <p className={`${activeDarkMode ? 'text-emerald-100' : 'text-green-100'} text-sm`}>{t('precision_agriculture_drone_system')}</p>
            </div>
          </div>
          <div className="flex items-center gap-4">
            {/* Link status */}
            <div role="status" className={`flex items-center gap-2 px-4 py-2 rounded-lg ${linkBadgeColor}`}>
              <Radio className="w-5 h-5" />
              <span className="font-semibold">{linkLabel}</span>
            </div>
          </div>
        </div>
      </header>

      {/* Layout: Sidebar + Content */}
      <div className="flex flex-col lg:flex-row gap-6">
        {/* Sidebar */}
        <aside className={`${cardBase} ${cardBg} lg:w-60 flex-shrink-0 h-fit`}>
          <h3 className={`text-sm font-semibold mb-3 ${activeDarkMode ? 'text-gray-300' : 'text-gray-500'}`}>{t('dashboard')}</h3>
          <div className="space-y-2">
            <button className={navItemClasses('mission')} onClick={() => setActiveTab('mission')}>
              <Settings className="w-4 h-4" />
              {t('mission_config')}
            </button>
            <button className={navItemClasses('telemetry')} onClick={() => setActiveTab('telemetry')}>
              <Satellite className="w-4 h-4" />
              {t('telemetry')}
            </button>
            <button className={navItemClasses('flight')} onClick={() => setActiveTab('flight')}>
              <Plane className="w-4 h-4" />
              {t('flight_and_map')}
            </button>
            <button className={navItemClasses('analysis')} onClick={() => setActiveTab('analysis')}>
              <Leaf className="w-4 h-4" />
              {t('analysis_yolo')}
            </button>
            <button className={navItemClasses('camera')} onClick={() => setActiveTab('camera')}>
              <Camera className="w-4 h-4" />
              {t('camera')}
            </button>
          </div>
        </aside>

        {/* Main Content */}
        <main className="flex-1 space-y-6">
          {activeTab === 'mission' && renderMissionConfig()}
          {activeTab === 'telemetry' && renderTelemetry()}
          {activeTab === 'flight' && renderFlight()}
          {activeTab === 'analysis' && renderAnalysis()}
          {activeTab === 'camera' && renderCamera()}
        </main>
      </div>

      <style>{`
        @keyframes fade-in {
          from {
            opacity: 0;
          }
          to {
            opacity: 1;
          }
        }
        @keyframes slide-down {
          from {
            transform: translateY(-20px);
            opacity: 0;
          }
          to {
            transform: translateY(0);
            opacity: 1;
          }
        }
        @keyframes slide-right {
          from {
            transform: translateX(-20px);
            opacity: 0;
          }
          to {
            transform: translateX(0);
            opacity: 1;
          }
        }
        @keyframes slide-left {
          from {
            transform: translateX(20px);
            opacity: 0;
          }
          to {
            transform: translateX(0);
            opacity: 1;
          }
        }
        @keyframes scale-in {
          from {
            transform: scale(0.9);
            opacity: 0;
          }
          to {
            transform: scale(1);
            opacity: 1;
          }
        }
        .animate-fade-in {
          animation: fade-in 0.5s ease-out;
        }
        .animate-slide-down {
          animation: slide-down 0.6s ease-out;
        }
        .animate-slide-right {
          animation: slide-right 0.6s ease-out;
        }
        .animate-slide-left {
          animation: slide-left 0.6s ease-out;
        }
        .animate-scale-in {
          animation: scale-in 0.4s ease-out;
        }
      `}</style>
    </div>
  );
};

export default AgriculturalDroneDashboard;
