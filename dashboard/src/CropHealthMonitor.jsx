import React, { useState, useEffect, useCallback } from 'react';
import { Upload, Image as ImageIcon, Leaf, TrendingUp, AlertTriangle, CheckCircle, XCircle, Loader, Cpu, Zap, Brain, Apple, PlayCircle, FlaskConical } from 'lucide-react';
import { API_CONFIG } from './api/config';
import CropMonitoring from './CropMonitoring';

const CropHealthMonitor = ({ darkMode = false, language = 'en', t = (key) => key }) => {
  // Dark mode classes
  const bgClass = darkMode ? 'bg-gray-900' : 'bg-gradient-to-br from-green-50 to-blue-50';
  const cardBgClass = darkMode ? 'bg-gray-800' : 'bg-white';
  const textClass = darkMode ? 'text-gray-100' : 'text-gray-800';
  const borderClass = darkMode ? 'border-gray-700' : 'border-gray-300';
  const inputBgClass = darkMode ? 'bg-gray-700 text-white' : 'bg-white';

  const [selectedCrop, setSelectedCrop] = useState('apple');
  const [selectedModel, setSelectedModel] = useState(null);
  const [availableModels, setAvailableModels] = useState([]);
  const [loadingModels, setLoadingModels] = useState(true);
  const [detectionMethod, setDetectionMethod] = useState('unified_vision');
  const [availableMethods, setAvailableMethods] = useState([]);
  const [loadingMethods, setLoadingMethods] = useState(true);
  const [uploadedImage, setUploadedImage] = useState(null);
  const [imagePreview, setImagePreview] = useState(null);
  const [analyzing, setAnalyzing] = useState(false);
  const [analysisResult, setAnalysisResult] = useState(null);
  const [error, setError] = useState(null);
  const [testSamples, setTestSamples] = useState([]);
  const [testResults, setTestResults] = useState([]);
  const [runningTestSuite, setRunningTestSuite] = useState(false);
  const API_BASE_URL = API_CONFIG.MAVLINK_API;
  const IMAGE_API_BASE_URL = API_CONFIG.IMAGE_API;

  const fetchDetectionMethods = useCallback(async () => {
    try {
      const response = await fetch(`${API_BASE_URL}/api/detection-methods`);
      if (response.ok) {
        const data = await response.json();
        // Add apple counting method
        const methods = [
          {
            id: 'unified_vision',
            name: 'Unified Vision',
            description: 'Image, video, leaf, stem, fruit, and early stress analysis',
            pros: ['Works without fruit', 'Video/drone ready', 'Shows leaf and stem stress'],
            cons: ['Needs trained field model for certified accuracy'],
            endpoint: '/api/analyze/image'
          },
          ...(data.methods || [])
        ];
        methods.push({
          id: 'apple_count',
          name: 'Apple Counter',
          description: 'Count apples and analyze health status',
          pros: ['Fast counting', 'Health analysis', 'Visual results'],
          cons: ['Apple only'],
          endpoint: '/api/apple/count'
        });
        setAvailableMethods(methods);
      }
    } catch (err) {
      console.error('Failed to fetch detection methods:', err);
    } finally {
      setLoadingMethods(false);
    }
  }, [API_BASE_URL]);

  const fetchAvailableModels = useCallback(async () => {
    try {
      const response = await fetch(`${API_BASE_URL}/api/models/list`);
      if (response.ok) {
        const data = await response.json();
        setAvailableModels(data.models || []);
        if (data.models && data.models.length > 0) {
          setSelectedModel(data.models[0].id);
        }
      }
    } catch (err) {
      console.error('Failed to fetch models:', err);
    } finally {
      setLoadingModels(false);
    }
  }, [API_BASE_URL]);

  const fetchTestSamples = useCallback(async () => {
    try {
      const response = await fetch(`${IMAGE_API_BASE_URL}/api/test-samples`);
      if (response.ok) {
        const data = await response.json();
        setTestSamples(data.samples || []);
      }
    } catch (err) {
      console.error('Failed to fetch test samples:', err);
    }
  }, [IMAGE_API_BASE_URL]);

  // Load available models, methods, and local test fixtures on mount.
  useEffect(() => {
    fetchAvailableModels();
    fetchDetectionMethods();
    fetchTestSamples();
  }, [fetchAvailableModels, fetchDetectionMethods, fetchTestSamples]);

  const handleModelChange = async (modelId) => {
    try {
      const response = await fetch(
        `${API_BASE_URL}/api/models/select?model_id=${modelId}&crop_type=${selectedCrop}`,
        { method: 'POST' }
      );

      if (response.ok) {
        setSelectedModel(modelId);
        setAnalysisResult(null); // Clear previous results
      } else {
        setError('Failed to switch model');
      }
    } catch (err) {
      setError('Error switching model: ' + err.message);
    }
  };

  const handleImageUpload = (event) => {
    const file = event.target.files[0];
    if (file) {
      setUploadedImage(file);
      const reader = new FileReader();
      reader.onloadend = () => {
        setImagePreview(reader.result);
      };
      reader.readAsDataURL(file);
      setAnalysisResult(null);
      setError(null);
    }
  };

  const analyzeImage = async () => {
    if (!uploadedImage) {
      setError(t('pleaseUploadImage'));
      return;
    }

    setAnalyzing(true);
    setError(null);

    const formData = new FormData();
    formData.append('file', uploadedImage);

    // Choose endpoint based on detection method
    let endpoint;
    if (detectionMethod === 'unified_vision') {
      endpoint = `${IMAGE_API_BASE_URL}/api/analyze/image?mode=both&crop_type=${selectedCrop}&aerial_profile=off`;
    } else if (detectionMethod === 'apple_count') {
      endpoint = `${API_BASE_URL}/api/apple/count`;
    } else if (detectionMethod === 'scientific') {
      endpoint = `${API_BASE_URL}/api/health/analyze-scientific?crop_type=${selectedCrop}`;
    } else if (detectionMethod === 'custom') {
      endpoint = `${API_BASE_URL}/api/health/analyze-custom?crop_type=${selectedCrop}`;
    } else {
      endpoint = `${API_BASE_URL}/api/health/analyze?crop_type=${selectedCrop}`;
    }

    try {
      const response = await fetch(endpoint, {
        method: 'POST',
        body: formData,
      });

      if (!response.ok) {
        throw new Error(`${t('analysisFailed')}: ${response.statusText}`);
      }

      const data = await response.json();

      // Normalize response based on detection method
      let normalizedData = data;
      if (detectionMethod === 'unified_vision') {
        const fusion = data.results?.fusion || {};
        const organs = data.results?.plant_organs || {};
        const cv = data.results?.cv || {};
        const diseaseSummary = {
          early_stress: organs.organ_counts?.stress_regions || 0,
          leaf_canopy: organs.organ_counts?.leaf_canopy_regions || 0,
          stems: organs.organ_counts?.stem_or_branch_regions || 0,
          fruit_or_immature: organs.organ_counts?.fruit_or_immature_fruit_regions || 0
        };

        normalizedData = {
          ...data,
          report: {
            overall_health: fusion.health_score ?? cv.overall_health_score ?? 0,
            status: fusion.health_status || cv.health_status || organs.early_disease_risk_level || 'Unknown',
            disease_summary: diseaseSummary,
            damaged_area_stats: null,
            recommendations: [
              ...(organs.recommendations || []),
              ...(organs.warnings || [])
            ]
          },
          plant_organs: organs,
          fusion,
          quality: data.results?.quality || {},
          visualization: data.visualization
        };
      } else if (detectionMethod === 'scientific') {
        // Convert scientific detector response to expected format
        const diseaseSummary = {};
        const noPlantMaterial = Boolean(data.health_metrics?.error);

        // Count diseases
        if (data.diseases) {
          data.diseases.forEach(d => {
            const name = d.name || d.disease;
            diseaseSummary[name] = (diseaseSummary[name] || 0) + 1;
          });
        }

        // Add healthy if no diseases detected
        if (!noPlantMaterial && Object.keys(diseaseSummary).length === 0) {
          diseaseSummary['healthy'] = 1;
        }

        normalizedData = {
          ...data,
          report: {
            overall_health: data.health_metrics?.health_score || 0,
            status: data.health_metrics?.error || data.health_metrics?.status || data.summary?.status || 'Unknown',
            disease_summary: diseaseSummary,
            damaged_area_stats: null,
            recommendations: data.recommendations?.length
              ? data.recommendations
              : data.summary?.message
                ? [data.summary.message]
                : []
          },
          visualization: data.visualization
        };
      } else if (detectionMethod === 'custom') {
        // Convert custom detector response
        const diseaseSummary = {};
        if (data.disease_counts) {
          Object.entries(data.disease_counts).forEach(([name, count]) => {
            diseaseSummary[name] = count;
          });
        }
        if (Object.keys(diseaseSummary).length === 0) {
          diseaseSummary['healthy'] = data.healthy_count || 0;
        }

        normalizedData = {
          ...data,
          report: {
            overall_health: data.health_percentage || 0,
            status: data.status_label || 'Unknown',
            disease_summary: diseaseSummary,
            damaged_area_stats: null,
            recommendations: data.recommendations || data.warnings || []
          }
        };
      } else if (detectionMethod === 'apple_count') {
        // Convert apple counter response with detailed analysis
        // Use health_percentage (% of healthy apples) for overall_health display
        normalizedData = {
          ...data,
          report: {
            overall_health: data.health_percentage || 0,
            status: data.status_text || 'Unknown',
            disease_summary: {
              'healthy': data.healthy_apples || 0,
              'unhealthy': data.unhealthy_apples || 0
            },
            damaged_area_stats: null,
            total_apples: data.total_apples || 0,
            recommendations: data.warnings || []
          },
          // Pass through additional detailed data
          apples: data.apples || [],
          color_distribution: data.color_distribution || {},
          disease_summary: data.disease_summary || {},
          average_health_score: data.average_health_score || 0,
          visualization: data.visualization
        };
      }

      setAnalysisResult(normalizedData);
    } catch (err) {
      setError(err.message);
    } finally {
      setAnalyzing(false);
    }
  };

  const runTestSuite = async () => {
    setRunningTestSuite(true);
    setError(null);
    try {
      const response = await fetch(`${IMAGE_API_BASE_URL}/api/test-samples/run?mode=both`);
      if (!response.ok) {
        throw new Error(`Test suite failed: ${response.statusText}`);
      }
      const data = await response.json();
      setTestResults(data.results || []);
    } catch (err) {
      setError(err.message);
    } finally {
      setRunningTestSuite(false);
    }
  };

  const getHealthColor = (health) => {
    if (darkMode) {
      if (health >= 90) return 'text-green-400';
      if (health >= 75) return 'text-lime-400';
      if (health >= 50) return 'text-yellow-400';
      if (health >= 25) return 'text-orange-400';
      return 'text-red-400';
    } else {
      if (health >= 90) return 'text-green-600';
      if (health >= 75) return 'text-lime-600';
      if (health >= 50) return 'text-yellow-600';
      if (health >= 25) return 'text-orange-600';
      return 'text-red-600';
    }
  };

  const getHealthIcon = (status) => {
    if (status === 'Excellent' || status === 'Good') return <CheckCircle className={`w-6 h-6 ${darkMode ? 'text-green-400' : 'text-green-600'}`} />;
    if (status === 'Fair') return <AlertTriangle className={`w-6 h-6 ${darkMode ? 'text-yellow-400' : 'text-yellow-600'}`} />;
    return <XCircle className={`w-6 h-6 ${darkMode ? 'text-red-400' : 'text-red-600'}`} />;
  };

  return (
    <div className={`min-h-screen ${bgClass} p-6`}>
      <div className="max-w-7xl mx-auto">
        {/* Header */}
        <div className="mb-8">
          <h1 className={`text-4xl font-bold ${textClass} mb-2 flex items-center gap-3`}>
            <Leaf className="w-10 h-10 text-green-600" />
            {t('cropHealthMonitor')}
          </h1>
          <p className={darkMode ? 'text-gray-400' : 'text-gray-600'}>{t('aiPoweredDiseaseDetection')}</p>
        </div>

        {/* Main Content */}
        <CropMonitoring darkMode={darkMode} language={language} />
        <details className={`rounded-xl border ${borderClass} p-4`}>
        <summary className="cursor-pointer font-semibold mb-4">{language === 'fa' ? 'ابزارهای آزمایشی قبلی و نمونه‌های تست' : 'Legacy experimental tools & test samples'}</summary>
        <p className="text-sm mb-5">{language === 'fa' ? 'امتیازها و برچسب‌های این بخش آزمایشی هستند و دقت مزرعه‌ای تأییدشده ندارند. برای پایش سیب و سویا از بخش بالای صفحه استفاده کنید؛ تحلیل باغ در مسیر قدیمی برای سویا غیرفعال شده است.' : 'Scores and labels in this section are experimental and have no validated field accuracy. Use the monitoring section above for apple and soybean. Legacy orchard analysis is disabled for soybean.'}</p>
        <div className="grid grid-cols-1 lg:grid-cols-2 gap-6">
          {/* Left Panel - Upload & Controls */}
          <div className={`${cardBgClass} rounded-xl shadow-lg p-6`}>
            <h2 className={`text-2xl font-bold ${textClass} mb-4 flex items-center gap-2`}>
              <Upload className="w-6 h-6 text-blue-600" />
              {t('imageUpload')}
            </h2>

            {/* Crop Selection */}
            <div className="mb-6">
              <label className={`block text-sm font-medium ${textClass} mb-2`}>
                {t('selectCropType')}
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

            {/* Detection Method Selection */}
            <div className="mb-6">
              <label className={`block text-sm font-medium ${textClass} mb-2 flex items-center gap-2`}>
                <Brain className="w-4 h-4" />
                Detection Method
              </label>
              {loadingMethods ? (
                <div className={`${inputBgClass} rounded-lg p-3 flex items-center justify-center gap-2`}>
                  <Loader className="w-4 h-4 animate-spin" />
                  <span className={darkMode ? 'text-gray-400' : 'text-gray-600'}>Loading methods...</span>
                </div>
              ) : (
                <div className="grid grid-cols-2 gap-3">
                  {availableMethods.map((method) => (
                    <button
                      key={method.id}
                      onClick={() => {
                        setDetectionMethod(method.id);
                        setAnalysisResult(null);
                      }}
                      className={`p-4 rounded-lg border-2 transition-all text-left ${
                        detectionMethod === method.id
                          ? 'border-blue-500 bg-blue-50 dark:bg-blue-900/20'
                          : `border-gray-300 dark:border-gray-600 ${darkMode ? 'bg-gray-700 hover:bg-gray-600' : 'bg-white hover:bg-gray-50'}`
                      }`}
                    >
                      <div className="flex items-center gap-2 mb-2">
                        {method.id === 'unified_vision' ? (
                          <FlaskConical className="w-5 h-5 text-emerald-500" />
                        ) : method.id === 'yolo' ? (
                          <Brain className="w-5 h-5 text-purple-500" />
                        ) : method.id === 'scientific' ? (
                          <Leaf className="w-5 h-5 text-green-500" />
                        ) : method.id === 'apple_count' ? (
                          <Apple className="w-5 h-5 text-red-500" />
                        ) : (
                          <Zap className="w-5 h-5 text-orange-500" />
                        )}
                        <span className={`font-semibold ${textClass}`}>{method.name_persian || method.name}</span>
                      </div>
                      <p className={`text-xs ${darkMode ? 'text-gray-400' : 'text-gray-600'} mb-2`}>
                        {method.description_persian || method.description}
                      </p>
                      <div className="text-xs space-y-1">
                        <div className={`${darkMode ? 'text-green-400' : 'text-green-600'}`}>
                          {method.pros.slice(0, 2).map((pro, i) => (
                            <div key={i}>✓ {pro}</div>
                          ))}
                        </div>
                      </div>
                    </button>
                  ))}
                </div>
              )}
              {detectionMethod && (
                <p className={`text-xs ${darkMode ? 'text-gray-500' : 'text-gray-500'} mt-2`}>
                  {detectionMethod === 'yolo'
                    ? '🧠 Experimental model output; field validation required'
                    : detectionMethod === 'unified_vision'
                    ? '🌿 Unified image/video analysis for fruit, leaves, stems, and early stress'
                    : detectionMethod === 'scientific'
                    ? '🔬 Experimental symptom candidates; ground confirmation required'
                    : detectionMethod === 'apple_count'
                    ? '🍎 Count apples and analyze their health status'
                    : '⚡ Using classical computer vision for speed'}
                </p>
              )}
            </div>

            {/* Model Selection (only show for YOLO) */}
            {detectionMethod === 'yolo' && (
            <div className="mb-6">
              <label className={`block text-sm font-medium ${textClass} mb-2 flex items-center gap-2`}>
                <Cpu className="w-4 h-4" />
                AI Model Selection
              </label>
              {loadingModels ? (
                <div className={`${inputBgClass} rounded-lg p-3 flex items-center justify-center gap-2`}>
                  <Loader className="w-4 h-4 animate-spin" />
                  <span className={darkMode ? 'text-gray-400' : 'text-gray-600'}>Loading models...</span>
                </div>
              ) : (
                <select
                  value={selectedModel || ''}
                  onChange={(e) => handleModelChange(e.target.value)}
                  className={`w-full ${inputBgClass} border ${borderClass} rounded-lg px-4 py-3 focus:ring-2 focus:ring-blue-500 focus:border-transparent`}
                >
                  {availableModels.length === 0 && (
                    <option value="">No models available</option>
                  )}
                  {availableModels.map((model) => (
                    <option key={model.id} value={model.id}>
                      {model.type} - {model.size_mb} MB - {model.description}
                    </option>
                  ))}
                </select>
              )}
              {selectedModel && (
                <p className={`text-xs ${darkMode ? 'text-gray-500' : 'text-gray-500'} mt-1`}>
                  💡 Model size alone does not establish accuracy on your crop or camera.
                </p>
              )}
            </div>
            )}

            {/* Image Upload Area */}
            <div className="mb-6">
              <label
                htmlFor="image-upload"
                className={`block w-full border-2 border-dashed ${borderClass} rounded-lg p-8 text-center cursor-pointer transition-all ${darkMode ? 'hover:border-blue-400 hover:bg-gray-700' : 'hover:border-blue-500 hover:bg-blue-50'}`}
              >
                {imagePreview ? (
                  <img
                    src={imagePreview}
                    alt={t('preview')}
                    className="max-h-64 mx-auto rounded-lg"
                  />
                ) : (
                  <div className={darkMode ? 'text-gray-400' : 'text-gray-500'}>
                    <ImageIcon className={`w-16 h-16 mx-auto mb-4 ${darkMode ? 'text-gray-500' : 'text-gray-400'}`} />
                    <p className={`text-lg font-medium ${darkMode ? 'text-gray-300' : 'text-gray-500'}`}>{t('clickToUploadImage')}</p>
                    <p className={`text-sm ${darkMode ? 'text-gray-500' : 'text-gray-400'} mt-2`}>{t('pngJpgUpTo10MB')}</p>
                  </div>
                )}
                <input
                  id="image-upload"
                  type="file"
                  accept="image/*"
                  onChange={handleImageUpload}
                  className="hidden"
                />
              </label>
            </div>

            {/* Analyze Button */}
            <button
              onClick={analyzeImage}
              disabled={!uploadedImage || analyzing}
              className={`w-full py-4 px-6 rounded-lg font-bold text-white text-lg transition-all ${
                !uploadedImage || analyzing
                  ? darkMode ? 'bg-gray-600 cursor-not-allowed' : 'bg-gray-300 cursor-not-allowed'
                  : 'bg-gradient-to-r from-blue-500 to-green-500 hover:from-blue-600 hover:to-green-600 shadow-lg'
              }`}
            >
              {analyzing ? (
                <span className="flex items-center justify-center gap-2">
                  <Loader className="w-5 h-5 animate-spin" />
                  {t('analyzing')}...
                </span>
              ) : (
                t('analyzeCropHealth')
              )}
            </button>

            {/* Error Display */}
            {error && (
              <div className={`mt-4 p-4 ${darkMode ? 'bg-red-900 bg-opacity-30 border-red-700 text-red-300' : 'bg-red-50 border-red-200 text-red-700'} border rounded-lg`}>
                <p className="font-medium">{t('error')}:</p>
                <p>{error}</p>
              </div>
            )}
          </div>

          {/* Right Panel - Results */}
          <div className={`${cardBgClass} rounded-xl shadow-lg p-6`}>
            <h2 className={`text-2xl font-bold ${textClass} mb-4 flex items-center gap-2`}>
              <TrendingUp className="w-6 h-6 text-green-600" />
              {t('analysisResults')}
            </h2>

            {analysisResult ? (
              <div className="space-y-6">
                {/* Overall Health */}
                <div className={`${darkMode ? 'bg-gradient-to-br from-blue-900 to-green-900 bg-opacity-30' : 'bg-gradient-to-br from-blue-50 to-green-50'} rounded-lg p-6`}>
                  <div className="flex items-center justify-between mb-2">
                    <h3 className={`text-lg font-semibold ${textClass}`}>{t('overallHealth')}</h3>
                    {getHealthIcon(analysisResult.report.status)}
                  </div>
                  <div className="flex items-baseline gap-2">
                    <span className={`text-5xl font-bold ${getHealthColor(analysisResult.report.overall_health)}`}>
                      {analysisResult.report.overall_health.toFixed(1)}%
                    </span>
                    <span className={`text-xl ${darkMode ? 'text-gray-300' : 'text-gray-600'}`}>
                      {analysisResult.report.status}
                    </span>
                  </div>
                </div>

                {(() => {
                  const quality = analysisResult.quality || analysisResult.report?.quality_metrics || {};
                  const confidence = analysisResult.fusion?.analysis_confidence || analysisResult.report?.analysis_confidence;
                  const risks = analysisResult.report?.agronomic_risk || analysisResult.results?.cv?.agronomic_risk || {};
                  const issues = Array.isArray(quality.issues) ? quality.issues : [];
                  const warnings = [
                    ...(analysisResult.report?.warnings || []),
                    ...(analysisResult.plant_organs?.warnings || [])
                  ];

                  if (!quality.quality_score && !confidence && !Object.keys(risks).length && warnings.length === 0) {
                    return null;
                  }

                  return (
                    <div className={`${darkMode ? 'bg-slate-900/60 border-slate-700' : 'bg-slate-50 border-slate-200'} rounded-lg p-4 border`}>
                      <h3 className={`text-lg font-semibold ${textClass} mb-3 flex items-center gap-2`}>
                        <Cpu className="w-5 h-5 text-blue-500" />
                        Processing Quality
                      </h3>
                      <div className="grid grid-cols-2 md:grid-cols-4 gap-3">
                        <div className={`${darkMode ? 'bg-gray-800' : 'bg-white'} rounded p-3`}>
                          <p className={`text-xs ${darkMode ? 'text-gray-400' : 'text-gray-500'}`}>Frame Quality</p>
                          <p className={`text-2xl font-bold ${textClass}`}>{quality.quality_score?.toFixed?.(1) ?? '--'}</p>
                        </div>
                        <div className={`${darkMode ? 'bg-gray-800' : 'bg-white'} rounded p-3`}>
                          <p className={`text-xs ${darkMode ? 'text-gray-400' : 'text-gray-500'}`}>Confidence</p>
                          <p className={`text-2xl font-bold ${textClass}`}>{confidence?.toFixed?.(1) ?? '--'}%</p>
                        </div>
                        <div className={`${darkMode ? 'bg-gray-800' : 'bg-white'} rounded p-3`}>
                          <p className={`text-xs ${darkMode ? 'text-gray-400' : 'text-gray-500'}`}>Disease Risk</p>
                          <p className={`text-2xl font-bold ${darkMode ? 'text-orange-300' : 'text-orange-600'}`}>
                            {risks.disease_risk_score?.toFixed?.(1) ?? '--'}
                          </p>
                        </div>
                        <div className={`${darkMode ? 'bg-gray-800' : 'bg-white'} rounded p-3`}>
                          <p className={`text-xs ${darkMode ? 'text-gray-400' : 'text-gray-500'}`}>Yield Risk</p>
                          <p className={`text-2xl font-bold ${darkMode ? 'text-amber-300' : 'text-amber-600'}`}>
                            {risks.yield_risk_score?.toFixed?.(1) ?? '--'}
                          </p>
                        </div>
                      </div>
                      {(issues.length > 0 || warnings.length > 0) && (
                        <div className="mt-3 space-y-2">
                          {issues.length > 0 && (
                            <div className={`text-sm ${darkMode ? 'text-gray-300' : 'text-gray-700'}`}>
                              Issues: {issues.map((issue) => issue.replace(/_/g, ' ')).join(', ')}
                            </div>
                          )}
                          {warnings.slice(0, 3).map((warning, idx) => (
                            <div key={idx} className={`flex gap-2 text-sm ${darkMode ? 'text-amber-200' : 'text-amber-800'}`}>
                              <AlertTriangle className="w-4 h-4 flex-shrink-0 mt-0.5" />
                              <span>{warning}</span>
                            </div>
                          ))}
                        </div>
                      )}
                    </div>
                  );
                })()}

                {/* Unified plant organ analysis */}
                {analysisResult.plant_organs && (
                  <div className={`${darkMode ? 'bg-emerald-900/20' : 'bg-emerald-50'} rounded-lg p-4 border ${darkMode ? 'border-emerald-700' : 'border-emerald-200'}`}>
                    <h3 className={`text-lg font-semibold ${textClass} mb-3 flex items-center gap-2`}>
                      <FlaskConical className="w-5 h-5 text-emerald-600" />
                      Leaf, Stem, Fruit & Early Stress
                    </h3>
                    <div className="grid grid-cols-2 md:grid-cols-4 gap-3 mb-4">
                      <div className={`${darkMode ? 'bg-gray-800' : 'bg-white'} rounded p-3`}>
                        <p className={`text-xs ${darkMode ? 'text-gray-400' : 'text-gray-500'}`}>Early Risk</p>
                        <p className={`text-2xl font-bold ${darkMode ? 'text-orange-300' : 'text-orange-600'}`}>
                          {analysisResult.plant_organs.early_disease_risk_score?.toFixed(1)}
                        </p>
                        <p className={`text-xs ${darkMode ? 'text-gray-400' : 'text-gray-500'}`}>
                          {analysisResult.plant_organs.early_disease_risk_level}
                        </p>
                      </div>
                      <div className={`${darkMode ? 'bg-gray-800' : 'bg-white'} rounded p-3`}>
                        <p className={`text-xs ${darkMode ? 'text-gray-400' : 'text-gray-500'}`}>Leaf Canopy</p>
                        <p className={`text-2xl font-bold ${darkMode ? 'text-green-300' : 'text-green-600'}`}>
                          {analysisResult.plant_organs.coverage?.leaf_canopy_percentage?.toFixed(1)}%
                        </p>
                      </div>
                      <div className={`${darkMode ? 'bg-gray-800' : 'bg-white'} rounded p-3`}>
                        <p className={`text-xs ${darkMode ? 'text-gray-400' : 'text-gray-500'}`}>Stress In Canopy</p>
                        <p className={`text-2xl font-bold ${darkMode ? 'text-yellow-300' : 'text-yellow-600'}`}>
                          {analysisResult.plant_organs.coverage?.stress_in_canopy_percentage?.toFixed(1)}%
                        </p>
                      </div>
                      <div className={`${darkMode ? 'bg-gray-800' : 'bg-white'} rounded p-3`}>
                        <p className={`text-xs ${darkMode ? 'text-gray-400' : 'text-gray-500'}`}>Fruit Regions</p>
                        <p className={`text-2xl font-bold ${darkMode ? 'text-red-300' : 'text-red-600'}`}>
                          {analysisResult.plant_organs.organ_counts?.fruit_or_immature_fruit_regions || 0}
                        </p>
                      </div>
                    </div>
                    {analysisResult.plant_organs.reference_classifier && (
                      <div className={`${darkMode ? 'bg-gray-800 text-gray-200' : 'bg-white text-gray-700'} rounded p-3 mb-3 text-sm`}>
                        <div className="flex justify-between gap-3">
                          <span>PlantVillage reference match</span>
                          <strong>{analysisResult.plant_organs.reference_classifier.label}</strong>
                        </div>
                        <div className={`text-xs mt-1 ${darkMode ? 'text-gray-400' : 'text-gray-500'}`}>
                          Confidence: {analysisResult.plant_organs.reference_classifier.confidence?.toFixed(1)}%
                        </div>
                      </div>
                    )}
                    <div className="grid grid-cols-2 md:grid-cols-4 gap-2 text-sm">
                      {Object.entries(analysisResult.plant_organs.organ_counts || {}).map(([name, count]) => (
                        <div key={name} className={`${darkMode ? 'bg-gray-800 text-gray-300' : 'bg-white text-gray-700'} rounded px-3 py-2 flex justify-between`}>
                          <span>{name.replace(/_/g, ' ')}</span>
                          <strong>{count}</strong>
                        </div>
                      ))}
                    </div>
                  </div>
                )}

                {/* Apple Count Summary - only show for apple_count method */}
                {analysisResult.report.total_apples !== undefined && (
                  <>
                    {/* Main Count Stats */}
                    <div className={`${darkMode ? 'bg-gradient-to-br from-red-900 to-orange-900 bg-opacity-30' : 'bg-gradient-to-br from-red-50 to-orange-50'} rounded-lg p-6`}>
                      <h3 className={`text-lg font-semibold ${textClass} mb-3 flex items-center gap-2`}>
                        <Apple className="w-5 h-5 text-red-500" />
                        Apple Count
                      </h3>
                      <div className="grid grid-cols-4 gap-4">
                        <div className="text-center">
                          <p className={`text-3xl font-bold ${darkMode ? 'text-white' : 'text-gray-800'}`}>
                            {analysisResult.report.total_apples}
                          </p>
                          <p className={`text-xs ${darkMode ? 'text-gray-400' : 'text-gray-600'}`}>Total</p>
                        </div>
                        <div className="text-center">
                          <p className={`text-3xl font-bold ${darkMode ? 'text-green-400' : 'text-green-600'}`}>
                            {analysisResult.report.disease_summary?.healthy || 0}
                          </p>
                          <p className={`text-xs ${darkMode ? 'text-gray-400' : 'text-gray-600'}`}>Healthy</p>
                        </div>
                        <div className="text-center">
                          <p className={`text-3xl font-bold ${darkMode ? 'text-red-400' : 'text-red-600'}`}>
                            {analysisResult.report.disease_summary?.unhealthy || 0}
                          </p>
                          <p className={`text-xs ${darkMode ? 'text-gray-400' : 'text-gray-600'}`}>Unhealthy</p>
                        </div>
                        <div className="text-center">
                          <p className={`text-3xl font-bold ${darkMode ? 'text-yellow-400' : 'text-yellow-600'}`}>
                            {analysisResult.average_health_score?.toFixed(0) || analysisResult.report.overall_health?.toFixed(0) || 0}%
                          </p>
                          <p className={`text-xs ${darkMode ? 'text-gray-400' : 'text-gray-600'}`}>Avg Health</p>
                        </div>
                      </div>
                    </div>

                    {/* Color Distribution */}
                    {analysisResult.color_distribution && Object.keys(analysisResult.color_distribution).length > 0 && (
                      <div className={`${darkMode ? 'bg-gray-800' : 'bg-white'} rounded-lg p-4 border ${darkMode ? 'border-gray-700' : 'border-gray-200'}`}>
                        <h4 className={`text-sm font-semibold ${textClass} mb-3`}>Color Distribution</h4>
                        <div className="flex flex-wrap gap-2">
                          {Object.entries(analysisResult.color_distribution).map(([color, count]) => (
                            <span key={color} className={`px-3 py-1 rounded-full text-sm font-medium ${
                              color === 'red' ? 'bg-red-100 text-red-700 dark:bg-red-900/40 dark:text-red-300' :
                              color === 'green' ? 'bg-green-100 text-green-700 dark:bg-green-900/40 dark:text-green-300' :
                              color === 'yellow' ? 'bg-yellow-100 text-yellow-700 dark:bg-yellow-900/40 dark:text-yellow-300' :
                              color.includes('mixed') ? 'bg-orange-100 text-orange-700 dark:bg-orange-900/40 dark:text-orange-300' :
                              'bg-gray-100 text-gray-700 dark:bg-gray-700 dark:text-gray-300'
                            }`}>
                              {color === 'red' ? '🔴 Red' : color === 'green' ? '🟢 Green' : color === 'yellow' ? '🟡 Yellow' : color === 'mixed_red_green' ? '🟠 Red-Green' : color === 'mixed_red_yellow' ? '🟠 Red-Yellow' : color}: {count}
                            </span>
                          ))}
                        </div>
                      </div>
                    )}

                    {/* Individual Apple Details */}
                    {analysisResult.apples && analysisResult.apples.length > 0 && (
                      <div className={`${darkMode ? 'bg-gray-800' : 'bg-white'} rounded-lg p-4 border ${darkMode ? 'border-gray-700' : 'border-gray-200'}`}>
                        <h4 className={`text-sm font-semibold ${textClass} mb-3`}>Apple Details</h4>
                        <div className="grid grid-cols-1 md:grid-cols-2 gap-3 max-h-64 overflow-y-auto">
                          {analysisResult.apples.slice(0, 10).map((apple) => (
                            <div key={apple.id} className={`p-3 rounded-lg ${
                              apple.is_healthy
                                ? darkMode ? 'bg-green-900/20 border border-green-700' : 'bg-green-50 border border-green-200'
                                : darkMode ? 'bg-red-900/20 border border-red-700' : 'bg-red-50 border border-red-200'
                            }`}>
                              <div className="flex justify-between items-start mb-2">
                                <span className={`font-bold ${textClass}`}>Apple #{apple.id}</span>
                                <span className={`px-2 py-0.5 rounded text-xs font-bold ${
                                  apple.health_score >= 80 ? 'bg-green-500 text-white' :
                                  apple.health_score >= 50 ? 'bg-yellow-500 text-white' :
                                  'bg-red-500 text-white'
                                }`}>
                                  {apple.health_score?.toFixed(0) || 0}%
                                </span>
                              </div>
                              <div className={`text-xs ${darkMode ? 'text-gray-400' : 'text-gray-600'} space-y-1`}>
                                <div className="flex justify-between">
                                  <span>Color:</span>
                                  <span className="font-medium">{apple.color?.color_name || 'Unknown'}</span>
                                </div>
                                <div className="flex justify-between">
                                  <span>Ripeness:</span>
                                  <span className="font-medium">{apple.ripeness?.ripeness || 'Unknown'}</span>
                                </div>
                                <div className="flex justify-between">
                                  <span>Status:</span>
                                  <span className="font-medium">{apple.health_status || 'Unknown'}</span>
                                </div>
                                {apple.diseases && apple.diseases.length > 0 && (
                                  <div className="mt-2 pt-2 border-t border-gray-300 dark:border-gray-600">
                                    <span className="text-red-500 font-medium">Issues:</span>
                                    {apple.diseases.map((d, idx) => (
                                      <div key={idx} className="text-red-400 text-xs ml-2">• {d.name || d.name_persian}</div>
                                    ))}
                                  </div>
                                )}
                              </div>
                            </div>
                          ))}
                        </div>
                        {analysisResult.apples.length > 10 && (
                          <p className={`text-xs ${darkMode ? 'text-gray-500' : 'text-gray-400'} mt-2 text-center`}>
                            and {analysisResult.apples.length - 10} more apples...
                          </p>
                        )}
                      </div>
                    )}

                    {/* Disease Summary for Apples */}
                    {analysisResult.disease_summary && Object.keys(analysisResult.disease_summary).length > 0 && (
                      <div className={`${darkMode ? 'bg-red-900/20' : 'bg-red-50'} rounded-lg p-4 border ${darkMode ? 'border-red-700' : 'border-red-200'}`}>
                        <h4 className={`text-sm font-semibold ${darkMode ? 'text-red-300' : 'text-red-700'} mb-3`}>Detected Diseases</h4>
                        <div className="space-y-2">
                          {Object.entries(analysisResult.disease_summary).map(([disease, count]) => (
                            <div key={disease} className={`flex justify-between items-center p-2 rounded ${darkMode ? 'bg-red-900/30' : 'bg-red-100'}`}>
                              <span className={`text-sm ${darkMode ? 'text-red-200' : 'text-red-800'}`}>{disease}</span>
                              <span className={`px-2 py-0.5 rounded text-xs font-bold ${darkMode ? 'bg-red-700 text-red-100' : 'bg-red-200 text-red-800'}`}>
                                {count} apples
                              </span>
                            </div>
                          ))}
                        </div>
                      </div>
                    )}
                  </>
                )}

                {/* Disease Summary */}
                <div>
                  <h3 className={`text-lg font-semibold ${textClass} mb-3`}>{t('diseaseDetection')}</h3>
                  <div className="space-y-2">
                    {Object.entries(analysisResult.report.disease_summary).map(([disease, count]) => (
                      <div key={disease} className={`flex justify-between items-center p-3 ${darkMode ? 'bg-gray-700 bg-opacity-40' : 'bg-gray-50'} rounded-lg`}>
                        <span className={`font-medium capitalize ${textClass}`}>{disease.replace(/_/g, ' ')}</span>
                        <span className={`px-3 py-1 rounded-full text-sm font-bold ${
                          disease === 'healthy'
                            ? darkMode ? 'bg-green-900 bg-opacity-40 text-green-300' : 'bg-green-100 text-green-700'
                            : darkMode ? 'bg-red-900 bg-opacity-40 text-red-300' : 'bg-red-100 text-red-700'
                        }`}>
                          {count} {t('detected')}
                        </span>
                      </div>
                    ))}
                  </div>
                </div>

                {/* Damage Statistics */}
                {analysisResult.report.damaged_area_stats && (
                  <div>
                    <h3 className={`text-lg font-semibold ${textClass} mb-3`}>{t('damageAnalysis')}</h3>
                    <div className="grid grid-cols-2 gap-4">
                      <div className={`${darkMode ? 'bg-orange-900 bg-opacity-30' : 'bg-orange-50'} rounded-lg p-4`}>
                        <p className={`text-sm ${darkMode ? 'text-gray-400' : 'text-gray-600'}`}>{t('damagedAreas')}</p>
                        <p className={`text-2xl font-bold ${darkMode ? 'text-orange-400' : 'text-orange-600'}`}>
                          {analysisResult.report.damaged_area_stats.total_damaged_areas}
                        </p>
                      </div>
                      <div className={`${darkMode ? 'bg-red-900 bg-opacity-30' : 'bg-red-50'} rounded-lg p-4`}>
                        <p className={`text-sm ${darkMode ? 'text-gray-400' : 'text-gray-600'}`}>{t('damagePercentage')}</p>
                        <p className={`text-2xl font-bold ${darkMode ? 'text-red-400' : 'text-red-600'}`}>
                          {analysisResult.report.damaged_area_stats.damage_percentage.toFixed(1)}%
                        </p>
                      </div>
                    </div>
                  </div>
                )}

                {/* Recommendations */}
                {analysisResult.report.recommendations && analysisResult.report.recommendations.length > 0 && (
                  <div>
                    <h3 className={`text-lg font-semibold ${textClass} mb-3`}>{t('recommendations')}</h3>
                    <div className="space-y-2">
                      {analysisResult.report.recommendations.map((rec, idx) => (
                        <div key={idx} className={`flex gap-2 p-3 ${darkMode ? 'bg-blue-900 bg-opacity-30' : 'bg-blue-50'} rounded-lg`}>
                          <AlertTriangle className={`w-5 h-5 ${darkMode ? 'text-blue-400' : 'text-blue-600'} flex-shrink-0 mt-0.5`} />
                          <p className={`text-sm ${textClass}`}>{rec}</p>
                        </div>
                      ))}
                    </div>
                  </div>
                )}

                {/* Visualizations */}
                <div>
                  <h3 className={`text-lg font-semibold ${textClass} mb-3`}>{t('healthVisualizations')}</h3>
                  <div className="grid grid-cols-2 gap-4">
                    {/* Show visualization from scientific/custom detectors */}
                    {analysisResult.visualization && (
                      <div className="col-span-2">
                        <p className={`text-sm ${darkMode ? 'text-gray-400' : 'text-gray-600'} mb-2`}>Detection Result</p>
                        <img
                          src={`data:image/jpeg;base64,${analysisResult.visualization}`}
                          alt="Detection Result"
                          className={`w-full rounded-lg border-2 ${borderClass}`}
                        />
                      </div>
                    )}
                    {/* Show health map from YOLO detector */}
                    {analysisResult.visualizations?.health_map && (
                      <div>
                        <p className={`text-sm ${darkMode ? 'text-gray-400' : 'text-gray-600'} mb-2`}>{t('healthMap')}</p>
                        <img
                          src={`data:image/jpeg;base64,${analysisResult.visualizations.health_map}`}
                          alt={t('healthMap')}
                          className={`w-full rounded-lg border-2 ${borderClass}`}
                        />
                      </div>
                    )}
                    {analysisResult.visualizations?.contour_map && (
                      <div>
                        <p className={`text-sm ${darkMode ? 'text-gray-400' : 'text-gray-600'} mb-2`}>{t('contourMap')}</p>
                        <img
                          src={`data:image/jpeg;base64,${analysisResult.visualizations.contour_map}`}
                          alt={t('contourMap')}
                          className={`w-full rounded-lg border-2 ${borderClass}`}
                        />
                      </div>
                    )}
                  </div>
                </div>
              </div>
            ) : (
              <div className={`flex flex-col items-center justify-center h-64 ${darkMode ? 'text-gray-500' : 'text-gray-400'}`}>
                <Leaf className="w-16 h-16 mb-4" />
                <p className="text-lg">{t('uploadAnalyzeImage')}</p>
              </div>
            )}
          </div>
        </div>

        {/* Unified Vision Test Lab */}
        <div className={`mt-8 ${cardBgClass} rounded-xl shadow-lg p-6`}>
          <div className="flex flex-col md:flex-row md:items-center md:justify-between gap-4 mb-5">
            <div>
              <h2 className={`text-2xl font-bold ${textClass} flex items-center gap-2`}>
                <FlaskConical className="w-6 h-6 text-emerald-600" />
                Unified Vision Test Lab
              </h2>
              <p className={`text-sm ${darkMode ? 'text-gray-400' : 'text-gray-600'}`}>
                Real PlantVillage photos for healthy leaves, apple scab, black rot, cedar rust, and soybean leaves
              </p>
            </div>
            <button
              onClick={runTestSuite}
              disabled={runningTestSuite}
              className={`px-5 py-3 rounded-lg text-white font-semibold flex items-center justify-center gap-2 ${
                runningTestSuite ? 'bg-gray-400 cursor-not-allowed' : 'bg-emerald-600 hover:bg-emerald-700'
              }`}
            >
              {runningTestSuite ? <Loader className="w-4 h-4 animate-spin" /> : <PlayCircle className="w-4 h-4" />}
              Run Sample Tests
            </button>
          </div>

          <div className="grid grid-cols-1 md:grid-cols-3 gap-4 mb-6">
            {testSamples.map((sample) => (
              <div key={sample.id} className={`border ${borderClass} rounded-lg overflow-hidden ${darkMode ? 'bg-gray-800' : 'bg-white'}`}>
                <img
                  src={`data:image/jpeg;base64,${sample.image}`}
                  alt={sample.name}
                  className="w-full h-40 object-cover"
                />
                  <div className="p-3">
                    <h3 className={`font-semibold ${textClass}`}>{sample.name}</h3>
                    <p className={`text-xs ${darkMode ? 'text-emerald-300' : 'text-emerald-700'} mt-1`}>
                      Real dataset: {sample.source_dataset}
                    </p>
                    <p className={`text-xs ${darkMode ? 'text-gray-400' : 'text-gray-600'} mt-1`}>{sample.expected}</p>
                  </div>
                </div>
            ))}
          </div>

          {testResults.length > 0 && (
            <div className="grid grid-cols-1 lg:grid-cols-2 gap-5">
              {testResults.map((result) => {
                const organs = result.results?.plant_organs || {};
                const fusion = result.results?.fusion || {};
                return (
                  <div key={result.id} className={`border ${borderClass} rounded-lg overflow-hidden ${darkMode ? 'bg-gray-800' : 'bg-white'}`}>
                    <div className="grid grid-cols-2">
                      <div>
                        <p className={`text-xs px-3 py-2 ${darkMode ? 'text-gray-400 bg-gray-900' : 'text-gray-600 bg-gray-50'}`}>Original</p>
                        <img src={`data:image/jpeg;base64,${result.original}`} alt={`${result.name} original`} className="w-full h-48 object-cover" />
                      </div>
                      <div>
                        <p className={`text-xs px-3 py-2 ${darkMode ? 'text-gray-400 bg-gray-900' : 'text-gray-600 bg-gray-50'}`}>Processed</p>
                        <img src={`data:image/jpeg;base64,${result.visualization}`} alt={`${result.name} processed`} className="w-full h-48 object-cover" />
                      </div>
                    </div>
                    <div className="p-4">
                      <h3 className={`font-semibold ${textClass}`}>{result.name}</h3>
                      <div className="grid grid-cols-2 md:grid-cols-4 gap-2 mt-3 text-sm">
                        <div className={`${darkMode ? 'bg-gray-900' : 'bg-gray-50'} rounded p-2`}>
                          <p className="text-xs opacity-70">Health</p>
                          <p className="font-bold">{fusion.health_score?.toFixed(1) ?? '--'}%</p>
                        </div>
                        <div className={`${darkMode ? 'bg-gray-900' : 'bg-gray-50'} rounded p-2`}>
                          <p className="text-xs opacity-70">Early Risk</p>
                          <p className="font-bold">{organs.early_disease_risk_score?.toFixed(1) ?? '--'}</p>
                        </div>
                        <div className={`${darkMode ? 'bg-gray-900' : 'bg-gray-50'} rounded p-2`}>
                          <p className="text-xs opacity-70">Stress Regions</p>
                          <p className="font-bold">{organs.organ_counts?.stress_regions ?? 0}</p>
                        </div>
                        <div className={`${darkMode ? 'bg-gray-900' : 'bg-gray-50'} rounded p-2`}>
                          <p className="text-xs opacity-70">Fruit Regions</p>
                          <p className="font-bold">{organs.organ_counts?.fruit_or_immature_fruit_regions ?? 0}</p>
                        </div>
                      </div>
                      {(organs.warnings || []).slice(0, 2).map((warning, index) => (
                        <p key={index} className={`text-xs mt-2 ${darkMode ? 'text-yellow-300' : 'text-yellow-700'}`}>
                          {warning}
                        </p>
                      ))}
                      {organs.reference_classifier && (
                        <p className={`text-xs mt-2 ${darkMode ? 'text-blue-300' : 'text-blue-700'}`}>
                          Reference match: {organs.reference_classifier.label} ({organs.reference_classifier.confidence?.toFixed(1)}%)
                        </p>
                      )}
                      <p className={`text-xs mt-2 ${darkMode ? 'text-emerald-300' : 'text-emerald-700'}`}>
                        Dataset label: {result.dataset_label}
                      </p>
                    </div>
                  </div>
                );
              })}
            </div>
          )}
        </div>

        {/* Disease Info Cards */}
        <div className={`mt-8 ${cardBgClass} rounded-xl shadow-lg p-6`}>
          <h2 className={`text-2xl font-bold ${textClass} mb-4`}>{t('detectableDiseases')}</h2>
          <div className="grid grid-cols-1 md:grid-cols-2 gap-6">
            {/* Apple Diseases */}
            <div>
              <h3 className={`text-xl font-semibold mb-3 ${darkMode ? 'text-red-400' : 'text-red-600'}`}>🍎 {t('appleDiseases')}</h3>
              <ul className="space-y-2">
                <li className={`flex items-center gap-2 p-2 ${darkMode ? 'bg-green-900 bg-opacity-30' : 'bg-green-50'} rounded`}>
                  <CheckCircle className={`w-4 h-4 ${darkMode ? 'text-green-400' : 'text-green-600'}`} />
                  <span className={textClass}>{t('healthy')}</span>
                </li>
                <li className={`flex items-center gap-2 p-2 ${darkMode ? 'bg-red-900 bg-opacity-30' : 'bg-red-50'} rounded`}>
                  <AlertTriangle className={`w-4 h-4 ${darkMode ? 'text-red-400' : 'text-red-600'}`} />
                  <span className={textClass}>{t('appleScab')}</span>
                </li>
                <li className={`flex items-center gap-2 p-2 ${darkMode ? 'bg-red-900 bg-opacity-30' : 'bg-red-50'} rounded`}>
                  <AlertTriangle className={`w-4 h-4 ${darkMode ? 'text-red-400' : 'text-red-600'}`} />
                  <span className={textClass}>{t('blackRot')}</span>
                </li>
                <li className={`flex items-center gap-2 p-2 ${darkMode ? 'bg-red-900 bg-opacity-30' : 'bg-red-50'} rounded`}>
                  <AlertTriangle className={`w-4 h-4 ${darkMode ? 'text-red-400' : 'text-red-600'}`} />
                  <span className={textClass}>{t('cedarAppleRust')}</span>
                </li>
                <li className={`flex items-center gap-2 p-2 ${darkMode ? 'bg-red-900 bg-opacity-30' : 'bg-red-50'} rounded`}>
                  <AlertTriangle className={`w-4 h-4 ${darkMode ? 'text-red-400' : 'text-red-600'}`} />
                  <span className={textClass}>{t('powderyMildew')}</span>
                </li>
              </ul>
            </div>

            {/* Soybean Diseases */}
            <div>
              <h3 className={`text-xl font-semibold mb-3 ${darkMode ? 'text-green-400' : 'text-green-600'}`}>🌱 {t('soybeanDiseases')}</h3>
              <ul className="space-y-2">
                <li className={`flex items-center gap-2 p-2 ${darkMode ? 'bg-green-900 bg-opacity-30' : 'bg-green-50'} rounded`}>
                  <CheckCircle className={`w-4 h-4 ${darkMode ? 'text-green-400' : 'text-green-600'}`} />
                  <span className={textClass}>{t('healthy')}</span>
                </li>
                <li className={`flex items-center gap-2 p-2 ${darkMode ? 'bg-red-900 bg-opacity-30' : 'bg-red-50'} rounded`}>
                  <AlertTriangle className={`w-4 h-4 ${darkMode ? 'text-red-400' : 'text-red-600'}`} />
                  <span className={textClass}>{t('bacterialBlight')}</span>
                </li>
                <li className={`flex items-center gap-2 p-2 ${darkMode ? 'bg-red-900 bg-opacity-30' : 'bg-red-50'} rounded`}>
                  <AlertTriangle className={`w-4 h-4 ${darkMode ? 'text-red-400' : 'text-red-600'}`} />
                  <span className={textClass}>{t('caterpillar')}</span>
                </li>
                <li className={`flex items-center gap-2 p-2 ${darkMode ? 'bg-red-900 bg-opacity-30' : 'bg-red-50'} rounded`}>
                  <AlertTriangle className={`w-4 h-4 ${darkMode ? 'text-red-400' : 'text-red-600'}`} />
                  <span className={textClass}>{t('diabroticaSpeciosa')}</span>
                </li>
                <li className={`flex items-center gap-2 p-2 ${darkMode ? 'bg-red-900 bg-opacity-30' : 'bg-red-50'} rounded`}>
                  <AlertTriangle className={`w-4 h-4 ${darkMode ? 'text-red-400' : 'text-red-600'}`} />
                  <span className={textClass}>{t('downyMildew')}</span>
                </li>
                <li className={`flex items-center gap-2 p-2 ${darkMode ? 'bg-red-900 bg-opacity-30' : 'bg-red-50'} rounded`}>
                  <AlertTriangle className={`w-4 h-4 ${darkMode ? 'text-red-400' : 'text-red-600'}`} />
                  <span className={textClass}>{t('mosaicVirus')}</span>
                </li>
                <li className={`flex items-center gap-2 p-2 ${darkMode ? 'bg-red-900 bg-opacity-30' : 'bg-red-50'} rounded`}>
                  <AlertTriangle className={`w-4 h-4 ${darkMode ? 'text-red-400' : 'text-red-600'}`} />
                  <span className={textClass}>{t('powderyMildew')}</span>
                </li>
                <li className={`flex items-center gap-2 p-2 ${darkMode ? 'bg-red-900 bg-opacity-30' : 'bg-red-50'} rounded`}>
                  <AlertTriangle className={`w-4 h-4 ${darkMode ? 'text-red-400' : 'text-red-600'}`} />
                  <span className={textClass}>{t('rust')}</span>
                </li>
              </ul>
            </div>
          </div>
        </div>
        </details>
      </div>
    </div>
  );
};

export default CropHealthMonitor;
