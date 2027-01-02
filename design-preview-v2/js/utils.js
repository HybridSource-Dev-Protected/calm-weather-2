// utils.js — pure utility functions (no import/export; Babel Standalone global scope)

function parseMotLoc(desc) {
  if (!desc) return null;
  const m = desc.match(/TIME\.\.\.MOT\.\.\.LOC\s+(\d{4})Z\s+(\d+)DEG\s+([\d.]+)KT\s+([\d\s]+)/i);
  if (!m) return null;
  const parts = m[4].trim().split(/\s+/).map(Number);
  if (parts.length < 2) return null;
  return { lat: parts[0] / 100, lon: -(parts[1] / 100), heading: (parseInt(m[2]) + 180) % 360, speedKt: parseFloat(m[3]) };
}

function projectPos(lat, lon, heading, speedKt, minutes) {
  const dist = speedKt * 1.852 / 60 * minutes;
  const hr = heading * Math.PI / 180;
  return { lat: lat + dist * Math.cos(hr) / 111, lon: lon + dist * Math.sin(hr) / (111 * Math.cos(lat * Math.PI / 180)) };
}

function headingDir(deg) {
  return ['N','NNE','NE','ENE','E','ESE','SE','SSE','S','SSW','SW','WSW','W','WNW','NW','NNW'][Math.round(deg / 22.5) % 16];
}

function normalizeRainViewerFrames(data) {
  const frames = (data && data.radar && data.radar.past) || [];
  return frames.map(f => ({ ...f, source: 'rainviewer' })).filter(f => f.time && f.path);
}

function normalizeIemFrames(data) {
  const frames = (data && data.frames) || [];
  return frames
    .map(f => ({ time: f.time, utc: f.utc, path: `iem/${f.utc || f.time}`, source: 'iem' }))
    .filter(f => f.time && f.utc);
}

function latestRadarFrameTime(frames) {
  return frames.reduce((latest, f) => Math.max(latest, Number(f.time) || 0), 0);
}

async function fetchFreshRadarFrames() {
  const [rainResult, iemResult] = await Promise.allSettled([
    fetch('/api/rainviewer/frames').then(r => r.ok ? r.json() : null),
    fetch('/api/iem/frames').then(r => r.ok ? r.json() : null),
  ]);
  const rainFrames = normalizeRainViewerFrames(rainResult.status === 'fulfilled' ? rainResult.value : null);
  const iemFrames = normalizeIemFrames(iemResult.status === 'fulfilled' ? iemResult.value : null);
  const rainLatest = latestRadarFrameTime(rainFrames);
  const iemLatest = latestRadarFrameTime(iemFrames);
  const rainAge = rainLatest ? (Date.now() / 1000) - rainLatest : Infinity;
  if (iemFrames.length && (!rainFrames.length || (rainAge > RADAR_STALE_SECONDS && iemLatest > rainLatest))) {
    return iemFrames;
  }
  return rainFrames.length ? rainFrames : iemFrames;
}

function urlBase64ToUint8Array(b64) {
  const pad = b64.replace(/-/g, '+').replace(/_/g, '/');
  const raw = atob(pad.padEnd(pad.length + (4 - pad.length % 4) % 4, '='));
  return Uint8Array.from([...raw].map(c => c.charCodeAt(0)));
}

Object.assign(window, {
  parseMotLoc,
  projectPos,
  headingDir,
  normalizeRainViewerFrames,
  normalizeIemFrames,
  latestRadarFrameTime,
  fetchFreshRadarFrames,
  urlBase64ToUint8Array,
});
