import { precipitationColor, WEATHER_SPACING, windColor } from './weatherForecast';

const RESOLUTION = 144;
const wrap = longitude => ((longitude + 540) % 360) - 180;
const clamp = (value, maximum) => Math.max(0, Math.min(value, maximum));

function gradient(levels) {
  const stops = levels.map(([value, color, opacity]) => {
    const rgb = [1, 3, 5].map(index => parseInt(color.slice(index, index + 2), 16));
    return { value, pixel: [...rgb, opacity] };
  });
  return (value, buffer, index) => {
    let right = 1;
    while (right < stops.length - 1 && value > stops[right].value) right += 1;
    const lower = stops[right - 1];
    const upper = stops[right];
    const fraction = clamp((value - lower.value) / (upper.value - lower.value), 1);
    for (let channel = 0; channel < 4; channel += 1) {
      buffer[index + channel] = lower.pixel[channel] + (upper.pixel[channel] - lower.pixel[channel]) * fraction;
    }
  };
}

export function paintWeatherOverlay(cells, time, layer, limit) {
  const field = layer === 'wind' ? 'gust' : 'precipitation';
  const rows = [...new Set(cells.map(cell => cell.lat))].sort((a, b) => b - a);
  const middle = cells[0].lon;
  const columns = [...new Set(cells.map(cell => wrap(cell.lon - middle)))].sort((a, b) => a - b);
  const grid = rows.map(() => columns.map(() => null));
  for (const cell of cells) {
    grid[rows.indexOf(cell.lat)][columns.indexOf(wrap(cell.lon - middle))] =
      cell.hours.find(hour => hour.time === time)?.[field] ?? null;
  }
  if (!grid.some(row => row.some(value => value != null && (layer === 'wind' || value >= 0.1)))) return null;

  const paint = layer === 'wind' ? gradient([
    [0, windColor(0, limit), 36], [limit * 0.75, windColor(limit * 0.75, limit), 92],
    [limit, windColor(limit, limit), 122],
  ]) : gradient([
    [0, precipitationColor(0.1), 0], [0.1, precipitationColor(0.1), 65],
    [1, precipitationColor(1), 110], [4, precipitationColor(4), 145],
  ]);

  const image = document.createElement('canvas');
  image.width = RESOLUTION;
  image.height = RESOLUTION;
  const context = image.getContext('2d');
  if (!context) return null;
  const pixels = context.createImageData(RESOLUTION, RESOLUTION);
  for (let y = 0; y < RESOLUTION; y += 1) {
    const row = clamp((y + 0.5) / RESOLUTION * rows.length - 0.5, rows.length - 1);
    const top = Math.floor(row);
    const bottom = Math.ceil(row);
    const fy = row - top;
    for (let x = 0; x < RESOLUTION; x += 1) {
      const column = clamp((x + 0.5) / RESOLUTION * columns.length - 0.5, columns.length - 1);
      const left = Math.floor(column);
      const right = Math.ceil(column);
      const fx = column - left;
      const corners = [grid[top][left], grid[top][right], grid[bottom][left], grid[bottom][right]];
      if (corners.some(value => value == null)) continue;
      const a = corners[0] * (1 - fx) + corners[1] * fx;
      const b = corners[2] * (1 - fx) + corners[3] * fx;
      paint(a * (1 - fy) + b * fy, pixels.data, (y * RESOLUTION + x) * 4);
    }
  }
  context.putImageData(pixels, 0, 0);
  const half = WEATHER_SPACING / 2;
  return {
    image,
    west: wrap(middle + columns[0] - half),
    east: wrap(middle + columns.at(-1) + half),
    south: rows.at(-1) - half,
    north: rows[0] + half,
  };
}
