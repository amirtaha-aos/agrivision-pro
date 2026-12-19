import React, { lazy, Suspense, useState, useEffect, useCallback } from 'react';
import FarmScanner from './FarmScanner';
import { readPreference, savePreference } from './preferences';
import StartupWelcome from './StartupWelcome';
import CloudSession from './CloudSession';
import { Plane, Leaf, Map, Settings as SettingsIcon, Moon, Sun, Globe, MapPinned, ScanLine } from 'lucide-react';
import { getTranslation } from './translations';

const AgriculturalDroneDashboard = lazy(() => import('./AgriculturalDroneDashboard'));
const CropHealthMonitor = lazy(() => import('./CropHealthMonitor'));
const FarmAddressMap = lazy(() => import('./FarmAddressMap'));
const LiveCropView = lazy(() => import('./LiveCropView'));

class ViewBoundary extends React.Component {
  state = { failed: false };
  static getDerivedStateFromError() { return { failed: true }; }

  render() {
    if (!this.state.failed) return this.props.children;
    return <main className="p-6" role="alert">
      <p>This view could not load. Check the connection and reload the dashboard.</p>
      <button className="mt-3 rounded-lg bg-emerald-950 px-4 py-2 text-white"
        onClick={() => window.location.reload()}>Reload dashboard</button>
    </main>;
  }
}

const LANGUAGES = [
  { code: 'en', name: 'English', flag: '🇬🇧' },
  { code: 'zh', name: '中文', flag: '🇨🇳' },
  { code: 'ru', name: 'Русский', flag: '🇷🇺' },
  { code: 'es', name: 'Español', flag: '🇪🇸' }
];
const WELCOME_KEY = 'agrivision-welcome-seen';

function currentView() {
  const view = new URLSearchParams(window.location.search).get('view');
  return ['drone', 'health', 'scanner', 'map', 'live'].includes(view) ? view : 'scanner';
}

function App() {
  const [activeView, setActiveView] = useState(currentView);
  useEffect(() => {
    const onHistory = () => setActiveView(currentView());
    window.addEventListener('popstate', onHistory);
    return () => window.removeEventListener('popstate', onHistory);
  }, []);

  function navigate(view) {
    if (view === activeView) return;
    const url = new URL(window.location.href);
    url.searchParams.set('view', view);
    for (const key of ['sample', 'model', 'reference']) url.searchParams.delete(key);
    window.history.pushState(null, '', url.href);
    setActiveView(view);
  }

  const [showSettings, setShowSettings] = useState(false);
  const [showWelcome, setShowWelcome] = useState(() =>
    activeView !== 'live' && readPreference(WELCOME_KEY) !== '1');

  // Load settings from localStorage or use defaults
  const [darkMode, setDarkMode] = useState(() => {
    const saved = readPreference('darkMode');
    return saved === 'true';
  });

  const [languagePreference, setLanguage] = useState(() => readPreference('language'));
  const language = LANGUAGES.find(option => option.code === languagePreference)?.code ?? 'en';

  // Save settings to localStorage
  useEffect(() => {
    savePreference('darkMode', JSON.stringify(darkMode));
    savePreference('language', language);
  }, [darkMode, language]);

  useEffect(() => {
    if (!showWelcome) return;
    function syncWelcome(event) {
      if (event.key === WELCOME_KEY && event.newValue === '1') setShowWelcome(false);
    }
    window.addEventListener('storage', syncWelcome);
    return () => window.removeEventListener('storage', syncWelcome);
  }, [showWelcome]);

  const t = (key) => getTranslation(language, key);
  const finishWelcome = useCallback(() => {
    savePreference(WELCOME_KEY, '1');
    setShowWelcome(false);
  }, []);

  if (showWelcome) {
    return <StartupWelcome darkMode={darkMode} greeting={t('welcome_to')}
      message={t('modern_farming')} onComplete={finishWelcome} />;
  }

  const bgClass = darkMode ? 'bg-gray-900' : 'bg-gray-50';
  const navBgClass = darkMode
    ? 'bg-gray-800/80 border-gray-700'
    : 'bg-white/75 border-green-500/60';
  const textClass = darkMode ? 'text-gray-100' : 'text-gray-800';
  const cardBgClass = darkMode ? 'bg-gray-800' : 'bg-emerald-50/90';

  return (
    <div className={`agrivision-glass-theme ${darkMode ? 'theme-dark' : 'theme-light'} min-h-screen ${bgClass} ${textClass} transition-colors duration-200`}>
      <CloudSession />
      {/* Top Navigation Bar */}
      <nav className={`${navBgClass} shadow-md border-b-2 sticky top-0 z-50 transition-colors duration-200 backdrop-blur-xl`}>
        <div className="max-w-7xl mx-auto px-2 sm:px-4 lg:px-8">
          <div className="flex justify-between items-center gap-2 h-16">
            {/* Logo */}
            <div className="flex items-center gap-2 shrink-0">
              <Plane className="w-7 h-7 text-emerald-800" />
              <h1 className={`hidden md:block text-xl xl:text-2xl font-bold ${textClass}`}>{t('appName')}</h1>
            </div>

            {/* Navigation Tabs */}
            <div className="flex items-center gap-1 lg:gap-2 min-w-0">
              <button
                onClick={() => navigate('drone')}
                aria-label={t('droneControl')}
                title={t('droneControl')}
                aria-pressed={activeView === 'drone'}
                className={`flex items-center gap-2 px-3 lg:px-4 py-2 rounded-lg font-medium transition-all ${
                  activeView === 'drone'
                    ? 'bg-emerald-950 text-emerald-50 shadow-lg'
                    : darkMode
                    ? 'bg-gray-700 text-gray-200 hover:bg-gray-600'
                    : 'bg-emerald-100/70 text-emerald-950 hover:bg-emerald-200/80'
                }`}
              >
                <Plane className="w-4 h-4" />
                <span className="hidden lg:inline">{t('droneControl')}</span>
              </button>

              <button
                onClick={() => navigate('health')}
                aria-label={t('cropHealth')}
                title={t('cropHealth')}
                aria-pressed={activeView === 'health'}
                className={`flex items-center gap-2 px-3 lg:px-4 py-2 rounded-lg font-medium transition-all ${
                  activeView === 'health'
                    ? 'bg-emerald-950 text-emerald-50 shadow-lg'
                    : darkMode
                    ? 'bg-gray-700 text-gray-200 hover:bg-gray-600'
                    : 'bg-emerald-100/70 text-emerald-950 hover:bg-emerald-200/80'
                }`}
              >
                <Leaf className="w-4 h-4" />
                <span className="hidden lg:inline">{t('cropHealth')}</span>
              </button>

              <button
                onClick={() => navigate('scanner')}
                aria-label={t('farmScanner')}
                title={t('farmScanner')}
                aria-pressed={activeView === 'scanner'}
                className={`flex items-center gap-2 px-3 lg:px-4 py-2 rounded-lg font-medium transition-all ${
                  activeView === 'scanner'
                    ? 'bg-emerald-950 text-emerald-50 shadow-lg'
                    : darkMode
                    ? 'bg-gray-700 text-gray-200 hover:bg-gray-600'
                    : 'bg-emerald-100/70 text-emerald-950 hover:bg-emerald-200/80'
                }`}
              >
                <Map className="w-4 h-4" />
                <span className="hidden lg:inline">{t('farmScanner')}</span>
              </button>

              <button
                onClick={() => navigate('map')}
                aria-label={t('farmAddressMapNav')}
                title={t('farmAddressMapNav')}
                aria-pressed={activeView === 'map'}
                className={`flex items-center gap-2 px-3 lg:px-4 py-2 rounded-lg font-medium transition-all ${
                  activeView === 'map'
                    ? 'bg-emerald-950 text-emerald-50 shadow-lg'
                    : darkMode
                    ? 'bg-gray-700 text-gray-200 hover:bg-gray-600'
                    : 'bg-emerald-100/70 text-emerald-950 hover:bg-emerald-200/80'
                }`}
              >
                <MapPinned className="w-4 h-4" />
                <span className="hidden lg:inline">{t('farmAddressMapNav')}</span>
              </button>

              {/* Settings Button */}
              <button onClick={() => navigate('live')} title="Live inspection"
                aria-label="Live inspection" aria-pressed={activeView === 'live'}
                className={`flex items-center gap-2 px-3 py-2 rounded-lg font-medium ${activeView === 'live' ? 'bg-emerald-950 text-emerald-50' : darkMode ? 'bg-gray-700 text-gray-200' : 'bg-emerald-100/70 text-emerald-950'}`}>
                <ScanLine className="w-4 h-4" /><span className="hidden lg:inline">Live inspection</span>
              </button>
              <button
                onClick={() => setShowSettings(!showSettings)}
                aria-label={t('settings')}
                aria-expanded={showSettings}
                className={`flex items-center gap-2 px-3 lg:px-4 py-2 rounded-lg font-medium transition-all lg:ml-2 ${
                  showSettings
                    ? 'bg-emerald-950 text-emerald-50 shadow-lg'
                    : darkMode
                    ? 'bg-gray-700 text-gray-200 hover:bg-gray-600'
                    : 'bg-emerald-100/70 text-emerald-950 hover:bg-emerald-200/80'
                }`}
              >
                <SettingsIcon className="w-4 h-4" />
                <span className="hidden lg:inline">{t('settings')}</span>
              </button>
            </div>
          </div>
        </div>
      </nav>

      {/* Settings Panel */}
      {showSettings && (
        <div className="fixed inset-0 bg-black bg-opacity-50 z-50 flex items-center justify-center p-4">
          <div role="dialog" aria-modal="true" aria-labelledby="settings-title" className={`${cardBgClass} border border-emerald-200/70 backdrop-blur-2xl rounded-xl shadow-2xl max-w-md w-full p-6 ${textClass}`}>
            <div className="flex items-center justify-between mb-6">
              <h2 id="settings-title" className="text-2xl font-bold flex items-center gap-2">
                <SettingsIcon className="w-6 h-6 text-blue-500" />
                {t('settingsTitle')}
              </h2>
              <button
                onClick={() => setShowSettings(false)}
                aria-label={t('closeSettings')}
                className={`p-2 rounded-lg ${darkMode ? 'hover:bg-gray-700' : 'hover:bg-gray-100'}`}
              >
                ✕
              </button>
            </div>

            {/* Dark Mode Toggle */}
            <div className="mb-6">
              <label className="flex items-center justify-between p-4 rounded-lg border border-gray-300 dark:border-gray-600 cursor-pointer hover:bg-gray-50 dark:hover:bg-gray-700 transition-colors">
                <div className="flex items-center gap-3">
                  {darkMode ? <Moon className="w-5 h-5 text-blue-500" /> : <Sun className="w-5 h-5 text-yellow-500" />}
                  <span className="font-medium">{t('darkMode')}</span>
                </div>
                <div className="relative">
                  <input
                    type="checkbox"
                    checked={darkMode}
                    onChange={(e) => setDarkMode(e.target.checked)}
                    className="sr-only"
                  />
                  <div className={`w-12 h-6 rounded-full transition-colors ${darkMode ? 'bg-blue-500' : 'bg-gray-300'}`}>
                    <div className={`w-5 h-5 bg-white rounded-full shadow-md transform transition-transform ${darkMode ? 'translate-x-6' : 'translate-x-1'} mt-0.5`}></div>
                  </div>
                </div>
              </label>
            </div>

            {/* Language Selection */}
            <div className="mb-6">
              <label className="block text-sm font-medium mb-3 flex items-center gap-2">
                <Globe className="w-5 h-5 text-green-500" />
                {t('language')}
              </label>
              <div className="space-y-2">
                {LANGUAGES.map(lang => (
                  <button
                    key={lang.code}
                    onClick={() => setLanguage(lang.code)}
                    className={`w-full p-3 rounded-lg flex items-center gap-3 transition-all ${
                      language === lang.code
                        ? 'bg-green-500 text-white shadow-lg'
                        : darkMode
                        ? 'bg-gray-700 hover:bg-gray-600'
                        : 'bg-gray-100 hover:bg-gray-200'
                    }`}
                  >
                    <span className="text-2xl">{lang.flag}</span>
                    <span className="font-medium">{lang.name}</span>
                    {language === lang.code && (
                      <span className="ml-auto">✓</span>
                    )}
                  </button>
                ))}
              </div>
            </div>

            {/* Close Button */}
            <button
              onClick={() => setShowSettings(false)}
              className="w-full py-3 bg-emerald-950 text-emerald-50 rounded-lg font-medium hover:bg-emerald-900 transition-colors"
            >
              {t('closeSettings')}
            </button>
          </div>
        </div>
      )}

      <ViewBoundary key={activeView}>
        <Suspense fallback={<div role="status" className="p-6">Loading view…</div>}>
          {activeView === 'live' && <LiveCropView language={language} darkMode={darkMode} />}
          {activeView === 'drone' && <AgriculturalDroneDashboard darkMode={darkMode} language={language} t={t} />}
          {activeView === 'health' && <CropHealthMonitor darkMode={darkMode} language={language} t={t} />}
          {activeView === 'scanner' && <FarmScanner darkMode={darkMode} language={language} t={t} />}
          {activeView === 'map' && <FarmAddressMap darkMode={darkMode} language={language} t={t} />}
        </Suspense>
      </ViewBoundary>
    </div>
  );
}

export default App;
