// LightningCard.js — "Lightning near you" home card, fed by /api/lightning/near.
// Data is GOES-East GLM total lightning (in-cloud + cloud-to-ground). GLM does
// not classify individual flashes IC vs CG, so the card never claims a type.
//
// Command Center restyle: one CCGlass card (r14), CCEyebrow section labels,
// mono numerals for every count/distance/age, CCBar for the range-ring scale,
// muted #6b7280 footnotes. Data flow, polling, and the localStorage key are
// untouched.

const LIGHTNING_LOC_KEY = 'calm-lightning-loc';

function LightningCard({ T, tk, userPos }) {
  const isMobile = useIsMobile();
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

  // ── No location yet: enable state ──────────────────────────────────────────
  if (!effLoc) {
    return (
      <CCGlass radius={14} padding={isMobile ? '18px 16px' : '20px 24px'}
        style={{ display: 'flex', alignItems: 'center', gap: 16, flexWrap: 'wrap' }}>
        <div style={{
          width: 42, height: 42, borderRadius: 12, display: 'grid', placeItems: 'center', fontSize: 20, flexShrink: 0,
          background: ccAlpha(CC.warn, .12), border: `1px solid ${ccAlpha(CC.warn, .3)}`, boxShadow: `0 0 16px ${ccAlpha(CC.warn, .2)}`,
        }}>⚡</div>
        <div style={{ flex: 1, minWidth: 220 }}>
          <CCEyebrow spacing=".14em">Lightning near you</CCEyebrow>
          <div style={{ fontSize: 14, fontWeight: 600, color: CC.fg, margin: '6px 0 4px' }}>See lightning near you</div>
          <div style={{ fontSize: 12.5, color: CC.text2, lineHeight: 1.5 }}>
            Nearest flash, strike counts, and trend from GOES-East satellite — total lightning, including in-cloud flashes ground networks miss.
          </div>
          {geoErr && <div style={{ fontSize: 11.5, color: CC.dangerFg, marginTop: 6 }}>{geoErr}</div>}
        </div>
        <CCButton variant="tinted" onClick={locating ? undefined : requestLocation} disabled={locating} style={{ flexShrink: 0 }}>
          {locating ? 'Locating…' : '📍 Use my location'}
        </CCButton>
      </CCGlass>
    );
  }

  // ── Location known ─────────────────────────────────────────────────────────
  const levelMeta = {
    none:    { color: CC.good, label: 'ALL CLEAR' },
    distant: { color: CC.accent2, label: 'DISTANT' },
    nearby:  { color: CC.warn2, label: 'IN THE AREA' },
    close:   { color: CC.danger, label: 'CLOSE BY' },
  };
  const level = (data && levelMeta[data.level]) || levelMeta.none;
  const counts = (data && data.counts) || { r10: 0, r30: 0, r50: 0 };
  const bands = [
    { k: '≤ 10 mi', n: counts.r10 },
    { k: '10–30 mi', n: counts.r30 - counts.r10 },
    { k: '30–50 mi', n: counts.r50 - counts.r30 },
  ];
  const bandMax = Math.max(1, ...bands.map(b => b.n));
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
    steady:     { icon: '—', word: 'steady',     color: CC.text2 },
    decreasing: { icon: '▼', word: 'easing',     color: CC.good },
  })[trend.dir];
  const motion = data && data.motion;
  const cellPad = isMobile ? '14px 16px' : '20px 22px';

  return (
    <CCGlass radius={14} style={{ overflow: 'hidden' }}>
      <div style={{ display: 'grid', gridTemplateColumns: isMobile ? '1fr' : '1.5fr 1fr 1fr', gap: 0 }}>

        {/* Headline */}
        <div style={{
          padding: isMobile ? '16px 16px 12px' : '20px 24px',
          borderRight: isMobile ? 'none' : `1px solid ${CC.divider}`,
          borderBottom: isMobile ? `1px solid ${CC.divider}` : 'none',
        }}>
          <div style={{ display: 'flex', alignItems: 'center', gap: 8, marginBottom: 10, flexWrap: 'wrap' }}>
            {counts.r50 > 0
              ? <CCBlinkDot color={level.color} size={8} />
              : <span style={{ width: 8, height: 8, borderRadius: '50%', background: level.color, display: 'inline-block', flexShrink: 0 }} />}
            <CCEyebrow size={11} spacing=".1em" color={level.color}>{level.label}</CCEyebrow>
            {motion === 'approaching' && <CCTintChip size={10} color={CC.dangerFg} bg={ccAlpha(CC.danger, .15)} style={{ borderRadius: 999, padding: '2px 8px', letterSpacing: '.05em' }}>APPROACHING</CCTintChip>}
            {motion === 'departing' && <CCTintChip size={10} color={CC.good} bg={ccAlpha(CC.good, .15)} style={{ borderRadius: 999, padding: '2px 8px', letterSpacing: '.05em' }}>MOVING AWAY</CCTintChip>}
          </div>
          <div style={{ fontSize: isMobile ? 19 : 22, fontWeight: 600, letterSpacing: '-.02em', lineHeight: 1.25, color: CC.fg, marginBottom: 6 }}>
            {status === 'error' && !data ? 'Satellite feed unavailable' : headline}
          </div>
          <CCMono size={12} color={CC.muted}>{subline}</CCMono>
          {data && data.level === 'close' && (
            <div style={{
              marginTop: 12, padding: '10px 14px', borderRadius: 10,
              background: ccAlpha(CC.danger, .1), border: `1px solid ${ccAlpha(CC.danger, .35)}`,
              fontSize: 12, color: CC.dangerSoft, lineHeight: 1.55,
            }}>
              Lightning can strike 10+ miles from a storm. If you can hear thunder, you're within range — head indoors.
            </div>
          )}
        </div>

        {/* Range rings, last 15 min */}
        <div style={{
          padding: cellPad,
          borderRight: isMobile ? 'none' : `1px solid ${CC.divider}`,
          borderBottom: isMobile ? `1px solid ${CC.divider}` : 'none',
        }}>
          <CCEyebrow spacing=".12em">Flashes · last 15 min</CCEyebrow>
          <div style={{ display: 'grid', gridTemplateColumns: 'repeat(3, 1fr)', gap: 10, marginTop: 12 }}>
            {bands.map((b, i) => (
              <div key={b.k}>
                <CCMono size={22} weight={700} color={b.n > 0 ? CC.fg : CC.muted} style={{ lineHeight: 1, display: 'block' }}>{b.n}</CCMono>
                <CCBar pct={b.n > 0 ? Math.max(8, (b.n / bandMax) * 100) : 0} color={b.n > 0 ? CC.warn : CC.divider}
                  delay={0.2 + i * 0.1} style={{ marginTop: 7 }} />
                <div style={{ fontSize: 10, color: CC.muted, marginTop: 5, whiteSpace: 'nowrap' }}>{b.k}</div>
              </div>
            ))}
          </div>
        </div>

        {/* Trend */}
        <div style={{ padding: cellPad }}>
          <CCEyebrow spacing=".12em">Trend · within 30 mi</CCEyebrow>
          {trend ? (
            <React.Fragment>
              <div style={{ display: 'flex', alignItems: 'baseline', gap: 8, marginTop: 12 }}>
                <CCMono size={22} weight={700} color={CC.fg} style={{ lineHeight: 1 }}>{trend.recent5_r30}</CCMono>
                <span style={{ fontSize: 12, fontWeight: 600, color: trendMeta.color }}>{trendMeta.icon} {trendMeta.word}</span>
              </div>
              <div style={{ fontSize: 10, color: CC.muted, marginTop: 5 }}>last 5 min vs {trend.prev5_r30} the 5 min before</div>
            </React.Fragment>
          ) : (
            <div style={{ fontSize: 12, color: CC.muted, lineHeight: 1.5, marginTop: 12 }}>No recent activity within 30 mi.</div>
          )}
        </div>
      </div>

      {/* Footer */}
      <div style={{ display: 'flex', alignItems: 'center', gap: 8, padding: '9px 16px', borderTop: `1px solid ${CC.divider}`, flexWrap: 'wrap' }}>
        <span style={{ display: 'inline-flex', alignItems: 'center', gap: 5 }}>
          {status === 'live' && <CCBlinkDot color={CC.good} size={6} />}
          <CCMono size={9} weight={700} color={status === 'live' ? CC.good : status === 'error' ? CC.dangerFg : CC.muted} style={{ letterSpacing: '.08em' }}>
            {status === 'live' ? 'LIVE' : status === 'error' ? '✗ FEED DOWN' : '● …'}
          </CCMono>
        </span>
        <span style={{ fontSize: 10, color: CC.muted }}>
          GOES-East GLM satellite · total lightning (in-cloud + cloud-to-ground) · updates every 30 s
        </span>
        {data && typeof data.data_age_s === 'number' && data.data_age_s < 600 && (
          <CCMono size={9} color={CC.muted}>sat {data.data_age_s}s</CCMono>
        )}
        <CCButton variant="tinted" size="sm" onClick={locating ? undefined : requestLocation} disabled={locating}
          style={{ marginLeft: 'auto', padding: '6px 12px', fontSize: 10.5 }}>
          {locating ? 'Locating…' : '📍 Update location'}
        </CCButton>
      </div>
      {geoErr && <div style={{ fontSize: 11, color: CC.dangerFg, padding: '0 16px 10px' }}>{geoErr}</div>}
    </CCGlass>
  );
}

Object.assign(window, { LightningCard });
