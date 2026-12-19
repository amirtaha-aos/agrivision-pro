import axios from 'axios';
import { API_CONFIG } from './config';

export const mavlinkAPI = {
  getConnectionProfiles: async () => {
    const response = await axios.get(`${API_CONFIG.MAVLINK_API}/api/connection/profiles`);
    return response.data;
  },

  // اتصال به کنترلر (فعلاً فقط لازم می‌شه وقتی خواستیم واقعا وصل شیم)
  connect: async (connectionString = '/dev/ttyACM0', baud = 57600) => {
    const response = await axios.post(
      `${API_CONFIG.MAVLINK_API}/api/connection/connect`,
      null,
      { params: { connection_string: connectionString, baud } }
    );
    return response.data;
  },

  disconnect: async () => {
    const response = await axios.post(`${API_CONFIG.MAVLINK_API}/api/connection/disconnect`);
    return response.data;
  },

  getStatus: async () => {
    const response = await axios.get(`${API_CONFIG.MAVLINK_API}/api/connection/status`, { timeout: 2500 });
    return response.data;
  },

  // گرفتن تله‌متری (بعداً برای دیباگ به درد می‌خوره)
  getTelemetry: async () => {
    const response = await axios.get(`${API_CONFIG.MAVLINK_API}/api/telemetry`);
    return response.data;
  },

  // کنترل پرواز (اینها رو بعداً به دکمه‌ها وصل می‌کنیم)
  arm: async () => {
    const response = await axios.post(`${API_CONFIG.MAVLINK_API}/api/flight/arm`);
    return response.data;
  },

  disarm: async () => {
    const response = await axios.post(`${API_CONFIG.MAVLINK_API}/api/flight/disarm`);
    return response.data;
  },

  takeoff: async (altitude) => {
    const response = await axios.post(
      `${API_CONFIG.MAVLINK_API}/api/flight/takeoff`,
      null,
      { params: { altitude } }
    );
    return response.data;
  },

  land: async () => {
    const response = await axios.post(`${API_CONFIG.MAVLINK_API}/api/flight/land`);
    return response.data;
  },

  returnToLaunch: async () => {
    const response = await axios.post(`${API_CONFIG.MAVLINK_API}/api/flight/rtl`);
    return response.data;
  },

  setMode: async (mode) => {
    const response = await axios.post(
      `${API_CONFIG.MAVLINK_API}/api/flight/mode`,
      null,
      { params: { mode } }
    );
    return response.data;
  },

  smartNavigate: async (command) => {
    const response = await axios.post(
      `${API_CONFIG.MAVLINK_API}/api/flight/smart-navigate`,
      command
    );
    return response.data;
  },

  // 👉 مهم‌ترین چیزی که الان می‌خوایم: Mission Planning
  calculateMissionPlan: async (missionConfig) => {
    const response = await axios.post(
      `${API_CONFIG.MAVLINK_API}/api/mission/calculate`,
      missionConfig
    );
    return response.data;
  },

  planFarmMission: async ({ hectares, cropType, treeSpacing, flightAltitude, overlap }) => {
    const response = await axios.post(
      `${API_CONFIG.MAVLINK_API}/api/mission/plan`,
      null,
      {
        params: {
          hectares,
          crop_type: cropType,
          tree_spacing: treeSpacing,
          flight_altitude: flightAltitude,
          overlap,
        },
      }
    );
    return response.data;
  },

  uploadActiveMission: async () => {
    const response = await axios.post(`${API_CONFIG.MAVLINK_API}/api/mission/upload-active`);
    return response.data;
  },

  captureLiveFrame: async (formData) => {
    const response = await axios.post(
      `${API_CONFIG.MAVLINK_API}/api/mission/live-capture`,
      formData,
      { headers: { 'Content-Type': 'multipart/form-data' } }
    );
    return response.data;
  },

  listMissionSessions: async () => {
    const response = await axios.get(`${API_CONFIG.MAVLINK_API}/api/mission/sessions`);
    return response.data;
  },

  activateMissionSession: async (sessionId) => {
    const response = await axios.post(`${API_CONFIG.MAVLINK_API}/api/mission/sessions/${sessionId}/activate`);
    return response.data;
  },

  getMissionSession: async (sessionId) => {
    const response = await axios.get(`${API_CONFIG.MAVLINK_API}/api/mission/sessions/${sessionId}`);
    return response.data;
  },
};
