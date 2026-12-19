// Both ends use the same policy. The station only reaches two fixed loopback
// services. Hardware control and destructive operations stay at the field station.
export function route(path, method, upgrade = false) {
  const clean = path.split('?')[0];
  if (!/^\/[A-Za-z0-9_./-]+$/.test(clean) || clean.includes('..') || clean.includes('//')) return null;
  if (upgrade) {
    if (method !== 'GET' || !['/ws/crop-live', '/ws/analysis', '/ws/telemetry'].includes(clean)) return null;
    return { port: clean === '/ws/telemetry' ? 8000 : 8001, path: clean };
  }
  if (!['GET','HEAD','POST'].includes(method)) return null;
  const match = clean.match(/^\/(image|mavlink)-api(\/api\/[a-zA-Z0-9_./-]+)$/);
  if (!match) return null;
  const [, service, resource] = match;
  const allowed = service === 'image'
    ? /^\/api\/(?:monitoring(?:\/|$)|analyze\/|aerial\/|test-samples(?:\/|$)|stats\/yolo$|camera\/(?:status|frame|stream)$|processing\/mode$)/
    : /^\/api\/(?:operations\/|health\/|apple\/count$|models\/list$|detection-methods$|connection\/(?:profiles|status)$|telemetry$|mission\/(?:sessions(?:\/[a-zA-Z0-9_-]+)?|report|export|calculate|plan|process-image|batch-process|live-capture)$)/;
  if (!allowed.test(resource) || (method === 'POST' && /^\/api\/(?:camera|processing|connection)\//.test(resource))) return null;
  return {port: service === 'image' ? 8001 : 8000, path: resource + path.slice(clean.length)};
}
