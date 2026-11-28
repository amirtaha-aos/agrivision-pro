import React, { useCallback, useEffect, useRef, useState } from 'react';
import {
  AlertCircle,
  Compass,
  Crosshair,
  Globe2,
  LocateFixed,
  Loader2,
  Plane,
  Radar,
  Satellite,
  Search,
  Wifi,
  WifiOff
} from 'lucide-react';
import MapOperationTools from './MapOperationTools';
import MissionWeather from './MissionWeather';
import { readSavedBoundary } from './farmBoundary';
import { missionCenter } from './weatherForecast';
import { API_CONFIG } from './api/config';

const CESIUM_VERSION = '1.121.1';
const CESIUM_BASE_URL = `https://cdn.jsdelivr.net/npm/cesium@${CESIUM_VERSION}/Build/Cesium/`;
const DEFAULT_LOCATION = {
  lat: 35.6892,
  lon: 51.389,
  altitude: 1600,
  label: 'Tehran, Iran'
};
const VALID_COORDINATE_EPSILON = 0.000001;

const loadCesium = () => {
  if (window.Cesium) {
    return Promise.resolve(window.Cesium);
  }

  window.CESIUM_BASE_URL = CESIUM_BASE_URL;

  const existingLink = document.querySelector('link[data-cesium-widgets="true"]');
  if (!existingLink) {
    const link = document.createElement('link');
    link.rel = 'stylesheet';
    link.href = `${CESIUM_BASE_URL}Widgets/widgets.css`;
    link.dataset.cesiumWidgets = 'true';
    document.head.appendChild(link);
  }

  const existingScript = document.querySelector('script[data-cesium-sdk="true"]');
  if (existingScript) {
    return new Promise((resolve, reject) => {
      existingScript.addEventListener('load', () => resolve(window.Cesium), { once: true });
      existingScript.addEventListener('error', reject, { once: true });
    });
  }

  return new Promise((resolve, reject) => {
    const script = document.createElement('script');
    script.src = `${CESIUM_BASE_URL}Cesium.js`;
    script.async = true;
    script.dataset.cesiumSdk = 'true';
    script.onload = () => resolve(window.Cesium);
    script.onerror = () => reject(new Error('Cesium globe could not be loaded.'));
    document.body.appendChild(script);
  });
};

const isValidCoordinate = (lat, lon) => (
  Number.isFinite(lat) &&
  Number.isFinite(lon) &&
  Math.abs(lat) <= 90 &&
  Math.abs(lon) <= 180 &&
  (Math.abs(lat) > VALID_COORDINATE_EPSILON || Math.abs(lon) > VALID_COORDINATE_EPSILON)
);

const createDroneSvg = (heading = 0) => {
  const svg = `
    <svg xmlns="http://www.w3.org/2000/svg" width="72" height="72" viewBox="0 0 72 72">
      <g transform="rotate(${heading} 36 36)">
        <circle cx="36" cy="36" r="30" fill="rgba(16,185,129,0.18)" stroke="rgba(16,185,129,0.55)" stroke-width="2"/>
        <path d="M36 9 46 40 36 35 26 40Z" fill="#10b981" stroke="#ecfeff" stroke-width="2" stroke-linejoin="round"/>
        <circle cx="36" cy="36" r="5" fill="#f8fafc"/>
      </g>
    </svg>
  `;

  return `data:image/svg+xml;charset=UTF-8,${encodeURIComponent(svg)}`;
};

const FarmAddressMap = ({ darkMode = false, language, t = (key) => key }) => {
  const containerRef = useRef(null);
  const viewerRef = useRef(null);
  const CesiumRef = useRef(null);
  const currentRegionEntityRef = useRef(null);
  const droneEntityRef = useRef(null);
  const pathEntityRef = useRef(null);
  const dronePathRef = useRef([]);
  const geolocationWatchRef = useRef(null);
  const selectedByUserRef = useRef(false);

  const [missionBoundary, setMissionBoundary] = useState(readSavedBoundary);
  const [weatherSource, setWeatherSource] = useState('mission');
  const [selectedLocation, setSelectedLocation] = useState(() => {
    const center = missionCenter(missionBoundary);
    return center ? { ...center, label: `${center.lat.toFixed(5)}, ${center.lon.toFixed(5)}` } : DEFAULT_LOCATION;
  });
  const [address, setAddress] = useState(selectedLocation.label);
  const [weatherControls, setWeatherControls] = useState(null);
  const [weatherTimeline, setWeatherTimeline] = useState(null);
  const [windCanvas, setWindCanvas] = useState(null);
  const [currentRegion, setCurrentRegion] = useState(null);
  const [droneTelemetry, setDroneTelemetry] = useState(null);
  const [globeReady, setGlobeReady] = useState(false);
  const [isSearching, setIsSearching] = useState(false);
  const [isLocating, setIsLocating] = useState(false);
  const [geoStatus, setGeoStatus] = useState('idle');
  const [locationAccuracy, setLocationAccuracy] = useState(null);
  const [wsStatus, setWsStatus] = useState('connecting');
  const [error, setError] = useState('');

  const shellClass = darkMode
    ? 'bg-gray-900 text-gray-100'
    : 'bg-gradient-to-br from-slate-50 via-emerald-50 to-sky-100 text-gray-900';
  const panelClass = darkMode
    ? 'bg-gray-800/75 border-gray-700/70'
    : 'bg-white/70 border-white/70';
  const inputClass = darkMode
    ? 'bg-gray-900/80 border-gray-700 text-gray-100 placeholder:text-gray-500'
    : 'bg-white/85 border-white/80 text-gray-900 placeholder:text-gray-400';
  const mutedClass = darkMode ? 'text-gray-400' : 'text-gray-600';
  const validDronePosition = droneTelemetry && isValidCoordinate(droneTelemetry.lat, droneTelemetry.lon);
  const validCurrentRegion = currentRegion && isValidCoordinate(currentRegion.lat, currentRegion.lon);

  const flyToLocation = useCallback((location, range = 4200, pitch = -48) => {
    const Cesium = CesiumRef.current;
    const viewer = viewerRef.current;
    if (!Cesium || !viewer || !isValidCoordinate(location.lat, location.lon)) return;

    viewer.camera.flyTo({
      destination: Cesium.Cartesian3.fromDegrees(location.lon, location.lat, range),
      orientation: {
        heading: Cesium.Math.toRadians(location.heading || 0),
        pitch: Cesium.Math.toRadians(pitch),
        roll: 0
      },
      duration: 1.4
    });
  }, []);

  const updateCurrentRegionEntity = useCallback((location) => {
    const Cesium = CesiumRef.current;
    const viewer = viewerRef.current;
    if (!Cesium || !viewer || !isValidCoordinate(location.lat, location.lon)) return;

    const position = Cesium.Cartesian3.fromDegrees(location.lon, location.lat, location.altitude || 0);
    const accuracyRadius = Math.max(35, Math.min(location.accuracy || 550, 3500));
    if (!currentRegionEntityRef.current) {
      currentRegionEntityRef.current = viewer.entities.add({
        name: t('mapCurrentRegion'),
        position,
        point: {
          pixelSize: 16,
          color: Cesium.Color.fromCssColorString('#38bdf8'),
          outlineColor: Cesium.Color.WHITE,
          outlineWidth: 3,
          heightReference: Cesium.HeightReference.CLAMP_TO_GROUND
        },
        ellipse: {
          semiMajorAxis: accuracyRadius,
          semiMinorAxis: accuracyRadius,
          material: Cesium.Color.fromCssColorString('rgba(56, 189, 248, 0.18)'),
          outline: true,
          outlineColor: Cesium.Color.fromCssColorString('rgba(56, 189, 248, 0.8)')
        },
        label: {
          text: t('mapCurrentRegion'),
          font: '600 14px -apple-system, BlinkMacSystemFont, "Segoe UI", sans-serif',
          fillColor: Cesium.Color.WHITE,
          outlineColor: Cesium.Color.BLACK,
          outlineWidth: 3,
          style: Cesium.LabelStyle.FILL_AND_OUTLINE,
          pixelOffset: new Cesium.Cartesian2(0, -32),
          verticalOrigin: Cesium.VerticalOrigin.BOTTOM
        }
      });
    } else {
      currentRegionEntityRef.current.position = position;
      currentRegionEntityRef.current.ellipse.semiMajorAxis = accuracyRadius;
      currentRegionEntityRef.current.ellipse.semiMinorAxis = accuracyRadius;
      currentRegionEntityRef.current.label.text = t('mapCurrentRegion');
    }
  }, [t]);

  const updateDroneEntity = useCallback((telemetry) => {
    const Cesium = CesiumRef.current;
    const viewer = viewerRef.current;
    if (!Cesium || !viewer || !isValidCoordinate(telemetry.lat, telemetry.lon)) return;

    const altitude = Number.isFinite(telemetry.altitude) ? Math.max(telemetry.altitude, 30) : 80;
    const position = Cesium.Cartesian3.fromDegrees(telemetry.lon, telemetry.lat, altitude);
    const label = `${t('mapDronePosition')}\n${telemetry.gps || 'GPS'} · ${altitude.toFixed(0)} m`;
    const heading = Number.isFinite(telemetry.heading) ? telemetry.heading : 0;

    dronePathRef.current = [...dronePathRef.current, position].slice(-160);

    if (!pathEntityRef.current) {
      pathEntityRef.current = viewer.entities.add({
        name: t('mapDroneTrack'),
        polyline: {
          positions: new Cesium.CallbackProperty(() => dronePathRef.current, false),
          width: 4,
          material: Cesium.Color.fromCssColorString('#22c55e')
        }
      });
    }

    if (!droneEntityRef.current) {
      droneEntityRef.current = viewer.entities.add({
        name: t('mapDronePosition'),
        position,
        billboard: {
          image: createDroneSvg(heading),
          width: 58,
          height: 58,
          verticalOrigin: Cesium.VerticalOrigin.CENTER,
          heightReference: Cesium.HeightReference.NONE
        },
        label: {
          text: label,
          font: '600 13px -apple-system, BlinkMacSystemFont, "Segoe UI", sans-serif',
          fillColor: Cesium.Color.WHITE,
          outlineColor: Cesium.Color.BLACK,
          outlineWidth: 3,
          style: Cesium.LabelStyle.FILL_AND_OUTLINE,
          pixelOffset: new Cesium.Cartesian2(0, -48),
          verticalOrigin: Cesium.VerticalOrigin.BOTTOM
        }
      });
    } else {
      droneEntityRef.current.position = position;
      droneEntityRef.current.billboard.image = createDroneSvg(heading);
      droneEntityRef.current.label.text = label;
    }
  }, [t]);

  useEffect(() => {
    let cancelled = false;

    loadCesium()
      .then(async (Cesium) => {
        if (cancelled || !containerRef.current) return;
        CesiumRef.current = Cesium;

        const viewer = new Cesium.Viewer(containerRef.current, {
          animation: false,
          baseLayer: false,
          baseLayerPicker: false,
          fullscreenButton: false,
          geocoder: false,
          homeButton: false,
          infoBox: false,
          navigationHelpButton: false,
          sceneMode: Cesium.SceneMode.SCENE3D,
          sceneModePicker: false,
          selectionIndicator: false,
          terrainProvider: new Cesium.EllipsoidTerrainProvider(),
          timeline: false
        });

        viewerRef.current = viewer;
        viewer.imageryLayers.removeAll();
        try {
          viewer.imageryLayers.addImageryProvider(new Cesium.UrlTemplateImageryProvider({
            url: 'https://services.arcgisonline.com/ArcGIS/rest/services/World_Imagery/MapServer/tile/{z}/{y}/{x}',
            maximumLevel: 19,
            credit: 'Esri World Imagery'
          }));
        } catch {
          const fallbackProvider = await Cesium.TileMapServiceImageryProvider.fromUrl(
            `${CESIUM_BASE_URL}Assets/Textures/NaturalEarthII`
          );
          viewer.imageryLayers.addImageryProvider(fallbackProvider);
        }
        viewer.scene.globe.enableLighting = false;
        viewer.scene.globe.depthTestAgainstTerrain = false;
        viewer.scene.screenSpaceCameraController.enableTilt = true;
        viewer.scene.screenSpaceCameraController.enableRotate = true;
        viewer.scene.screenSpaceCameraController.minimumZoomDistance = 120;
        viewer.scene.screenSpaceCameraController.maximumZoomDistance = 42000000;
        viewer.scene.skyAtmosphere.show = true;
        viewer.scene.globe.baseColor = Cesium.Color.fromCssColorString('#06111f');
        viewer.cesiumWidget.creditContainer.style.display = 'block';

        if (readSavedBoundary().length < 3) flyToLocation(DEFAULT_LOCATION, 4500000, -80);
        setGlobeReady(true);
      })
      .catch((err) => {
        setError(err.message || t('mapGlobeLoadFailed'));
        setGlobeReady(false);
      });

    return () => {
      cancelled = true;
      if (viewerRef.current && !viewerRef.current.isDestroyed()) {
        viewerRef.current.destroy();
      }
      viewerRef.current = null;
      CesiumRef.current = null;
    };
  }, [flyToLocation, t, updateCurrentRegionEntity]);

  const applyRegionLocation = useCallback((location, shouldSelect) => {
    setCurrentRegion(location);
    setLocationAccuracy(location.accuracy || null);
    updateCurrentRegionEntity(location);
    if (shouldSelect) {
      setSelectedLocation(location);
      setAddress(location.label);
      setWeatherSource('map');
      flyToLocation(location, 5200, -52);
    }
  }, [flyToLocation, updateCurrentRegionEntity]);

  const requestCurrentRegion = useCallback((forceFly = true) => {
    if (!navigator.geolocation) {
      setGeoStatus('unsupported');
      setError(t('mapLocationUnsupported'));
      return;
    }

    setIsLocating(true);
    setGeoStatus('requesting');
    setError('');

    if (geolocationWatchRef.current !== null) {
      navigator.geolocation.clearWatch(geolocationWatchRef.current);
    }

    let chooseFirstFix = forceFly || (missionBoundary.length < 3 && !selectedByUserRef.current);
    geolocationWatchRef.current = navigator.geolocation.watchPosition(
      (position) => {
        const shouldSelect = chooseFirstFix && (forceFly || !selectedByUserRef.current);
        chooseFirstFix = false;
        const location = {
          lat: position.coords.latitude,
          lon: position.coords.longitude,
          altitude: position.coords.altitude || 0,
          accuracy: position.coords.accuracy,
          label: t('mapRealDeviceLocation')
        };
        applyRegionLocation(location, shouldSelect);
        setGeoStatus('watching');
        setIsLocating(false);
      },
      (geoError) => {
        const nextMessage = geoError.code === geoError.PERMISSION_DENIED
          ? t('mapLocationPermissionDenied')
          : geoError.code === geoError.POSITION_UNAVAILABLE
            ? t('mapLocationUnavailable')
            : t('mapLocationTimedOut');
        setGeoStatus(geoError.code === geoError.PERMISSION_DENIED ? 'blocked' : 'error');
        setError(nextMessage);
        setIsLocating(false);
      },
      { enableHighAccuracy: true, timeout: 30000, maximumAge: 0 }
    );
  }, [applyRegionLocation, missionBoundary.length, t]);

  useEffect(() => {
    if (globeReady && !currentRegion && missionBoundary.length < 3) {
      requestCurrentRegion(false);
    }
  }, [currentRegion, globeReady, missionBoundary.length, requestCurrentRegion]);

  useEffect(() => (
    () => {
      if (geolocationWatchRef.current !== null && navigator.geolocation) {
        navigator.geolocation.clearWatch(geolocationWatchRef.current);
      }
    }
  ), []);

  useEffect(() => {
    let closed = false;
    let reconnectTimer;
    let socket;

    const connect = () => {
      if (closed) return;
      setWsStatus('connecting');
      socket = new WebSocket(API_CONFIG.MAVLINK_WS);

      socket.onopen = () => setWsStatus('connected');
      socket.onmessage = (event) => {
        try {
          const data = JSON.parse(event.data);
          if (data.connected === false || data.error) {
            setWsStatus('offline');
            return;
          }

          const nextTelemetry = {
            lat: Number(data.latitude),
            lon: Number(data.longitude),
            altitude: Number(data.altitude_relative ?? data.altitude ?? 0),
            heading: Number(data.heading ?? 0),
            speed: Number(data.ground_speed ?? 0),
            battery: Number(data.battery_percentage ?? 0),
            satellites: Number(data.satellites ?? 0),
            gps: data.gps_status || 'GPS',
            mode: data.mode || 'UNKNOWN',
            armed: Boolean(data.armed),
            timestamp: data.timestamp || new Date().toISOString()
          };

          setDroneTelemetry(nextTelemetry);
          updateDroneEntity(nextTelemetry);
        } catch (err) {
          setError(t('mapTelemetryParseFailed'));
        }
      };
      socket.onerror = () => setWsStatus('offline');
      socket.onclose = () => {
        if (!closed) {
          setWsStatus('offline');
          reconnectTimer = window.setTimeout(connect, 2500);
        }
      };
    };

    connect();

    return () => {
      closed = true;
      window.clearTimeout(reconnectTimer);
      if (socket) {
        socket.close();
      }
    };
  }, [t, updateDroneEntity]);

  useEffect(() => {
    const interval = window.setInterval(async () => {
      try {
        const response = await fetch(`${API_CONFIG.MAVLINK_API}/api/telemetry`);
        const data = await response.json();
        if (!response.ok || data.connected === false || data.error) return;

        const nextTelemetry = {
          lat: Number(data.latitude),
          lon: Number(data.longitude),
          altitude: Number(data.altitude_relative ?? data.altitude ?? 0),
          heading: Number(data.heading ?? 0),
          speed: Number(data.ground_speed ?? 0),
          battery: Number(data.battery_percentage ?? 0),
          satellites: Number(data.satellites ?? 0),
          gps: data.gps_status || 'GPS',
          mode: data.mode || 'UNKNOWN',
          armed: Boolean(data.armed),
          timestamp: data.timestamp || new Date().toISOString()
        };

        setDroneTelemetry(nextTelemetry);
        updateDroneEntity(nextTelemetry);
      } catch {
        // WebSocket is the primary path; this poll is only a backup.
      }
    }, 4000);

    return () => window.clearInterval(interval);
  }, [updateDroneEntity]);

  const searchAddress = async (query = address) => {
    const cleanQuery = query.trim();
    if (!cleanQuery) {
      setError(t('mapAddressRequired'));
      return;
    }

    const coordinateParts = cleanQuery.split(/[,\s]+/).map(Number);
    selectedByUserRef.current = true;
    if (coordinateParts.length === 2 && coordinateParts.every(Number.isFinite) && isValidCoordinate(...coordinateParts)) {
      const location = {lat: coordinateParts[0], lon: coordinateParts[1], altitude: 0, label: cleanQuery};
      setSelectedLocation(location); setAddress(cleanQuery); setWeatherSource('map'); setError(''); flyToLocation(location, 1500, -90); return;
    }
    setIsSearching(true);
    setError('');

    try {
      const params = new URLSearchParams({
        format: 'jsonv2',
        limit: '1',
        addressdetails: '1',
        q: cleanQuery
      });
      const response = await fetch(`https://nominatim.openstreetmap.org/search?${params.toString()}`, {
        headers: { Accept: 'application/json' }
      });

      if (!response.ok) {
        throw new Error(t('mapSearchFailed'));
      }

      const [result] = await response.json();
      if (!result) {
        throw new Error(t('mapNoResults'));
      }

      const location = {
        lat: Number(result.lat),
        lon: Number(result.lon),
        altitude: 0,
        label: result.display_name || cleanQuery
      };
      if (!isValidCoordinate(location.lat, location.lon)) throw new Error(t('mapNoResults'));
      setSelectedLocation(location);
      setAddress(cleanQuery);
      setWeatherSource('map');
      flyToLocation(location, 6200, -52);
    } catch (err) {
      setError(err.message || t('mapSearchFailed'));
    } finally {
      setIsSearching(false);
    }
  };

  const selectWeatherPoint = useCallback(({ lat, lon }) => {
    selectedByUserRef.current = true;
    const label = `${lat.toFixed(5)}, ${lon.toFixed(5)}`;
    setSelectedLocation({ lat, lon, label });
    setAddress(label);
    setWeatherSource('map');
  }, []);

  const flyToDrone = () => {
    if (!validDronePosition) {
      setError(t('mapDroneUnavailable'));
      return;
    }
    flyToLocation(droneTelemetry, 2800, -50);
  };

  const flyToWorld = () => {
    const Cesium = CesiumRef.current;
    const viewer = viewerRef.current;
    if (!Cesium || !viewer) return;

    viewer.camera.flyTo({
      destination: Cesium.Cartesian3.fromDegrees(selectedLocation.lon, selectedLocation.lat, 22000000),
      orientation: {
        heading: 0,
        pitch: Cesium.Math.toRadians(-90),
        roll: 0
      },
      duration: 1.6
    });
  };

  const connectionTone = wsStatus === 'connected'
    ? 'text-emerald-600'
    : wsStatus === 'connecting'
      ? 'text-amber-600'
      : 'text-red-600';

  return (
    <div className={`min-h-screen ${shellClass} p-6 transition-colors duration-200`}>
      {globeReady && <MapOperationTools viewer={viewerRef.current} Cesium={CesiumRef.current} language={language}
        onBoundaryChange={setMissionBoundary} onWeatherPoint={selectWeatherPoint} />}
      <div className="max-w-7xl mx-auto">
        <div className="mb-6 flex flex-col gap-3 sm:flex-row sm:items-end sm:justify-between">
          <div>
            <h1 className="text-4xl font-bold flex items-center gap-3">
              <Globe2 className="w-10 h-10 text-sky-600" />
              {t('farmAddressMap')}
            </h1>
            <p className={`mt-2 ${mutedClass}`}>{t('farmAddressMapSubtitle')}</p>
          </div>
          <div className={`glass-floating-panel inline-flex items-center gap-2 rounded-full px-4 py-2 text-sm ${darkMode ? 'text-white' : 'text-gray-800'}`}>
            {wsStatus === 'connected' ? <Wifi className="w-4 h-4 text-emerald-500" /> : <WifiOff className="w-4 h-4 text-red-500" />}
            <span className={connectionTone}>{t(`mapWs${wsStatus.charAt(0).toUpperCase()}${wsStatus.slice(1)}`)}</span>
          </div>
        </div>

        <div className="grid grid-cols-1 lg:grid-cols-[360px_1fr] gap-6">
          <section className={`border ${panelClass} rounded-3xl shadow-lg p-5 h-fit backdrop-blur-xl`}>
            <div className="flex items-center gap-2 mb-4">
              <Satellite className="w-5 h-5 text-sky-500" />
              <h2 className="text-xl font-bold">{t('mapLiveSatelliteGlobe')}</h2>
            </div>

            <form
              className="space-y-4"
              onSubmit={(event) => {
                event.preventDefault();
                searchAddress();
              }}
            >
              <label className="block">
                <span className={`block text-sm font-medium mb-2 ${mutedClass}`}>{t('mapAddressLabel')}</span>
                <input
                  value={address}
                  onChange={(event) => setAddress(event.target.value)}
                  className={`w-full rounded-2xl border px-4 py-3 outline-none transition focus:border-sky-500 focus:ring-4 focus:ring-sky-500/20 ${inputClass}`}
                  placeholder={t('mapAddressPlaceholder')}
                />
              </label>

              <button
                type="submit"
                disabled={isSearching}
                className="w-full inline-flex items-center justify-center gap-2 rounded-2xl bg-sky-600 px-4 py-3 font-semibold text-white shadow-lg shadow-sky-600/20 transition hover:bg-sky-700 disabled:cursor-not-allowed disabled:opacity-70"
              >
                {isSearching ? <Loader2 className="w-5 h-5 animate-spin" /> : <Search className="w-5 h-5" />}
                {isSearching ? t('mapSearching') : t('mapSearch')}
              </button>
            </form>

            <div className="mt-5 grid grid-cols-3 gap-2">
              <button
                type="button"
                onClick={() => requestCurrentRegion(true)}
                className={`rounded-2xl border px-3 py-3 text-sm font-semibold transition ${
                  darkMode ? 'border-gray-700 bg-gray-900/70 hover:bg-gray-700' : 'border-white/70 bg-white/55 hover:bg-white'
                }`}
              >
                <LocateFixed className="mx-auto mb-1 h-5 w-5 text-sky-500" />
                {isLocating || geoStatus === 'requesting' ? t('mapLocating') : t('mapMyArea')}
              </button>
              <button
                type="button"
                onClick={flyToDrone}
                className={`rounded-2xl border px-3 py-3 text-sm font-semibold transition ${
                  validDronePosition
                    ? 'border-emerald-300 bg-emerald-500 text-white hover:bg-emerald-600'
                    : darkMode ? 'border-gray-700 bg-gray-900/70 hover:bg-gray-700' : 'border-white/70 bg-white/55 hover:bg-white'
                }`}
              >
                <Plane className="mx-auto mb-1 h-5 w-5" />
                {t('mapDrone')}
              </button>
              <button
                type="button"
                onClick={flyToWorld}
                className={`rounded-2xl border px-3 py-3 text-sm font-semibold transition ${
                  darkMode ? 'border-gray-700 bg-gray-900/70 hover:bg-gray-700' : 'border-white/70 bg-white/55 hover:bg-white'
                }`}
              >
                <Globe2 className="mx-auto mb-1 h-5 w-5 text-indigo-500" />
                {t('mapWorld')}
              </button>
            </div>

            {error && (
              <div className="mt-4 flex items-start gap-2 rounded-2xl border border-red-300 bg-red-50/90 px-4 py-3 text-sm text-red-700">
                <AlertCircle className="w-5 h-5 shrink-0" />
                <span>{error}</span>
              </div>
            )}

            <div className={`mt-5 rounded-2xl border p-4 ${darkMode ? 'border-gray-700 bg-gray-900/70' : 'border-white/70 bg-white/55'}`}>
              <div className="flex items-center justify-between gap-2">
                <div className={`text-xs font-semibold uppercase tracking-wide ${mutedClass}`}>{t('mapCurrentRegion')}</div>
                <Crosshair className="h-4 w-4 text-sky-500" />
              </div>
              {validCurrentRegion ? (
                <>
                  <div className="mt-2 text-sm leading-6">{currentRegion.label}</div>
                  <div className={`mt-2 text-xs ${mutedClass}`}>
                    {currentRegion.lat.toFixed(6)}, {currentRegion.lon.toFixed(6)}
                  </div>
                  <div className={`mt-1 text-xs ${mutedClass}`}>
                    {t('mapAccuracy')}: {locationAccuracy ? `${Math.round(locationAccuracy)} m` : t('unknown')}
                  </div>
                </>
              ) : (
                <>
                  <div className={`mt-2 text-sm ${mutedClass}`}>{t('mapWaitingForBrowserLocation')}</div>
                  <div className={`mt-2 text-xs ${mutedClass}`}>{t('mapPressMyArea')}</div>
                </>
              )}
            </div>

            <div className={`mt-4 rounded-2xl border p-4 ${darkMode ? 'border-gray-700 bg-gray-900/70' : 'border-white/70 bg-white/55'}`}>
              <div className="flex items-center justify-between gap-2">
                <div className={`text-xs font-semibold uppercase tracking-wide ${mutedClass}`}>{t('mapDronePosition')}</div>
                <Radar className={`h-4 w-4 ${validDronePosition ? 'text-emerald-500' : 'text-amber-500'}`} />
              </div>
              {validDronePosition ? (
                <div className="mt-2 space-y-1 text-sm">
                  <div>{droneTelemetry.lat.toFixed(6)}, {droneTelemetry.lon.toFixed(6)}</div>
                  <div className={mutedClass}>
                    {t('altitude')}: {droneTelemetry.altitude.toFixed(1)} m · {t('gps_status')}: {droneTelemetry.gps}
                  </div>
                  <div className={mutedClass}>
                    {t('battery')}: {droneTelemetry.battery.toFixed(0)}% · {t('satellites')}: {droneTelemetry.satellites}
                  </div>
                </div>
              ) : (
                <div className={`mt-2 text-sm ${mutedClass}`}>{t('mapWaitingForDrone')}</div>
              )}
            </div>
          </section>

          <section className="glass-map-shell relative min-h-[720px] overflow-hidden p-3">
            <div ref={containerRef} className="cesium-globe-container absolute inset-3 overflow-hidden rounded-[28px]" />
            <canvas ref={setWindCanvas} aria-hidden="true" className="pointer-events-none absolute rounded-[28px]"
              style={{ top: 12, left: 12, width: 'calc(100% - 24px)', height: 'calc(100% - 24px)' }} />

            {!globeReady && (
              <div className="absolute inset-3 z-10 flex items-center justify-center rounded-[28px] bg-slate-950 text-white">
                <div className="flex items-center gap-3 text-sm font-semibold">
                  <Loader2 className="h-5 w-5 animate-spin text-sky-400" />
                  {t('mapLoadingGlobe')}
                </div>
              </div>
            )}

            <div className="glass-floating-panel pointer-events-none absolute left-7 top-7 rounded-full px-4 py-2 text-sm font-semibold text-gray-800">
              <span className="inline-flex items-center gap-2">
                <Satellite className="w-4 h-4 text-sky-500" />
                {t('mapSatelliteGlobe')}
              </span>
            </div>

            <div className="glass-floating-panel absolute right-7 top-7 rounded-2xl px-3 py-3 text-gray-800">
              <Compass className="h-7 w-7 text-sky-600" />
            </div>

            <div ref={setWeatherControls} className="absolute left-7 top-20 z-10 max-w-[calc(100%-3.5rem)]" />

            <div ref={setWeatherTimeline} className="absolute bottom-10 left-7 right-7 z-10" />
          </section>
        </div>
        <MissionWeather boundary={missionBoundary} location={selectedLocation} source={weatherSource} onSourceChange={setWeatherSource}
          viewer={globeReady ? viewerRef.current : null}
          Cesium={CesiumRef.current} mapControls={weatherControls} mapTimeline={weatherTimeline} windCanvas={windCanvas}
          panelClass={panelClass} />
      </div>
    </div>
  );
};

export default FarmAddressMap;
