// DetailScreen.js — prediction/alert detail view

// Overlay shell for every DetailScreen state: dimmed blurred backdrop over
// the still-mounted previous screen, floating chrome card, ✕ / backdrop /
// Esc dismissal. MODULE-LEVEL on purpose: defined inside the component its
// identity changed every render (DetailScreen re-renders on clock ticks and
// radar-frame advances), so React remounted the backdrop each time and the
// scroll position snapped back to the top.
// showClose=false when the content provides its own close control (the main
// detail view puts one inside its coloured header bar, so the floating ✕ —
// 32px tall in an 18px padding gutter — doesn't spill onto the header).
function DetailShell({ T, tk, isMobile, onClose, center, showClose = true, children }) {
  return (
    <div onClick={onClose} style={{
      position: 'absolute', inset: 0, zIndex: 500,
      background: 'rgba(8,10,14,0.62)', backdropFilter: 'blur(7px)',
      overflowX: 'hidden', overflowY: 'auto', fontFamily: tk.typeface, color: T.fg,
      display: 'flex', alignItems: center ? 'center' : 'flex-start', justifyContent: 'center',
      padding: isMobile ? '74px 8px 28px' : '96px 24px 56px', boxSizing: 'border-box',
    }}>
      <div onClick={e => e.stopPropagation()} style={{
        width: 'min(1100px, 100%)', position: 'relative',
        // No backdrop-filter on the card itself: a filtered ancestor broke
        // repaints of the animated mini-map inside (basemap tiles froze
        // mid-fade). The backdrop layer's blur already separates the card
        // from the page, and panelBg is near-opaque.
        background: T.panelBg,
        border: T.chromeBorder, borderRadius: 18,
        boxShadow: '0 24px 80px rgba(0,0,0,0.6)',
        padding: isMobile ? '12px 12px 18px' : '18px 22px 26px', boxSizing: 'border-box',
      }}>
        {showClose && (
          <div onClick={onClose} title="Close (Esc)" style={{
            position: 'absolute', top: 12, right: 14, zIndex: 5, width: 32, height: 32,
            borderRadius: 8, display: 'flex', alignItems: 'center', justifyContent: 'center',
            cursor: 'pointer', background: 'rgba(255,255,255,0.07)', border: `1px solid ${T.divider}`,
            color: T.fg, fontSize: 14, lineHeight: 1,
          }}>✕</div>
        )}
        {children}
      </div>
    </div>
  );
}

function DetailScreen({ T, tk, setScreen, selectedId, indicesCache = {}, onClose }) {
  const accent = T.accent;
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
  const [radarPlaying, setRadarPlaying] = React.useState(true);
  const radarIntervalRef = React.useRef(null);

  // Spotter reports (NWS LSR)
  const [lsrReports, setLsrReports] = React.useState(null);   // null = loading
  const [lsrError, setLsrError] = React.useState(false);

  // Wall-clock ticker for the "What Happens Next" timeline.
  const [_nowTick, _setNowTick] = React.useState(() => Date.now());
  React.useEffect(() => {
    const id = setInterval(() => _setNowTick(Date.now()), 30_000);
    return () => clearInterval(id);
  }, []);

  React.useEffect(() => {
    if (window.location.protocol === 'file:') return;
    setLsrReports(null); setLsrError(false);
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
  const sevColor = s => ({ warning: '#C4463B', watch: '#d97a3a', svr: '#c9a84a', flood: '#6f9bd3' }[s] || '#C4463B');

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

  const headerBg = isAlert
    ? sevColor(detail && detail.sev)
    : (isPredExpired ? '#3a3a40' : accent);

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
      return steps.map(({ _ts, ...rest }) => rest);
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
    return steps.map(({ _ts, ...rest }) => rest);
  }, [detail, isAlert, _nowTick]);

  // Show loading / not-found states (the overlay shell is the module-level
  // DetailShell above — stable identity, so re-renders never remount it)
  if (!selectedId || (fetchDone && !detail)) {
    return (
      <DetailShell T={T} tk={tk} isMobile={isMobile} onClose={close} center>
        <div style={{ display: 'flex', flexDirection: 'column', alignItems: 'center', gap: 16, padding: '40px 20px' }}>
          <div style={{ fontSize: 15, color: T.muted }}>
            {detailGone || (!selectedId ? 'Select an alert or risk estimate to view details.' : 'Detail not found.')}
          </div>
          <div onClick={close} style={{ fontSize: 13, color: accent, cursor: 'pointer' }}>Close</div>
        </div>
      </DetailShell>
    );
  }

  if (!detail) {
    return (
      <DetailShell T={T} tk={tk} isMobile={isMobile} onClose={close} center>
        <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'center', padding: '48px 20px' }}>
          <LoadingIndicator
            label={isAlert ? 'Fetching warning details…' : 'Loading risk estimate…'}
            sub={isAlert ? 'Pulling live NWS data and nearest storm environment' : 'Gathering atmospheric indices and radar context'}
            accent={accent}
            muted={T.muted}
            size={56}
          />
        </div>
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
  const heroTitle = isAlert
    ? (detail.headline || detail.event || 'NWS Alert')
    : `CALM risk estimate for ${detail.location} - ${detail.urgency_label || 'Monitor'} urgency.`;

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

  const statsCards = isAlert ? [
    { k: 'Issued',   v: detail.issued   || '—' },
    { k: 'Expires',  v: detail.expires  || '—' },
    { k: 'Severity', v: detail.severity || '—' },
    { k: 'Area',     v: (detail.area || '').split(';')[0] || '—' },
  ] : [
    { k: 'Risk', v: (get('risk_level', 'moderate') || 'moderate').toUpperCase(), mono: true },
    { k: 'Urgency',     v: get('urgency_label', 'Monitor') || 'Monitor' },
    { k: 'Basis',       v: (() => {
        const b = get('basis', 'Environment-only') || 'Environment-only';
        if (b !== 'Environment-only') return b;
        // The badge means rotation WAS measured — the old "No confirmed
        // rotation" display rename would contradict the narrative beside it.
        return (detail && detail.persistent_rotation)
          ? 'Persistent rotation — environment supportive'
          : 'No confirmed rotation — environment supportive';
      })() },
    { k: 'STP',         v: (() => {
      const v = pickIngredientNumber(liveIndices, detail, ['significant_tornado', 'stp'], ['significant_tornado', 'stp'], { preferStoredWhenLiveZero: true });
      return v != null ? v.toFixed(2) : '—';
    })() },
    { k: 'Validation',  v: (() => {
      const raw = (get('validation_outcome', 'pending') || 'pending').toLowerCase();
      if (raw === 'hit') return 'Hit';
      return 'Pending';
    })() },
  ];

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

  return (
    <DetailShell T={T} tk={tk} isMobile={isMobile} onClose={close} showClose={false}>
      <div style={{ width: '100%', boxSizing: 'border-box' }}>
        {/* Hero */}
        <div style={{ background: T.card, borderRadius: 16, overflow: 'hidden', border: `1px solid ${T.divider}`, marginBottom: 20 }}>
          <div style={{ padding: isMobile ? '12px 14px' : '14px 24px', background: headerBg, color: '#fff', display: 'flex', alignItems: 'center', gap: 8, flexWrap: 'wrap' }}>
            <PulseDot color="#fff" size={7} />
            <span style={{ fontSize: 11, fontWeight: 700, letterSpacing: 1, textTransform: 'uppercase', overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: isMobile ? 'normal' : 'nowrap', flex: 1, minWidth: 0 }}>{headerLabel}</span>
            {!isMobile && <span style={{ fontSize: 11, opacity: 0.85, marginLeft: 'auto', fontFamily: 'IBM Plex Mono, monospace', flexShrink: 0 }}>{headerTime}</span>}
            <div onClick={close} title="Close (Esc)" style={{
              marginLeft: isMobile ? 'auto' : 12, width: 26, height: 26, borderRadius: 7,
              display: 'flex', alignItems: 'center', justifyContent: 'center', cursor: 'pointer',
              background: 'rgba(255,255,255,0.18)', color: '#fff', fontSize: 12.5,
              lineHeight: 1, flexShrink: 0,
            }}>✕</div>
          </div>
          <div style={{ padding: isMobile ? '16px 16px 16px' : '28px 32px 24px', display: isMobile ? 'block' : 'grid', gridTemplateColumns: '1.6fr 1fr', gap: 32 }}>
            <div>
              <div style={{ fontSize: isMobile ? 22 : 32, fontWeight: 500, letterSpacing: -0.8, lineHeight: 1.15, marginBottom: 12 }}>{heroTitle}</div>
              {isAlert && detail.calm_flagged && (
                <div style={{
                  display: 'flex', alignItems: 'flex-start', gap: 10, marginBottom: 14,
                  padding: '11px 14px', borderRadius: 10,
                  background: 'rgba(59,130,246,0.10)', border: '1px solid rgba(59,130,246,0.30)',
                }}>
                  <span style={{ flexShrink: 0, marginTop: 1 }}>⚡</span>
                  <div style={{ fontSize: isMobile ? 12.5 : 13.5, color: T.fg, lineHeight: 1.55 }}>
                    <b style={{ color: '#3b82f6' }}>CALM flagged this area {detail.calm_flagged.minutes} minutes before this warning</b>
                    {' — '}a {detail.calm_flagged.tier} risk estimate {detail.calm_flagged.dist_mi} mi from here preceded the official alert.
                  </div>
                </div>
              )}
              <div style={{ fontSize: isMobile ? 13 : 15, color: T.mutedStrong, lineHeight: 1.55, marginBottom: isMobile ? 14 : 20 }}>{heroSub}</div>
              <div style={{ display: 'flex', gap: 10, flexWrap: 'wrap' }}>
                <div onClick={close} style={{ padding: '10px 18px', borderRadius: 10, fontSize: 13, fontWeight: 600, cursor: 'pointer', background: T.navActiveBg, color: T.navActiveFg, border: `1px solid ${T.divider}`, display: 'inline-flex', alignItems: 'center', gap: 4 }}>
                  Close
                </div>
                {heroDescTruncated && (
                  <div
                    onClick={() => {
                      const el = document.getElementById('full-nws-statement');
                      if (el) el.scrollIntoView({ behavior: 'smooth', block: 'start' });
                    }}
                    style={{ padding: '10px 18px', borderRadius: 10, fontSize: 13, fontWeight: 600, cursor: 'pointer', background: 'transparent', color: accent, border: `1px solid ${T.divider}`, display: 'inline-flex', alignItems: 'center', gap: 4 }}>
                    Read full statement ↓
                  </div>
                )}
              </div>
            </div>
            {!isMobile && (
              <div>
                <div style={{ display: 'grid', gridTemplateColumns: '1fr 1fr', gap: 10 }}>
                  {statsCards.map((s, i) => (
                    <div key={i} style={{ padding: 16, background: T.soft, borderRadius: 12 }}>
                      <div style={{ fontSize: 10, fontWeight: 600, letterSpacing: 0.8, color: T.muted, textTransform: 'uppercase', marginBottom: 8 }}>{s.k}</div>
                      <div style={{ fontSize: s.v && s.v.length > 10 ? 14 : 26, fontWeight: 500, letterSpacing: -0.6, lineHeight: 1.2, fontFamily: s.mono ? 'IBM Plex Mono, monospace' : undefined }}>{s.v}</div>
                    </div>
                  ))}
                </div>
                {!isAlert && detail && detail.frequency_frame && (
                  <div style={{ marginTop: 8, padding: '9px 13px', borderRadius: 10, background: 'rgba(58,158,111,0.08)', border: '1px solid rgba(58,158,111,0.25)', fontSize: 12, color: T.mutedStrong, lineHeight: 1.5 }}>
                    <span style={{ marginRight: 6 }}>📊</span>{detail.frequency_frame}
                  </div>
                )}
              </div>
            )}
          </div>
        </div>
        {/* Map + Ingredients */}
        {(() => {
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
              { k: 'Wind Shear', v: String(shear != null ? Math.round(shear) : '—'), u: 'kt',    pct: Math.min(99, Math.round((shear||0)*1.25)) },
              { k: 'STP',        v: String(typeof stp === 'number' ? stp.toFixed(1) : (stp||'—')), u: '', pct: Math.min(99, Math.round((stp||0)*10)) },
              { k: 'SCP',        v: String(typeof scp === 'number' ? scp.toFixed(1) : (scp||'—')), u: '', pct: Math.min(99, Math.round((scp||0)*10)) },
            ];
          })() : null;
          const IngredientsList = () => ingredientRows ? ingredientRows.map(item => (
            <div key={item.k} style={{ marginBottom: 14 }}>
              <div style={{ display: 'flex', justifyContent: 'space-between', marginBottom: 5 }}>
                <span style={{ fontSize: 12, color: T.fg, fontWeight: 500, display: 'flex', alignItems: 'center', gap: 5 }}>
                  {item.k}
                  {item.info && (
                    <span title={item.info} style={{
                      display: 'inline-flex', alignItems: 'center', justifyContent: 'center',
                      width: 13, height: 13, borderRadius: '50%',
                      border: `1px solid ${T.muted}`, color: T.muted,
                      fontSize: 9, fontWeight: 700, cursor: 'help',
                      fontFamily: 'system-ui, sans-serif', lineHeight: 1,
                    }}>ⓘ</span>
                  )}
                </span>
                <span style={{ fontSize: 12, fontWeight: 600, fontFamily: 'IBM Plex Mono, monospace' }}>{item.v} <span style={{ color: T.muted, fontWeight: 400 }}>{item.u}</span></span>
              </div>
              <div style={{ height: 4, background: T.divider, borderRadius: 2, overflow: 'hidden' }}>
                <div style={{ width: `${item.pct}%`, height: '100%', background: item.pct > 85 ? accent : '#d97a3a' }} />
              </div>
            </div>
          )) : (
            <div style={{ padding: '8px 0' }}>
              <LoadingIndicator variant="dots" accent={accent} muted={T.muted} label={isAlert ? 'Fetching live storm data…' : 'Loading storm data…'} />
            </div>
          );
          return (
            <React.Fragment>
              {!isAlert && detail && detail.vrot_override && (
                <div style={{
                  background: 'linear-gradient(90deg, rgba(196,70,59,0.15), rgba(196,70,59,0.04))',
                  border: '1px solid rgba(196,70,59,0.55)',
                  borderRadius: 12, padding: '14px 18px', marginBottom: 16,
                  display: 'flex', alignItems: 'center', gap: 14, flexWrap: 'wrap',
                }}>
                  <div style={{ fontSize: 22 }}>⚡</div>
                  <div style={{ flex: 1, minWidth: 240 }}>
                    <div style={{ fontSize: 11, fontWeight: 700, color: '#C4463B', letterSpacing: 1, textTransform: 'uppercase', marginBottom: 3 }}>
                      Radar-velocity override · gate-to-gate couplet
                    </div>
                    <div style={{ fontSize: 13, color: T.fg, lineHeight: 1.5 }}>
                      Vrot <b style={{ fontFamily: 'IBM Plex Mono, monospace' }}>{Math.round(detail.vrot_kt || 0)} kt</b>
                      {detail.vrot_site ? <span style={{ color: T.muted }}> · {detail.vrot_site}</span> : null}
                      {detail.vrot_range_km ? <span style={{ color: T.muted }}> · {Math.round(detail.vrot_range_km)} km from radar</span> : null}
                      {detail.vrot_quality ? <span style={{ color: T.muted }}> · {detail.vrot_quality} quality</span> : null}
                      <span style={{ color: T.mutedStrong }}> — direct radar evidence of rotation.</span>
                    </div>
                  </div>
                  {detail.has_radar_snapshot && (
                    <a href={`/api/preview/radar-snapshot/${detail.id}/srv`}
                       target="_blank" rel="noopener"
                       style={{
                         fontSize: 12, fontWeight: 600, color: '#fff',
                         background: '#C4463B', padding: '8px 14px',
                         borderRadius: 6, textDecoration: 'none',
                         fontFamily: 'IBM Plex Mono, monospace',
                         whiteSpace: 'nowrap',
                       }}>
                      View SRV scan →
                    </a>
                  )}
                </div>
              )}
              {!isAlert && detail && !detail.vrot_override && (detail.vrot_kt || 0) >= 25 && (
                <div style={{
                  background: 'linear-gradient(90deg, rgba(217,122,58,0.12), rgba(217,122,58,0.03))',
                  border: '1px solid rgba(217,122,58,0.45)',
                  borderRadius: 12, padding: '12px 16px', marginBottom: 16,
                  display: 'flex', alignItems: 'center', gap: 12, flexWrap: 'wrap',
                }}>
                  <div style={{ fontSize: 18 }}>🔄</div>
                  <div style={{ flex: 1, minWidth: 200 }}>
                    <div style={{ fontSize: 11, fontWeight: 700, color: '#d97a3a', letterSpacing: 1, textTransform: 'uppercase', marginBottom: 3 }}>
                      Rotation · {(detail.vrot_kt || 0) >= 40 ? 'developing mesocyclone' : 'weak rotation detected'}
                    </div>
                    <div style={{ fontSize: 13, color: T.fg, lineHeight: 1.5 }}>
                      Rotation: <b style={{ fontFamily: 'IBM Plex Mono, monospace' }}>{Math.round(detail.vrot_kt)} kt</b> Vrot
                      {detail.vrot_site ? <span style={{ color: T.muted }}> · {detail.vrot_site}</span> : null}
                      <span style={{ color: T.mutedStrong }}> (pre-mesocyclone — monitoring)</span>
                    </div>
                  </div>
                </div>
              )}
              {/* Persistent rotation (MRMS multi-radar) — the display-only badge:
                  sustained low-level rotation across >=3 consecutive scans. */}
              {!isAlert && detail && detail.persistent_rotation && (
                <div style={{
                  background: 'linear-gradient(90deg, rgba(123,45,139,0.16), rgba(123,45,139,0.04))',
                  border: '1px solid rgba(123,45,139,0.55)',
                  borderRadius: 12, padding: '14px 18px', marginBottom: 16,
                  display: 'flex', alignItems: 'center', gap: 14, flexWrap: 'wrap',
                }}>
                  <div style={{ fontSize: 22 }}>🌀</div>
                  <div style={{ flex: 1, minWidth: 240 }}>
                    <div style={{ fontSize: 11, fontWeight: 700, color: '#9B59B6', letterSpacing: 1, textTransform: 'uppercase', marginBottom: 3 }}>
                      Persistent rotation · MRMS multi-radar
                    </div>
                    <div style={{ fontSize: 13, color: T.fg, lineHeight: 1.5 }}>
                      Rotation measured across <b style={{ fontFamily: 'IBM Plex Mono, monospace' }}>{detail.persistent_rotation_run || 3} consecutive scans</b>
                      <span style={{ color: T.muted }}> (~30+ min)</span>
                      <span style={{ color: T.mutedStrong }}> — sustained low-level rotation, not a single-scan blip.</span>
                    </div>
                  </div>
                  {detail.has_rotation_snapshot && (
                    <button onClick={() => setRotModalOpen(true)}
                       style={{
                         fontSize: 12, fontWeight: 600, color: '#fff',
                         background: '#7B2D8B', padding: '8px 14px',
                         borderRadius: 6, border: 'none', cursor: 'pointer',
                         fontFamily: 'IBM Plex Mono, monospace',
                         whiteSpace: 'nowrap',
                       }}>
                      View rotation track →
                    </button>
                  )}
                </div>
              )}
              {/* Rotation-track image exists but persistence not (yet) met — quiet link */}
              {!isAlert && detail && !detail.persistent_rotation && detail.has_rotation_snapshot && (
                <div style={{ marginBottom: 16 }}>
                  <button onClick={() => setRotModalOpen(true)}
                     style={{
                       fontSize: 12, fontWeight: 600, color: T.muted,
                       background: 'none', border: 'none', padding: 0,
                       cursor: 'pointer',
                       fontFamily: 'IBM Plex Mono, monospace',
                     }}>
                    ⟳ View MRMS rotation track (60 min) →
                  </button>
                </div>
              )}
              {/* Rotation-track lightbox — the PNG has dark text on transparency,
                  so it sits on a light card inside the dark overlay. */}
              {rotModalOpen && detail && (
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
                    <div style={{
                      fontSize: 11, color: '#666', padding: '8px 4px 2px',
                      fontFamily: 'IBM Plex Mono, monospace',
                    }}>
                      MRMS merged multi-radar · 60-min rotation track · experimental measurement — not a tornado confirmation
                    </div>
                  </div>
                </div>
              )}
              {/* Measured storm structure — MRMS multi-radar facts (display-only) */}
              {!isAlert && detail && detail.measured_structure && (() => {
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
                  <div style={{
                    background: T.card, border: `1px solid ${T.divider}`,
                    borderRadius: 12, padding: '14px 18px', marginBottom: 16,
                  }}>
                    <div style={{ fontSize: 11, fontWeight: 700, color: T.muted, letterSpacing: 1, textTransform: 'uppercase', marginBottom: 10 }}>
                      Measured storm structure · MRMS multi-radar
                    </div>
                    <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fit, minmax(150px, 1fr))', gap: 12 }}>
                      {items.map(it => (
                        <div key={it.k}>
                          <div style={{ fontSize: 11, color: T.muted, marginBottom: 2 }}>{it.k}</div>
                          <div style={{ fontSize: 14, fontWeight: 600, color: T.fg, fontFamily: 'IBM Plex Mono, monospace' }}>
                            {it.v}
                            {it.tag && (
                              <span style={{
                                marginLeft: 7, fontSize: 9.5, fontWeight: 700, letterSpacing: 0.5,
                                textTransform: 'uppercase', padding: '2px 6px', borderRadius: 4,
                                background: ['strong', 'severe', 'deep'].includes(it.tag)
                                  ? 'rgba(196,70,59,0.18)' : 'rgba(217,122,58,0.15)',
                                color: ['strong', 'severe', 'deep'].includes(it.tag) ? '#C4463B' : '#d97a3a',
                              }}>{it.tag}</span>
                            )}
                          </div>
                        </div>
                      ))}
                    </div>
                    <div style={{ fontSize: 10, color: T.muted, marginTop: 10 }}>
                      Peak values measured within 40 km of this storm over the last 75 minutes — measurements, not predictions.
                    </div>
                  </div>
                );
              })()}
              {/* SRV couplet from TorNet radar branch — show when no direct Vrot reading */}
              {!isAlert && detail && !detail.vrot_override && !(detail.vrot_kt >= 25) && (detail.srv_couplet_kt || 0) >= 30 && (
                <div style={{
                  background: 'linear-gradient(90deg, rgba(99,130,180,0.10), rgba(99,130,180,0.03))',
                  border: '1px solid rgba(99,130,180,0.35)',
                  borderRadius: 12, padding: '12px 16px', marginBottom: 16,
                  display: 'flex', alignItems: 'center', gap: 12, flexWrap: 'wrap',
                }}>
                  <div style={{ fontSize: 18 }}>📡</div>
                  <div style={{ flex: 1, minWidth: 200 }}>
                    <div style={{ fontSize: 11, fontWeight: 700, color: '#6382b4', letterSpacing: 1, textTransform: 'uppercase', marginBottom: 3 }}>
                      SRV Couplet · Model-derived rotation signal
                    </div>
                    <div style={{ fontSize: 13, color: T.fg, lineHeight: 1.5 }}>
                      <b style={{ fontFamily: 'IBM Plex Mono, monospace' }}>{Math.round(detail.srv_couplet_kt)} kt</b>
                      <span style={{ color: T.mutedStrong }}> · estimated from NEXRAD radial velocity — not direct gate-to-gate measurement</span>
                    </div>
                  </div>
                </div>
              )}
              <div style={{ display: 'grid', gridTemplateColumns: isMobile ? '1fr' : '1.4fr 1fr', gap: 20, marginBottom: 20 }}>
                <div style={{ background: T.card, borderRadius: 16, overflow: 'hidden', border: `1px solid ${T.divider}`, height: isMobile ? 240 : 420, position: 'relative' }}>
                  <LiveRadarMap T={T} tk={tk} zoom={9} mini={true}
                    centerLat={mapLat || 36.5} centerLon={mapLon || -97.5}
                    livePredictions={mapMarkers}
                    frames={radarFrames} playing={radarPlaying}
                  />
                  <div style={{ position: 'absolute', top: 12, left: 12, background: T.chromeBg, backdropFilter: 'blur(8px)', padding: '6px 12px', borderRadius: 6, fontSize: 11, border: T.chromeBorder, color: T.fg, fontFamily: 'IBM Plex Mono, monospace', zIndex: 500 }}>NEXRAD · Reflectivity · 0.5°</div>
                  <div onClick={() => setRadarPlaying(p => !p)} style={{ position: 'absolute', bottom: 12, left: 12, background: T.chromeBg, backdropFilter: 'blur(8px)', padding: '5px 10px', borderRadius: 6, fontSize: 11, border: T.chromeBorder, color: T.fg, cursor: 'pointer', zIndex: 500 }}>
                    {radarPlaying ? '⏸ Pause' : '▶ Play'}
                  </div>
                </div>
                {!isMobile && (
                  <div style={{ background: T.card, borderRadius: 16, padding: '22px 24px', border: `1px solid ${T.divider}` }}>
                    <div style={{ fontSize: 11, fontWeight: 700, color: T.muted, letterSpacing: 1, textTransform: 'uppercase', marginBottom: 16 }}>
                      {srcLabel}{showLiveBadge && <span style={{ marginLeft: 8, color: '#3b82f6', fontSize: 10 }}>● LIVE</span>}
                    </div>
                    <IngredientsList />
                  </div>
                )}
              </div>
              {isMobile && (
                <div style={{ background: T.card, borderRadius: 16, padding: '16px 16px', marginBottom: 16, width: '100%', boxSizing: 'border-box', overflow: 'hidden' }}>
                  <div style={{ fontSize: 11, fontWeight: 700, color: T.muted, letterSpacing: 1, textTransform: 'uppercase', marginBottom: 14 }}>
                    {srcLabel}{showLiveBadge && <span style={{ marginLeft: 8, color: '#3b82f6', fontSize: 10 }}>● LIVE</span>}
                  </div>
                  <IngredientsList />
                </div>
              )}
            </React.Fragment>
          );
        })()}
        {/* Timeline */}
        {timelineSteps.length > 0 && (
          <div style={{ background: T.card, borderRadius: 16, padding: '22px 24px', border: `1px solid ${T.divider}`, marginBottom: 20 }}>
            <div style={{ fontSize: 11, fontWeight: 700, color: T.muted, letterSpacing: 1, textTransform: 'uppercase', marginBottom: 20 }}>What happens next</div>
            <div style={{ position: 'relative', display: 'grid', gridTemplateColumns: isMobile ? '1fr' : `repeat(${timelineSteps.length}, 1fr)`, gap: 16 }}>
              <div style={{ display: isMobile ? 'none' : 'block', position: 'absolute', left: 30, right: 30, top: 14, height: 2, background: T.divider }} />
              {timelineSteps.map((s, i) => (
                <div key={i} style={{ position: 'relative' }}>
                  <div style={{ width: 14, height: 14, borderRadius: '50%', background: s.active ? accent : T.card, border: `2px solid ${s.active ? accent : T.divider}`, marginBottom: 12, position: 'relative', zIndex: 2 }} />
                  <div style={{ fontSize: 10, fontFamily: 'IBM Plex Mono, monospace', color: s.active ? accent : T.muted, fontWeight: 600, marginBottom: 2 }}>{s.l}</div>
                  <div style={{ fontSize: 14, color: T.fg, fontWeight: s.active ? 600 : 500, marginBottom: 4 }}>{s.t}</div>
                  <div style={{ fontSize: 12, color: T.mutedStrong, lineHeight: 1.45 }}>{s.body}</div>
                </div>
              ))}
            </div>
          </div>
        )}
        {isAlert && detail && detail.description && (
          <div id="full-nws-statement" style={{ background: T.card, borderRadius: 16, padding: '22px 24px', border: `1px solid ${T.divider}`, marginBottom: 20, scrollMarginTop: isMobile ? 80 : 100 }}>
            <div style={{ fontSize: 11, fontWeight: 700, color: T.muted, letterSpacing: 1, textTransform: 'uppercase', marginBottom: 16 }}>Full NWS statement</div>
            <div style={{ fontSize: 12, color: T.mutedStrong, lineHeight: 1.75, whiteSpace: 'pre-wrap', fontFamily: 'IBM Plex Mono, monospace' }}>{detail.description}</div>
          </div>
        )}
        {/* Spotter reports */}
        <div style={{ display: 'grid', gridTemplateColumns: '1fr', gap: 20 }}>
          {/* LSR spotter reports */}
          <div style={{ background: T.card, borderRadius: 16, padding: '22px 24px', border: `1px solid ${T.divider}`, minHeight: 140 }}>
            <div style={{ display: 'flex', alignItems: 'baseline', justifyContent: 'space-between', marginBottom: 14 }}>
              <div style={{ fontSize: 11, fontWeight: 700, color: T.muted, letterSpacing: 1, textTransform: 'uppercase' }}>Recent spotter reports</div>
              <div style={{ fontSize: 10, color: T.muted, fontFamily: 'IBM Plex Mono, monospace' }}>NWS LSR · last 6 h</div>
            </div>
            {lsrReports === null && !lsrError && (
              <div style={{ paddingTop: 16, display: 'flex', justifyContent: 'center' }}>
                <LoadingIndicator variant="dots" accent={accent} muted={T.muted} label="Fetching spotter reports…" />
              </div>
            )}
            {lsrError && (
              <div style={{ fontSize: 12, color: T.muted, textAlign: 'center', paddingTop: 24 }}>Unable to reach IEM LSR feed.</div>
            )}
            {lsrReports !== null && lsrReports.length === 0 && (
              <div style={{ fontSize: 12, color: T.muted, textAlign: 'center', paddingTop: 24 }}>No tornado / funnel reports in the last 6 hours.</div>
            )}
            {(lsrReports || []).map((r, i) => (
              <div key={i} style={{ paddingBottom: 12, marginBottom: 12, borderBottom: i < lsrReports.length - 1 ? `1px solid ${T.dividerSoft}` : 'none' }}>
                <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'baseline', marginBottom: 4 }}>
                  <div style={{ fontSize: 13, fontWeight: 600, color: T.fg }}>{r.type}</div>
                  <div style={{ fontSize: 10, color: T.muted, fontFamily: 'IBM Plex Mono, monospace' }}>{r.time ? (() => { const d = new Date(r.time); return isNaN(d) ? r.time.slice(11, 16) : d.toLocaleTimeString('en-US', { hour: 'numeric', minute: '2-digit' }); })() : ''}</div>
                </div>
                <div style={{ fontSize: 12, color: T.mutedStrong, marginBottom: r.remark ? 4 : 0 }}>
                  {r.city}{r.city && r.county ? ', ' : ''}{r.county} {r.state}
                  {r.mag ? <span style={{ marginLeft: 8, fontFamily: 'IBM Plex Mono, monospace', fontSize: 11 }}>{r.mag}</span> : null}
                </div>
                {r.remark && <div style={{ fontSize: 11, color: T.muted, lineHeight: 1.5, fontStyle: 'italic' }}>{r.remark}</div>}
                <div style={{ fontSize: 10, color: T.muted, marginTop: 3 }}>Source: {r.source}</div>
              </div>
            ))}
          </div>

        </div>
      </div>
    </DetailShell>
  );
}
Object.assign(window, { DetailScreen });
