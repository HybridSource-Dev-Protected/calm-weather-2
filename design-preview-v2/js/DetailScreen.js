// DetailScreen.js — prediction/alert detail view (Command Center restyle)
//
// Same data, same behaviour as before: prediction → alert → archive fetch
// chain, live HRRR/RAP indices, mini radar loop, Vrot / rotation / SRV-couplet
// banners, MRMS rotation lightbox, "what happens next" timeline, NWS LSR
// spotter reports, FEMA open shelters, flagged-early badge, validation notes.
// Only the look and layout changed — every value below comes from the
// "06 Detail" sheet of the Command Center handoff via the CC tokens.

// ── header strip colour by tier / severity / archived ───────────────────────
function ccDetailStrip(isAlert, sev, expired) {
  if (isAlert) return { bg: CC.nws[ccNws(sev) || 'warning'], fg: '#fff', border: ccAlpha(CC.nws[ccNws(sev) || 'warning'], .45) };
  if (expired) return { bg: '#3a3a40', fg: CC.text3, border: CC.border2 };
  const t = ccTier(sev) || 'moderate';
  if (t === 'extreme') return { bg: 'linear-gradient(90deg,#7f1d1d,#dc2626)', fg: '#fff', border: 'rgba(239,68,68,.45)' };
  const solid = CC.tiers[t];
  return { bg: solid, fg: t === 'low' ? '#111' : '#fff', border: ccAlpha(t === 'high' ? '#ef4444' : solid, .45) };
}

// Overlay shell for every DetailScreen state: blurred dark backdrop over the
// still-mounted previous screen, floating content column, Esc / backdrop
// dismissal. MODULE-LEVEL on purpose: defined inside the component its
// identity changed every render (DetailScreen re-renders on clock ticks and
// radar-frame advances), so React remounted the backdrop each time and the
// scroll position snapped back to the top.
// Desktop: column left/right 120 at 1440 (min(1200px,100%) centred, 24px
// gutters below that), top 96, gap 16. Mobile: full-screen sheet, single
// column, bottom padding clears the fixed 76px tab bar.
// showClose=false when the content provides its own close control (the main
// view puts one inside its coloured header strip).
// Banner and PulseRingDot live at module scope on purpose. Declared inside
// DetailScreen they would get a new function identity on every render, so React
// would see a different component type each time, unmount the old subtree and
// mount a fresh one. That restarts their CSS animations — and with
// animation-fill-mode:both plus a delay, an element holds its `from` state while
// the delay runs. On a screen that re-renders faster than the delay (this one
// ticks with the radar frames) a `rise` banner would sit at opacity 0 and a
// `growX` bar at scaleX(0) indefinitely. Stable identities keep the DOM in place.
function DetailBanner({ color, gradientFrom, gradientTo, border, icon, eyebrow, children, action, delay = 0.1, isMobile = false }) {
  return (
    <div style={{
      display: 'flex', alignItems: 'center', gap: 16, padding: isMobile ? '12px 14px' : '14px 20px', borderRadius: 12,
      background: `linear-gradient(90deg, ${gradientFrom}, ${gradientTo})`, border: `1px solid ${border}`,
      flexWrap: 'wrap', animation: ccRise(0, 0.7).replace('0.00s', `${delay}s`),
    }}>
      {icon}
      <div style={{ flex: 1, minWidth: 220 }}>
        <CCEyebrow size={11} spacing=".12em" color={color}>{eyebrow}</CCEyebrow>
        <div style={{ fontSize: 13, marginTop: 3, lineHeight: 1.5, color: CC.fg }}>{children}</div>
      </div>
      {action}
    </div>
  );
}

// 40px pulsing dot (ring) used by the Vrot banner; recoloured for the others.
function PulseRingDot({ color }) {
  return (
    <div style={{ width: 40, height: 40, borderRadius: '50%', background: ccAlpha(color, .15), display: 'grid', placeItems: 'center', flexShrink: 0 }}>
      <div style={{ position: 'relative', width: 12, height: 12, borderRadius: '50%', background: color, boxShadow: `0 0 14px ${color}` }}>
        <div style={{ position: 'absolute', inset: -2, borderRadius: '50%', border: `2px solid ${color}`, animation: 'ring 1.8s ease-out infinite' }} />
      </div>
    </div>
  );
}

function DetailShell({ T, tk, isMobile, onClose, center, showClose = true, children }) {
  return (
    <div onClick={onClose} style={{
      position: 'absolute', inset: 0, zIndex: 500,
      background: 'rgba(10,14,23,.6)', backdropFilter: 'blur(6px)', WebkitBackdropFilter: 'blur(6px)',
      overflowX: 'hidden', overflowY: 'auto', fontFamily: CC.sans, color: CC.fg,
      display: 'flex', alignItems: center ? 'center' : 'flex-start', justifyContent: 'center',
      padding: isMobile ? '64px 12px 92px' : '96px 24px 56px', boxSizing: 'border-box',
      WebkitOverflowScrolling: 'touch',
    }}>
      <div onClick={e => e.stopPropagation()} style={{
        width: 'min(1200px, 100%)', position: 'relative',
        display: 'flex', flexDirection: 'column', gap: 16, boxSizing: 'border-box',
      }}>
        {showClose && (
          <div onClick={onClose} title="Close (Esc)" style={{
            position: 'absolute', top: -44, right: 0, zIndex: 5, width: 32, height: 32,
            borderRadius: 8, display: 'flex', alignItems: 'center', justifyContent: 'center',
            cursor: 'pointer', background: CC.glassStrong, border: `1px solid ${CC.border2}`,
            color: CC.fg, fontSize: 14, lineHeight: 1,
          }}>✕</div>
        )}
        {children}
      </div>
    </div>
  );
}

// Section eyebrow used by every card on this screen (11px / .1em variant).
function DetailEyebrow({ children, style = {} }) {
  return <CCEyebrow size={11} spacing=".1em" style={style}>{children}</CCEyebrow>;
}

function DetailScreen({ T, tk, setScreen, selectedId, indicesCache = {}, onClose }) {
  const accent = CC.accent;
  // Floating overlay (2026-08-25): detail renders over the previous screen
  // (App keeps it mounted underneath) instead of replacing it — same shell
  // language as LocationInspectModal. onClose restores that screen.
  const close = onClose || (() => setScreen('map'));
  const [detail, setDetail] = React.useState(null);
  const [detailType, setDetailType] = React.useState(null); // 'prediction' | 'alert'
  const [liveIndices, setLiveIndices] = React.useState(null);
  const [fetchDone, setFetchDone] = React.useState(false);
  const [detailGone, setDetailGone] = React.useState(null);
  const isMobile = useIsMobile();

  // Mini-map animation state
  const [rotModalOpen, setRotModalOpen] = React.useState(false);
  React.useEffect(() => {
    if (!rotModalOpen) return;
    const onKey = (e) => { if (e.key === 'Escape') setRotModalOpen(false); };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [rotModalOpen]);
  // Esc dismisses the whole detail overlay (unless the rotation modal is up —
  // its own handler above consumes that press).
  React.useEffect(() => {
    const onKey = (e) => { if (e.key === 'Escape' && !rotModalOpen) close(); };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [rotModalOpen, onClose]);
  const [radarFrames, setRadarFrames] = React.useState([]);
  const [radarFrameIndex, setRadarFrameIndex] = React.useState(-1);
  const [radarFrameTime, setRadarFrameTime] = React.useState(null); // epoch seconds of the frame on screen
  const [radarPlaying, setRadarPlaying] = React.useState(true);
  const radarIntervalRef = React.useRef(null);

  // Spotter reports (NWS LSR)
  const [lsrReports, setLsrReports] = React.useState(null);   // null = loading
  const [lsrError, setLsrError] = React.useState(false);
  // FEMA NSS open shelters (existing /api/preview/data/shelters proxy)
  const [shelters, setShelters] = React.useState(null);       // null = loading
  const [shelterError, setShelterError] = React.useState(false);
  // Share / copy-link feedback
  const [shareState, setShareState] = React.useState(null);   // 'copied' | 'shared' | 'failed'

  // Wall-clock ticker for the "What Happens Next" timeline.
  const [_nowTick, _setNowTick] = React.useState(() => Date.now());
  React.useEffect(() => {
    const id = setInterval(() => _setNowTick(Date.now()), 30_000);
    return () => clearInterval(id);
  }, []);

  React.useEffect(() => {
    if (window.location.protocol === 'file:') return;
    setLsrReports(null); setLsrError(false);
    setShelters(null); setShelterError(false);
    setShareState(null);
  }, [selectedId]);

  React.useEffect(() => {
    if (window.location.protocol === 'file:') return;
    const lat = detail && (detail.lat || detail.centroid_lat);
    const lon = detail && (detail.lon || detail.centroid_lon);
    if (!lat || !lon) return;
    let cancelled = false;
    fetch(`/api/preview/data/lsr?lat=${lat}&lon=${lon}&radius_km=300`)
      .then(r => r.ok ? r.json() : null)
      .then(d => { if (cancelled) return; if (d && !d.error) setLsrReports(d.reports || []); else setLsrError(true); })
      .catch(() => { if (!cancelled) setLsrError(true); });
    fetch(`/api/preview/data/shelters?lat=${lat}&lon=${lon}`)
      .then(r => r.ok ? r.json() : null)
      .then(d => { if (cancelled) return; if (d && !d.error) setShelters(d.shelters || []); else setShelterError(true); })
      .catch(() => { if (!cancelled) setShelterError(true); });
    return () => { cancelled = true; };
  }, [detail && (detail.lat || detail.centroid_lat), detail && (detail.lon || detail.centroid_lon)]);

  // Fetch detail: try prediction first, fall back to alert endpoint
  React.useEffect(() => {
    if (!selectedId || window.location.protocol === 'file:') return;
    setDetail(null); setDetailType(null); setLiveIndices(null); setFetchDone(false); setDetailGone(null);
    const isUrn = String(selectedId).startsWith('urn:');
    const primaryFetch = isUrn
      ? fetch(`/api/preview/data/alert/${encodeURIComponent(selectedId)}`)
          .then(r => r.ok ? r.json().then(d => ({ type: 'alert', data: d })) : null)
      : fetch(`/api/preview/data/prediction/${encodeURIComponent(selectedId)}`)
          .then(r => {
            if (r.ok) return r.json().then(d => ({ type: 'prediction', data: d }));
            if (r.status === 410) return r.json().then(d => ({ type: 'expired', data: d }));
            return fetch(`/api/preview/data/alert/${encodeURIComponent(selectedId)}`)
              .then(r2 => r2.ok ? r2.json().then(d => ({ type: 'alert', data: d })) : null);
          });
    primaryFetch
      .then(result => {
        if (result && result.type === 'expired') {
          setDetailGone(result.data.message || 'This risk estimate expired and has fallen off the live view.');
        } else if (result && !result.data.error) {
          setDetail(result.data); setDetailType(result.type);
        }
        setFetchDone(true);
      })
      .catch(() => { setFetchDone(true); });
  }, [selectedId]);

  // Storm indices: use pre-fetched cache first, fall back to on-demand fetch
  React.useEffect(() => {
    if (!detail || !selectedId || window.location.protocol === 'file:') return;
    if (indicesCache[selectedId]) { setLiveIndices(indicesCache[selectedId]); return; }
    const lat = detailType === 'alert' ? detail.centroid_lat : detail.lat;
    const lon = detailType === 'alert' ? detail.centroid_lon : detail.lon;
    if (!lat || !lon) return;
    fetch(`/api/tornado/indices/json?lat=${lat}&lon=${lon}`)
      .then(r => r.ok ? r.json() : null)
      .then(data => { if (data && !data.error) setLiveIndices(data); })
      .catch(() => {});
  }, [detail, detailType, selectedId, indicesCache]);

  // Fetch radar frames for mini-map
  React.useEffect(() => {
    let cancelled = false;
    const refreshFrames = () => {
      fetchFreshRadarFrames()
        .then(f => {
          if (!cancelled && f.length) {
            setRadarFrames(f);
            setRadarFrameIndex(f.length - 1);
          }
        })
        .catch(() => {});
    };
    refreshFrames();
    const tid = setInterval(refreshFrames, RADAR_FRAME_REFRESH_MS);
    return () => { cancelled = true; clearInterval(tid); };
  }, []);

  // Mini-map animation loop
  React.useEffect(() => {
    if (radarIntervalRef.current) clearInterval(radarIntervalRef.current);
    if (!radarPlaying || radarFrames.length < 2) return;
    radarIntervalRef.current = setInterval(() => {
      setRadarFrameIndex(i => (i + 1) >= radarFrames.length ? 0 : i + 1);
    }, 600);
    return () => clearInterval(radarIntervalRef.current);
  }, [radarPlaying, radarFrames.length]);

  const isAlert = detailType === 'alert';
  const get = (key, fallback) => detail ? (detail[key] ?? fallback) : fallback;

  const isPredExpired = (() => {
    if (isAlert || !detail) return false;
    if (typeof detail.is_expired === 'boolean') return detail.is_expired;
    if (detail.valid_until_utc) {
      const vu = new Date(detail.valid_until_utc).getTime();
      if (!isNaN(vu)) return vu <= Date.now();
    }
    const ts = detail.timestamp ? new Date(detail.timestamp).getTime() : NaN;
    if (isNaN(ts)) return false;
    return (Date.now() - ts) > 60 * 60 * 1000;
  })();

  const strip = ccDetailStrip(isAlert, isAlert ? (detail && detail.sev) : (detail && detail.risk_level), isPredExpired);

  const timelineSteps = React.useMemo(() => {
    if (!detail) return [];
    const now = new Date(_nowTick);
    const fmtTime = d => d instanceof Date
      ? d.toLocaleTimeString('en-US', { hour: 'numeric', minute: '2-digit' }) : (d || '');
    const fmtDelta = ms => {
      if (Math.abs(ms) <= 90000) return 'NOW';
      if (ms < -2 * 3600 * 1000) return 'PAST';
      const sign = ms < 0 ? '−' : '+';
      const m = Math.round(Math.abs(ms) / 60000);
      return m < 60
        ? `${sign}${m}m`
        : `${sign}${Math.floor(m / 60)}h${m % 60 ? ` ${m % 60}m` : ''}`;
    };

    const applyActive = (steps) => {
      const nowMs = now.getTime();
      let activeIdx = 0;
      for (let i = 0; i < steps.length; i++) {
        if (steps[i]._ts != null && steps[i]._ts <= nowMs) activeIdx = i;
        else if (steps[i]._ts != null) break;
      }
      if (steps[activeIdx]) steps[activeIdx].active = true;
      return steps.map(s => { const o = Object.assign({}, s); delete o._ts; return o; });
    };

    if (!isAlert) {
      const pred = new Date(detail.timestamp || now);
      const scan2 = new Date(pred.getTime() + 5 * 60000);
      const expiry = new Date(pred.getTime() + 60 * 60000);
      const validation = new Date(pred.getTime() + 24 * 3600000);
      const expired = isPredExpired || (expiry.getTime() - now.getTime()) < 0;
      const longStale = expired && (now.getTime() - pred.getTime()) > 2 * 3600 * 1000;
      return applyActive([
        { _ts: pred.getTime(),   t: fmtTime(pred),
          l: longStale ? 'SCAN · PAST' : 'SCAN',
          body: `Scan completed — ${detail.location || 'monitored area'}` },
        { _ts: scan2.getTime(),  t: fmtTime(scan2),
          l: longStale ? 'RESCAN · PAST' : fmtDelta(scan2 - now),
          body: scan2 < now ? 'Rescan completed' : 'Next atmospheric rescan scheduled' },
        { _ts: expiry.getTime(), t: fmtTime(expiry), l: expired ? 'EXPIRED' : fmtDelta(expiry - now),
          body: expired
            ? 'Risk window closed — no NWS warning was issued for this scan'
            : 'Risk window expires if no NWS warning issued' },
        { _ts: validation.getTime(),
          t: validation.toLocaleDateString('en-US', { weekday: 'short', month: 'short', day: 'numeric' }),
          l: '+24h', body: 'Auto-validation against SPC storm reports' },
      ]);
    }

    // NWS alert — parse TIME...MOT...LOC from description for real storm track
    const motLoc = parseMotLoc(detail.description);
    const area = (detail.area || '').split(';')[0].trim();

    if (motLoc) {
      const { lat: sLat, lon: sLon, heading, speedKt } = motLoc;
      const speedMph = (speedKt * 1.15078).toFixed(0);
      const dir = headingDir(heading);
      const steps = [0, 15, 30, 45, 60].map(mins => {
        const t = new Date(now.getTime() + mins * 60000);
        const proj = projectPos(sLat, sLon, heading, speedKt, mins);
        const dist = Math.round(Math.sqrt(
          Math.pow((proj.lat - sLat) * 69, 2) +
          Math.pow((proj.lon - sLon) * 69 * Math.cos(sLat * Math.PI / 180), 2)
        ));
        const body = mins === 0
          ? `Storm near ${area || 'warned area'}, moving ${dir} at ${speedMph} mph`
          : (mins === 60 && detail.expires)
            ? `Warning expires ~${detail.expires}`
            : `Storm projected ~${dist} mi ${dir} of current position`;
        return { _ts: t.getTime(), t: fmtTime(t), l: mins === 0 ? 'NOW' : `+${mins}m`, body };
      });
      return applyActive(steps);
    }

    // No motion data — build from issued / expires timestamps
    const steps = [];
    if (detail.issued) steps.push({ _ts: null, t: detail.issued, l: 'ISSUED', body: `${detail.event || 'Warning'} issued for ${area}` });
    steps.push({ _ts: now.getTime(), t: fmtTime(now), l: 'NOW', body: 'Warning in effect — take appropriate action', active: true });
    if (detail.expires) steps.push({ _ts: null, t: detail.expires, l: 'EXPIRES', body: 'Warning expires — monitor for further updates' });
    steps.push({ _ts: null, t: '', l: 'AFTER', body: 'Continue monitoring NWS channels for all-clear' });
    return steps.map(s => { const o = Object.assign({}, s); delete o._ts; return o; });
  }, [detail, isAlert, _nowTick]);

  // Show loading / not-found states (the overlay shell is the module-level
  // DetailShell above — stable identity, so re-renders never remount it)
  if (!selectedId || (fetchDone && !detail)) {
    return (
      <DetailShell T={T} tk={tk} isMobile={isMobile} onClose={close} center>
        <CCGlass strong radius={16} padding="40px 24px" style={{ display: 'flex', flexDirection: 'column', alignItems: 'center', gap: 16, animation: ccRise(0) }}>
          <DetailEyebrow>{detailGone ? 'Archived' : 'Detail'}</DetailEyebrow>
          <div style={{ fontSize: 15, color: CC.text2, textAlign: 'center', lineHeight: 1.55, maxWidth: 480 }}>
            {detailGone || (!selectedId ? 'Select an alert or risk estimate to view details.' : 'Detail not found.')}
          </div>
          <CCButton variant="tinted" onClick={close}>‹ Back to map</CCButton>
        </CCGlass>
      </DetailShell>
    );
  }

  if (!detail) {
    return (
      <DetailShell T={T} tk={tk} isMobile={isMobile} onClose={close} center>
        <CCGlass strong radius={16} padding="48px 24px" style={{ display: 'flex', alignItems: 'center', justifyContent: 'center', animation: 'fade .8s ease-out both' }}>
          <LoadingIndicator
            label={isAlert ? 'Fetching warning details…' : 'Loading risk estimate…'}
            sub={isAlert ? 'Pulling live NWS data and nearest storm environment' : 'Gathering atmospheric indices and radar context'}
            accent={accent}
            muted={CC.muted}
            size={56}
          />
        </CCGlass>
      </DetailShell>
    );
  }

  const headerLabel = isAlert
    ? `${(detail.event || 'NWS Alert').toUpperCase()} · ${(detail.area || '').split(';')[0]}`
    : `${isPredExpired ? 'ARCHIVED · ' : ''}${(detail.risk_level || 'UNKNOWN').toUpperCase()} · ${detail.location || '—'}`;
  const headerTime = isAlert
    ? (detail.issued || '')
    : (() => {
        const raw = detail.timestamp || '';
        if (!raw) return '';
        const d = new Date(raw);
        if (isNaN(d)) return raw.slice(0, 16).replace('T', ' ');
        const date = d.toLocaleDateString('en-US', { year: 'numeric', month: '2-digit', day: '2-digit' });
        const time = d.toLocaleTimeString('en-US', { hour: 'numeric', minute: '2-digit' });
        const tz = (new Intl.DateTimeFormat('en-US', { timeZoneName: 'short' })
                     .formatToParts(d)
                     .find(p => p.type === 'timeZoneName') || {}).value || '';
        return `${date} ${time}${tz ? ' ' + tz : ''}`;
      })();
  const urgencyWord = detail.urgency_label || 'Monitor';
  // Title: alerts show the NWS headline; estimates render the urgency word in
  // danger-fg (#f87171) per the spec.
  const heroTitle = isAlert
    ? (detail.headline || detail.event || 'NWS Alert')
    : (
      <React.Fragment>
        CALM risk estimate for {detail.location} — <span style={{ color: CC.dangerFg }}>{urgencyWord}</span> urgency.
      </React.Fragment>
    );

  const parseIngredientNumber = value => {
    if (value == null || value === '') return null;
    const parsed = parseFloat(value);
    return Number.isFinite(parsed) ? parsed : null;
  };

  const firstIngredientNumber = (source, keys) => {
    if (!source) return null;
    for (const key of keys) {
      const value = parseIngredientNumber(source[key]);
      if (value != null) return value;
    }
    return null;
  };

  const pickIngredientNumber = (liveSource, storedSource, liveKeys, storedKeys, options = {}) => {
    const live = firstIngredientNumber(liveSource, liveKeys);
    const stored = firstIngredientNumber(storedSource, storedKeys);
    if (options.preferStoredWhenLiveZero && live === 0 && stored != null && stored > 0) {
      return stored;
    }
    return live != null ? live : stored;
  };

  // Build a plain-English narrative for ML predictions using narrativeLib.js
  const predNarrative = (() => {
    if (isAlert) return null;
    // narrativeLib.buildNarrative handles all signal extraction and phrase assembly.
    // Pass the live indices separately so the library can apply the same
    // preferStoredWhenLiveZero logic it shares with DetailScreen.
    if (window.narrativeLib && window.narrativeLib.buildNarrative) {
      return window.narrativeLib.buildNarrative(detail, liveIndices);
    }
    // Fallback: should never reach here if narrativeLib.js loaded correctly.
    const basis = detail.basis || 'Environment-only';
    return `CALM is monitoring conditions near ${detail.location || 'your area'} (${basis}). Monitor local NWS alerts for updates.`;
  })();

  const heroRawDescription = isAlert ? (detail.description || detail.headline || '') : '';
  const HERO_SUB_MAX = 240;
  const heroDescTruncated = isAlert && heroRawDescription.length > HERO_SUB_MAX;
  const heroSub = isAlert
    ? (heroDescTruncated
        ? heroRawDescription.slice(0, HERO_SUB_MAX).trimEnd() + '…'
        : heroRawDescription)
    : predNarrative;

  // Share / copy link — native share sheet where available, clipboard otherwise.
  const shareLink = () => {
    const url = `${window.location.origin}${window.location.pathname}#detail`;
    const title = isAlert ? (detail.headline || detail.event || 'NWS Alert') : `CALM risk estimate — ${detail.location || ''}`;
    const done = (s) => { setShareState(s); setTimeout(() => setShareState(null), 2200); };
    if (navigator.share) {
      navigator.share({ title, url }).then(() => done('shared')).catch(() => {});
      return;
    }
    if (navigator.clipboard && navigator.clipboard.writeText) {
      navigator.clipboard.writeText(url).then(() => done('copied')).catch(() => done('failed'));
      return;
    }
    done('failed');
  };

  // Stat tiles (2×2). The live UI is tiers-only (no probability %), so the
  // first tile is "Risk tier" rather than "CALM prob.".
  const tierKey = ccTier(detail.risk_level) || 'moderate';
  const stpValue = (() => {
    const v = pickIngredientNumber(liveIndices, detail, ['significant_tornado', 'stp'], ['significant_tornado', 'stp'], { preferStoredWhenLiveZero: true });
    return v != null ? v.toFixed(2) : '—';
  })();
  const basisText = (() => {
    const b = get('basis', 'Environment-only') || 'Environment-only';
    if (b !== 'Environment-only') return b;
    // The badge means rotation WAS measured — the old "No confirmed
    // rotation" display rename would contradict the narrative beside it.
    return (detail && detail.persistent_rotation)
      ? 'Persistent rotation — environment supportive'
      : 'No confirmed rotation — environment supportive';
  })();
  const statsCards = isAlert ? [
    { k: 'Issued',   v: detail.issued   || '—', kind: 'mono13' },
    { k: 'Expires',  v: detail.expires  || '—', kind: 'mono13' },
    { k: 'Severity', v: detail.severity || '—', kind: 'text22', color: ccTextColor(detail.sev) },
    { k: 'Area',     v: (detail.area || '').split(';')[0] || '—', kind: 'text13' },
  ] : [
    { k: 'Risk tier', v: ccTierLabel(detail.risk_level || 'moderate'), kind: 'mono22', color: isPredExpired ? CC.text3 : CC.tierText[tierKey] },
    { k: 'Urgency',   v: urgencyWord, kind: 'text22' },
    { k: 'Basis',     v: basisText, kind: 'text13' },
    { k: 'STP',       v: stpValue, kind: 'mono28' },
  ];
  const validationOutcome = (get('validation_outcome', 'pending') || 'pending').toLowerCase();
  const validationDate = (() => {
    if (isAlert || !detail.timestamp) return '';
    const d = new Date(new Date(detail.timestamp).getTime() + 24 * 3600000);
    return isNaN(d) ? '' : d.toLocaleDateString('en-US', { weekday: 'short', month: 'short', day: 'numeric' });
  })();

  const np = isAlert ? (detail && detail.nearest_prediction) : detail;
  const mapLat = isAlert
    ? (detail.centroid_lat || (np && np.lat) || null)
    : (detail.lat || null);
  const mapLon = isAlert
    ? (detail.centroid_lon || (np && np.lon) || null)
    : (detail.lon || null);
  const mapMarkers = mapLat ? [{
    id: selectedId,
    sev: isAlert ? (detail.sev === 'warning' ? 'extreme' : 'moderate')
                 : (({extreme:'extreme',high:'high',moderate:'moderate'}[(detail.risk_level||'').toLowerCase()])||'moderate'),
    where: isAlert ? (detail.area || '') : (detail.location || ''),
    label: isAlert ? (detail.event || '') : ((detail.risk_level||'moderate').toUpperCase()),
    conf: isAlert ? 100 : (detail.formation_chance || 0),
    lat: mapLat, lon: mapLon,
    couplet_in_lat:  isAlert ? null : detail.couplet_in_lat,
    couplet_in_lon:  isAlert ? null : detail.couplet_in_lon,
    couplet_out_lat: isAlert ? null : detail.couplet_out_lat,
    couplet_out_lon: isAlert ? null : detail.couplet_out_lon,
    vrot_kt:         isAlert ? null : detail.vrot_kt,
    vrot_site:       isAlert ? null : detail.vrot_site,
  }] : [];

  // Radar-loop readout for the bottom-right map chip (bound to real frames).
  const radarLoopLabel = (() => {
    const fmt = s => new Date(Number(s) * 1000).toLocaleTimeString('en-US', { hour: 'numeric', minute: '2-digit' });
    const t = radarFrameTime != null ? radarFrameTime
      : (radarFrames.length ? radarFrames[Math.max(0, Math.min(radarFrameIndex, radarFrames.length - 1))]?.time : null);
    if (!t) return radarFrames.length ? `${radarFrames.length} frames` : 'Loading radar…';
    const first = Number(radarFrames[0]?.time) || 0, last = Number(radarFrames[radarFrames.length - 1]?.time) || 0;
    const span = first && last && last > first ? Math.round((last - first) / 60) : 0;
    return span ? `${fmt(t)} · loop ${span} min` : fmt(t);
  })();

  // Shared banner shell for the three rotation-evidence variants.
  const src = liveIndices || np;
  const showLiveBadge = !!liveIndices && !isPredExpired;
  const srcLabel = liveIndices
    ? (isPredExpired
        ? 'Storm ingredients · HRRR/RAP snapshot (archived)'
        : 'Storm ingredients · live HRRR/RAP')
    : (isAlert && np ? 'Storm ingredients · nearest CALM risk estimate' : 'Storm ingredients');
  const ingredientRows = src ? (() => {
    const cape  = pickIngredientNumber(liveIndices, np, ['cape_j_kg', 'cape'], ['cape_j_kg', 'cape']);
    const srh01 = pickIngredientNumber(liveIndices, np, ['srh_01_km_m2_s2', 'srh_01km'], ['srh_01_km_m2_s2', 'srh_01km'], { preferStoredWhenLiveZero: true });
    const stp   = pickIngredientNumber(liveIndices, np, ['significant_tornado', 'stp'], ['significant_tornado', 'stp'], { preferStoredWhenLiveZero: true });
    const scp   = pickIngredientNumber(liveIndices, np, ['supercell_composite', 'scp'], ['supercell_composite', 'scp'], { preferStoredWhenLiveZero: true });
    const shear = pickIngredientNumber(liveIndices, np, ['wind_shear_knots', 'wind_shear', 'shear_06_km_knots'], ['wind_shear_knots', 'wind_shear'], {});
    return [
      { k: 'CAPE',       v: String(cape  != null ? Math.round(cape)  : '—'), u: 'J/kg',   pct: Math.min(99, Math.round((cape||0)/40)) },
      { k: '0–1km SRH',  v: String(srh01 != null ? Math.round(srh01) : '—'), u: 'm²/s²', pct: Math.min(99, Math.round((srh01||0)/3)),
        info: srh01 == null ? 'HRRR did not return a 0–1 km wind profile for this point. Try clicking the exact storm location.' : null },
      { k: 'Wind shear', v: String(shear != null ? Math.round(shear) : '—'), u: 'kt',    pct: Math.min(99, Math.round((shear||0)*1.25)) },
      { k: 'STP',        v: String(typeof stp === 'number' ? stp.toFixed(1) : (stp||'—')), u: '', pct: Math.min(99, Math.round((stp||0)*10)) },
      { k: 'SCP',        v: String(typeof scp === 'number' ? scp.toFixed(1) : (scp||'—')), u: '', pct: Math.min(99, Math.round((scp||0)*10)) },
    ];
  })() : null;
  const ingredientFoot = (() => {
    const lat = Number(mapLat), lon = Number(mapLon);
    const point = Number.isFinite(lat) && Number.isFinite(lon)
      ? `point ${Math.abs(lat).toFixed(2)}°${lat >= 0 ? 'N' : 'S'} ${Math.abs(lon).toFixed(2)}°${lon >= 0 ? 'E' : 'W'}` : '';
    const source = liveIndices ? (isPredExpired ? 'HRRR/RAP archived snapshot' : 'HRRR/RAP live point sounding')
      : (isAlert && np ? 'nearest CALM risk estimate' : 'stored at scan time');
    return `Bar > 85% of scale renders accent blue; otherwise orange. Source: ${source}${point ? ` · ${point}` : ''}.`;
  })();

  // Called as IngredientsList(), not rendered as <IngredientsList />: see the
  // note on Banner below — a fresh component identity each render remounts the
  // subtree and restarts the delayed growX on every bar.
  const IngredientsList = () => ingredientRows ? (
    <div style={{ display: 'flex', flexDirection: 'column', gap: 14 }}>
      {ingredientRows.map((item, i) => {
        const hot = item.pct > 85;
        return (
          <div key={item.k}>
            <div style={{ display: 'flex', justifyContent: 'space-between', fontSize: 12, marginBottom: 6 }}>
              <span style={{ fontWeight: 500, color: CC.fg, display: 'flex', alignItems: 'center', gap: 5 }}>
                {item.k}
                {item.info && (
                  <span title={item.info} style={{
                    display: 'inline-flex', alignItems: 'center', justifyContent: 'center',
                    width: 13, height: 13, borderRadius: '50%',
                    border: `1px solid ${CC.muted}`, color: CC.muted,
                    fontSize: 9, fontWeight: 700, cursor: 'help', fontFamily: 'system-ui, sans-serif', lineHeight: 1,
                  }}>ⓘ</span>
                )}
              </span>
              <CCMono weight={600} style={{ fontSize: 12 }}>{item.v}{item.u ? <span style={{ color: CC.muted, fontWeight: 400 }}> {item.u}</span> : null}</CCMono>
            </div>
            <CCBar pct={item.pct} height={4} color={hot ? CC.accent : CC.warn2} glow={hot} delay={0.3 + i * 0.1} />
          </div>
        );
      })}
    </div>
  ) : (
    <div style={{ padding: '8px 0' }}>
      <LoadingIndicator variant="dots" accent={accent} muted={CC.muted} label={isAlert ? 'Fetching live storm data…' : 'Loading storm data…'} />
    </div>
  );

  const activeStepIdx = Math.max(0, timelineSteps.findIndex(s => s.active));
  const stepCount = timelineSteps.length;

  const fmtLsrTime = (t) => {
    if (!t) return '';
    const d = new Date(t);
    return isNaN(d) ? t.slice(11, 16) : d.toLocaleTimeString('en-US', { hour: 'numeric', minute: '2-digit' });
  };

  return (
    <DetailShell T={T} tk={tk} isMobile={isMobile} onClose={close} showClose={false}>
      {/* ‹ Back to map */}
      <div onClick={close} style={{ fontSize: 12, color: CC.muted, display: 'inline-flex', alignItems: 'center', gap: 6, cursor: 'pointer', alignSelf: 'flex-start', animation: 'fade .8s ease-out both' }}>‹ Back to map</div>

      {/* ── Hero card ─────────────────────────────────────────────────── */}
      <CCGlass strong radius={16} style={{ overflow: 'hidden', border: `1px solid ${strip.border}`, animation: ccRise(0) }}>
        <div style={{ height: 44, background: strip.bg, color: strip.fg, display: 'flex', alignItems: 'center', padding: isMobile ? '0 14px' : '0 24px', gap: 10 }}>
          <CCBlinkDot color={strip.fg} size={7} speed={1.2} />
          <span style={{ fontSize: 11, fontWeight: 700, letterSpacing: '.14em', textTransform: 'uppercase', overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap', flex: 1, minWidth: 0 }}>{headerLabel}</span>
          {!isMobile && <CCMono size={11} style={{ marginLeft: 'auto', color: strip.fg === '#111' ? 'rgba(17,17,17,.75)' : 'rgba(255,255,255,.85)', flexShrink: 0 }}>{headerTime}</CCMono>}
          <div onClick={close} title="Close (Esc)" style={{
            marginLeft: isMobile ? 'auto' : 12, width: 26, height: 26, borderRadius: 7,
            display: 'flex', alignItems: 'center', justifyContent: 'center', cursor: 'pointer',
            background: strip.fg === '#111' ? 'rgba(0,0,0,.12)' : 'rgba(255,255,255,.18)', color: strip.fg, fontSize: 12.5,
            lineHeight: 1, flexShrink: 0,
          }}>✕</div>
        </div>
        <div style={{ padding: isMobile ? '18px 16px 18px' : '28px 32px 24px', display: 'grid', gridTemplateColumns: isMobile ? '1fr' : '1.6fr 1fr', gap: isMobile ? 18 : 32 }}>
          <div>
            <div style={{ fontSize: isMobile ? 24 : 32, fontWeight: 600, letterSpacing: '-.02em', lineHeight: 1.15 }}>{heroTitle}</div>
            {isAlert && detail.calm_flagged && (
              <div style={{
                display: 'flex', alignItems: 'flex-start', gap: 10, marginTop: 14,
                padding: '11px 14px', borderRadius: 10,
                background: ccAlpha(CC.accent, .10), border: `1px solid ${ccAlpha(CC.accent, .30)}`,
              }}>
                <span style={{ flexShrink: 0, marginTop: 1 }}>⚡</span>
                <div style={{ fontSize: isMobile ? 12.5 : 13.5, color: CC.fg, lineHeight: 1.55 }}>
                  <b style={{ color: CC.accentFg }}>CALM flagged this area <CCMono weight={700}>{detail.calm_flagged.minutes}</CCMono> minutes before this warning</b>
                  {' — '}a {detail.calm_flagged.tier} risk estimate <CCMono>{detail.calm_flagged.dist_mi}</CCMono> mi from here preceded the official alert.
                </div>
              </div>
            )}
            <p style={{ margin: '12px 0 0', fontSize: isMobile ? 14 : 15, lineHeight: 1.55, color: CC.text2, maxWidth: 640, textWrap: 'pretty' }}>{heroSub}</p>
            <div style={{ display: 'flex', gap: 10, marginTop: 20, flexWrap: 'wrap', alignItems: 'center' }}>
              <CCButton variant="tinted" onClick={close}>‹ Back to map</CCButton>
              <CCButton variant="secondary" onClick={shareLink} title="Copy a link to this detail" style={{ fontSize: 13, fontWeight: 600, padding: '10px 18px' }}>
                {shareState === 'copied' ? 'Link copied ✓' : shareState === 'shared' ? 'Shared ✓' : shareState === 'failed' ? 'Copy failed' : 'Share'}
              </CCButton>
              {heroDescTruncated && (
                <CCButton variant="secondary" style={{ fontSize: 13, fontWeight: 600, padding: '10px 18px', color: CC.accentFg }}
                  onClick={() => {
                    const el = document.getElementById('full-nws-statement');
                    if (el) el.scrollIntoView({ behavior: 'smooth', block: 'start' });
                  }}>
                  Read full statement ↓
                </CCButton>
              )}
            </div>
          </div>
          <div style={{ display: 'grid', gridTemplateColumns: '1fr 1fr', gap: 10, alignContent: 'start' }}>
            {statsCards.map((s, i) => (
              <CCTile key={i} radius={12} padding={16}>
                <CCEyebrow size={10} spacing=".1em" style={{ fontWeight: 600 }}>{s.k}</CCEyebrow>
                {s.kind === 'mono28' && <CCMono size={28} weight={600} color={s.color || CC.fg} style={{ display: 'block', marginTop: 8, letterSpacing: '-.03em', lineHeight: 1.1 }}>{s.v}</CCMono>}
                {s.kind === 'mono22' && <CCMono size={22} weight={700} color={s.color || CC.fg} style={{ display: 'block', marginTop: 8, letterSpacing: '.02em', lineHeight: 1.1 }}>{s.v}</CCMono>}
                {s.kind === 'mono13' && <CCMono size={13} weight={500} color={s.color || CC.fg} style={{ display: 'block', marginTop: 8, lineHeight: 1.35 }}>{s.v}</CCMono>}
                {s.kind === 'text22' && <div style={{ fontSize: 22, fontWeight: 600, marginTop: 8, lineHeight: 1.1, color: s.color || CC.fg }}>{s.v}</div>}
                {s.kind === 'text13' && <div style={{ fontSize: 13, fontWeight: 500, marginTop: 8, lineHeight: 1.35, color: s.color || CC.fg }}>{s.v}</div>}
              </CCTile>
            ))}
            {!isAlert && (
              <div style={{ gridColumn: '1 / -1', padding: '10px 14px', borderRadius: 10, background: 'rgba(74,222,128,.08)', border: '1px solid rgba(74,222,128,.25)', fontSize: 12, color: CC.text3, lineHeight: 1.5 }}>
                Validation <b style={{ color: CC.good }}>{validationOutcome === 'hit' ? 'hit' : 'pending'}</b>
                {validationOutcome === 'hit'
                  ? ' · confirmed against SPC storm reports'
                  : ` · auto-checked against SPC reports${validationDate ? ` ${validationDate}` : ''}`}
                {detail.frequency_frame && <div style={{ marginTop: 6 }}><span style={{ marginRight: 6 }}>📊</span>{detail.frequency_frame}</div>}
              </div>
            )}
          </div>
        </div>
      </CCGlass>

      {/* ── Radar-evidence banners ────────────────────────────────────── */}
      {!isAlert && detail.vrot_override && (
        <DetailBanner isMobile={isMobile} color={CC.dangerFg} gradientFrom="rgba(220,38,38,.18)" gradientTo="rgba(220,38,38,.04)" border="rgba(239,68,68,.5)"
          icon={<PulseRingDot color={CC.danger} />}
          eyebrow="Radar-velocity override · gate-to-gate couplet"
          action={detail.has_radar_snapshot && (
            <a href={`/api/preview/radar-snapshot/${detail.id}/srv`} target="_blank" rel="noopener" style={{ textDecoration: 'none' }}>
              <CCButton variant="danger">View SRV scan →</CCButton>
            </a>
          )}>
          Vrot <CCMono weight={700}>{Math.round(detail.vrot_kt || 0)} kt</CCMono>
          {detail.vrot_site ? <span style={{ color: CC.muted }}> · {detail.vrot_site}</span> : null}
          {detail.vrot_range_km ? <span style={{ color: CC.muted }}> · {Math.round(detail.vrot_range_km)} km from radar</span> : null}
          {detail.vrot_quality ? <span style={{ color: CC.muted }}> · {detail.vrot_quality} quality</span> : null}
          <span style={{ color: CC.text3 }}> — direct radar evidence of rotation.</span>
        </DetailBanner>
      )}
      {!isAlert && !detail.vrot_override && (detail.vrot_kt || 0) >= 25 && (
        <DetailBanner isMobile={isMobile} color="#d97a3a" gradientFrom="rgba(217,122,58,.12)" gradientTo="rgba(217,122,58,.03)" border="rgba(217,122,58,.45)"
          icon={<PulseRingDot color="#d97a3a" />}
          eyebrow={`Rotation · ${(detail.vrot_kt || 0) >= 40 ? 'developing mesocyclone' : 'weak rotation detected'}`}
          action={detail.has_radar_snapshot && (
            <a href={`/api/preview/radar-snapshot/${detail.id}/srv`} target="_blank" rel="noopener" style={{ textDecoration: 'none' }}>
              <CCButton variant="danger" style={{ background: '#d97a3a' }}>View SRV scan →</CCButton>
            </a>
          )}>
          Rotation: <CCMono weight={700}>{Math.round(detail.vrot_kt)} kt</CCMono> Vrot
          {detail.vrot_site ? <span style={{ color: CC.muted }}> · {detail.vrot_site}</span> : null}
          <span style={{ color: CC.text3 }}> (pre-mesocyclone — monitoring)</span>
        </DetailBanner>
      )}
      {/* Persistent rotation (MRMS multi-radar) — the display-only badge:
          sustained low-level rotation across >=3 consecutive scans. */}
      {!isAlert && detail.persistent_rotation && (
        <DetailBanner isMobile={isMobile} color="#c084fc" gradientFrom="rgba(123,45,139,.16)" gradientTo="rgba(123,45,139,.04)" border="rgba(123,45,139,.55)"
          icon={<PulseRingDot color="#9B59B6" />}
          eyebrow="Persistent rotation · MRMS multi-radar"
          delay={0.15}
          action={detail.has_rotation_snapshot && (
            <CCButton variant="danger" style={{ background: '#7B2D8B' }} onClick={() => setRotModalOpen(true)}>View rotation track →</CCButton>
          )}>
          Rotation measured across <CCMono weight={700}>{detail.persistent_rotation_run || 3} consecutive scans</CCMono>
          <span style={{ color: CC.muted }}> (~30+ min)</span>
          <span style={{ color: CC.text3 }}> — sustained low-level rotation, not a single-scan blip.</span>
        </DetailBanner>
      )}
      {/* Rotation-track image exists but persistence not (yet) met — quiet link */}
      {!isAlert && !detail.persistent_rotation && detail.has_rotation_snapshot && (
        <div onClick={() => setRotModalOpen(true)} style={{ cursor: 'pointer', alignSelf: 'flex-start' }}>
          <CCMono size={12} weight={600} color={CC.muted}>⟳ View MRMS rotation track (60 min) →</CCMono>
        </div>
      )}
      {/* SRV couplet from TorNet radar branch — show when no direct Vrot reading */}
      {!isAlert && !detail.vrot_override && !(detail.vrot_kt >= 25) && (detail.srv_couplet_kt || 0) >= 30 && (
        <DetailBanner isMobile={isMobile} color="#6382b4" gradientFrom="rgba(99,130,180,.10)" gradientTo="rgba(99,130,180,.03)" border="rgba(99,130,180,.35)"
          icon={<PulseRingDot color="#6382b4" />}
          eyebrow="SRV couplet · model-derived rotation signal"
          action={detail.has_radar_snapshot && (
            <a href={`/api/preview/radar-snapshot/${detail.id}/srv`} target="_blank" rel="noopener" style={{ textDecoration: 'none' }}>
              <CCButton variant="danger" style={{ background: '#6382b4' }}>View SRV scan →</CCButton>
            </a>
          )}>
          <CCMono weight={700}>{Math.round(detail.srv_couplet_kt)} kt</CCMono>
          <span style={{ color: CC.text3 }}> · estimated from NEXRAD radial velocity — not direct gate-to-gate measurement</span>
        </DetailBanner>
      )}

      {/* Rotation-track lightbox — the PNG has dark text on transparency,
          so it sits on a light card inside the dark overlay. */}
      {rotModalOpen && (
        <div onClick={() => setRotModalOpen(false)}
             style={{
               position: 'fixed', inset: 0, zIndex: 1000,
               background: 'rgba(0,0,0,0.78)', backdropFilter: 'blur(3px)',
               display: 'flex', alignItems: 'center', justifyContent: 'center',
               padding: 24,
             }}>
          <div onClick={(e) => e.stopPropagation()}
               style={{
                 background: '#f7f7f7', borderRadius: 14,
                 padding: '14px 14px 10px',
                 maxWidth: 'min(92vw, 760px)', maxHeight: '90vh',
                 overflow: 'auto', position: 'relative',
                 boxShadow: '0 12px 48px rgba(0,0,0,0.5)',
               }}>
            <button onClick={() => setRotModalOpen(false)} aria-label="Close"
                    style={{
                      position: 'absolute', top: 8, right: 10,
                      border: 'none', background: 'transparent',
                      fontSize: 22, cursor: 'pointer', color: '#444', lineHeight: 1,
                    }}>×</button>
            <img src={`/api/preview/radar-snapshot/${detail.id}/rot`}
                 alt="MRMS rotation track (60 min)"
                 style={{ display: 'block', width: '100%', height: 'auto', borderRadius: 8 }} />
            <div style={{ fontSize: 11, color: '#666', padding: '8px 4px 2px', fontFamily: CC.mono }}>
              MRMS merged multi-radar · 60-min rotation track · experimental measurement — not a tornado confirmation
            </div>
          </div>
        </div>
      )}

      {/* Measured storm structure — MRMS multi-radar facts (display-only) */}
      {!isAlert && detail.measured_structure && (() => {
        const ms = detail.measured_structure;
        const rotTag = v => v == null ? null : v >= 0.010 ? 'strong' : v >= 0.006 ? 'moderate' : 'weak';
        const items = [
          ms.azshear_02km != null && {
            k: 'Low-level rotation', v: `${ms.azshear_02km.toFixed(3)} s⁻¹`,
            tag: rotTag(ms.azshear_02km),
          },
          ms.azshear_36km != null && {
            k: 'Mid-level rotation', v: `${ms.azshear_36km.toFixed(3)} s⁻¹`,
            tag: rotTag(ms.azshear_36km),
          },
          ms.mesh_mm != null && ms.mesh_mm > 0 && {
            k: 'Est. max hail', v: `${(ms.mesh_mm / 25.4).toFixed(1)}″ (${Math.round(ms.mesh_mm)} mm)`,
            tag: ms.mesh_mm >= 25 ? 'severe' : null,
          },
          ms.echotop50_km != null && ms.echotop50_km > 0 && {
            k: 'Storm depth (50 dBZ top)', v: `${ms.echotop50_km.toFixed(1)} km`,
            tag: ms.echotop50_km >= 9 ? 'deep' : null,
          },
        ].filter(Boolean);
        if (!items.length) return null;
        return (
          <CCGlass radius={16} padding={isMobile ? '16px 16px' : '18px 24px'} style={{ animation: ccRise(2) }}>
            <DetailEyebrow>Measured storm structure · MRMS multi-radar</DetailEyebrow>
            <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fit, minmax(150px, 1fr))', gap: 12, marginTop: 12 }}>
              {items.map(it => (
                <CCTile key={it.k} radius={10} padding="10px 12px">
                  <div style={{ fontSize: 11, color: CC.muted, marginBottom: 4 }}>{it.k}</div>
                  <CCMono size={14} weight={600} color={CC.fg}>
                    {it.v}
                    {it.tag && (
                      <CCTintChip size={9.5} color={['strong', 'severe', 'deep'].includes(it.tag) ? CC.dangerFg : '#fb923c'}
                        style={{ marginLeft: 7, padding: '2px 6px', letterSpacing: '.05em', textTransform: 'uppercase', fontFamily: CC.sans }}>{it.tag}</CCTintChip>
                    )}
                  </CCMono>
                </CCTile>
              ))}
            </div>
            <div style={{ fontSize: 10, color: CC.muted, marginTop: 10 }}>
              Peak values measured within 40 km of this storm over the last 75 minutes — measurements, not predictions.
            </div>
          </CCGlass>
        );
      })()}

      {/* ── Map + ingredients ─────────────────────────────────────────── */}
      <div style={{ display: 'grid', gridTemplateColumns: isMobile ? '1fr' : '1.4fr 1fr', gap: 16, animation: ccRise(2) }}>
        {/* Plain frame (no backdrop-filter): a filtered ancestor broke repaints
            of the animated basemap tiles inside. */}
        <div style={{ position: 'relative', height: isMobile ? 260 : 400, borderRadius: 16, overflow: 'hidden', border: `1px solid ${CC.divider}`, background: CC.map }}>
          <LiveRadarMap T={T} tk={tk} zoom={9} mini={true}
            centerLat={mapLat || 36.5} centerLon={mapLon || -97.5}
            livePredictions={mapMarkers}
            frames={radarFrames} playing={radarPlaying}
            onFrameChange={(idx, time) => { if (time) setRadarFrameTime(time); }}
          />
          <div style={{ position: 'absolute', left: 12, top: 12, zIndex: 500 }}>
            <CCMonoChip style={{ color: CC.fg, borderRadius: 6, padding: '6px 12px' }}>NEXRAD · Reflectivity · 0.5°</CCMonoChip>
          </div>
          <div onClick={() => setRadarPlaying(p => !p)} style={{ position: 'absolute', left: 12, bottom: 12, zIndex: 500, cursor: 'pointer' }}>
            <CCMonoChip style={{ color: CC.fg, borderRadius: 6, padding: '5px 10px', fontFamily: CC.sans }}>{radarPlaying ? '⏸ Pause' : '▶ Play'}</CCMonoChip>
          </div>
          <div style={{ position: 'absolute', right: 12, bottom: 12, zIndex: 500 }}>
            <CCMonoChip style={{ borderRadius: 6, padding: '5px 10px' }}>{radarLoopLabel}</CCMonoChip>
          </div>
          {!isAlert && detail.has_radar_snapshot && (
            <div style={{ position: 'absolute', right: 12, top: 12, zIndex: 500, display: 'flex', gap: 6 }}>
              <a href={`/api/preview/radar-snapshot/${detail.id}/ref`} target="_blank" rel="noopener" title="Saved reflectivity snapshot" style={{ textDecoration: 'none' }}>
                <CCMonoChip style={{ borderRadius: 6, padding: '5px 10px', color: CC.accentFg, cursor: 'pointer' }}>REF ↗</CCMonoChip>
              </a>
              <a href={`/api/preview/radar-snapshot/${detail.id}/srv`} target="_blank" rel="noopener" title="Saved storm-relative velocity snapshot" style={{ textDecoration: 'none' }}>
                <CCMonoChip style={{ borderRadius: 6, padding: '5px 10px', color: CC.accentFg, cursor: 'pointer' }}>SRV ↗</CCMonoChip>
              </a>
            </div>
          )}
        </div>
        <CCGlass radius={16} padding={isMobile ? '18px 16px' : '22px 24px'} style={{ display: 'flex', flexDirection: 'column', minWidth: 0 }}>
          <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'baseline', gap: 10 }}>
            <DetailEyebrow>{srcLabel}</DetailEyebrow>
            {showLiveBadge && <span style={{ fontSize: 10, color: CC.accent, fontWeight: 700, whiteSpace: 'nowrap' }}>● LIVE</span>}
          </div>
          <div style={{ marginTop: 18, flex: 1 }}>
            {IngredientsList()}
          </div>
          <div style={{ marginTop: 18, paddingTop: 14, borderTop: `1px solid ${CC.divider}`, fontSize: 11, color: CC.muted, lineHeight: 1.5, fontFamily: CC.mono }}>
            {ingredientFoot}
          </div>
        </CCGlass>
      </div>

      {/* ── What happens next ─────────────────────────────────────────── */}
      {stepCount > 0 && (
        <CCGlass radius={16} padding={isMobile ? '18px 16px' : '22px 24px'} style={{ animation: ccRise(3) }}>
          <DetailEyebrow>What happens next</DetailEyebrow>
          <div style={{ position: 'relative', display: 'grid', gridTemplateColumns: isMobile ? '1fr' : `repeat(${stepCount}, 1fr)`, gap: 16, marginTop: 20 }}>
            {!isMobile && (
              <div style={{ position: 'absolute', left: 30, right: 30, top: 7, height: 2, background: CC.divider }}>
                <div style={{ width: `${stepCount > 1 ? (activeStepIdx / (stepCount - 1)) * 100 : 0}%`, height: '100%', background: CC.accent, transformOrigin: 'left', animation: 'growX 1.2s .5s ease-out both', boxShadow: `0 0 8px ${CC.accent}` }} />
              </div>
            )}
            {timelineSteps.map((s, i) => {
              const reached = i <= activeStepIdx;
              return (
                <div key={i} style={{ position: 'relative', display: isMobile ? 'grid' : 'block', gridTemplateColumns: isMobile ? '14px 1fr' : undefined, columnGap: 12 }}>
                  <div style={{ width: 14, height: 14, borderRadius: '50%', boxSizing: 'border-box', position: 'relative', zIndex: 2,
                    background: reached ? CC.accent : CC.disc, border: `2px solid ${reached ? CC.accent : CC.border2}`,
                    boxShadow: reached ? `0 0 12px ${CC.accent}` : 'none', marginTop: isMobile ? 2 : 0 }} />
                  <div>
                    <CCMono size={10} weight={600} color={reached ? CC.accentFg : CC.muted} style={{ display: 'block', marginTop: isMobile ? 0 : 12 }}>{s.l}{s.active ? ' · ACTIVE' : ''}</CCMono>
                    <div style={{ fontSize: 14, fontWeight: s.active ? 600 : 500, marginTop: 2, color: CC.fg }}>{s.t}</div>
                    <div style={{ fontSize: 12, color: CC.text2, marginTop: 4, lineHeight: 1.45 }}>{s.body}</div>
                  </div>
                </div>
              );
            })}
          </div>
        </CCGlass>
      )}

      {/* ── Full NWS statement (alerts) ───────────────────────────────── */}
      {isAlert && detail.description && (
        <CCGlass id="full-nws-statement" radius={16} padding={isMobile ? '18px 16px' : '22px 24px'} style={{ scrollMarginTop: isMobile ? 80 : 100, animation: ccRise(4) }}>
          <DetailEyebrow style={{ marginBottom: 16 }}>Full NWS statement</DetailEyebrow>
          <div style={{ fontSize: 12, color: CC.text3, lineHeight: 1.75, whiteSpace: 'pre-wrap', fontFamily: CC.mono, overflowX: 'auto' }}>{detail.description}</div>
        </CCGlass>
      )}

      {/* ── Spotter reports + shelters ────────────────────────────────── */}
      <div style={{ display: 'grid', gridTemplateColumns: isMobile ? '1fr' : '1fr 1fr', gap: 16, animation: ccRise(4) }}>
        <CCGlass radius={16} padding={isMobile ? '18px 16px' : '22px 24px'} style={{ minHeight: 140 }}>
          <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'baseline', gap: 10 }}>
            <DetailEyebrow>Recent spotter reports</DetailEyebrow>
            <CCMono size={10} color={CC.muted} style={{ whiteSpace: 'nowrap' }}>NWS LSR · last 6 h</CCMono>
          </div>
          {lsrReports === null && !lsrError && (
            <div style={{ paddingTop: 16, display: 'flex', justifyContent: 'center' }}>
              <LoadingIndicator variant="dots" accent={accent} muted={CC.muted} label="Fetching spotter reports…" />
            </div>
          )}
          {lsrError && (
            <div style={{ fontSize: 12, color: CC.muted, textAlign: 'center', paddingTop: 24 }}>Unable to reach IEM LSR feed.</div>
          )}
          {lsrReports !== null && lsrReports.length === 0 && (
            <div style={{ fontSize: 12, color: CC.muted, textAlign: 'center', paddingTop: 24 }}>No tornado / funnel reports in the last 6 hours.</div>
          )}
          {(lsrReports || []).map((r, i) => (
            <div key={i} style={{ padding: '14px 0 14px', borderBottom: i < lsrReports.length - 1 ? `1px solid ${CC.divider}` : 'none' }}>
              <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'baseline', gap: 10 }}>
                <b style={{ fontSize: 13, color: CC.fg }}>{r.type}</b>
                <CCMono size={10} color={CC.muted}>{fmtLsrTime(r.time)}</CCMono>
              </div>
              <div style={{ fontSize: 12, color: CC.text2, marginTop: 3 }}>
                {r.city}{r.city && r.county ? ', ' : ''}{r.county} {r.state}
                {r.mag ? <CCMono size={11} style={{ marginLeft: 8 }}>{r.mag}</CCMono> : null}
              </div>
              {r.remark && <div style={{ fontSize: 11, color: CC.muted, fontStyle: 'italic', marginTop: 3, lineHeight: 1.5 }}>{r.remark}</div>}
              <div style={{ fontSize: 10, color: CC.muted, marginTop: 3 }}>Source: {r.source}</div>
            </div>
          ))}
        </CCGlass>

        <CCGlass radius={16} padding={isMobile ? '18px 16px' : '22px 24px'} style={{ minHeight: 140 }}>
          <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'baseline', gap: 10 }}>
            <DetailEyebrow>Nearest open shelters</DetailEyebrow>
            <CCMono size={10} color={CC.muted} style={{ whiteSpace: 'nowrap' }}>FEMA NSS</CCMono>
          </div>
          {shelters === null && !shelterError && (
            <div style={{ paddingTop: 16, display: 'flex', justifyContent: 'center' }}>
              <LoadingIndicator variant="dots" accent={accent} muted={CC.muted} label="Fetching open shelters…" />
            </div>
          )}
          {shelterError && (
            <div style={{ fontSize: 12, color: CC.muted, textAlign: 'center', paddingTop: 24 }}>Unable to reach the FEMA shelter feed.</div>
          )}
          {shelters !== null && shelters.length === 0 && (
            <div style={{ fontSize: 12, color: CC.muted, textAlign: 'center', paddingTop: 24 }}>No open FEMA shelters reported nearby.</div>
          )}
          {(shelters || []).slice(0, 5).map((s, i, arr) => {
            const mi = s.dist_km != null ? Math.round(Number(s.dist_km) * 0.621371) : null;
            const open = String(s.status || 'Open').toLowerCase().startsWith('open');
            return (
              <div key={i} style={{ padding: '14px 0 14px', borderBottom: i < arr.length - 1 ? `1px solid ${CC.divider}` : 'none' }}>
                <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'baseline', gap: 10 }}>
                  <b style={{ fontSize: 13, color: CC.fg }}>{s.name || 'Shelter'}</b>
                  {mi != null && <CCMono size={11} color={CC.accentFg} style={{ whiteSpace: 'nowrap' }}>{mi} mi</CCMono>}
                </div>
                <div style={{ fontSize: 12, color: CC.text2, marginTop: 3 }}>
                  {[s.address, s.city, s.state].filter(Boolean).join(', ')}
                </div>
                <div style={{ display: 'flex', gap: 10, marginTop: 5, fontSize: 11, color: CC.muted, fontFamily: CC.mono, flexWrap: 'wrap' }}>
                  <span style={{ color: open ? CC.good : CC.warn, fontWeight: 600 }}>{s.status || 'Open'}</span>
                  {s.capacity != null && <span>cap {s.capacity}</span>}
                  {s.occupancy != null && <span>occ {s.occupancy}</span>}
                  {s.type && <span>· {s.type}</span>}
                </div>
              </div>
            );
          })}
        </CCGlass>
      </div>
    </DetailShell>
  );
}
Object.assign(window, { DetailScreen, DetailShell, DetailEyebrow, DetailBanner, PulseRingDot });
