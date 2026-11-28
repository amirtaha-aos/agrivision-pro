import { useEffect } from 'react';
import { nearestSample } from './weatherForecast';

const toRadians = Math.PI / 180;
const metresPerDegree = 111195;
const MAX_PARTICLES = 125;

export default function WindStreams({ canvas, viewer, Cesium, forecast, time, enabled }) {
  useEffect(() => {
    if (!enabled || !canvas || !viewer || viewer.isDestroyed() || !forecast || !time) return undefined;
    const motion = window.matchMedia('(prefers-reduced-motion: reduce)');
    const context = canvas.getContext('2d');
    if (!context) return undefined;

    const vectors = new Map();
    for (const cell of forecast.cells) {
      const hour = cell.hours.find(entry => entry.time === time);
      if (hour?.wind >= 0.5 && hour.direction != null) {
        const bearing = hour.direction * toRadians;
        vectors.set(`${cell.lat},${cell.lon}`, {
          east: -Math.sin(bearing) * hour.wind, north: -Math.cos(bearing) * hour.wind,
        });
      }
    }
    if (!vectors.size) return undefined;

    const ellipsoid = viewer.scene.globe.ellipsoid;
    const screen = new Cesium.Cartesian2();
    const cartographic = new Cesium.Cartographic();
    const world = new Cesium.Cartesian3();
    const startScreen = new Cesium.Cartesian2();
    const endScreen = new Cesium.Cartesian2();
    const particles = [];
    let animationId;
    let visible = false;
    let lastFrame = 0;

    function getVector(lat, lon) {
      const center = nearestSample(lat, lon);
      return vectors.get(`${center.lat},${center.lon}`);
    }

    function addParticle(width, height) {
      screen.x = Math.random() * width;
      screen.y = Math.random() * height;
      const position = viewer.camera.pickEllipsoid(screen, ellipsoid, world);
      if (!position) return;
      Cesium.Cartographic.fromCartesian(position, ellipsoid, cartographic);
      const lat = cartographic.latitude / toRadians;
      const lon = cartographic.longitude / toRadians;
      if (getVector(lat, lon)) particles.push({ lat, lon, life: 0.8 + Math.random() * 1.6 });
    }

    function draw(now) {
      if (viewer.isDestroyed()) return;
      animationId = window.requestAnimationFrame(draw);
      if (now - lastFrame < 34) return;
      const dt = Math.min((now - lastFrame) / 1000, 0.08);
      lastFrame = now;
      const { clientWidth: width, clientHeight: height } = canvas;
      if (!width || !height) return;
      const ratio = Math.min(window.devicePixelRatio || 1, 2);
      if (canvas.width !== Math.round(width * ratio) || canvas.height !== Math.round(height * ratio)) {
        canvas.width = Math.round(width * ratio);
        canvas.height = Math.round(height * ratio);
      }
      context.setTransform(ratio, 0, 0, ratio, 0, 0);
      context.clearRect(0, 0, width, height);
      for (let i = 0; i < 15 && particles.length < MAX_PARTICLES; i += 1) addParticle(width, height);

      // The scale only changes playback speed. Wind direction and relative speed come from the forecast.
      const speedScale = Math.max(2, Math.min(350, viewer.camera.positionCartographic.height / 240));
      context.lineWidth = 1.4;
      context.lineCap = 'round';
      context.strokeStyle = 'rgba(239, 255, 250, 0.88)';
      context.beginPath();
      for (let i = particles.length - 1; i >= 0; i -= 1) {
        const particle = particles[i];
        const vector = getVector(particle.lat, particle.lon);
        particle.life -= dt;
        if (!vector || particle.life <= 0) {
          particles.splice(i, 1);
          continue;
        }
        const stepLat = vector.north * speedScale / metresPerDegree;
        const stepLon = vector.east * speedScale / (metresPerDegree * Math.max(0.03, Math.cos(particle.lat * toRadians)));
        const start = Cesium.SceneTransforms.worldToWindowCoordinates(viewer.scene,
          Cesium.Cartesian3.fromDegrees(particle.lon - stepLon * 0.6, particle.lat - stepLat * 0.6, 0, ellipsoid, world), startScreen);
        particle.lat += stepLat * dt;
        particle.lon = ((particle.lon + stepLon * dt + 540) % 360) - 180;
        const end = Cesium.SceneTransforms.worldToWindowCoordinates(viewer.scene,
          Cesium.Cartesian3.fromDegrees(particle.lon, particle.lat, 0, ellipsoid, world), endScreen);
        if (!start || !end || end.x < 0 || end.x > width || end.y < 0 || end.y > height || Math.abs(particle.lat) >= 90) {
          particles.splice(i, 1);
          continue;
        }
        context.moveTo(start.x, start.y);
        context.lineTo(end.x, end.y);
      }
      context.stroke();
    }

    function syncAnimation() {
      window.cancelAnimationFrame(animationId);
      context.clearRect(0, 0, canvas.width, canvas.height);
      if (visible && !motion.matches && !document.hidden) animationId = window.requestAnimationFrame(draw);
    }

    const observer = new IntersectionObserver(([entry]) => {
      visible = entry.isIntersecting;
      syncAnimation();
    });
    observer.observe(canvas);
    motion.addEventListener('change', syncAnimation);
    document.addEventListener('visibilitychange', syncAnimation);
    return () => {
      observer.disconnect();
      motion.removeEventListener('change', syncAnimation);
      document.removeEventListener('visibilitychange', syncAnimation);
      window.cancelAnimationFrame(animationId);
      context.clearRect(0, 0, canvas.width, canvas.height);
    };
  }, [canvas, viewer, Cesium, forecast, time, enabled]);
  return null;
}
