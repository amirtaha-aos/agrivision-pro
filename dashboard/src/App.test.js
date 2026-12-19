import { act, fireEvent, render, screen, within } from '@testing-library/react';
import App from './App';
import AgriculturalDroneDashboard from './AgriculturalDroneDashboard';
import { mavlinkAPI } from './api/mavlink';
import { imageAPI } from './api/imageProcessor';

const welcomeKey = 'agrivision-welcome-seen';

beforeEach(() => {
  localStorage.setItem(welcomeKey, '1');
  global.fetch = jest.fn().mockResolvedValue({ok:false});
});
afterEach(() => {
  localStorage.removeItem(welcomeKey);
  window.history.replaceState(null, '', '/');
  delete global.fetch;
});

test('renders AgriVision dashboard shell', () => {
  render(<App />);
  expect(screen.getByRole('heading', { name: /agrivision pro/i })).toBeInTheDocument();
  expect(screen.getByRole('button', { name: /farm scanner/i })).toBeInTheDocument();
  expect(screen.getByRole('heading', { name: /automated farm scanner/i })).toBeInTheDocument();
  expect(screen.getByText('Farm Area (hectares)')).toBeInTheDocument();
  expect(screen.getByText('Tree Spacing (meters)')).toBeInTheDocument();
  expect(screen.getByText('Flight Altitude (meters)')).toBeInTheDocument();
  expect(screen.queryByText(/\(hectares\) \(hectares\)/i)).not.toBeInTheDocument();
  expect(screen.queryByText(/\(meters\) \(meters\)/i)).not.toBeInTheDocument();
  expect(screen.getByRole('button', { name: /farm scanner/i })).toHaveAttribute('aria-pressed', 'true');
});

test('the original welcome runs once and Drone Control opens immediately on every visit', async () => {
  jest.useFakeTimers();
  localStorage.removeItem(welcomeKey);
  jest.spyOn(mavlinkAPI, 'getStatus').mockResolvedValue({connected:false});
  jest.spyOn(mavlinkAPI, 'getConnectionProfiles').mockResolvedValue({profiles:[]});
  jest.spyOn(mavlinkAPI, 'listMissionSessions').mockResolvedValue({});
  jest.spyOn(imageAPI, 'getCameraStatus').mockResolvedValue({processing:false});
  try {
    const view = render(<App />);
    const welcome = screen.getByRole('heading', { name: 'Welcome to Modern Farming Intelligence' });
    expect(welcome).toBeVisible();
    act(() => { jest.advanceTimersByTime(150); });
    expect(welcome).toHaveTextContent('Welcome to M');
    await act(async () => { jest.advanceTimersByTime(9000); });
    expect(screen.getByRole('heading', { name:/automated farm scanner/i })).toBeVisible();
    await act(async () => { fireEvent.click(screen.getByRole('button', { name:'Drone Control' })); });
    expect(screen.getByRole('heading', { name:'Drone Control' })).toBeVisible();
    expect(localStorage.getItem(welcomeKey)).toBe('1');

    fireEvent.click(screen.getByRole('button', { name:'Farm Scanner' }));
    await act(async () => { fireEvent.click(screen.getByRole('button', { name:'Drone Control' })); });
    expect(screen.getByRole('heading', { name:'Drone Control' })).toBeVisible();
    expect(screen.queryByText('Welcome to')).not.toBeInTheDocument();

    expect(window.location.search).toBe('?view=drone');
    view.unmount();
    await act(async () => { render(<App />); });
    expect(screen.getByRole('heading', { name:'Drone Control' })).toBeVisible();
    act(() => {
      window.history.replaceState(null, '', '/?view=scanner');
      window.dispatchEvent(new PopStateEvent('popstate'));
    });
    expect(screen.getByRole('heading', { name:/automated farm scanner/i })).toBeVisible();
    expect(screen.queryByText('Welcome to')).not.toBeInTheDocument();
  } finally {
    jest.restoreAllMocks();
    jest.useRealTimers();
  }
});

test('a saved Persian preference falls back to English and Settings only lists supported languages', () => {
  localStorage.setItem('language', 'fa');
  try {
    render(<App />);
    expect(screen.getByRole('button', { name: 'Farm Scanner' })).toBeInTheDocument();
    expect(localStorage.getItem('language')).toBe('en');
    fireEvent.click(screen.getByRole('button', { name: 'Settings' }));
    const settings = within(screen.getByRole('dialog'));
    expect(settings.queryByRole('button', { name: /فارسی/ })).not.toBeInTheDocument();
    expect(settings.getByRole('button', { name: /English/ })).toBeInTheDocument();
    fireEvent.click(settings.getByRole('button', { name: /Español/ }));
    expect(localStorage.getItem('language')).toBe('es');
  } finally {
    localStorage.removeItem('language');
  }
});

test('the drone header distinguishes stale telemetry from a live link and recovers', async () => {
  jest.useFakeTimers();
  const controller = {connected:true, connection_mode:'sitl', direct_flight_enabled:false};
  const readStatus = jest.spyOn(mavlinkAPI, 'getStatus')
    .mockResolvedValue({...controller, telemetry_fresh:false, heartbeat_age_sec:5});
  jest.spyOn(mavlinkAPI, 'getConnectionProfiles').mockResolvedValue({profiles:[]});
  jest.spyOn(mavlinkAPI, 'listMissionSessions').mockResolvedValue({});
  jest.spyOn(imageAPI, 'getCameraStatus').mockResolvedValue({processing:false});
  const originalSocket = window.WebSocket;
  const sockets = [];
  window.WebSocket = class { constructor() { sockets.push(this); } close() {} };
  const labels = {telemetry_stale:'Telemetry stale', telemetry_live:'Telemetry live'};
  const t = key => labels[key] || key;
  try {
    const view = render(<AgriculturalDroneDashboard darkMode t={t} language="en" />);
    await act(async () => { await Promise.resolve(); });
    const header = within(view.container.querySelector('header'));
    const badge = header.getByRole('status');
    expect(badge).toHaveTextContent('Telemetry stale');
    expect(badge).toHaveClass('text-amber-200');
    readStatus.mockResolvedValue({...controller, telemetry_fresh:true, heartbeat_age_sec:.2});
    await act(async () => { jest.advanceTimersByTime(3000); });
    // A successful HTTP poll alone cannot make a silent stream live.
    expect(badge).toHaveTextContent('Telemetry stale');
    act(() => sockets[0].onmessage({data:JSON.stringify({connected:true, telemetry_fresh:true})}));
    expect(badge).toHaveTextContent('Telemetry live');
    expect(badge).toHaveClass('text-emerald-300');
  } finally {
    window.WebSocket = originalSocket;
    jest.restoreAllMocks();
    jest.useRealTimers();
  }
});

test('navigation clears recording parameters and preserves unrelated query values', async () => {
  window.history.replaceState(null, '', '/?view=live&sample=missing&model=orchard&reference=1&site=test');
  const view = render(<App />);
  await screen.findByRole('heading', {name:'Live crop inspection'}, {timeout: 8000});
  fireEvent.click(screen.getByRole('button', {name:'Farm Scanner'}));
  expect(window.location.search).toEqual('?view=scanner&site=test');
  view.unmount();
});

test('blocked storage does not prevent the scanner from opening', async () => {
  jest.useFakeTimers();
  const denied = () => { throw new DOMException('Storage denied', 'SecurityError'); };
  jest.spyOn(Storage.prototype, 'getItem').mockImplementation(denied);
  jest.spyOn(Storage.prototype, 'setItem').mockImplementation(denied);
  try {
    render(<App />);
    await act(async () => { jest.advanceTimersByTime(9000); });
    expect(screen.getByRole('heading', {name:/automated farm scanner/i})).toBeVisible();
    expect(screen.getByRole('heading', {name:/Field operations/i})).toBeVisible();
  } finally {
    jest.restoreAllMocks();
    jest.useRealTimers();
  }
});
