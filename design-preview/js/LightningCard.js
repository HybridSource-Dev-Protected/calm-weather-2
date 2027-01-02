// LightningCard.js — "Lightning near you" home card, fed by /api/lightning/near.
// Data is GOES-East GLM total lightning (in-cloud + cloud-to-ground). GLM does
// not classify individual flashes IC vs CG, so the card never claims a type.

const LIGHTNING_LOC_KEY = 'calm-lightning-loc';

function LightningCard({ T, tk, userPos }) {
  const isMobile = useIsMobile();
  const mono = '"IBM Plex Mono", ui-monospace, monospace';
  const [loc, setLoc] = React.useState(() => {
    try {
      const s = localStorage.getItem(LIGHTNING_LOC_KEY);
      if (s) { const p = JSON.parse(s); if (p && typeof p.lat === 'number' && typeof p.lon === 'number') return p; }
    } catch (_) {}
    return null;
  });
  const [geoErr, setGeoErr] = React.useState('');
  const [locating, setLocating] = React.useState(false);
  const [data, setData] = React.useState(null);
  const [status, setStatus] = React.useState('idle'); // idle | loading | live | error

  // A location set from this card wins; the proximity-bell position (userPos)
  // is a fallback so bell users get the card with zero extra prompts.
  const effLoc = loc || userPos || null;

  const requestLocation = () => {
    if (!navigator.geolocation) { setGeoErr('Geolocation is not supported in this browser.'); return; }
    setLocating(true); setGeoErr('');
    navigator.geolocation.getCurrentPosition(
      p => {
        const next = { lat: +p.coords.latitude.toFixed(4), lon: +p.coords.longitude.toFixed(4) };
        setLocating(false); setLoc(next);
        try { localStorage.setItem(LIGHTNING_LOC_KEY, JSON.stringify(next)); } catch (_) {}
      },
      () => { setLocating(false); setGeoErr('Location permission denied — allow location access to see nearby lightning.'); },
      { timeout: 12000, maximumAge: 300000 }
    );
  };

  React.useEffect(() => {
    if (!effLoc) return;
    let alive = true;
    setStatus(s => (s === 'live' ? s : 'loading'));
    // force=true on the first poll: a tab opened in the background is hidden
    // at mount, and skipping that fetch would leave the card empty until the
    // next interval tick after focus.
    const poll = (force) => {
      if (!force && document.hidden) return;
      fetch(`/api/lightning/near?lat=${effLoc.lat}&lon=${effLoc.lon}`)
        .then(r => (r.ok ? r.json() : null))
        .then(d => {
          if (!alive) return;
          if (!d || d.error) { setStatus('error'); return; }
          setData(d);
          setStatus(d.source_ok ? 'live' : 'error');
        })
        .catch(() => { if (alive) setStatus('error'); });
    };
    poll(true);
    const iv = setInterval(() => poll(false), 30000);
    const onVis = () => { if (!document.hidden) poll(false); };
    document.addEventListener('visibilitychange', onVis);
    return () => { alive = false; clearInterval(iv); document.removeEventListener('visibilitychange', onVis); };
  }, [effLoc && effLoc.lat, effLoc && effLoc.lon]);

  const card = { background: T.card, border: `1px solid ${T.divider}`, borderRadius: 14 };

  // ── No location yet: enable state ──────────────────────────────────────────
  if (!effLoc) {
    return (
      <div style={{ ...card, padding: isMobile ? '18px 16px' : '20px 24px', display: 'flex', alignItems: 'center', gap: 16, flexWrap: 'wrap' }}>
        <div style={{ width: 42, height: 42, borderRadius: 12, background: 'rgba(255,215,0,0.12)', border: '1px solid rgba(255,215,0,0.25)', display: 'flex', alignItems: 'center', justifyContent: 'center', fontSize: 20, flexShrink: 0 }}>⚡</div>
        <div style={{ flex: 1, minWidth: 220 }}>
          <div style={{ fontSize: 14, fontWeight: 600, color: T.fg, marginBottom: 3 }}>See lightning near you</div>
          <div style={{ fontSize: 12.5, color: T.mutedStrong, lineHeight: 1.5 }}>
            Nearest flash, strike counts, and trend from GOES-East satellite — total lightning, including in-cloud flashes ground networks miss.
          </div>
          {geoErr && <div style={{ fontSize: 11.5, color: '#C4463B', marginTop: 6 }}>{geoErr}</div>}
        </div>
        <div onClick={locating ? undefined : requestLocation} style={{
          padding: '10px 18px', borderRadius: 10, background: T.navActiveBg, color: T.navActiveFg,
          fontSize: 13, fontWeight: 600, cursor: locating ? 'default' : 'pointer', opacity: locating ? 0.6 : 1, flexShrink: 0,
        }}>
          {locating ? 'Locating…' : '📍 Use my location'}
        </div>
      </div>
    );
  }

  // ── Location known ─────────────────────────────────────────────────────────
  const levelMeta = {
    none:    { color: '#3d8b5e', label: 'ALL CLEAR' },
    distant: { color: '#6f9bd3', label: 'DISTANT' },
    nearby:  { color: '#d97a3a', label: 'IN THE AREA' },
    close:   { color: '#C4463B', label: 'CLOSE BY' },
  };
  const level = (data && levelMeta[data.level]) || levelMeta.none;
  const counts = (data && data.counts) || { r10: 0, r30: 0, r50: 0 };
  const bands = [
    { k: '≤ 10 mi', n: counts.r10 },
    { k: '10–30 mi', n: counts.r30 - counts.r10 },
    { k: '30–50 mi', n: counts.r50 - counts.r30 },
  ];
  const nearest = data && data.nearest;
  const ageTxt = s => (s < 90 ? 'just now' : `${Math.round(s / 60)} min ago`);
  const distTxt = d => (d < 1 ? 'under 1' : d < 10 ? d.toFixed(1) : String(Math.round(d)));

  let headline = 'Waiting for satellite data…';
  let subline = '';
  if (data) {
    if (data.outside_coverage) {
      headline = 'Outside coverage';
      subline = 'Lightning data covers the continental US (GOES-East GLM).';
    } else if (!nearest || nearest.dist_mi > 50) {
      headline = 'No lightning within 50 miles';
      subline = nearest ? `Nearest flash ${Math.round(nearest.dist_mi)} mi ${nearest.bearing} · ${ageTxt(nearest.age_s)}` : 'Quiet skies in your area right now.';
    } else {
      headline = `Nearest flash ${distTxt(nearest.dist_mi)} mi ${nearest.bearing}`;
      subline = `${ageTxt(nearest.age_s)} · ${counts.r50} flash${counts.r50 !== 1 ? 'es' : ''} within 50 mi in the last 15 min`;
    }
  }

  const trend = data && data.trend;
  const trendMeta = trend && ({
    increasing: { icon: '▲', word: 'increasing', color: level.color },
    steady:     { icon: '—', word: 'steady',     color: T.mutedStrong },
    decreasing: { icon: '▼', word: 'easing',     color: '#3d8b5e' },
  })[trend.dir];
  const motion = data && data.motion;

  return (
    <div style={{ ...card, overflow: 'hidden' }}>
      <div style={{ display: 'grid', gridTemplateColumns: isMobile ? '1fr' : '1.5fr 1fr 1fr', gap: 0 }}>

        {/* Headline */}
        <div style={{ padding: isMobile ? '16px 16px 12px' : '20px 24px', borderRight: isMobile ? 'none' : `1px solid ${T.dividerSoft}`, borderBottom: isMobile ? `1px solid ${T.dividerSoft}` : 'none' }}>
          <div style={{ display: 'flex', alignItems: 'center', gap: 8, marginBottom: 10, flexWrap: 'wrap' }}>
            {counts.r50 > 0 ? <PulseDot color={level.color} size={8} /> : <span style={{ width: 8, height: 8, borderRadius: '50%', background: level.color, display: 'inline-block' }} />}
            <span style={{ fontSize: 11, fontWeight: 700, color: level.color, letterSpacing: 1, textTransform: 'uppercase' }}>{level.label}</span>
            {motion === 'approaching' && <span style={{ fontSize: 10, fontWeight: 700, padding: '2px 7px', borderRadius: 999, background: 'rgba(196,70,59,0.15)', color: '#C4463B', letterSpacing: 0.5 }}>APPROACHING</span>}
            {motion === 'departing' && <span style={{ fontSize: 10, fontWeight: 700, padding: '2px 7px', borderRadius: 999, background: 'rgba(61,139,94,0.15)', color: '#3d8b5e', letterSpacing: 0.5 }}>MOVING AWAY</span>}
          </div>
          <div style={{ fontSize: isMobile ? 19 : 22, fontWeight: 500, letterSpacing: -0.4, lineHeight: 1.25, color: T.fg, marginBottom: 6 }}>
            {status === 'error' && !data ? 'Satellite feed unavailable' : headline}
          </div>
          <div style={{ fontSize: 12, color: T.muted, fontFamily: mono }}>{subline}</div>
          {data && data.level === 'close' && (
            <div style={{ marginTop: 12, padding: '10px 14px', borderRadius: 10, background: 'rgba(196,70,59,0.1)', border: '1px solid rgba(196,70,59,0.35)', fontSize: 12, color: '#e08a82', lineHeight: 1.55 }}>
              Lightning can strike 10+ miles from a storm. If you can hear thunder, you're within range — head indoors.
            </div>
          )}
        </div>

        {/* Range rings, last 15 min */}
        <div style={{ padding: isMobile ? '14px 16px' : '20px 22px', borderRight: isMobile ? 'none' : `1px solid ${T.dividerSoft}`, borderBottom: isMobile ? `1px solid ${T.dividerSoft}` : 'none' }}>
          <div style={{ fontSize: 10, fontWeight: 700, color: T.muted, letterSpacing: 0.8, textTransform: 'uppercase', marginBottom: 12 }}>Flashes · last 15 min</div>
          <div style={{ display: 'grid', gridTemplateColumns: 'repeat(3, 1fr)', gap: 10 }}>
            {bands.map(b => (
              <div key={b.k}>
                <div style={{ fontSize: 22, fontWeight: 500, fontFamily: mono, color: b.n > 0 ? T.fg : T.muted, lineHeight: 1 }}>{b.n}</div>
                <div style={{ fontSize: 10, color: T.muted, marginTop: 5, whiteSpace: 'nowrap' }}>{b.k}</div>
              </div>
            ))}
          </div>
        </div>

        {/* Trend */}
        <div style={{ padding: isMobile ? '14px 16px' : '20px 22px' }}>
          <div style={{ fontSize: 10, fontWeight: 700, color: T.muted, letterSpacing: 0.8, textTransform: 'uppercase', marginBottom: 12 }}>Trend · within 30 mi</div>
          {trend ? (
            <>
              <div style={{ display: 'flex', alignItems: 'baseline', gap: 8 }}>
                <span style={{ fontSize: 22, fontWeight: 500, fontFamily: mono, color: T.fg, lineHeight: 1 }}>{trend.recent5_r30}</span>
                <span style={{ fontSize: 12, fontWeight: 600, color: trendMeta.color }}>{trendMeta.icon} {trendMeta.word}</span>
              </div>
              <div style={{ fontSize: 10, color: T.muted, marginTop: 5 }}>last 5 min vs {trend.prev5_r30} the 5 min before</div>
            </>
          ) : (
            <div style={{ fontSize: 12, color: T.muted, lineHeight: 1.5 }}>No recent activity within 30 mi.</div>
          )}
        </div>
      </div>

      {/* Footer */}
      <div style={{ display: 'flex', alignItems: 'center', gap: 8, padding: '9px 16px', borderTop: `1px solid ${T.dividerSoft}`, flexWrap: 'wrap' }}>
        <span style={{ fontSize: 9, fontWeight: 600, fontFamily: mono, color: status === 'live' ? '#3d8b5e' : status === 'error' ? '#C4463B' : T.muted }}>
          {status === 'live' ? '● LIVE' : status === 'error' ? '✗ FEED DOWN' : '● …'}
        </span>
        <span style={{ fontSize: 10, color: T.muted }}>
          GOES-East GLM satellite · total lightning (in-cloud + cloud-to-ground) · updates every 30 s
        </span>
        {data && typeof data.data_age_s === 'number' && data.data_age_s < 600 && (
          <span style={{ fontSize: 9, color: T.muted, fontFamily: mono }}>sat {data.data_age_s}s</span>
        )}
        <span onClick={locating ? undefined : requestLocation} style={{ marginLeft: 'auto', fontSize: 10.5, fontWeight: 600, color: T.accent, cursor: 'pointer' }}>
          {locating ? 'Locating…' : '📍 Update location'}
        </span>
      </div>
      {geoErr && <div style={{ fontSize: 11, color: '#C4463B', padding: '0 16px 10px' }}>{geoErr}</div>}
    </div>
  );
}

Object.assign(window, { LightningCard });
