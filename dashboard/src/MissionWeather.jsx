import React, { useEffect, useMemo, useState } from 'react';
import { createPortal } from 'react-dom';
import { CloudRain, Pause, Play, RefreshCw, Wind } from 'lucide-react';
import WindStreams from './WindStreams';
import { paintWeatherOverlay } from './weatherOverlay';
import {
  fetchMissionForecast, forecastAtPoint, forecastRegion, FORECAST_REFRESH_MS, missionCenter,
  precipitationColor, WEATHER_SPACING, windColor, windDirection,
} from './weatherForecast';

const value = (amount, unit) => amount == null ? '—' : `${amount.toFixed(1)} ${unit}`;
const layers = [['wind', 'Wind'], ['rain', 'Precipitation'], ['off', 'Off']];
const upcomingHours = forecast => (forecast?.hours ?? []).filter(hour => hour.time > Date.now()).slice(0, 12);

function useForecast(lat, lon) {
  const key = `${lat},${lon}`;
  const [revision, setRevision] = useState(0);
  const [state, setState] = useState(null);

  useEffect(() => {
    const controller = new AbortController();
    const timeout = window.setTimeout(() => {
      controller.abort();
      setState(previous => ({ key, status: 'error', forecast: previous?.key === key ? previous.forecast : null }));
    }, 12000);
    setState(previous => ({ key, status: 'loading', forecast: previous?.key === key ? previous.forecast : null }));
    fetchMissionForecast({ lat, lon }, controller.signal).then(forecast => {
      if (!controller.signal.aborted) setState({ key, status: 'ready', forecast });
    }).catch(() => {
      if (!controller.signal.aborted) {
        setState(previous => ({ key, status: 'error', forecast: previous?.key === key ? previous.forecast : null }));
      }
    }).finally(() => window.clearTimeout(timeout));
    return () => {
      controller.abort();
      window.clearTimeout(timeout);
    };
  }, [lat, lon, key, revision]);

  useEffect(() => {
    const timer = window.setInterval(() => setRevision(index => index + 1), FORECAST_REFRESH_MS);
    return () => window.clearInterval(timer);
  }, []);

  return { ...(state?.key === key ? state : { status: 'loading' }), refresh: () => setRevision(index => index + 1) };
}

function WeatherLayer({ viewer, Cesium, forecast, time, layer, gustLimit }) {
  useEffect(() => {
    if (!viewer || viewer.isDestroyed() || !forecast || !time || layer === 'off') return undefined;
    const entities = [];
    const add = definition => entities.push(viewer.entities.add(definition));
    const overlay = paintWeatherOverlay(forecast.cells, time, layer, gustLimit);
    if (overlay) add({ rectangle: {
      coordinates: Cesium.Rectangle.fromDegrees(overlay.west, overlay.south, overlay.east, overlay.north),
      material: new Cesium.ImageMaterialProperty({ image: overlay.image, transparent: true }),
    } });
    if (layer === 'wind') for (const cell of forecast.cells) {
      const hour = cell.hours.find(entry => entry.time === time);
      if (hour?.direction != null && hour.wind >= 0.5) {
        const latRadians = Cesium.Math.toRadians(cell.lat);
        const toward = Cesium.Math.toRadians(hour.direction + 180);
        const dLon = Math.sin(toward) * 0.055;
        const dLat = Math.cos(toward) * 0.055 * Math.cos(latRadians);
        add({ polyline: {
          positions: Cesium.Cartesian3.fromDegreesArray([cell.lon - dLon, cell.lat - dLat, cell.lon + dLon, cell.lat + dLat]),
          clampToGround: true,
          width: 6,
          material: new Cesium.PolylineArrowMaterialProperty(Cesium.Color.WHITE.withAlpha(0.65)),
        } });
      }
    }
    viewer.scene.requestRender();
    return () => {
      if (!viewer.isDestroyed()) {
        entities.forEach(entity => viewer.entities.remove(entity));
        viewer.scene.requestRender();
      }
    };
  }, [viewer, Cesium, forecast, time, layer, gustLimit]);
  return null;
}

function Legend({ items }) {
  return <div className="flex flex-wrap gap-x-3 gap-y-1 text-xs">
    {items.map(([color, label]) => <span key={color} className="inline-flex items-center gap-1.5">
      <span className="h-2.5 w-2.5 rounded-sm" style={{ backgroundColor: color }} />{label}
    </span>)}
  </div>;
}

export default function MissionWeather({ boundary, location, source, onSourceChange, viewer, Cesium,
  mapControls, mapTimeline, windCanvas, panelClass }) {
  const [layer, setLayer] = useState('wind');
  const [gustInput, setGustInput] = useState('10');
  const [selectedTime, setSelectedTime] = useState(null);
  const [playing, setPlaying] = useState(false);
  const [showStreams, setShowStreams] = useState(true);
  const center = missionCenter(boundary);
  const usingMission = source === 'mission' && center;
  const point = usingMission ? center : location;
  const { lat: pointLat, lon: pointLon } = point;
  const region = forecastRegion(pointLat, pointLon);
  const { status, forecast, refresh } = useForecast(region.lat, region.lon);
  const city = useMemo(() => forecastAtPoint(forecast?.cells, { lat: pointLat, lon: pointLon }), [forecast, pointLat, pointLon]);
  const timezone = city?.timezone || 'UTC';
  const hours = upcomingHours(city);
  const selected = hours.find(hour => hour.time === selectedTime) ?? hours[0];
  const limit = Number(gustInput);
  const gustLimit = limit >= 1 && limit <= 50 ? limit : 10;
  const firstGust = hours.find(hour => hour.gust != null && hour.gust >= gustLimit);
  const firstWet = hours.find(hour => hour.precipitation != null && hour.precipitation >= 0.1);
  const firstWetChance = hours.find(hour => hour.probability != null && hour.probability >= 60);
  const dateTime = new Intl.DateTimeFormat('en', {
    timeZone: timezone, weekday: 'short', hour: '2-digit', minute: '2-digit', hourCycle: 'h23',
  });
  const format = time => dateTime.format(time);
  useEffect(() => {
    if (!viewer || !forecast || layer === 'off') return undefined;
    const marker = viewer.entities.add({
      name: 'Forecast point',
      position: Cesium.Cartesian3.fromDegrees(pointLon, pointLat),
      point: { pixelSize: 11, color: Cesium.Color.fromCssColorString('#67e8f9'), outlineColor: Cesium.Color.BLACK,
        outlineWidth: 2, heightReference: Cesium.HeightReference.CLAMP_TO_GROUND },
    });
    return () => { if (!viewer.isDestroyed()) viewer.entities.remove(marker); };
  }, [viewer, Cesium, forecast, layer, pointLat, pointLon]);

  useEffect(() => {
    if (!playing || !city) return undefined;
    const timer = window.setInterval(() => {
      const playable = upcomingHours(city);
      if (!playable.length) return;
      setSelectedTime(previous => {
        const index = Math.max(0, playable.findIndex(hour => hour.time === previous));
        return playable[(index + 1) % playable.length].time;
      });
    }, 1000);
    return () => window.clearInterval(timer);
  }, [city, playing]);

  function chooseHour(hour) {
    setPlaying(false);
    setSelectedTime(hour.time);
  }
  function focusForecastArea() {
    const radius = WEATHER_SPACING * 2.5;
    const west = region.lon - radius;
    const east = region.lon + radius;
    const destination = Cesium.Rectangle.fromDegrees(west < -180 ? west + 360 : west,
      Math.max(-90, region.lat - radius), east > 180 ? east - 360 : east, Math.min(90, region.lat + radius));
    viewer.camera.flyTo({ destination, orientation: { heading: 0, pitch: -Math.PI / 2, roll: 0 }, duration: 1.2 });
  }
  function focusForecastSite(nextSource = source) {
    if (nextSource === 'mission' && center) {
      const positions = Cesium.Cartesian3.fromDegreesArray(boundary.flatMap(({ lon, lat }) => [lon, lat]));
      viewer.camera.flyToBoundingSphere(Cesium.BoundingSphere.fromPoints(positions), {
        duration: 0.8, offset: new Cesium.HeadingPitchRange(0, -Math.PI / 2, 0),
      });
    } else {
      viewer.camera.flyTo({ destination: Cesium.Cartesian3.fromDegrees(location.lon, location.lat, 2500), duration: 0.8 });
    }
  }

  const controls = mapControls && createPortal(<div className="glass-floating-panel max-w-full rounded-xl px-3 py-2 text-gray-900">
    <div className="flex flex-wrap items-center gap-1.5" aria-label="Weather map layer" role="group">
      {layers.map(([id, name]) => <button type="button" key={id} onClick={() => setLayer(id)} aria-pressed={layer === id}
        className={`rounded-md px-2 py-1 text-xs font-semibold ${layer === id ? 'bg-emerald-950 text-white' : 'hover:bg-emerald-100'}`}>
        {name}
      </button>)}
    </div>
    {layer !== 'off' && <div className="mt-1.5 space-y-1 text-xs">
      {selected && <p className="font-semibold">{format(selected.time)} · {layer === 'wind'
        ? `Gust ${value(selected.gust, 'm/s')} · from ${windDirection(selected.direction)}`
        : value(selected.precipitation, 'mm/h')}</p>}
      {layer === 'wind' ? <Legend items={[[windColor(0, gustLimit), 'Below watch'],
        [windColor(gustLimit * 0.75, gustLimit), 'Approaching limit'], [windColor(gustLimit, gustLimit), 'Gust alert']]} />
        : <Legend items={[[precipitationColor(0.1), '0.1–<1'], [precipitationColor(1), '1–<4'], [precipitationColor(4), '4+ mm/h']]} />}
      {viewer && <div className="flex gap-3 pt-1">
        <button type="button" className="underline" onClick={focusForecastArea}>Regional view</button>
        <button type="button" className="underline" onClick={() => focusForecastSite()}>Site view</button>
        {layer === 'wind' && <label className="inline-flex items-center gap-1.5">
          <input type="checkbox" checked={showStreams} onChange={event => setShowStreams(event.target.checked)} />Wind streams
        </label>}
      </div>}
    </div>}
  </div>, mapControls);

  const timeline = mapTimeline && selected && layer !== 'off' && createPortal(
    <div className="rounded-2xl border border-emerald-300/30 bg-emerald-950/90 p-3 text-white shadow-lg backdrop-blur-md" aria-label="Forecast timeline">
      <div className="flex items-center gap-3">
        <button type="button" aria-label={playing ? 'Pause forecast' : 'Play forecast'} disabled={hours.length < 2}
          onClick={() => setPlaying(active => !active)} className="rounded-full bg-emerald-100 p-2 text-emerald-950 disabled:opacity-50">
          {playing ? <Pause size={16} aria-hidden="true" /> : <Play size={16} aria-hidden="true" />}
        </button>
        <div className="min-w-0 flex-1">
          <div className="flex items-center justify-between gap-2 text-xs">
            <span className="font-semibold">{format(selected.time)}</span>
            <span className="truncate text-emerald-100/85">{timezone}</span>
          </div>
          <input type="range" min="0" max={hours.length - 1} step="1" value={hours.indexOf(selected)}
            aria-label="Forecast hour" aria-valuetext={format(selected.time)} onChange={event => chooseHour(hours[Number(event.target.value)])}
            className="block w-full accent-emerald-300" />
          <div className="flex justify-between text-[10px] text-emerald-100/85">
            {hours.filter((_, index) => index === 0 || index % 3 === 0 || index === hours.length - 1)
              .map(hour => <span key={hour.time}>{format(hour.time).slice(-5)}</span>)}
          </div>
        </div>
      </div>
    </div>, mapTimeline);

  return <>
    {controls}
    {timeline}
    <WeatherLayer viewer={viewer} Cesium={Cesium} forecast={forecast} time={selected?.time} layer={layer} gustLimit={gustLimit} />
    <WindStreams canvas={windCanvas} viewer={viewer} Cesium={Cesium} forecast={forecast} time={selected?.time}
      enabled={showStreams && layer === 'wind'} />
    <section aria-labelledby="mission-forecast-title" className={`mt-6 rounded-3xl border p-4 sm:p-6 ${panelClass}`}>
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div>
          <h2 id="mission-forecast-title" className="flex items-center gap-2 text-xl font-bold"><Wind size={22} aria-hidden="true" />Mission weather forecast</h2>
          <p className="mt-1 text-sm opacity-75">{usingMission ? 'Mission boundary center' : location.label} · {hours.length ? `Next ${hours.length} hours` : 'Hourly forecast'} · {timezone}</p>
        </div>
        <button type="button" onClick={refresh} disabled={status === 'loading'} className="inline-flex items-center gap-2 rounded-lg border border-emerald-500/40 px-3 py-2 text-sm disabled:opacity-50">
          <RefreshCw size={15} aria-hidden="true" /> Refresh forecast
        </button>
      </div>
      <div className="mt-4 flex flex-wrap gap-4 text-sm">
        {center && <label className="flex flex-wrap items-center gap-2">Forecast location
          <select value={source} onChange={event => {
            onSourceChange(event.target.value);
            if (viewer) focusForecastSite(event.target.value);
          }} className="rounded-md border border-emerald-500/40 bg-emerald-50 px-2 py-1 text-emerald-950">
            <option value="mission">Mission area</option>
            <option value="map">Map selection</option>
          </select>
        </label>}
        <label className="flex flex-wrap items-center gap-2">Gust alert limit (m/s)
          <input type="number" min="1" max="50" step="0.5" value={gustInput}
            onChange={event => setGustInput(event.target.value)} onBlur={() => setGustInput(String(gustLimit))}
            className="w-20 rounded-md border border-emerald-500/40 bg-emerald-50 px-2 py-1 text-emerald-950" />
        </label>
      </div>
      {status === 'error' && <p role="alert" className="mt-4 rounded-lg border border-amber-500/60 p-3 text-sm">
        {forecast ? 'Refresh failed. Showing the last forecast below. Check its update time.' : 'Forecast unavailable. Try refreshing when the weather service is reachable.'}
      </p>}
      {status === 'loading' && <p role="status" className="mt-4 text-sm">Loading hourly weather forecast…</p>}
      {forecast && hours.length === 0 && <p role="status" className="mt-4 text-sm">No future hours remain in the last forecast. Refresh to check for an update.</p>}
      {hours.length > 0 && <>
        <div className="my-4 grid gap-3 sm:grid-cols-2">
          <div className={`rounded-xl border p-3 ${firstGust ? 'border-red-500/60' : 'border-emerald-500/35'}`}>
            <h3 className="flex items-center gap-2 text-sm font-semibold"><Wind size={16} aria-hidden="true" />Gust alert</h3>
            <p className="mt-1 text-sm">{firstGust ? `${format(firstGust.time)} · ${value(firstGust.gust, 'm/s')}` :
              hours.every(hour => hour.gust !== null) ? `Below ${gustLimit} m/s throughout this forecast` : 'No threshold crossing in available gust values'}</p>
          </div>
          <div className={`rounded-xl border p-3 ${firstWet || firstWetChance ? 'border-sky-500/65' : 'border-emerald-500/35'}`}>
            <h3 className="flex items-center gap-2 text-sm font-semibold"><CloudRain size={16} aria-hidden="true" />Precipitation</h3>
            <p className="mt-1 text-sm">{firstWet ? `${format(firstWet.time)} · ${value(firstWet.precipitation, 'mm/h')}` :
              hours.every(hour => hour.precipitation !== null) ? 'Below 0.1 mm/h throughout this forecast' : 'No measurable precipitation in available values'}</p>
            {firstWetChance && <p className="mt-1 text-xs opacity-80">First chance of 60% or more · {format(firstWetChance.time)} ({Math.round(firstWetChance.probability)}%)</p>}
          </div>
        </div>
        {selected && <dl className="mb-4 grid grid-cols-2 gap-3 rounded-xl border border-emerald-500/25 px-3 py-3 sm:grid-cols-5" aria-label="Selected hour details">
          {[[format(selected.time), 'Selected hour'], [value(selected.temperature, '°C'), 'Temperature'],
            [value(selected.wind80, 'm/s'), 'Wind at 80 m'],
            [value(selected.humidity, '%'), 'Relative humidity'],
            [value(selected.visibility == null ? null : selected.visibility / 1000, 'km'), 'Visibility']].map(([reading, label]) =>
              <div key={label}><dt className="text-xs opacity-75">{label}</dt><dd className="text-sm font-semibold">{reading}</dd></div>)}
        </dl>}
        <div className="overflow-x-auto rounded-xl border border-emerald-500/25">
          <table className="w-full whitespace-nowrap text-left text-sm">
            <caption className="px-3 py-2 text-left text-xs opacity-75">Select an hour to update the weather overlay.</caption>
            <thead><tr className="border-y border-emerald-500/25">
              {['Local time', 'Wind (10 m)', 'Gust (10 m)', 'Wind from', 'Precipitation', 'Chance'].map(label =>
                <th key={label} scope="col" className="px-3 py-2 font-semibold">{label}</th>)}
            </tr></thead>
            <tbody>{hours.map(hour => <tr key={hour.time} className={hour.time === selected?.time ? 'bg-emerald-600/15' : 'border-t border-emerald-500/15'}>
              <th scope="row" className="px-3 py-1"><button type="button" aria-pressed={hour.time === selected?.time} onClick={() => chooseHour(hour)}
                className="rounded-md px-2 py-1 font-semibold underline underline-offset-4 hover:bg-emerald-600/20">{format(hour.time)}</button></th>
              <td className="px-3 py-2">{value(hour.wind, 'm/s')}</td>
              <td className="px-3 py-2">{value(hour.gust, 'm/s')}{hour.gust !== null && hour.gust >= gustLimit && ' · Alert'}</td>
              <td className="px-3 py-2">{windDirection(hour.direction)}</td>
              <td className="px-3 py-2">{value(hour.precipitation, 'mm/h')}</td>
              <td className="px-3 py-2">{hour.probability == null ? '—' : `${Math.round(hour.probability)}%`}</td>
            </tr>)}</tbody>
          </table>
        </div>
        <p className="mt-3 text-xs opacity-75">Fetched {format(forecast.loadedAt)} · Wind is forecast at 10 m. Precipitation is for the hour ending at the displayed time. Set the gust alert using the aircraft’s operating limit.</p>
      </>}
      <p className="mt-1 text-xs opacity-75">Source <a href="https://open-meteo.com/" target="_blank" rel="noreferrer" className="underline">Open-Meteo</a> · The point forecast and map are interpolated from nearby model samples. The 0.25° regional tile determines the request. Exact site coordinates stay on this device.</p>
    </section>
  </>;
}
