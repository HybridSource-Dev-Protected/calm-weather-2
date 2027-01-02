// constants.js — shared constants (no import/export; Babel Standalone global scope)

const SPC_COLORS = {
  HIGH:  { fill: '#ff0000', fillOp: 0.28, stroke: '#ff0000', label: 'High' },
  MDT:   { fill: '#ff4400', fillOp: 0.22, stroke: '#ff4400', label: 'Moderate' },
  ENH:   { fill: '#ff8000', fillOp: 0.20, stroke: '#ff8000', label: 'Enhanced' },
  SLGT:  { fill: '#e8e800', fillOp: 0.16, stroke: '#e8e800', label: 'Slight' },
  MRGL:  { fill: '#00c800', fillOp: 0.14, stroke: '#00c800', label: 'Marginal' },
  TSTM:  { fill: '#bdbdbd', fillOp: 0.10, stroke: '#bdbdbd', label: 'General Thunder' },
};

const MOCK_PREDICTIONS = [
  { id: 'P1', where: 'Grady Co, OK', label: 'EXTREME · very high risk estimate', sev: 'extreme', time: '6:54 PM', conf: 92, distance: '14 mi SW', active: true },
  { id: 'P2', where: 'Canadian Co, OK', label: 'HIGH · rotation developing', sev: 'high', time: '6:48 PM', conf: 78, distance: '22 mi W' },
  { id: 'P3', where: 'McClain Co, OK', label: 'MODERATE · favorable environment', sev: 'moderate', time: '6:42 PM', conf: 64, distance: '18 mi SE' },
  { id: 'P4', where: 'Cleveland Co, OK', label: 'LOW · watch-level signal', sev: 'low', time: '6:30 PM', conf: 48, distance: '8 mi S' },
];

const MOCK_NWS_ALERTS = [
  { id: 'T1', where: 'Grady Co, OK', label: 'PDS Tornado Warning', sev: 'warning', time: '6:42 PM', expires: '7:15 PM', distance: '14 mi SW', active: true },
  { id: 'T2', where: 'Canadian Co, OK', label: 'Tornado Watch', sev: 'watch', time: '6:15 PM', expires: '10:00 PM', distance: '22 mi W' },
  { id: 'T3', where: 'Cleveland Co, OK', label: 'Severe T-Storm', sev: 'svr', time: '6:30 PM', expires: '7:00 PM', distance: '8 mi S' },
  { id: 'T4', where: 'McClain Co, OK', label: 'Flash Flood', sev: 'flood', time: '5:50 PM', expires: '9:30 PM', distance: '18 mi SE' },
];

const FAVORITES_KEY = 'calm_favorites_v1';

const RADAR_FRAME_REFRESH_MS = 2 * 60 * 1000;
const RADAR_STALE_SECONDS = 15 * 60;

// Command Center: one look, one typeface. The tk keys are kept (screens read
// tk.sidebar / tk.density / tk.alert) but theme + type are no longer tweakable.
const TWEAK_DEFAULTS = { theme: 'dark', sidebar: 'left', alert: 'subtle', density: 'spacious', type: 'grotesk' };
const TYPEFACES = {
  grotesk: "'Space Grotesk', -apple-system, system-ui, sans-serif",
  humanist: "'Space Grotesk', -apple-system, system-ui, sans-serif",
  mono: "'JetBrains Mono', ui-monospace, monospace",
  condensed: "'Space Grotesk', -apple-system, system-ui, sans-serif",
};
const MONO_FONT = "'JetBrains Mono', ui-monospace, SFMono-Regular, Menlo, monospace";

const DISCLAIMER_KEY = 'calm_preview_disclaimer_v1';
const TUTORIAL_KEY   = 'calm_preview_tutorial_v1';
// "What's new" panel for RETURNING users — those who already dismissed the
// tour and would otherwise never see features added since. Date-stamped:
// bump the suffix to announce the next batch. New users get the (updated)
// full tour instead and have this marked seen so they never get both.
const WHATSNEW_KEY   = 'calm_preview_whatsnew_2026_08';

const SPC_RISK_INFO = {
  HIGH:  { label: 'High Risk',            color: '#ff0000', desc: 'A rare, particularly dangerous situation. Widespread violent tornadoes (EF4–EF5) are likely along with significant hail and destructive straight-line winds. Immediate life-threatening conditions are expected.' },
  MDT:   { label: 'Moderate Risk',        color: '#ff4400', desc: 'Several tornadoes and/or a few strong tornadoes (EF2+) are expected. Large hail and damaging winds are likely across a broad area. Take shelter plans seriously.' },
  ENH:   { label: 'Enhanced Risk',        color: '#ff8000', desc: 'Numerous storms expected with a few tornadoes possible. Large hail to baseball size and wind gusts to 70+ mph are likely. Monitor conditions closely and be ready to act.' },
  SLGT:  { label: 'Slight Risk',          color: '#c8c800', desc: 'Isolated to scattered severe storms possible. Tornadoes cannot be ruled out. Organized hail and damaging wind events are the primary threats.' },
  MRGL:  { label: 'Marginal Risk',        color: '#00c800', desc: 'Isolated severe storms possible, mainly impacting brief tornadoes, marginally severe hail, and isolated wind damage.' },
  TSTM:  { label: 'General Thunder',      color: '#9e9e9e', desc: 'Thunderstorms are possible but do not yet meet criteria for organized severe weather. Stay weather-aware and monitor local forecasts.' },
};

Object.assign(window, {
  SPC_COLORS,
  MOCK_PREDICTIONS,
  MOCK_NWS_ALERTS,
  FAVORITES_KEY,
  RADAR_FRAME_REFRESH_MS,
  RADAR_STALE_SECONDS,
  TWEAK_DEFAULTS,
  TYPEFACES,
  MONO_FONT,
  DISCLAIMER_KEY,
  TUTORIAL_KEY,
  WHATSNEW_KEY,
  SPC_RISK_INFO,
});
