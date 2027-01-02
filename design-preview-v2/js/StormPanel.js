// StormPanel.js — predictions/alerts sidebar panel (Command Center restyle)
//
// Mobile (2026-08-15 QOL redesign): a 3-snap bottom sheet (peek / half / full)
// with a unified severity-sorted threat list (ML + NWS interleaved, source
// badges) behind compact segment pills All · ML · NWS · ★. The old 3-tab
// layout landed users on "Risk Estimates: 0" while alerts hid one tab over.
//
// Command Center (2026-09): desktop panel is a 350-wide floating stack —
// glass segmented tab strip, a "featured" card for the top EXTREME/HIGH CALM
// estimate (badges, tier ring, mono meta, CAPE/SRH/SHR/STP tiles, Details /
// NEXRAD·SRV footer) and compact glass rows for everything else. Probability
// % stays hidden in primary UI (tiers-only product decision) — the ring and
// the row's right column show the tier, never a number.

function StormPanel({ T, tk, setScreen, setSelected, selected, livePredictions = [], liveAlerts = [], liveDataSource = 'mock', scanMeta = {}, onInspect, onCollapse, onHeightChange, alertFilters = null }) {
  const accent = CC.accent;
  const isMobile = useIsMobile();
  const [collapsed, setCollapsed] = React.useState(false);          // desktop-bottom collapse (legacy)
  const [sheet, setSheet] = React.useState('half');                 // mobile: 'peek' | 'half' | 'full'
  const [tab, setTab] = React.useState(isMobile ? 'all' : 'predictions');
  const isLive    = liveDataSource === 'live';
  const isLoading = liveDataSource === 'loading';

  // ── Favorites state ──────────────────────────────────────────────────────
  const [favorites, setFavorites] = React.useState(() => {
    try { return JSON.parse(localStorage.getItem(FAVORITES_KEY) || '[]'); } catch { return []; }
  });
  const [favSearch, setFavSearch] = React.useState('');
  const [favResults, setFavResults] = React.useState([]);
  const [favSearching, setFavSearching] = React.useState(false);
  const favSearchRef = React.useRef(null);

  const saveFavorites = (list) => {
    setFavorites(list);
    try { localStorage.setItem(FAVORITES_KEY, JSON.stringify(list)); } catch {}
  };

  const addFavorite = (result) => {
    if (favorites.find(f => f.place_id === result.place_id)) return;
    saveFavorites([...favorites, { place_id: result.place_id, name: result.display_name.split(',').slice(0,2).join(',').trim(), lat: parseFloat(result.lat), lon: parseFloat(result.lon) }]);
    setFavSearch(''); setFavResults([]);
  };

  const removeFavorite = (place_id) => saveFavorites(favorites.filter(f => f.place_id !== place_id));

  // Debounced Nominatim search
  React.useEffect(() => {
    if (!favSearch.trim()) { setFavResults([]); return; }
    const t = setTimeout(async () => {
      setFavSearching(true);
      try {
        const r = await fetch(`https://nominatim.openstreetmap.org/search?format=json&q=${encodeURIComponent(favSearch)}&countrycodes=us&limit=5`, { headers: { 'Accept-Language': 'en' } });
        const d = await r.json();
        setFavResults(d || []);
      } catch { setFavResults([]); }
      setFavSearching(false);
    }, 500);
    return () => clearTimeout(t);
  }, [favSearch]);

  // ── Model scorecard (fetched once per panel mount, refreshed every 5 min) ─
  const [scorecard, setScorecard] = React.useState(null);
  React.useEffect(() => {
    if (!isLive) return;
    let cancelled = false;
    const load = () => {
      fetch('/api/preview/data/scorecard')
        .then(r => r.ok ? r.json() : null)
        .then(d => { if (!cancelled && d) setScorecard(d); })
        .catch(() => {});
    };
    load();
    const timer = setInterval(load, 5 * 60 * 1000);
    return () => { cancelled = true; clearInterval(timer); };
  }, [isLive]);
  const scorecard30 = scorecard && scorecard.periods && scorecard.periods.find(p => p.days === 30);

  const rawPredictions = isLive ? livePredictions : (isLoading ? [] : MOCK_PREDICTIONS);
  // Only show true ML predictions in Predictions tab; NWS-derived entries (URN IDs) belong in Alerts tab
  const predictions = rawPredictions.filter(p => p.sev !== 'low' && p.is_ml_prediction !== false);
  const nwsAlertsRaw = isLive ? liveAlerts : (isLoading ? [] : MOCK_NWS_ALERTS);
  const scanUpdating = !!(scanMeta?.scan_in_progress || scanMeta?.partial_available);
  const scanPhase = scanMeta?.partial_scan_phase || scanMeta?.scan?.phase || scanMeta?.scan_phase || 'complete';
  const partialMl = scanMeta?.counts?.partial_ml || 0;

  // Tier / severity colours come from the shared Command Center tokens.
  const sevColor = (s) => ccColor(s);
  const sevText  = (s) => ccTextColor(s);

  // ── NWS Alerts tab: type filter + severity/time sort ────────────────────
  const [nwsFilter, setNwsFilter] = React.useState('all');

  const NWS_FILTERS = [
    { key: 'all',       label: 'All' },
    { key: 'tor_warn',  label: 'TOR Warn',  color: CC.nws.warning },
    { key: 'tor_watch', label: 'TOR Watch', color: CC.nws.watch },
    { key: 'svr',       label: 'Severe',    color: CC.nws.svr },
    { key: 'flood',     label: 'Flood',     color: CC.nws.flood },
  ];

  const nwsFilterMatch = (a, key) => {
    if (key === 'all') return true;
    const lbl = (a.label || '').toLowerCase();
    if (key === 'tor_warn')  return lbl.includes('tornado warning');
    if (key === 'tor_watch') return lbl.includes('tornado watch');
    if (key === 'svr')       return lbl.includes('severe') || lbl.includes('thunderstorm');
    if (key === 'flood')     return lbl.includes('flood');
    return true;
  };

  const nwsTier = (a) => {
    const lbl = (a.label || '').toLowerCase();
    if (lbl.includes('tornado warning'))             return 6;
    if (lbl.includes('tornado watch'))               return 5;
    if (lbl.includes('severe thunderstorm warning')) return 4;
    if (lbl.includes('severe thunderstorm watch'))   return 3;
    if (lbl.includes('flash flood warning'))         return 2;
    if (lbl.includes('flood'))                       return 1;
    return ({ warning: 4, watch: 2, svr: 3, flood: 1 }[a.sev] || 0);
  };
  const nwsWhen = (a) => {
    const tryParse = (s) => {
      const t = Date.parse(s || '');
      return Number.isFinite(t) ? t : null;
    };
    return tryParse(a.sent) ?? tryParse(a.expires_iso) ?? tryParse(a.issued) ?? 0;
  };

  // "Active Nm" — only when the object carries a real timestamp. The panel
  // prediction payload only has the formatted `time` string, so the chip
  // usually appears on NWS items (`sent`) and stays off otherwise. Never
  // fabricated from the display string.
  const ageMinutes = (s) => {
    const raw = s.timestamp || s.prediction_time || s.first_seen || s.detected_at || s.sent || s.issued;
    const t = Date.parse(raw || '');
    if (!Number.isFinite(t)) return null;
    const m = Math.round((Date.now() - t) / 60000);
    return m >= 0 && m < 24 * 60 ? m : null;
  };
  const fmtNum = (v, digits = 0) => (v == null || v === '' || !Number.isFinite(Number(v))) ? '—' : Number(v).toFixed(digits);

  // On mobile the map's filter strip (alertFilters: Set of filter keys owned
  // by MapScreen) also filters the panel list — one filter, everywhere.
  const STRIP_SEV = { tornado_warning: 'warning', tornado_watch: 'watch', svr: 'svr', flood: 'flood' };
  const stripSevs = new Set();
  if (alertFilters) alertFilters.forEach(k => { const s = STRIP_SEV[k]; if (s) stripSevs.add(s); });
  const stripMatch = (a) => !isMobile || stripSevs.size === 0 || stripSevs.has(a.sev);

  const nwsAlerts = [...nwsAlertsRaw]
    .filter(a => nwsFilterMatch(a, isMobile ? 'all' : nwsFilter))
    .filter(stripMatch)
    .sort((a, b) => {
      const ta = nwsTier(a), tb = nwsTier(b);
      if (ta !== tb) return tb - ta;
      return nwsWhen(b) - nwsWhen(a);
    });

  // Unified mobile list: ML predictions + NWS alerts, one severity order.
  // Tiers interleave so an extreme ML signal outranks everything except an
  // actual NWS tornado warning.
  const predTier = (p) => ({ extreme: 5.8, high: 4.6, moderate: 2.6, low: 1 }[p.sev] || 0);
  const unified = [
    ...predictions.map(p => ({ ...p, _pred: true, _tier: predTier(p) })),
    ...nwsAlerts.map(a => ({ ...a, _pred: false, _tier: nwsTier(a) })),
  ].sort((a, b) => (b._tier - a._tier) || (nwsWhen(b) - nwsWhen(a)));

  const items = tab === 'all' ? unified : tab === 'predictions' ? predictions : nwsAlerts;
  const count = tab === 'favorites' ? favorites.length : items.length;
  const tabs = [
    { v: 'predictions', l: 'CALM',  n: predictions.length },
    { v: 'nws',         l: 'NWS',   n: nwsAlerts.length },
    { v: 'favorites',   l: 'Saved', n: null },
  ];
  const MOBILE_TABS = [
    { v: 'all',         l: 'All',     n: unified.length },
    { v: 'predictions', l: 'CALM', n: predictions.length },
    { v: 'nws',         l: 'NWS',     n: nwsAlerts.length },
    { v: 'favorites',   l: '★',       n: favorites.length },
  ];

  // ── Mobile sheet heights ─────────────────────────────────────────────────
  const PEEK_H = 54;
  const HALF_H = 300;
  const fullH = () => Math.min(Math.round((window.innerHeight || 700) * 0.68), 560);
  const sheetH = sheet === 'peek' ? PEEK_H : sheet === 'half' ? HALF_H : fullH();

  React.useEffect(() => {
    if (!isMobile) return;
    onCollapse && onCollapse(sheet === 'peek');
    onHeightChange && onHeightChange(sheetH);
  }, [sheet, isMobile]);

  // Peek summary: lead with the worst thing on the board.
  const warnN  = nwsAlertsRaw.filter(a => a.sev === 'warning').length;
  const svrN   = nwsAlertsRaw.filter(a => a.sev === 'svr').length;
  const worstSev = warnN > 0 ? 'warning' : svrN > 0 ? 'svr'
    : nwsAlertsRaw.length ? 'watch' : predictions.length ? predictions[0].sev : null;
  const peekParts = [];
  if (warnN) peekParts.push(`${warnN} warning${warnN > 1 ? 's' : ''}`);
  const otherN = nwsAlertsRaw.length - warnN;
  if (otherN > 0) peekParts.push(`${otherN}${warnN ? ' other' : ' active'} alert${otherN > 1 ? 's' : ''}`);
  if (predictions.length) peekParts.push(`${predictions.length} CALM`);
  const peekText = peekParts.length ? peekParts.join(' · ') : (isLive ? (scanMeta?.estimates_offline ? 'No NWS alerts' : 'All clear') : 'Connecting…');

  const isBottom = !isMobile && tk.sidebar === 'bottom';
  const isSide   = !isMobile && (tk.sidebar === 'left' || tk.sidebar === 'right');

  const panelStyle = (() => {
    if (isMobile) return { position: 'absolute', bottom: 0, left: 0, right: 0, height: sheetH, borderRadius: '20px 20px 0 0', transition: 'height 0.25s ease' };
    if (tk.sidebar === 'left') return { position: 'absolute', top: CC.topbarTop + CC.topbarH + 16, left: CC.inset, bottom: CC.inset, width: 350 };
    if (tk.sidebar === 'right') return { position: 'absolute', top: CC.topbarTop + CC.topbarH + 16, right: CC.inset, bottom: CC.inset, width: 350 };
    return { position: 'absolute', bottom: 0, left: 0, right: 0, height: 280, borderRadius: '20px 20px 0 0' };
  })();

  // Card surfaces sit straight on the live map, so they are fully opaque: at
  // even 96% the place names and radar colors ghost through the text. The
  // selected tint is layered OVER that surface, never used in place of it.
  const CARD_BG = CC.disc;
  const CARD_BG_SELECTED = `linear-gradient(${ccAlpha(CC.accent, .08)}, ${ccAlpha(CC.accent, .08)}), ${CARD_BG}`;
  const CARD_TILE = 'rgba(148,163,184,.12)'; // stays visible on both surfaces

  const openItem = (s) => { setSelected(s.id); setScreen('detail'); };

  // ── Shared pieces ────────────────────────────────────────────────────────
  const FlaggedChip = ({ children }) => (
    <div style={{ display: 'inline-flex', alignItems: 'center', gap: 4, padding: '2px 8px', borderRadius: 6,
      fontSize: 10, fontWeight: 700, fontFamily: CC.mono,
      background: ccAlpha(CC.accent, .12), color: CC.accent, border: `1px solid ${ccAlpha(CC.accent, .25)}`, whiteSpace: 'nowrap' }}>
      {children}
    </div>
  );
  const flaggedChip = (s, isPred) => {
    if (isPred && s.lead_minutes > 0) return <FlaggedChip>⚡ +{s.lead_minutes}m before NWS</FlaggedChip>;
    if (!isPred && s.calm_flagged) return <FlaggedChip>⚡ CALM flagged +{s.calm_flagged.minutes}m early</FlaggedChip>;
    return null;
  };
  const worstDot = worstSev
    ? <PulseDot color={sevColor(worstSev)} size={8} />
    : <span style={{ width: 8, height: 8, borderRadius: '50%', background: CC.good, display: 'inline-block' }} />;

  // ── Mobile peek bar ──────────────────────────────────────────────────────
  if (isMobile && sheet === 'peek') {
    return (
      <div onClick={() => setSheet('half')} style={{
        position: 'absolute', bottom: 0, left: 0, right: 0, height: PEEK_H,
        background: 'rgba(19,25,39,.92)', backdropFilter: 'blur(16px)', WebkitBackdropFilter: 'blur(16px)',
        borderRadius: '20px 20px 0 0', boxShadow: CC.shadowChrome,
        borderTop: `1px solid ${CC.divider}`, zIndex: 15,
        display: 'flex', flexDirection: 'column', alignItems: 'center',
        fontFamily: CC.sans, cursor: 'pointer', paddingTop: 8, color: CC.fg,
      }}>
        <div style={{ width: 36, height: 4, background: CC.border2, borderRadius: 2, marginBottom: 8 }} />
        <div style={{ display: 'flex', alignItems: 'center', gap: 8, minHeight: 20 }}>
          {worstDot}
          <span style={{ fontSize: 13, fontWeight: 600, color: CC.fg }}>{peekText}</span>
          <span style={{ fontSize: 13, color: CC.muted }}>↑</span>
        </div>
      </div>
    );
  }

  // Desktop collapse. Side-docked panels shrink to a compact summary card
  // (2026-08-25 "shrink the estimates" rework); bottom mode keeps its bar.
  if (isSide && collapsed) {
    return (
      <CCGlass strong radius={12} padding="10px 14px"
        onClick={() => { setCollapsed(false); onCollapse && onCollapse(false); }}
        title="Expand Risk Estimates & Alerts" style={{
        position: 'absolute', top: CC.topbarTop + CC.topbarH + 16, ...(tk.sidebar === 'left' ? { left: CC.inset } : { right: CC.inset }),
        boxShadow: CC.shadowChrome, zIndex: 15,
        display: 'flex', alignItems: 'center', gap: 9,
        fontFamily: CC.sans, cursor: 'pointer', color: CC.fg, animation: 'rise .5s ease-out both',
      }}>
        {worstDot}
        <span style={{ fontSize: 12, fontWeight: 600, color: CC.fg }}>
          <CCMono>{predictions.length}</CCMono> CALM · <CCMono>{nwsAlertsRaw.length}</CCMono> NWS
        </span>
        <span style={{ fontSize: 12, color: CC.muted }}>⤢</span>
      </CCGlass>
    );
  }
  // Desktop-bottom legacy collapse (unchanged behavior)
  if (!isMobile && collapsed) {
    return (
      <div onClick={() => { setCollapsed(false); onCollapse && onCollapse(false); }} style={{
        position: 'absolute', bottom: 0, left: 0, right: 0, height: 38,
        background: CC.glassStrong, backdropFilter: 'blur(16px)', WebkitBackdropFilter: 'blur(16px)',
        borderRadius: '20px 20px 0 0', boxShadow: CC.shadowChrome,
        borderTop: `1px solid ${CC.divider}`, zIndex: 15,
        display: 'flex', alignItems: 'center', justifyContent: 'center', gap: 10,
        fontFamily: CC.sans, cursor: 'pointer', color: CC.fg,
      }}>
        <div style={{ width: 36, height: 4, background: CC.border2, borderRadius: 2 }} />
        <span style={{ fontSize: 12, color: CC.muted }}>Risk Estimates & Alerts</span>
        <span style={{ fontSize: 14, color: CC.muted }}>↑</span>
      </div>
    );
  }

  // ── Featured card (desktop side-docked, CALM tab only) ───────────────────
  // Top item of the CALM list when its tier is EXTREME or HIGH. The list is
  // already severity-ordered upstream, so index 0 is the worst.
  const featured = (isSide && tab === 'predictions' && items.length && ['extreme', 'high'].includes(ccTier(items[0].sev))) ? items[0] : null;
  const rest = featured ? items.slice(1) : items;

  const renderFeatured = (s) => {
    const tier = ccTier(s.sev) || 'high';
    const tierC = CC.tiers[tier];
    const ringC = CC.tierRing[tier] || sevText(s.sev);
    const isSel = s.id === selected;
    const age = ageMinutes(s);
    const tds = !!(s.tds_detected || s.tds);
    const hasLL = Number.isFinite(Number(s.lat)) && Number.isFinite(Number(s.lon));
    const meta = [
      hasLL ? `${Number(s.lat).toFixed(2)}°N ${Math.abs(Number(s.lon)).toFixed(2)}°W` : null,
      s.distance || null,
      s.time || null,
    ].filter(Boolean).join(' · ');
    const tierWord = ccTierLabel(s.sev);
    const tiles = [
      { l: 'CAPE', v: fmtNum(s.cape) },
      { l: 'SRH',  v: fmtNum(s.helicity ?? s.srh_01km) },
      { l: 'SHR',  v: fmtNum(s.shear ?? s.bulk_shear ?? s.shear_06km) },
      { l: 'STP',  v: fmtNum(s.stp, 1) },
    ];
    const srvHref = s.has_radar_snapshot ? `/api/preview/radar-snapshot/${encodeURIComponent(s.id)}/srv` : null;
    return (
      <CCGlass key={s.id} strong radius={14} padding={16} onClick={() => openItem(s)} style={{
        border: `1px solid ${tier === 'extreme' ? 'rgba(239,68,68,.5)' : ccAlpha(tierC, .5)}`,
        animation: tier === 'extreme' ? 'glow 2.4s ease-in-out infinite, rise .7s ease-out both' : 'rise .7s ease-out both',
        background: isSel ? CARD_BG_SELECTED : CARD_BG,
        cursor: 'pointer', flexShrink: 0,
      }}>
        <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'flex-start', gap: 8 }}>
          <div style={{ display: 'flex', gap: 6, alignItems: 'center', flexWrap: 'wrap' }}>
            <CCTierBadge sev={s.sev} />
            {tds && <CCOutlineChip color={CC.tds} border={CC.tdsBorder}>TDS</CCOutlineChip>}
            {age != null && <CCOutlineChip color={CC.warn} border="rgba(234,179,8,.5)" weight={500}>Active {age}m</CCOutlineChip>}
            {s.official_overlap && s.official_overlap.nws && <CCOutlineChip color={CC.nwsText.warning} border={ccAlpha(CC.nws.warning, .5)}>NWS</CCOutlineChip>}
          </div>
          {/* Tier-only ring: the % is hidden in primary UI (tiers-only decision). */}
          <CCProbRing pct={100} size={56} color={ringC} label={tierWord} fontSize={tierWord.length > 4 ? 9 : 11} />
        </div>
        <div style={{ fontSize: 15, fontWeight: 600, marginTop: 10, color: CC.fg, whiteSpace: 'nowrap', overflow: 'hidden', textOverflow: 'ellipsis' }}>{s.where}</div>
        {meta && <div style={{ fontSize: 11, color: CC.text2, marginTop: 2, fontFamily: CC.mono, whiteSpace: 'nowrap', overflow: 'hidden', textOverflow: 'ellipsis' }}>{meta}</div>}
        {s.label && <div style={{ fontSize: 11, color: sevText(s.sev), marginTop: 4, fontWeight: 600, whiteSpace: 'nowrap', overflow: 'hidden', textOverflow: 'ellipsis' }}>{s.label}</div>}
        <div style={{ display: 'grid', gridTemplateColumns: 'repeat(4, 1fr)', gap: 6, marginTop: 12 }}>
          {tiles.map(t => (
            <CCTile key={t.l} radius={8} padding="8px 4px" style={{ background: CARD_TILE, textAlign: 'center' }}>
              <div style={{ fontSize: 9, letterSpacing: '.1em', color: CC.text2 }}>{t.l}</div>
              <div style={{ fontFamily: CC.mono, fontWeight: 700, fontSize: 13, color: t.v === '—' ? CC.text2 : CC.fg }}>{t.v}</div>
            </CCTile>
          ))}
        </div>
        {/* No probability-history array on the payload → no sparkline (never fabricated). */}
        {(s.vrot_kt || s.vrot_site) && (
          <div style={{ display: 'flex', justifyContent: 'space-between', fontSize: 10, color: CC.text2, marginTop: 10, fontFamily: CC.mono }}>
            <span>Vrot <span style={{ color: CC.fg }}>{Math.round(s.vrot_kt || 0)} kt</span></span>
            <span>{s.vrot_site || ''}{s.vrot_range_km ? ` · ${Math.round(s.vrot_range_km)} km` : ''}</span>
          </div>
        )}
        {flaggedChip(s, true) && <div style={{ marginTop: 8 }}>{flaggedChip(s, true)}</div>}
        <div style={{ display: 'flex', gap: 8, marginTop: 12, paddingTop: 12, borderTop: `1px solid ${CC.divider}`, fontSize: 12 }}>
          <span onClick={(e) => { e.stopPropagation(); openItem(s); }}
            style={{ flex: 1, textAlign: 'center', padding: 8, borderRadius: 8, background: CARD_TILE, color: CC.fg, cursor: 'pointer', fontWeight: 500 }}>Details</span>
          {srvHref && (
            <a href={srvHref} target="_blank" rel="noopener" onClick={(e) => e.stopPropagation()}
              style={{ flex: 1, textAlign: 'center', padding: 8, borderRadius: 8, background: ccAlpha(CC.accent, .15), color: CC.accentFg, cursor: 'pointer', textDecoration: 'none', fontWeight: 500, fontFamily: CC.mono, fontSize: 11 }}>NEXRAD · SRV</a>
          )}
        </div>
      </CCGlass>
    );
  };

  // ── Compact row (desktop) ────────────────────────────────────────────────
  const renderRow = (s, i) => {
    const isSel = s.id === selected;
    const isPred = tab === 'all' ? !!s._pred : tab === 'predictions';
    const nwsOverlap = isPred && !!(s.official_overlap && s.official_overlap.nws);
    const edge = isPred ? sevColor(s.sev) : ccColor(s.sev);
    const chip = flaggedChip(s, isPred);
    let meta;
    if (isPred) {
      meta = s.vrot_kt
        ? [`Vrot ${Math.round(s.vrot_kt)} kt`, s.vrot_site ? `${s.vrot_site}${s.vrot_range_km ? ` ${Math.round(s.vrot_range_km)} km` : ''}` : null, s.time].filter(Boolean).join(' · ')
        : [s.basis || (s.label || '').split('·').slice(1).join('·').trim() || s.label, s.distance, s.time].filter(Boolean).join(' · ');
    } else {
      meta = [s.distance, s.time ? `issued ${s.time}` : null, s.expires ? `exp ${s.expires}` : null].filter(Boolean).join(' · ');
    }
    return (
      <CCGlass key={s.id} strong radius={14} padding={isBottom ? '12px 14px' : '14px 16px'} onClick={() => openItem(s)} style={{
        borderLeft: `3px solid ${edge}`,
        border: `1px solid ${isSel ? ccAlpha(CC.accent, .5) : CC.divider}`,
        borderLeftWidth: 3, borderLeftColor: edge,
        background: isSel ? CARD_BG_SELECTED : CARD_BG,
        display: 'flex', justifyContent: 'space-between', alignItems: 'center', gap: 10,
        cursor: 'pointer', flexShrink: 0, minWidth: isBottom ? 220 : undefined,
        animation: ccRise(Math.min(i, 8), .5),
      }}>
        <div style={{ minWidth: 0, flex: 1 }}>
          <div style={{ display: 'flex', alignItems: 'center', gap: 6, flexWrap: 'wrap' }}>
            {isPred
              ? <CCTierBadge sev={s.sev} />
              : <CCTintChip color={sevText(s.sev)} bg={ccAlpha(ccColor(s.sev), .18)} size={10} style={{ letterSpacing: '.06em', textTransform: 'uppercase' }}>{s.label || 'NWS alert'}</CCTintChip>}
            {nwsOverlap && <CCOutlineChip color={CC.nwsText.warning} border={ccAlpha(CC.nws.warning, .5)}>NWS</CCOutlineChip>}
            {isPred && (s.tds_detected || s.tds) && <CCOutlineChip color={CC.tds} border={CC.tdsBorder}>TDS</CCOutlineChip>}
          </div>
          <div style={{ fontSize: 14, fontWeight: 600, marginTop: 8, color: CC.fg, whiteSpace: 'nowrap', overflow: 'hidden', textOverflow: 'ellipsis' }}>{s.where}</div>
          {meta && <div style={{ fontSize: 11, color: CC.text2, fontFamily: CC.mono, marginTop: 2, whiteSpace: 'nowrap', overflow: 'hidden', textOverflow: 'ellipsis' }}>{meta}</div>}
          {chip && <div style={{ marginTop: 6 }}>{chip}</div>}
        </div>
        {/* Right column: tier word (probability % is hidden in primary UI). */}
        {isPred
          ? <div style={{ fontFamily: CC.mono, fontWeight: 700, fontSize: ccTierLabel(s.sev).length > 5 ? 12 : 16, color: sevText(s.sev), letterSpacing: '.04em', flexShrink: 0, textAlign: 'right' }}>{ccTierLabel(s.sev)}</div>
          : <div style={{ fontFamily: CC.mono, fontSize: 11, color: CC.text2, flexShrink: 0, textAlign: 'right', lineHeight: 1.4 }}>
              {s.time && <div style={{ color: CC.text2 }}>{s.time}</div>}
              {s.expires && <div>exp {s.expires}</div>}
            </div>}
      </CCGlass>
    );
  };

  // ── Mobile row (inside the sheet) ────────────────────────────────────────
  const renderMobileRow = (s) => {
    const isSel = s.id === selected;
    const isPred = tab === 'all' ? !!s._pred : tab === 'predictions';
    const nwsOverlap = isPred && !!(s.official_overlap && s.official_overlap.nws);
    const predLabel = nwsOverlap ? 'NWS warning + CALM' : s.label;
    const chip = flaggedChip(s, isPred);
    const meta = isPred
      ? [s.distance, 'Experimental CALM', `urgency ${s.urgency_label || 'Monitor'}`].filter(Boolean).join(' · ')
      : [s.distance, 'official NWS', s.expires ? `exp ${s.expires}` : null].filter(Boolean).join(' · ');
    return (
      <div key={s.id} onClick={() => openItem(s)} style={{
        padding: '12px 16px',
        borderLeft: `3px solid ${isSel ? CC.accent : 'transparent'}`,
        borderBottom: `1px solid ${CC.divider}`,
        background: isSel ? 'rgba(59,130,246,.06)' : 'transparent',
        cursor: 'pointer',
      }}>
        <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'baseline', gap: 8 }}>
          <div style={{ display: 'flex', alignItems: 'baseline', gap: 6, minWidth: 0 }}>
            {tab === 'all' && !isPred && (
              <span style={{ fontSize: 9, fontWeight: 700, color: '#fff', background: CC.nws.warning, borderRadius: 5, padding: '1px 5px', flexShrink: 0 }}>NWS</span>
            )}
            <b style={{ fontSize: 13, fontWeight: 600, color: CC.fg, whiteSpace: 'nowrap', overflow: 'hidden', textOverflow: 'ellipsis' }}>{s.where}</b>
          </div>
          <span style={{ fontSize: 10, color: CC.text2, fontFamily: CC.mono, flexShrink: 0 }}>{s.time}</span>
        </div>
        <div style={{ display: 'flex', alignItems: 'center', gap: 6, marginTop: 5, fontSize: 11, color: s.active ? sevText(s.sev) : CC.text2, fontWeight: s.active ? 600 : 500 }}>
          <span style={{ width: 6, height: 6, borderRadius: '50%', background: sevColor(s.sev), flexShrink: 0 }} />
          <span style={{ whiteSpace: 'nowrap', overflow: 'hidden', textOverflow: 'ellipsis' }}>{predLabel}</span>
          {nwsOverlap && <span style={{ fontSize: 9, fontWeight: 700, color: '#fff', background: CC.nws.warning, borderRadius: 5, padding: '1px 5px', flexShrink: 0 }}>NWS</span>}
        </div>
        <div style={{ fontSize: 11, color: CC.text2, fontFamily: CC.mono, marginTop: 5, whiteSpace: 'nowrap', overflow: 'hidden', textOverflow: 'ellipsis' }}>{meta}</div>
        {chip && <div style={{ marginTop: 6 }}>{chip}</div>}
      </div>
    );
  };

  // ── Empty / loading states ───────────────────────────────────────────────
  const emptyState = (
    <React.Fragment>
      {isLoading && items.length === 0 && (
        <CCGlass strong padding="28px 18px" style={{ display: 'flex', justifyContent: 'center', ...(isSide ? {} : { margin: '10px 12px', border: 'none', background: 'transparent', backdropFilter: 'none' }) }}>
          <LoadingIndicator accent={CC.accent} label="Connecting to live data…" size={36} />
        </CCGlass>
      )}
      {isLive && scanUpdating && (tab === 'predictions' || tab === 'all') && (
        <div style={{ margin: isSide ? 0 : '10px 12px 6px', padding: '9px 11px', borderRadius: 10, background: CARD_BG, border: `1px solid ${ccAlpha(CC.warn, .35)}`, color: CC.text3, fontSize: 11, lineHeight: 1.4, fontFamily: CC.mono }}>
          <span style={{ color: CC.warn }}>Scan updating</span> · showing last complete CALM inventory. {partialMl > 0 ? `${partialMl} warning-first CALM signal${partialMl > 1 ? 's' : ''} being evaluated.` : `Phase: ${scanPhase}.`}
        </div>
      )}
      {isLive && tab !== 'favorites' && items.length === 0 && (
        <CCGlass strong padding="32px 18px" style={{ textAlign: 'center', ...(isSide ? {} : { margin: '10px 12px', border: 'none', background: 'transparent', backdropFilter: 'none' }) }}>
          <div style={{ fontSize: 22, marginBottom: 8, color: CC.good }}>✓</div>
          <div style={{ fontSize: 13, fontWeight: 600, color: CC.fg, marginBottom: 4 }}>
            {tab === 'predictions' ? (scanMeta?.estimates_offline ? 'Estimates offline' : 'All clear') : tab === 'all' ? 'Nothing active' : 'No active alerts'}
          </div>
          <div style={{ fontSize: 11, color: CC.muted, lineHeight: 1.5, fontFamily: CC.mono }}>
            {tab === 'predictions' && scanMeta?.estimates_offline
              ? 'CALM is not producing risk estimates right now. This does not mean low risk — check the NWS tab.'
              : tab === 'predictions'
              ? 'No elevated tornado risk estimates at moderate+ level right now. Atmospheric ingredients are below threshold. Check the NWS tab for official warnings.'
              : tab === 'all'
                ? (stripSevs.size > 0 ? 'Nothing matches the active filters. Tap All in the filter bar to clear them.' : 'No CALM risk estimates and no NWS alerts right now.')
                : 'No NWS tornado alerts in your area.'}
          </div>
        </CCGlass>
      )}
    </React.Fragment>
  );

  // ── Favorites tab ────────────────────────────────────────────────────────
  const favoritesTab = (
    <div style={{ padding: isSide ? 0 : '12px 14px' }}>
      <div style={{ position: 'relative', marginBottom: 10 }}>
        <input
          ref={favSearchRef}
          value={favSearch}
          onChange={e => setFavSearch(e.target.value)}
          placeholder="Search city, address, zip…"
          style={{
            width: '100%', boxSizing: 'border-box',
            padding: '9px 12px 9px 32px',
            borderRadius: 8, border: `1px solid ${CC.border2}`,
            background: CC.glassStrong, color: CC.fg, fontSize: 12,
            fontFamily: 'inherit', outline: 'none',
          }}
        />
        <svg viewBox="0 0 24 24" width="13" height="13" fill={CC.muted} style={{ position: 'absolute', left: 10, top: '50%', transform: 'translateY(-50%)', pointerEvents: 'none' }}>
          <path d="M21 21l-4.35-4.35M17 11A6 6 0 1 1 5 11a6 6 0 0 1 12 0z" stroke={CC.muted} strokeWidth="2" fill="none" strokeLinecap="round"/>
        </svg>
        {favSearching && <div style={{ position: 'absolute', right: 10, top: '50%', transform: 'translateY(-50%)' }}><LoadingIndicator variant="dots" accent={CC.accent} /></div>}
      </div>

      {favResults.length > 0 && (
        <CCGlass strong radius={10} padding={0} style={{ marginBottom: 10, overflow: 'hidden' }}>
          {favResults.map(r => (
            <div key={r.place_id} onClick={() => addFavorite(r)}
              style={{ padding: '9px 12px', cursor: 'pointer', borderBottom: `1px solid ${CC.divider}`, fontSize: 12, color: CC.fg, lineHeight: 1.4 }}
              onMouseEnter={e => e.currentTarget.style.background = CC.soft}
              onMouseLeave={e => e.currentTarget.style.background = 'transparent'}>
              <div style={{ fontWeight: 600 }}>{r.display_name.split(',').slice(0, 2).join(',').trim()}</div>
              <div style={{ fontSize: 10, color: CC.muted, marginTop: 2 }}>{r.display_name.split(',').slice(2, 4).join(',').trim()}</div>
            </div>
          ))}
        </CCGlass>
      )}

      {favorites.length === 0 && !favSearch && (
        <div style={{ textAlign: 'center', paddingTop: 24 }}>
          <div style={{ fontSize: 22, marginBottom: 8, color: CC.warn }}>★</div>
          <div style={{ fontSize: 13, fontWeight: 600, color: CC.fg, marginBottom: 4 }}>No saved locations</div>
          <div style={{ fontSize: 11, color: CC.muted, lineHeight: 1.5, fontFamily: CC.mono }}>Search for a city or address above to save it here.</div>
        </div>
      )}
      <div style={{ display: 'flex', flexDirection: 'column', gap: 8 }}>
        {favorites.map(fav => (
          <CCGlass key={fav.place_id} strong radius={12} padding="10px 12px"
            style={{ display: 'flex', alignItems: 'center', gap: 10, cursor: 'pointer' }}
            onMouseEnter={e => e.currentTarget.style.borderColor = ccAlpha(CC.accent, .5)}
            onMouseLeave={e => e.currentTarget.style.borderColor = CC.divider}>
            <div onClick={() => onInspect && onInspect(fav.lat, fav.lon)} style={{ flex: 1, minWidth: 0 }}>
              <div style={{ fontSize: 13, fontWeight: 600, color: CC.fg, whiteSpace: 'nowrap', overflow: 'hidden', textOverflow: 'ellipsis' }}>{fav.name}</div>
              <div style={{ fontSize: 10, color: CC.muted, fontFamily: CC.mono, marginTop: 2 }}>{fav.lat.toFixed(3)}°N {Math.abs(fav.lon).toFixed(3)}°W · tap to inspect</div>
            </div>
            <div onClick={e => { e.stopPropagation(); removeFavorite(fav.place_id); }}
              title="Remove" style={{ fontSize: 14, color: CC.muted, cursor: 'pointer', padding: '2px 4px', flexShrink: 0 }}>✕</div>
          </CCGlass>
        ))}
      </div>
    </div>
  );

  // ── NWS type filters (desktop) ───────────────────────────────────────────
  const nwsFilterRow = !isMobile && tab === 'nws' && (
    <div style={{ display: 'flex', gap: 4, rowGap: 5, flexWrap: 'wrap', padding: isSide ? 0 : '6px 8px 8px' }}>
      {NWS_FILTERS.map(f => {
        const active = nwsFilter === f.key;
        const n = nwsAlertsRaw.filter(a => nwsFilterMatch(a, f.key)).length;
        const showCount = active || f.key === 'all' || n > 0;
        const c = f.color || CC.accent;
        return (
          <span key={f.key} onClick={() => setNwsFilter(f.key)} style={{
            display: 'inline-flex', alignItems: 'center', gap: 4, padding: '4px 8px', borderRadius: 6,
            fontSize: 10.5, fontWeight: 600, cursor: 'pointer', whiteSpace: 'nowrap', flexShrink: 0, userSelect: 'none',
            background: active ? ccAlpha(c, .2) : CC.glassChrome,
            color: active ? (f.color ? ccTextColor(f.key === 'tor_warn' ? 'warning' : f.key === 'tor_watch' ? 'watch' : f.key) : CC.accentFg) : CC.text2,
            border: `1px solid ${active ? ccAlpha(c, .5) : CC.border2}`,
            transition: 'background 0.15s, color 0.15s',
          }}>
            <span>{f.label}</span>
            {showCount && <span style={{ fontSize: 9, fontFamily: CC.mono, opacity: active ? .9 : .55 }}>{n}</span>}
          </span>
        );
      })}
    </div>
  );

  // ── Desktop side-docked: floating vertical stack (350 wide, gap 10) ──────
  if (isSide) {
    return (
      <div style={{ ...panelStyle, display: 'flex', flexDirection: 'column', gap: 10, zIndex: 15, fontFamily: CC.sans, color: CC.fg, animation: 'rise .7s .1s ease-out both' }}>
        <div style={{ display: 'flex', alignItems: 'center', gap: 6, flexShrink: 0 }}>
          <CCSegmented pad={5} value={tab} onChange={setTab} style={{ flex: 1 }}
            options={tabs.map(t => ({ value: t.v, label: t.l, count: t.n }))} />
          <CCIconButton size={34} title="Collapse panel" onClick={() => { setCollapsed(true); onCollapse && onCollapse(true); }}
            style={{ background: CC.glassStrong, backdropFilter: 'blur(14px)', WebkitBackdropFilter: 'blur(14px)', borderRadius: 10, color: CC.muted, fontSize: 13 }}>—</CCIconButton>
        </div>
        {nwsFilterRow}
        <div style={{ flex: 1, minHeight: 0, overflowY: 'auto', overflowX: 'hidden', display: 'flex', flexDirection: 'column', gap: 10, paddingBottom: 2 }}>
          {tab === 'favorites' ? favoritesTab : (
            <React.Fragment>
              {emptyState}
              {featured && renderFeatured(featured)}
              {rest.map((s, i) => renderRow(s, i))}
            </React.Fragment>
          )}
        </div>
      </div>
    );
  }

  // ── Mobile sheet + desktop-bottom bar ────────────────────────────────────
  return (
    <div style={{
      ...panelStyle,
      background: isMobile ? 'rgba(19,25,39,.92)' : CC.glassStrong,
      backdropFilter: 'blur(16px)', WebkitBackdropFilter: 'blur(16px)',
      borderRadius: '20px 20px 0 0',
      boxShadow: CC.shadowChrome, borderTop: `1px solid ${CC.divider}`,
      display: 'flex', flexDirection: isBottom ? 'row' : 'column',
      overflow: 'hidden', zIndex: 15, fontFamily: CC.sans, color: CC.fg,
    }}>
      <div style={{
        padding: 0,
        borderBottom: isBottom ? 'none' : `1px solid ${CC.divider}`,
        borderRight: isBottom ? `1px solid ${CC.divider}` : 'none',
        flexShrink: 0,
        width: isBottom ? 300 : 'auto',
      }}>
        {isMobile ? (
          /* In-flow header row: [spacer | grab handle | sheet controls].
             The controls were absolutely positioned before and collided with
             the segment pills / ★ on narrow phones — the grid reserves their
             space at every width. */
          <div style={{ display: 'grid', gridTemplateColumns: '1fr auto 1fr', alignItems: 'center', padding: '8px 10px 2px' }}>
            <div />
            <div onClick={() => setSheet(s => s === 'half' ? 'full' : 'half')}
              style={{ padding: '6px 24px', cursor: 'pointer' }}>
              <div style={{ width: 36, height: 4, background: CC.border2, borderRadius: 2 }} />
            </div>
            <div style={{ display: 'flex', gap: 6, justifySelf: 'end' }}>
              <div onClick={() => setSheet(s => s === 'full' ? 'half' : 'full')} style={{
                color: CC.muted, cursor: 'pointer', padding: '5px 9px',
                borderRadius: 8, background: CC.soft, border: `1px solid ${CC.border2}`, lineHeight: 0,
              }} title={sheet === 'full' ? 'Shrink' : 'Expand'}>
                <svg width="14" height="14" viewBox="0 0 16 16" fill="none" xmlns="http://www.w3.org/2000/svg" style={{ transform: sheet === 'full' ? 'rotate(180deg)' : 'none' }}><path d="M4 10l4-4 4 4" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round"/></svg>
              </div>
              <div onClick={() => setSheet('peek')} style={{
                color: CC.muted, cursor: 'pointer', padding: '5px 9px',
                borderRadius: 8, background: CC.soft, border: `1px solid ${CC.border2}`, lineHeight: 0,
              }} title="Minimize">
                <svg width="14" height="14" viewBox="0 0 16 16" fill="none" xmlns="http://www.w3.org/2000/svg"><path d="M4 6l4 4 4-4" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round"/></svg>
              </div>
            </div>
          </div>
        ) : (
          <div style={{ padding: '10px 0 2px' }}>
            <div style={{ width: 36, height: 4, background: CC.border2, borderRadius: 2, margin: '0 auto' }} />
          </div>
        )}

        {/* Mobile: compact segment pills. Desktop-bottom: same strip, 3 tabs. */}
        <div style={{ padding: isMobile ? '6px 12px 10px' : '6px 10px 8px' }}>
          <CCSegmented pad={4} value={tab} onChange={setTab} style={{ width: '100%', boxSizing: 'border-box' }}
            options={(isMobile ? MOBILE_TABS : tabs).map(t => ({ value: t.v, label: t.l, count: t.n > 0 ? t.n : null }))} />
        </div>

        {nwsFilterRow}
      </div>

      <div style={{
        flex: 1, overflow: 'auto', minWidth: 0,
        display: tab !== 'favorites' && isBottom ? 'flex' : 'block',
        gap: isBottom ? 10 : undefined, padding: isBottom ? 10 : 0,
      }}>
        {emptyState}
        {tab === 'favorites' && favoritesTab}
        {tab !== 'favorites' && items.map((s, i) => isMobile ? renderMobileRow(s) : renderRow(s, i))}
      </div>
    </div>
  );
}
Object.assign(window, { StormPanel });
