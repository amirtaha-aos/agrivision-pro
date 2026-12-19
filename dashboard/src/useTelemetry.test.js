import { act, renderHook } from '@testing-library/react';
import useTelemetry, { decodeTelemetry, measurement } from './useTelemetry';

const packet = { connected: true, telemetry_fresh: true, battery_fresh: true, position_fresh: true,
  battery_percentage: 0, latitude: 46, longitude: -70, altitude_relative: 12 };

test('displays zero only for an actual measurement and discards stale readings', () => {
  expect(measurement(decodeTelemetry(packet).battery, 0, '%')).toBe('0%');
  for (const battery_percentage of [-1, 200, null, undefined]) {
    expect(measurement(decodeTelemetry({...packet, battery_percentage}).battery, 0, '%')).toBe('—');
  }
  expect(decodeTelemetry({...packet, position_fresh:false}).lat).toBeNull();
  expect(decodeTelemetry({...packet, battery_fresh:false}).battery).toBeNull();
  expect(decodeTelemetry({...packet, telemetry_fresh:false})).toBeNull();
});

test('one retry after a silent socket, no stale messages after reconnect or cleanup', () => {
  jest.useFakeTimers();
  const original = window.WebSocket;
  const sockets = [];
  window.WebSocket = class { constructor() { sockets.push(this); } close = jest.fn(); };
  const emit = (index, data = packet) => act(() => sockets[index].onmessage({data:JSON.stringify(data)}));
  try {
    const { result, unmount } = renderHook(() => useTelemetry('aircraft'));
    emit(0);
    expect(result.current.status).toBe('connected');
    act(() => jest.advanceTimersByTime(3000));
    expect(result.current.sample).toBeNull();
    act(() => { sockets[0].onclose(); jest.advanceTimersByTime(500); });
    expect(sockets).toHaveLength(2);
    emit(0);
    expect(result.current.sample).toBeNull();
    emit(1);
    expect(result.current.sample.lat).toBe(46);
    emit(1, {connected:false});
    expect(result.current.sample).toBeNull();
    emit(1);
    expect(result.current.status).toBe('connected');
    unmount();
    expect(sockets[1].close).toHaveBeenCalledTimes(1);
    act(() => jest.advanceTimersByTime(10000));
    expect(sockets).toHaveLength(2);
  } finally { window.WebSocket = original; jest.useRealTimers(); }
});
