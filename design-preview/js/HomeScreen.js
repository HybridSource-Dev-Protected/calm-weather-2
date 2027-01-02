// HomeScreen.js — home/dashboard screen

function HomeScreen({ T, tk, setScreen, setSelected, livePredictions = [], liveAlerts = [], liveDataSource = 'mock', indicesCache = {}, userPos = null }) {
  const isMobile = useIsMobile();
  const accent = T.accent;
  const sevColor = s => ({ extreme: '#1d4ed8', high: accent, moderate: '#d97a3a', low: '#b5912a', warning: '#C4463B', watch: '#d97a3a', svr: '#c9a84a', flood: '#6f9bd3' }[s] || accent);
  const sevLabel = s => ({ extreme: 'EXTREME', high: 'HIGH', moderate: 'MODERATE', low: 'LOW', warning: 'WARNING', watch: 'WATCH', svr: 'SVR', flood: 'FLOOD' }[s] || (s || '—').toUpperCase());
  const [liveStats, setLiveStats] = React.useState(null);
  const [heroIdx, setHeroIdx] = React.useState(0);
  const [homeSort, setHomeSort] = React.useState('severity');
  const heroTouch = React.useRef({ x: 0, y: 0, active: false });

  React.useEffect(() => {
    fetch('/api/preview/data/stats')
      .then(r => r.ok ? r.json() : null)
      .then(d => { if (d) setLiveStats(d); })
      .catch(() => {});
  }, []);

  const alertTime = a => {
    // 'sent' is ISO; 'issued' is a DISPLAY string ("8:55 PM CDT") that
    // Date.parse rejects — guard NaN or one bad field poisons every
    // comparator and sort() silently stops sorting at all.
    const t = Date.parse(a.sent || a.onset || a.issued || '');
    return Number.isFinite(t) ? t : 0;
  };
  const alertScore = a => {
    const s = { warning: 4, svr: 3, watch: 2, flood: 1 }[a.sev] || 0;
    return s * 1e13 + alertTime(a);   // tier first, recency breaks ties
  };
  const sortedAlerts = [...liveAlerts].sort((a, b) =>
    homeSort === 'latest' ? alertTime(b) - alertTime(a) : alertScore(b) - alertScore(a)
  );
  const clampedIdx = Math.min(heroIdx, Math.max(0, sortedAlerts.length - 1));
  const heroAlert = sortedAlerts[clampedIdx] || null;

  const heroIndices = heroAlert ? indicesCache[heroAlert.id] : null;
  const cape  = heroIndices ? (heroIndices.cape_j_kg  ?? heroIndices.cape  ?? null) : null;
  const srh   = heroIndices ? (heroIndices.srh_01_km_m2_s2 ?? heroIndices.srh_01km ?? heroIndices.srh_01_km ?? null) : null;
  const stp   = heroIndices ? (heroIndices.significant_tornado ?? heroIndices.stp ?? null) : null;
  const scp   = heroIndices ? (heroIndices.supercell_composite ?? heroIndices.scp ?? null) : null;
  const shear = heroIndices ? (heroIndices.wind_shear_knots ?? heroIndices.wind_shear ?? null) : null;

  const alertSevColor = s => ({ warning: '#C4463B', svr: '#c9a84a', watch: '#d97a3a', flood: '#6f9bd3' }[s] || accent);
  const predSevColor  = s => ({ extreme: '#1d4ed8', high: accent, moderate: '#d97a3a', low: '#b5912a' }[s] || T.muted);
  const predSevLabel  = s => (s || 'LOW').toUpperCase();

  const topPreds = [...livePredictions].filter(p => p.is_ml_prediction !== false).sort((a, b) => (b.conf || 0) - (a.conf || 0)).slice(0, 4);

  const warningCount = liveAlerts.filter(a => ['warning', 'svr'].includes(a.sev)).length;
  const watchCount   = liveAlerts.filter(a => ['watch', 'flood'].includes(a.sev)).length;
  const alertTotal   = liveAlerts.length;

  const spcStats = liveStats ? liveStats.spc.stats : [];
  const nwsStats = liveStats ? liveStats.nws.stats : [];
  const getStat  = (arr, key) => (arr.find(s => s.k === key) || {}).v || '—';
  const detectionRate = getStat(spcStats, 'Detection rate');
  const coverageRate  = getStat(spcStats, 'Coverage rate');
  // Backend publishes this stat as 'Prediction rate' (preview_bp nws.stats);
  // 'Risk estimate rate' was a frontend-only rename during the hide-the-%
  // sweep and never matched — accept both so the card can't blank again.
  const predRate      = getStat(nwsStats, 'Prediction rate') !== '—'
    ? getStat(nwsStats, 'Prediction rate')
    : getStat(nwsStats, 'Risk estimate rate');
  const leadTime      = getStat(nwsStats, 'Avg lead time vs NWS');
  const spcTotal      = liveStats ? liveStats.spc.total : 0;
  const nwsTotal      = liveStats ? liveStats.nws.total : 0;

  const statStrip = [
    { k: 'Active alerts',     v: alertTotal > 0 ? String(alertTotal) : '0', hl: alertTotal > 0 ? 'bad' : 'neutral', sub: alertTotal > 0 ? [warningCount > 0 && `${warningCount} warning${warningCount !== 1 ? 's' : ''}`, watchCount > 0 && `${watchCount} watch${watchCount !== 1 ? 'es' : ''}`].filter(Boolean).join(', ') || `${alertTotal} active` : 'No active NWS alerts' },
    { k: 'Detection rate',    v: detectionRate, hl: 'good', sub: `${spcTotal} SPC reports` },
    { k: 'Avg lead time',     v: leadTime,      hl: 'good', sub: `${nwsTotal} NWS warnings` },
    { k: 'Risk estimates / day', v: livePredictions.length > 0 ? String(livePredictions.length) : '—', hl: 'neutral', sub: 'current session' },
  ];

  const fmt = v => v != null ? (typeof v === 'number' ? v.toFixed(v >= 100 ? 0 : 1) : v) : '—';

  const truncateWhere = (text, max = 3) => {
    if (!text) return { short: '—', full: '' };
    const parts = text.split(';').map(s => s.trim()).filter(Boolean);
    if (parts.length <= max) return { short: parts.join('; '), full: text };
    return {
      short: parts.slice(0, max).join('; ') + ` · +${parts.length - max} more`,
      full:  text,
    };
  };

  const Section = ({ title, sub, action, children, style = {} }) => (
    <div style={{ marginBottom: 36, ...style }}>
      <div style={{ display: 'flex', alignItems: 'baseline', justifyContent: 'space-between', marginBottom: 14, gap: 16, flexWrap: 'wrap' }}>
        <div>
          <div style={{ fontSize: 11, fontWeight: 700, color: T.muted, letterSpacing: 1, textTransform: 'uppercase', marginBottom: 4 }}>{title}</div>
          {sub && <div style={{ fontSize: 13, color: T.mutedStrong }}>{sub}</div>}
        </div>
        {action}
      </div>
      {children}
    </div>
  );

  return (
    <div style={{ position: 'absolute', inset: 0, background: T.bg, overflow: 'auto', fontFamily: tk.typeface, color: T.fg, paddingTop: isMobile ? 68 : 90 }}>
      <div style={{ maxWidth: 1200, margin: '0 auto', padding: isMobile ? '12px 14px 80px' : '24px 32px 60px' }}>

        {/* Hero */}
        <div
          onTouchStart={(e) => {
            if (!isMobile || sortedAlerts.length < 2) return;
            const t = e.touches[0];
            heroTouch.current = { x: t.clientX, y: t.clientY, active: true };
          }}
          onTouchMove={(e) => {
            if (!heroTouch.current.active) return;
            const t = e.touches[0];
            const dx = t.clientX - heroTouch.current.x;
            const dy = t.clientY - heroTouch.current.y;
            if (Math.abs(dy) > Math.abs(dx) && Math.abs(dy) > 12) {
              heroTouch.current.active = false;
            }
          }}
          onTouchEnd={(e) => {
            if (!heroTouch.current.active) return;
            const t = (e.changedTouches && e.changedTouches[0]) || null;
            if (t) {
              const dx = t.clientX - heroTouch.current.x;
              if (Math.abs(dx) >= 40) {
                if (dx < 0) setHeroIdx(i => Math.min(sortedAlerts.length - 1, i + 1));
                else        setHeroIdx(i => Math.max(0, i - 1));
              }
            }
            heroTouch.current.active = false;
          }}
          style={{ background: T.card, border: `1px solid ${T.divider}`, borderRadius: 16, padding: 0, overflow: 'hidden', marginBottom: 28, display: 'grid', gridTemplateColumns: isMobile ? 'minmax(0, 1fr)' : 'minmax(0, 1.9fr) minmax(0, 1fr)', touchAction: isMobile && sortedAlerts.length > 1 ? 'pan-y' : undefined }}>

          {/* LEFT — active hero alert */}
          <div style={{ padding: isMobile ? '18px 16px' : '28px 32px', display: 'flex', flexDirection: 'column', minWidth: 0 }}>
            {heroAlert ? (
              <>
                <div style={{ display: 'flex', alignItems: 'center', gap: 8, marginBottom: 14, flexWrap: 'wrap' }}>
                  <PulseDot color={alertSevColor(heroAlert.sev)} size={8} />
                  <span style={{ fontSize: 11, fontWeight: 700, color: alertSevColor(heroAlert.sev), letterSpacing: 1, textTransform: 'uppercase' }}>
                    {heroAlert.label}
                  </span>
                  {(() => { const w = truncateWhere(heroAlert.where, 4); return (
                    <span style={{ fontSize: 12, color: T.muted }} title={w.full}>· {w.short}</span>
                  ); })()}
                  {heroAlert.calm_flagged && (
                    <span title={`CALM had a ${heroAlert.calm_flagged.tier} risk estimate ${heroAlert.calm_flagged.dist_mi} mi from this area ${heroAlert.calm_flagged.minutes} minutes before the warning`}
                      style={{ fontSize: 10, fontWeight: 700, padding: '2px 7px', borderRadius: 999,
                      background: 'rgba(59,130,246,0.15)', color: '#3b82f6', letterSpacing: 0.4,
                      fontFamily: '"IBM Plex Mono", monospace', whiteSpace: 'nowrap' }}>
                      ⚡ CALM +{heroAlert.calm_flagged.minutes}m early
                    </span>
                  )}
                  {sortedAlerts.length > 1 && (
                    <div style={{ marginLeft: 'auto', display: 'flex', alignItems: 'center', gap: 6 }}>
                      <span onClick={() => setHeroIdx(i => Math.max(0, i - 1))} style={{ cursor: clampedIdx > 0 ? 'pointer' : 'default', color: clampedIdx > 0 ? T.fg : T.divider, fontSize: 16, lineHeight: 1, userSelect: 'none' }}>‹</span>
                      <span style={{ fontSize: 11, color: T.muted, fontFamily: '"IBM Plex Mono", monospace' }}>{clampedIdx + 1}/{sortedAlerts.length}</span>
                      <span onClick={() => setHeroIdx(i => Math.min(sortedAlerts.length - 1, i + 1))} style={{ cursor: clampedIdx < sortedAlerts.length - 1 ? 'pointer' : 'default', color: clampedIdx < sortedAlerts.length - 1 ? T.fg : T.divider, fontSize: 16, lineHeight: 1, userSelect: 'none' }}>›</span>
                    </div>
                  )}
                </div>
                <div style={{ fontSize: isMobile ? 21 : 26, fontWeight: 500, letterSpacing: -0.6, lineHeight: 1.25, marginBottom: 10, flex: 1, overflowWrap: 'break-word' }}>
                  {heroAlert.body || 'Active severe weather event.'}
                </div>
                {heroAlert.expires && (
                  <div style={{ fontSize: 12, color: T.muted, fontFamily: '"IBM Plex Mono", monospace', marginBottom: 16 }}>
                    Expires {heroAlert.expires}
                  </div>
                )}
                {isMobile && sortedAlerts.length > 1 && (
                  sortedAlerts.length <= 8 ? (
                    <div style={{ display: 'flex', gap: 6, marginBottom: 14, alignItems: 'center' }}>
                      {sortedAlerts.map((_, i) => (
                        <span key={i} onClick={() => setHeroIdx(i)} style={{
                          width: i === clampedIdx ? 18 : 6,
                          height: 6,
                          borderRadius: 3,
                          background: i === clampedIdx ? alertSevColor(heroAlert.sev) : T.divider,
                          cursor: 'pointer',
                          transition: 'width 0.2s, background 0.2s',
                        }} />
                      ))}
                      <span style={{ fontSize: 10, color: T.muted, marginLeft: 8, letterSpacing: 0.4, textTransform: 'uppercase' }}>Swipe ↔</span>
                    </div>
                  ) : (
                    // One dot per alert stops scaling fast: an active day (46
                    // alerts) rendered ~600px of unwrappable dots, blew the
                    // grid column past the viewport and clipped the headline.
                    // Beyond 8, a slim progress bar + counter replaces them.
                    <div style={{ display: 'flex', gap: 10, marginBottom: 14, alignItems: 'center' }}>
                      <div style={{ flex: 1, height: 3, background: T.dividerSoft, borderRadius: 2, overflow: 'hidden' }}>
                        <div style={{ width: `${((clampedIdx + 1) / sortedAlerts.length) * 100}%`, height: '100%', background: alertSevColor(heroAlert.sev), borderRadius: 2, transition: 'width 0.2s' }} />
                      </div>
                      <span style={{ fontSize: 10, color: T.muted, letterSpacing: 0.4, textTransform: 'uppercase', flexShrink: 0, fontFamily: '"IBM Plex Mono", monospace' }}>
                        {clampedIdx + 1}/{sortedAlerts.length} · Swipe ↔
                      </span>
                    </div>
                  )
                )}
              </>
            ) : (
              <>
                <div style={{ display: 'flex', alignItems: 'center', gap: 10, marginBottom: 14 }}>
                  <span style={{ width: 8, height: 8, borderRadius: '50%', background: '#3d8b5e' }} />
                  <span style={{ fontSize: 11, fontWeight: 700, color: '#3d8b5e', letterSpacing: 1, textTransform: 'uppercase' }}>No active warnings</span>
                </div>
                <div style={{ fontSize: 26, fontWeight: 500, letterSpacing: -0.6, lineHeight: 1.25, marginBottom: 10, flex: 1 }}>
                  {liveDataSource === 'live' ? 'No active NWS warnings right now.' : 'CALM is monitoring the atmosphere in real time.'}
                </div>
                <div style={{ fontSize: 14, color: T.mutedStrong, lineHeight: 1.55, marginBottom: 16 }}>
                  Risk estimates run every 10 minutes using HRRR weather data (CAPE, SRH, wind shear), radar rotation and an AI that reads radar images.
                </div>
              </>
            )}
            <div style={{ display: 'flex', gap: 10, marginTop: 'auto' }}>
              <div onClick={() => setScreen('map')} style={{ padding: '11px 18px', background: T.navActiveBg, color: T.navActiveFg, borderRadius: 10, fontSize: 13, fontWeight: 600, cursor: 'pointer' }}>
                Open live map →
              </div>
              {heroAlert && (
                <div onClick={() => { setSelected(heroAlert.id); setScreen('detail'); }} style={{ padding: '11px 18px', border: `1px solid ${T.divider}`, color: T.fg, borderRadius: 10, fontSize: 13, fontWeight: 600, cursor: 'pointer', background: T.card }}>
                  View detail
                </div>
              )}
            </div>
          </div>

          {/* RIGHT — alert carousel + storm ingredients */}
          <div style={{ borderLeft: `1px solid ${T.divider}`, display: isMobile ? 'none' : 'flex', flexDirection: 'column', minHeight: 280 }}>

            <div style={{ flex: sortedAlerts.length ? '0 0 auto' : 1, borderBottom: sortedAlerts.length && heroIndices ? `1px solid ${T.divider}` : 'none', display: 'flex', flexDirection: 'column' }}>
              {sortedAlerts.length > 0 && (
                <div style={{ display: 'flex', alignItems: 'center', gap: 5, padding: '6px 10px 5px', borderBottom: `1px solid ${T.dividerSoft}`, flexShrink: 0 }}>
                  <span style={{ fontSize: 9.5, color: T.muted, textTransform: 'uppercase', letterSpacing: 0.5, marginRight: 2 }}>Sort:</span>
                  {['severity', 'latest'].map(mode => {
                    const active = homeSort === mode;
                    return (
                      <div key={mode} onClick={() => setHomeSort(mode)} style={{
                        padding: '2px 7px', borderRadius: 5,
                        fontSize: 10, fontWeight: 600, cursor: 'pointer',
                        textTransform: 'capitalize',
                        background: active ? T.navActiveBg : 'transparent',
                        color: active ? T.navActiveFg : T.muted,
                        border: active ? '1px solid transparent' : `1px solid ${T.divider}`,
                        transition: 'background 0.15s',
                      }}>{mode}</div>
                    );
                  })}
                  {sortedAlerts.length > 5 && (
                    <span style={{ marginLeft: 'auto', fontSize: 9, color: T.muted, fontFamily: '"IBM Plex Mono", monospace' }}>
                      {sortedAlerts.length} total
                    </span>
                  )}
                </div>
              )}

              <div style={{ overflowY: 'auto', maxHeight: '340px' }}>
              {sortedAlerts.length === 0 ? (
                <div style={{ padding: '32px 24px', textAlign: 'center' }}>
                  <div style={{ fontSize: 11, color: T.muted, fontFamily: '"IBM Plex Mono", monospace', marginBottom: 8 }}>NO ACTIVE ALERTS</div>
                  <div style={{ fontSize: 12, color: T.muted }}>Atmosphere is quiet across CONUS.</div>
                </div>
              ) : sortedAlerts.map((a, i) => {
                const isActive = i === clampedIdx;
                const c = alertSevColor(a.sev);
                const w = truncateWhere(a.where, 3);
                return (
                  <div key={a.id || i} onClick={() => setHeroIdx(i)} title={w.full}
                    style={{ display: 'flex', alignItems: 'center', gap: 9, padding: '7px 12px', cursor: 'pointer', background: isActive ? T.soft : 'transparent', borderBottom: `1px solid ${T.dividerSoft}`, transition: 'background 0.12s' }}>
                    <div style={{ width: 3, height: 24, borderRadius: 2, background: c, flexShrink: 0 }} />
                    <div style={{ flex: 1, minWidth: 0 }}>
                      <div style={{ fontSize: 10, fontWeight: 700, color: c, letterSpacing: 0.4, textTransform: 'uppercase', marginBottom: 1 }}>{a.label || a.sev}</div>
                      <div style={{ fontSize: 11, color: T.fg, fontWeight: isActive ? 600 : 400, overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>{w.short}</div>
                    </div>
                    {isActive && <span style={{ fontSize: 10, color: accent }}>●</span>}
                  </div>
                );
              })}
              </div>
            </div>

            {/* Storm ingredients panel */}
            {heroAlert && (
              <div style={{ flex: 1, padding: '14px 18px' }}>
                <div style={{ display: 'flex', alignItems: 'center', gap: 8, marginBottom: 12 }}>
                  <span style={{ fontSize: 10, fontWeight: 700, color: T.muted, letterSpacing: 0.8, textTransform: 'uppercase' }}>Storm Ingredients</span>
                  {heroIndices
                    ? <span style={{ fontSize: 9, fontWeight: 600, color: accent, fontFamily: '"IBM Plex Mono", monospace' }}>● LIVE</span>
                    : <span style={{ fontSize: 9, color: T.muted, fontFamily: '"IBM Plex Mono", monospace' }}>prefetching…</span>}
                </div>
                {[
                  { k: 'CAPE', v: cape, u: 'J/kg', max: 5000 },
                  { k: '0–1km SRH', v: srh,  u: 'm²/s²', max: 300 },
                  { k: 'STP',  v: stp,  u: '',     max: 10  },
                  { k: 'SCP',  v: scp,  u: '',     max: 20  },
                  { k: 'Shear', v: shear, u: 'kt', max: 80  },
                ].map(row => {
                  const pct = row.v != null ? Math.min(100, (row.v / row.max) * 100) : 0;
                  const hi  = pct > 70;
                  return (
                    <div key={row.k} style={{ marginBottom: 9 }}>
                      <div style={{ display: 'flex', justifyContent: 'space-between', marginBottom: 4 }}>
                        <span style={{ fontSize: 11, color: T.mutedStrong }}>{row.k}</span>
                        <span style={{ fontSize: 11, fontWeight: 600, fontFamily: '"IBM Plex Mono", monospace', color: row.v != null ? (hi ? accent : T.fg) : T.muted }}>
                          {row.v != null ? `${fmt(row.v)}${row.u ? ' ' + row.u : ''}` : '—'}
                        </span>
                      </div>
                      <div style={{ height: 3, background: T.dividerSoft, borderRadius: 2, overflow: 'hidden' }}>
                        <div style={{ width: `${pct}%`, height: '100%', background: hi ? accent : T.mutedStrong, borderRadius: 2, transition: 'width 0.5s ease' }} />
                      </div>
                    </div>
                  );
                })}
              </div>
            )}
          </div>
        </div>

        {/* Stat strip */}
        <div style={{ display: 'grid', gridTemplateColumns: isMobile ? 'repeat(2, 1fr)' : 'repeat(4, 1fr)', gap: 12, marginBottom: 36 }}>
          {statStrip.map(s => {
            const hl = s.hl === 'good' ? '#2e6b4a' : s.hl === 'bad' ? accent : T.fg;
            return (
              <div key={s.k} style={{ background: T.card, border: `1px solid ${T.divider}`, borderRadius: 12, padding: '16px 18px' }}>
                <div style={{ fontSize: 10, fontWeight: 700, color: T.muted, letterSpacing: 0.8, textTransform: 'uppercase', marginBottom: 8 }}>{s.k}</div>
                <div style={{ fontSize: 30, fontWeight: 500, letterSpacing: -0.8, color: hl, fontFamily: '"IBM Plex Mono", ui-monospace, monospace', lineHeight: 1, marginBottom: 6 }}>{s.v}</div>
                <div style={{ fontSize: 11, color: T.muted }}>{s.sub}</div>
              </div>
            );
          })}
        </div>

        {/* Lightning near you */}
        <Section
          title="Lightning near you"
          sub="Live from GOES-East satellite — total lightning, including in-cloud flashes"
          action={<div onClick={() => setScreen('map')} style={{ fontSize: 12, fontWeight: 600, color: accent, cursor: 'pointer' }}>See strikes on map →</div>}>
          <LightningCard T={T} tk={tk} userPos={userPos} />
        </Section>

        {/* Two columns: latest predictions + model snapshot */}
        <div style={{ display: 'grid', gridTemplateColumns: isMobile ? '1fr' : '1.3fr 1fr', gap: 20, marginBottom: 36 }}>
          <Section
            title="Latest risk estimates"
            sub="CALM risk estimates, current session"
            action={<div onClick={() => setScreen('map')} style={{ fontSize: 12, fontWeight: 600, color: accent, cursor: 'pointer' }}>View live map →</div>}
            style={{ marginBottom: 0 }}>
            <div style={{ background: T.card, border: `1px solid ${T.divider}`, borderRadius: 14, overflow: 'hidden' }}>
              {topPreds.length === 0 ? (
                <div style={{ padding: '32px 24px', textAlign: 'center', color: T.muted, fontSize: 13 }}>
                  {liveDataSource === 'live' ? 'No active risk estimates right now.' : 'Loading risk estimates…'}
                </div>
              ) : topPreds.map((p, i) => {
                const isNws = p.is_ml_prediction === false;
                return (
                <div key={p.id || i}
                  onClick={() => { setSelected(p.id); setScreen('detail'); }}
                  style={{ display: 'grid', gridTemplateColumns: isMobile ? '70px 1fr' : '100px 1fr 90px 90px', gap: 14, alignItems: 'center', padding: '14px 18px', cursor: 'pointer', borderTop: i ? `1px solid ${T.dividerSoft}` : 'none' }}>
                  <span style={{ padding: '4px 10px', borderRadius: 999, fontSize: 10, fontWeight: 700, letterSpacing: 0.6, textAlign: 'center', color: sevColor(p.sev), background: `${sevColor(p.sev)}18` }}>
                    {sevLabel(p.sev)}
                  </span>
                  <div>
                    <div style={{ fontSize: 13, fontWeight: 600, color: T.fg }}>{p.where || 'Unknown location'}</div>
                    <div style={{ fontSize: 11, color: T.muted, fontFamily: '"IBM Plex Mono", ui-monospace, monospace' }}>{p.lat ? `${p.lat.toFixed(2)}°N ${Math.abs(p.lon || 0).toFixed(2)}°W` : ''}</div>
                  </div>
                  {!isMobile && (
                    <div style={{ display: 'flex', alignItems: 'center', gap: 6 }}>
                      <span style={{ fontSize: 9, fontWeight: 700, letterSpacing: 0.5, padding: '2px 5px', borderRadius: 4, background: isNws ? 'rgba(196,70,59,0.15)' : 'rgba(59,130,246,0.15)', color: isNws ? '#C4463B' : accent }}>
                        {isNws ? 'NWS' : 'CALM'}
                      </span>
                      <span style={{ fontSize: 12, fontFamily: '"IBM Plex Mono", ui-monospace, monospace', color: T.fg, fontWeight: 600 }}>{p.conf || 0}%</span>
                    </div>
                  )}
                  {!isMobile && (
                    <div style={{ fontSize: 11, color: T.muted, fontFamily: '"IBM Plex Mono", ui-monospace, monospace', textAlign: 'right' }}>
                      {p.time || '—'}
                    </div>
                  )}
                </div>
                );
              })}
            </div>
          </Section>

          <Section
            title="Model snapshot"
            sub="Performance, last 30 days"
            action={<div onClick={() => setScreen('stats')} style={{ fontSize: 12, fontWeight: 600, color: accent, cursor: 'pointer' }}>Full stats →</div>}
            style={{ marginBottom: 0 }}>
            <div style={{ background: T.card, border: `1px solid ${T.divider}`, borderRadius: 14, padding: '20px 22px' }}>
              {[
                { k: 'SPC detection rate (POD)', v: detectionRate, raw: parseFloat(detectionRate) / 100 || 0, tip: 'Out of all confirmed tornadoes in SPC reports, this is the % where a tornado occurred within an area where CALM had previously identified elevated risk. Higher = fewer missed events.' },
                { k: 'SPC coverage rate',        v: coverageRate,  raw: parseFloat(coverageRate) / 100 || 0,  tip: 'Of all CALM risk estimates made, this is the % that fell within an area where SPC later confirmed tornado activity. Higher = fewer false alarms.' },
                { k: 'NWS early-warning rate',   v: predRate,      raw: parseFloat(predRate) / 100 || 0,      tip: 'How often CALM issued a risk estimate before the NWS issued an official tornado warning for the same area. Higher = more lead time for users.' },
              ].map((m, i) => {
                const [tipOpen, setTipOpen] = React.useState(false);
                return (
                <div key={m.k} style={{ marginBottom: i === 2 ? 0 : 18 }}>
                  <div style={{ display: 'flex', justifyContent: 'space-between', marginBottom: 6, alignItems: 'center' }}>
                    <div style={{ display: 'flex', alignItems: 'center', gap: 5, position: 'relative' }}>
                      <span style={{ fontSize: 12, color: T.fg, fontWeight: 500 }}>{m.k}</span>
                      <span
                        onMouseEnter={() => setTipOpen(true)}
                        onMouseLeave={() => setTipOpen(false)}
                        style={{ fontSize: 11, color: T.muted, cursor: 'default', lineHeight: 1, userSelect: 'none' }}>ⓘ</span>
                      {tipOpen && (
                        <div style={{
                          position: 'absolute', bottom: '100%', left: 0, marginBottom: 6,
                          background: T.chromeBg, backdropFilter: 'blur(12px)',
                          border: T.chromeBorder, borderRadius: 10, padding: '10px 13px',
                          fontSize: 12, color: T.fg, lineHeight: 1.55,
                          width: 240, zIndex: 99, boxShadow: T.chromeShadow,
                          pointerEvents: 'none',
                        }}>{m.tip}</div>
                      )}
                    </div>
                    <span style={{ fontSize: 12, fontWeight: 600, fontFamily: '"IBM Plex Mono", ui-monospace, monospace' }}>{m.v}</span>
                  </div>
                  <div style={{ height: 6, background: T.dividerSoft, borderRadius: 3, overflow: 'hidden' }}>
                    <div style={{ width: `${m.raw * 100}%`, height: '100%', background: '#2e6b4a', transition: 'width 0.5s ease' }} />
                  </div>
                </div>
                );
              })}
              <div style={{ marginTop: 18, padding: 14, background: T.soft, borderRadius: 10, fontSize: 12, color: T.mutedStrong, lineHeight: 1.5 }}>
                Validated against <b style={{ color: T.fg }}>{nwsTotal} NWS warnings</b> and <b style={{ color: T.fg }}>{spcTotal} SPC reports</b>.
              </div>
            </div>
          </Section>
        </div>

        {/* Quick links */}
        <Section title="Explore" sub="Different views into the same storm system">
          <div style={{ display: 'grid', gridTemplateColumns: 'repeat(3, 1fr)', gap: 12 }}>
            {[
              { k: 'Live Map',    d: 'Watch active storm risk estimates and NWS alerts in real time.',                           goto: 'map',   cta: 'Open map →' },
              { k: 'Statistics',  d: 'How well does CALM identify tornado risk? See validation against SPC and NWS.',            goto: 'stats', cta: 'View stats →' },
              { k: 'About',       d: 'How CALM scores storms, plus what-if ingredient simulator.',             goto: 'about', cta: 'Learn how it works →' },
            ].map(c => (
              <div key={c.k} onClick={() => setScreen(c.goto)} style={{
                background: T.card, border: `1px solid ${T.divider}`, borderRadius: 12,
                padding: '20px 22px', cursor: 'pointer', display: 'flex', flexDirection: 'column', gap: 10, minHeight: 150,
              }}>
                <div style={{ fontSize: 17, fontWeight: 600, color: T.fg, letterSpacing: -0.2 }}>{c.k}</div>
                <div style={{ fontSize: 13, color: T.mutedStrong, lineHeight: 1.5, flex: 1 }}>{c.d}</div>
                <div style={{ fontSize: 12, fontWeight: 600, color: accent }}>{c.cta}</div>
              </div>
            ))}
          </div>
        </Section>

        {/* Disclaimer */}
        <div style={{
          marginTop: 8, padding: '14px 20px',
          background: tk.theme === 'dark' ? '#1a1a10' : '#f3ead0',
          border: `1px solid ${tk.theme === 'dark' ? '#3a3a1a' : '#e4d6a3'}`,
          borderRadius: 10, fontSize: 12,
          color: tk.theme === 'dark' ? '#b0a060' : '#6a5a1c', lineHeight: 1.5,
        }}>
          <b>⚠</b>  CALM is an experimental tool — <b>not an official warning service</b>. For emergencies, always follow NWS warnings and local emergency management.
        </div>
      </div>
    </div>
  );
}
Object.assign(window, { HomeScreen });
