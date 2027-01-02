// MapScreen.js — main map screen + ForecastTracker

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

  const sevColor = s => ({ extreme: '#1d4ed8', high: accent, moderate: '#d97a3a', low: '#b5912a' })[s] || accent;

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
  const activeConf = hasData ? Math.round((topPreds[0].conf || 0) * Math.pow(DECAY, frameIdx)) : 0;
  const activeLoc = topPreds[0] ? (topPreds[0].where || '').split(',')[0] : '';

  return (
    <div style={{ position: 'relative', height: '100%', display: 'flex', flexDirection: 'column', overflow: 'hidden' }}>
      <div style={{ flex: 1, position: 'relative', overflow: 'hidden' }}>
        <svg width="100%" height="100%" viewBox={`0 0 ${W} ${H}`} preserveAspectRatio="xMidYMid meet" style={{ display: 'block' }}>
          <rect width={W} height={H} fill={T.card} />
          <g stroke={T.dividerSoft} strokeWidth="0.5" opacity="0.45">
            {[50, 100, 150].map(y => <line key={y} x1="0" y1={y} x2={W} y2={y} />)}
            {[85, 170, 255].map(x => <line key={x} x1={x} y1="0" x2={x} y2={H} />)}
          </g>
          {hasData ? (
            <>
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
                fill="none" stroke={primaryTrack[0]?.color || accent} strokeWidth="1.5" strokeDasharray="4 3" opacity="0.55" />
              {primaryTrack.map((node, i) => (
                <text key={i} x={node.x} y={node.y - 14}
                  textAnchor="middle" fontSize="8"
                  fill={i === frameIdx ? node.color : T.muted}
                  fontFamily="IBM Plex Mono, monospace"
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
                      fill={isPast ? T.divider : node.color}
                      opacity={isActive ? 1 : isPast ? 0.35 : 0.65} />
                    {isActive && (
                      <text x={node.x} y={node.y + 20}
                        textAnchor="middle" fontSize="10" fill={node.color}
                        fontWeight="700" fontFamily="IBM Plex Mono, monospace">
                        {node.conf}%
                      </text>
                    )}
                  </g>
                );
              })}
            </>
          ) : (
            <>
              <circle cx={W / 2} cy={H / 2} r={42} fill={T.soft} opacity="0.5" />
              <circle cx={W / 2} cy={H / 2} r={26} fill={T.divider} opacity="0.5" />
              <text x={W / 2} y={H / 2 + 4} textAnchor="middle" fontSize="11"
                fill={T.muted} fontFamily="IBM Plex Mono, monospace">ALL CLEAR</text>
            </>
          )}
        </svg>

        <div style={{ position: 'absolute', top: 10, left: 12, display: 'flex', gap: 6 }}>
          <div style={{ background: T.chromeBg, backdropFilter: 'blur(8px)', padding: '4px 10px', borderRadius: 6, fontSize: 10, border: T.chromeBorder, color: T.fg, fontFamily: '"IBM Plex Mono", ui-monospace, monospace' }}>
            CALM FORECAST · {STEPS[frameIdx]}
            {/* CALM probability % hidden — risk tier carries the signal */}
          </div>
          {hasData && activeLoc && (
            <div style={{ background: T.chromeBg, backdropFilter: 'blur(8px)', padding: '4px 10px', borderRadius: 6, fontSize: 10, border: T.chromeBorder, color: T.muted, fontFamily: '"IBM Plex Mono", ui-monospace, monospace' }}>
              {activeLoc}
            </div>
          )}
        </div>
      </div>

      <div style={{ padding: '10px 16px 12px', borderTop: `1px solid ${T.divider}`, background: T.card }}>
        <div style={{ display: 'flex', justifyContent: 'space-between', marginBottom: 6 }}>
          {STEPS.map((s, i) => (
            <span key={i} onClick={() => { setFrameIdx(i); setPlaying(false); }}
              style={{ fontSize: 9, cursor: 'pointer', color: i === frameIdx ? accent : T.muted, fontFamily: '"IBM Plex Mono", ui-monospace, monospace', fontWeight: i === frameIdx ? 700 : 400 }}>
              {s}
            </span>
          ))}
        </div>

        <div style={{ display: 'flex', alignItems: 'center', gap: 10 }}>
          <div onClick={() => setPlaying(p => !p)}
            style={{ fontSize: 10, color: T.muted, cursor: 'pointer', userSelect: 'none', width: 14, flexShrink: 0, lineHeight: 1 }}>
            {playing ? '⏸' : '▶'}
          </div>
          <div style={{ flex: 1, position: 'relative', cursor: 'pointer' }}
            onClick={(e) => {
              const r = e.currentTarget.getBoundingClientRect();
              const pct = Math.max(0, Math.min(0.999, (e.clientX - r.left) / r.width));
              setFrameIdx(Math.round(pct * (STEPS.length - 1)));
              setPlaying(false);
            }}>
            <div style={{ height: 4, background: T.dividerSoft, borderRadius: 2, position: 'relative' }}>
              <div style={{ width: `${(frameIdx / (STEPS.length - 1)) * 100}%`, height: '100%', background: accent, borderRadius: 2, transition: 'width 0.3s ease' }} />
              <div style={{ position: 'absolute', left: `${(frameIdx / (STEPS.length - 1)) * 100}%`, top: '50%', transform: 'translate(-50%,-50%)', width: 12, height: 12, borderRadius: '50%', background: accent, border: `2px solid ${T.card}`, boxShadow: '0 1px 4px rgba(0,0,0,0.3)' }} />
            </div>
          </div>
        </div>

        {hasData && (
          <div style={{ display: 'flex', gap: 4, marginTop: 8, alignItems: 'flex-end', height: 24 }}>
            {STEPS.map((s, i) => {
              const conf = Math.round((topPreds[0]?.conf || 0) * Math.pow(DECAY, i));
              const barH = Math.max(3, Math.round(conf / 5));
              return (
                <div key={i} style={{ flex: 1, display: 'flex', flexDirection: 'column', alignItems: 'center', gap: 2 }}>
                  <div style={{ width: '100%', height: barH, background: i <= frameIdx ? accent : T.divider, borderRadius: 2, opacity: i <= frameIdx ? 1 : 0.4, transition: 'all 0.3s' }} />
                  <span style={{ fontSize: 8, color: T.muted, fontFamily: '"IBM Plex Mono", ui-monospace, monospace' }}>{conf}%</span>
                </div>
              );
            })}
          </div>
        )}
      </div>
    </div>
  );
}

function MapScreen({ T, tk, setScreen, setSelected, selected, alertShown, setAlertShown, livePredictions, liveAlerts, liveDataSource, scanMeta = {}, radarFrames = [], userPos = null }) {
  const isMobile = useIsMobile();
  const [layer, setLayer] = React.useState('Radar');
  const frames = radarFrames;
  const [frameIndex, setFrameIndex] = React.useState(-1);
  const [seekTo, setSeekTo] = React.useState(null);
  const [playing, setPlaying] = React.useState(true);
  const [alertFilters, setAlertFilters] = React.useState(() => new Set());
  const [panelCollapsed, setPanelCollapsed] = React.useState(false);
  // Mobile bottom-sheet height reported by StormPanel (peek 54 / half 300 / full)
  // — the filter strip, legends and play button ride on top of it.
  const [panelH, setPanelH] = React.useState(300);
  const [layersOpen, setLayersOpen] = React.useState(false);
  // Desktop grouped controls (2026-08-25): Alerts + Layers dropdown cards
  const [filtersOpen, setFiltersOpen] = React.useState(false);
  const [layersPopOpen, setLayersPopOpen] = React.useState(false);
  const [radarPopOpen, setRadarPopOpen] = React.useState(false);
  // Local single-site radar (2026-08-25): National mosaic vs nearest-site
  // Level III with product switching. Latest scan only — the animation
  // timeline stays a National feature. VEL is BASE velocity (N0G-first).
  // (Fetch effect lives below the mapApi declaration — it reads map center.)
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

  const filteredPolygons = liveAlerts.filter(a =>
    alertFilters.size === 0 || _activeSevs.has(a.sev)
  );

  // Projected-path wedges are only drawn when the backend could establish
  // storm motion, so the legend follows what's actually on the map.
  const wedgeShown = livePredictions.some(p =>
    p.is_ml_prediction !== false && p.projected_path && p.projected_path.polygon
  );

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
    { k: 'tornado_warning', label: 'TOR Warn',  color: '#C4463B' },
    { k: 'tornado_watch',   label: 'TOR Watch', color: '#d97a3a' },
    { k: 'svr',             label: 'SVR',       color: '#c9a84a' },
    { k: 'flood',           label: 'Flood',     color: '#6f9bd3' },
  ];

  return (
    <div style={{ position: 'absolute', inset: 0, overflow: 'hidden' }}>
      <LiveRadarMap T={T} tk={tk} livePredictions={livePredictions.filter(p => p.is_ml_prediction !== false)} zoom={6}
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

      {/* Alert type filter strip.
          Mobile (2026-08-15 QOL): only the alert-type filters live here, with
          counts and 40px touch targets; the map-layer toggles (SPC/ROT/HD/⚡)
          moved into the Layers sheet — two different concepts, two controls. */}
      <div style={isMobile ? {
        position: 'absolute', bottom: panelH, left: 0, right: 0, zIndex: 16,
        display: 'flex', gap: 6, alignItems: 'center', padding: '8px 12px',
        background: 'rgba(10,14,22,0.92)', backdropFilter: 'blur(12px)',
        borderTop: '1px solid rgba(255,255,255,0.08)',
        transition: 'bottom 0.25s ease',
      } : {
        position: 'absolute', top: tk.density === 'compact' ? 72 : 88,
        left: tk.sidebar === 'left' ? 340 : 16,
        display: 'flex', gap: 8, zIndex: 15, alignItems: 'flex-start',
      }}>
        {/* Mobile: pills scroll in their own lane so the Layers button stays
            pinned and always discoverable on narrow screens. */}
        {isMobile && <div style={{
          display: 'flex', gap: 6, alignItems: 'center', flex: 1, minWidth: 0,
          overflowX: 'auto', WebkitOverflowScrolling: 'touch', flexWrap: 'nowrap',
          scrollbarWidth: 'none',
        }}>
        {FILTER_BTNS.map(f => {
          const active = isFilterActive(f.k);
          const sev = SEV_FILTER[f.k];
          const n = f.k === 'all' ? liveAlerts.length : liveAlerts.filter(a => a.sev === sev).length;
          return (
            <button key={f.k} onClick={() => toggleAlertFilter(f.k)} style={{
              padding: isMobile ? '9px 13px' : '4px 10px', borderRadius: isMobile ? 9 : 6,
              fontSize: isMobile ? 12 : 11, fontWeight: 600, minHeight: isMobile ? 38 : undefined,
              cursor: 'pointer', border: isMobile && !active ? '1px solid rgba(255,255,255,0.12)' : 'none',
              outline: 'none', fontFamily: tk.typeface, flexShrink: 0,
              background: active ? (f.color || T.accent || '#3b82f6') : 'transparent',
              color: active ? '#fff' : T.muted,
              transition: 'background 0.15s',
              display: 'flex', alignItems: 'center', gap: 5,
            }}>
              {f.label}
              {isMobile && n > 0 && (
                <span style={{ fontSize: 9.5, fontFamily: '"IBM Plex Mono", monospace', opacity: active ? 0.9 : 0.6 }}>{n}</span>
              )}
            </button>
          );
        })}
        </div>}
        {isMobile && (
          <button onClick={() => setLayersOpen(true)} style={{
            marginLeft: 'auto', padding: '9px 14px', borderRadius: 9,
            fontSize: 12, fontWeight: 600, minHeight: 38, flexShrink: 0,
            cursor: 'pointer', border: '1px solid rgba(255,255,255,0.18)', outline: 'none',
            fontFamily: tk.typeface,
            background: (spcEnabled || rotEnabled || lightningOn || fieldOn || effectiveSource === 'mrms') ? T.navActiveBg : 'rgba(255,255,255,0.06)',
            color: (spcEnabled || rotEnabled || lightningOn || fieldOn || effectiveSource === 'mrms') ? T.navActiveFg : '#e8eaec',
            display: 'flex', alignItems: 'center', gap: 6,
          }}>
            ◧ Layers
            {(() => { const n = [spcEnabled, rotEnabled, lightningOn, fieldOn, effectiveSource === 'mrms'].filter(Boolean).length;
              return n > 0 ? <span style={{ fontSize: 9.5, fontFamily: '"IBM Plex Mono", monospace', opacity: 0.85 }}>{n}</span> : null; })()}
          </button>
        )}
        {/* Desktop (2026-08-25, RR-Weather-style rework): the seven-chip row
            became two grouped dropdown cards — Alerts (multi-select filter
            with live counts) and Layers (labeled switch rows, the same
            components the mobile sheet uses). */}
        {!isMobile && (() => {
          const chromeBtn = {
            display: 'flex', alignItems: 'center', gap: 7, padding: '9px 14px',
            borderRadius: 10, fontSize: 12, fontWeight: 600, cursor: 'pointer',
            border: '1px solid rgba(255,255,255,0.12)', outline: 'none', fontFamily: tk.typeface,
            background: 'rgba(10,14,22,0.92)', backdropFilter: 'blur(12px)',
            color: '#e8eaec', boxShadow: '0 4px 20px rgba(0,0,0,0.5)',
          };
          const popCard = {
            position: 'absolute', top: 'calc(100% + 8px)', left: 0,
            background: 'rgba(10,14,22,0.96)', backdropFilter: 'blur(14px)',
            border: '1px solid rgba(255,255,255,0.12)', borderRadius: 12,
            boxShadow: '0 12px 40px rgba(0,0,0,0.6)', zIndex: 20, fontFamily: tk.typeface,
          };
          const caret = open => ({ fontSize: 9, color: '#8b93a3', transform: open ? 'rotate(180deg)' : 'none', transition: 'transform 0.15s' });
          const layerN = [spcEnabled, rotEnabled, lightningOn, fieldOn, effectiveSource === 'mrms'].filter(Boolean).length;
          const prodPill = (p) => (
            <div key={p} onClick={() => setLocalProduct(p)} style={{
              flex: 1, textAlign: 'center', padding: '8px 0', borderRadius: 8,
              fontSize: 11.5, fontWeight: 700, cursor: 'pointer', letterSpacing: 0.4,
              background: localProduct === p ? (T.accent || '#3b82f6') : 'rgba(255,255,255,0.05)',
              color: localProduct === p ? '#fff' : '#8b93a3',
              border: `1px solid ${localProduct === p ? 'transparent' : 'rgba(255,255,255,0.1)'}`,
            }}>{p}</div>
          );
          return (<React.Fragment>
          <div style={{ position: 'relative' }}>
            <button onClick={() => { setRadarPopOpen(o => !o); setFiltersOpen(false); setLayersPopOpen(false); }} style={chromeBtn}>
              📡 Radar
              <span style={{ fontSize: 10, fontFamily: '"IBM Plex Mono", monospace', color: radarMode === 'local' ? (T.accent || '#3b82f6') : '#8b93a3' }}>
                {radarMode === 'local' ? `${localMeta ? localMeta.site : '…'} · ${localProduct}` : 'National'}
              </span>
              <span style={caret(radarPopOpen)}>▼</span>
            </button>
            {radarPopOpen && (
              <div style={{ ...popCard, width: 272, padding: 12 }}>
                <div style={{ display: 'flex', gap: 6, marginBottom: radarMode === 'local' ? 10 : 0 }}>
                  {[['national', 'NATIONAL RADAR'], ['local', 'LOCAL RADAR']].map(([m, label]) => (
                    <div key={m} onClick={() => setRadarMode(m)} style={{
                      flex: 1, textAlign: 'center', padding: '9px 0', borderRadius: 8,
                      fontSize: 11, fontWeight: 700, cursor: 'pointer', letterSpacing: 0.5,
                      background: radarMode === m ? (T.accent || '#3b82f6') : 'rgba(255,255,255,0.05)',
                      color: radarMode === m ? '#fff' : '#8b93a3',
                      border: `1px solid ${radarMode === m ? 'transparent' : 'rgba(255,255,255,0.1)'}`,
                    }}>{label}</div>
                  ))}
                </div>
                {radarMode === 'local' && (
                  <React.Fragment>
                    <div style={{ display: 'flex', gap: 6 }}>
                      {['REF', 'VEL', 'CC', 'ZDR'].map(prodPill)}
                    </div>
                    <div style={{ display: 'flex', gap: 6, marginTop: 8 }}>
                      {[null, ...(((localMeta && localMeta.nearby_sites) || []).map(s => s.id))].map(sid => (
                        <div key={sid || 'auto'} onClick={() => setLocalSite(sid)} style={{
                          flex: 1, textAlign: 'center', padding: '7px 0', borderRadius: 8,
                          fontSize: 10.5, fontWeight: 700, cursor: 'pointer', letterSpacing: 0.4,
                          fontFamily: '"IBM Plex Mono", monospace',
                          background: localSite === sid ? 'rgba(255,255,255,0.16)' : 'rgba(255,255,255,0.05)',
                          color: localSite === sid ? '#e8eaec' : '#8b93a3',
                          border: `1px solid ${localSite === sid ? 'rgba(255,255,255,0.32)' : 'rgba(255,255,255,0.1)'}`,
                        }}>{sid || 'AUTO'}</div>
                      ))}
                    </div>
                    <div style={{ marginTop: 10, fontSize: 10.5, color: '#8b93a3', lineHeight: 1.5, fontFamily: '"IBM Plex Mono", monospace' }}>
                      {localMeta
                        ? `${localMeta.site} · ${localMeta.product_used} · ${localMeta.age_s != null ? Math.max(1, Math.round(localMeta.age_s / 60)) + ' min old' : ''} · ${localMeta.value_label}`
                        : 'Loading nearest site…'}
                    </div>
                    <div style={{ marginTop: 5, fontSize: 10, color: '#8b93a3', lineHeight: 1.45 }}>
                      AUTO follows the map as you pan; pick a site to pin it. The timeline animates the last ~8 scans.{localProduct === 'VEL' ? ' VEL is base radial velocity.' : ''}
                    </div>
                  </React.Fragment>
                )}
              </div>
            )}
          </div>
          <div style={{ position: 'relative' }}>
            <button onClick={() => { setFiltersOpen(o => !o); setLayersPopOpen(false); setRadarPopOpen(false); }} style={chromeBtn}>
              ⚠ Alerts
              <span style={{ fontSize: 10, fontFamily: '"IBM Plex Mono", monospace', color: alertFilters.size ? (T.accent || '#3b82f6') : '#8b93a3' }}>
                {alertFilters.size === 0 ? `All · ${liveAlerts.length}` : `${alertFilters.size} filter${alertFilters.size > 1 ? 's' : ''}`}
              </span>
              <span style={caret(filtersOpen)}>▼</span>
            </button>
            {filtersOpen && (
              <div style={{ ...popCard, width: 236, overflow: 'hidden' }}>
                {FILTER_BTNS.map(f => {
                  const active = isFilterActive(f.k);
                  const sev = SEV_FILTER[f.k];
                  const n = f.k === 'all' ? liveAlerts.length : liveAlerts.filter(a => a.sev === sev).length;
                  return (
                    <div key={f.k} onClick={() => toggleAlertFilter(f.k)} style={{
                      display: 'flex', alignItems: 'center', gap: 10, padding: '10px 14px',
                      cursor: 'pointer', borderBottom: '1px solid rgba(255,255,255,0.06)',
                      background: active ? 'rgba(255,255,255,0.05)' : 'transparent',
                    }}>
                      <span style={{ width: 9, height: 9, borderRadius: '50%', background: f.color || T.accent || '#3b82f6', opacity: active ? 1 : 0.4, flexShrink: 0 }} />
                      <span style={{ flex: 1, fontSize: 12.5, fontWeight: active ? 700 : 500, color: active ? '#e8eaec' : '#8b93a3' }}>{f.label}</span>
                      <span style={{ fontSize: 10, fontFamily: '"IBM Plex Mono", monospace', color: '#8b93a3' }}>{n}</span>
                      <span style={{ width: 14, fontSize: 12, color: T.accent || '#3b82f6', textAlign: 'center' }}>{active ? '✓' : ''}</span>
                    </div>
                  );
                })}
                <div style={{ padding: '8px 14px', fontSize: 10, color: '#8b93a3', lineHeight: 1.4 }}>
                  Filters apply to the map and the panel list
                </div>
              </div>
            )}
          </div>
          <div style={{ position: 'relative' }}>
            <button onClick={() => { setLayersPopOpen(o => !o); setFiltersOpen(false); setRadarPopOpen(false); }} style={chromeBtn}>
              ◧ Layers
              {layerN > 0 && <span style={{ fontSize: 10, fontFamily: '"IBM Plex Mono", monospace', color: T.accent || '#3b82f6' }}>{layerN}</span>}
              <span style={caret(layersPopOpen)}>▼</span>
            </button>
            {layersPopOpen && (
              <div style={{ ...popCard, width: 304 }}>
                <LayerRow T={T} icon="🗺️" iconBg="rgba(255,128,0,0.15)" title={`SPC outlooks${spcLoading ? ' · loading…' : ''}`}
                  desc="Storm Prediction Center severe-weather risk areas"
                  right={<LayerSwitch T={T} on={spcEnabled} color="#ff8000" onTap={() => setSpcEnabled(e => !e)} />}>
                  {spcEnabled && (
                    <div style={{ display: 'flex', gap: 6, marginTop: 10, marginLeft: 48 }}>
                      {[1, 2, 3].map(d => (
                        <div key={d} onClick={() => setSpcDay(d)} style={{
                          padding: '5px 13px', borderRadius: 8, fontSize: 11.5, fontWeight: 600, cursor: 'pointer',
                          background: spcDay === d ? T.navActiveBg : T.soft,
                          color: spcDay === d ? T.navActiveFg : T.muted,
                          border: `1px solid ${spcDay === d ? 'transparent' : T.divider}`,
                        }}>Day {d}</div>
                      ))}
                    </div>
                  )}
                </LayerRow>
                <LayerRow T={T} icon="⟳" iconBg="rgba(123,45,139,0.2)" title="Rotation track"
                  desc="60-min swath of measured low-level rotation (MRMS)"
                  right={<LayerSwitch T={T} on={rotEnabled} color="#7B2D8B" onTap={() => setRotEnabled(v => !v)} />} />
                {!mrmsDisabled && (
                  <LayerRow T={T} icon="📡" iconBg="rgba(47,158,110,0.18)" title={`HD radar${mrmsWarming ? ' · warming up…' : ''}`}
                    desc="MRMS 1 km imagery — stays sharp when zoomed in"
                    right={<LayerSwitch T={T} on={effectiveSource === 'mrms'} color="#2f9e6e"
                      onTap={() => setSource(radarSource === 'mrms' ? 'rainviewer' : 'mrms')} />} />
                )}
                <LayerRow T={T} icon="⚡" iconBg="rgba(255,215,0,0.14)"
                  title={`Lightning${lightningOn && lightningStatus === 'live' && lightningCount > 0 ? ` · ${lightningCount} strikes` : lightningOn && lightningStatus === 'error' ? ' · feed down' : ''}`}
                  desc="GOES satellite total lightning — in-cloud + cloud-to-ground"
                  right={<LayerSwitch T={T} on={lightningOn} color="#b8990c" onTap={() => setLightningOn(v => !v)} />} />
                <LayerRow T={T} icon="◌" iconBg="rgba(111,155,211,0.16)" title="CALM monitoring zones"
                  desc="Faint shading where CALM's low-level signals cluster — awareness, not predictions"
                  right={<LayerSwitch T={T} on={fieldOn} color="#6f9bd3" onTap={() => setFieldOn(v => !v)} />} />
              </div>
            )}
          </div>
          </React.Fragment>);
        })()}
      </div>
      {/* Click-away backdrop for the desktop dropdown cards */}
      {!isMobile && (filtersOpen || layersPopOpen || radarPopOpen) && (
        <div onClick={() => { setFiltersOpen(false); setLayersPopOpen(false); setRadarPopOpen(false); }}
          style={{ position: 'absolute', inset: 0, zIndex: 14 }} />
      )}

      {/* SPC legend — dodge the alerts panel: same corner + same zIndex meant
          it painted underneath the left-sidebar panel (left:20 w:320 z:15).
          Mobile is checked FIRST: tk.sidebar defaults to 'left', whose 352px
          offset shoved every legend off a phone screen. Legends hide when the
          sheet is at full height (map barely visible, they'd hit the TopBar). */}
      {fieldLegendShown && !(isMobile && panelH > 320) && (
        <div style={{
          position: 'absolute', zIndex: 15,
          ...(isMobile
            ? { left: 16, bottom: panelH + 54 }
            : tk.sidebar === 'left'
              ? { left: 332, bottom: 80 }
              : { left: 16, bottom: tk.sidebar === 'right' ? 80 : (panelCollapsed ? 78 : 340) }),
          background: T.chromeBg, backdropFilter: 'blur(10px)',
          border: T.chromeBorder, borderRadius: 10, padding: '10px 14px',
          boxShadow: T.chromeShadow, minWidth: 150, maxWidth: 220,
        }}>
          <div style={{ fontSize: 10, fontWeight: 700, color: T.muted, letterSpacing: 0.8, textTransform: 'uppercase', marginBottom: 7 }}>
            ◌ CALM Monitoring Zones
          </div>
          {fieldHasZones ? (
            <React.Fragment>
              {[{ k: 'Monitoring', fill: 'rgba(111,155,211,0.10)', op: 0.55 },
                { k: 'Concentrated', fill: 'rgba(111,155,211,0.16)', op: 0.7 }].map(row => (
                <div key={row.k} style={{ display: 'flex', alignItems: 'center', gap: 8, marginBottom: 5 }}>
                  <div style={{ width: 16, height: 12, borderRadius: 3, background: row.fill, flexShrink: 0,
                                border: `1px dashed rgba(111,155,211,${row.op})` }} />
                  <span style={{ fontSize: 10, color: T.mutedStrong, lineHeight: 1.4 }}>{row.k}</span>
                </div>
              ))}
              <div style={{ fontSize: 9, color: T.muted, lineHeight: 1.45, marginTop: 4 }}>
                Where CALM's low-level signals clustered · last 6 h<br />
                Situational awareness — not predictions or warnings
              </div>
            </React.Fragment>
          ) : (
            <div style={{ fontSize: 9.5, color: T.muted, lineHeight: 1.5 }}>
              <span style={{ color: T.mutedStrong }}>No zones right now.</span><br />
              CALM's signals aren't clustered anywhere in the last 6 h — zones
              appear when scans concentrate over an area.
            </div>
          )}
        </div>
      )}
      {spcEnabled && spcGeoJson && !(isMobile && panelH > 320) && (
        <div style={{
          position: 'absolute', zIndex: 15,
          ...(isMobile
            ? { left: 16, bottom: panelH + 54 + _fieldOff }
            : tk.sidebar === 'left'
              ? { left: 332, bottom: 80 + _fieldOff }
              : tk.sidebar === 'right'
                ? { left: 16, bottom: 80 + _fieldOff }
                : { left: 16, bottom: (panelCollapsed ? 78 : 340) + _fieldOff }),
          background: T.chromeBg, backdropFilter: 'blur(10px)',
          border: T.chromeBorder, borderRadius: 10, padding: '10px 14px',
          boxShadow: T.chromeShadow, minWidth: 150,
        }}>
          <div style={{ fontSize: 10, fontWeight: 700, color: T.muted, letterSpacing: 0.8, textTransform: 'uppercase', marginBottom: 8 }}>
            SPC Day {spcDay} Outlook
          </div>
          {Object.entries(window.SPC_COLORS || SPC_COLORS).map(([key, val]) => (
            <div key={key} style={{ display: 'flex', alignItems: 'center', gap: 7, marginBottom: 5 }}>
              <div style={{ width: 12, height: 12, borderRadius: 2, background: val.fill, opacity: 0.8, border: `1px solid ${val.stroke}`, flexShrink: 0 }} />
              <span style={{ fontSize: 11, color: T.mutedStrong }}>{val.label}</span>
            </div>
          ))}
        </div>
      )}
      {/* Rotation-track legend — stacks above the SPC legend when both are on */}
      {rotEnabled && rotOverlay && !(isMobile && panelH > 320) && (
        <div style={{
          position: 'absolute', zIndex: 15,
          ...(isMobile
            ? { left: 16, bottom: panelH + 54 + _fieldOff + ((spcEnabled && spcGeoJson) ? 182 : 0) }
            : tk.sidebar === 'left'
              ? { left: 332, bottom: ((spcEnabled && spcGeoJson) ? 262 : 80) + _fieldOff }
              : tk.sidebar === 'right'
                ? { left: 16, bottom: ((spcEnabled && spcGeoJson) ? 262 : 80) + _fieldOff }
                : { left: 16, bottom: (panelCollapsed ? 78 : 340) + _fieldOff + ((spcEnabled && spcGeoJson) ? 182 : 0) }),
          background: T.chromeBg, backdropFilter: 'blur(10px)',
          border: T.chromeBorder, borderRadius: 10, padding: '10px 14px',
          boxShadow: T.chromeShadow, minWidth: 150,
        }}>
          <div style={{ fontSize: 10, fontWeight: 700, color: T.muted, letterSpacing: 0.8, textTransform: 'uppercase', marginBottom: 6 }}>
            ⟳ Rotation Track · 60 min
          </div>
          <div style={{ height: 8, borderRadius: 4, marginBottom: 4,
                        background: 'linear-gradient(90deg, #0d0887, #7e03a8, #cc4778, #f89441, #f0f921)' }} />
          <div style={{ display: 'flex', justifyContent: 'space-between', fontSize: 9.5, color: T.mutedStrong }}>
            <span>weak</span><span>strong</span>
          </div>
          <div style={{ fontSize: 9, color: T.muted, marginTop: 5 }}>
            MRMS measured low-level rotation
            {rotOverlay.valid_utc ? ` · ${String(rotOverlay.valid_utc).slice(11, 16)}Z` : ''}
          </div>
        </div>
      )}
      {/* Projected-path legend — stacks above the SPC and rotation legends.
          Shown only while a wedge is actually drawn, so it never explains
          something the user can't see. */}
      {wedgeShown && !(isMobile && panelH > 320) && (
        <div style={{
          position: 'absolute', zIndex: 15,
          ...(isMobile
            ? { left: 16,
                bottom: panelH + 54 + _fieldOff + ((spcEnabled && spcGeoJson) ? 182 : 0) + ((rotEnabled && rotOverlay) ? 100 : 0) }
            : tk.sidebar === 'left' || tk.sidebar === 'right'
              ? { left: tk.sidebar === 'left' ? 332 : 16,
                  bottom: 80 + _fieldOff + ((spcEnabled && spcGeoJson) ? 182 : 0) + ((rotEnabled && rotOverlay) ? 100 : 0) }
              : { left: 16,
                  bottom: (panelCollapsed ? 78 : 340) + _fieldOff + ((spcEnabled && spcGeoJson) ? 182 : 0) + ((rotEnabled && rotOverlay) ? 100 : 0) }),
          background: T.chromeBg, backdropFilter: 'blur(10px)',
          border: T.chromeBorder, borderRadius: 10, padding: '10px 14px',
          boxShadow: T.chromeShadow, minWidth: 150, maxWidth: 210,
        }}>
          <div style={{ fontSize: 10, fontWeight: 700, color: T.muted, letterSpacing: 0.8, textTransform: 'uppercase', marginBottom: 7 }}>
            ⤳ Projected Path · 40 min
          </div>
          <div style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
            <svg viewBox="0 0 40 20" width="40" height="20" style={{ flexShrink: 0 }}>
              <polygon points="6,7 6,13 37,17 37,3" fill="#9b7bd8" fillOpacity="0.14"
                       stroke="#9b7bd8" strokeWidth="1.4" strokeDasharray="3.5 2.5" />
              <circle cx="7" cy="10" r="3.4" fill="#C4463B" stroke="#fff" strokeWidth="1.2" />
            </svg>
            <span style={{ fontSize: 10, color: T.mutedStrong, lineHeight: 1.35 }}>
              Where the storm is headed
            </span>
          </div>
          <div style={{ fontSize: 9, color: T.muted, marginTop: 6, lineHeight: 1.45 }}>
            CALM projection — not an NWS warning
          </div>
        </div>
      )}
      <MapControls T={T} tk={tk} alertShown={alertShown} mapApi={mapApi} />
      <StormPanel T={T} tk={tk} setScreen={setScreen} setSelected={setSelected} selected={selected} livePredictions={livePredictions} liveAlerts={liveAlerts} liveDataSource={liveDataSource} scanMeta={scanMeta} onInspect={(lat, lon) => setInspectPoint({ lat, lon })} onCollapse={setPanelCollapsed} onHeightChange={setPanelH} alertFilters={alertFilters} />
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
        <div style={{
          position: 'absolute', left: '50%', transform: 'translateX(-50%)',
          bottom: isMobile ? panelH + 62 : 20, zIndex: 15,
          background: 'rgba(10,14,22,0.92)', backdropFilter: 'blur(12px)',
          border: '1px solid rgba(255,255,255,0.12)', borderRadius: 10,
          padding: '8px 14px', fontSize: 11, color: '#e8eaec',
          fontFamily: tk.typeface, whiteSpace: 'nowrap', transition: 'bottom 0.25s ease',
        }}>
          📡 {localMeta
            ? `${localMeta.site} · ${localProduct} · ${localMeta.age_s != null ? Math.max(1, Math.round(localMeta.age_s / 60)) + ' min old' : 'live'}`
            : 'Loading local radar…'}
          <span style={{ color: '#8b93a3' }}> · latest scan</span>
        </div>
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
          onClose={() => setLayersOpen(false)} />
      )}
      {isMobile && (radarMode === 'national' || localFrames.length > 1) && (
        <div onClick={() => setPlaying(p => !p)} style={{
          position: 'absolute', bottom: panelH + 54, right: 16, zIndex: 16, transition: 'bottom 0.25s ease',
          width: 40, height: 40, borderRadius: 10, cursor: 'pointer',
          background: 'rgba(10,14,22,0.88)', backdropFilter: 'blur(10px)',
          border: '1px solid rgba(255,255,255,0.12)',
          display: 'flex', alignItems: 'center', justifyContent: 'center',
          fontSize: 15, color: '#e8eaec', boxShadow: '0 2px 10px rgba(0,0,0,0.4)',
        }}>
          {playing ? '⏸' : '▶'}
        </div>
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
// ── MobileLayersSheet — map-layer toggles as a labeled bottom sheet ─────────
// Replaces the cryptic SPC/ROT/HD/⚡ chips on mobile: each layer gets a name,
// a one-line explanation, and a real switch (2026-08-15 QOL redesign).
// ── Shared layer-control primitives ─────────────────────────────────────────
// Used by the mobile Layers sheet AND the desktop Layers dropdown card
// (2026-08-25) — one look for the same controls everywhere.
function LayerSwitch({ T, on, onTap, color }) {
  return (
    <div onClick={onTap} style={{
      width: 46, height: 27, borderRadius: 14, flexShrink: 0, cursor: 'pointer',
      background: on ? (color || T.accent || '#3b82f6') : T.dividerSoft,
      border: `1px solid ${on ? 'transparent' : T.divider}`,
      position: 'relative', transition: 'background 0.18s',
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
    <div style={{ padding: '13px 16px', borderBottom: `1px solid ${T.dividerSoft}` }}>
      <div style={{ display: 'flex', alignItems: 'center', gap: 12 }}>
        <div style={{ width: 36, height: 36, borderRadius: 10, background: iconBg, display: 'flex', alignItems: 'center', justifyContent: 'center', fontSize: 16, flexShrink: 0 }}>{icon}</div>
        <div style={{ flex: 1, minWidth: 0 }}>
          <div style={{ fontSize: 14, fontWeight: 600, color: T.fg }}>{title}</div>
          <div style={{ fontSize: 11.5, color: T.muted, marginTop: 2, lineHeight: 1.4 }}>{desc}</div>
        </div>
        {right}
      </div>
      {children}
    </div>
  );
}

function MobileLayersSheet({ T, tk, spcEnabled, setSpcEnabled, spcDay, setSpcDay, spcLoading,
                             rotEnabled, setRotEnabled, mrmsDisabled, effectiveSource, radarSource,
                             setSource, mrmsWarming, lightningOn, setLightningOn,
                             lightningStatus, lightningCount, fieldOn, setFieldOn,
                             radarMode, setRadarMode, localProduct, setLocalProduct, localMeta,
                             localSite, setLocalSite, onClose }) {
  const Switch = (p) => <LayerSwitch T={T} {...p} />;
  const Row = (p) => <LayerRow T={T} {...p} />;
  const seg = (on) => ({
    flex: 1, textAlign: 'center', padding: '10px 0', borderRadius: 9,
    fontSize: 11.5, fontWeight: 700, cursor: 'pointer', letterSpacing: 0.4,
    background: on ? (T.accent || '#3b82f6') : T.soft,
    color: on ? '#fff' : T.muted,
    border: `1px solid ${on ? 'transparent' : T.divider}`,
  });

  return (
    <React.Fragment>
      <div onClick={onClose} style={{ position: 'absolute', inset: 0, zIndex: 40, background: 'rgba(0,0,0,0.5)' }} />
      <div style={{
        position: 'absolute', bottom: 0, left: 0, right: 0, zIndex: 41,
        background: T.panelBg, backdropFilter: 'blur(18px)',
        borderRadius: '20px 20px 0 0', border: T.chromeBorder, boxShadow: T.chromeShadow,
        fontFamily: tk.typeface, paddingBottom: 'env(safe-area-inset-bottom, 8px)',
      }}>
        <div style={{ width: 36, height: 4, background: T.divider, borderRadius: 2, margin: '10px auto 4px' }} />
        <div style={{ display: 'flex', alignItems: 'center', padding: '6px 16px 10px' }}>
          <div style={{ fontSize: 15, fontWeight: 700, color: T.fg }}>Map layers</div>
          <div onClick={onClose} style={{
            marginLeft: 'auto', padding: '8px 16px', borderRadius: 9, cursor: 'pointer',
            background: T.navActiveBg, color: T.navActiveFg, fontSize: 13, fontWeight: 600,
          }}>Done</div>
        </div>

        {/* Radar source — National mosaic vs nearest-site Level III products */}
        <div style={{ padding: '13px 16px', borderBottom: `1px solid ${T.dividerSoft}` }}>
          <div style={{ fontSize: 10, fontWeight: 700, color: T.muted, letterSpacing: 0.8, textTransform: 'uppercase', marginBottom: 10 }}>Radar source</div>
          <div style={{ display: 'flex', gap: 6 }}>
            <div onClick={() => setRadarMode('national')} style={seg(radarMode === 'national')}>NATIONAL</div>
            <div onClick={() => setRadarMode('local')} style={seg(radarMode === 'local')}>LOCAL</div>
          </div>
          {radarMode === 'local' && (
            <React.Fragment>
              <div style={{ display: 'flex', gap: 6, marginTop: 8 }}>
                {['REF', 'VEL', 'CC', 'ZDR'].map(p => (
                  <div key={p} onClick={() => setLocalProduct(p)} style={seg(localProduct === p)}>{p}</div>
                ))}
              </div>
              <div style={{ display: 'flex', gap: 6, marginTop: 8 }}>
                {[null, ...(((localMeta && localMeta.nearby_sites) || []).map(s => s.id))].map(sid => (
                  <div key={sid || 'auto'} onClick={() => setLocalSite(sid)}
                    style={{ ...seg(localSite === sid), fontFamily: '"IBM Plex Mono", monospace', fontSize: 10.5 }}>
                    {sid || 'AUTO'}
                  </div>
                ))}
              </div>
              <div style={{ fontSize: 10.5, color: T.muted, marginTop: 9, lineHeight: 1.5 }}>
                {localMeta
                  ? `${localMeta.site} · ${localMeta.product_used} · ${localMeta.age_s != null ? Math.max(1, Math.round(localMeta.age_s / 60)) + ' min old' : ''} · ${localMeta.value_label}`
                  : 'Loading nearest site…'} — AUTO follows the map; the timeline animates the last ~8 scans.
              </div>
            </React.Fragment>
          )}
        </div>

        <Row icon="🗺️" iconBg="rgba(255,128,0,0.15)" title={`SPC outlooks${spcLoading ? ' · loading…' : ''}`}
          desc="Storm Prediction Center severe-weather risk areas"
          right={<Switch on={spcEnabled} color="#ff8000" onTap={() => setSpcEnabled(e => !e)} />}>
          {spcEnabled && (
            <div style={{ display: 'flex', gap: 6, marginTop: 10, marginLeft: 48 }}>
              {[1, 2, 3].map(d => (
                <div key={d} onClick={() => setSpcDay(d)} style={{
                  padding: '7px 16px', borderRadius: 8, fontSize: 12, fontWeight: 600, cursor: 'pointer',
                  background: spcDay === d ? T.navActiveBg : T.soft,
                  color: spcDay === d ? T.navActiveFg : T.muted,
                  border: `1px solid ${spcDay === d ? 'transparent' : T.divider}`,
                }}>Day {d}</div>
              ))}
            </div>
          )}
        </Row>

        <Row icon="⟳" iconBg="rgba(123,45,139,0.2)" title="Rotation track"
          desc="60-min swath of measured low-level rotation (MRMS)"
          right={<Switch on={rotEnabled} color="#7B2D8B" onTap={() => setRotEnabled(v => !v)} />} />

        {!mrmsDisabled && (
          <Row icon="📡" iconBg="rgba(47,158,110,0.18)" title={`HD radar${mrmsWarming ? ' · warming up…' : ''}`}
            desc="MRMS 1 km imagery — stays sharp when zoomed in"
            right={<Switch on={effectiveSource === 'mrms'} color="#2f9e6e"
              onTap={() => setSource(radarSource === 'mrms' ? 'rainviewer' : 'mrms')} />} />
        )}

        <Row icon="⚡" iconBg="rgba(255,215,0,0.14)"
          title={`Lightning${lightningOn && lightningStatus === 'live' && lightningCount > 0 ? ` · ${lightningCount} strikes` : lightningOn && lightningStatus === 'error' ? ' · feed down' : ''}`}
          desc="GOES satellite total lightning — in-cloud + cloud-to-ground"
          right={<Switch on={lightningOn} color="#b8990c" onTap={() => setLightningOn(v => !v)} />} />

        <Row icon="◌" iconBg="rgba(111,155,211,0.16)" title="CALM monitoring zones"
          desc="Faint shading where CALM's low-level signals cluster — awareness, not predictions"
          right={<Switch on={fieldOn} color="#6f9bd3" onTap={() => setFieldOn(v => !v)} />} />
      </div>
    </React.Fragment>
  );
}

Object.assign(window, { MapScreen, ForecastTracker, MobileLayersSheet });
