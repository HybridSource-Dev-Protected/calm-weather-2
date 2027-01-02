// AlertsScreen.js — alerts list screen

function AlertsScreen({ T, tk, setScreen, setSelected, liveAlerts = [], livePredictions = [], scanMeta = {} }) {
  const accent = T.accent;
  const [activeFilter, setActiveFilter] = React.useState('all');
  const [userPos, setUserPos] = React.useState(null); // {lat, lon}
  const [nearMeError, setNearMeError] = React.useState(false);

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
    { key: 'nearme',   label: 'Near Me' },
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

  const alerts = allAlerts.filter(a => {
    if (activeFilter === 'warnings') return ['warning', 'svr'].includes(a.sev);
    if (activeFilter === 'watches')  return ['watch', 'flood'].includes(a.sev);
    if (activeFilter === 'ml')       return a.source === 'ml';
    if (activeFilter === 'nearme') {
      if (!userPos || !a.lat || !a.lon) return false;
      const dlat = (a.lat - userPos.lat) * 69;
      const dlon = (a.lon - userPos.lon) * 69 * Math.cos(userPos.lat * Math.PI / 180);
      return Math.sqrt(dlat * dlat + dlon * dlon) < 150;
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

  const sevBg = (s) => s === 'warning' || s === 'extreme' ? '#C4463B' : s === 'watch' || s === 'high' ? '#d97a3a' : s === 'svr' || s === 'moderate' ? '#c9a84a' : '#6f9bd3';
  const warningCount = alerts.filter(a => a.sev === 'warning').length;
  const headerTitle = activeFilter === 'ml'
    ? (alerts.length === 0 ? 'No CALM risk estimates' : `${alerts.length} CALM risk estimate${alerts.length > 1 ? 's' : ''}`)
    : (alerts.length === 0 ? 'No active alerts' : `${alerts.length} active${warningCount > 0 ? `, ${warningCount} warning${warningCount > 1 ? 's' : ''}` : ''}`);

  return (
    <div style={{ position: 'absolute', inset: 0, background: T.bg, overflow: 'auto', fontFamily: tk.typeface, color: T.fg, paddingTop: 90 }}>
      <div style={{ maxWidth: 960, margin: '0 auto', padding: '20px 32px 60px' }}>
        <div style={{ display: 'flex', alignItems: 'baseline', justifyContent: 'space-between', gap: 24, marginBottom: 24, flexWrap: 'wrap' }}>
          <div style={{ flex: '1 1 360px', minWidth: 0 }}>
            <div style={{ fontSize: 11, fontWeight: 700, color: T.muted, letterSpacing: 1, textTransform: 'uppercase', marginBottom: 6 }}>{activeFilter === 'ml' ? 'CALM Guidance' : 'Active Alerts'}</div>
            <div style={{ fontSize: 32, fontWeight: 500, letterSpacing: -0.6, lineHeight: 1.15 }}>
              {headerTitle}
            </div>
            {nearMeError && <div style={{ fontSize: 12, color: '#d97a3a', marginTop: 6 }}>Location access denied — showing all alerts.</div>}
          </div>
          <div style={{ display: 'flex', gap: 6, flexShrink: 0 }}>
            {FILTERS.map(f => {
              const active = activeFilter === f.key;
              return (
                <div key={f.key} onClick={() => handleFilter(f.key)} style={{
                  padding: '8px 14px', borderRadius: 8, fontSize: 12, fontWeight: 500,
                  background: active ? T.navActiveBg : 'transparent',
                  color: active ? T.navActiveFg : T.muted, cursor: 'pointer',
                  border: `1px solid ${active ? 'transparent' : T.divider}`,
                  whiteSpace: 'nowrap', transition: 'all 0.15s',
                }}>{f.label}</div>
              );
            })}
          </div>
        </div>
        <div style={{ display: 'flex', flexDirection: 'column', gap: 12 }}>
          {alerts.length === 0 && (
            <div style={{ padding: '48px 0', textAlign: 'center', color: T.muted, fontSize: 14 }}>
              {activeFilter === 'warnings' ? 'No active warnings.' :
               activeFilter === 'watches'  ? 'No active watches.' :
               activeFilter === 'ml'       ? 'No active CALM alerts.' :
               activeFilter === 'nearme'   ? 'No alerts within 150 miles of your location.' :
               'No active alerts for this region.'}
            </div>
          )}
          {alerts.map(a => (
            <div key={a.id} onClick={() => { setSelected(a.id); setScreen('detail'); }}
              style={{ display: 'grid', gridTemplateColumns: '8px 1fr auto', gap: 20, background: T.card, borderRadius: 14, overflow: 'hidden', border: `1px solid ${T.divider}`, cursor: 'pointer', transition: 'transform 0.12s' }}
              onMouseEnter={e => e.currentTarget.style.transform = 'translateY(-1px)'}
              onMouseLeave={e => e.currentTarget.style.transform = ''}>
              <div style={{ background: sevBg(a.sev) }} />
              <div style={{ padding: '18px 4px 18px 0' }}>
                <div style={{ display: 'flex', alignItems: 'center', gap: 10, marginBottom: 6 }}>
                  <Chip color={sevBg(a.sev)} bg={`${sevBg(a.sev)}14`} strong>{a.label}</Chip>
                  {a.source === 'ml' && <Chip color="#6f9bd3" bg="#6f9bd314" strong>Experimental</Chip>}
                  {a.active && <span style={{ fontSize: 11, color: T.muted, display: 'flex', alignItems: 'center', gap: 6 }}><PulseDot color={accent} size={5} /> live</span>}
                </div>
                <div style={{ fontSize: 18, fontWeight: 600, letterSpacing: -0.3, marginBottom: 4 }}>{a.where}</div>
                <div style={{ fontSize: 13, color: T.mutedStrong, lineHeight: 1.5, marginBottom: 10 }}>{a.body}</div>
                <div style={{ fontSize: 11, color: T.muted, fontFamily: 'IBM Plex Mono, monospace', display: 'flex', gap: 14 }}>
                  <span>ISSUED {a.issued}</span><span>EXPIRES {a.expires}</span>
                  {a.distance != null && <span>{a.distance === 0 ? 'YOUR AREA' : `${a.distance} MI`}</span>}
                </div>
              </div>
              <div style={{ padding: '18px 22px 18px 0', display: 'flex', alignItems: 'center', fontSize: 13, color: T.muted }}>Details ›</div>
            </div>
          ))}
        </div>
      </div>
    </div>
  );
}
Object.assign(window, { AlertsScreen });
