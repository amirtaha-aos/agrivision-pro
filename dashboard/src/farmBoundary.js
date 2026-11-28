export function parseBoundary(text) {
  return text.trim().split('\n').filter(line => line.trim()).map(line => {
    const pair = line.trim().split(/[,\s]+/).map(Number);
    if (pair.length !== 2 || pair.some(value => !Number.isFinite(value))) {
      throw new Error('Use one latitude,longitude pair per line');
    }
    return {lat: pair[0], lon: pair[1]};
  });
}

export function matchesBoundary(record, points) {
  return Array.isArray(record?.boundary) && points.length >= 3 &&
    record.boundary.length === points.length && points.every((p,index) =>
      p.lat === record.boundary[index].lat && p.lon === record.boundary[index].lon);
}

export function readSavedBoundary() {
  try {
    const points = parseBoundary(localStorage.getItem('agrivision-boundary') || '');
    return points.every(({lat, lon}) => Math.abs(lat) <= 90 && Math.abs(lon) <= 180) ? points : [];
  } catch {
    return [];
  }
}
