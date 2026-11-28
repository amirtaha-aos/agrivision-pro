export const WEATHER_SPACING = 0.125;
const REGION_SPACING = 0.25;
export const FORECAST_REFRESH_MS = 15 * 60 * 1000;

const FIELDS = {
  wind: 'wind_speed_10m', gust: 'wind_gusts_10m', direction: 'wind_direction_10m',
  precipitation: 'precipitation', probability: 'precipitation_probability',
  temperature: 'temperature_2m', humidity: 'relative_humidity_2m',
  visibility: 'visibility', wind80: 'wind_speed_80m',
};

const wrapLongitude = lon => ((lon + 540) % 360) - 180;

export function missionCenter(points) {
  if (points.length < 3) return null;
  const longitudes = points.map(point => wrapLongitude(point.lon - points[0].lon));
  const latitudes = points.map(point => point.lat);
  return {
    lat: (Math.min(...latitudes) + Math.max(...latitudes)) / 2,
    lon: wrapLongitude(points[0].lon + (Math.min(...longitudes) + Math.max(...longitudes)) / 2),
  };
}

export function forecastRegion(lat, lon) {
  return {
    lat: Math.max(-89.75, Math.min(89.75, Math.round(lat / REGION_SPACING) * REGION_SPACING)),
    lon: wrapLongitude(Math.round(lon / REGION_SPACING) * REGION_SPACING),
  };
}

export function nearestSample(lat, lon) {
  return {
    lat: Math.max(-89.875, Math.min(89.875, Math.round(lat / WEATHER_SPACING) * WEATHER_SPACING)),
    lon: wrapLongitude(Math.round(lon / WEATHER_SPACING) * WEATHER_SPACING),
  };
}

function samplePoints(region) {
  const offsets = [-2, -1, 0, 1, 2];
  const neighbors = offsets.flatMap(y => offsets.map(x => ({
    lat: region.lat + y * WEATHER_SPACING,
    lon: wrapLongitude(region.lon + x * WEATHER_SPACING),
  })));
  return [region, ...neighbors.filter(point => Math.abs(point.lat) < 90 &&
    (point.lat !== region.lat || point.lon !== region.lon))];
}

export async function fetchMissionForecast(region, signal) {
  const points = samplePoints(region);
  const params = new URLSearchParams({
    latitude: points.map(point => point.lat).join(','),
    longitude: points.map(point => point.lon).join(','),
    hourly: Object.values(FIELDS).join(','),
    wind_speed_unit: 'ms', precipitation_unit: 'mm',
    timeformat: 'unixtime', timezone: 'auto', forecast_hours: '14',
  });
  const response = await fetch(`https://api.open-meteo.com/v1/forecast?${params}`, { signal, cache: 'no-store' });
  if (!response.ok) throw new Error('Forecast provider unavailable');
  const data = await response.json();
  if (!Array.isArray(data) || data.length !== points.length) throw new Error('Incomplete forecast grid');

  const cells = data.map(({hourly, timezone}, index) => {
    const hours = (hourly?.time || []).map((epoch, hourIndex) => ({
      time: epoch * 1000,
      ...Object.fromEntries(Object.entries(FIELDS).map(([key, field]) => {
        const value = hourly[field]?.[hourIndex];
        return [key, Number.isFinite(value) ? value : null];
      })),
    })).filter(hour => Number.isFinite(hour.time));
    return { ...points[index], timezone, hours };
  });
  if (!cells[0].hours.some(hour => hour.wind !== null || hour.gust !== null || hour.precipitation !== null)) {
    throw new Error('No forecast values for this region');
  }
  return { cells, loadedAt: Date.now() };
}

export function forecastAtPoint(cells, point) {
  if (!cells?.length) return null;
  const coordinates = new Map(cells.map(cell => [`${cell.lat},${cell.lon}`, cell]));
  const nearest = nearestSample(point.lat, point.lon);
  const reference = coordinates.get(`${nearest.lat},${nearest.lon}`) ?? cells[0];
  const lat = Math.max(-89.875, Math.min(89.875, point.lat));
  const south = Math.floor(lat / WEATHER_SPACING) * WEATHER_SPACING;
  const west = Math.floor(point.lon / WEATHER_SPACING) * WEATHER_SPACING;
  const v = (lat - south) / WEATHER_SPACING;
  const u = (point.lon - west) / WEATHER_SPACING;
  const neighbors = [
    [south, west, (1 - u) * (1 - v)], [south, west + WEATHER_SPACING, u * (1 - v)],
    [south + WEATHER_SPACING, west, (1 - u) * v], [south + WEATHER_SPACING, west + WEATHER_SPACING, u * v],
  ].filter(([, , weight]) => weight > 0).map(([latitude, longitude, weight]) => ({
    cell: coordinates.get(`${latitude},${wrapLongitude(longitude)}`), weight,
  }));

  const hours = reference.hours.map(hour => {
    const samples = neighbors.map(({ cell, weight }) => ({ hour: cell?.hours.find(item => item.time === hour.time), weight }));
    const weighted = calculate => {
      const values = samples.map(({ hour: sample, weight }) => ({ number: sample ? calculate(sample) : null, weight }));
      return values.every(({ number }) => Number.isFinite(number))
        ? values.reduce((total, { number, weight }) => total + number * weight, 0) : null;
    };
    const fields = Object.fromEntries(Object.keys(FIELDS).map(field => [field, weighted(sample => sample[field]) ?? hour[field]]));
    const component = trig => weighted(sample => sample.direction == null || sample.wind == null ? null
      : trig(sample.direction * Math.PI / 180) * sample.wind);
    const east = component(Math.sin);
    const north = component(Math.cos);
    fields.direction = east == null || north == null ? hour.direction : Math.hypot(east, north) < 0.1
      ? null : (Math.atan2(east, north) * 180 / Math.PI + 360) % 360;
    return { time: hour.time, ...fields };
  });
  return { timezone: reference.timezone, hours };
}

export function windColor(speed, limit) {
  if (speed == null) return null;
  if (speed >= limit) return '#ef4444';
  if (speed >= limit * 0.75) return '#fbbf24';
  return '#38d9a9';
}

export function precipitationColor(amount) {
  if (amount == null || amount < 0.1) return null;
  if (amount >= 4) return '#a855f7';
  if (amount >= 1) return '#2563eb';
  return '#67e8f9';
}

export function windDirection(bearing) {
  return bearing == null ? '—' : ['N', 'NE', 'E', 'SE', 'S', 'SW', 'W', 'NW'][Math.round(bearing / 45) % 8];
}
