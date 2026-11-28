import React, { useState } from 'react';
import { Upload, Image as ImageIcon, MapPin, TrendingUp, AlertTriangle, CheckCircle, Download, Loader, TreeDeciduous } from 'lucide-react';
import FieldOperations from './FieldOperations';
import { API_CONFIG } from './api/config';

const FarmScanner = ({ darkMode = false, language, t = (key) => key }) => {
  // Dark mode classes
  const bgClass = darkMode ? 'bg-gray-900' : 'bg-gradient-to-br from-green-50 to-blue-50';
  const cardBgClass = darkMode ? 'bg-gray-800' : 'bg-white';
  const textClass = darkMode ? 'text-gray-100' : 'text-gray-800';
  const borderClass = darkMode ? 'border-gray-700' : 'border-gray-300';
  const inputBgClass = darkMode ? 'bg-gray-700 text-white' : 'bg-white';
  const stepBgActive = darkMode ? 'bg-green-600' : 'bg-green-500';
  const stepBgInactive = darkMode ? 'bg-gray-700' : 'bg-gray-200';

  const [selectedCrop, setSelectedCrop] = useState('apple');
  const [uploadedImages, setUploadedImages] = useState([]);
  const [gpsMetadataFile, setGpsMetadataFile] = useState(null);
  const [missionParams, setMissionParams] = useState({
    hectares: '1',
    treeSpacing: '5',
    flightAltitude: '15',
    overlap: '0.3'
  });
  const [farmPolygonText, setFarmPolygonText] = useState('');
  const [missionPlan, setMissionPlan] = useState(null);
  const [processing, setProcessing] = useState(false);
  const [missionReport, setMissionReport] = useState(null);
  const [error, setError] = useState(null);
  const [activeStep, setActiveStep] = useState(1); // 1: Plan, 2: Upload, 3: Results

  const API_BASE_URL = API_CONFIG.MAVLINK_API;

  const handleParamChange = (e) => {
    setMissionParams({
      ...missionParams,
      [e.target.name]: e.target.value
    });
  };

  const parseFarmPolygon = () => {
    const lines = farmPolygonText
      .split('\n')
      .map((line) => line.trim())
      .filter(Boolean);

    if (lines.length === 0) {
      return [];
    }

    const points = lines.map((line) => {
      const [latText, lonText] = line.split(/[,\s]+/).filter(Boolean);
      const lat = Number(latText);
      const lon = Number(lonText);
      if (!Number.isFinite(lat) || !Number.isFinite(lon)) {
        throw new Error('Farm boundary coordinates must use one lat,lon pair per line.');
      }
      if (lat < -90 || lat > 90 || lon < -180 || lon > 180) {
        throw new Error('Farm boundary latitude/longitude is outside valid GPS range.');
      }
      return { lat, lon };
    });

    if (points.length > 0 && points.length < 3) {
      throw new Error('Add at least 3 GPS points to define a real farm boundary.');
    }

    return points;
  };

  const getPlanPreview = (plan) => {
    const polygon = plan?.polygon_local_m || [];
    const waypoints = plan?.waypoints || [];
    if (!polygon.length || !waypoints.length) {
      return null;
    }

    const allPoints = [...polygon, ...waypoints.map((point) => ({ x: point.x, y: point.y }))];
    const xs = allPoints.map((point) => Number(point.x));
    const ys = allPoints.map((point) => Number(point.y));
    const minX = Math.min(...xs);
    const maxX = Math.max(...xs);
    const minY = Math.min(...ys);
    const maxY = Math.max(...ys);
    const width = Math.max(maxX - minX, 1);
    const height = Math.max(maxY - minY, 1);
    const pad = 24;
    const viewW = 640;
    const viewH = 360;
    const scale = Math.min((viewW - pad * 2) / width, (viewH - pad * 2) / height);
    const project = (point) => ({
      x: pad + (Number(point.x) - minX) * scale,
      y: viewH - pad - (Number(point.y) - minY) * scale
    });

    return {
      polygonPoints: polygon.map(project).map((point) => `${point.x},${point.y}`).join(' '),
      pathPoints: waypoints.map(project).map((point) => `${point.x},${point.y}`).join(' '),
      first: project(waypoints[0]),
      last: project(waypoints[waypoints.length - 1]),
      viewW,
      viewH
    };
  };

  const planMission = async () => {
    setError(null);
    setProcessing(true);

    try {
      const polygon = parseFarmPolygon();
      const params = new URLSearchParams({
        hectares: missionParams.hectares,
        crop_type: selectedCrop,
        tree_spacing: missionParams.treeSpacing,
        flight_altitude: missionParams.flightAltitude,
        overlap: missionParams.overlap
      });
      if (polygon.length < 3) {
        throw new Error('Enter at least three GPS points for the farm boundary.');
      }
      params.set('farm_polygon', JSON.stringify(polygon));

      const response = await fetch(
        `${API_BASE_URL}/api/mission/plan?${params.toString()}`,
        { method: 'POST' }
      );

      if (!response.ok) {
        let message = `Mission planning failed: ${response.statusText}`;
        try {
          const errorData = await response.json();
          if (errorData?.detail) {
            message = errorData.detail;
          }
        } catch {
          // Keep the HTTP message when the backend does not return JSON.
        }
        throw new Error(message);
      }

      const data = await response.json();
      setMissionPlan(data.mission_plan);
      setActiveStep(2);
    } catch (err) {
      setError(err.message);
    } finally {
      setProcessing(false);
    }
  };

  const handleImagesUpload = (event) => {
    const files = Array.from(event.target.files);
    setUploadedImages(files);
    setError(null);
  };

  const handleMetadataUpload = (event) => {
    const file = event.target.files?.[0] || null;
    setGpsMetadataFile(file);
    setError(null);
  };

  const processFarmImages = async () => {
    if (uploadedImages.length === 0) {
      setError('Please upload at least one farm image');
      return;
    }

    if (!gpsMetadataFile) {
      setError('Upload a GPS metadata JSON file to map your captures.');
      return;
    }

    setProcessing(true);
    setError(null);

    const formData = new FormData();
    uploadedImages.forEach(file => {
      formData.append('files', file);
    });
    formData.append('metadata_file', gpsMetadataFile);

    try {
      // Batch process all images
      const response = await fetch(
        `${API_BASE_URL}/api/mission/batch-process`,
        {
          method: 'POST',
          body: formData
        }
      );

      if (!response.ok) {
        let message = `Processing failed: ${response.statusText}`;
        try {
          const errorData = await response.json();
          if (errorData?.detail) {
            message = errorData.detail;
          }
        } catch {
          // Keep the generic HTTP error when no JSON payload is available.
        }
        throw new Error(message);
      }

      await response.json();

      // Get the full mission report
      const reportResponse = await fetch(`${API_BASE_URL}/api/mission/report`);
      if (!reportResponse.ok) {
        throw new Error(`Report generation failed`);
      }

      const reportData = await reportResponse.json();
      setMissionReport(reportData.report);
      setActiveStep(3);
    } catch (err) {
      setError(err.message);
    } finally {
      setProcessing(false);
    }
  };

  const downloadReport = async (format) => {
    try {
      const response = await fetch(`${API_BASE_URL}/api/mission/export?format=${format}`);
      const blob = await response.blob();
      const url = window.URL.createObjectURL(blob);
      const a = document.createElement('a');
      a.href = url;
      a.download = `farm_mission_report.${format}`;
      document.body.appendChild(a);
      a.click();
      window.URL.revokeObjectURL(url);
      document.body.removeChild(a);
    } catch (err) {
      setError(`Download failed: ${err.message}`);
    }
  };

  const resetMission = async () => {
    try {
      await fetch(`${API_BASE_URL}/api/mission/reset`, { method: 'DELETE' });
      setMissionPlan(null);
      setMissionReport(null);
      setUploadedImages([]);
      setGpsMetadataFile(null);
      setActiveStep(1);
      setError(null);
    } catch (err) {
      setError(`Reset failed: ${err.message}`);
    }
  };

  return (
    <div className={`min-h-screen ${bgClass} p-6`}>
      <div className="max-w-7xl mx-auto">
        {/* Header */}
        <div className="mb-8">
          <h1 className={`text-4xl font-bold ${textClass} mb-2 flex items-center gap-3`}>
            <TreeDeciduous className="w-10 h-10 text-green-600" />
            {t('farmScannerTitle')}
          </h1>
          <p className={darkMode ? 'text-gray-400' : 'text-gray-600'}>{t('farmScannerSubtitle')}</p>
        </div>

        <FieldOperations darkMode={darkMode} language={language} />
        {/* Step Indicators */}
        <div className={`mb-8 ${cardBgClass} rounded-xl shadow-lg p-6`}>
          <div className="flex items-center justify-between">
            <div className={`flex items-center gap-3 ${activeStep >= 1 ? 'text-green-600' : darkMode ? 'text-gray-500' : 'text-gray-400'}`}>
              <div className={`w-10 h-10 rounded-full flex items-center justify-center font-bold ${activeStep >= 1 ? stepBgActive + ' text-white' : stepBgInactive}`}>
                1
              </div>
              <span className="font-medium">{t('planMission')}</span>
            </div>

            <div className={`flex-1 h-1 mx-4 ${darkMode ? 'bg-gray-700' : 'bg-gray-200'}`}>
              <div className={`h-full transition-all ${activeStep >= 2 ? 'bg-green-500 w-full' : 'w-0'}`}></div>
            </div>

            <div className={`flex items-center gap-3 ${activeStep >= 2 ? 'text-green-600' : darkMode ? 'text-gray-500' : 'text-gray-400'}`}>
              <div className={`w-10 h-10 rounded-full flex items-center justify-center font-bold ${activeStep >= 2 ? stepBgActive + ' text-white' : stepBgInactive}`}>
                2
              </div>
              <span className="font-medium">{t('uploadImages')}</span>
            </div>

            <div className={`flex-1 h-1 mx-4 ${darkMode ? 'bg-gray-700' : 'bg-gray-200'}`}>
              <div className={`h-full transition-all ${activeStep >= 3 ? 'bg-green-500 w-full' : 'w-0'}`}></div>
            </div>

            <div className={`flex items-center gap-3 ${activeStep >= 3 ? 'text-green-600' : darkMode ? 'text-gray-500' : 'text-gray-400'}`}>
              <div className={`w-10 h-10 rounded-full flex items-center justify-center font-bold ${activeStep >= 3 ? stepBgActive + ' text-white' : stepBgInactive}`}>
                3
              </div>
              <span className="font-medium">{t('viewResults')}</span>
            </div>
          </div>
        </div>

        {/* Step 1: Mission Planning */}
        {activeStep === 1 && (
          <div className={`${cardBgClass} rounded-xl shadow-lg p-6 mb-6`}>
            <h2 className={`text-2xl font-bold ${textClass} mb-6 flex items-center gap-2`}>
              <MapPin className="w-6 h-6 text-blue-600" />
              {t('missionParameters')}
            </h2>

            <div className="grid grid-cols-1 md:grid-cols-2 gap-6">
              {/* Crop Selection */}
              <div>
                <label className={`block text-sm font-medium ${textClass} mb-2`}>
                  {t('cropType')}
                </label>
                <div className="flex gap-4">
                  <button
                    onClick={() => setSelectedCrop('apple')}
                    className={`flex-1 py-3 px-4 rounded-lg font-medium transition-all ${
                      selectedCrop === 'apple'
                        ? 'bg-red-500 text-white shadow-lg'
                        : darkMode ? 'bg-gray-700 text-gray-200 hover:bg-gray-600' : 'bg-gray-100 text-gray-700 hover:bg-gray-200'
                    }`}
                  >
                    🍎 {t('apple')}
                  </button>
                  <button
                    onClick={() => setSelectedCrop('soybean')}
                    className={`flex-1 py-3 px-4 rounded-lg font-medium transition-all ${
                      selectedCrop === 'soybean'
                        ? 'bg-green-500 text-white shadow-lg'
                        : darkMode ? 'bg-gray-700 text-gray-200 hover:bg-gray-600' : 'bg-gray-100 text-gray-700 hover:bg-gray-200'
                    }`}
                  >
                    🌱 {t('soybean')}
                  </button>
                </div>
              </div>

              {/* Farm Area */}
              <div>
                <label className={`block text-sm font-medium ${textClass} mb-2`}>
                  {t('farmArea')}
                </label>
                <input
                  type="number"
                  name="hectares"
                  value={missionParams.hectares}
                  onChange={handleParamChange}
                  className={`w-full px-4 py-3 border ${borderClass} rounded-lg focus:ring-2 focus:ring-blue-500 ${inputBgClass}`}
                  min="0.1"
                  step="0.1"
                />
              </div>

              {/* Tree Spacing */}
              <div>
                <label className={`block text-sm font-medium ${textClass} mb-2`}>
                  {t('treeSpacing')}
                </label>
                <input
                  type="number"
                  name="treeSpacing"
                  value={missionParams.treeSpacing}
                  onChange={handleParamChange}
                  className={`w-full px-4 py-3 border ${borderClass} rounded-lg focus:ring-2 focus:ring-blue-500 ${inputBgClass}`}
                  min="1"
                  step="0.5"
                />
              </div>

              {/* Flight Altitude */}
              <div>
                <label className={`block text-sm font-medium ${textClass} mb-2`}>
                  {t('flightAltitude')}
                </label>
                <input
                  type="number"
                  name="flightAltitude"
                  value={missionParams.flightAltitude}
                  onChange={handleParamChange}
                  className={`w-full px-4 py-3 border ${borderClass} rounded-lg focus:ring-2 focus:ring-blue-500 ${inputBgClass}`}
                  min="5"
                  max="50"
                />
              </div>

              {/* Image Overlap */}
              <div className="md:col-span-2">
                <label className={`block text-sm font-medium ${textClass} mb-2`}>
                  {t('imageOverlap')}: {(parseFloat(missionParams.overlap) * 100).toFixed(0)}%
                </label>
                <input
                  type="range"
                  name="overlap"
                  value={missionParams.overlap}
                  onChange={handleParamChange}
                  className="w-full"
                  min="0.1"
                  max="0.6"
                  step="0.1"
                />
              </div>

              <div className="md:col-span-2">
                <label className={`block text-sm font-medium ${textClass} mb-2`}>
                  Real farm boundary GPS polygon
                </label>
                <textarea
                  value={farmPolygonText}
                  onChange={(event) => setFarmPolygonText(event.target.value)}
                  className={`w-full px-4 py-3 border ${borderClass} rounded-lg focus:ring-2 focus:ring-blue-500 ${inputBgClass} font-mono text-sm`}
                  rows={6}
                  placeholder={`35.721900, 51.334700\n35.722450, 51.336120\n35.721120, 51.336880\n35.720650, 51.335180`}
                />
                <p className={`mt-2 text-sm ${darkMode ? 'text-gray-400' : 'text-gray-600'}`}>
                  Optional but recommended. Add one latitude,longitude pair per line around the farm boundary.
                  If provided, the planner clips the flight path to the real polygon and generates GPS waypoints.
                </p>
              </div>
            </div>

            <button
              onClick={planMission}
              disabled={processing}
              className="mt-6 w-full py-4 px-6 bg-gradient-to-r from-emerald-950 to-emerald-700 text-emerald-50 rounded-lg font-bold text-lg hover:from-emerald-900 hover:to-green-700 transition-all shadow-lg disabled:opacity-50"
            >
              {processing ? (
                <span className="flex items-center justify-center gap-2">
                  <Loader className="w-5 h-5 animate-spin" />
                  {t('planning')}...
                </span>
              ) : (
                t('planFarmMission')
              )}
            </button>
          </div>
        )}

        {/* Step 2: Image Upload */}
        {activeStep === 2 && missionPlan && (
          <div className="space-y-6">
            {/* Mission Plan Summary */}
            <div className={`${cardBgClass} rounded-xl shadow-lg p-6`}>
              <h2 className={`text-2xl font-bold ${textClass} mb-4`}>{t('missionReady')}</h2>
              <div className="grid grid-cols-2 md:grid-cols-4 gap-4">
                <div className={`${darkMode ? 'bg-blue-900 bg-opacity-30' : 'bg-blue-50'} rounded-lg p-4`}>
                  <p className={`text-sm ${darkMode ? 'text-gray-400' : 'text-gray-600'}`}>{t('farmArea')}</p>
                  <p className={`text-2xl font-bold ${darkMode ? 'text-blue-400' : 'text-blue-600'}`}>{missionPlan.farm_area_hectares} ha</p>
                </div>
                <div className={`${darkMode ? 'bg-green-900 bg-opacity-30' : 'bg-green-50'} rounded-lg p-4`}>
                  <p className={`text-sm ${darkMode ? 'text-gray-400' : 'text-gray-600'}`}>{t('estimatedTrees')}</p>
                  <p className={`text-2xl font-bold ${darkMode ? 'text-green-400' : 'text-green-600'}`}>{missionPlan.estimated_trees}</p>
                </div>
                <div className={`${darkMode ? 'bg-purple-900 bg-opacity-30' : 'bg-purple-50'} rounded-lg p-4`}>
                  <p className={`text-sm ${darkMode ? 'text-gray-400' : 'text-gray-600'}`}>{t('waypoints')}</p>
                  <p className={`text-2xl font-bold ${darkMode ? 'text-purple-400' : 'text-purple-600'}`}>{missionPlan.total_waypoints}</p>
                </div>
                <div className={`${darkMode ? 'bg-orange-900 bg-opacity-30' : 'bg-orange-50'} rounded-lg p-4`}>
                  <p className={`text-sm ${darkMode ? 'text-gray-400' : 'text-gray-600'}`}>{t('altitude')}</p>
                  <p className={`text-2xl font-bold ${darkMode ? 'text-orange-400' : 'text-orange-600'}`}>{missionPlan.flight_altitude}m</p>
                </div>
              </div>

              <div className="grid grid-cols-2 md:grid-cols-4 gap-4 mt-4">
                <div className={`${darkMode ? 'bg-sky-900 bg-opacity-30' : 'bg-sky-50'} rounded-lg p-4`}>
                  <p className={`text-sm ${darkMode ? 'text-gray-400' : 'text-gray-600'}`}>Flight distance</p>
                  <p className={`text-2xl font-bold ${darkMode ? 'text-sky-400' : 'text-sky-600'}`}>{missionPlan.flight_distance_m} m</p>
                </div>
                <div className={`${darkMode ? 'bg-emerald-900 bg-opacity-30' : 'bg-emerald-50'} rounded-lg p-4`}>
                  <p className={`text-sm ${darkMode ? 'text-gray-400' : 'text-gray-600'}`}>Efficiency</p>
                  <p className={`text-2xl font-bold ${darkMode ? 'text-emerald-400' : 'text-emerald-600'}`}>{missionPlan.coverage_efficiency}%</p>
                </div>
                <div className={`${darkMode ? 'bg-indigo-900 bg-opacity-30' : 'bg-indigo-50'} rounded-lg p-4`}>
                  <p className={`text-sm ${darkMode ? 'text-gray-400' : 'text-gray-600'}`}>Line spacing</p>
                  <p className={`text-2xl font-bold ${darkMode ? 'text-indigo-400' : 'text-indigo-600'}`}>{missionPlan.line_spacing_m} m</p>
                </div>
                <div className={`${darkMode ? 'bg-rose-900 bg-opacity-30' : 'bg-rose-50'} rounded-lg p-4`}>
                  <p className={`text-sm ${darkMode ? 'text-gray-400' : 'text-gray-600'}`}>Sweep heading</p>
                  <p className={`text-2xl font-bold ${darkMode ? 'text-rose-400' : 'text-rose-600'}`}>{missionPlan.optimized_heading_deg}°</p>
                </div>
              </div>

              {getPlanPreview(missionPlan) && (
                <div className={`mt-6 rounded-xl border ${borderClass} overflow-hidden ${darkMode ? 'bg-gray-900' : 'bg-slate-50'}`}>
                  <div className="flex items-center justify-between px-5 py-4">
                    <div>
                      <h3 className={`text-lg font-semibold ${textClass}`}>Optimized flight path preview</h3>
                      <p className={`text-sm ${darkMode ? 'text-gray-400' : 'text-gray-600'}`}>
                        Polygon-clipped boustrophedon route with minimized deadhead and overlap waste.
                      </p>
                    </div>
                    <div className={`text-sm font-semibold ${darkMode ? 'text-green-300' : 'text-green-700'}`}>
                      {missionPlan.passes} passes · {missionPlan.estimated_images} images
                    </div>
                  </div>
                  <svg
                    viewBox={`0 0 ${getPlanPreview(missionPlan).viewW} ${getPlanPreview(missionPlan).viewH}`}
                    className="w-full h-80"
                    role="img"
                    aria-label="Optimized farm scan flight path"
                  >
                    <polygon
                      points={getPlanPreview(missionPlan).polygonPoints}
                      fill={darkMode ? 'rgba(34,197,94,0.16)' : 'rgba(34,197,94,0.18)'}
                      stroke={darkMode ? '#86efac' : '#16a34a'}
                      strokeWidth="3"
                    />
                    <polyline
                      points={getPlanPreview(missionPlan).pathPoints}
                      fill="none"
                      stroke={darkMode ? '#38bdf8' : '#0284c7'}
                      strokeWidth="4"
                      strokeLinecap="round"
                      strokeLinejoin="round"
                    />
                    <circle cx={getPlanPreview(missionPlan).first.x} cy={getPlanPreview(missionPlan).first.y} r="7" fill="#22c55e" />
                    <circle cx={getPlanPreview(missionPlan).last.x} cy={getPlanPreview(missionPlan).last.y} r="7" fill="#ef4444" />
                  </svg>
                </div>
              )}

              {Array.isArray(missionPlan.planner_notes) && (
                <div className={`mt-5 rounded-lg p-4 ${darkMode ? 'bg-gray-900 text-gray-300' : 'bg-gray-50 text-gray-700'}`}>
                  <p className="font-semibold mb-2">Planner logic</p>
                  <ul className="list-disc pl-5 space-y-1 text-sm">
                    {missionPlan.planner_notes.map((note) => (
                      <li key={note}>{note}</li>
                    ))}
                  </ul>
                </div>
              )}
            </div>

            {/* Image Upload */}
            <div className={`${cardBgClass} rounded-xl shadow-lg p-6`}>
              <h2 className={`text-2xl font-bold ${textClass} mb-4 flex items-center gap-2`}>
                <Upload className="w-6 h-6 text-blue-600" />
                {t('uploadFarmImages')}
              </h2>

              <label
                htmlFor="farm-images"
                className={`block w-full border-2 border-dashed ${borderClass} rounded-lg p-8 text-center cursor-pointer transition-all ${darkMode ? 'hover:border-blue-400 hover:bg-gray-700' : 'hover:border-blue-500 hover:bg-blue-50'}`}
              >
                <ImageIcon className={`w-16 h-16 mx-auto mb-4 ${darkMode ? 'text-gray-500' : 'text-gray-400'}`} />
                <p className={`text-lg font-medium ${darkMode ? 'text-gray-300' : 'text-gray-500'}`}>{t('clickUploadMultiple')}</p>
                <p className={`text-sm ${darkMode ? 'text-gray-500' : 'text-gray-400'} mt-2`}>PNG, JPG - {t('uploadDroneImages')}</p>
                {uploadedImages.length > 0 && (
                  <p className="text-green-600 font-medium mt-4">{uploadedImages.length} {t('imagesSelected')}</p>
                )}
                <input
                  id="farm-images"
                  type="file"
                  accept="image/*"
                  multiple
                  onChange={handleImagesUpload}
                  className="hidden"
                />
              </label>

              <div className={`mt-6 rounded-lg border ${borderClass} p-5 ${darkMode ? 'bg-gray-800/60' : 'bg-slate-50'}`}>
                <div className="flex items-start justify-between gap-4 flex-col md:flex-row">
                  <div>
                    <h3 className={`text-lg font-semibold ${textClass}`}>GPS Metadata</h3>
                    <p className={`text-sm mt-1 ${darkMode ? 'text-gray-400' : 'text-gray-600'}`}>
                      For a real contour map, upload a JSON file with one record per image using either
                      <code className="mx-1">lat/lon</code> or <code className="mx-1">x/y</code> coordinates.
                    </p>
                  </div>
                  <label
                    htmlFor="gps-metadata"
                    className={`px-4 py-2 rounded-lg border cursor-pointer transition-all ${darkMode ? 'border-blue-400 text-blue-300 hover:bg-gray-700' : 'border-blue-500 text-blue-600 hover:bg-blue-50'}`}
                  >
                    {gpsMetadataFile ? 'Replace metadata file' : 'Upload metadata JSON'}
                    <input
                      id="gps-metadata"
                      type="file"
                      accept=".json,application/json"
                      onChange={handleMetadataUpload}
                      className="hidden"
                    />
                  </label>
                </div>

                {gpsMetadataFile && (
                  <p className="mt-3 text-sm text-green-600 font-medium">
                    Metadata ready: {gpsMetadataFile.name}
                  </p>
                )}

                <div className={`mt-4 p-4 rounded-lg ${darkMode ? 'bg-gray-900 border border-gray-700' : 'bg-white border border-gray-200'}`}>
                  <p className={`text-xs font-semibold mb-2 ${textClass}`}>Example metadata format</p>
                  <pre className={`text-xs overflow-x-auto ${darkMode ? 'text-gray-300' : 'text-gray-700'}`}>
{`{
  "coordinate_system": "latlon",
  "captures": [
    { "filename": "frame-001.jpg", "lat": 35.7219, "lon": 51.3347, "timestamp": "2026-05-16T18:30:00Z" },
    { "filename": "frame-002.jpg", "lat": 35.7221, "lon": 51.3350, "timestamp": "2026-05-16T18:30:02Z" }
  ]
}`}
                  </pre>
                </div>

              </div>

              <button
                onClick={processFarmImages}
                disabled={!uploadedImages.length || !gpsMetadataFile || processing}
                className="mt-6 w-full py-4 px-6 bg-gradient-to-r from-green-500 to-blue-500 text-white rounded-lg font-bold text-lg hover:from-green-600 hover:to-blue-600 transition-all shadow-lg disabled:opacity-50 disabled:cursor-not-allowed"
              >
                {processing ? (
                  <span className="flex items-center justify-center gap-2">
                    <Loader className="w-5 h-5 animate-spin" />
                    {t('processing')} {uploadedImages.length} {t('images')}...
                  </span>
                ) : (
                  `${t('processImages')} ${uploadedImages.length || 0} ${t('images')}`
                )}
              </button>
            </div>
          </div>
        )}

        {/* Step 3: Results */}
        {activeStep === 3 && missionReport && (
          <div className="space-y-6">
            {/* Farm Summary */}
            <div className={`${cardBgClass} rounded-xl shadow-lg p-6`}>
              <div className="flex items-center justify-between mb-6">
                <h2 className={`text-2xl font-bold ${textClass} flex items-center gap-2`}>
                  <TrendingUp className="w-6 h-6 text-green-600" />
                  {t('farmHealthReport')}
                </h2>
                <div className="flex gap-2">
                  <button
                    onClick={() => downloadReport('json')}
                    className="px-4 py-2 bg-blue-500 text-white rounded-lg hover:bg-blue-600 flex items-center gap-2"
                  >
                    <Download className="w-4 h-4" />
                    JSON
                  </button>
                  <button
                    onClick={() => downloadReport('csv')}
                    className="px-4 py-2 bg-green-500 text-white rounded-lg hover:bg-green-600 flex items-center gap-2"
                  >
                    <Download className="w-4 h-4" />
                    CSV
                  </button>
                  <button
                    onClick={() => downloadReport('pdf')}
                    className="px-4 py-2 bg-red-500 text-white rounded-lg hover:bg-red-600 flex items-center gap-2"
                  >
                    <Download className="w-4 h-4" />
                    PDF
                  </button>
                  <button
                    onClick={resetMission}
                    className={`px-4 py-2 ${darkMode ? 'bg-gray-700 text-white hover:bg-gray-600' : 'bg-gray-500 text-white hover:bg-gray-600'} rounded-lg`}
                  >
                    {t('newMission')}
                  </button>
                </div>
              </div>

              {missionReport.farm_summary.visible_canopy_candidates != null ? (
                <div className={`${darkMode ? 'bg-gray-700' : 'bg-blue-50'} rounded-lg p-5`}>
                  <p className={`text-sm ${textClass}`}>Visible canopy candidates across captures</p>
                  <p className={`text-3xl font-bold ${textClass}`}>
                    {missionReport.farm_summary.visible_canopy_candidates}
                  </p>
                </div>
              ) : (
                <>
              <div className="grid grid-cols-2 md:grid-cols-4 gap-4 mb-6">
                <div className={`${darkMode ? 'bg-blue-900 bg-opacity-30' : 'bg-blue-50'} rounded-lg p-4`}>
                  <p className={`text-sm ${darkMode ? 'text-gray-400' : 'text-gray-600'}`}>{t('totalTrees')}</p>
                  <p className={`text-3xl font-bold ${darkMode ? 'text-blue-400' : 'text-blue-600'}`}>{missionReport.farm_summary.total_trees}</p>
                </div>
                <div className={`${darkMode ? 'bg-green-900 bg-opacity-30' : 'bg-green-50'} rounded-lg p-4`}>
                  <p className={`text-sm ${darkMode ? 'text-gray-400' : 'text-gray-600'}`}>{t('healthyTrees')}</p>
                  <p className={`text-3xl font-bold ${darkMode ? 'text-green-400' : 'text-green-600'}`}>{missionReport.farm_summary.healthy_trees}</p>
                </div>
                <div className={`${darkMode ? 'bg-red-900 bg-opacity-30' : 'bg-red-50'} rounded-lg p-4`}>
                  <p className={`text-sm ${darkMode ? 'text-gray-400' : 'text-gray-600'}`}>{t('diseasedTrees')}</p>
                  <p className={`text-3xl font-bold ${darkMode ? 'text-red-400' : 'text-red-600'}`}>{missionReport.farm_summary.diseased_trees}</p>
                </div>
                <div className={`${darkMode ? 'bg-purple-900 bg-opacity-30' : 'bg-purple-50'} rounded-lg p-4`}>
                  <p className={`text-sm ${darkMode ? 'text-gray-400' : 'text-gray-600'}`}>{t('avgHealth')}</p>
                  <p className={`text-3xl font-bold ${darkMode ? 'text-purple-400' : 'text-purple-600'}`}>{missionReport.farm_summary.average_health_score}%</p>
                </div>
              </div>

              <div className={`${darkMode ? 'bg-gray-700 bg-opacity-50' : 'bg-gradient-to-r from-blue-50 to-green-50'} rounded-lg p-6`}>
                <h3 className={`text-lg font-semibold ${textClass} mb-2`}>{t('overallFarmHealth')}</h3>
                <div className="flex items-baseline gap-2">
                  <span className={`text-5xl font-bold ${darkMode ? 'text-green-400' : 'text-green-600'}`}>
                    {missionReport.farm_summary.health_percentage}%
                  </span>
                  <span className={`text-xl ${darkMode ? 'text-gray-300' : 'text-gray-600'}`}>{t('ofTreesHealthy')}</span>
                </div>
              </div>
                </>
              )}
            </div>

            {missionReport.data_quality && (
              <div className={`${cardBgClass} rounded-xl shadow-lg p-6`}>
                <h3 className={`text-xl font-semibold ${textClass} mb-4`}>Data Quality</h3>
                <div className="grid grid-cols-1 md:grid-cols-3 gap-4 mb-4">
                  <div className={`${darkMode ? 'bg-slate-800' : 'bg-slate-50'} rounded-lg p-4`}>
                    <p className={`text-sm ${darkMode ? 'text-gray-400' : 'text-gray-600'}`}>Spatial Mode</p>
                    <p className={`text-lg font-bold ${textClass}`}>{missionReport.data_quality.spatial_mode}</p>
                  </div>
                  <div className={`${darkMode ? 'bg-slate-800' : 'bg-slate-50'} rounded-lg p-4`}>
                    <p className={`text-sm ${darkMode ? 'text-gray-400' : 'text-gray-600'}`}>Coordinate System</p>
                    <p className={`text-lg font-bold ${textClass}`}>{missionReport.data_quality.coordinate_system}</p>
                  </div>
                  <div className={`${darkMode ? 'bg-slate-800' : 'bg-slate-50'} rounded-lg p-4`}>
                    <p className={`text-sm ${darkMode ? 'text-gray-400' : 'text-gray-600'}`}>Georeferenced Images</p>
                    <p className={`text-lg font-bold ${textClass}`}>
                      {missionReport.data_quality.georeferenced_images} / {missionReport.data_quality.processed_images}
                    </p>
                  </div>
                </div>

                {missionReport.data_quality.warnings?.length > 0 && (
                  <div className="space-y-2">
                    {missionReport.data_quality.warnings.map((warning, idx) => (
                      <div key={idx} className={`flex gap-3 p-4 ${darkMode ? 'bg-amber-900/30 border-amber-700 text-amber-200' : 'bg-amber-50 border-amber-300 text-amber-800'} border rounded-lg`}>
                        <AlertTriangle className="w-5 h-5 flex-shrink-0 mt-0.5" />
                        <p>{warning}</p>
                      </div>
                    ))}
                  </div>
                )}
              </div>
            )}

            {/* Disease Distribution */}
            {Object.keys(missionReport.disease_distribution).length > 0 && (
              <div className={`${cardBgClass} rounded-xl shadow-lg p-6`}>
                <h3 className={`text-xl font-semibold ${textClass} mb-4`}>{t('diseaseDistribution')}</h3>
                <div className="space-y-2">
                  {Object.entries(missionReport.disease_distribution).map(([disease, count]) => (
                    <div key={disease} className={`flex justify-between items-center p-3 ${darkMode ? 'bg-gray-700 bg-opacity-40' : 'bg-gray-50'} rounded-lg`}>
                      <span className={`font-medium capitalize ${textClass}`}>{disease.replace(/_/g, ' ')}</span>
                      <span className={`px-3 py-1 rounded-full text-sm font-bold ${
                        disease.toLowerCase().includes('healthy')
                          ? darkMode ? 'bg-green-900 bg-opacity-40 text-green-300' : 'bg-green-100 text-green-700'
                          : darkMode ? 'bg-red-900 bg-opacity-40 text-red-300' : 'bg-red-100 text-red-700'
                      }`}>
                        {count} {t('trees')}
                      </span>
                    </div>
                  ))}
                </div>
              </div>
            )}

            {missionReport.apple_tree_findings && (
              <div className={`${cardBgClass} rounded-xl shadow-lg p-6`}>
                <h3 className={`text-xl font-semibold ${textClass} mb-4`}>Apple Disease & Pest Estimate</h3>
                <div className="grid grid-cols-1 lg:grid-cols-2 gap-5">
                  <div>
                    <p className={`text-sm font-semibold mb-2 ${textClass}`}>Disease pressure by tree</p>
                    <div className="space-y-2">
                      {Object.entries(missionReport.apple_tree_findings.disease_summary || {}).map(([name, item]) => (
                        <div key={name} className={`${darkMode ? 'bg-gray-700/50' : 'bg-gray-50'} rounded-lg p-3`}>
                          <div className="flex justify-between gap-3">
                            <span className={`font-medium ${textClass}`}>{name.replace(/_/g, ' ')}</span>
                            <span className={darkMode ? 'text-gray-300' : 'text-gray-600'}>{item.trees} trees</span>
                          </div>
                          <p className={`text-xs mt-1 ${darkMode ? 'text-gray-400' : 'text-gray-600'}`}>
                            Avg disease: {item.average_percentage}% · Max: {item.max_percentage}%
                          </p>
                        </div>
                      ))}
                    </div>
                  </div>
                  <div>
                    <p className={`text-sm font-semibold mb-2 ${textClass}`}>Suspected pest pressure</p>
                    <div className="space-y-2">
                      {Object.keys(missionReport.apple_tree_findings.pest_summary || {}).length === 0 && (
                        <div className={`${darkMode ? 'bg-gray-700/50 text-gray-300' : 'bg-gray-50 text-gray-600'} rounded-lg p-3 text-sm`}>
                          No strong pest signal detected from aerial canopy cues.
                        </div>
                      )}
                      {Object.entries(missionReport.apple_tree_findings.pest_summary || {}).map(([name, item]) => (
                        <div key={name} className={`${darkMode ? 'bg-gray-700/50' : 'bg-gray-50'} rounded-lg p-3`}>
                          <div className="flex justify-between gap-3">
                            <span className={`font-medium ${textClass}`}>{name.replace(/_/g, ' ')}</span>
                            <span className={darkMode ? 'text-gray-300' : 'text-gray-600'}>{item.trees} trees</span>
                          </div>
                          <p className={`text-xs mt-1 ${darkMode ? 'text-gray-400' : 'text-gray-600'}`}>
                            Avg risk: {item.average_risk}% · Max: {item.max_risk}%
                          </p>
                        </div>
                      ))}
                    </div>
                  </div>
                </div>
                {missionReport.apple_tree_findings.high_priority_trees?.length > 0 && (
                  <div className="mt-5">
                    <p className={`text-sm font-semibold mb-2 ${textClass}`}>High priority trees</p>
                    <div className="grid grid-cols-1 md:grid-cols-2 gap-3">
                      {missionReport.apple_tree_findings.high_priority_trees.slice(0, 6).map((tree) => (
                        <div key={tree.tree_id} className={`${darkMode ? 'bg-red-900/20 border-red-800' : 'bg-red-50 border-red-200'} border rounded-lg p-3`}>
                          <div className="flex justify-between gap-3">
                            <span className={`font-mono font-semibold ${textClass}`}>{tree.tree_id}</span>
                            <span className={darkMode ? 'text-red-300' : 'text-red-700'}>{tree.disease_percentage}% disease</span>
                          </div>
                          <p className={`text-xs mt-1 ${darkMode ? 'text-gray-300' : 'text-gray-700'}`}>
                            {tree.dominant_disease?.replace(/_/g, ' ')} · Pest risk {tree.pest_risk_score}%
                          </p>
                          <p className={`text-xs mt-1 ${darkMode ? 'text-gray-400' : 'text-gray-600'}`}>{tree.recommended_action}</p>
                        </div>
                      ))}
                    </div>
                  </div>
                )}
              </div>
            )}

            {missionReport.visualizations?.health_map && missionReport.visualizations?.contour_map && (
            <div className={`${cardBgClass} rounded-xl shadow-lg p-6`}>
              <h3 className={`text-xl font-semibold ${textClass} mb-4`}>{t('farmHealthMap')}</h3>
              <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
                <div>
                  <p className={`text-sm ${darkMode ? 'text-gray-400' : 'text-gray-600'} mb-2`}>{t('healthDistributionMap')}</p>
                  <img
                    src={`data:image/jpeg;base64,${missionReport.visualizations.health_map}`}
                    alt="Health Map"
                    className={`w-full rounded-lg border-2 ${borderClass}`}
                  />
                </div>
                <div>
                  <p className={`text-sm ${darkMode ? 'text-gray-400' : 'text-gray-600'} mb-2`}>{t('contourMapLocations')}</p>
                  <img
                    src={`data:image/jpeg;base64,${missionReport.visualizations.contour_map}`}
                    alt="Contour Map"
                    className={`w-full rounded-lg border-2 ${borderClass}`}
                  />
                </div>
              </div>
              {missionReport.visualizations?.contour_3d && (
                <div className="mt-5">
                  <p className={`text-sm ${darkMode ? 'text-gray-400' : 'text-gray-600'} mb-2`}>3D apple orchard health contour</p>
                  <img
                    src={`data:image/png;base64,${missionReport.visualizations.contour_3d}`}
                    alt="3D apple orchard health contour"
                    className={`w-full rounded-lg border-2 ${borderClass}`}
                  />
                </div>
              )}
            </div>

            )}

            {/* Recommendations */}
            {missionReport.recommendations && missionReport.recommendations.length > 0 && (
              <div className={`${cardBgClass} rounded-xl shadow-lg p-6`}>
                <h3 className={`text-xl font-semibold ${textClass} mb-4`}>{t('treatmentRecommendations')}</h3>
                <div className="space-y-2">
                  {missionReport.recommendations.map((rec, idx) => (
                    <div key={idx} className={`flex gap-3 p-4 ${darkMode ? 'bg-amber-900 bg-opacity-30 border-amber-700' : 'bg-amber-50 border-amber-500'} rounded-lg border-l-4`}>
                      <AlertTriangle className={`w-5 h-5 ${darkMode ? 'text-amber-400' : 'text-amber-600'} flex-shrink-0 mt-0.5`} />
                      <p className={textClass}>{rec}</p>
                    </div>
                  ))}
                </div>
              </div>
            )}

            {missionReport.tree_log.length > 0 && (
            <div className={`${cardBgClass} rounded-xl shadow-lg p-6`}>
              <h3 className={`text-xl font-semibold ${textClass} mb-4`}>{t('individualTreeLog')} ({t('first10')})</h3>
              <div className="overflow-x-auto">
                <table className="w-full">
                  <thead className={darkMode ? 'bg-gray-700 bg-opacity-50' : 'bg-gray-50'}>
                    <tr>
                      <th className={`px-4 py-2 text-left text-sm font-medium ${textClass}`}>{t('treeId')}</th>
                      <th className={`px-4 py-2 text-left text-sm font-medium ${textClass}`}>{t('location')} (X, Y)</th>
                      <th className={`px-4 py-2 text-left text-sm font-medium ${textClass}`}>{t('health')}</th>
                      <th className={`px-4 py-2 text-left text-sm font-medium ${textClass}`}>{t('status')}</th>
                      <th className={`px-4 py-2 text-left text-sm font-medium ${textClass}`}>{t('diseases')}</th>
                      <th className={`px-4 py-2 text-left text-sm font-medium ${textClass}`}>Disease %</th>
                      <th className={`px-4 py-2 text-left text-sm font-medium ${textClass}`}>Pest Risk</th>
                      <th className={`px-4 py-2 text-left text-sm font-medium ${textClass}`}>Action</th>
                    </tr>
                  </thead>
                  <tbody>
                    {missionReport.tree_log.slice(0, 10).map((tree, idx) => (
                      <tr key={idx} className={`${darkMode ? 'border-gray-700' : 'border-gray-200'} border-t`}>
                        <td className={`px-4 py-3 font-mono text-sm ${textClass}`}>{tree.tree_id}</td>
                        <td className={`px-4 py-3 text-sm ${textClass}`}>
                          ({tree.gps_location.x.toFixed(1)}, {tree.gps_location.y.toFixed(1)})
                        </td>
                        <td className="px-4 py-3">
                          <span className={`font-bold ${
                            tree.health_score >= 80 ? darkMode ? 'text-green-400' : 'text-green-600' :
                            tree.health_score >= 60 ? darkMode ? 'text-yellow-400' : 'text-yellow-600' :
                            darkMode ? 'text-red-400' : 'text-red-600'
                          }`}>
                            {tree.health_score.toFixed(1)}%
                          </span>
                        </td>
                        <td className="px-4 py-3">
                          {tree.status === 'Healthy' ? (
                            <CheckCircle className={`w-5 h-5 ${darkMode ? 'text-green-400' : 'text-green-600'}`} />
                          ) : (
                            <AlertTriangle className={`w-5 h-5 ${darkMode ? 'text-red-400' : 'text-red-600'}`} />
                          )}
                        </td>
                        <td className={`px-4 py-3 text-sm ${textClass}`}>
                          {tree.diseases.length > 0 ? tree.diseases.join(', ') : '-'}
                        </td>
                        <td className={`px-4 py-3 text-sm ${textClass}`}>
                          {(tree.disease_percentage ?? 0).toFixed(1)}%
                        </td>
                        <td className={`px-4 py-3 text-sm ${textClass}`}>
                          {(tree.pest_risk_score ?? 0).toFixed(1)}%
                        </td>
                        <td className={`px-4 py-3 text-xs ${textClass}`}>
                          {tree.recommended_action || '-'}
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
                {missionReport.tree_log.length > 10 && (
                  <p className={`text-center text-sm ${darkMode ? 'text-gray-400' : 'text-gray-500'} mt-4`}>
                    {t('showing10Of')} {missionReport.tree_log.length} {t('trees')}. {t('downloadFullReport')}
                  </p>
                )}
              </div>
            </div>
            )}
          </div>
        )}

        {/* Error Display */}
        {error && (
          <div className={`${darkMode ? 'bg-red-900 bg-opacity-30 border-red-700 text-red-300' : 'bg-red-50 border-red-200 text-red-700'} border rounded-lg p-4`}>
            <p className="font-medium">{t('error')}:</p>
            <p>{error}</p>
          </div>
        )}
      </div>
    </div>
  );
};

export default FarmScanner;
