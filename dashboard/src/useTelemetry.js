import { useEffect, useState } from 'react';
import { API_CONFIG } from './api/config';

const offline = { status: 'offline', sample: null };
const connecting = { status: 'connecting', sample: null };
const valid = Number.isFinite;

export function decodeTelemetry(data) {
  if (!data?.connected || data.error || data.telemetry_fresh !== true) return null;
  const position = data.position_fresh && valid(data.latitude) && valid(data.longitude)
    && Math.abs(data.latitude) <= 90 && Math.abs(data.longitude) <= 180;
  const battery = data.battery_percentage;
  return {
    lat: position ? data.latitude : null, lon: position ? data.longitude : null,
    altitude: position ? data.altitude_relative ?? data.altitude : null,
    speed: position ? data.ground_speed : null, heading: position ? data.heading : null,
    battery: data.battery_fresh && valid(battery) && battery >= 0 && battery <= 100 ? battery : null,
    gps: data.gps_status, satellites: data.satellites, mode: data.mode, armed: data.armed,
    timestamp: data.timestamp,
  };
}

export function measurement(value, digits, unit = '') {
  return valid(value) ? value.toFixed(digits) + unit : '—';
}

// A silent or disconnected socket cannot keep an earlier aircraft's readings alive.
export default function useTelemetry(connectionKey = 'map') {
  const [state, setState] = useState(connecting);
  useEffect(() => {
    if (!connectionKey) {
      setState(offline);
      return;
    }
    let socket, retry, watchdog, delay = 500, stopped = false;
    function connect() {
      if (stopped) return;
      const ws = new WebSocket(API_CONFIG.MAVLINK_WS);
      socket = ws;
      const disconnect = () => {
        if (stopped || ws !== socket) return;
        socket = null;
        clearTimeout(watchdog);
        setState(offline);
        ws.close();
        retry = setTimeout(connect, delay);
        delay = Math.min(delay * 2, 10000);
      };
      watchdog = setTimeout(disconnect, 5000);
      ws.onclose = ws.onerror = disconnect;
      ws.onmessage = event => {
        if (stopped || ws !== socket) return;
        try {
          const sample = decodeTelemetry(JSON.parse(event.data));
          clearTimeout(watchdog);
          watchdog = setTimeout(disconnect, 3000);
          delay = 500;
          setState(sample ? { connectionKey, status: 'connected', sample } : offline);
        } catch {
          disconnect();
        }
      };
    }
    connect();
    return () => {
      stopped = true;
      clearTimeout(retry);
      clearTimeout(watchdog);
      socket?.close();
    };
  }, [connectionKey]);
  return state.sample && state.connectionKey !== connectionKey ? connecting : state;
}
