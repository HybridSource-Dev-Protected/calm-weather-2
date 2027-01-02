// MapScreen.js — main map screen + ForecastTracker (Command Center restyle)
//
// Layout (desktop): the map fills the viewport and every control floats on
// glass. Storm panel left (StormPanel positions itself at top 88 / bottom 20 /
// width 350), ingredients rail right:20 top:88 width:236, layer chips under it
// at top:396, mono freshness chips + alert-type filters in a row at left:390
// top:88, timeline between the two rails at bottom:20.
//
// Mobile: 48px pill (TopBar) + 36px zoom/pause stack under it (MapControls),
// a 300px StormPanel sheet sitting ABOVE the fixed 76px tab bar, and the
// alert-type filter strip directly on top of the sheet.
//
// Behaviour is unchanged from the previous revision: radar frames/playing/seek,
// SPC day + outlook toggle, lightning, rotation track, MRMS/HD radar, local
// NEXRAD site + product switching (AUTO/pin), watch contours, alert-type
// filters, favourites (in StormPanel), inspect modal, map API. Two client-side
// layer toggles were added so every chip in the spec is real: "NWS polygons"
// (gates the polygons handed to LiveRadarMap) and "Storm tracks" (strips
// projected_path so the wedges stop drawing). No new endpoints.
//
// NOTE: never use object-rest (`...rest`) in destructuring in this bundle —
// Babel Standalone emits one top-level `_excluded` per file into a shared
// global scope and a second file doing it breaks the whole app.

function ForecastTracker({ T, tk, accent, livePredictions = [] }) {
  const STEPS = ['NOW', '+10m', '+20m', '+30m'];
  const DECAY = 0.88;
  const [frameIdx, setFrameIdx] = React.useState(0);
  const [playing, setPlaying] = React.useState(true);
  const timerRef = React.useRef(null);

  React.useEffect(() => {
    if (playing) {
      timerRef.current = setInterval(() => setFrameIdx(i => (i + 1) % STEPS.length), 950);
    } else clearInterval(timerRef.current);
    return () => clearInterval(timerRef.current);
  }, [playing]);

  const topPreds = [...livePredictions].sort((a, b) => (b.conf || 0) - (a.conf || 0)).slice(0, 3);
  const hasData = topPreds.length > 0;

  const sevColor = s => ccColor(s);

  const W = 340, H = 200;
  const svgX = lon => ((lon + 107) / 27) * (W - 20) + 10;
  const svgY = lat => ((47 - lat) / 14) * (H - 20) + 10;

  const LAT_STEP = 0.092;
  const LON_STEP = 0.115;

  const tracks = topPreds.map(p =>
    STEPS.map((_, i) => ({
      x: svgX((p.lon || -97) + LON_STEP * i),
      y: svgY((p.lat || 36.5) + LAT_STEP * i),
      conf: Math.round((p.conf || 0) * Math.pow(DECAY, i)),
      color: sevColor(p.sev),
    }))
  );

  const primaryTrack = tracks[0] || [];
  const activeNode = primaryTrack[frameIdx];
  const activeLoc = topPreds[0] ? (topPreds[0].where || '').split(',')[0] : '';

  return (
    <div style={{ position: 'relative', height: '100%', display: 'flex', flexDirection: 'column', overflow: 'hidden', fontFamily: CC.sans }}>
      <div style={{ flex: 1, position: 'relative', overflow: 'hidden' }}>
        <svg width="100%" height="100%" viewBox={`0 0 ${W} ${H}`} preserveAspectRatio="xMidYMid meet" style={{ display: 'block' }}>
          <rect width={W} height={H} fill={CC.map} />
          <g stroke={CC.divider} strokeWidth="0.5" opacity="0.45">
            {[50, 100, 150].map(y => <line key={y} x1="0" y1={y} x2={W} y2={y} />)}
            {[85, 170, 255].map(x => <line key={x} x1={x} y1="0" x2={x} y2={H} />)}
          </g>
          {hasData ? (
            <React.Fragment>
              {activeNode && frameIdx < 3 && (() => {
                const last = primaryTrack[3];
                if (!last) return null;
                const dx = last.x - activeNode.x, dy = last.y - activeNode.y;
                const perp = Math.sqrt(dx * dx + dy * dy) || 1;
                const spread = 18;
                return (
                  <path
                    d={`M ${activeNode.x} ${activeNode.y} L ${last.x - spread * dy / perp} ${last.y + spread * dx / perp} L ${last.x + spread * dy / perp} ${last.y - spread * dx / perp} Z`}
                    fill={primaryTrack[0].color} opacity="0.08" />
                );
              })()}
              {tracks.slice(1).map((track, pi) => (
                <polyline key={pi} points={track.map(n => `${n.x},${n.y}`).join(' ')}
                  fill="none" stroke={track[0].color} strokeWidth="0.8" strokeDasharray="3 3" opacity="0.28" />
              ))}
              <polyline points={primaryTrack.map(n => `${n.x},${n.y}`).join(' ')}
                fill="none" stroke={(primaryTrack[0] && primaryTrack[0].color) || CC.accent} strokeWidth="1.5" strokeDasharray="4 3" opacity="0.55" />
              {primaryTrack.map((node, i) => (
                <text key={i} x={node.x} y={node.y - 14}
                  textAnchor="middle" fontSize="8"
                  fill={i === frameIdx ? node.color : CC.muted}
                  fontFamily="JetBrains Mono, monospace"
                  opacity={i < frameIdx ? 0.4 : 1}>
                  {STEPS[i]}
                </text>
              ))}
              {tracks.slice(1).map((track, pi) => {
                const n = track[frameIdx];
                return n ? <circle key={pi} cx={n.x} cy={n.y} r={4} fill={n.color} opacity="0.5" /> : null;
              })}
              {primaryTrack.map((node, i) => {
                const isActive = i === frameIdx;
                const isPast = i < frameIdx;
                return (
                  <g key={i}>
                    {isActive && <circle cx={node.x} cy={node.y} r={26} fill={node.color} opacity="0.07" />}
                    {isActive && <circle cx={node.x} cy={node.y} r={15} fill={node.color} opacity="0.13" />}
                    <circle cx={node.x} cy={node.y} r={isActive ? 7 : 5}
                      fill={isPast ? CC.divider : node.color}
                      opacity={isActive ? 1 : isPast ? 0.35 : 0.65} />
                  </g>
                );
              })}
            </React.Fragment>
          ) : (
            <React.Fragment>
              <circle cx={W / 2} cy={H / 2} r={42} fill={CC.soft} opacity="0.5" />
              <circle cx={W / 2} cy={H / 2} r={26} fill={CC.divider} opacity="0.5" />
              <text x={W / 2} y={H / 2 + 4} textAnchor="middle" fontSize="11"
                fill={CC.muted} fontFamily="JetBrains Mono, monospace">ALL CLEAR</text>
            </React.Fragment>
          )}
        </svg>

        <div style={{ position: 'absolute', top: 10, left: 12, display: 'flex', gap: 6 }}>
          <CCMonoChip>CALM FORECAST · {STEPS[frameIdx]}</CCMonoChip>
          {hasData && activeLoc && <CCMonoChip>{activeLoc}</CCMonoChip>}
        </div>
      </div>

      <div style={{ padding: '10px 16px 12px', borderTop: `1px solid ${CC.divider}`, background: CC.disc }}>
        <div style={{ display: 'flex', justifyContent: 'space-between', marginBottom: 6 }}>
          {STEPS.map((s, i) => (
            <CCMono key={i} size={9} weight={i === frameIdx ? 700 : 400}
              color={i === frameIdx ? CC.accent : CC.muted}
              onClick={() => { setFrameIdx(i); setPlaying(false); }}
              style={{ cursor: 'pointer' }}>{s}</CCMono>
          ))}
        </div>

        <div style={{ display: 'flex', alignItems: 'center', gap: 10 }}>
          <div onClick={() => setPlaying(p => !p)}
            style={{ fontSize: 10, color: CC.text2, cursor: 'pointer', userSelect: 'none', width: 14, flexShrink: 0, lineHeight: 1 }}>
            {playing ? '⏸' : '▶'}
          </div>
          <div style={{ flex: 1, position: 'relative', cursor: 'pointer' }}
            onClick={(e) => {
              const r = e.currentTarget.getBoundingClientRect();
              const pct = Math.max(0, Math.min(0.999, (e.clientX - r.left) / r.width));
              setFrameIdx(Math.round(pct * (STEPS.length - 1)));
              setPlaying(false);
            }}>
            <div style={{ height: 4, background: CC.divider, borderRadius: 2, position: 'relative' }}>
              <div style={{ width: `${(frameIdx / (STEPS.length - 1)) * 100}%`, height: '100%', background: CC.accent, borderRadius: 2, transition: 'width 0.3s ease' }} />
              <div style={{ position: 'absolute', left: `${(frameIdx / (STEPS.length - 1)) * 100}%`, top: '50%', transform: 'translate(-50%,-50%)', width: 12, height: 12, borderRadius: '50%', background: '#fff', boxShadow: '0 0 10px rgba(59,130,246,.9)' }} />
            </div>
          </div>
        </div>
      </div>
    </div>
  );
}

// ── Ingredients rail helpers ───────────────────────────────────────────────
// Scales match the ones HomeScreen / DetailScreen already use so a value reads
// the same everywhere. `grow` is staggered 100ms per bar per the motion spec.
const CC_INGREDIENTS = [
  { k: 'CAPE', max: 5000, d: 0 },
  { k: 'SRH',  max: 300,  d: 0 },
  { k: 'STP',  max: 10,   d: 1 },
  { k: 'SCP',  max: 20,   d: 1 },
  { k: 'SHR',  max: 80,   d: 0 },
];

function ccNum(v) {
  // Number(null) === 0 and Number('') === 0, and both are finite, so a bare
  // Number.isFinite(Number(v)) check reports "no data" as a real zero. Guard
  // the empty cases first and return null so callers can tell them apart.
  if (v == null || v === '') return null;
  const n = Number(v);
  return Number.isFinite(n) ? n : null;
}
function ccFmtNum(v, digits = 0) {
  const n = ccNum(v);
  return n == null ? '—' : n.toFixed(digits);
}
function ccAgeText(ms) {
  if (!Number.isFinite(ms) || ms < 0) return null;
  const m = Math.round(ms / 60000);
  if (m < 1) return 'now';
  if (m < 60) return `${m}m`;
  return `${Math.floor(m / 60)}h${String(m % 60).padStart(2, '0')}`;
}
function ccAgeColor(ms) {
  if (!Number.isFinite(ms)) return CC.muted;
  const m = ms / 60000;
  return m <= 6 ? CC.good : m <= 20 ? CC.warn : CC.dangerFg;
}

function MapScreen({ T, tk, setScreen, setSelected, selected, alertShown, setAlertShown, livePredictions, liveAlerts, liveDataSource, scanMeta = {}, radarFrames = [], userPos = null, indicesCache = {} }) {
  const isMobile = useIsMobile();
  const frames = radarFrames;
  const [frameIndex, setFrameIndex] = React.useState(-1);
  const [seekTo, setSeekTo] = React.useState(null);
  const [playing, setPlaying] = React.useState(true);
  const [alertFilters, setAlertFilters] = React.useState(() => new Set());
  const [panelCollapsed, setPanelCollapsed] = React.useState(false);
  // Mobile bottom-sheet height reported by StormPanel (peek 54 / half 300 / full)
  // — the filter strip and legends ride on top of it.
  const [panelH, setPanelH] = React.useState(300);
  const [layersOpen, setLayersOpen] = React.useState(false);
  // Desktop: the radar chip owns a small glass popover (the one control with
  // sub-options: national/local, product, site pin).
  const [radarPopOpen, setRadarPopOpen] = React.useState(false);
  // Local single-site radar: National mosaic vs nearest-site Level III with
  // product switching. Latest scans only. VEL is BASE velocity (N0G-first).
  const [radarMode, setRadarMode] = React.useState('national');
  const [localProduct, setLocalProduct] = React.useState('REF');
  const [localMeta, setLocalMeta] = React.useState(null);
  const [localSite, setLocalSite] = React.useState(null);   // null = AUTO (follow map)
  const [localFrames, setLocalFrames] = React.useState([]);
  const [localBounds, setLocalBounds] = React.useState(null);
  const [localIdx, setLocalIdx] = React.useState(0);
  const localMoveTimer = React.useRef(null);
  // Only snap the loop to the newest frame when a NEW scan actually arrived —
  // the 60 s poll usually returns the same window, and resetting the index
  // every poll made the animation stutter/jump mid-loop.
  const lastNewestRef = React.useRef(null);
  // Chrome layer toggles that gate what LiveRadarMap is handed (no new data).
  const [polysOn, setPolysOn] = React.useState(true);     // NWS polygons layer
  const [tracksOn, setTracksOn] = React.useState(true);   // projected-path wedges
  // CALM monitoring-zones field (2026-08-17): aggregate shading of where
  // CALM's low-level signals cluster. Default OFF — individual lows run
  // ~0.7% precision and must never read as predictions; this is the honest
  // aggregate view, opt-in via the Layers sheet / ZONES chip.
  const [fieldOn, setFieldOn] = React.useState(false);
  const [watchField, setWatchField] = React.useState([]);
  React.useEffect(() => {
    if (!fieldOn) { setWatchField([]); return; }
    let alive = true;
    const load = () => {
      fetch('/api/preview/data/watch-field')
        .then(r => r.ok ? r.json() : null)
        .then(d => { if (alive && d && Array.isArray(d.contours)) setWatchField(d.contours); })
        .catch(() => {});
    };
    load();
    const iv = setInterval(load, 5 * 60 * 1000);
    return () => { alive = false; clearInterval(iv); };
  }, [fieldOn]);
  const [inspectPoint, setInspectPoint] = React.useState(null);
  const centeredOnUser = React.useRef(false);
  const [spcEnabled, setSpcEnabled] = React.useState(false);
  const [spcDay, setSpcDay] = React.useState(1);
  const [spcGeoJson, setSpcGeoJson] = React.useState(null);
  // Radar source. MRMS = tiles rendered from the 0.01° composite (keeps
  // resolving past RainViewer's z7 ceiling) but live-only — no frame history,
  // so scrubbing the timeline falls back to the RainViewer loop.
  // Rollback: this toggle, or CALM_MRMS_TILES_DISABLED=true server-side
  // (status probe then reports unavailable and every client auto-falls back).
  const [radarSource, setRadarSource] = React.useState(() => {
    try { return localStorage.getItem('calm_radar_source') || 'mrms'; } catch (_) { return 'mrms'; }
  });
  // 'available' means a decoded frame is ready to serve RIGHT NOW. On a cold
  // backend it is false while frames decode, so we keep showing RainViewer
  // instead of stalling the page, and upgrade on a later poll.
  const [mrmsAvailable, setMrmsAvailable] = React.useState(false);
  const [mrmsDisabled, setMrmsDisabled] = React.useState(false);
  React.useEffect(() => {
    let alive = true;
    const poll = () => fetch('/api/mrms/tiles/status')
      .then(r => r.ok ? r.json() : null)
      .then(d => {
        if (!alive || !d) return;
        setMrmsAvailable(!!d.available);
        setMrmsDisabled(d.reason === 'disabled');
      })
      .catch(() => {});
    poll();
    const iv = setInterval(poll, 15000);   // also keeps the decoder awake
    return () => { alive = false; clearInterval(iv); };
  }, []);
  const effectiveSource = (radarSource === 'mrms' && mrmsAvailable) ? 'mrms' : 'rainviewer';
  const mrmsWarming = radarSource === 'mrms' && !mrmsAvailable && !mrmsDisabled;
  const setSource = (s) => {
    setRadarSource(s);
    try { localStorage.setItem('calm_radar_source', s); } catch (_) {}
  };
  // MRMS loop frames. The backend decodes ~10 frames (~20 min) in the
  // background at roughly 10 s each, so this list fills in progressively —
  // poll until it stops growing.
  const [mrmsFrames, setMrmsFrames] = React.useState([]);
  React.useEffect(() => {
    if (effectiveSource !== 'mrms') { setMrmsFrames([]); return; }
    let alive = true;
    const load = () => fetch('/api/mrms/frames')
      .then(r => r.ok ? r.json() : null)
      .then(d => { if (alive && d && d.available) setMrmsFrames(d.frames || []); })
      .catch(() => {});
    load();
    const iv = setInterval(load, 30000);
    return () => { alive = false; clearInterval(iv); };
  }, [effectiveSource]);

  // MRMS rotation-track overlay (60-min swath of measured low-level rotation)
  const [rotEnabled, setRotEnabled] = React.useState(false);
  const [rotOverlay, setRotOverlay] = React.useState(null);
  React.useEffect(() => {
    if (!rotEnabled) { setRotOverlay(null); return; }
    let alive = true;
    const load = () => fetch('/api/preview/data/rotation-overlay')
      .then(r => r.ok ? r.json() : null)
      .then(m => { if (alive) setRotOverlay(m && m.available ? { ...m, ts: Date.now() } : null); })
      .catch(() => { if (alive) setRotOverlay(null); });
    load();
    const iv = setInterval(load, 150000);   // grids refresh every ~2-3 min
    return () => { alive = false; clearInterval(iv); };
  }, [rotEnabled]);
  const [spcLoading, setSpcLoading] = React.useState(false);
  const [spcPopup, setSpcPopup] = React.useState(null); // { feature, day }
  const [mapApi, setMapApi] = React.useState(null);

  // Local-radar frames fetch — pinned site or nearest to the map center,
  // last ~8 scans, refreshed every 60 s while Local mode is active.
  React.useEffect(() => {
    if (radarMode !== 'local') {
      setLocalMeta(null); setLocalFrames([]); setLocalBounds(null);
      return;
    }
    let alive = true;
    const load = () => {
      const c = (mapApi && mapApi.getCenter) ? mapApi.getCenter() : { lat: 39.0, lon: -97.0 };
      const pin = localSite ? `&site=${localSite}` : '';
      fetch(`/api/preview/radar/site-frames?lat=${c.lat.toFixed(3)}&lon=${c.lon.toFixed(3)}${pin}&product=${localProduct}&n=8`)
        .then(r => r.ok ? r.json() : null)
        .then(d => {
          if (!alive || !d || d.error) return;
          setLocalMeta(d);
          setLocalBounds(d.bounds);
          setLocalFrames(d.frames || []);
          const newest = (d.frames || []).length ? d.frames[d.frames.length - 1].image_url : null;
          if (newest !== lastNewestRef.current) {
            lastNewestRef.current = newest;
            setLocalIdx(Math.max(0, (d.frames || []).length - 1));
          }
        })
        .catch(() => {});
    };
    load();
    const iv = setInterval(load, 60000);
    return () => { alive = false; clearInterval(iv); };
  }, [radarMode, localProduct, localSite, mapApi]);

  // Pan follow (AUTO only): re-resolve the nearest site ~0.7 s after the map
  // settles. Pinned sites ignore panning.
  const handleMapMove = React.useCallback((c) => {
    if (radarMode !== 'local' || localSite) return;
    if (localMoveTimer.current) clearTimeout(localMoveTimer.current);
    localMoveTimer.current = setTimeout(() => {
      fetch(`/api/preview/radar/site-frames?lat=${c.lat.toFixed(3)}&lon=${c.lon.toFixed(3)}&product=${localProduct}&n=8`)
        .then(r => r.ok ? r.json() : null)
        .then(d => {
          if (!d || d.error) return;
          setLocalMeta(d);
          setLocalBounds(d.bounds);
          setLocalFrames(d.frames || []);
          const newest = (d.frames || []).length ? d.frames[d.frames.length - 1].image_url : null;
          if (newest !== lastNewestRef.current) {
            lastNewestRef.current = newest;
            setLocalIdx(Math.max(0, (d.frames || []).length - 1));
          }
        })
        .catch(() => {});
    }, 700);
  }, [radarMode, localSite, localProduct]);

  // Local animation driver — cycles the frame index; the overlays swap
  // opacity inside LiveRadarMap.
  React.useEffect(() => {
    if (radarMode !== 'local' || !playing || localFrames.length < 2) return;
    const iv = setInterval(() => setLocalIdx(i => (i + 1) % localFrames.length), 650);
    return () => clearInterval(iv);
  }, [radarMode, playing, localFrames.length]);
  const [lightningOn, setLightningOn] = React.useState(false);
  const [lightningStatus, setLightningStatus] = React.useState(''); // 'connecting' | 'live' | 'error' | ''
  const [lightningCount, setLightningCount] = React.useState(0);
  const lightningWsRef = React.useRef(null);

  // Pan to user location once when both mapApi and userPos are available
  React.useEffect(() => {
    if (!mapApi || !userPos || centeredOnUser.current) return;
    centeredOnUser.current = true;
    try { mapApi.setView(userPos.lat, userPos.lon, 7); } catch (e) {}
  }, [mapApi, userPos]);

  // SPC outlook fetch
  React.useEffect(() => {
    if (!spcEnabled) { setSpcGeoJson(null); return; }
    setSpcLoading(true);
    fetch(`/api/spc/outlook?day=${spcDay}`)
      .then(r => r.ok ? r.json() : null)
      .then(d => { setSpcGeoJson(d || null); })
      .catch(() => setSpcGeoJson(null))
      .finally(() => setSpcLoading(false));
  }, [spcEnabled, spcDay]);

  // Lightning — polls the CALM backend GLM feed (/api/lightning/recent) every
  // 10s. The backend polls GOES-East GLM granules (total lightning: in-cloud +
  // cloud-to-ground) from AWS Open Data. First poll pulls the full 15-min
  // window; subsequent polls pass ?since= so steady-state payloads stay small.
  const lightningSeenRef = React.useRef(new Set());
  const lightningLastTRef = React.useRef(0);
  React.useEffect(() => {
    if (!lightningOn) {
      if (lightningWsRef.current) { clearInterval(lightningWsRef.current); lightningWsRef.current = null; }
      if (mapApi && mapApi.clearStrikes) mapApi.clearStrikes();
      lightningSeenRef.current.clear();
      lightningLastTRef.current = 0;
      setLightningStatus('');
      setLightningCount(0);
      return;
    }
    if (!mapApi || !mapApi.addStrike) return;
    setLightningStatus('connecting');

    const poll = () => {
      const since = lightningLastTRef.current;
      fetch(since ? `/api/lightning/recent?since=${since}` : '/api/lightning/recent')
        .then(r => r.ok ? r.json() : null)
        .then(d => {
          if (!d || !Array.isArray(d.strikes)) { setLightningStatus('error'); return; }
          // source_ok=false means the backend GLM poller is down or stale
          setLightningStatus(!d.source_ok ? 'error' : d.count > 0 || since > 0 ? 'live' : 'connecting');
          let newCount = 0;
          d.strikes.forEach(s => {
            if (s.t > lightningLastTRef.current) lightningLastTRef.current = s.t;
            const key = `${s.lat.toFixed(3)},${s.lon.toFixed(3)},${s.t}`;
            if (!lightningSeenRef.current.has(key)) {
              lightningSeenRef.current.add(key);
              mapApi.addStrike(s.lat, s.lon);
              newCount++;
            }
          });
          if (newCount > 0) setLightningCount(c => c + newCount);
          // Prune seen-set to bound growth — GLM volumes run far higher than
          // the old ground-strike feed (thousands per 15 min on outbreak days)
          if (lightningSeenRef.current.size > 30000) {
            const arr = Array.from(lightningSeenRef.current);
            lightningSeenRef.current = new Set(arr.slice(-15000));
          }
        })
        .catch(() => setLightningStatus('error'));
    };

    poll(); // immediate first fetch
    lightningWsRef.current = setInterval(poll, 10000);
    return () => {
      if (lightningWsRef.current) { clearInterval(lightningWsRef.current); lightningWsRef.current = null; }
    };
  }, [lightningOn, mapApi]);

  // The timeline must read the array actually being animated. frameIndex counts
  // MRMS frames in HD mode, so indexing RainViewer's longer array mislabelled
  // the newest MRMS frame as ~30 min old while the imagery was ~2 min old.
  const timelineFrames = (effectiveSource === 'mrms' && mrmsFrames.length >= 2) ? mrmsFrames : frames;
  const _tf = timelineFrames[frameIndex];
  const frameTime = _tf
    ? (_tf.valid_utc ? new Date(_tf.valid_utc) : new Date(_tf.time * 1000))
    : null;

  const SEV_FILTER = { tornado_warning: 'warning', tornado_watch: 'watch', svr: 'svr', flood: 'flood' };
  const _activeSevs = new Set();
  alertFilters.forEach(k => { const s = SEV_FILTER[k]; if (s) _activeSevs.add(s); });

  const filteredPolygons = polysOn
    ? liveAlerts.filter(a => alertFilters.size === 0 || _activeSevs.has(a.sev))
    : [];

  // Predictions handed to the map. When the Storm-tracks chip is off the
  // projected_path is stripped, so the dashed wedge stops drawing (the dot and
  // every click target stay exactly as they were).
  const mapPredictions = React.useMemo(() => {
    const ml = livePredictions.filter(p => p.is_ml_prediction !== false);
    return tracksOn ? ml : ml.map(p => ({ ...p, projected_path: null }));
  }, [livePredictions, tracksOn]);

  // Projected-path wedges are only drawn when the backend could establish
  // storm motion, so the legend follows what's actually on the map.
  const wedgeShown = tracksOn && mapPredictions.some(p => p.projected_path && p.projected_path.polygon);

  // Monitoring-zones legend: when shown it takes the base slot of the legend
  // stack, so the SPC/rotation/path legends shift up by its height.
  // The legend shows whenever the LAYER is on — including when there is
  // nothing to draw, so enabling it always produces visible feedback instead
  // of looking broken on a quiet day.
  const fieldHasZones = watchField.length > 0;
  const fieldLegendShown = fieldOn;
  const _fieldOff = fieldLegendShown ? (fieldHasZones ? 92 : 74) : 0;

  const toggleAlertFilter = (k) => {
    if (k === 'all') { setAlertFilters(new Set()); return; }
    setAlertFilters(prev => {
      const next = new Set(prev);
      if (next.has(k)) next.delete(k);
      else next.add(k);
      return next;
    });
  };
  const isFilterActive = (k) =>
    k === 'all' ? alertFilters.size === 0 : alertFilters.has(k);

  const FILTER_BTNS = [
    { k: 'all',             label: 'All',       color: null },
    { k: 'tornado_warning', label: 'TOR Warn',  color: CC.nws.warning },
    { k: 'tornado_watch',   label: 'TOR Watch', color: CC.nws.watch },
    { k: 'svr',             label: 'SVR',       color: CC.nws.svr },
    { k: 'flood',           label: 'Flood',     color: CC.nws.flood },
  ];

  // ── Chrome geometry ──────────────────────────────────────────────────────
  // Storm panel 350 + inset 20 + gap 20 = 390 on the panel side; ingredients
  // rail 236 + inset 20 + gap 20 = 276 on the rail side. Mirrored when the
  // panel is docked right, both collapse to the inset when it is docked bottom.
  const RAIL_W = 236;
  const railSide = tk.sidebar === 'right' ? { left: CC.inset } : { right: CC.inset };
  const leftEdge = tk.sidebar === 'left' ? 390 : tk.sidebar === 'right' ? 276 : CC.inset;
  const rightEdge = tk.sidebar === 'right' ? 390 : 276;
  const chromeTop = CC.topbarTop + CC.topbarH + 16;   // 88

  // ── Freshness / status chips ─────────────────────────────────────────────
  const nowMs = Date.now();
  const scanUpdating = !!(scanMeta && (scanMeta.scan_in_progress || scanMeta.partial_available));
  const radarAgeMs = (() => {
    const secs = timelineFrames.reduce((latest, f) => {
      const t = f && f.valid_utc ? Date.parse(f.valid_utc) / 1000 : Number(f && f.time) || 0;
      return Number.isFinite(t) ? Math.max(latest, t) : latest;
    }, 0);
    return secs > 0 ? nowMs - secs * 1000 : NaN;
  })();
  const nwsAgeMs = (() => {
    const t = liveAlerts.reduce((latest, a) => {
      const p = Date.parse((a && (a.sent || a.onset || a.effective)) || '');
      return Number.isFinite(p) ? Math.max(latest, p) : latest;
    }, 0);
    return t > 0 ? nowMs - t : NaN;
  })();
  const scanStamp = (() => {
    const raw = scanMeta && (scanMeta.cache_time || scanMeta.cached_at);
    const t = Date.parse(raw || '');
    if (Number.isFinite(t)) return new Date(t).toLocaleTimeString('en-US', { hour: 'numeric', minute: '2-digit' });
    return typeof raw === 'string' && raw ? raw : null;
  })();
  // Highest SPC category actually present in the loaded outlook.
  const spcCategory = (() => {
    if (!spcEnabled || !spcGeoJson || !Array.isArray(spcGeoJson.features)) return null;
    const table = window.SPC_COLORS || SPC_COLORS;
    const present = new Set(spcGeoJson.features.map(f =>
      String((f && f.properties && f.properties.LABEL) || '').toUpperCase()));
    const key = Object.keys(table).find(k => present.has(k));
    return key ? { key, color: table[key].stroke } : null;
  })();

  // ── Selected / featured storm for the ingredients rail ────────────────────
  const railStorm = (() => {
    const ml = livePredictions.filter(p => p.is_ml_prediction !== false);
    const sel = ml.find(p => p.id === selected)
      || livePredictions.find(p => p.id === selected)
      || liveAlerts.find(a => a.id === selected);
    if (sel) return sel;
    const rank = { extreme: 5, high: 4, moderate: 3, low: 2, very_low: 1 };
    const topPred = [...ml].sort((a, b) => (rank[ccTier(b.sev)] || 0) - (rank[ccTier(a.sev)] || 0))[0];
    if (topPred) return topPred;
    // No CALM estimate right now is the normal case on an NWS-only day; show
    // the environment around the most severe live warning instead of nothing.
    const arank = { warning: 4, svr: 3, watch: 2, flood: 1 };
    return [...liveAlerts].sort((a, b) => (arank[b.sev] || 0) - (arank[a.sev] || 0))[0] || null;
  })();
  const railValues = (() => {
    const s = railStorm || {};
    // App prefetches /api/tornado/indices/json for the top alerts and
    // predictions into indicesCache and keys it by item id. A prediction row
    // carries some of these inline; an NWS alert carries none, so the cache is
    // the only source for a warnings-only day. Field names match the API.
    const ix = (railStorm && indicesCache[railStorm.id]) || {};
    const pick = (...vals) => { for (const v of vals) { if (v != null && v !== '') return v; } return null; };
    return {
      CAPE: pick(ix.cape_j_kg, ix.cape, s.cape, s.cape_j_kg),
      SRH:  pick(ix.srh_01_km_m2_s2, ix.srh_01km, ix.srh_01_km, s.helicity, s.srh_01km, s.srh_01_km),
      STP:  pick(ix.significant_tornado, ix.stp, s.stp, s.significant_tornado),
      SCP:  pick(ix.supercell_composite, ix.scp, s.scp, s.supercell_composite),
      SHR:  pick(ix.wind_shear_knots, ix.wind_shear, s.shear, s.bulk_shear, s.shear_06km, s.wind_shear),
    };
  })();
  const railHasData = CC_INGREDIENTS.some(r => ccNum(railValues[r.k]) != null);
  const railStamp = (railStorm && railStorm.time) || scanStamp || null;
  const railEvidence = railStorm && (railStorm.vrot_kt || railStorm.vrot_site || railStorm.tds_detected)
    ? railStorm : null;

  // ── Layer chips ──────────────────────────────────────────────────────────
  // The cluster's own box is click-through (pointerEvents none) so the map
  // stays interactive in the gaps between wrapped chips.
  const chipPE = { pointerEvents: 'auto' };
  const spcChip = (d) => (
    <CCLayerChip key={`spc${d}`} on={spcEnabled && spcDay === d} color={CC.spcEnh} style={chipPE}
      title={`SPC Day ${d} convective outlook`}
      onClick={() => {
        if (spcEnabled && spcDay === d) { setSpcEnabled(false); return; }
        setSpcDay(d); setSpcEnabled(true);
      }}>
      {d === 1 ? 'SPC Day 1' : `Day ${d}`}{spcEnabled && spcDay === d && spcLoading ? ' …' : ''}
    </CCLayerChip>
  );

  const layerChips = (
    <React.Fragment>
      <span style={{ position: 'relative', display: 'inline-flex', pointerEvents: 'auto' }}>
        <CCLayerChip on={radarMode === 'local'} onClick={() => setRadarPopOpen(o => !o)}
          title="Radar source — national mosaic or a single NEXRAD site">
          Radar
          <CCMono size={10} color={radarMode === 'local' ? CC.accentFg : CC.muted}>
            {radarMode === 'local' ? `${localMeta ? localMeta.site : '…'}·${localProduct}` : 'National'}
          </CCMono>
          <span style={{ fontSize: 8, color: CC.muted, transform: radarPopOpen ? 'rotate(180deg)' : 'none', transition: 'transform .15s' }}>▼</span>
        </CCLayerChip>
        {radarPopOpen && (
          <CCGlass strong radius={12} padding={12} style={{
            position: 'absolute', top: '100%', marginTop: 8, zIndex: 22,
            ...(tk.sidebar === 'right' ? { left: 0 } : { right: 0 }),
            width: 236, boxShadow: CC.shadowChrome, fontFamily: CC.sans,
          }}>
            <CCSegmented pad={3} style={{ display: 'flex', width: '100%' }}
              options={[{ value: 'national', label: 'NATIONAL' }, { value: 'local', label: 'LOCAL' }]}
              value={radarMode} onChange={setRadarMode} />
            {radarMode === 'local' && (
              <React.Fragment>
                <CCSegmented pad={3} style={{ display: 'flex', width: '100%', marginTop: 8 }}
                  options={['REF', 'VEL', 'CC', 'ZDR'].map(p => ({ value: p, label: p }))}
                  value={localProduct} onChange={setLocalProduct} />
                <div style={{ display: 'flex', flexWrap: 'wrap', gap: 6, marginTop: 8 }}>
                  {[null].concat((((localMeta && localMeta.nearby_sites) || []).map(s => s.id))).map(sid => (
                    <CCLayerChip key={sid || 'auto'} on={localSite === sid} onClick={() => setLocalSite(sid)}
                      title={sid ? `Pin ${sid}` : 'Follow the map (nearest site)'}
                      style={{ fontFamily: CC.mono }}>{sid || 'AUTO'}</CCLayerChip>
                  ))}
                </div>
                <div style={{ marginTop: 10, fontSize: 10, color: CC.text2, lineHeight: 1.5, fontFamily: CC.mono }}>
                  {localMeta
                    ? `${localMeta.site} · ${localMeta.product_used} · ${localMeta.age_s != null ? Math.max(1, Math.round(localMeta.age_s / 60)) + ' min old' : ''} · ${localMeta.value_label}`
                    : 'Loading nearest site…'}
                </div>
                <div style={{ marginTop: 5, fontSize: 10, color: CC.muted, lineHeight: 1.45 }}>
                  AUTO follows the map as you pan; pick a site to pin it. The timeline animates the last ~8 scans.{localProduct === 'VEL' ? ' VEL is base radial velocity.' : ''}
                </div>
              </React.Fragment>
            )}
          </CCGlass>
        )}
      </span>
      <CCLayerChip on={polysOn} onClick={() => setPolysOn(v => !v)} style={chipPE}
        color={CC.nws.warning} title="Official NWS warning / watch polygons">NWS polygons</CCLayerChip>
      <CCLayerChip on={lightningOn} onClick={() => setLightningOn(v => !v)} color={CC.warn} style={chipPE}
        title="GOES satellite total lightning — in-cloud + cloud-to-ground">
        ⚡ Lightning{lightningOn && lightningStatus === 'live' && lightningCount > 0 ? ` ${lightningCount}` : lightningOn && lightningStatus === 'error' ? ' · down' : ''}
      </CCLayerChip>
      <CCLayerChip on={tracksOn} onClick={() => setTracksOn(v => !v)} style={chipPE}
        title="Dashed wedge along each storm's projected path (next ~40 min)">Storm tracks</CCLayerChip>
      {[1, 2, 3].map(spcChip)}
      <CCLayerChip on={rotEnabled} onClick={() => setRotEnabled(v => !v)} color="#a78bfa" style={chipPE}
        title="60-min swath of measured low-level rotation (MRMS)">⟳ Rotation track</CCLayerChip>
      {!mrmsDisabled && (
        <CCLayerChip on={effectiveSource === 'mrms'} color={CC.good} style={chipPE}
          onClick={() => setSource(radarSource === 'mrms' ? 'rainviewer' : 'mrms')}
          title="MRMS 1 km imagery — stays sharp when zoomed in">
          HD radar{mrmsWarming ? ' · warming' : ''}
        </CCLayerChip>
      )}
      <CCLayerChip on={fieldOn} onClick={() => setFieldOn(v => !v)} color={CC.nws.flood} style={chipPE}
        title="Faint shading where CALM's low-level signals cluster — awareness, not predictions">
        ◌ Monitoring zones
      </CCLayerChip>
    </React.Fragment>
  );

  // ── Legend shell (mono on glass, tier-coloured border optional) ───────────
  const legendLeft = isMobile ? 12 : leftEdge;
  const legendBase = isMobile
    ? CC.tabbarH + panelH + 46
    : (tk.sidebar === 'bottom' ? (panelCollapsed ? 78 : 340) : 92);
  const legendsHidden = isMobile && panelH > 320;
  // Plain render helper, NOT a nested component: a nested component would be a
  // new type on every render and remount (restarting `rise`) every radar tick.
  const legendCard = (bottom, title, children, maxWidth) => (
    <CCGlass strong radius={12} padding="10px 14px" style={{
      position: 'absolute', left: legendLeft, bottom, zIndex: 15,
      boxShadow: CC.shadowChrome, minWidth: 150, maxWidth: maxWidth || 230,
      fontFamily: CC.sans, animation: 'rise .5s ease-out both',
    }}>
      <CCEyebrow style={{ marginBottom: 7 }}>{title}</CCEyebrow>
      {children}
    </CCGlass>
  );

  return (
    <div style={{ position: 'absolute', inset: 0, overflow: 'hidden', background: CC.map, fontFamily: CC.sans }}>
      <LiveRadarMap T={T} tk={tk} livePredictions={mapPredictions} zoom={6}
        centerLat={userPos ? userPos.lat : undefined} centerLon={userPos ? userPos.lon : undefined}
        frames={frames} playing={playing} seekTo={seekTo}
        onFrameChange={(idx, time) => { setFrameIndex(idx); }}
        alertPolygons={filteredPolygons}
        onAlertClick={(id) => { setSelected(id); setScreen('detail'); }}
        onPredictionClick={(id) => { setSelected(id); setScreen('detail'); }}
        onMapClick={(lat, lon) => setInspectPoint({ lat, lon })}
        spcGeoJson={spcGeoJson} spcDay={spcDay}
        onSpcClick={({ feature, day }) => setSpcPopup({ feature, day })}
        rotOverlay={rotOverlay}
        radarSource={effectiveSource}
        mrmsFrames={mrmsFrames}
        watchContours={fieldOn ? watchField : []}
        localFrames={radarMode === 'local' ? localFrames : []}
        localBounds={localBounds}
        localFrameIndex={localIdx}
        onMapMove={handleMapMove}
        nationalRadarHidden={radarMode === 'local'}
        onMapReady={api => setMapApi(api)} />

      {/* ── Desktop: freshness chips + alert-type filters ───────────────── */}
      {!isMobile && (
        <div style={{
          position: 'absolute', top: chromeTop, left: leftEdge, right: rightEdge, zIndex: 16,
          display: 'flex', flexWrap: 'wrap', gap: 8, alignItems: 'center',
          animation: 'rise .7s .15s ease-out both', pointerEvents: 'none',
        }}>
          <div style={{ display: 'flex', flexWrap: 'wrap', gap: 8, alignItems: 'center', pointerEvents: 'auto' }}>
            <CCMonoChip>SPC Day {spcDay}{' '}
              {spcEnabled
                ? (spcCategory
                    ? <span style={{ color: spcCategory.color }}>{spcCategory.key}</span>
                    : <span style={{ color: CC.muted }}>{spcLoading ? 'loading' : 'none'}</span>)
                : <span style={{ color: CC.muted }}>off</span>}
            </CCMonoChip>
            <CCMonoChip>Radar{' '}
              <span style={{ color: ccAgeColor(radarAgeMs) }}>{ccAgeText(radarAgeMs) || '—'}</span>
            </CCMonoChip>
            <CCMonoChip>NWS{' '}
              <span style={{ color: liveAlerts.length ? ccAgeColor(nwsAgeMs) : CC.muted }}>
                {liveAlerts.length ? (ccAgeText(nwsAgeMs) || '—') : 'clear'}
              </span>
            </CCMonoChip>
            <CCMonoChip border={scanUpdating ? 'rgba(234,179,8,.4)' : CC.divider}>Scan{' '}
              <span style={{ color: scanUpdating ? CC.warn : CC.good }}>
                {scanUpdating ? 'updating' : (scanStamp || 'ok')}
              </span>
            </CCMonoChip>
          </div>
          <div style={{ display: 'flex', flexWrap: 'wrap', gap: 6, alignItems: 'center', pointerEvents: 'auto' }}>
            {FILTER_BTNS.map(f => {
              const active = isFilterActive(f.k);
              const sev = SEV_FILTER[f.k];
              const n = f.k === 'all' ? liveAlerts.length : liveAlerts.filter(a => a.sev === sev).length;
              return (
                <CCFilterPill key={f.k} on={active} color={f.color || CC.accent}
                  onClick={() => toggleAlertFilter(f.k)}
                  title="Filters apply to the map and the panel list"
                  style={{ background: active ? ccAlpha(f.color || CC.accent, .18) : CC.glassChrome, backdropFilter: 'blur(8px)', WebkitBackdropFilter: 'blur(8px)' }}>
                  {f.label}
                  {n > 0 && <CCMono size={10} style={{ opacity: .85 }}>{n}</CCMono>}
                </CCFilterPill>
              );
            })}
          </div>
        </div>
      )}

      {/* ── Desktop: ingredients rail ───────────────────────────────────── */}
      {!isMobile && (
        <CCGlass strong radius={14} padding={16} style={{
          position: 'absolute', top: chromeTop, ...railSide, width: RAIL_W, zIndex: 15,
          animation: 'rise .7s .2s ease-out both', fontFamily: CC.sans,
        }}>
          <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'baseline', gap: 8 }}>
            <CCEyebrow size={10} spacing=".18em" color={CC.text3}>Ingredients</CCEyebrow>
            <CCMono size={10} color={CC.muted}>{railStamp || '—'}</CCMono>
          </div>
          {railStorm && railStorm.where && (
            <div style={{ fontSize: 11, color: CC.text2, marginTop: 6, whiteSpace: 'nowrap', overflow: 'hidden', textOverflow: 'ellipsis' }}
                 title={railStorm.where}>
              {railStorm.where}
            </div>
          )}
          {railHasData ? (
            <div style={{ display: 'grid', gridTemplateColumns: 'repeat(5, 1fr)', gap: 8, marginTop: 14, height: 110, alignItems: 'end' }}>
              {CC_INGREDIENTS.map((row, i) => {
                const raw = railValues[row.k];
                const num = ccNum(raw);
                const pct = num == null ? 0 : Math.max(0, Math.min(100, (num / row.max) * 100));
                const hot = pct >= 60;
                return (
                  <div key={row.k} style={{ display: 'flex', flexDirection: 'column', alignItems: 'center', gap: 6, height: '100%', justifyContent: 'flex-end' }}>
                    <CCMono size={10} weight={700} color={num == null ? CC.muted : CC.fg}>{ccFmtNum(raw, row.d)}</CCMono>
                    <div style={{
                      width: '100%', height: `${Math.max(4, pct)}%`, borderRadius: 5,
                      background: num == null ? CC.divider
                        : hot ? 'linear-gradient(180deg,#ef4444,#f97316)' : 'linear-gradient(180deg,#f97316,#eab308)',
                      transformOrigin: 'bottom', animation: `grow 1s ${(0.3 + i * 0.1).toFixed(1)}s ease-out both`,
                    }} />
                    <div style={{ fontSize: 8, color: CC.muted, letterSpacing: '.06em' }}>{row.k}</div>
                  </div>
                );
              })}
            </div>
          ) : (
            <div style={{ display: 'flex', flexDirection: 'column', gap: 6, marginTop: 12, fontSize: 11, fontFamily: CC.mono }}>
              {CC_INGREDIENTS.map(row => (
                <div key={row.k} style={{ display: 'flex', justifyContent: 'space-between' }}>
                  <span style={{ color: CC.text2 }}>{row.k}</span>
                  <span style={{ color: CC.muted }}>—</span>
                </div>
              ))}
              <div style={{ fontSize: 10, color: CC.muted, marginTop: 4, fontFamily: CC.sans, lineHeight: 1.45 }}>
                No environmental indices on the current scan.
              </div>
            </div>
          )}
          {railEvidence && (
            <React.Fragment>
              <CCRule style={{ marginTop: 14 }} />
              <CCEyebrow style={{ marginTop: 12 }}>Radar evidence</CCEyebrow>
              <div style={{ display: 'flex', flexDirection: 'column', gap: 6, marginTop: 8, fontSize: 11, fontFamily: CC.mono }}>
                <div style={{ display: 'flex', justifyContent: 'space-between', gap: 8 }}>
                  <span style={{ color: CC.text2 }}>Vrot</span>
                  <span style={{ color: railEvidence.vrot_kt ? CC.fg : CC.muted }}>
                    {railEvidence.vrot_kt ? `${Math.round(railEvidence.vrot_kt)} kt` : '—'}
                  </span>
                </div>
                <div style={{ display: 'flex', justifyContent: 'space-between', gap: 8 }}>
                  <span style={{ color: CC.text2 }}>Site / range</span>
                  <span style={{ color: railEvidence.vrot_site ? CC.fg : CC.muted }}>
                    {railEvidence.vrot_site
                      ? `${railEvidence.vrot_site}${railEvidence.vrot_range_km ? ` · ${Math.round(railEvidence.vrot_range_km)} km` : ''}`
                      : '—'}
                  </span>
                </div>
                <div style={{ display: 'flex', justifyContent: 'space-between', gap: 8 }}>
                  <span style={{ color: CC.text2 }}>TDS</span>
                  <span style={{ color: railEvidence.tds_detected ? CC.tds : CC.muted }}>
                    {railEvidence.tds_detected ? 'detected' : 'none'}
                  </span>
                </div>
              </div>
            </React.Fragment>
          )}
        </CCGlass>
      )}

      {/* ── Desktop: layer chips (every map layer lives here) ───────────── */}
      {!isMobile && (
        <div style={{
          position: 'absolute', top: 396, ...railSide, width: RAIL_W, zIndex: 16,
          display: 'flex', flexWrap: 'wrap', gap: 6, alignItems: 'flex-start',
          animation: 'rise .7s .25s ease-out both', pointerEvents: 'none',
        }}>
          {layerChips}
        </div>
      )}
      {/* Click-away backdrop for the radar popover */}
      {!isMobile && radarPopOpen && (
        <div onClick={() => setRadarPopOpen(false)} style={{ position: 'absolute', inset: 0, zIndex: 14 }} />
      )}

      {/* ── Legends ─────────────────────────────────────────────────────── */}
      {fieldLegendShown && !legendsHidden && legendCard(legendBase, '◌ CALM Monitoring Zones', (
        <React.Fragment>
          {fieldHasZones ? (
            <React.Fragment>
              {[{ k: 'Monitoring', fill: 'rgba(111,155,211,0.10)', op: 0.55 },
                { k: 'Concentrated', fill: 'rgba(111,155,211,0.16)', op: 0.7 }].map(row => (
                <div key={row.k} style={{ display: 'flex', alignItems: 'center', gap: 8, marginBottom: 5 }}>
                  <div style={{ width: 16, height: 12, borderRadius: 3, background: row.fill, flexShrink: 0,
                                border: `1px dashed rgba(111,155,211,${row.op})` }} />
                  <span style={{ fontSize: 10, color: CC.text3, lineHeight: 1.4 }}>{row.k}</span>
                </div>
              ))}
              <div style={{ fontSize: 9, color: CC.muted, lineHeight: 1.45, marginTop: 4 }}>
                Where CALM's low-level signals clustered · last 6 h<br />
                Situational awareness — not predictions or warnings
              </div>
            </React.Fragment>
          ) : (
            <div style={{ fontSize: 9.5, color: CC.muted, lineHeight: 1.5 }}>
              <span style={{ color: CC.text3 }}>No zones right now.</span><br />
              CALM's signals aren't clustered anywhere in the last 6 h — zones
              appear when scans concentrate over an area.
            </div>
          )}
        </React.Fragment>
      ))}
      {spcEnabled && spcGeoJson && !legendsHidden && legendCard(legendBase + _fieldOff, `SPC Day ${spcDay} Outlook`, (
        <React.Fragment>
          {Object.entries(window.SPC_COLORS || SPC_COLORS).map(([key, val]) => (
            <div key={key} style={{ display: 'flex', alignItems: 'center', gap: 7, marginBottom: 5 }}>
              <div style={{ width: 12, height: 12, borderRadius: 2, background: val.fill, opacity: 0.8, border: `1px solid ${val.stroke}`, flexShrink: 0 }} />
              <span style={{ fontSize: 11, color: CC.text3 }}>{val.label}</span>
            </div>
          ))}
        </React.Fragment>
      ))}
      {rotEnabled && rotOverlay && !legendsHidden && legendCard(legendBase + _fieldOff + ((spcEnabled && spcGeoJson) ? 182 : 0), '⟳ Rotation Track · 60 min', (
        <React.Fragment>
          <div style={{ height: 8, borderRadius: 4, marginBottom: 4,
                        background: 'linear-gradient(90deg, #0d0887, #7e03a8, #cc4778, #f89441, #f0f921)' }} />
          <div style={{ display: 'flex', justifyContent: 'space-between', fontSize: 9.5, color: CC.text3 }}>
            <span>weak</span><span>strong</span>
          </div>
          <div style={{ fontSize: 9, color: CC.muted, marginTop: 5 }}>
            MRMS measured low-level rotation
            {rotOverlay.valid_utc ? ` · ${String(rotOverlay.valid_utc).slice(11, 16)}Z` : ''}
          </div>
        </React.Fragment>
      ))}
      {wedgeShown && !legendsHidden && legendCard(
        legendBase + _fieldOff + ((spcEnabled && spcGeoJson) ? 182 : 0) + ((rotEnabled && rotOverlay) ? 100 : 0),
        '⤳ Projected Path · 40 min', (
        <React.Fragment>
          <div style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
            <svg viewBox="0 0 40 20" width="40" height="20" style={{ flexShrink: 0 }}>
              <polygon points="6,7 6,13 37,17 37,3" fill="#9b7bd8" fillOpacity="0.14"
                       stroke="#9b7bd8" strokeWidth="1.4" strokeDasharray="3.5 2.5" />
              <circle cx="7" cy="10" r="3.4" fill={CC.nws.warning} stroke="#fff" strokeWidth="1.2" />
            </svg>
            <span style={{ fontSize: 10, color: CC.text3, lineHeight: 1.35 }}>
              Where the storm is headed
            </span>
          </div>
          <div style={{ fontSize: 9, color: CC.muted, marginTop: 6, lineHeight: 1.45 }}>
            CALM projection — not an NWS warning
          </div>
        </React.Fragment>
      ), 210)}

      {/* Zoom / locate (+ play on mobile, stacked under the pill) */}
      <MapControls T={T} tk={tk} alertShown={alertShown} mapApi={mapApi}
        playing={playing} onPlayPause={() => setPlaying(p => !p)}
        showPlay={isMobile && (radarMode === 'national' || localFrames.length > 1)} />

      {/* Storm panel. On mobile it sits ABOVE the fixed 76px tab bar — the
          wrapper is the offset parent, so the sheet's own bottom:0 lands at 76. */}
      {isMobile ? (
        <div style={{ position: 'absolute', left: 0, right: 0, bottom: CC.tabbarH, height: 0, zIndex: 15 }}>
          <StormPanel T={T} tk={tk} setScreen={setScreen} setSelected={setSelected} selected={selected} livePredictions={livePredictions} liveAlerts={liveAlerts} liveDataSource={liveDataSource} scanMeta={scanMeta} onInspect={(lat, lon) => setInspectPoint({ lat, lon })} onCollapse={setPanelCollapsed} onHeightChange={setPanelH} alertFilters={alertFilters} />
        </div>
      ) : (
        <StormPanel T={T} tk={tk} setScreen={setScreen} setSelected={setSelected} selected={selected} livePredictions={livePredictions} liveAlerts={liveAlerts} liveDataSource={liveDataSource} scanMeta={scanMeta} onInspect={(lat, lon) => setInspectPoint({ lat, lon })} onCollapse={setPanelCollapsed} onHeightChange={setPanelH} alertFilters={alertFilters} />
      )}

      {/* ── Mobile: alert-type filter strip, directly above the sheet ───── */}
      {isMobile && (
        <div style={{
          position: 'absolute', bottom: CC.tabbarH + panelH, left: 0, right: 0, zIndex: 16,
          display: 'flex', gap: 6, alignItems: 'center', padding: '8px 12px', boxSizing: 'border-box',
          background: 'rgba(10,14,23,.92)', backdropFilter: 'blur(12px)', WebkitBackdropFilter: 'blur(12px)',
          borderTop: `1px solid ${CC.divider}`, transition: 'bottom 0.25s ease',
        }}>
          <div style={{
            display: 'flex', gap: 6, alignItems: 'center', flex: 1, minWidth: 0,
            overflowX: 'auto', WebkitOverflowScrolling: 'touch', flexWrap: 'nowrap', scrollbarWidth: 'none',
          }}>
            {FILTER_BTNS.map(f => {
              const active = isFilterActive(f.k);
              const sev = SEV_FILTER[f.k];
              const n = f.k === 'all' ? liveAlerts.length : liveAlerts.filter(a => a.sev === sev).length;
              return (
                <span key={f.k} onClick={() => toggleAlertFilter(f.k)} style={{
                  display: 'inline-flex', alignItems: 'center', gap: 5, flexShrink: 0,
                  padding: '7px 12px', borderRadius: 8, minHeight: 34, boxSizing: 'border-box',
                  fontSize: 12, fontWeight: 600, cursor: 'pointer', userSelect: 'none', whiteSpace: 'nowrap',
                  background: active ? (f.color || CC.accent) : 'transparent',
                  color: active ? '#fff' : CC.text2,
                  border: `1px solid ${active ? 'transparent' : CC.border2}`,
                  transition: 'background .15s, color .15s',
                }}>
                  {f.label}
                  {n > 0 && <CCMono size={10} style={{ opacity: active ? .9 : .6 }}>{n}</CCMono>}
                </span>
              );
            })}
          </div>
          {(() => {
            const n = [spcEnabled, rotEnabled, lightningOn, fieldOn, effectiveSource === 'mrms', !polysOn, !tracksOn].filter(Boolean).length;
            return (
              <CCFilterPill on={n > 0} onClick={() => setLayersOpen(true)} title="Map layers"
                style={{ marginLeft: 'auto', flexShrink: 0, minHeight: 34, padding: '7px 12px' }}>
                ◧ Layers{n > 0 && <CCMono size={10}>{n}</CCMono>}
              </CCFilterPill>
            );
          })()}
        </div>
      )}

      {/* ── Timeline / local-scan freshness chip ────────────────────────── */}
      {radarMode === 'national' ? (
        <MapTimeline T={T} tk={tk}
          playing={playing} onPlayPause={() => setPlaying(p => !p)}
          frameIndex={Math.max(0, frameIndex)} frameCount={timelineFrames.length}
          onScrub={(i) => { setPlaying(false); setFrameIndex(i); setSeekTo(i); }}
          frameTime={frameTime} />
      ) : localFrames.length > 1 ? (
        // Local mode animates its own scan frames through the same timeline.
        <MapTimeline T={T} tk={tk}
          playing={playing} onPlayPause={() => setPlaying(p => !p)}
          frameIndex={localIdx} frameCount={localFrames.length}
          onScrub={(i) => { setPlaying(false); setLocalIdx(i); }}
          frameTime={localFrames[localIdx] && localFrames[localIdx].scan_utc
            ? new Date(localFrames[localIdx].scan_utc) : null} />
      ) : (
        // Single frame (site just switched / sparse VCP): freshness chip.
        <CCMonoChip style={{
          position: 'absolute', left: '50%', transform: 'translateX(-50%)',
          bottom: isMobile ? CC.tabbarH + panelH + 50 : CC.inset, zIndex: 15,
          padding: '8px 14px', boxShadow: CC.shadowChrome, transition: 'bottom 0.25s ease',
        }}>
          📡 {localMeta
            ? `${localMeta.site} · ${localProduct} · ${localMeta.age_s != null ? Math.max(1, Math.round(localMeta.age_s / 60)) + ' min old' : 'live'}`
            : 'Loading local radar…'}
          <span style={{ color: CC.muted }}> · latest scan</span>
        </CCMonoChip>
      )}

      {isMobile && layersOpen && (
        <MobileLayersSheet T={T} tk={tk}
          spcEnabled={spcEnabled} setSpcEnabled={setSpcEnabled}
          spcDay={spcDay} setSpcDay={setSpcDay} spcLoading={spcLoading}
          rotEnabled={rotEnabled} setRotEnabled={setRotEnabled}
          mrmsDisabled={mrmsDisabled} effectiveSource={effectiveSource}
          radarSource={radarSource} setSource={setSource} mrmsWarming={mrmsWarming}
          lightningOn={lightningOn} setLightningOn={setLightningOn}
          lightningStatus={lightningStatus} lightningCount={lightningCount}
          fieldOn={fieldOn} setFieldOn={setFieldOn}
          radarMode={radarMode} setRadarMode={setRadarMode}
          localProduct={localProduct} setLocalProduct={setLocalProduct} localMeta={localMeta}
          localSite={localSite} setLocalSite={setLocalSite}
          polysOn={polysOn} setPolysOn={setPolysOn}
          tracksOn={tracksOn} setTracksOn={setTracksOn}
          onClose={() => setLayersOpen(false)} />
      )}

      {alertShown && (
        <AlertOverlay T={T} tk={tk} intensity={tk.alert}
          liveAlerts={liveAlerts}
          onDismiss={() => setAlertShown(false)}
          onOpen={() => { setAlertShown(false); setScreen('alerts'); }} />
      )}
      {inspectPoint && (
        <LocationInspectModal
          T={T} tk={tk}
          lat={inspectPoint.lat} lon={inspectPoint.lon}
          livePredictions={livePredictions} liveAlerts={liveAlerts}
          onClose={() => setInspectPoint(null)} />
      )}
      {spcPopup && (
        <SpcOutlookModal
          T={T} tk={tk}
          feature={spcPopup.feature} day={spcPopup.day}
          onClose={() => setSpcPopup(null)} />
      )}
    </div>
  );
}

// ── Shared layer-control primitives ─────────────────────────────────────────
// Used by the mobile Layers sheet. Restyled onto the Command Center tokens;
// the desktop equivalents are now the CCLayerChip cluster on the right rail.
function LayerSwitch({ T, on, onTap, color }) {
  const c = color || CC.accent;
  return (
    <div onClick={onTap} style={{
      width: 46, height: 27, borderRadius: 14, flexShrink: 0, cursor: 'pointer',
      background: on ? c : CC.soft,
      border: `1px solid ${on ? 'transparent' : CC.border2}`,
      position: 'relative', transition: 'background 0.18s',
      boxShadow: on ? `0 0 12px ${ccAlpha(c, .5)}` : 'none',
    }}>
      <div style={{
        position: 'absolute', top: 2, left: on ? 21 : 2, width: 21, height: 21,
        borderRadius: '50%', background: '#fff', transition: 'left 0.18s',
        boxShadow: '0 1px 4px rgba(0,0,0,0.4)',
      }} />
    </div>
  );
}

function LayerRow({ T, icon, iconBg, title, desc, right, children }) {
  return (
    <div style={{ padding: '13px 16px', borderBottom: `1px solid ${CC.divider}` }}>
      <div style={{ display: 'flex', alignItems: 'center', gap: 12 }}>
        <div style={{ width: 36, height: 36, borderRadius: 10, background: iconBg, display: 'grid', placeItems: 'center', fontSize: 16, flexShrink: 0 }}>{icon}</div>
        <div style={{ flex: 1, minWidth: 0 }}>
          <div style={{ fontSize: 14, fontWeight: 600, color: CC.fg }}>{title}</div>
          <div style={{ fontSize: 11.5, color: CC.text2, marginTop: 2, lineHeight: 1.4 }}>{desc}</div>
        </div>
        {right}
      </div>
      {children}
    </div>
  );
}

// ── MobileLayersSheet — map-layer toggles as a labeled glass bottom sheet ───
function MobileLayersSheet({ T, tk, spcEnabled, setSpcEnabled, spcDay, setSpcDay, spcLoading,
                             rotEnabled, setRotEnabled, mrmsDisabled, effectiveSource, radarSource,
                             setSource, mrmsWarming, lightningOn, setLightningOn,
                             lightningStatus, lightningCount, fieldOn, setFieldOn,
                             radarMode, setRadarMode, localProduct, setLocalProduct, localMeta,
                             localSite, setLocalSite, polysOn, setPolysOn, tracksOn, setTracksOn,
                             onClose }) {
  return (
    <React.Fragment>
      <div onClick={onClose} style={{ position: 'absolute', inset: 0, zIndex: 40, background: 'rgba(0,0,0,0.55)', animation: 'fade .25s ease-out both' }} />
      <div style={{
        position: 'absolute', bottom: 0, left: 0, right: 0, zIndex: 41,
        background: 'rgba(19,25,39,.92)', backdropFilter: 'blur(18px)', WebkitBackdropFilter: 'blur(18px)',
        borderRadius: '20px 20px 0 0', borderTop: `1px solid ${CC.divider}`, boxShadow: CC.shadowChrome,
        fontFamily: CC.sans, color: CC.fg, maxHeight: '86vh', overflowY: 'auto',
        paddingBottom: 'env(safe-area-inset-bottom, 8px)', animation: 'rise .35s ease-out both',
      }}>
        <div style={{ width: 36, height: 4, background: CC.border2, borderRadius: 2, margin: '10px auto 4px' }} />
        <div style={{ display: 'flex', alignItems: 'center', padding: '6px 16px 10px' }}>
          <div style={{ fontSize: 15, fontWeight: 700, color: CC.fg }}>Map layers</div>
          <CCButton variant="tinted" size="sm" onClick={onClose} style={{ marginLeft: 'auto' }}>Done</CCButton>
        </div>

        {/* Radar source — National mosaic vs nearest-site Level III products */}
        <div style={{ padding: '13px 16px', borderBottom: `1px solid ${CC.divider}` }}>
          <CCEyebrow style={{ marginBottom: 10 }}>Radar source</CCEyebrow>
          <CCSegmented pad={4} style={{ display: 'flex', width: '100%' }}
            options={[{ value: 'national', label: 'NATIONAL' }, { value: 'local', label: 'LOCAL' }]}
            value={radarMode} onChange={setRadarMode} />
          {radarMode === 'local' && (
            <React.Fragment>
              <CCSegmented pad={4} style={{ display: 'flex', width: '100%', marginTop: 8 }}
                options={['REF', 'VEL', 'CC', 'ZDR'].map(p => ({ value: p, label: p }))}
                value={localProduct} onChange={setLocalProduct} />
              <div style={{ display: 'flex', flexWrap: 'wrap', gap: 6, marginTop: 8 }}>
                {[null].concat((((localMeta && localMeta.nearby_sites) || []).map(s => s.id))).map(sid => (
                  <CCLayerChip key={sid || 'auto'} on={localSite === sid} onClick={() => setLocalSite(sid)}
                    style={{ fontFamily: CC.mono, padding: '8px 12px' }}>{sid || 'AUTO'}</CCLayerChip>
                ))}
              </div>
              <div style={{ fontSize: 10.5, color: CC.text2, marginTop: 9, lineHeight: 1.5, fontFamily: CC.mono }}>
                {localMeta
                  ? `${localMeta.site} · ${localMeta.product_used} · ${localMeta.age_s != null ? Math.max(1, Math.round(localMeta.age_s / 60)) + ' min old' : ''} · ${localMeta.value_label}`
                  : 'Loading nearest site…'}
              </div>
              <div style={{ fontSize: 10, color: CC.muted, marginTop: 5, lineHeight: 1.45 }}>
                AUTO follows the map; the timeline animates the last ~8 scans.
              </div>
            </React.Fragment>
          )}
        </div>

        <LayerRow T={T} icon="🗺️" iconBg={ccAlpha(CC.spcEnh, .15)} title={`SPC outlooks${spcLoading ? ' · loading…' : ''}`}
          desc="Storm Prediction Center severe-weather risk areas"
          right={<LayerSwitch T={T} on={spcEnabled} color={CC.spcEnh} onTap={() => setSpcEnabled(e => !e)} />}>
          {spcEnabled && (
            <div style={{ display: 'flex', gap: 6, marginTop: 10, marginLeft: 48 }}>
              {[1, 2, 3].map(d => (
                <CCLayerChip key={d} on={spcDay === d} color={CC.spcEnh} onClick={() => setSpcDay(d)}
                  style={{ padding: '7px 14px', fontSize: 12 }}>Day {d}</CCLayerChip>
              ))}
            </div>
          )}
        </LayerRow>

        <LayerRow T={T} icon="▦" iconBg={ccAlpha(CC.nws.warning, .18)} title="NWS polygons"
          desc="Official warning / watch outlines on the map"
          right={<LayerSwitch T={T} on={polysOn} color={CC.nws.warning} onTap={() => setPolysOn(v => !v)} />} />

        <LayerRow T={T} icon="⤳" iconBg="rgba(155,123,216,0.2)" title="Storm tracks"
          desc="Dashed wedge along each storm's projected path (next ~40 min)"
          right={<LayerSwitch T={T} on={tracksOn} color="#9b7bd8" onTap={() => setTracksOn(v => !v)} />} />

        <LayerRow T={T} icon="⟳" iconBg="rgba(167,139,250,0.2)" title="Rotation track"
          desc="60-min swath of measured low-level rotation (MRMS)"
          right={<LayerSwitch T={T} on={rotEnabled} color="#a78bfa" onTap={() => setRotEnabled(v => !v)} />} />

        {!mrmsDisabled && (
          <LayerRow T={T} icon="📡" iconBg={ccAlpha(CC.good, .16)} title={`HD radar${mrmsWarming ? ' · warming up…' : ''}`}
            desc="MRMS 1 km imagery — stays sharp when zoomed in"
            right={<LayerSwitch T={T} on={effectiveSource === 'mrms'} color={CC.good}
              onTap={() => setSource(radarSource === 'mrms' ? 'rainviewer' : 'mrms')} />} />
        )}

        <LayerRow T={T} icon="⚡" iconBg={ccAlpha(CC.warn, .16)}
          title={`Lightning${lightningOn && lightningStatus === 'live' && lightningCount > 0 ? ` · ${lightningCount} strikes` : lightningOn && lightningStatus === 'error' ? ' · feed down' : ''}`}
          desc="GOES satellite total lightning — in-cloud + cloud-to-ground"
          right={<LayerSwitch T={T} on={lightningOn} color={CC.warn} onTap={() => setLightningOn(v => !v)} />} />

        <LayerRow T={T} icon="◌" iconBg={ccAlpha(CC.nws.flood, .18)} title="CALM monitoring zones"
          desc="Faint shading where CALM's low-level signals cluster — awareness, not predictions"
          right={<LayerSwitch T={T} on={fieldOn} color={CC.nws.flood} onTap={() => setFieldOn(v => !v)} />} />
      </div>
    </React.Fragment>
  );
}

Object.assign(window, { MapScreen, ForecastTracker, MobileLayersSheet });
