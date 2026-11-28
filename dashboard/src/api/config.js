// src/api/config.js
// Use the host that served the dashboard so network URLs also work from
// phones and tablets. Environment variables take precedence in deployments.
const runtimeHost =
  process.env.REACT_APP_API_HOST ||
  (typeof window !== 'undefined' ? window.location.hostname : '127.0.0.1');
const httpProtocol =
  process.env.REACT_APP_API_PROTOCOL ||
  (typeof window !== 'undefined' && window.location.protocol === 'https:' ? 'https:' : 'http:');
const wsProtocol = httpProtocol === 'https:' ? 'wss:' : 'ws:';

const mavlinkPort = process.env.REACT_APP_MAVLINK_PORT || '8000';
const imagePort = process.env.REACT_APP_IMAGE_PORT || '8001';

const sameOrigin = process.env.REACT_APP_SAME_ORIGIN === '1' && typeof window !== 'undefined';
const gatewayHttp = sameOrigin ? window.location.origin : null;
const gatewayWs = sameOrigin ? gatewayHttp.replace(/^http/, 'ws') : null;

export const API_CONFIG = {
  MAVLINK_API: process.env.REACT_APP_MAVLINK_API || (sameOrigin ? `${gatewayHttp}/mavlink-api` : `${httpProtocol}//${runtimeHost}:${mavlinkPort}`),
  IMAGE_API: process.env.REACT_APP_IMAGE_API || (sameOrigin ? `${gatewayHttp}/image-api` : `${httpProtocol}//${runtimeHost}:${imagePort}`),
  MAVLINK_WS: process.env.REACT_APP_MAVLINK_WS || (sameOrigin ? `${gatewayWs}/ws/telemetry` : `${wsProtocol}//${runtimeHost}:${mavlinkPort}/ws/telemetry`),
  ANALYSIS_WS: process.env.REACT_APP_ANALYSIS_WS || (sameOrigin ? `${gatewayWs}/ws/analysis` : `${wsProtocol}//${runtimeHost}:${imagePort}/ws/analysis`),
};
