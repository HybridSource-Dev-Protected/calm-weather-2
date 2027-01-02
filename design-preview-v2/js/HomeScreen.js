// HomeScreen.js — home/dashboard screen (Command Center restyle)
//
// Composition (desktop): featured-alert hero | 400px radar scope | 160px
// ingredients rail, a full-width lightning card, and a 4-card stat strip
// pinned to the bottom. Mobile: single scrollable column above the fixed
// 76px tab bar. All data/state/handlers are unchanged from the previous
// layout — this is a restyle + relayout.

function HomeScreen({ T, tk, setScreen, setSelected, livePredictions = [], liveAlerts = [], liveDataSource = 'mock', indicesCache = {}, userPos = null, scanMeta = {} }) {
  const isMobile = useIsMobile();
  const accent = T.accent;
  const sevColor = s => ({ extreme: '#1d4ed8', high: accent, moderate: '#d97a3a', low: '#b5912a', warning: '#C4463B', watch: '#d97a3a', svr: '#c9a84a', flood: '#6f9bd3' }[s] || accent);
  const sevLabel = s => ({ extreme: 'EXTREME', high: 'HIGH', moderate: 'MODERATE', low: 'LOW', warning: 'WARNING', watch: 'WATCH', svr: 'SVR', flood: 'FLOOD' }[s] || (s || '—').toUpperCase());
  const [liveStats, setLiveStats] = React.useState(null);
  const [heroIdx, setHeroIdx] = React.useState(0);
  const [homeSort, setHomeSort] = React.useState('severity');
  const heroTouch = React.useRef({ x: 0, y: 0, active: false });

  // Viewport width bucket for the desktop composition (the scope shrinks and
  // the display type scales down below 1280 so the three columns still fit).
  const [wide, setWide] = React.useState(() => window.innerWidth >= 1280);
  React.useEffect(() => {
    const fn = () => setWide(window.innerWidth >= 1280);
    window.addEventListener('resize', fn);
    return () => window.removeEventListener('resize', fn);
  }, []);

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

  const alertSevColor = s => ({ warning: '#C4463B', svr: '#c9a84a', watch: '#d97a3a', flood: '#6f9bd3' }[s] || accent);
  const predSevColor  = s => ({ extreme: '#1d4ed8', high: accent, moderate: '#d97a3a', low: '#b5912a' }[s] || T.muted);
  const predSevLabel  = s => (s || 'LOW').toUpperCase();

  const topPreds = [...livePredictions].filter(p => p.is_ml_prediction !== false).sort((a, b) => (b.conf || 0) - (a.conf || 0)).slice(0, 4);
  // Featured item: highest-tier active NWS alert → top CALM estimate → all clear.
  const heroPred = !heroAlert ? (topPreds[0] || null) : null;
  const featuredId = heroAlert ? heroAlert.id : heroPred ? heroPred.id : null;

  const heroIndices = featuredId != null ? (indicesCache[featuredId] || null) : null;
  const pick = (...vals) => { for (const v of vals) { if (v != null) return v; } return null; };
  const cape  = heroIndices ? pick(heroIndices.cape_j_kg, heroIndices.cape) : heroPred ? pick(heroPred.cape) : null;
  const srh   = heroIndices ? pick(heroIndices.srh_01_km_m2_s2, heroIndices.srh_01km, heroIndices.srh_01_km) : heroPred ? pick(heroPred.srh_01km, heroPred.helicity) : null;
  const stp   = heroIndices ? pick(heroIndices.significant_tornado, heroIndices.stp) : heroPred ? pick(heroPred.stp) : null;
  const scp   = heroIndices ? pick(heroIndices.supercell_composite, heroIndices.scp) : heroPred ? pick(heroPred.scp) : null;
  const shear = heroIndices ? pick(heroIndices.wind_shear_knots, heroIndices.wind_shear) : null;
  const ingredientsLive = !!heroIndices;

  const warningCount = liveAlerts.filter(a => ['warning', 'svr'].includes(a.sev)).length;
  const watchCount   = liveAlerts.filter(a => ['watch', 'flood'].includes(a.sev)).length;
  const alertTotal   = liveAlerts.length;
  const estimatesOffline = !!(scanMeta && scanMeta.estimates_offline);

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
    { k: 'Active alerts',  short: 'Active alerts',  v: alertTotal > 0 ? String(alertTotal) : '0', color: alertTotal > 0 ? CC.danger : CC.fg, sub: alertTotal > 0 ? [warningCount > 0 && `${warningCount} warning${warningCount !== 1 ? 's' : ''}`, watchCount > 0 && `${watchCount} watch${watchCount !== 1 ? 'es' : ''}`].filter(Boolean).join(', ') || `${alertTotal} active` : 'No active NWS alerts' },
    { k: 'Detection rate', short: 'Detection rate', v: detectionRate, color: CC.good, sub: `${spcTotal} SPC reports` },
    { k: 'Avg lead time',  short: 'Avg lead',       v: leadTime,      color: CC.good, sub: `${nwsTotal} NWS warnings` },
    { k: 'Risk estimates', short: 'Estimates',      v: livePredictions.length > 0 ? String(livePredictions.length) : '—', color: CC.fg, sub: 'current session' },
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

  // ── Last scan clock ────────────────────────────────────────────────────────
  // The server's scan interval is not published, so a genuine "next scan"
  // countdown can't be derived; this shows when the last sweep actually
  // finished instead.
  //
  // It reads scanMeta first. Deriving it from livePredictions alone left the
  // scope reading "NO SCAN DATA" on any quiet day: CALM completes a scan and
  // finds nothing, livePredictions is empty, and the readout went blank even
  // though a scan had just run. scanMeta.scan.last_complete_at_utc is set by
  // every completed sweep whether or not it produced predictions.
  const parseClock = s => {
    const m = /(\d{1,2}):(\d{2})\s*(AM|PM)/i.exec(String(s || ''));
    if (!m) return null;
    let h = parseInt(m[1], 10) % 12; if (m[3].toUpperCase() === 'PM') h += 12;
    return { mins: h * 60 + parseInt(m[2], 10), hm: `${m[1]}:${m[2]}`, ap: m[3].toUpperCase() };
  };
  const clockFromUtc = iso => {
    if (!iso) return null;
    const d = new Date(iso);
    if (isNaN(d.getTime())) return null;
    const parts = d.toLocaleTimeString('en-US', { hour: 'numeric', minute: '2-digit' }).split(' ');
    return { mins: d.getHours() * 60 + d.getMinutes(), hm: parts[0], ap: (parts[1] || '').toUpperCase() };
  };
  const scanning = !!(scanMeta && (scanMeta.scan_in_progress || scanMeta.partial_available));
  const lastScan =
    clockFromUtc((scanMeta && scanMeta.scan && scanMeta.scan.last_complete_at_utc) || (scanMeta && scanMeta.cache_time))
    || livePredictions.reduce((best, p) => {
      const c = parseClock(p.time);
      return c && (!best || c.mins > best.mins) ? c : best;
    }, null);

  // ── Scope dots from live predictions ───────────────────────────────────────
  const scopeDots = (() => {
    const pts = livePredictions.filter(p => p.is_ml_prediction !== false && typeof p.lat === 'number' && typeof p.lon === 'number');
    if (!pts.length) return [];
    const cLat = userPos ? userPos.lat : pts.reduce((s, p) => s + p.lat, 0) / pts.length;
    const cLon = userPos ? userPos.lon : pts.reduce((s, p) => s + p.lon, 0) / pts.length;
    const k = Math.cos(cLat * Math.PI / 180);
    const rel = pts.map(p => ({ p, dx: (p.lon - cLon) * k, dy: p.lat - cLat }));
    const rmax = Math.max(1e-6, ...rel.map(r => Math.hypot(r.dx, r.dy)));
    const R = 0.42; // keep every dot inside the outer ring
    return rel.map(({ p, dx, dy }, i) => {
      const tier = ccTier(p.sev);
      return {
        x: 0.5 + (dx / rmax) * R, y: 0.5 - (dy / rmax) * R, sev: p.sev,
        ring: tier === 'extreme' || tier === 'high', delay: (i % 3) * 0.6, ringSpeed: tier === 'extreme' ? 2 : 2.4,
        title: `${predSevLabel(p.sev)} · ${p.where || 'Unknown location'}${p.time ? ' · ' + p.time : ''}`,
        onClick: () => { setSelected(p.id); setScreen('detail'); },
      };
    });
  })();

  // ── Hero copy ──────────────────────────────────────────────────────────────
  const heroWhere = heroAlert ? truncateWhere(heroAlert.where, isMobile ? 1 : 3) : null;
  const hero = heroAlert ? {
    tone: ['warning', 'svr'].includes(heroAlert.sev) ? 'red' : 'amber',
    pill: `${heroAlert.label || sevLabel(heroAlert.sev)} · ${heroWhere.short}`,
    pillTitle: heroWhere.full,
    line1: heroAlert.label || 'Active severe weather event',
    line2: truncateWhere(heroAlert.where, 2).short,
    body: [heroAlert.body || 'Active severe weather event.',
           heroAlert.calm_flagged && `CALM flagged this area ${heroAlert.calm_flagged.minutes} minutes before the warning.`,
           heroAlert.expires && `Expires ${heroAlert.expires}.`].filter(Boolean).join(' '),
    secondary: { label: 'View detail', go: () => { setSelected(heroAlert.id); setScreen('detail'); } },
  } : heroPred ? {
    tone: ['extreme', 'high'].includes(heroPred.sev) ? 'red' : 'amber',
    pill: `${predSevLabel(heroPred.sev)} risk estimate · ${truncateWhere(heroPred.where, isMobile ? 1 : 3).short}`,
    pillTitle: heroPred.where || '',
    line1: `${predSevLabel(heroPred.sev).charAt(0)}${predSevLabel(heroPred.sev).slice(1).toLowerCase()} tornado risk`,
    line2: heroPred.where || 'Unknown location',
    body: `${heroPred.label || 'CALM risk estimate'}${heroPred.time ? ` · issued ${heroPred.time}` : ''}. No official NWS tornado warning is active right now.`,
    secondary: { label: 'View detail', go: () => { setSelected(heroPred.id); setScreen('detail'); } },
  } : {
    tone: 'green',
    pill: liveDataSource === 'live' ? 'No active warnings' : 'Monitoring',
    pillTitle: '',
    line1: estimatesOffline ? 'No active NWS warnings.' : liveDataSource === 'live' ? 'All clear across CONUS.' : 'CALM is monitoring',
    line2: estimatesOffline ? 'CALM estimates are offline.' : liveDataSource === 'live' ? 'CALM is still watching.' : 'the atmosphere in real time.',
    body: estimatesOffline
      ? 'CALM is not producing its own tornado risk estimates right now, so a quiet screen does not mean low risk. Rely on NWS alerts and local officials.'
      : 'Risk estimates run every 10 minutes using HRRR weather data (CAPE, SRH, wind shear), radar rotation and an AI that reads radar images.',
    secondary: { label: 'View alerts', go: () => setScreen('alerts') },
  };

  const gradientText = {
    background: 'linear-gradient(90deg,#60a5fa,#3b82f6 40%,#f97316)', backgroundSize: '200% auto',
    WebkitBackgroundClip: 'text', backgroundClip: 'text', color: 'transparent', animation: 'shimmer 6s linear infinite',
  };

  const ingredientRows = [
    { k: 'CAPE',      v: cape,  u: 'J/kg',  max: 5000, color: CC.accent },
    { k: '0–1km SRH', v: srh,   u: 'm²/s²', max: 300,  color: CC.accent },
    { k: 'STP',       v: stp,   u: '',      max: 10,   color: CC.accent },
    { k: 'SCP',       v: scp,   u: '',      max: 20,   color: CC.accent },
    { k: 'Shear',     v: shear, u: 'kt',    max: 80,   color: CC.text2 },
  ];

  // ── Shared pieces ──────────────────────────────────────────────────────────
  const alertNav = sortedAlerts.length > 1 ? (
    <div style={{ display: 'flex', alignItems: 'center', gap: 8, flexWrap: 'nowrap', whiteSpace: 'nowrap' }}>
      <span onClick={() => setHeroIdx(i => Math.max(0, i - 1))} style={{ cursor: clampedIdx > 0 ? 'pointer' : 'default', color: clampedIdx > 0 ? CC.fg : CC.border2, fontSize: 18, lineHeight: 1, userSelect: 'none' }}>‹</span>
      <CCMono size={11} color={CC.text2} style={{ minWidth: 30, textAlign: 'center' }}>{clampedIdx + 1}/{sortedAlerts.length}</CCMono>
      <span onClick={() => setHeroIdx(i => Math.min(sortedAlerts.length - 1, i + 1))} style={{ cursor: clampedIdx < sortedAlerts.length - 1 ? 'pointer' : 'default', color: clampedIdx < sortedAlerts.length - 1 ? CC.fg : CC.border2, fontSize: 18, lineHeight: 1, userSelect: 'none' }}>›</span>
      {!isMobile && ['severity', 'latest'].map(mode => (
        <CCFilterPill key={mode} on={homeSort === mode} onClick={() => setHomeSort(mode)} style={{ padding: '4px 9px', fontSize: 10, textTransform: 'capitalize' }}>{mode}</CCFilterPill>
      ))}
    </div>
  ) : null;

  // One line, always. The pill's text is the event plus the affected areas, which
  // ranges from about twenty to eighty characters across alerts. Wrapping made
  // its height change as you paged, which moved the pager and the headline with
  // it. The full string stays available through the title tooltip.
  const heroPill = (size = 11, pad = '6px 14px') => (
    <CCStatusPill tone={hero.tone} size={size} title={hero.pillTitle}
      style={{ letterSpacing: '.14em', textTransform: 'uppercase', padding: pad, border: `1px solid ${ccAlpha(hero.tone === 'green' ? CC.good : hero.tone === 'amber' ? CC.warn : CC.danger, .45)}`, maxWidth: '100%', minWidth: 0, whiteSpace: 'nowrap', lineHeight: 1.35 }}>
      <span style={{ minWidth: 0, overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>{hero.pill}</span>
    </CCStatusPill>
  );

  const scopeCentre = (big = 52, small = 11) => (
    <div>
      {lastScan ? (
        <div style={{ fontFamily: CC.mono, fontWeight: 700, letterSpacing: '-.03em', lineHeight: 1, color: CC.fg }}>
          <span style={{ fontSize: big }}>{lastScan.hm}</span>
          <span style={{ fontSize: Math.round(big * 0.3), marginLeft: 4, color: CC.text2 }}>{lastScan.ap}</span>
        </div>
      ) : (
        <div style={{ fontFamily: CC.mono, fontWeight: 700, fontSize: big, letterSpacing: '-.03em', lineHeight: 1, color: CC.muted }}>—</div>
      )}
      <div style={{ fontSize: small, letterSpacing: '.18em', textTransform: 'uppercase', color: scanning ? CC.warn : CC.muted, marginTop: 4, display: 'inline-flex', alignItems: 'center', gap: 6 }}>
        {scanning && <CCBlinkDot color={CC.warn} size={5} />}
        {scanning ? 'scanning now' : lastScan ? 'last scan' : liveDataSource === 'live' ? 'no scan data' : 'awaiting scan'}
      </div>
      {scanning && lastScan && (
        <div style={{ fontSize: Math.round(small * 0.95), color: CC.muted, marginTop: 3, fontFamily: CC.mono }}>
          last complete {lastScan.hm} {lastScan.ap}
        </div>
      )}
      {!isMobile && !heroAlert && !heroPred && liveDataSource === 'live' && <div style={{ marginTop: 8 }}><CCLiveTag /></div>}
    </div>
  );

  const ingredientsRail = (
    <div style={{ width: 160, display: 'flex', flexDirection: 'column', gap: 10, animation: 'rise .9s .3s ease-out both' }}>
      <CCEyebrow spacing=".16em">Storm ingredients {ingredientsLive
        ? <span style={{ color: CC.accent }}>● live</span>
        : <span style={{ color: CC.muted, fontWeight: 500, textTransform: 'none', letterSpacing: 0 }}>{featuredId != null ? '· prefetching…' : ''}</span>}</CCEyebrow>
      {ingredientRows.map((row, i) => {
        const pct = row.v != null ? Math.min(100, (row.v / row.max) * 100) : 0;
        const hi  = pct > 70;
        return (
          <div key={row.k}>
            <div style={{ display: 'flex', justifyContent: 'space-between', fontSize: 11, color: CC.text2, gap: 8 }}>
              <span>{row.k}</span>
              <CCMono size={11} color={row.v != null ? (hi ? CC.accent2 : CC.fg) : CC.muted} style={{ whiteSpace: 'nowrap' }}>
                {row.v != null ? `${fmt(row.v)}${row.u ? ' ' + row.u : ''}` : '—'}
              </CCMono>
            </div>
            <CCBar pct={pct} color={row.color} delay={0.4 + i * 0.1} style={{ marginTop: 4 }} />
          </div>
        );
      })}
    </div>
  );

  const disclaimer = (
    <div style={{ fontSize: 11, color: CC.muted, lineHeight: 1.5 }}>
      <span style={{ color: CC.warn }}>⚠</span> CALM is an experimental tool — <b style={{ color: CC.text2 }}>not an official warning service</b>. For emergencies, always follow NWS warnings and local emergency management.
    </div>
  );

  const heroTouchHandlers = {
    onTouchStart: (e) => {
      if (!isMobile || sortedAlerts.length < 2) return;
      const t = e.touches[0];
      heroTouch.current = { x: t.clientX, y: t.clientY, active: true };
    },
    onTouchMove: (e) => {
      if (!heroTouch.current.active) return;
      const t = e.touches[0];
      const dx = t.clientX - heroTouch.current.x;
      const dy = t.clientY - heroTouch.current.y;
      if (Math.abs(dy) > Math.abs(dx) && Math.abs(dy) > 12) {
        heroTouch.current.active = false;
      }
    },
    onTouchEnd: (e) => {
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
    },
  };

  // ── Mobile ─────────────────────────────────────────────────────────────────
  if (isMobile) {
    const now = new Date();
    const clock = now.toLocaleTimeString([], { hour: 'numeric', minute: '2-digit' });
    return (
      <div style={{ position: 'absolute', inset: 0, background: CC.bg, overflow: 'auto', fontFamily: CC.sans, color: CC.fg, WebkitOverflowScrolling: 'touch' }}>
        <CCBackdrop glows={[{ x: '50%', y: '30%', w: '80%', h: '40%', color: 'rgba(59,130,246,.2)' }]} style={{ position: 'fixed' }} />
        <div style={{ position: 'relative', padding: `${CC.topbarTop + 48 + 14}px 20px ${CC.tabbarH + 16}px`, display: 'flex', flexDirection: 'column', gap: 12 }}>

          {/* logo row */}
          <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center' }}>
            <div style={{ display: 'flex', alignItems: 'center', gap: 10 }}>
              <div style={{ width: 30, height: 30, borderRadius: '50%', background: ccAlpha(CC.accent, .15), border: `1px solid ${ccAlpha(CC.accent, .45)}`, boxShadow: '0 0 14px rgba(59,130,246,.45)', display: 'grid', placeItems: 'center' }}>
                <div style={{ width: 9, height: 9, borderRadius: '50%', background: CC.accent }} />
              </div>
              <b style={{ letterSpacing: '.2em', fontSize: 13 }}>CALM</b>
            </div>
            <CCLiveTag tone={liveDataSource === 'live' ? 'good' : 'warn'} style={{ padding: '3px 8px' }}>
              {liveDataSource === 'live' ? 'LIVE' : liveDataSource === 'loading' ? 'CONNECTING' : 'DEMO'} · <span style={{ fontFamily: CC.mono }}>{clock}</span>
            </CCLiveTag>
          </div>

          {/* hero */}
          <div {...heroTouchHandlers} style={{ display: 'flex', flexDirection: 'column', gap: 12, touchAction: sortedAlerts.length > 1 ? 'pan-y' : undefined }}>
            <div style={{ display: 'flex', flexDirection: 'column', alignItems: 'flex-start', gap: 8 }}>
              <div style={{ display: 'flex', alignItems: 'center', maxWidth: '100%', minWidth: 0, height: 28 }}>
                {heroPill(10, '6px 12px')}
              </div>
              {alertNav && <div style={{ height: 22, display: 'flex', alignItems: 'center' }}>{alertNav}</div>}
            </div>
            <div style={{ fontSize: 30, fontWeight: 700, lineHeight: 1.05, letterSpacing: '-.02em', animation: 'rise .8s both', overflowWrap: 'break-word' }}>
              {hero.line1} <span style={gradientText}>{hero.line2}</span>
            </div>
            <p style={{ margin: 0, fontSize: 14, lineHeight: 1.5, color: CC.text2, overflowWrap: 'break-word' }}>{hero.body}</p>
            {heroAlert && heroAlert.calm_flagged && (
              <CCTintChip style={{ alignSelf: 'flex-start', fontFamily: CC.mono }} title={`CALM had a ${heroAlert.calm_flagged.tier} risk estimate ${heroAlert.calm_flagged.dist_mi} mi from this area ${heroAlert.calm_flagged.minutes} minutes before the warning`}>
                ⚡ CALM +{heroAlert.calm_flagged.minutes}m early
              </CCTintChip>
            )}
            {sortedAlerts.length > 1 && (
              sortedAlerts.length <= 8 ? (
                <div style={{ display: 'flex', gap: 6, alignItems: 'center' }}>
                  {sortedAlerts.map((_, i) => (
                    <span key={i} onClick={() => setHeroIdx(i)} style={{ width: i === clampedIdx ? 18 : 6, height: 6, borderRadius: 3, background: i === clampedIdx ? alertSevColor(heroAlert.sev) : CC.divider, cursor: 'pointer', transition: 'width 0.2s, background 0.2s' }} />
                  ))}
                  <span style={{ fontSize: 10, color: CC.muted, marginLeft: 8, letterSpacing: '.04em', textTransform: 'uppercase' }}>Swipe ↔</span>
                </div>
              ) : (
                // One dot per alert stops scaling fast: an active day (46
                // alerts) rendered ~600px of unwrappable dots. Beyond 8, a
                // slim progress bar + counter replaces them.
                <div style={{ display: 'flex', gap: 10, alignItems: 'center' }}>
                  <div style={{ flex: 1, height: 3, background: CC.divider, borderRadius: 2, overflow: 'hidden' }}>
                    <div style={{ width: `${((clampedIdx + 1) / sortedAlerts.length) * 100}%`, height: '100%', background: alertSevColor(heroAlert.sev), borderRadius: 2, transition: 'width 0.2s' }} />
                  </div>
                  <CCMono size={10} color={CC.muted} style={{ letterSpacing: '.04em', textTransform: 'uppercase', flexShrink: 0 }}>{clampedIdx + 1}/{sortedAlerts.length} · Swipe ↔</CCMono>
                </div>
              )
            )}
          </div>

          <CCButton variant="primary" size="lg" onClick={() => setScreen('map')} style={{ width: '100%', borderRadius: 12 }}>Open live map →</CCButton>
          <CCButton variant="secondary" size="md" onClick={hero.secondary.go} style={{ width: '100%' }}>{hero.secondary.label}</CCButton>

          {/* scope */}
          <div style={{ display: 'grid', placeItems: 'center', animation: 'fade 1.2s ease-out both' }}>
            <CCScope size={150} dots={scopeDots}>
              {scopeCentre(32, 10)}
            </CCScope>
          </div>

          {/* 2×2 stats */}
          <div style={{ display: 'grid', gridTemplateColumns: '1fr 1fr', gap: 10, animation: 'rise 1s .3s ease-out both' }}>
            {statStrip.map(s => (
              <CCStatCard key={s.k} label={s.short} value={s.v} color={s.color} valueSize={26} padding={14} onClick={s.k === 'Active alerts' ? () => setScreen('alerts') : s.k === 'Risk estimates' ? () => setScreen('map') : () => setScreen('stats')} />
            ))}
          </div>

          {/* lightning */}
          <div style={{ display: 'flex', flexDirection: 'column', gap: 8, marginTop: 4 }}>
            <div style={{ display: 'flex', alignItems: 'baseline', justifyContent: 'space-between', gap: 10 }}>
              <CCEyebrow>Lightning near you</CCEyebrow>
              <span onClick={() => setScreen('map')} style={{ fontSize: 12, fontWeight: 600, color: CC.accentFg, cursor: 'pointer' }}>On map →</span>
            </div>
            <LightningCard T={T} tk={tk} userPos={userPos} />
          </div>

          {disclaimer}
        </div>
      </div>
    );
  }

  // ── Desktop ────────────────────────────────────────────────────────────────
  const scopeSize = wide ? 400 : 300;
  const gutter = wide ? 72 : 40;
  return (
    <div style={{ position: 'absolute', inset: 0, background: CC.bg, overflow: 'auto', fontFamily: CC.sans, color: CC.fg }}>
      <CCBackdrop
        glows={[{ x: '72%', y: '55%', w: '60%', h: '50%', color: 'rgba(59,130,246,.22)' }, { x: '15%', y: '20%', w: '40%', h: '40%', color: 'rgba(29,78,216,.16)' }]}
        grid gridMask="radial-gradient(ellipse at 72% 55%, #000 25%, transparent 75%)" style={{ position: 'fixed' }} />

      <div style={{ position: 'relative', minHeight: '100%', boxSizing: 'border-box', display: 'flex', flexDirection: 'column', gap: 24, padding: `${CC.topbarTop + CC.topbarH + 24}px ${gutter}px 32px` }}>

        {/* hero | scope | ingredients */}
        <div style={{ flex: 1, display: 'grid', gridTemplateColumns: `minmax(0, 1fr) ${scopeSize}px 160px`, columnGap: wide ? 28 : 20, alignItems: 'start' }}>

          <div {...heroTouchHandlers} style={{ maxWidth: 700, minWidth: 0, animation: 'rise .8s ease-out both' }}>
            {/* Two fixed rows rather than one wrapping row. Sharing a wrapping
                row, the pager jumped to a second line whenever the pill text was
                long or the "flagged early" chip appeared, so it moved as you
                paged between alerts. Both rows reserve their height. */}
            <div style={{ display: 'flex', flexDirection: 'column', alignItems: 'flex-start', gap: 10 }}>
              <div style={{ display: 'flex', alignItems: 'center', gap: 14, maxWidth: '100%', minWidth: 0, height: 30 }}>
                {heroPill()}
                {heroAlert && heroAlert.calm_flagged && (
                  <CCTintChip style={{ fontFamily: CC.mono, fontSize: 10, flexShrink: 0 }} title={`CALM had a ${heroAlert.calm_flagged.tier} risk estimate ${heroAlert.calm_flagged.dist_mi} mi from this area ${heroAlert.calm_flagged.minutes} minutes before the warning`}>
                    ⚡ CALM +{heroAlert.calm_flagged.minutes}m early
                  </CCTintChip>
                )}
              </div>
              <div style={{ height: 23, display: 'flex', alignItems: 'center' }}>{alertNav}</div>
            </div>
            <h1 style={{ margin: '18px 0 14px', fontSize: wide ? 54 : 40, lineHeight: 1.02, fontWeight: 700, letterSpacing: '-.02em', overflowWrap: 'break-word' }}>
              {hero.line1}<br />
              <span style={gradientText}>{hero.line2}</span>
            </h1>
            <p style={{ margin: '0 0 22px', fontSize: 16, lineHeight: 1.5, color: CC.text2, maxWidth: 520, overflowWrap: 'break-word' }}>{hero.body}</p>
            <div style={{ display: 'flex', gap: 12, flexWrap: 'wrap' }}>
              <CCButton variant="primary" size="lg" onClick={() => setScreen('map')}>Open live map →</CCButton>
              <CCButton variant="secondary" size="lg" onClick={hero.secondary.go}>{hero.secondary.label}</CCButton>
            </div>
          </div>

          <div style={{ animation: 'fade 1.2s ease-out both', marginTop: -8 }}>
            <CCScope size={scopeSize} dots={scopeDots}>
              {scopeCentre(wide ? 52 : 40)}
            </CCScope>
            {scopeDots.length > 0 && (
              <div style={{ textAlign: 'center', marginTop: 10, fontSize: 10, letterSpacing: '.12em', textTransform: 'uppercase', color: CC.muted }}>
                {scopeDots.length} risk estimate{scopeDots.length !== 1 ? 's' : ''} · {userPos ? 'around you' : 'relative positions'}
              </div>
            )}
          </div>

          <div style={{ marginTop: 8 }}>{ingredientsRail}</div>
        </div>

        {/* lightning */}
        <div style={{ animation: 'rise .9s .2s ease-out both' }}>
          <div style={{ display: 'flex', alignItems: 'baseline', justifyContent: 'space-between', gap: 16, marginBottom: 8 }}>
            <CCEyebrow>Lightning near you <span style={{ color: CC.muted, fontWeight: 500, textTransform: 'none', letterSpacing: 0 }}>· GOES-East GLM, total lightning incl. in-cloud</span></CCEyebrow>
            <span onClick={() => setScreen('map')} style={{ fontSize: 12, fontWeight: 600, color: CC.accentFg, cursor: 'pointer' }}>See strikes on map →</span>
          </div>
          <LightningCard T={T} tk={tk} userPos={userPos} />
        </div>

        {/* stat strip */}
        <div style={{ display: 'grid', gridTemplateColumns: 'repeat(4, 1fr)', gap: 14, animation: 'rise 1s .3s ease-out both' }}>
          {statStrip.map(s => (
            <CCStatCard key={s.k} label={s.k} value={s.v} foot={s.sub} color={s.color}
              onClick={s.k === 'Active alerts' ? () => setScreen('alerts') : s.k === 'Risk estimates' ? () => setScreen('map') : () => setScreen('stats')} />
          ))}
        </div>

        {disclaimer}
      </div>
    </div>
  );
}
Object.assign(window, { HomeScreen });
