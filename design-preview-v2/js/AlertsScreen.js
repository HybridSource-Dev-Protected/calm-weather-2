// AlertsScreen.js — alerts list screen (Command Center restyle)
//
// Same data plumbing, filters, near-me geolocation, sorting and selection as
// before; only the presentation changed. Layout follows the "03 Alerts"
// artboard: header row at top 100 / gutters 72, 880px card list, 384px right
// rail (severity donut + near-me radar). Below ~1100px the rail drops under
// the list; on mobile everything is one scrollable column above the tab bar.

function AlertsScreen({ T, tk, setScreen, setSelected, liveAlerts = [], livePredictions = [], scanMeta = {}, userPos: userPosProp = null }) {
  const accent = T.accent;
  const isMobile = useIsMobile();
  const [activeFilter, setActiveFilter] = React.useState('all');
  const [userPos, setUserPos] = React.useState(userPosProp); // {lat, lon}
  const [nearMeError, setNearMeError] = React.useState(false);
  const [narrow, setNarrow] = React.useState(() => window.innerWidth < 1100);
  React.useEffect(() => {
    const fn = () => setNarrow(window.innerWidth < 1100);
    window.addEventListener('resize', fn);
    return () => window.removeEventListener('resize', fn);
  }, []);
  React.useEffect(() => { if (userPosProp && !userPos) setUserPos(userPosProp); }, [userPosProp]);

  const officialAlerts = liveAlerts.map(a => ({
    id:       a.id,
    where:    a.where,
    label:    a.label,
    body:     a.body || a.label,
    sev:      a.sev,
    source:   'nws',
    issued:   a.issued || a.time || '',
    expires:  a.expires || '',
    distance: a.distance != null ? a.distance : null,
    active:   a.active,
    lat:      a.centroid_lat || a.lat || null,
    lon:      a.centroid_lon || a.lon || null,
  }));
  const activeMlAlerts = livePredictions
    .filter(p => p && p.is_ml_prediction !== false)
    .map(p => {
      const pct = p.calm_probability_percent ?? p.conf ?? p.formation_chance ?? p.chance;
      const urgency = p.urgency_label || (p.active ? 'Active' : 'Monitor');
      const basis = p.basis || p.label || 'CALM model prediction';
      const nwsOverlap = !!(p.official_overlap && p.official_overlap.nws);
      return {
        id:       p.id,
        where:    p.where || p.location || 'CALM prediction area',
        label:    nwsOverlap ? 'NWS + CALM' : 'CALM Risk Estimate',
        body:     `${urgency} risk estimate · ${basis}`,
        sev:      p.sev || p.risk_level || 'moderate',
        source:   'ml',
        issued:   p.time || p.timestamp || '',
        expires:  p.valid_until_utc ? new Date(p.valid_until_utc).toLocaleTimeString('en-US', { hour: 'numeric', minute: '2-digit' }) : '',
        distance: p.distance != null ? p.distance : null,
        active:   p.active,
        lat:      p.lat || null,
        lon:      p.lon || null,
        official_overlap: p.official_overlap || null,
      };
    });
  const historyMlAlerts = [].map(p => ({
    id:       p.id,
    where:    p.location || p.where || 'CALM prediction area',
    label:    'CALM Risk Estimate',
    body:     `${(p.risk_level || 'monitor').toUpperCase()} guidance${p.scan_count ? ` · ${p.scan_count} scan${p.scan_count > 1 ? 's' : ''}` : ''}`,
    sev:      p.risk_level || 'moderate',
    source:   'ml',
    issued:   (p.prediction_time || p.timestamp)
      ? new Date(p.prediction_time || p.timestamp).toLocaleString('en-US', { month: 'short', day: 'numeric', hour: 'numeric', minute: '2-digit' })
      : '',
    expires:  '',
    distance: null,
    active:   false,
    lat:      p.lat || null,
    lon:      p.lon || null,
  }));
  const dedupeMl = (items) => {
    const seen = new Set();
    return items.filter(item => {
      if (!item.id || seen.has(item.id)) return false;
      seen.add(item.id);
      return true;
    });
  };
  const mlAlerts = dedupeMl(activeMlAlerts);
  const scanUpdating = !!(scanMeta?.scan_in_progress || scanMeta?.partial_available);
  const partialMl = scanMeta?.counts?.partial_ml || 0;
  const allAlerts = activeFilter === 'ml'
    ? mlAlerts
    : [...officialAlerts, ...activeMlAlerts];

  const FILTERS = [
    { key: 'all',      label: 'All' },
    { key: 'nearme',   label: 'Near Me', icon: '◎' },
    { key: 'warnings', label: 'Warnings' },
    { key: 'watches',  label: 'Watches' },
    { key: 'ml',       label: 'Risk Estimates' },
  ];

  const handleFilter = (key) => {
    if (key === 'nearme') {
      if (!userPos) {
        setNearMeError(false);
        navigator.geolocation.getCurrentPosition(
          pos => { setUserPos({ lat: pos.coords.latitude, lon: pos.coords.longitude }); setActiveFilter('nearme'); },
          ()   => { setNearMeError(true); setActiveFilter('all'); }
        );
      } else {
        setActiveFilter('nearme');
      }
    } else {
      setActiveFilter(key);
    }
  };

  // Distance (mi) + bearing (deg from N) from the user's position — same flat
  // 69 mi/deg approximation the near-me filter always used.
  const fromUser = (a) => {
    if (!userPos || !a.lat || !a.lon) return null;
    const dlat = (a.lat - userPos.lat) * 69;
    const dlon = (a.lon - userPos.lon) * 69 * Math.cos(userPos.lat * Math.PI / 180);
    const mi = Math.sqrt(dlat * dlat + dlon * dlon);
    const brg = (Math.atan2(dlon, dlat) * 180 / Math.PI + 360) % 360;
    return { mi, brg };
  };

  const alerts = allAlerts.filter(a => {
    if (activeFilter === 'warnings') return ['warning', 'svr'].includes(a.sev);
    if (activeFilter === 'watches')  return ['watch', 'flood'].includes(a.sev);
    if (activeFilter === 'ml')       return a.source === 'ml';
    if (activeFilter === 'nearme') {
      const d = fromUser(a);
      return !!d && d.mi < 150;
    }
    return true;
  }).sort((a, b) => {
    const tier = (a) => {
      const lbl = (a.label || '').toLowerCase();
      if (lbl.includes('tornado warning'))       return 6;
      if (lbl.includes('tornado watch'))         return 5;
      if (lbl.includes('severe thunderstorm warning')) return 4;
      if (lbl.includes('severe thunderstorm watch'))   return 3;
      if (lbl.includes('flash flood warning'))   return 2;
      if (lbl.includes('flood'))                 return 1;
      if (a.source === 'ml') {
        return ({ extreme: 4.5, high: 4.2, moderate: 3.5, low: 0.5 }[(a.sev || '').toLowerCase()] || 3);
      }
      return ({ warning: 4, watch: 2, svr: 3, flood: 1 }[a.sev] || 0);
    };
    const ta = tier(a), tb = tier(b);
    if (ta !== tb) return tb - ta;
    const when = (a) => {
      const tryParse = (s) => {
        const t = Date.parse(s || '');
        return Number.isFinite(t) ? t : null;
      };
      return tryParse(a.sent) ?? tryParse(a.expires_iso) ?? tryParse(a.issued) ?? 0;
    };
    return when(b) - when(a);
  });

  // ── colour vocabulary (Command Center) ────────────────────────────────────
  // NWS cards: inset bar / chip per the artboard; CALM cards: tier colours.
  const NWS_BAR  = { warning: '#ef4444', watch: '#f97316', svr: '#eab308', flood: '#3b82f6' };
  const ink = (a) => {
    if (a.source === 'ml') {
      const t = ccTier(a.sev);
      return { bar: t ? CC.tiers[t] : CC.accent, text: t ? CC.tierText[t] : CC.accentFg, red: t === 'extreme' || t === 'high' };
    }
    const n = ccNws(a.sev) || 'flood';
    return { bar: NWS_BAR[n], text: CC.nwsText[n], red: n === 'warning' };
  };
  const shortTier = (a) => {
    if (a.source === 'ml') {
      const t = ccTier(a.sev);
      return ({ extreme: 'EXT', high: 'HIGH', moderate: 'MOD', low: 'LOW', very_low: 'V.LOW' })[t] || ccTierLabel(a.sev).slice(0, 5);
    }
    const n = ccNws(a.sev);
    const lbl = (a.label || '').toLowerCase();
    if (n === 'warning') return lbl.includes('tornado') ? 'TOR' : 'WARN';
    if (n === 'svr')     return 'SVR';
    if (n === 'watch')   return 'WATCH';
    if (n === 'flood')   return 'FLOOD';
    return 'NWS';
  };
  // Ring fill for the featured card: tier rank as a gauge (the UI shows tiers,
  // not probabilities, so the label is the tier — no number is asserted).
  const ringPct = (a) => {
    if (a.source === 'ml') return ({ extreme: 100, high: 82, moderate: 58, low: 34, very_low: 14 })[ccTier(a.sev)] || 50;
    return ({ warning: 100, svr: 72, watch: 50, flood: 30 })[ccNws(a.sev)] || 40;
  };

  const warningCount = alerts.filter(a => a.sev === 'warning').length;
  const headerTitle = activeFilter === 'ml'
    ? (alerts.length === 0 ? 'No CALM risk estimates' : `${alerts.length} CALM risk estimate${alerts.length > 1 ? 's' : ''}`)
    : (alerts.length === 0
        ? 'No active alerts'
        : <React.Fragment>{alerts.length} active{warningCount > 0 && <React.Fragment>, <span style={{ color: CC.dangerFg }}>{warningCount} warning{warningCount > 1 ? 's' : ''}</span></React.Fragment>}</React.Fragment>);

  // ── right-rail data: severity donut over the real (unfiltered) set ────────
  const poolAll = [...officialAlerts, ...mlAlerts];
  const donut = {
    warnings: poolAll.filter(a => a.source === 'nws' && ccNws(a.sev) === 'warning').length,
    watches:  poolAll.filter(a => a.source === 'nws' && ccNws(a.sev) === 'watch').length,
    svrFlood: poolAll.filter(a => a.source === 'nws' && (ccNws(a.sev) === 'svr' || ccNws(a.sev) === 'flood' || !ccNws(a.sev))).length,
    calm:     mlAlerts.length,
  };
  const donutTotal = donut.warnings + donut.watches + donut.svrFlood + donut.calm;
  const donutGradient = (() => {
    if (!donutTotal) return 'conic-gradient(rgba(255,255,255,.08) 0 100%)';
    const segs = [[donut.warnings, '#ef4444'], [donut.watches, '#f97316'], [donut.svrFlood, '#eab308'], [donut.calm, '#3b82f6']];
    let acc = 0; const parts = [];
    segs.forEach(([n, c]) => { if (!n) return; const from = acc / donutTotal * 100; acc += n; const to = acc / donutTotal * 100; parts.push(`${c} ${from.toFixed(2)}% ${to.toFixed(2)}%`); });
    return `conic-gradient(${parts.join(',')})`;
  })();
  const LEGEND = [
    { label: 'Warnings',       n: donut.warnings, c: '#ef4444', fg: CC.text2 },
    { label: 'Watches',        n: donut.watches,  c: '#f97316', fg: CC.text2 },
    { label: 'Svr / flood',    n: donut.svrFlood, c: '#eab308', fg: CC.text2 },
    { label: 'CALM estimates', n: donut.calm,     c: '#3b82f6', fg: CC.accentFg, top: true },
  ];

  // ── near-me radar: every located alert, 30 mi = rim ───────────────────────
  const NEAR_MI = 30;
  const located = userPos
    ? poolAll.map(a => ({ a, d: fromUser(a) })).filter(x => x.d).sort((x, y) => x.d.mi - y.d.mi)
    : [];
  const insideCount = located.filter(x => x.d.mi <= NEAR_MI).length;
  const scopeDots = located.slice(0, 40).map(x => {
    const out = x.d.mi > NEAR_MI;
    const r = out ? 0.5 : (x.d.mi / NEAR_MI) * 0.5;
    const rad = x.d.brg * Math.PI / 180;
    const c = ink(x.a).bar;
    return {
      x: 0.5 + r * Math.sin(rad), y: 0.5 - r * Math.cos(rad),
      color: out ? ccAlpha(c, .35) : c,
      size: out ? 6 : (ink(x.a).red ? 12 : 9),
      ring: !out && ink(x.a).red,
      title: `${x.a.where} · ${Math.round(x.d.mi)} mi`,
      onClick: () => { setSelected(x.a.id); setScreen('detail'); },
    };
  });
  const placeName = (s) => String(s || '').split(',')[0].replace(/\s+(co|county|parish)\.?$/i, '').trim() || 'Alert';
  const nearestNote = located.slice(0, 2).map(x => `${placeName(x.a.where)} ${Math.round(x.d.mi)} mi`).join(' · ');

  const emptyText = activeFilter === 'warnings' ? 'No active warnings.' :
                    activeFilter === 'watches'  ? 'No active watches.' :
                    activeFilter === 'ml'       ? 'No active CALM alerts.' :
                    activeFilter === 'nearme'   ? 'No alerts within 150 miles of your location.' :
                    'No active alerts for this region.';

  // ── pieces ────────────────────────────────────────────────────────────────
  const renderFilterRow = (scroll = false) => (
    <div style={{ display: 'flex', gap: 6, flexShrink: 0, ...(scroll ? { overflowX: 'auto', paddingBottom: 2, scrollbarWidth: 'none', WebkitOverflowScrolling: 'touch', margin: '0 -16px', padding: '0 16px 2px' } : {}) }}>
      {FILTERS.map(f => (
        <CCFilterPill key={f.key} on={activeFilter === f.key} onClick={() => handleFilter(f.key)}>
          {f.icon && <span style={{ fontSize: 12, lineHeight: 1 }}>{f.icon}</span>}{f.label}
        </CCFilterPill>
      ))}
    </div>
  );

  const renderCard = (a, i) => {
    const k = ink(a);
    const featured = i === 0;
    const d = fromUser(a);
    const distMi = d ? d.mi : a.distance;
    const distLabel = distMi == null ? null : distMi === 0 ? 'YOUR AREA' : `${Math.round(distMi)} MI${d ? ` ${['N','NE','E','SE','S','SW','W','NW'][Math.round(d.brg / 45) % 8]}` : ''}`;
    const distHot = distMi != null && distMi < NEAR_MI;
    const anim = featured
      ? `${ccRise(1)}${k.red ? ', glow 2.4s ease-in-out infinite' : ''}`
      : ccRise(i + 1);
    return (
      <CCGlass strong={featured} radius={14}
        onClick={() => { setSelected(a.id); setScreen('detail'); }}
        onMouseEnter={e => e.currentTarget.style.transform = 'translateY(-1px)'}
        onMouseLeave={e => e.currentTarget.style.transform = ''}
        style={{
          display: 'grid', gridTemplateColumns: 'minmax(0,1fr) auto', gap: isMobile ? 12 : 20,
          padding: featured ? (isMobile ? '16px 18px' : '18px 22px') : (isMobile ? '14px 18px' : '14px 22px'),
          border: `1px solid ${featured ? ccAlpha(k.bar, .5) : (a.source === 'ml' ? ccAlpha(CC.accent, .35) : CC.divider)}`,
          boxShadow: `inset 4px 0 0 ${k.bar}`,
          cursor: 'pointer', transition: 'transform .12s', animation: anim,
        }}>
        <div style={{ minWidth: 0 }}>
          <div style={{ display: 'flex', gap: 8, alignItems: 'center', flexWrap: 'wrap' }}>
            <CCTintChip color={k.text} bg={ccAlpha(k.bar, .15)}>{a.label}</CCTintChip>
            {a.source === 'ml' && <CCTintChip color={CC.accentFg} bg={ccAlpha(CC.accent, .15)}>Experimental</CCTintChip>}
            {a.active && <span style={{ fontSize: 11, color: CC.muted, display: 'flex', alignItems: 'center', gap: 6 }}><CCBlinkDot color={accent} size={5} speed={1.2} />live</span>}
          </div>
          <div style={{ fontSize: featured ? 20 : 17, fontWeight: 600, marginTop: featured ? 8 : 6, letterSpacing: '-.01em', overflowWrap: 'anywhere' }}>{a.where}</div>
          {a.body && <div style={{ fontSize: 13, color: CC.text2, marginTop: featured ? 4 : 2, lineHeight: 1.5 }}>{a.body}</div>}
          <div style={{ fontSize: 11, color: CC.muted, fontFamily: CC.mono, display: 'flex', gap: 14, marginTop: featured ? 10 : 6, flexWrap: 'wrap' }}>
            <span>ISSUED {a.issued}</span>
            <span>EXPIRES {a.expires}</span>
            {distLabel && <span style={{ color: distHot ? CC.warn : CC.muted }}>{distLabel}</span>}
          </div>
        </div>
        {featured ? (
          <div style={{ display: 'flex', flexDirection: 'column', alignItems: 'flex-end', justifyContent: 'space-between', gap: 10 }}>
            <CCProbRing size={58} pct={ringPct(a)} color={k.bar} label={shortTier(a)} fontSize={11} />
            <span style={{ fontSize: 13, color: CC.accentFg, whiteSpace: 'nowrap' }}>Details ›</span>
          </div>
        ) : a.source === 'ml' ? (
          <CCMono size={isMobile ? 16 : 20} weight={700} color={k.text} style={{ alignSelf: 'center', letterSpacing: '.04em', whiteSpace: 'nowrap' }}>{ccTierLabel(a.sev)}</CCMono>
        ) : (
          <span style={{ fontSize: 13, color: CC.muted, alignSelf: 'center', whiteSpace: 'nowrap' }}>Details ›</span>
        )}
      </CCGlass>
    );
  };

  const renderDonut = (compact = false) => {
    const size = compact ? 88 : 120;
    return (
      <CCGlass radius={14} padding={compact ? 14 : 18} style={{ display: 'grid', gridTemplateColumns: `${size}px 1fr`, gap: compact ? 14 : 18, alignItems: 'center' }}>
        <div style={{ position: 'relative', width: size, height: size, borderRadius: '50%', background: donutGradient, animation: 'pop .8s .4s cubic-bezier(.2,.8,.2,1) both' }}>
          <div style={{ position: 'absolute', inset: compact ? 11 : 14, borderRadius: '50%', background: CC.disc, display: 'grid', placeItems: 'center', textAlign: 'center' }}>
            <div>
              <CCMono size={compact ? 22 : 28} weight={700} style={{ display: 'block', lineHeight: 1 }}>{donutTotal}</CCMono>
              <CCEyebrow size={9} style={{ marginTop: 2 }}>Active</CCEyebrow>
            </div>
          </div>
        </div>
        <div style={{ display: 'flex', flexDirection: 'column', gap: compact ? 5 : 8, fontSize: 12, minWidth: 0 }}>
          {LEGEND.map(l => (
            <div key={l.label} style={{ display: 'flex', justifyContent: 'space-between', gap: 8, ...(l.top ? { paddingTop: compact ? 5 : 8, borderTop: `1px solid ${CC.divider}` } : {}) }}>
              <span style={{ color: l.fg, whiteSpace: 'nowrap', overflow: 'hidden', textOverflow: 'ellipsis' }}>
                <span style={{ display: 'inline-block', width: 8, height: 8, borderRadius: 2, background: l.c, marginRight: 8 }} />{l.label}
              </span>
              <CCMono weight={700} style={{ color: CC.fg }}>{l.n}</CCMono>
            </div>
          ))}
          <div style={{ display: 'flex', justifyContent: 'space-between', gap: 8, paddingTop: compact ? 5 : 8, borderTop: `1px solid ${CC.divider}` }}>
            <span style={{ color: CC.muted }}>Total</span>
            <CCMono weight={700} style={{ color: CC.fg }}>{donutTotal}</CCMono>
          </div>
        </div>
      </CCGlass>
    );
  };

  const renderNearMe = (compact = false) => {
    const size = compact ? 110 : 150;
    return (
      <CCGlass radius={14} padding={compact ? 14 : 18}>
        <div style={{ display: 'flex', justifyContent: 'space-between', gap: 8 }}>
          <CCEyebrow spacing=".16em">Near me · {NEAR_MI} mi</CCEyebrow>
          {userPos && <CCEyebrow spacing=".16em" color={CC.warn}>{insideCount} inside</CCEyebrow>}
        </div>
        <div style={{ position: 'relative', height: size, marginTop: 12, display: 'flex', justifyContent: 'center' }}>
          <CCScope size={size} dots={userPos ? scopeDots : []} sweep={true} crosshair={false}>
            {userPos && <div style={{ width: 8, height: 8, borderRadius: '50%', background: CC.fg, boxShadow: '0 0 10px #fff' }} />}
          </CCScope>
          {userPos && nearestNote && (
            <CCMono size={10} color={CC.muted} style={{ position: 'absolute', right: 0, bottom: 0, maxWidth: '55%', textAlign: 'right', lineHeight: 1.3, background: ccAlpha('#131927', .7), borderRadius: 4, padding: '1px 4px' }}>{nearestNote}</CCMono>
          )}
        </div>
        {!userPos && (
          <div style={{ fontSize: 12, color: CC.muted, marginTop: 12, lineHeight: 1.5, textAlign: 'center' }}>
            Enable location (<span onClick={() => handleFilter('nearme')} style={{ color: CC.accentFg, cursor: 'pointer' }}>◎ Near Me</span> above) to see alerts near you.
          </div>
        )}
        {userPos && !located.length && (
          <div style={{ fontSize: 12, color: CC.muted, marginTop: 10, textAlign: 'center' }}>No located alerts right now.</div>
        )}
      </CCGlass>
    );
  };

  const list = (
    <div style={{ display: 'flex', flexDirection: 'column', gap: 10, minWidth: 0 }}>
      {alerts.length === 0 && (
        <CCGlass radius={14} padding="48px 20px" style={{ textAlign: 'center', color: CC.text2, fontSize: 14, animation: ccRise(1) }}>
          {emptyText}
        </CCGlass>
      )}
      {alerts.map((a, i) => <React.Fragment key={a.id}>{renderCard(a, i)}</React.Fragment>)}
    </div>
  );

  // ── layout ────────────────────────────────────────────────────────────────
  return (
    <div style={{ position: 'absolute', inset: 0, background: CC.bg, fontFamily: CC.sans, color: CC.fg, overflow: 'hidden' }}>
      <CCBackdrop glows={[
        { x: '85%', y: '10%', w: '50%', h: '40%', color: 'rgba(239,68,68,.14)' },
        { x: '10%', y: '90%', w: '40%', h: '40%', color: 'rgba(59,130,246,.14)' },
      ]} />
      <div style={{ position: 'absolute', inset: 0, overflowY: 'auto', overflowX: 'hidden', WebkitOverflowScrolling: 'touch' }}>
        {isMobile ? (
          <div style={{ padding: '70px 16px 92px', display: 'flex', flexDirection: 'column', gap: 12 }}>
            <div style={{ animation: ccRise(0) }}>
              <CCEyebrow size={11} spacing=".16em">{activeFilter === 'ml' ? 'CALM guidance' : 'Active alerts'}</CCEyebrow>
              <div style={{ fontSize: 28, fontWeight: 700, letterSpacing: '-.02em', lineHeight: 1.1, marginTop: 6 }}>{headerTitle}</div>
              {nearMeError && <div style={{ fontSize: 12, color: CC.warn2, marginTop: 6 }}>Location access denied — showing all alerts.</div>}
            </div>
            {renderFilterRow(true)}
            <div style={{ animation: ccRise(1) }}>{renderDonut(true)}</div>
            {list}
            {userPos && <div style={{ animation: ccRise(2) }}>{renderNearMe(true)}</div>}
          </div>
        ) : (
          <div style={{ padding: '100px 72px 60px', maxWidth: 1440, margin: '0 auto', boxSizing: 'border-box' }}>
            <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'flex-end', gap: 24, flexWrap: 'wrap', marginBottom: 24, animation: 'rise .7s ease-out both' }}>
              <div style={{ minWidth: 0 }}>
                <CCEyebrow size={11} spacing=".16em">{activeFilter === 'ml' ? 'CALM guidance' : 'Active alerts'}</CCEyebrow>
                <div style={{ fontSize: 40, fontWeight: 700, letterSpacing: '-.02em', lineHeight: 1.1, marginTop: 6 }}>{headerTitle}</div>
                {nearMeError && <div style={{ fontSize: 12, color: CC.warn2, marginTop: 6 }}>Location access denied — showing all alerts.</div>}
              </div>
              {renderFilterRow(false)}
            </div>
            <div style={{ display: 'grid', gridTemplateColumns: narrow ? 'minmax(0,1fr)' : 'minmax(0,1fr) 384px', gap: narrow ? 10 : 32, alignItems: 'start' }}>
              {list}
              <div style={{ position: narrow ? 'static' : 'sticky', top: 100, display: 'flex', flexDirection: 'column', gap: 10, animation: 'rise .8s .3s ease-out both' }}>
                {renderDonut(false)}
                {renderNearMe(false)}
              </div>
            </div>
          </div>
        )}
      </div>
    </div>
  );
}
Object.assign(window, { AlertsScreen });
